"""콘솔 밖 소비자(WDI 노드·wheel)와의 계약 docops-consumer/1.

원본 파일 하나를 콘솔과 같은 조건으로 변환하고 자동 대조한다. 접수할 때처럼 파싱 설정을 정하고(run_plan), 콘솔 작업자와 같은
엔진(parsing)으로 파싱해 결과를 콘솔이 저장·읽는 방식대로 다룬 뒤, 콘솔 원장과 같은 규칙(verify)으로 대조한다.
SQLite·웹 계층 없이 돈다.
"""
from __future__ import annotations

import ast
import hashlib
import importlib.metadata
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading

from app import qc, run_plan
from app.adapters.base import ParserError, UnsupportedFormat
from app.adapters.ocr import layout_ready
from app.adapters.registry import ParserRegistry
from app.config import Settings
from app.connection_store import stored_environ
from app.contained import CONTAINERS, listed
from app.docling_models import PDF_FILES
from app.fidelity import OOXML_FORMATS
from app.format_readers.ooxml import check_archive
from app.formats import IMAGE_FORMATS, MODERN, extension_of
from app.notices import codes_of
from app.ocr_model import choose_method, load_models
from app.parsing import INTERNAL_ERROR, WORK_PREFIX, ParseEngine
from app.run_plan import OptionError, RunPlan, source_dialect
from app.source_text import SourceUnavailable, read_source
from app.verify import image_only, verify as verify_result

__all__ = ["CONTRACT", "QC_DONE", "QC_NOT_DONE", "ContractError", "OptionError", "convert", "parse_recipe", "public_qc", "qc_not_done", "recipe"]

logger = logging.getLogger(__name__)

CONTRACT = "docops-consumer/1"
# 대조를 마친 상태: spots는 0 이상의 정수다. 콘솔 판정 상태(qc.STATE_LABELS)에서 '미평가'를 뺀 것.
QC_DONE = ("needs_review", "undetermined", "no_findings", "pass_candidate")
# 대조하지 못한 상태: spots는 None이고 detail에 사유가 있다. 원본을 읽을 수 없음 · 대조하지 않음(파싱 실패·요청 안 함) · 대조 중 오류·계약 위반.
QC_NOT_DONE = ("unavailable", "not_run", "failed")
# 형식에 따라 OCR 모델을 부를 수 있다(PDF 쪽·그림, Office·SVG 안 그림, 이미지 파일).
OCR_FORMATS = frozenset({"PDF", "SVG", *IMAGE_FORMATS, *OOXML_FORMATS, *MODERN})
# 파싱 결과에 영향을 주는 라이브러리. 없는 것은 None으로 넣는다.
LIBRARIES = ("docling", "docling-core", "docling-parse", "docling-ibm-models", "openpyxl", "pypdfium2", "pillow", "lxml", "beautifulsoup4",
             "python-docx", "python-pptx", "xlrd", "marko", "torch", "transformers", "numpy")
_RECIPE_ROOTS = ("parsing", "run_plan")   # 파싱 경로의 코드: 이 둘이 가져오는 모듈 전부와 이 모듈
_CHECKS = ("witness", "verify_rules")       # 결과를 확인하는 코드. 확인하지 못한 표를 모델에 묻는 설정을 켰을 때만 결과에 영향을 준다
_PACKAGE = __name__.rpartition(".")[0]     # 콘솔은 app. wheel은 같은 코드를 다른 패키지 이름으로 옮긴다
_SAMPLE = 1024 * 1024                      # 모델 파일 지문: 크기 + 앞·뒤 1 MiB (같은 구조의 다른 가중치도 값이 다르다)
_lock = threading.Lock()
_cache: dict = {}


class ContractError(ValueError):
    """콘솔 자동 대조 결과에 계약 필드가 없거나 어긋남. 성공한 QC로 내보내지 않는다."""


# ---------------------------------------------------------------- QC 요약

def public_qc(report: dict) -> dict:
    """콘솔 자동 대조 결과(app.verify 결과 또는 콘솔 verify 응답)를 소비자 공개 QC로 바꾼다.
    state: gate가 있으면 그 판정 상태, 없으면 기계 대조 상태 · spots: 의심점 수(0 포함) · reasons: 막는 이유 코드."""
    if not isinstance(report, dict):
        raise ContractError("자동 대조 결과가 객체가 아닙니다.")
    spots, reasons, rule = report.get("spots_total"), report.get("reasons"), report.get("rule_version")
    if isinstance(spots, bool) or not isinstance(spots, int) or spots < 0:
        raise ContractError("spots_total이 0 이상의 정수가 아닙니다.")
    if not isinstance(reasons, list) or not all(isinstance(item, dict) and isinstance(item.get("code"), str) for item in reasons):
        raise ContractError("reasons가 판정 근거 목록이 아닙니다.")
    if not isinstance(rule, str) or not rule:
        raise ContractError("rule_version이 없습니다.")
    gate = report.get("gate")
    if gate is None:
        state = qc.machine_state(spots, reasons)
    elif isinstance(gate, dict) and gate.get("state") in QC_DONE:
        state = gate["state"]
    else:
        raise ContractError("gate.state가 판정 상태가 아닙니다.")
    return {"state": state, "spots": spots, "rule_version": rule,
            "reasons": sorted({item["code"] for item in reasons if item.get("blocking")}), "detail": None}


def qc_not_done(state: str, detail: str) -> dict:
    """대조하지 못한 QC. spots가 None이라 의심점 0곳(대조를 마침)과 섞이지 않는다."""
    if state not in QC_NOT_DONE:
        raise ValueError(f"대조하지 못한 상태가 아닙니다: {state}")
    return {"state": state, "spots": None, "rule_version": None if state == "not_run" else qc.rule_key(), "reasons": [], "detail": detail}


def _verify(path: Path, fmt: str, settings: Settings, markdown: str, locations: list, parser: str | None, evidence: dict | None) -> dict:
    """콘솔 원장(service.ensure_qc)과 같은 규칙: 이미지는 글자 층 없음, 나머지는 그 실행의 조건으로 원본 글자를 읽어 대조한다."""
    try:
        if fmt in IMAGE_FORMATS or fmt == "SVG":
            report = image_only(markdown, fmt, parser)
        else:
            try:
                if fmt in OOXML_FORMATS:
                    check_archive(path)
                source = read_source(path, fmt, settings, source_dialect(fmt, evidence))
            except (SourceUnavailable, ParserError) as exc:
                return qc_not_done("unavailable", str(exc))
            except OSError:
                return qc_not_done("unavailable", "저장된 원본을 읽을 수 없습니다.")
            report = verify_result(source, markdown, locations, parser, fmt, evidence)
        if fmt in CONTAINERS and (files := listed(evidence)):   # 소비자는 첨부를 꺼내지 않는다
            report["reasons"].append(qc.unread_files_reason(files, []))
        return public_qc(report)
    except ContractError as exc:
        return qc_not_done("failed", f"자동 대조 결과가 계약과 다릅니다: {exc}")
    except Exception as exc:  # noqa: BLE001 — 대조 실패가 파싱 결과를 버리게 두지 않는다
        logger.warning("QC failed (%s)", type(exc).__name__)
        return qc_not_done("failed", f"자동 대조 중 오류가 났습니다({type(exc).__name__}).")


# ---------------------------------------------------------------- 파싱 조건 지문

def _closure(root: Path, checks: bool = False) -> list[tuple[str, Path]]:
    """_RECIPE_ROOTS가 가져오는 이 패키지의 모듈(함수 안 import 포함)과 이 모듈. (패키지 안 이름, 경로). checks: _CHECKS와 그것이 가져오는 모듈까지."""
    found: dict[str, Path] = {}
    todo = [f"{_PACKAGE}.{name}" for name in _RECIPE_ROOTS]
    while todo:
        module = todo.pop()
        if module in found or not module.startswith(_PACKAGE + "."):
            continue
        relative = module[len(_PACKAGE) + 1:]
        if not checks and relative.split(".")[0] in _CHECKS:
            continue
        base = root.joinpath(*relative.split("."))
        path = base / "__init__.py" if base.is_dir() else base.with_suffix(".py")
        if not path.is_file():
            continue
        found[module] = path
        if "." in relative:
            todo.append(module.rpartition(".")[0])  # 상위 패키지의 __init__도 실행된다
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Import):
                todo += [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                todo += [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
    found[__name__] = Path(__file__).resolve()
    return sorted((module[len(_PACKAGE) + 1:], path) for module, path in found.items())


def _code(checks: bool = False) -> str:
    """파싱 경로 코드의 실행 구조(AST) 지문. 주석·docstring만 바뀌면 같고, 패키지 이름을 옮긴 wheel에서도 같다."""
    with _lock:
        if ("code", checks) not in _cache:
            rename = None if _PACKAGE == "app" else re.compile(rf"\b{re.escape(_PACKAGE)}\b")
            digest = hashlib.sha256()
            for name, path in _closure(Path(__file__).resolve().parent, checks):
                text = path.read_text(encoding="utf-8")
                text = rename.sub("app", text) if rename else text
                digest.update(name.encode() + b"\0" + qc.code_fingerprint(text.encode("utf-8")) + b"\0")
            _cache["code", checks] = digest.hexdigest()[:16]
        return _cache["code", checks]


def _libraries() -> dict:
    with _lock:
        if "libraries" not in _cache:
            versions: dict = {"python": f"{sys.version_info[0]}.{sys.version_info[1]}"}
            for name in LIBRARIES:
                try:
                    versions[name] = importlib.metadata.version(name)
                except importlib.metadata.PackageNotFoundError:
                    versions[name] = None
            _cache["libraries"] = versions
        return dict(_cache["libraries"])


def _file(path: Path) -> str | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    key = ("file", str(path), stat.st_size, stat.st_mtime_ns)
    with _lock:
        if key in _cache:
            return _cache[key]
    digest = hashlib.sha256(str(stat.st_size).encode())
    with open(path, "rb") as handle:
        digest.update(handle.read(_SAMPLE))
        if stat.st_size > 2 * _SAMPLE:
            handle.seek(-_SAMPLE, os.SEEK_END)
        digest.update(handle.read(_SAMPLE))
    value = digest.hexdigest()[:16]
    with _lock:
        _cache[key] = value
    return value


def _models(settings: Settings) -> dict | None:
    """PDF·레이아웃 모델 파일(경로가 아니라 내용 지문). 폴더가 없으면 None."""
    root = settings.docling_artifacts
    if not root or not root.is_dir():
        return None
    return {name.as_posix(): _file(root / name) for name in PDF_FILES}


def _ocr(settings: Settings) -> dict | None:
    """OCR 모델 연결의 식별값. 주소·API 키는 넣지 않는다(같은 모델을 다른 주소로 서빙해도 결과는 같다고 본다).
    문서 OCR 모델을 따로 연결했으면 비전 모델을 vision에 더한다."""
    main, reader = load_models(stored_environ(settings.runtime_dir))
    if not reader.configured:
        return None

    def identity(conn) -> dict:
        method = choose_method(conn, layout_ready(settings))
        prompts = "\0".join((conn.text_prompt, conn.table_prompt, conn.page_prompt, method.prompt))
        return {"model": conn.model_id, "kind": conn.kind, "mode": method.mode, "prompts": hashlib.sha256(prompts.encode("utf-8")).hexdigest()[:16]}
    return identity(reader) | ({} if main is reader else {"vision": identity(main)})


def _settings(settings: Settings) -> dict:
    signatures = sorted(repr(signature) for signature in settings.drm_signatures)
    return {"ooxml_prepare": settings.ooxml_prepare,
            "drm_signatures": hashlib.sha256("\n".join(signatures).encode("utf-8")).hexdigest()[:16] if signatures else None}


def parse_recipe(settings: Settings, fmt: str, plan: RunPlan, parsers: ParserRegistry | None = None, *, generation: str | None = None) -> dict:
    """같은 원본을 이 조건으로 파싱하면 같은 결과라고 볼 입력(inputs)과 그 지문(key). 원본 → 파싱 재사용은 원본 바이트 해시와 key가 모두 같을 때.
    비밀키·연결 주소·경로·원본 내용은 넣지 않는다. 모델 revision을 알 수 없는 연결(게이트웨이 모델)은 generation(기본 DOCOPS_RECIPE_GENERATION)을 바꿔 무효화한다."""
    registry = parsers or ParserRegistry(settings)
    ocr = _ocr(settings) if fmt in OCR_FORMATS else None
    inputs = {"contract": CONTRACT, "format": fmt, "parser": registry.parser_name(fmt), "options": plan.options, "settings": _settings(settings),
              "ocr": ocr, "models": _models(settings) if fmt == "PDF" or (ocr and ocr["mode"] == "region") else None,
              "libraries": _libraries(), "code": _code(fmt == "PDF" and ocr is not None and plan.policies.get("pdf_model_tables") == "ask"),
              "generation": os.environ.get("DOCOPS_RECIPE_GENERATION", "") if generation is None else generation}
    key = hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return {"key": key, "inputs": inputs}


def recipe(settings: Settings, name: str, options: dict | None = None, *, generation: str | None = None) -> dict:
    """파싱하지 않고 그 파일 이름(형식)·옵션의 파싱 조건 지문만 낸다. 소비자가 이전 결과를 다시 쓸지 정할 때 쓴다."""
    fmt = extension_of(run_plan.file_name(name))
    return parse_recipe(settings, fmt, run_plan.resolve(fmt, options, run_plan.policy_store(settings)), generation=generation)


# ---------------------------------------------------------------- 변환

def _copy(source: Path, target: Path) -> None:
    with source.open("rb") as handle, open(target, "xb") as out:
        shutil.copyfileobj(handle, out, 1024 * 1024)


def _json(value):
    """콘솔 실행 원장에 JSON으로 저장했다가 읽은 값과 같게."""
    return json.loads(json.dumps(value, ensure_ascii=False))


def convert(path: str | os.PathLike, settings: Settings, options: dict | None = None, *, name: str | None = None, verify: bool = True,
            engine: ParseEngine | None = None, generation: str | None = None) -> dict:
    """원본 path를 콘솔과 같은 조건으로 변환하고 자동 대조한다(SQLite 없이, 작업 폴더 settings.work에 임시 사본만 둔다).
    name: 형식을 정할 파일 이름(기본 path의 이름). options: 문서별 파싱 옵션(콘솔 처리 요청과 같은 키·검증, 맞지 않으면 OptionError).
    읽을 수 없는 path는 OSError로 올린다. 한 프로세스에서 동시에 부를 때의 직렬화는 부르는 쪽이 정한다(PDF 네이티브 호출은 안에서 잠근다)."""
    source = Path(path)
    fmt = extension_of(run_plan.file_name(name or source.name))
    plan = run_plan.resolve(fmt, options, run_plan.policy_store(settings))
    engine = engine or ParseEngine(settings)
    out = {"contract": CONTRACT, "status": "failed", "error_code": None, "error": None, "format": fmt, "parser": None, "parser_version": None,
           "markdown": None, "locations": [], "warnings": [], "warning_codes": [], "evidence": None, "fidelity": None, "ocr": None,
           "options": plan.explicit, "policies": plan.policies, "recipe": parse_recipe(settings, fmt, plan, engine.parsers, generation=generation),
           "qc": qc_not_done("not_run", "파싱 결과가 없어 대조하지 않았습니다.")}
    settings.work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=WORK_PREFIX, dir=settings.work, ignore_cleanup_errors=True) as folder:
        stored = Path(folder) / (f"source.{fmt.lower()}" if fmt else "source")   # 콘솔 보관 이름처럼 확장자는 소문자
        result = Path(folder) / "result.md"
        _copy(source, stored)
        try:
            with open(result, "w", encoding="utf-8", newline="") as output:
                done = engine.convert(stored, fmt, plan.options, plan.policies, output)
            markdown = result.read_text(encoding="utf-8")
        except UnsupportedFormat as exc:
            out.update(status="unsupported", error_code=exc.code, error=str(exc))
            return out
        except ParserError as exc:
            out.update(error_code=exc.code, error=str(exc))
            return out
        except Exception as exc:  # noqa: BLE001 — 콘솔 작업자와 같은 분류: 문서 내용·예외 문구를 내보내지 않는다
            logger.error("Document conversion failed (%s)", type(exc).__name__)
            out.update(error_code="internal_error", error=INTERNAL_ERROR)
            return out
        locations = _json([location.model_dump() for location in done.locations])
        evidence = _json(done.evidence) if done.evidence is not None else None
        out.update(status="completed", parser=done.parser, parser_version=done.parser_version, markdown=markdown, locations=locations,
                   warnings=_json(done.warnings or []), warning_codes=codes_of(done.warnings or []), evidence=evidence, fidelity=_json(done.fidelity) if done.fidelity is not None else None,
                   ocr=done.ocr_enabled)
        out["qc"] = (_verify(stored, fmt, settings, markdown, locations, done.parser, evidence) if verify
                     else qc_not_done("not_run", "자동 대조를 요청하지 않았습니다."))
    return out
