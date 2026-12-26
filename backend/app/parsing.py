"""파서 엔진: 저장된 원본 하나를 실효 파싱 설정으로 Markdown·원문 위치·경고·판정 근거로 바꾼다.

콘솔 서비스(app/service.py)는 원본 보관·처리 접수·실행 원장·결과 파일 게시를 맡고, 엔진은 변환을 끝까지 맡는다:
형식 확인, 파서 고르기, 숨긴 내용을 드러낸 사본과 기호·첨자 보정 사본(실패하면 원본으로 다시), Office 원문 대조와
보충 추출·그림 OCR 배치, 매크로 경고, 빈 결과 판정. 엔진은 FastAPI 요청·SQLite·app.state를 모른다.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import logging
from pathlib import Path
import tempfile
from typing import TextIO

from app import parse_policy
from app.adapters.base import ParserError, UnsupportedFormat
from app.adapters.docling import WORKBOOKS
from app.adapters.ocr import DESCRIPTION_UNAVAILABLE, ModelOcr, wants_description
from app.adapters.registry import TEXT_FORMATS, ParserRegistry
from app.config import Settings
from app.fidelity import OOXML_FORMATS, assess, prepare_copy, prepared_copy_path, probe
from app.fidelity.pictures import PictureOcr, ocr_evidence
from app.fidelity.reveal import reveal_copy
from app.format_gate import check as check_format
from app.format_readers.ooxml import check_archive
from app.formats import MODERN
from app.legacy_office import modern_copy
from app.models import ResultLocation
from app.notices import notice
from app.textnorm import unify_forms
from app.unseen_office import EXAMPLES, unseen_copy, unseen_warning
from app.vba import parse_notes as macro_notes

logger = logging.getLogger(__name__)

PDF_OCR_WARNING = notice("ocr-off", "OCR 미적용: 스캔·이미지 페이지 내용 누락 가능")
FIDELITY_FAILED_WARNING = notice("fid-skip", "원문 충실도 점검을 하지 못했습니다. 파싱 결과는 그대로 저장했습니다.")
PREPARE_FALLBACK_WARNING = notice("prep-fallback", "기호·첨자 보정 사본을 파싱하지 못해 원본으로 파싱했습니다. 기호 글꼴·첨자가 빠지거나 붙을 수 있습니다.")
INTERNAL_ERROR = "파일 처리 중 오류가 발생했습니다. 파일 상태와 서버 설정을 확인해 주세요."  # 예상하지 못한 오류(문서 내용·예외 문구는 보이지 않는다)
WORK_PREFIX = "docops-prep-"          # 엔진이 작업 폴더에 만드는 임시 사본 폴더(서버 시작 때 남은 것을 지운다)
STREAM_BYTES = 1024 * 1024            # 이 크기 이상인 텍스트·CSV는 결과를 메모리에 모으지 않고 바로 쓴다


@dataclass
class Conversion:
    """변환 결과(본문은 output에 썼다). evidence에는 파서 근거와 이 실행이 쓴 파싱 설정(policies)이 함께 있다."""
    parser: str
    parser_version: str
    locations: list[ResultLocation]
    warnings: list[str]
    evidence: dict | None
    fidelity: dict | None
    ocr_enabled: bool | None


class _FormsWriter:
    """큰 텍스트·CSV를 바로 쓰는 경로에서 쓰는 조각마다 같은 뜻 다른 모양 글자를 통일한다(글자 단위라 조각 경계와 무관)."""

    def __init__(self, inner: TextIO):
        self.inner = inner

    def write(self, text: str) -> int:
        return self.inner.write(unify_forms(text))

    def __getattr__(self, name):
        return getattr(self.inner, name)


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _index(line: str, units: int) -> int:
    """UTF-16 위치 → 파이썬 글자 위치."""
    count = 0
    for index, ch in enumerate(line):
        if count >= units:
            return index
        count += 2 if ord(ch) > 0xFFFF else 1
    return len(line)


def unify_result(markdown: str, locations: list[ResultLocation]) -> tuple[str, list[ResultLocation]]:
    """결과 글자를 통일하고(파싱 설정 symbol_forms) 줄 안 위치(UTF-16)를 바뀐 글자 수만큼 옮긴다. 줄 번호는 그대로다."""
    before = markdown.split("\n")
    unified = unify_forms(markdown)
    moved = []
    for location in locations:
        if location.start_offset is None or not 0 < location.start_line <= len(before):
            moved.append(location)
            continue
        line = before[location.start_line - 1]
        shift = lambda units: _utf16(unify_forms(line[:_index(line, units)]))  # noqa: E731
        moved.append(location.model_copy(update={"start_offset": shift(location.start_offset),
                                                  "end_offset": shift(location.end_offset) if location.end_offset is not None else None}))
    return unified, moved


class ParseEngine:
    def __init__(self, settings: Settings, parsers: ParserRegistry | None = None):
        self.settings = settings
        self.parsers = parsers or ParserRegistry(settings)

    def convert(self, path: Path, fmt: str, options: dict, policies: dict, output: TextIO) -> Conversion:
        """원본 path(형식 fmt)를 options(실효 옵션)로 파싱해 output에 Markdown을 쓴다.
        policies: 이 실행이 쓴 파싱 설정 값(판정 근거에 남긴다). 실패는 ParserError·UnsupportedFormat으로 올린다."""
        if self.parsers.parser_name(fmt) is None:
            from app.structure import FAMILY
            if fmt in FAMILY:
                raise UnsupportedFormat("이 형식은 본문 파서가 없습니다. 하위 문서·링크는 문서 상세의 '구조·참조'에서 구조 분석으로 볼 수 있습니다"
                                        "(암호·보호 여부는 확인하지 않았습니다).")
            raise UnsupportedFormat("이 파일 형식은 아직 처리 경로가 없습니다.")
        gate = check_format(path, fmt, self.settings.drm_signatures)
        if not gate.passed:
            raise ParserError(gate.message or "파일 형식을 확인할 수 없습니다.", code=gate.code)
        if fmt in MODERN:
            return self._legacy(path, fmt, options, policies, output)
        if fmt in OOXML_FORMATS and parse_policy.chosen(options, "office_unseen") == "exclude":
            done = self._without_unseen(path, fmt, options, policies, output)
            if done is not None:
                return done
        unify = parse_policy.chosen(options, "symbol_forms") == "unify"
        if fmt in TEXT_FORMATS and path.stat().st_size >= STREAM_BYTES:
            parsed = self.parsers.text.write_to(path, fmt, _FormsWriter(output) if unify else output, options)
            warnings, locations, fidelity, ocr_enabled = [], [], None, None
        else:
            parsed, prepared, warnings = self._parse(path, fmt, options)
            markdown, locations, fidelity = parsed.markdown, list(parsed.locations), None
            warnings.extend(parsed.warnings)
            ocr_enabled = parsed.ocr_enabled
            if fmt in OOXML_FORMATS:
                markdown, extra, notes, fidelity, ocr_enabled, read = self._office(path, fmt, options, markdown, prepared, locations, ocr_enabled)
                if read:
                    parsed = replace(parsed, evidence={**(parsed.evidence or {}), "office_ocr": read})
                locations += extra
                warnings += notes
                if not markdown.strip():
                    raise ParserError("Office 본문·그림에서 글자를 추출하지 못했습니다. " + " ".join(warnings[:2]), code="no_text")
            if unify:
                markdown, locations = unify_result(markdown, locations)
            output.write(markdown)
        if fmt == "PDF" and not ocr_enabled:
            warnings.insert(0, PDF_OCR_WARNING)
        if (parsed.evidence or {}).get("unseen_kept"):
            policies = {**policies, "pdf_unseen": "include"}
        evidence = {**(parsed.evidence or {}), "policies": policies} if policies else parsed.evidence
        return Conversion(parsed.parser, parsed.parser_version, locations, warnings, evidence, fidelity, ocr_enabled)

    def _without_unseen(self, path: Path, fmt: str, options: dict, policies: dict, output: TextIO) -> Conversion | None:
        """바탕과 같은 색이라 보이지 않는 글을 지운 사본을 파싱한다. 지울 글이 없으면 None(원본을 그대로 파싱)."""
        with tempfile.TemporaryDirectory(prefix=WORK_PREFIX, dir=self.settings.work, ignore_cleanup_errors=True) as workdir:
            copy = Path(workdir) / f"seen.{fmt.lower()}"
            try:
                found = unseen_copy(path, copy, fmt)
            except Exception as exc:  # noqa: BLE001 — 서식을 읽지 못하면 원본 그대로 파싱한다
                logger.warning("Unseen text check skipped (%s)", type(exc).__name__)
                return None
            if not found:
                return None
            try:
                done = self.convert(copy, fmt, {**options, "office_unseen": "include"}, policies, output)
            except ParserError as exc:
                if exc.code != "no_text":
                    raise
                done = self.convert(path, fmt, {**options, "office_unseen": "include"}, {**policies, "office_unseen": "include"}, output)
                return replace(done, warnings=[notice("hidden-layer", "화면에 보이는 글자가 하나도 없는 문서입니다. 저장된 글자는 모두 바탕과 같은 색이고, 다른 글이 없어 빼지 않고 넣었습니다. "
                                                      "원본 화면에서 확인할 수 없는 글이니 쓰기 전에 문서의 출처를 확인하세요."), *done.warnings])
        return replace(done, warnings=[unseen_warning(found), *done.warnings], evidence={**(done.evidence or {}), "unseen": found[:EXAMPLES], "unseen_total": len(found)})

    def _legacy(self, path: Path, fmt: str, options: dict, policies: dict, output: TextIO) -> Conversion:
        """구형 Office(DOC·XLS·PPT): 새 형식 사본을 만들어 그 형식의 경로로 읽는다."""
        with tempfile.TemporaryDirectory(prefix=WORK_PREFIX, dir=self.settings.work, ignore_cleanup_errors=True) as workdir:
            copy = modern_copy(path, fmt, Path(workdir))
            done = self.convert(copy.path, copy.format, options, policies, output)
        notes = [*copy.notes, *macro_notes(path, workbook=fmt == "XLS", legacy=True)]
        return replace(done, warnings=[*notes, *done.warnings], evidence={**(done.evidence or {}), "read_as": copy.format})

    def _office(self, path: Path, fmt: str, options: dict, markdown: str, prepared: dict | None, locations: list,
                ocr_enabled: bool | None) -> tuple[str, list, list[str], dict | None, bool | None, dict | None]:
        """Office 원문 대조: 원본(파서 사본이 아니라)을 같은 파싱 설정으로 읽어 빠진 글자를 보충하고 손실을 경고한다.
        (최종 본문, 보충 줄 위치, 경고, 충실도 보고, OCR 적용 여부, 그림 OCR 통계)."""
        warnings: list[str] = []
        fidelity = read = None
        ocr = ModelOcr(self.settings, options=options)
        describe = wants_description(self.settings, options)
        pictures = PictureOcr(ocr, describe=describe) if ocr.configured else None
        if describe and not ocr.configured:
            warnings.append(DESCRIPTION_UNAVAILABLE)
        extra: list = []
        try:
            inventory = probe(path, fmt, pictures, policies=options)
            markdown, extra, notes, fidelity = assess(inventory, markdown, prepared, locations)
            warnings += notes
            if pictures:
                warnings += pictures.notes()
            read = ocr_evidence(inventory)
            if inventory["images"]["total"]:
                ocr_enabled = bool(pictures and pictures.applied)
        except Exception as exc:
            logger.warning("Fidelity check skipped (%s)", type(exc).__name__)
            warnings.append(FIDELITY_FAILED_WARNING)
        if fmt in WORKBOOKS or fmt in ("DOCX", "DOCM"):
            # 이름만 .xlsx·.docx로 바꾼 매크로 문서도 같은 경고를 받는다.
            warnings.extend(macro_notes(path, workbook=fmt in WORKBOOKS))
        return markdown, extra, warnings, fidelity, ocr_enabled, read

    def _run_parser(self, path: Path, fmt: str, options: dict | None):
        return self.parsers.parse(path, fmt, options) if options else self.parsers.parse(path, fmt)

    def _parse(self, path: Path, fmt: str, options: dict | None = None):
        """(파싱 결과, 사본 보정 통계 | None, 경고). 파싱 설정이 숨긴 내용을 넣으라면 그 표시를 지운 사본을 먼저 만든다."""
        if fmt not in OOXML_FORMATS:
            return self._run_parser(path, fmt, options), None, []
        check_archive(path)
        with tempfile.TemporaryDirectory(prefix=WORK_PREFIX, dir=self.settings.work, ignore_cleanup_errors=True) as workdir:
            revealed = Path(workdir) / ("revealed" + path.suffix.lower())
            notes = reveal_copy(path, revealed, fmt, options or {})
            base = revealed if notes else path
            if not self.settings.ooxml_prepare:
                return self._run_parser(base, fmt, options), None, notes
            target = prepared_copy_path(Path(workdir), fmt)
            try:
                stats = prepare_copy(base, target, fmt, only_if_changed=True)
            except Exception as exc:
                logger.warning("OOXML preparation skipped (%s)", type(exc).__name__)
                return self._run_parser(base, fmt, options), None, [*notes, PREPARE_FALLBACK_WARNING]
            if not stats.changed:
                return self._run_parser(base, fmt, options), stats.as_dict(), notes
            try:
                return self._run_parser(target, fmt, options), stats.as_dict(), notes
            except ParserError as exc:
                if exc.code == "parser_unavailable":
                    raise
                logger.warning("Prepared copy failed to parse; retrying the original (%s)", exc.code)
            return self._run_parser(base, fmt, options), None, [*notes, PREPARE_FALLBACK_WARNING]
