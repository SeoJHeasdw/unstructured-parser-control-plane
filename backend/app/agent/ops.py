"""작업 에이전트 도구의 실제 동작.

부르는 쪽은 도구 호출이 불안정할 수 있는 모델이다. 그래서 인자는 평평하게(필수 1개 이하) 받고 'D12'·'d-12'·'12'·파일 이름 같은
흔한 변형을 받아 주며, 응답은 평문으로 첫 줄에 판정, 둘째 줄에 다음 할 일을 쓴다.
"""
from collections import Counter
from datetime import datetime, timezone
import difflib
import fnmatch
from functools import lru_cache
import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import platform
import re
import secrets
import shutil
import threading
import time
import traceback
from typing import Callable
import unicodedata
from urllib.parse import urlencode

from app.agent import codes
from app.agent.client import Api, ApiError, ServerDown
from app.capacity import DiskFull, require_space
from app.filelock import try_lock, unlock
from app.folder_import import hidden, resolve_roots, root_candidates
from app.source_ledger import source_format

PROJECT = Path(__file__).resolve().parents[3]
APP_DIR = Path(__file__).resolve().parents[1]
# 한 번 읽기(read·source)에 돌려주는 글자 수. 이어 읽기는 line으로 한다. 사내 모델 문맥에 맞춰 DOCOPS_AGENT_READ_CHARS로 바꾼다.
READ_LIMIT = max(2000, min(60000, int(os.environ.get("DOCOPS_AGENT_READ_CHARS", "12000") or 12000)))
CALL_TEXT_LIMIT = 12000  # 호출 기록에 남기는 결과 글자 수(콘솔 '호출 기록'에서 펼쳐 본다)
REF_LIMIT = 3
WAIT_POLL_SECONDS = 2.0  # 처리만 기다릴 때 상태를 묻는 간격(등록할 파일이 있으면 0.2초)
UPLOADS_PER_ROUND = 100  # 한 회차에 등록하는 파일 수(회차 끝에 진행 상황을 저장한다)
LEDGER_RETRY_SECONDS = 60  # 공간 부족으로 멈춘 장부 반영을 다시 해 보는 간격
MAX_LOST = 3             # 같은 요청의 응답이 이만큼 끊기면 오류로 남긴다
LARGE_BATCH = 200        # 이보다 큰 묶음은 문서별 실행을 묻지 않고 요약한다
BACKGROUND_OVER = 50     # 이보다 큰 묶음은 끝날 때까지 붙잡지 않고 콘솔 서버에 맡긴다
TOUCHED_LIMIT = 200      # 호출 기록에 남기는 문서 수
HEARTBEAT_SECONDS = 30   # 콘솔 서버가 묶음을 이어받는다는 표시가 이보다 오래되면 직접 진행한다
PROGRESS_SECONDS = 2.0  # 진행 알림 간격. OpenCode의 MCP 요청 시간 제한 기본값(5초)보다 짧아야 한다.
FRESH_WAIT_SECONDS = 20.0  # 길게 기다릴 때 새로 끝난 문서가 생겨도 이만큼은 모아서 돌려준다
FRESH_LIMIT = 12
_TABLE_SEP = re.compile(r"^\s*\|(\s*:?-+:?\s*\|)+\s*$")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_DOC_REF = re.compile(r"(?:#|d\s*-?\s*)?(\d{1,6})", re.IGNORECASE)
_DOC_LIST = re.compile(r"^\s*((?:#|d\s*-?\s*)?\d{1,6})(\s*[, ]\s*(?:#|d\s*-?\s*)?\d{1,6})*\s*$", re.IGNORECASE)
_HEX_ID = re.compile(r"[0-9a-f]{32}")
_TRUE = {"true", "yes", "y", "1", "on", "예", "네", "응", "참"}


@dataclass
class Waiter:
    """MCP 요청 하나의 대기 조건."""
    notify: Callable[[str], None] | None = None  # 진행 알림을 보내면 요청 시간 제한을 다시 세는 클라이언트일 때만
    interrupted: Callable[[], bool] = lambda: False  # 다음 요청·취소·연결 끊김이 오면 True


class ToolError(Exception):
    def __init__(self, kind: str, message: str, hint: str = ""):
        super().__init__(message)
        self.kind = kind
        self.hint = hint


def _now() -> datetime:
    return datetime.now().astimezone()


def _iso(moment: datetime | None = None) -> str:
    return (moment or _now()).isoformat(timespec="seconds")


def _local(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone()


def _short_time(value: str | None) -> str:
    moment = _local(value)
    return moment.strftime("%m-%d %H:%M") if moment else "-"


def _seconds(ms: int | None) -> str:
    if ms is None:
        return "-"
    value = ms / 1000
    return f"{value:.1f}" if value < 10 else str(round(value))


def _size(value: int) -> str:
    for unit, scale in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if value >= scale:
            return f"{value / scale:.1f}{unit}"
    return f"{value}B"


def _on(value) -> str:
    return "켜짐" if value else "꺼짐"


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _refs(numbers: list[int]) -> str:
    numbers = sorted(set(numbers))
    shown = " ".join(f"D{n}" for n in numbers[:REF_LIMIT])
    return shown + (f" +{len(numbers) - REF_LIMIT}" if len(numbers) > REF_LIMIT else "")


def _matches_pattern(parts: tuple[str, ...], pattern: tuple[str, ...]) -> bool:
    @lru_cache(None)
    def match(i: int, j: int) -> bool:
        if j == len(pattern):
            return i == len(parts)
        if pattern[j] == "**":
            return match(i, j + 1) or (i < len(parts) and match(i + 1, j))
        return i < len(parts) and fnmatch.fnmatch(parts[i], pattern[j]) and match(i + 1, j + 1)
    return match(0, 0)


def build_id() -> str:
    """배포된 코드 판별용 6자리. 줄바꿈(CRLF/LF)과 무관하게 같은 소스면 같은 값이다."""
    digest = hashlib.sha256()
    for path in sorted(APP_DIR.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        digest.update(path.relative_to(APP_DIR).as_posix().encode("utf-8"))
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:6]


def as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    word = str(value).strip().lower()
    if value is None or word in ("false", "no", "n", "0", "off", "아니오", "아니요", "거짓"):
        return False
    if word in _TRUE:
        return True
    raise ToolError("bad-arg", "reparse는 true 또는 false를 넣으세요.")


def as_int(value) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ToolError("bad-arg", "쪽·줄 번호는 숫자여야 합니다.", "예: page=3, line=120")
    match = re.fullmatch(r"(?:p|page|slide|슬라이드|줄|행)?\s*(\d+)\s*(?:쪽|페이지|줄|행|번|번째|장)?", str(value).strip(), re.IGNORECASE)
    if not match or int(match[1]) < 1:
        raise ToolError("bad-arg", "1 이상의 정수를 넣으세요.")
    return int(match[1])


def as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return " ".join(as_text(item) for item in value)
    return str(value).strip()


class Store:
    """runtime/agent 아래 JSON 상태. 같은 PC에서 MCP 서버가 여럿 떠도 번호가 겹치지 않게 파일 잠금으로 묶는다."""

    def __init__(self, directory: Path):
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self._thread_lock = threading.RLock()
        self._local = threading.local()

    def _path(self, name: str) -> Path:
        return self.dir / f"{name}.json"

    def load(self, name: str, default):
        """기록이 없으면 default. 잠깐 읽지 못한 것을 없다고 보면 다음 저장이 기록을 지우므로, 다시 읽어 보고 안 되면 오류로 올린다."""
        for attempt in range(6):
            try:
                return json.loads(self._path(name).read_text(encoding="utf-8"))
            except FileNotFoundError:
                return default
            except ValueError:
                return default
            except OSError:
                if attempt == 5:
                    raise
                time.sleep(0.05 * (attempt + 1))

    def save(self, name: str, value) -> None:
        path = self._path(name)
        temp = path.with_suffix(f".{os.getpid()}.tmp")
        try:
            temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            for attempt in range(20):
                try:
                    os.replace(temp, path)
                    return
                except PermissionError:
                    if attempt == 19:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        finally:
            temp.unlink(missing_ok=True)

    @contextmanager
    def locked(self):
        """Serialize state changes across threads and processes, allowing nested calls."""
        with self._thread_lock:
            if getattr(self._local, "holding_lock", False):
                yield
                return
            with (self.dir / "agent.lock").open("a+") as handle:
                deadline = time.monotonic() + 10
                while True:
                    try:
                        try_lock(handle)
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise ToolError("busy", "작업 도구 상태 파일이 잠겨 있습니다. 잠시 뒤 다시 시도해 주세요.")
                        time.sleep(0.05)
                self._local.holding_lock = True
                try:
                    yield
                finally:
                    self._local.holding_lock = False
                    unlock(handle)

    def append_call(self, entry: dict) -> None:
        with (self.dir / "calls.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def calls(self, since: datetime | None) -> list[dict]:
        try:
            lines = (self.dir / "calls.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        result = []
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            moment = _local(entry.get("ts"))
            if since is None or (moment and moment >= since):
                result.append(entry)
        return result



def _basis_note(basis: dict | None) -> str:
    """원본 글자를 읽은 조건 한 줄: 어느 실행의 파싱 설정인지, 기록이 없어 그 전 동작으로 읽은 항목."""
    if not basis or not basis.get("run_id"):
        return " · 문서 기본 보기(추천 파싱 설정)"
    note = f" · 실행 {basis['run_id'][:6]}의 파싱 설정으로 읽음"
    if basis.get("legacy"):
        note += f"(기록 없는 {', '.join(basis['legacy'])}는 그 항목이 생기기 전 동작)"
    return note

class Ops:
    def __init__(self, runtime_dir: Path, runtime_id: str | None = None, roots: list[Path] | None = None,
                 wait_seconds: float | None = None, api: Api | None = None, server: bool = False):
        self.store = Store(runtime_dir / "agent")
        self.api = api or Api(runtime_id)
        self.roots, self.root_notes = self._roots(roots)
        # OpenCode의 MCP 요청 시간 제한 기본값이 5초다. 설정 없이도 시간 초과가 나지 않게 기본 대기는 4초로 두고,
        # 작업 폴더 설정(init-workspace)이 시간 제한을 늘리면서 이 값도 함께 늘린다.
        self.wait_seconds = wait_seconds if wait_seconds is not None else float(os.environ.get("DOCOPS_AGENT_WAIT_SECONDS", "4"))
        # 진행 알림으로 시간 제한을 늘리는 클라이언트(Waiter.notify)에서는 이만큼까지 한 번에 기다린다. 0이면 쓰지 않는다.
        self.long_wait_seconds = float(os.environ.get("DOCOPS_AGENT_LONG_WAIT_SECONDS", "300") or 0)
        self._waiter = Waiter()
        self._ticked = 0.0
        self._reported: dict[int, set[str]] = {}  # 묶음마다 '새로 끝난 문서'로 이미 알린 문서
        self.server = server  # 콘솔 서버 안에서 묶음을 이어 가는 작업자
        self._known: dict | None = None   # 이번 회차의 원본 경로 → 문서(registry.json)
        self._learned: dict = {}          # 이번 회차에 새로 안 것
        self._by_name: dict | None = None  # 이번 회차의 (이름, 크기) → 문서들
        self._batches_seen: tuple = (None, False)  # batches.json의 (시각·크기, 진행할 묶음이 있는지)
        self._pump_thread: threading.Thread | None = None
        self._pump_lock = threading.Lock()
        self._stop = threading.Event()
        self._last_call: tuple[str, float] | None = None
        self._parsers: dict | None = None
        self.build = build_id()
        # 이 연결(MCP 프로세스·CLI 실행)의 표식. 호출 기록을 연결별로 묶어 본다.
        self.session = secrets.token_hex(4)
        self._touched: list[str] = []          # 이번 호출이 다룬 문서 ID(호출 기록에 남긴다)
        self._sources: dict[tuple, dict] = {}   # 원본 글자((문서 ID, 실행 ID) → 단위 목록·불러온 단위). 실행마다 읽은 조건이 다르다.
        self._spots: dict[str, tuple[str, list[dict]]] = {}  # 자동 대조 결과(문서 ID → (실행 ID, 의심 지점))

    # ------------------------------------------------------------------ 기반
    @staticmethod
    def _roots(given: list[Path] | None) -> tuple[list[Path], list[str]]:
        # 화면의 '허용 폴더에서 가져오기'와 같은 규칙(app/folder_import.py)을 쓴다.
        if given is None:
            given, _ = root_candidates()
            # MCP starts in OpenCode/, the console starts in backend/. Resolve relative roots like the console.
            given = [APP_DIR.parent / path for path in given]
        return resolve_roots(given)

    def parsers(self, refresh: bool = False) -> dict:
        if self._parsers is None or refresh:
            self._parsers = self.api.get("/api/live/parsers")
        return self._parsers

    def documents(self) -> list[dict]:
        """D번호를 붙인 문서 목록(오래된 것부터). 번호는 서버가 매긴 문서 번호(seq)라 화면과 같다."""
        docs = list(reversed(self.api.get("/api/live/documents")["documents"]))
        if docs and all(doc.get("seq") for doc in docs):
            for doc in docs:
                doc["n"] = doc["seq"]
            return sorted(docs, key=lambda doc: doc["n"])
        # 문서 번호가 없는 이전 버전 서버: 작업 도구가 따로 매긴 번호를 쓴다.
        with self.store.locked():
            aliases = self.store.load("aliases", {"next": 1, "ids": {}})
            changed = False
            for doc in docs:
                if doc["id"] not in aliases["ids"]:
                    aliases["ids"][doc["id"]] = aliases["next"]
                    aliases["next"] += 1
                    changed = True
            if changed:
                self.store.save("aliases", aliases)
        for doc in docs:
            doc["n"] = aliases["ids"][doc["id"]]
        return docs

    def find_doc(self, ref) -> dict:
        doc = self._find_doc(ref)
        if doc["id"] not in self._touched:
            self._touched.append(doc["id"])
        return doc

    def _find_doc(self, ref) -> dict:
        text = as_text(ref)
        if not text:
            raise ToolError("bad-arg", "문서 번호가 비어 있습니다.", "예: id=\"D12\" (번호는 docs 로 확인)")
        docs = self.documents()
        if _HEX_ID.fullmatch(text.lower()):
            match = [doc for doc in docs if doc["id"] == text.lower()]
            if match:
                return match[0]
        number = _DOC_REF.fullmatch(text.replace(" ", ""))
        if number:
            n = int(number.group(1))
            match = [doc for doc in docs if doc["n"] == n]
            if match:
                return match[0]
            known = f"등록된 번호는 D1~D{max(d['n'] for d in docs)}입니다." if docs else "아직 등록된 문서가 없습니다."
            raise ToolError("not-found", f"D{n} 문서가 없습니다. {known}", "docs 로 목록을 보세요." if docs else "parse 로 먼저 파일을 등록하세요.")
        name = _nfc(text).casefold()
        exact = [doc for doc in docs if _nfc(doc["name"]).casefold() == name]
        partial = exact or [doc for doc in docs if name in _nfc(doc["name"]).casefold()]
        if len(partial) == 1:
            return partial[0]
        if partial:
            listed = ", ".join(f"D{doc['n']} {_clip(doc['name'], 30)}" for doc in partial[-5:])
            raise ToolError("bad-arg", f"'{text}'에 맞는 문서가 {len(partial)}개입니다: {listed}", "D번호 하나로 다시 불러 주세요.")
        raise ToolError("not-found", f"'{text}' 문서를 찾지 못했습니다.", "docs 로 D번호를 확인하세요.")

    def runs(self, doc_id: str) -> list[dict]:
        return self.api.get(f"/api/live/documents/{doc_id}/runs")["runs"]

    def run_detail(self, doc_id: str, run_id: str) -> dict:
        return self.api.get(f"/api/live/documents/{doc_id}/runs/{run_id}")

    def run_metrics(self, doc_id: str, run: dict) -> dict:
        """실행 결과 지표. 실행 결과는 바뀌지 않으므로 run_id로 영구 저장해 다시 받지 않는다."""
        with self.store.locked():
            cache = self.store.load("runs", {})
        if run["run_id"] in cache:
            return cache[run["run_id"]]
        detail = self.run_detail(doc_id, run["run_id"])
        markdown = detail["markdown"]
        lines = markdown.splitlines()
        metrics = {
            "chars": sum(1 for ch in markdown if not ch.isspace()),
            "lines": len(lines),
            "tables": sum(1 for line in lines if line.lstrip().startswith("|") and not _TABLE_SEP.match(line)),
            "numbers": len(_NUMBER.findall(markdown)),
            "broken": markdown.count("\ufffd"),
            "pages": max((loc.get("page") or 0 for loc in detail.get("locations", [])), default=0) or None,
            "sha": hashlib.sha256(markdown.encode("utf-8")).hexdigest()[:16],
            "warn": codes.warning_codes(detail.get("warnings", []), detail.get("fidelity"), detail.get("warning_codes")),
        }
        with self.store.locked():
            cache = self.store.load("runs", {})
            cache[run["run_id"]] = metrics
            self.store.save("runs", cache)
        return metrics

    def doc_view(self, doc: dict) -> dict:
        """판정에 필요한 정보: 최신 실행·직전 실행·경고 코드."""
        runs = self.runs(doc["id"]) if doc["status"] != "uploaded" else []
        latest = next((run for run in runs if run.get("is_latest")), runs[0] if runs else None)
        metrics = self.run_metrics(doc["id"], latest) if latest else None
        previous = next((run for run in runs if latest and run["run_id"] != latest["run_id"]), None)
        warn = metrics["warn"] if metrics and doc["status"] == "completed" else []
        return {"doc": doc, "runs": runs, "latest": latest, "metrics": metrics, "previous": previous,
                "warn": warn, "verdict": codes.verdict(doc["status"], warn, doc.get("error_code"), doc.get("format"))}

    # ------------------------------------------------------------------ 도구: status
    def status(self, check: str = "") -> str:
        if check:
            if check != "connection":
                raise ToolError("bad-arg", "check에는 connection을 넣거나 생략하세요.")
            health = self.api.get("/api/health")
            if health.get("status") != "ok" or health.get("live_processing") != "available":
                raise ToolError("api", "문서 콘솔의 상태 응답을 확인하지 못했습니다.")
            return f"DOCOPS-CHECK-{secrets.token_hex(6)}"
        lines = []
        try:
            parsers = self.parsers(refresh=True)
            server = f"{self.api.base}" + (" (지정한 API 주소)" if self.api.fixed else f" — {self.api.note}" if self.api.note else " (같은 저장소 확인)")
        except ServerDown as exc:
            raise ToolError("server-down", str(exc), "사용자에게 콘솔을 켜 달라고 요청하세요.") from None
        docs = self.documents()
        counts = Counter(doc["status"] for doc in docs)
        problems = list(self.root_notes)
        if not parsers["docling_installed"]:
            problems.append("Docling 미설치: Office 구조 파싱 제한. PDF 글자 층은 pdf-text 경로로 확인하세요.")
        elif not parsers["pdf_model_directory"] or parsers.get("pdf_models_ready") is False:
            problems.append("PDF 모델 없음: PDF는 글자 층으로 읽음(pdf-text, 표는 괘선과 글자 자리로 나눔·스캔 쪽은 OCR 모델 필요)")
        if not parsers["ocr_models_found"]:
            problems.append("OCR 모델 미연결: 스캔 쪽·이미지·문서 속 그림의 글자를 읽지 않음(콘솔 '모델 연결'에서 OCR 모델 설정)")
        if not self.roots:
            problems.append("허용 폴더 없음: opencode.json의 DOCOPS_AGENT_ROOTS 설정 필요")
        lines.append("결과: " + ("준비됨" if not problems else f"주의 {len(problems)}건"))
        lines.append("다음: 파싱한 문서는 verify(id=\"D번호\")로 원본과 대조하고, 사람이 볼 곳은 flag로 올리세요. 새 파일은 parse 로 파싱합니다."
                     if self.roots else "다음: 사용자에게 DOCOPS_AGENT_ROOTS(파일을 읽을 폴더) 설정을 요청하세요.")
        lines.append(f"서버: {server}")
        if parsers["ocr_models_found"]:
            general = (parsers.get("ocr_model") or {}).get("model_kind") == "general"
            label = "범용 비전 모델(시험용)" if general else "문서 OCR 모델"
            if vision := parsers.get("vision_model"):
                label += "(글자) + " + ("범용 비전 모델" if vision.get("model_kind") == "general" else "비전 모델") + "(도식·표)"
            lines.append(f"OCR 설정: {label} · 실제 응답은 콘솔의 OCR 확인에서 시험하세요.")
        lines += [f"주의: {problem}" for problem in problems]
        lines.append("허용 폴더: " + (" | ".join(str(root) for root in self.roots) or "없음"))
        lines.append("문서: 전체 {} (완료 {}, 실패 {}, 미지원 {}, 처리 중 {}, 미처리 {})".format(
            len(docs), counts["completed"], counts["failed"], counts["unsupported"], counts["processing"], counts["uploaded"]))
        batch = self._latest_batch()
        if batch:
            done = sum(1 for item in batch["items"] if item["state"] in ("done", "error"))
            lines.append(f"최근 묶음: B{batch['n']} {done}/{len(batch['items'])} " + ("끝남" if batch.get("finished") else "진행 중"))
        try:
            counts = self.api.get("/api/live/reviews", limit=1)["counts"]
            if counts:
                lines.append("검수 요청: " + ", ".join(f"{VERDICT_LABELS[key]} {counts[key]}" for key in VERDICT_LABELS if counts.get(key)))
        except (ApiError, KeyError, TypeError):
            pass  # 검수 요청 API가 없는 이전 서버
        lines.append(f"원본·결과 읽기: 한 번에 {READ_LIMIT:,}자, 쪽·시트·줄을 바꿔 가며 횟수 제한 없이 부를 수 있습니다.")
        lines.append(f"빌드: {self.build}  Python {platform.python_version()}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ 경로 해석
    def _inside(self, path: Path) -> bool:
        for root in self.roots:
            try:
                path.relative_to(root)
                return True
            except ValueError:
                continue
        return False

    def _clean_target(self, text: str) -> str:
        text = text.strip().strip("`").strip().strip("\"'“”‘’").strip()
        if os.name != "nt":
            text = text.replace("\\", "/")
        return text

    def _display(self, path: Path) -> str:
        """허용 폴더가 하나면 그 기준 상대 경로(짧게), 여럿이면 전체 경로."""
        if len(self.roots) == 1:
            try:
                return path.relative_to(self.roots[0]).as_posix()
            except ValueError:
                pass
        return str(path)

    def _path_exists(self, text: str) -> bool:
        path = Path(self._clean_target(text))
        return any((candidate.exists() for candidate in ([path] if path.is_absolute() else [root / path for root in self.roots])))

    def _allowed_file(self, path: Path, roots=None) -> bool:
        try:
            resolved = path.resolve()
            return any(path.is_relative_to(root) and resolved.is_relative_to(root) and
                       not any(hidden(part) for part in (*path.relative_to(root).parts, *resolved.relative_to(root).parts))
                       for root in (self.roots if roots is None else roots))
        except (OSError, RuntimeError):
            return False

    def _tick(self, message: str) -> None:
        """오래 걸리는 훑기 중에 클라이언트의 요청 시간 제한이 지나지 않게 진행 알림을 보낸다."""
        if self._waiter.notify and time.monotonic() - self._ticked >= PROGRESS_SECONDS:
            self._waiter.notify(message)
            self._ticked = time.monotonic()

    def _walk(self, folder: Path):
        count = 0
        for current, dirs, files in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if not hidden(d) and self._allowed_file(Path(current) / d))
            for name in sorted(files):
                count += 1
                self._tick(f"폴더 확인 중 {count:,}개")
                path = Path(current) / name
                if self._inside(path.resolve()):
                    yield path

    def resolve(self, target: str) -> tuple[list[Path], bool]:
        """파일·폴더의 실제 경로를 먼저 검사하고 존재하지 않을 때만 패턴으로 해석한다."""
        text = self._clean_target(target)
        if not text:
            raise ToolError("bad-arg", "target이 비어 있습니다.", EXAMPLES["parse"])
        if not self.roots:
            raise ToolError("outside", "파일을 읽을 허용 폴더가 설정되지 않았습니다.")
        path = Path(text).expanduser()
        if ".." in path.parts:
            raise ToolError("outside", "상위 폴더(..)를 포함한 경로입니다.", "허용 폴더 안의 전체 경로를 넣으세요.")
        candidates = [path] if path.is_absolute() else [root / path for root in self.roots]
        if path.is_absolute() and not self._inside(path):
            raise ToolError("outside", "허용 폴더 밖의 경로입니다.")
        existing = [candidate for candidate in candidates if candidate.exists()]
        if len(existing) > 1:
            raise ToolError("bad-arg", "여러 허용 폴더에 같은 경로가 있습니다.", "전체 경로를 지정하세요.")
        if existing:
            candidate = existing[0]
            if not self._allowed_file(candidate):
                raise ToolError("outside", "허용 폴더 밖이거나 숨김 경로입니다.")
            resolved = candidate.resolve()
            if resolved.is_dir():
                return list(self._walk(resolved)), True
            if resolved.is_file():
                return [resolved], False
            raise ToolError("bad-arg", "일반 파일 또는 폴더 경로를 넣으세요.")
        wildcard = any(ch in text for ch in "*?[")
        matches = set()
        if wildcard:
            # 고정 디렉터리 아래만 걷는다. 절대 패턴으로 허용 범위 밖을 스캔하지 않는다.
            split = next(i for i, part in enumerate(path.parts) if any(ch in part for ch in "*?["))
            base = Path(*path.parts[:split])
            pattern = path.parts[split:] if len(path.parts) > 1 else ("**", *path.parts)
            bases = [base] if path.is_absolute() else [root / base for root in self.roots]
            for folder in bases:
                if not self._allowed_file(folder):
                    raise ToolError("outside", "허용 폴더 밖이거나 숨김 경로입니다.")
                for file in self._walk(folder):
                    rel = file.relative_to(folder)
                    if _matches_pattern(rel.parts, pattern):
                        matches.add(file)
        elif len(path.parts) == 1:
            wanted = _nfc(path.name).casefold()
            matches = {f for root in self.roots for f in self._walk(root) if _nfc(f.name).casefold() == wanted}
        if not matches:
            raise ToolError("not-found", f"'{text}'를 허용 폴더에서 찾지 못했습니다.", "files 로 확인하세요.")
        if not wildcard and len(matches) > 1:
            raise ToolError("bad-arg", "같은 이름의 파일이 여러 개입니다: " + " | ".join(str(p) for p in sorted(matches)[:5]),
                            "전체 경로를 지정하세요.")
        return sorted(matches), wildcard

    def classify(self, files: list[Path], filtered: bool) -> tuple[list[Path], list[tuple[str, str]]]:
        supported = self.parsers()["routes"]
        keep, skipped = [], []
        for index, path in enumerate(files, 1):
            self._tick(f"파일 확인 중 {index:,}/{len(files):,}")
            if path.name.startswith("~$"):
                reason = "lock"
            elif not self._allowed_file(path) or not path.is_file():
                reason = "hidden"
            else:
                try:
                    size = path.stat().st_size
                except OSError:
                    reason = "unreadable"
                else:
                    reason = _skip_reason(path.name, size, supported if filtered else None)
            if reason:
                skipped.append((str(path), reason))
            else:
                keep.append(path)
        return keep, skipped

    def _skip_lines(self, skipped, call: str, *, offset: int = 0, preview: bool = False) -> list[str]:
        limit = 3 if preview else 30
        rows = skipped[offset:offset + limit]
        lines = []
        for path, reason in rows:
            name = _nfc(self._display(Path(path))).replace("\r", " ").replace("\n", " ")
            lines.append(f"- {name} — {_skip_label(reason)}")
        if preview:
            lines.append(f"건너뛴 파일 전체 보기: {call}")
        elif offset + limit < len(skipped):
            lines.append(f"다음 목록: {call[:-1]}, offset={offset + limit})")
        elif offset and not rows:
            lines.append(f"이 위치에 표시할 파일이 없습니다. 처음부터 보기: {call}")
        return lines

    def _batch_skips(self, batch: dict, offset: int = 0, *, preview: bool = False) -> list[str]:
        label = f"B{batch['n']}"
        if (batch.get("ledger") or {}).get("state") == "comparing":
            return [] if preview else [f'결과: {label} 비교 중입니다. 비교가 끝나면 files(batch="{label}")로 확인하세요.']
        count = sum(batch.get("skips", {}).values())
        if preview and not count:
            return []
        lines = [f"건너뜀 {count}개"] if preview else [f"결과: {label} 파싱 대상에서 건너뛴 파일 {count}개"]
        if not count:
            return lines
        if not set(batch.get("roots", [])).issubset(map(str, self.roots)):
            return [*lines, "묶음의 원래 폴더가 현재 허용 폴더에 없습니다."]
        call = f'files(batch="{label}")'
        skipped = batch.get("skip_files")
        ledger = batch.get("ledger") or {}
        if skipped is None and ledger.get("state") == "done":
            if preview:
                return [*lines, f"장부에서 건너뛴 파일 확인: {call}"]
            recovered = []
            try:
                for row in self._ledger_rows(ledger):
                    ext = Path(row["path"]).suffix.lstrip(".").lower() or "none"
                    code = "ext-" + ext if row.get("size") else "empty"
                    if code in batch["skips"]:
                        recovered.append((str(Path(ledger["path"]) / row["path"]), code))
            except ApiError as exc:
                if exc.status != 404:
                    raise
            else:
                if Counter(code for _, code in recovered) == batch["skips"]:
                    skipped = recovered
        if skipped is None:
            target = json.dumps(batch["target"], ensure_ascii=False)
            return [*lines, f'이 묶음에는 확인 가능한 파일명 기록이 없습니다. 현재 폴더 기준으로 보기: files(folder={target}, state="skipped")']
        return [*lines, *self._skip_lines(skipped, call, offset=offset, preview=preview)]

    # ------------------------------------------------------------------ 도구: files
    def files(self, folder: str = "", offset=0, state: str = "", batch: str = "") -> str:
        if isinstance(offset, bool) or not re.fullmatch(r"\d{1,8}", str(offset)):
            raise ToolError("bad-arg", "offset은 0 이상의 정수입니다.")
        offset = int(offset)
        if state not in ("", "ready", "skipped"):
            raise ToolError("bad-arg", 'state에는 ready 또는 skipped를 넣으세요.')
        if batch:
            if folder or state == "ready":
                raise ToolError("bad-arg", '묶음의 건너뜀은 folder 없이 files(batch="B번호")로 보세요.')
            return "\n".join(self._batch_skips(self._named_batch(batch), offset))
        if folder:
            paths, _ = self.resolve(folder)
        else:
            if not self.roots:
                raise ToolError("outside", "허용 폴더가 설정되지 않았습니다.", "사용자에게 DOCOPS_AGENT_ROOTS 설정을 요청하세요.")
            paths = list(dict.fromkeys(p for root in self.roots for p in self._walk(root)))
        keep, skipped = self.classify(paths, True)
        skips = Counter(code for _, code in skipped)
        scope = f"folder={json.dumps(folder, ensure_ascii=False)}, " if folder else ""
        skip_call = f'files({scope}state="skipped")'
        if state == "skipped":
            lines = [f"결과: 현재 폴더에서 건너뛴 파일 {len(skipped)}개"]
            lines.extend(self._skip_lines(skipped, skip_call, offset=offset))
            return "\n".join(lines)
        by_ext = Counter(source_format(path.name).lower() or "none" for path in keep)
        registry = self.store.load("registry", {})
        aliases = {doc["id"]: doc["n"] for doc in self.documents()} if registry else {}
        lines = [f"결과: 처리 가능한 파일 {len(keep)}개" + (f", 건너뜀 {len(skipped)}개" if skips else ""),
                 "다음: parse 에 파일·폴더 경로나 '*.pdf' 같은 패턴을 넣어 파싱하세요." if keep else "처리 가능한 파일이 없습니다.",
                 "형식: " + (" ".join(f"{ext}{count}" for ext, count in by_ext.most_common()) or "없음")]
        if len(self.roots) == 1:
            lines.append(f"폴더: {self.roots[0]} (아래 경로는 이 폴더 기준)")
        if skips:
            lines.append("건너뜀: " + " ".join(f"{code}{count}" for code, count in skips.most_common()))
            lines.extend(self._skip_lines(skipped, skip_call, preview=True))
        if keep:
            lines.append("처리 가능한 파일:")
        for path in keep[offset:offset + 30]:
            entry = registry.get(os.path.normcase(str(path)))
            mark = f"  [D{aliases[entry['doc']]}]" if entry and entry.get("doc") in aliases else ""
            lines.append(f"- {self._display(path)}  {_size(path.stat().st_size)}{mark}")
        if len(keep) > offset + 30:
            lines.append(f"처리 가능한 파일 다음 목록: files({scope}offset={offset + 30})")
        elif offset and offset >= len(keep):
            lines.append(f"이 위치에 표시할 파일이 없습니다. 처음부터 보기: files({scope}offset=0)")
        return "\n".join(lines)

    # ------------------------------------------------------------------ 도구: parse / wait
    def parse(self, target: str, reparse: bool = False) -> str:
        text = as_text(target)
        lowered = text.strip().lower()
        items, skipped, label, ledger, note, joining = [], [], text, None, "", False
        if lowered in ("failed", "fail", "실패", "실패한 문서"):
            docs = [doc for doc in self.documents() if doc["status"] in ("failed", "unsupported")]
            if not docs:
                return "결과: 실패한 문서가 없습니다.\n다음: docs 로 목록을 보거나 report 로 보고서를 만드세요."
            items = [{"path": None, "doc": doc["id"], "state": "pending", "note": ""} for doc in docs]
            reparse = True
        elif _DOC_LIST.match(text) and (re.search(r"[dD#]", text) or not self._path_exists(text)):
            numbers = [int(n) for n in re.findall(r"\d+", text)]
            docs = [self.find_doc(f"D{n}") for n in dict.fromkeys(numbers)]
            items = [{"path": None, "doc": doc["id"], "state": "pending", "note": ""} for doc in docs]
            reparse = True
        else:
            folder = self._folder(text)
            joining = folder is not None and self._active(label, reparse) is not None
            run = self._source_run(folder) if folder is not None and not joining else None
            if joining:
                pass  # 같은 요청의 묶음이 진행 중이면 아래에서 그 묶음을 이어 본다
            elif run and run["mode"] == "ledger":
                ledger = {"path": str(folder), "source": run["source"]["id"], "name": run["source"]["name"],
                          "scan": (run.get("scan") or {}).get("id"), "seq": (run.get("scan") or {}).get("seq"),
                          "state": "comparing", "tries": 0, "progress": {}, "waiting": run.get("waiting", "")}
            else:
                note = self._ledger_note(run) if run else ""
                files, filtered = self.resolve(text)
                keep, skipped = self.classify(files, filtered)
                if not keep:
                    target = json.dumps(text, ensure_ascii=False)
                    hint = f'files(folder={target}, state="skipped")'
                    detail = "\n".join(self._skip_lines(skipped, hint, preview=True)) if skipped else ""
                    raise ToolError("not-found", f"처리할 파일이 없습니다(건너뜀 {len(skipped)}개).\n{detail}")
                items = [{"path": str(path.resolve()), "doc": None, "state": "file", "note": ""} for path in keep]
        with self.store.locked():
            batches = self.store.load("batches", {"next": 1, "items": []})
            active = batch = self._active(label, reparse, batches)
            if active is None and not joining:
                batch = {"n": batches["next"], "target": label, "reparse": bool(reparse), "started": _iso(),
                         "finished": None, "roots": list(map(str, self.roots)), "skips": dict(Counter(code for _, code in skipped)),
                         "skip_files": skipped, "items": items, "error": ""}
                if ledger:
                    batch["ledger"] = ledger
                if note:
                    batch["note"] = note
                batches["next"] += 1
                recent = batches["items"][-49:]
                batches["items"] = [b for b in batches["items"][:-49] if not b.get("finished")] + recent + [batch]
                self.store.save("batches", batches)
        if batch is None:
            return self.parse(target, reparse)  # 이어 보려던 묶음이 그사이 끝났다: 처음부터 다시 판단한다
        self._ensure_pump()
        return self._await(batch["n"], started=True)

    def wait(self, batch: str = "") -> str:
        batch = self._named_batch(batch) if batch else self._latest_batch()
        if not batch:
            return "결과: 진행 중인 묶음이 없습니다.\n다음: parse 로 파싱을 시작하세요."
        if batch.get("finished"):
            return self._digest_text(batch, again=True)
        self._ensure_pump()
        return self._await(batch["n"], started=False)

    def _active(self, label: str, reparse, batches: dict | None = None) -> dict | None:
        batches = batches or self.store.load("batches", {"next": 1, "items": []})
        roots = list(map(str, self.roots))
        return next((b for b in reversed(batches["items"]) if not b.get("finished") and b["target"] == label
                     and b["reparse"] == bool(reparse) and b.get("roots") == roots), None)

    def _folder(self, text: str) -> Path | None:
        """target이 허용 폴더 안의 폴더 하나를 가리키면 그 폴더(패턴·파일·여러 후보는 None)."""
        clean = self._clean_target(text)
        path = Path(clean).expanduser() if clean else None
        if path is None or not self.roots or ".." in path.parts or any(ch in clean for ch in "*?["):
            return None
        candidates = [path] if path.is_absolute() else [root / path for root in self.roots]
        existing = [candidate for candidate in candidates if candidate.is_dir()]
        if len(existing) != 1 or not self._allowed_file(existing[0]):
            return None
        return existing[0].resolve()

    def _source_run(self, folder: Path) -> dict:
        """콘솔이 그 폴더의 원천을 찾거나 만들어 지난번과 비교한다. 장부를 쓸 수 없으면 mode가 off다."""
        try:
            reply = self.api.post("/api/live/sources/runs", {"path": str(folder)})
        except ApiError as exc:
            return {"mode": "off", "detail": exc.detail if exc.status == 400 else ""}
        if not isinstance(reply, dict) or reply.get("mode") not in ("ledger", "inside", "contains"):
            return {"mode": "off", "detail": ""}
        return reply

    @staticmethod
    def _ledger_note(run: dict) -> str:
        names = ", ".join(f"'{name}'" for name in run.get("sources", [])[:3])
        if run["mode"] == "inside":
            return f"원천 장부: 원천 {names} 폴더의 하위 폴더라 장부와 비교하지 않고 파싱합니다(원천 폴더 전체를 parse 하면 비교합니다)."
        if run["mode"] == "contains":
            return f"원천 장부: 원천 {names} 폴더를 품은 폴더라 장부와 비교하지 않고 파싱합니다(원천 폴더마다 parse 하면 비교합니다)."
        return f"원천 장부: 쓰지 않음 — {run['detail']}" if run.get("detail") else ""

    def _latest_batch(self) -> dict | None:
        batches = self.store.load("batches", {"items": []})["items"]
        unfinished = [batch for batch in batches if not batch.get("finished")]
        return (unfinished or batches or [None])[-1]

    def _named_batch(self, value: str) -> dict:
        match = re.fullmatch(r"[bB]?(\d+)", as_text(value))
        if not match:
            raise ToolError("bad-arg", "묶음 번호는 B12 형식으로 넣으세요.")
        batch = self._batch(int(match.group(1)))
        if not batch:
            raise ToolError("not-found", f"B{int(match.group(1))} 묶음 기록이 없습니다.")
        return batch

    def _batch(self, n: int) -> dict | None:
        return next((batch for batch in self.store.load("batches", {"items": []})["items"] if batch["n"] == n), None)

    def _await(self, n: int, started: bool) -> str:
        waiter = self._waiter
        first = self._batch(n)
        background = bool(first) and self._background(first)
        long = waiter.notify is not None and self.long_wait_seconds > 0 and not background
        begun = ticked = time.monotonic()
        wait = min(self.wait_seconds, 5) if background else self.wait_seconds  # 맡기고 나면 오래 붙잡지 않는다
        deadline = begun + (self.long_wait_seconds if long else wait)
        reported = self._reported.setdefault(n, set())
        while True:
            batch = self._batch(n)
            if batch is None:
                raise ToolError("internal", f"B{n} 묶음 기록을 찾지 못했습니다.")
            if batch.get("finished"):
                return self._digest_text(batch)
            now = time.monotonic()
            fresh = [item["doc"] for item in batch["items"]
                     if item["state"] == "done" and item.get("doc") and item["doc"] not in reported]
            if now >= deadline or waiter.interrupted() or (long and fresh and now - begun >= FRESH_WAIT_SECONDS):
                reported.update(fresh)
                return self._progress_text(batch, started, fresh)
            if long and now - ticked >= PROGRESS_SECONDS:
                done = sum(1 for item in batch["items"] if item["state"] in ("done", "error"))
                waiter.notify(f"B{n} 끝남 {done}/{len(batch['items'])}")
                ticked = now
            self._ensure_pump()
            time.sleep(0.25 if long else 0.5)

    def _progress_text(self, batch: dict, started: bool, fresh: list[str] | None = None) -> str:
        states = Counter(item["state"] for item in batch["items"])
        done = states["done"] + states["error"]
        label = f"B{batch['n']}"
        ledger = batch.get("ledger") or {}
        if ledger.get("state") == "comparing":
            lines = [f"결과: 진행 중 {label} — {self._ledger_progress(ledger)}"]
        else:
            lines = [f"결과: 진행 중 {label} — 전체 {len(batch['items'])}, 끝남 {done}, 처리 대기 {states['queued'] + states['pending']}, 등록 중 {states['file']}"]
        lines += self._ledger_lines(batch)
        lines += self._batch_skips(batch, preview=True)
        ready = self._fresh_line(fresh or [])
        if ready:
            lines.append(ready[0])
        if self._background(batch):
            lines.append(self._pace(batch, done))
            lines.append("상태: 콘솔 서버가 끝까지 이어서 처리합니다. OpenCode를 닫거나 퇴근해도 계속됩니다(콘솔 실행 창과 PC는 켜 두세요).")
            lines.append(f"다음: 지금 진행 상황을 사용자에게 알리고 여기서 멈추세요. 나중에 wait(batch='{label}')로 확인합니다.")
        else:
            lines.append("상태: 묶음이 아직 끝나지 않았습니다. 여기서 진행 상황만 보고하고 멈추면 남은 문서는 대조되지 않습니다.")
            if ready and ready[1]:
                lines.append(f"다음: 새로 끝난 문서를 verify(id=\"D{ready[1]}\")부터 대조하고(실패 문서는 doc 으로 원인 확인), "
                             f"그다음 wait(batch='{label}')를 다시 불러 묶음이 끝날 때까지 이어 가세요.")
            else:
                lines.append(f"다음: 곧바로 wait(batch='{label}')를 다시 부르세요. 사용자가 멈추라고 하지 않았다면 묶음이 끝날 때까지 반복합니다.")
        if batch.get("error"):
            lines.append(f"주의: {batch['error']}")
        if started and not self._background(batch):
            lines.append("참고: CLI 창이나 OpenCode 연결이 닫히면 다음 wait 호출이 남은 등록을 이어갑니다.")
        return "\n".join(lines)

    def server_runs_batches(self) -> bool:
        return time.time() - self.store.load("runner", {}).get("at", 0) < HEARTBEAT_SECONDS

    def _background(self, batch: dict) -> bool:
        ledger = batch.get("ledger") or {}
        size = (ledger.get("progress") or {}).get("files", 0) if ledger.get("state") == "comparing" else len(batch["items"])
        return size > BACKGROUND_OVER and self.server_runs_batches()

    def _pace(self, batch: dict, done: int) -> str:
        started = _local(batch.get("started"))
        if not started or not done:
            return "속도: 아직 끝난 문서가 없어 남은 시간을 알 수 없습니다."
        left = (_now() - started).total_seconds() / done * (len(batch["items"]) - done)
        text = f"{left / 3600:.1f}시간" if left >= 3600 else f"{max(1, round(left / 60))}분"
        return f"속도: 지금까지의 속도면 약 {text} 남았습니다(파일 크기에 따라 달라집니다)."

    def _fresh_line(self, ids: list[str]) -> tuple[str, int | None] | None:
        """새로 끝난 문서를 처리 결과별로 한 줄로. 처음 대조할 성공 문서 번호도 준다."""
        if not ids:
            return None
        docs = {doc["id"]: doc for doc in self.documents()}
        groups: dict[str, list[int]] = {}
        for doc_id in ids:
            doc = docs.get(doc_id)
            if doc is None:
                continue
            groups.setdefault(doc["status"], []).append(doc["n"])
            if doc_id not in self._touched:
                self._touched.append(doc_id)
        if not groups:
            return None
        words = {"completed": "처리됨", "failed": "실패", "unsupported": "미지원"}
        pieces = []
        for status, numbers in groups.items():
            numbers = sorted(numbers)
            shown = " ".join(f"D{n}" for n in numbers[:FRESH_LIMIT])
            pieces.append(f"{words.get(status, status)} {shown}" + (f" +{len(numbers) - FRESH_LIMIT}" if len(numbers) > FRESH_LIMIT else ""))
        first = min(groups.get("completed", []), default=None)
        return f"새로 끝난 문서 {sum(map(len, groups.values()))}건: " + " · ".join(pieces), first

    def _ensure_pump(self) -> None:
        if not self.server and self.server_runs_batches():
            return
        with self._pump_lock:
            if self._pump_thread and self._pump_thread.is_alive():
                return
            self._pump_thread = threading.Thread(target=self._pump, name="docops-agent-pump", daemon=True)
            self._pump_thread.start()

    def close(self) -> None:
        """CLI 종료나 MCP EOF에서 진행 중인 회차의 기록을 끝낸다."""
        self._stop.set()
        if self._pump_thread:
            self._pump_thread.join()

    def _pump(self) -> None:
        # 네트워크 요청을 하는 작업자는 runtime마다 한 명이다. 다른 연결도 상태 파일은 읽을 수 있다.
        while self.has_unfinished():
            delay = self.pump_once()
            if self._stop.wait(0.5 if delay is None else delay):
                return

    @staticmethod
    def _attempt(item: dict, unknown: str) -> dict:
        """요청을 보내기 전에 적는 상태. 회차가 끊기면 이 상태가 남아 다시 보내고, 거듭 끊기면 오류로 둔다.
        다시 보내도 같은 원본은 SHA-256으로 알아보고, 처리 요청은 처리 중이면 409다."""
        lost = item.get("lost", 0) + 1
        return {**item, "lost": lost, **({"state": "error", "note": unknown} if lost >= MAX_LOST else {})}

    def pump_once(self) -> float | None:
        """묶음을 한 회차 진행한다. 다음 회차까지의 시간(초), 다른 작업자가 맡고 있으면 None."""
        with (self.store.dir / "pump.lock").open("a+b") as owner:
            try:
                try_lock(owner)
            except OSError:
                return None
            try:
                return self._pump_once()
            except (ServerDown, ApiError, OSError, ToolError) as exc:
                self._mark_error(str(exc))
                return 3
            finally:
                unlock(owner)

    def has_unfinished(self) -> bool:
        """진행할 묶음이 있는지. 묶음 기록이 그대로면 다시 읽지 않는다(끝난 묶음의 항목까지 든 큰 파일이다)."""
        try:
            stat = (self.store.dir / "batches.json").stat()
        except OSError:
            return False
        stamp = stat.st_mtime_ns, stat.st_size, stat.st_ino
        if stamp != self._batches_seen[0]:
            self._batches_seen = stamp, any(not batch.get("finished") for batch in self.store.load("batches", {"items": []})["items"])
        return self._batches_seen[1]

    def _require_space(self, path: str) -> None:
        try:
            size = os.path.getsize(path)
        except OSError:
            return  # 등록할 때 '원본 파일이 없어짐'으로 남는다
        require_space(shutil.disk_usage(self.store.dir).free, size)

    def _pump_once(self) -> float:
        # 회차 도중 프로세스가 종료되면 POST 완료 여부가 불명확하다. 적어 둔 상태를 복구하고 다음 회차에 다시 판단한다.
        journal = self.store.dir / "pump.jsonl"
        with self.store.locked():
            batches = self.store.load("batches", {"items": []})
            active = {b["n"]: b for b in batches["items"] if not b.get("finished")}
            if journal.exists():
                with journal.open(encoding="utf-8") as handle:
                    for row in handle:
                        if not row.endswith("\n"):
                            break
                        number, index, item = json.loads(row)
                        items = active[number]["items"] if number in active else []
                        # 목록을 저장하기 전에 끊긴 기록은 버린다. 그 묶음은 장부에서 목록을 다시 받고, 이미 접수한 문서는 접수됨으로 읽힌다.
                        if index < len(items) and items[index]["path"] == item["path"] and (item["path"] or items[index]["doc"] == item["doc"]):
                            items[index] = item
                self.store.save("batches", batches)
                journal.unlink()
        if not active:
            return 1

        def snapshot() -> list:
            return [(batch["error"], batch["finished"], json.dumps(batch.get("ledger"), sort_keys=True), [item["state"] for item in batch["items"]])
                    for batch in active.values()]

        before = snapshot()
        self._known, self._learned, self._by_name = None, {}, None
        comparing = listed = False
        for batch in active.values():
            if (batch.get("ledger") or {}).get("state") == "comparing":
                self._ledger_step(batch)
                if batch["ledger"]["state"] == "comparing":
                    comparing = True
                elif batch["items"]:
                    listed = True
        if listed:  # 접수 기록(pump.jsonl)은 항목 번호로 적으므로 목록부터 저장한다
            self._save_batches(active)
        items = [item for batch in active.values() for item in batch["items"]]
        if any(item["state"] == "file" for item in items):
            docs = {doc["id"]: doc for doc in self.documents()}  # 등록할 파일이 있으면 같은 이름·크기 문서를 찾아야 한다
        else:  # 처리를 기다리기만 하면 그 문서들만 묻는다(문서가 많아도 전체 목록을 받지 않는다)
            docs = self._documents_by_id([item["doc"] for item in items if item["state"] in ("queued", "pending") and item.get("doc")])
        uploads, full, waiting = 0, False, ""
        with journal.open("a", encoding="utf-8") as handle:
            def record(number, index, item):
                handle.write(json.dumps([number, index, item], ensure_ascii=True) + "\n")
                handle.flush()

            for number, batch in active.items():
                batch["error"] = (batch.get("ledger") or {}).get("blocked", "")
                for index, item in enumerate(batch["items"]):
                    state = item["state"]
                    if state == "queued":
                        doc = docs.get(item["doc"])
                        if doc is None:
                            item.update(state="error", note="missing")
                        elif doc["status"] != "processing":
                            item["state"] = "done"
                        continue
                    if state == "file" and uploads < UPLOADS_PER_ROUND and not waiting:
                        try:
                            self._require_space(item["path"])
                        except DiskFull as exc:
                            waiting = str(exc)
                            batch["error"] = waiting
                            continue
                        record(number, index, self._attempt(item, "upload-unknown"))
                        self._register_item(item, batch, docs)  # 응답이 끊기면 회차를 접고 위에 적은 상태로 다시 한다
                        item.pop("lost", None)
                        uploads += 1
                        record(number, index, item)
                    if item["state"] == "pending" and not full:
                        record(number, index, self._attempt(item, "process-unknown"))
                        full = self._enqueue_item(item)
                        item.pop("lost", None)
                        if item["state"] == "queued" and item["doc"] in docs:
                            docs[item["doc"]]["status"] = "processing"
                        record(number, index, item)
                if all(i["state"] in ("done", "error") for i in batch["items"]) and (batch.get("ledger") or {}).get("state") != "comparing":
                    batch["finished"] = _iso()
        self._save_learned()
        changed = before != snapshot()
        if changed:
            self._save_batches(active)
        with self.store.locked():
            journal.unlink()
        if waiting:
            return 60
        if comparing:
            blocked = all((batch.get("ledger") or {}).get("blocked") for batch in active.values()
                          if (batch.get("ledger") or {}).get("state") == "comparing")
            return 5 if blocked else 0.5
        return 0.2 if uploads else min(10.0, max(WAIT_POLL_SECONDS, len(items) / 2000))

    def _save_batches(self, active: dict[int, dict]) -> None:
        with self.store.locked():
            batches = self.store.load("batches", {"items": []})
            batches["items"] = [active.get(b["n"], b) for b in batches["items"]]
            self.store.save("batches", batches)

    def _save_learned(self) -> None:
        if not self._learned:
            return
        with self.store.locked():
            registry = self.store.load("registry", {})
            registry.update(self._learned)
            self.store.save("registry", registry)
        self._learned, self._known = {}, None

    def _documents_by_id(self, ids: list[str]) -> dict[str, dict]:
        found: dict[str, dict] = {}
        wanted = dict.fromkeys(ids)
        ids = list(wanted)
        for start in range(0, len(ids), 200):  # 서버가 한 번에 받는 ID 수
            for doc in self.api.get("/api/live/documents", ids=",".join(ids[start:start + 200]))["documents"]:
                if doc["id"] in wanted:  # ids를 모르는 이전 서버는 전체 목록을 준다
                    found[doc["id"]] = doc
        return found

    def _mark_error(self, message: str) -> None:
        with self.store.locked():
            batches = self.store.load("batches", {"next": 1, "items": []})
            for batch in batches["items"]:
                if not batch.get("finished"):
                    batch["error"] = message
            self.store.save("batches", batches)

    def _matching_source(self, path: Path, candidates: list[dict], entry: dict | None):
        if not candidates:
            return None, None
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if entry and entry.get("sha256") == digest:
            known = next((d for d in candidates if d["id"] == entry.get("doc")), None)
            if known:
                return known, digest
        for candidate in candidates:
            if candidate.get("source_sha256") and candidate["source_sha256"] != digest:
                continue
            try:
                if self.api.source_digest(candidate["id"]) == digest:
                    return candidate, digest
            except ApiError as exc:
                if exc.status not in (404, 409):
                    raise
        return None, None

    def _register_item(self, item: dict, batch: dict, docs: dict) -> None:
        path = Path(item["path"])
        roots = [Path(root) for root in batch["roots"]] if "roots" in batch else self.roots
        if not self._allowed_file(path, roots):
            item.update(state="error", note="outside")
            return
        try:
            stat = path.stat()
        except OSError:
            item["state"], item["note"] = "error", "missing-file"
            return
        key = os.path.normcase(str(path))
        if self._known is None:
            self._known = self.store.load("registry", {})
        entry = self._learned.get(key) or self._known.get(key)
        if self._by_name is None:
            self._by_name = {}
            for existing in docs.values():
                self._by_name.setdefault((_nfc(existing["name"]), existing["size_bytes"]), []).append(existing)
        same_name = self._by_name.setdefault((_nfc(path.name), stat.st_size), [])
        candidates = same_name[::-1]
        try:
            doc, digest = self._matching_source(path, candidates, entry)
        except OSError:
            item["state"], item["note"] = "error", "read-fail"
            return
        except ApiError:
            item["state"], item["note"] = "error", "source-check"
            return
        reused = doc is not None
        if doc is None:
            try:
                doc = self.api.upload(path, path.name)
            except ApiError as exc:
                item["state"], item["note"] = "error", f"upload-{exc.status}"
                return
            except OSError:
                item["state"], item["note"] = "error", "read-fail"
                return
            docs[doc["id"]] = doc
            same_name.append(doc)
        self._learned[key] = {"doc": doc["id"], "sha256": digest}
        item["doc"], item["note"] = doc["id"], "reuse" if reused else "new"
        if reused and not batch["reparse"] and doc["status"] in ("completed", "failed", "unsupported"):
            item["state"] = "done"
        elif doc["status"] == "processing":
            item["state"], item["q"] = "queued", 0
        else:
            item["state"] = "pending"

    def _enqueue_item(self, item: dict) -> bool:
        """처리 요청. 대기열이 가득 차면 True(이번 회차에는 더 넣지 않는다)."""
        try:
            self.api.post(f"/api/live/documents/{item['doc']}/process")
        except ApiError as exc:
            if exc.status == 409:
                item["state"] = "queued"
                return False
            if exc.status == 503:
                return True
            item["state"], item["note"] = "error", "missing" if exc.status == 404 else f"process-{exc.status}"
            return False
        item["state"] = "queued"
        return False

    # ------------------------------------------------------------------ 원천 장부(폴더 parse)
    def _ledger_step(self, batch: dict) -> None:
        """콘솔이 폴더를 지난번과 비교·반영하는 동안 상태를 묻고, 반영이 끝나면 그 문서들로 묶음을 채운다."""
        ledger = batch["ledger"]
        if not ledger.get("scan"):
            run = self.api.post("/api/live/sources/runs", {"path": ledger["path"]})
            if run.get("mode") != "ledger":
                self._ledger_failed(batch, "원천 폴더 설정이 바뀌어 비교를 시작하지 못했습니다. parse 를 다시 부르세요.")
                return
            ledger.update(source=run["source"]["id"], name=run["source"]["name"], waiting=run.get("waiting", ""))
            if not run.get("scan"):
                return
            ledger.update(scan=run["scan"]["id"], seq=run["scan"]["seq"])
        base = f"/api/live/sources/{ledger['source']}"
        try:
            scan = self.api.get(f"{base}/scans/{ledger['scan']}")
        except ApiError as exc:
            if exc.status != 404:
                raise
            self._ledger_failed(batch, "원천이 지워져 비교를 이어 가지 못했습니다.")
            return
        state = scan["state"]
        if state in ("scanning", "applying"):
            progress = scan.get("progress") or {}
            ledger["progress"] = {key: progress.get(key, 0) for key in ("phase", "files", "files_done", "bytes", "bytes_done")}
            ledger["waiting"] = ""
            return
        if state == "ready" and scan.get("error") and time.time() < ledger.get("retry_at", 0):
            ledger["blocked"] = scan["error"]
            return
        ledger.pop("blocked", None)
        if state == "ready":  # 화면에서 시작한 비교를 이어받았거나, 서버가 반영 도중 다시 켜졌거나, 공간이 모자라 멈췄다
            ledger["retry_at"] = time.time() + LEDGER_RETRY_SECONDS
            alert = bool((scan.get("counts") or {}).get("missing_alert"))
            try:
                self.api.post(f"{base}/scans/{ledger['scan']}/apply", {"record_missing": not alert, "parse": False, "via": "agent"})
            except ApiError as exc:
                if exc.status not in (400, 409):
                    raise
                if self.api.get(f"{base}/scans/{ledger['scan']}")["state"] != "ready":
                    return  # 그사이 다른 쪽이 반영을 시작했다: 다음 회차에 결과를 본다
                if exc.status == 400:
                    self._ledger_failed(batch, exc.detail)
                elif self.api.get(base)["last_scan_id"] != scan["base_scan_id"]:
                    ledger["scan"] = None  # 다른 비교가 먼저 반영됐다: 다시 비교한다
            return
        if state in ("failed", "discarded"):
            ledger["tries"] = ledger.get("tries", 0) + 1
            if ledger["tries"] >= 3:
                self._ledger_failed(batch, f"비교가 {ledger['tries']}번 실패했습니다({scan.get('error') or state}).")
            else:
                ledger["scan"] = None
            return
        self._ledger_items(batch, scan)

    def _ledger_failed(self, batch: dict, message: str) -> None:
        batch["ledger"].update(state="failed", error=message)

    def _ledger_rows(self, ledger: dict):
        offset = 0
        while True:
            page = self.api.get(f"/api/live/sources/{ledger['source']}/scans/{ledger['scan']}/items", verdict="present", offset=offset, limit=500)
            yield from page["items"]
            offset += len(page["items"])
            if not page["items"] or offset >= page["total"]:
                break

    def _ledger_items(self, batch: dict, scan: dict) -> None:
        ledger, folder = batch["ledger"], Path(batch["ledger"]["path"])
        supported = set(self.parsers()["routes"])
        skipped, items, seen, unlinked = [], [], set(), 0
        for row in self._ledger_rows(ledger):
            doc_id = row.get("document_id")
            reason = _skip_reason(row["path"], row.get("size"), supported)
            if reason:
                skipped.append((str(folder / row["path"]), reason))
                continue
            if not doc_id:
                unlinked += 1
                continue
            path = str(folder / row["path"])
            self._learned[os.path.normcase(path)] = {"doc": doc_id, "sha256": row["sha256"]}
            if doc_id in seen:
                continue
            seen.add(doc_id)
            status = row.get("doc_status")
            item = {"path": path, "doc": doc_id, "state": "pending", "note": ""}
            if status == "processing":
                item.update(state="queued", q=0)
            elif not batch["reparse"] and status in ("completed", "failed", "unsupported"):
                item.update(state="done", note="reuse")
            items.append(item)
        counts = scan.get("counts") or {}
        ledger.update(state="done", progress={}, unlinked=unlinked, previous=scan.get("previous_present") or 0,
                      record_missing=bool((scan.get("options") or {}).get("record_missing")),
                      counts={verdict: counts.get(verdict, 0) for verdict in LEDGER_WORDS})
        batch["items"], batch["skip_files"] = items, skipped
        batch["skips"] = dict(Counter(code for _, code in skipped))

    @staticmethod
    def _ledger_lines(batch: dict) -> list[str]:
        lines = [batch["note"]] if batch.get("note") else []
        ledger = batch.get("ledger")
        if not ledger:
            return lines
        if ledger["state"] == "failed":
            return [*lines, f"원천 장부: 실패 — {ledger.get('error', '')} 사용자에게 알리고 콘솔 '원천 장부' 화면을 보게 하세요."]
        if ledger["state"] != "done":
            return lines
        counts = ledger["counts"]
        parts = ", ".join(f"{word} {counts[verdict]}" for verdict, word in LEDGER_WORDS.items() if counts.get(verdict))
        lines.append(f"원천 장부: '{ledger['name']}' 비교 #{ledger['seq']} — {parts or '파일 없음'}")
        missing = counts.get("missing", 0)
        if missing and ledger["record_missing"]:
            lines.append(f"사라짐: 지난번에 있던 파일 {missing}건을 장부에 삭제로 기록했습니다.")
        elif missing:
            share = round(missing * 100 / max(1, ledger["previous"]))
            lines.append(f"주의: 사라진 파일 {missing}건(지난번 {ledger['previous']}건의 {share}%)은 삭제로 기록하지 않았습니다. 덤프를 일부만 받았을 수 있습니다. "
                         "사용자에게 알리고, 콘솔 '원천 장부'에서 다시 비교해 확인한 뒤 반영하게 하세요.")
        if ledger.get("unlinked"):
            lines.append(f"주의: 문서함에 넣지 못한 파일 {ledger['unlinked']}건(비교한 뒤 바뀌었거나 읽을 수 없음). 콘솔 '원천 장부'의 비교 결과에서 사유를 보세요.")
        return lines

    @staticmethod
    def _ledger_progress(ledger: dict) -> str:
        if ledger.get("waiting"):
            return f"원천 '{ledger['name']}': 다른 원천 작업이 끝나기를 기다리는 중"
        progress = ledger.get("progress") or {}
        phase, done, total = progress.get("phase", "listing"), progress.get("files_done", 0), progress.get("files", 0)
        steps = {"listing": "파일 목록 만드는 중",
                 "hashing": f"원본 해시 {done:,}/{total:,}개({_size(progress.get('bytes_done', 0))}/{_size(progress.get('bytes', 0))})",
                 "matching": "문서함과 맞춰 보는 중", "importing": f"새 파일을 문서함에 복사 {done:,}/{total:,}개",
                 "recording": "장부에 기록하는 중"}
        return f"원천 '{ledger['name']}' 지난번과 비교 중: {steps.get(phase, phase)}"

    # ------------------------------------------------------------------ 묶음 요약
    def _digest_text(self, batch: dict, again: bool = False) -> str:
        ids = [item["doc"] for item in batch["items"] if item.get("doc") and item["state"] != "error"]
        errors = Counter(item["note"] for item in batch["items"] if item["state"] == "error")
        self._touched = list(dict.fromkeys([*self._touched, *ids]))
        text = self._batch_summary(f"B{batch['n']}", ids, Counter(batch.get("skips", {})), errors,
                                   reused=sum(1 for i in batch["items"] if i["note"] == "reuse"), again=again)
        extra = self._ledger_lines(batch) + self._batch_skips(batch, preview=True)
        if extra:
            lines = text.split("\n")
            text = "\n".join([*lines[:2], *extra, *lines[2:]])
        return text

    def _batch_summary(self, label: str, ids: list[str], skips: Counter, errors: Counter, reused: int = 0, *, again: bool = False) -> str:
        ids = list(dict.fromkeys(ids))
        if len(ids) > LARGE_BATCH:
            views = self._outcomes(ids)
        else:
            docs = {doc["id"]: doc for doc in self.documents()}
            views = [self.doc_view(docs[doc_id]) for doc_id in ids if doc_id in docs]
        containers = [v["doc"] for v in views if v["doc"]["format"] in ("ZIP", "EML", "MSG")]
        if containers and len(ids) <= LARGE_BATCH:
            containers = self.api.post("/api/live/batch-outcomes", {"ids": [d["id"] for d in containers]})["documents"]
        working = sum(d.get("working", 0) for d in containers)
        unread = sum(d.get("unread", 0) for d in containers) - working
        failed_inside = sum(d.get("failed_inside", 0) for d in containers)
        labels = {**VERDICT_WORDS, "ok": "상위 문서 처리 완료"} if working or unread else VERDICT_WORDS
        verdicts = Counter(view["verdict"] for view in views)
        bad = verdicts["fail"] + verdicts["unsup"]
        parts = [f"{VERDICT_WORDS[key]} {verdicts[key]}" for key in codes.VERDICTS if verdicts[key]]
        head = f"결과: {label} 끝 — {len(views)}건" + (f": {', '.join(parts)}" if parts else "")
        if reused:
            head += f" (이미 처리해 다시 하지 않은 문서 {reused}건 포함)"
        if verdicts["run"] or verdicts["new"]:
            head = f"결과: {label} — 아직 끝나지 않은 문서 {verdicts['run'] + verdicts['new']}건 포함(전체 {len(views)}건)"
        if working or unread:
            head = f"결과: {label} 상위 문서 {len(views)}건 · 내부 파일 "
            head += (f"처리 중 {working}건" if working else "처리 종료") + f" · 미열람 {unread}건"
            if failed_inside:
                head += f"(실패 {failed_inside}건 포함)"
            if bad or verdicts["warn"]:
                head += f" · 상위 실패·미지원 {bad}건 · 경고 {verdicts['warn']}건"
        if errors:
            head += f" / 등록·처리 요청 오류 {sum(errors.values())}건"
        lines = [head, "다음: 문서마다 verify(id=\"D번호\")로 원본과 대조하고, 의심 지점은 source·read로 같은 위치를 읽어 확인한 뒤 "
                       "사람이 눈으로 볼 곳을 flag로 올리세요. 경고·실패 문서부터 보세요."]
        if not views and skips and not errors:
            lines[1] = f'다음: files(batch="{label}")로 건너뛴 파일과 이유를 확인하세요.'
        if working:
            lines[1] = f'다음: 내부 파일 처리가 끝나면 wait(batch="{label}")로 다시 확인하세요.'
        elif unread:
            lines[1] = "다음: 문서함에서 첨부·ZIP 내부 파일의 미열람 이유와 처리 실패를 확인하세요."
        elif not bad and not verdicts["warn"] and views:
            lines.append("참고: 경고가 없어도 파싱 성공이 품질 보증은 아닙니다. verify로 원본과 대조해야 압니다.")
        by_format: dict[str, list[dict]] = {}
        for view in views:
            by_format.setdefault(view["doc"]["format"].lower() or "none", []).append(view)
        if by_format:
            pieces = []
            for fmt, group in sorted(by_format.items(), key=lambda pair: (-len(pair[1]), pair[0])):
                counts = Counter(view["verdict"] for view in group)
                timed = [view["latest"]["duration_ms"] for view in group if view["verdict"] in ("ok", "warn")
                         and view["latest"] and view["latest"].get("duration_ms") is not None]
                detail = ", ".join(f"{labels[key]} {counts[key]}" for key in codes.VERDICTS if counts[key])
                if timed:
                    detail += f", 평균 {_seconds(round(sum(timed) / len(timed)))}초"
                pieces.append(f"{fmt} {len(group)}건({detail})")
            lines.append("형식: " + " · ".join(pieces))
        fails: dict[str, list[int]] = {}
        warns: dict[str, list[int]] = {}
        for view in views:
            if view["verdict"] in ("fail", "unsup"):
                fails.setdefault(codes.error_code(view["doc"].get("error_code")), []).append(view["doc"]["n"])
            for code in dict.fromkeys(code for code, _ in view["warn"]):
                warns.setdefault(code, []).append(view["doc"]["n"])
        for title, grouped in (("실패", fails), ("경고", warns)):
            for code, numbers in sorted(grouped.items(), key=lambda pair: (-len(pair[1]), pair[0])):
                lines.append(f"{title}: {code} {len(numbers)}건 {_refs(numbers)} — {codes.MEANINGS.get(code, '코드 설명 없음: doc 으로 원문 경고를 보세요')}")
        empties = [view["doc"]["n"] for view in views if view["verdict"] == "empty"]
        if empties:
            lines.append(f"글자 없음: {len(empties)}건 {_refs(empties)} — {codes.MEANINGS['empty']}")
        if skips:
            lines.append("건너뜀: " + ", ".join(f"{_skip_label(code)} {count}"
                                             for code, count in skips.most_common()))
        if errors:
            lines.append("요청 오류: " + ", ".join(f"{code} {n}" for code, n in errors.most_common())
                         + " (등록·처리 응답이 끊겼거나 거절됨. 문서함과 실행 이력에서 반영 여부를 확인)")
        diff = self._diff_line(views)
        if diff:
            lines.append(diff)
        order = {"fail": 0, "unsup": 1, "warn": 2, "empty": 3, "run": 4, "new": 5, "ok": 6}
        listed = sorted(views, key=lambda view: (order.get(view["verdict"], 9), view["doc"]["n"]))
        if listed:
            lines.append(f"문서({len(listed)}건, 확인할 것부터):")
        for view in listed[:50]:
            doc = view["doc"]
            found = [codes.error_code(doc.get("error_code"))] if view["verdict"] in ("fail", "unsup") else list(dict.fromkeys(c for c, _ in view["warn"]))
            lines.append(f"D{doc['n']} {doc['format'].lower()} {labels.get(view['verdict'], view['verdict'])}"
                         + (f"({','.join(found)})" if found else "") + f" · {_clip(doc['name'], 50)}")
        if len(listed) > 50:
            lines.append(f"… 외 {len(listed) - 50}건은 docs 로 보세요.")
        if again:
            lines.insert(0, "참고: 지금 문서 상태로 다시 요약했습니다." if working else "참고: 이미 끝난 묶음입니다. 지금 문서 상태로 다시 요약했습니다.")
        return "\n".join(lines)

    def _outcomes(self, ids: list[str]) -> list[dict]:
        """문서가 많은 묶음: 문서마다 실행을 읽지 않고 상태와 경고 코드만 한 번에 받는다(이전 실행 비교·평균 시간은 없다)."""
        views = []
        for doc in self.api.post("/api/live/batch-outcomes", {"ids": ids})["documents"]:
            doc["n"] = doc["seq"]
            warn = [(code, "") for code in doc.pop("warning_codes") or []] if doc["status"] == "completed" else []
            views.append({"doc": doc, "latest": None, "metrics": None, "previous": None, "warn": warn,
                          "verdict": codes.verdict(doc["status"], warn, doc.get("error_code"), doc["format"])})
        return views

    def _diff_line(self, views: list[dict]) -> str:
        compared, changes = 0, []
        for view in views:
            if not (view["previous"] and view["metrics"] and view["verdict"] in ("ok", "warn")):
                continue
            old = self.run_metrics(view["doc"]["id"], view["previous"])
            new = view["metrics"]
            compared += 1
            if old["sha"] == new["sha"] and old["warn"] == new["warn"]:
                continue
            changes.append((self._delta_score(old, new), view["doc"]["n"], self._delta(old, new)))
        if not compared:
            return ""
        changes.sort(reverse=True)
        line = f"이전 실행과 비교: {compared}건 중 같음 {compared - len(changes)}, 바뀜 {len(changes)}"
        if changes:
            line += " (" + " / ".join(f"D{n} {delta}" for _, n, delta in changes[:REF_LIMIT]) + ")"
        return line

    @staticmethod
    def _delta_score(old: dict, new: dict) -> float:
        base = max(old["chars"], 1)
        return abs(new["chars"] - old["chars"]) / base + abs(new["tables"] - old["tables"]) / max(old["tables"], 1)

    @staticmethod
    def _delta(old: dict, new: dict) -> str:
        parts = []
        if new["chars"] != old["chars"]:
            pct = (new["chars"] - old["chars"]) * 100 / max(old["chars"], 1)
            parts.append(f"글자{pct:+.0f}%" if abs(pct) >= 1 else f"글자{new['chars'] - old['chars']:+d}")
        for key, short in (("tables", "표 행"), ("numbers", "숫자"), ("broken", "깨진 글자")):
            if new[key] != old[key]:
                parts.append(f"{short}{new[key] - old[key]:+d}")
        old_warn, new_warn = {c for c, _ in old["warn"]}, {c for c, _ in new["warn"]}
        if old_warn != new_warn:
            parts.append("경고" + "".join(f" -{c}" for c in sorted(old_warn - new_warn)) + "".join(f" +{c}" for c in sorted(new_warn - old_warn)))
        return " ".join(parts) or "서식만 다름"

    # ------------------------------------------------------------------ 콘솔 링크
    def link(self, doc: dict, **where) -> str:
        """콘솔의 원문 대조 화면 주소. 사람이 눌러 그 위치(쪽·시트·셀·결과 줄)를 바로 연다."""
        try:
            base = self.api.base or self.api.discover()
        except ServerDown:
            base = "http://127.0.0.1:8000"
        query = {"view": "live", "doc": doc["id"], "review": "source"}
        query.update({key: str(value) for key, value in where.items() if value not in (None, "")})
        return f"{base}/?{urlencode(query)}"

    # ------------------------------------------------------------------ 도구: docs / doc
    def docs(self, state: str = "all", before: str = "") -> str:
        state = (as_text(state) or "all").lower()
        aliases = {"성공": "ok", "경고": "warn", "실패": "fail", "전체": "all", "failed": "fail", "completed": "ok", "warning": "warn"}
        state = aliases.get(state, state)
        if state not in ("all", *codes.VERDICTS):
            raise ToolError("bad-arg", f"state는 all, {', '.join(codes.VERDICTS)} 중 하나입니다(받은 값: {state}).", "예: state=\"fail\"")
        docs = list(reversed(self.documents()))
        if before:
            cursor = _DOC_REF.fullmatch(as_text(before))
            if not cursor:
                raise ToolError("bad-arg", "before에는 마지막으로 본 문서 번호를 넣으세요. 예: D41")
            docs = [d for d in docs if d["n"] < int(cursor[1])]
        views = []
        for doc in docs:
            view = self.doc_view(doc) if doc["status"] == "completed" else {"doc": doc, "warn": [], "verdict": codes.verdict(doc["status"], None, doc.get("error_code"), doc.get("format"))}
            if state == "all" or view["verdict"] == state:
                views.append(view)
            if len(views) >= 40:
                break
        if not views:
            return f"결과: '{state}' 문서가 없습니다.\n다음: parse 로 파싱하거나 state=all 로 전체를 보세요."
        lines = [f"결과: 문서 {len(views)}건 표시 (최근 것부터" + (", 최대 40건)" if len(views) >= 40 else ")"),
                 "다음: 문서를 확인하려면 verify 에 D번호를 넣어 원본과 대조하세요. 상태·경고 원문은 doc 으로 봅니다."]
        seen: dict[str, None] = {}
        for view in views:
            doc = view["doc"]
            found = [codes.error_code(doc.get("error_code"))] if view["verdict"] in ("fail", "unsup") else list(dict.fromkeys(c for c, _ in view["warn"]))
            seen.update(dict.fromkeys(found))
            code = ",".join(found)
            lines.append(f"D{doc['n']} {doc['format'].lower()} {view['verdict']}{(' ' + code) if code else ''}  {_size(doc['size_bytes'])}  {_clip(doc['name'], 40)}")
        if len(views) == 40 and docs[-1]["n"] < views[-1]["doc"]["n"]:
            lines.append(f"다음 목록: 같은 state에 before=D{views[-1]['doc']['n']}을 넣으세요.")
        lines += [f"설명: {code} — {codes.MEANINGS.get(code, '코드표 참고')}" for code in seen]
        return "\n".join(lines)

    def doc(self, id: str) -> str:  # noqa: A002 — 도구 인자 이름
        doc = self.find_doc(id)
        view = self.doc_view(doc)
        latest, metrics = view["latest"], view["metrics"]
        verdict = view["verdict"]
        title = {"ok": "경고 없음", "warn": "경고 있음", "empty": "글자 없음", "fail": "실패", "unsup": "미지원 형식", "run": "처리 중", "new": "아직 파싱 안 함"}[verdict]
        lines = [f"결과: D{doc['n']} {title}" + (f" ({codes.error_code(doc.get('error_code'))})" if verdict in ("fail", "unsup") else ""),
                 {"empty": "다음: 글자 없는 사진인지 사람이 원본을 봐야 합니다. flag 로 원문 대조를 요청하세요.",
                  "fail": "다음: 원인을 사용자에게 그대로 전하세요. 고칠 수 있는 원인이면 사용자가 파일을 바꾼 뒤 parse 로 다시 시도합니다.",
                  "unsup": "다음: 처리 경로가 없는 형식입니다. 사용자에게 알리세요.",
                  "warn": f"다음: verify(id=\"D{doc['n']}\")로 원본과 대조해 경고 위치를 확인하세요.",
                  "run": "다음: wait 로 끝날 때까지 기다리세요.",
                  "new": f"다음: parse 에 target=\"D{doc['n']}\" 을 넣어 파싱하세요."}.get(verdict, f"다음: verify(id=\"D{doc['n']}\")로 원본과 대조하세요."),
                 f"이름: {doc['name']}  형식 {doc['format']}  크기 {_size(doc['size_bytes'])}"]
        if doc.get("error"):
            lines.append(f"원인: {doc['error']}")
        if latest:
            stale = " — 지금 보이는 결과는 이전 성공본(is_stale)" if doc["status"] != "completed" else ""
            lines.append(f"마지막 성공 실행: {_short_time(latest.get('completed_at'))} {latest.get('parser')} {latest.get('parser_version')} "
                         f"OCR {'켜짐' if latest.get('ocr_enabled') else '꺼짐/해당 없음'} {_seconds(latest.get('duration_ms'))}s, 성공 실행 {len(view['runs'])}회{stale}")
            lines.append(f"본문: 글자 {metrics['chars']:,} 줄 {metrics['lines']:,} 표 행 {metrics['tables']:,} 숫자 {metrics['numbers']:,}"
                         + (f" 쪽 {metrics['pages']}" if metrics["pages"] else "") + (f" 깨진 글자 {metrics['broken']}" if metrics["broken"] else ""))
        if view["warn"] or (metrics and doc["status"] != "completed" and metrics["warn"]):
            detail = self.run_detail(doc["id"], latest["run_id"])
            for (code, extra), text in zip(codes.warning_codes(detail["warnings"], detail.get("fidelity"), detail.get("warning_codes")), detail["warnings"]):
                lines.append(f"경고 {code}{(' ' + extra) if extra else ''}: {_clip(text, 160)}")
        history = self.api.get(f"/api/live/documents/{doc['id']}/history")["history"][-3:]
        for entry in history:
            lines.append(f"이력: {_short_time(entry['created_at'])} {entry['status']} {_clip(entry['message'], 60)}")
        if latest:
            lines.append(f"원문 대조: {self.link(doc)}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ 도구: read(파싱 결과) / source(원본)
    def read(self, id: str, page=None, sheet: str = "", find: str = "", line=None) -> str:
        doc = self.find_doc(id)
        runs = self.runs(doc["id"])
        latest = next((run for run in runs if run.get("is_latest")), runs[0] if runs else None)
        if not latest:
            raise ToolError("not-found", f"D{doc['n']}에는 성공한 파싱 결과가 없습니다(상태: {doc['status']}).", f"doc 에 D{doc['n']} 을 넣어 원인을 보세요.")
        detail = self.run_detail(doc["id"], latest["run_id"])
        lines = detail["markdown"].splitlines()
        page, sheet, find, start = as_int(page), as_text(sheet), as_text(find), as_int(line)
        if sum(bool(key) for key in (page, sheet, find)) > 1:
            raise ToolError("bad-arg", "page, sheet, find 중 하나만 선택하세요.")
        stale = " (이전 성공본: 지금 재처리 중이거나 마지막 처리가 실패함)" if doc["status"] != "completed" else ""
        if find:
            pattern = re.compile(re.escape(find), re.IGNORECASE)
            hits = [i for i, text in enumerate(lines) if pattern.search(text)]
            if not hits:
                return f"결과: D{doc['n']} 결과 본문에 '{find}'가 없습니다{stale}.\n다음: 원본에 있는지 source(id=\"D{doc['n']}\", find=\"{find}\")로 확인하세요. 원본에만 있으면 파서가 놓친 것입니다."
            out = [f"결과: D{doc['n']} 결과 본문에서 '{find}' {len(hits)}곳{stale}",
                   f"다음: 같은 글을 원본에서 source(id=\"D{doc['n']}\", find=\"{find}\")로 찾아 비교하세요. 줄 주변은 line=줄번호로 읽습니다."]
            used = 0
            for index in hits:
                text = lines[index]
                match = pattern.search(text)
                begin = max(0, match.start() - 80)
                chunk = f"{index + 1}: " + ("…" if begin else "") + _clip(text[begin:], 400)
                used += len(chunk)
                if used > READ_LIMIT:
                    out.append(f"… 나머지 {len(hits) - (len(out) - 2)}곳 생략. 더 좁은 글자로 찾으세요.")
                    break
                out.append(chunk)
            return "\n".join(out)
        if page is not None or sheet:
            key, value = ("page", page) if page is not None else ("sheet", sheet)
            spans = [loc for loc in detail["locations"] if loc.get(key) == value or (key == "sheet" and str(loc.get("sheet", "")).casefold() == sheet.casefold())]
            if not spans:
                known = sorted({loc.get(key) for loc in detail["locations"] if loc.get(key) is not None}, key=str)
                listed = ", ".join(map(str, known[:30])) or "위치 정보 없음(이 결과는 쪽·시트 위치가 기록되지 않았습니다. line 으로 줄 번호를 지정해 읽으세요)"
                raise ToolError("not-found", f"D{doc['n']} 결과에서 {key}={value} 위치를 찾지 못했습니다. 있는 값: {listed}", "있는 값 중 하나로 다시 부르세요.")
            ranges = []
            for loc in sorted(spans, key=lambda loc: loc["start_line"]):
                first, last = max(1, loc["start_line"]), min(len(lines), loc["end_line"])
                if first > last:
                    continue
                if ranges and first <= ranges[-1][1] + 1:
                    ranges[-1] = (ranges[-1][0], max(last, ranges[-1][1]))
                else:
                    ranges.append((first, last))
            label = ("슬라이드" if doc["format"] in ("PPTX", "PPTM", "PPT") else "쪽") + f" {value}" if key == "page" else f"시트 {value}"
            numbers_ = [n for first, last in ranges for n in range(first, last + 1)]
            if start:
                numbers_ = [n for n in numbers_ if n >= start]
        else:
            first = start or 1
            numbers_ = list(range(first, len(lines) + 1))
            label = "앞부분" if first == 1 else f"줄 {first}부터"
        body, used, last_shown = [], 0, None
        for number in numbers_:
            text = lines[number - 1]
            if not text.strip():
                last_shown = number
                continue  # 빈 줄은 줄 번호만 건너뛴다(글자 예산을 아낀다)
            row = f"{number}: {text}"
            if used + len(row) + 1 > READ_LIMIT and body:
                break
            body.append(row if len(row) <= READ_LIMIT else row[:READ_LIMIT] + "…")
            used += len(row) + 1
            last_shown = number
        remaining = [n for n in numbers_ if last_shown is not None and n > last_shown]
        tail = []
        if remaining:
            tail.append(f"… 이어 읽기: read(id=\"D{doc['n']}\"" + (f", page={page}" if page is not None else f", sheet=\"{sheet}\"" if sheet else "")
                        + f", line={remaining[0]}) — 남은 줄 {len(remaining):,}")
        where = f"줄 {numbers_[0]}-{last_shown}" if numbers_ and last_shown else "표시할 줄 없음"
        return "\n".join([f"결과: D{doc['n']} 파싱 결과 {label} · {where} (전체 {len(lines)}줄){stale}",
                          "다음: 같은 위치의 원본은 source 로 읽어 비교하세요(쪽은 page, 시트는 sheet). 줄 앞 숫자는 결과 줄 번호입니다(flag의 line).",
                          *body, *tail])

    def _source_index(self, doc: dict) -> dict:
        """read 가 읽는 실행(마지막 성공본)을 만든 파싱 설정으로 읽은 원본 글자. 성공 실행이 없으면 문서 기본 보기."""
        runs = self.runs(doc["id"])
        latest = next((run for run in runs if run.get("is_latest")), runs[0] if runs else None)
        run = latest["run_id"] if latest else None
        cached = self._sources.get((doc["id"], run))
        if cached is None:
            try:
                index = self.api.get(f"/api/live/documents/{doc['id']}/source-text", run=run)
            except ApiError as exc:
                if exc.status == 409:
                    raise ToolError("no-source", exc.detail, f"원본 글자를 직접 읽을 수 없으면 flag(id=\"D{doc['n']}\", note=\"…\")로 사람에게 원문 대조를 요청하세요.") from None
                raise
            cached = {"index": index, "units": {}, "run": run}
            self._sources[(doc["id"], run)] = cached
            while len(self._sources) > 4:
                self._sources.pop(next(iter(self._sources)))
        return cached

    def _source_unit(self, doc: dict, key: str) -> dict:
        cached = self._source_index(doc)
        if key not in cached["units"]:
            cached["units"][key] = self.api.get(f"/api/live/documents/{doc['id']}/source-text", unit=key, run=cached["run"])["unit"]
        return cached["units"][key]

    def source(self, id: str, page=None, sheet: str = "", line=None, find: str = "") -> str:
        doc = self.find_doc(id)
        page, sheet, find, start = as_int(page), as_text(sheet), as_text(find), as_int(line)
        if sum(bool(key) for key in (page, sheet, find)) > 1:
            raise ToolError("bad-arg", "page, sheet, find 중 하나만 선택하세요.")
        cached = self._source_index(doc)
        index = cached["index"]
        units = index["units"]
        method = index.get("method", "원본") + _basis_note(index.get("basis"))
        if find:
            hits = self.api.get(f"/api/live/documents/{doc['id']}/source-text", find=find, run=cached["run"])["hits"]
            if not hits:
                return f"결과: D{doc['n']} 원본에 '{find}'가 없습니다 — {method}\n다음: 결과에만 있다면 파서가 만든 글(OCR·보충 등)인지 read 로 확인하세요."
            out = [f"결과: D{doc['n']} 원본에서 '{find}' {len(hits)}곳" + (" (앞 50곳)" if len(hits) >= 50 else "") + f" — {method}",
                   "다음: 그 위치의 파싱 결과는 read 에 같은 page·sheet를 넣어 읽어 비교하세요."]
            used = 0
            for hit in hits:
                row = f"[{hit['ref']}] {_clip(hit['text'], 400)}"
                used += len(row)
                if used > READ_LIMIT:
                    out.append("… 나머지는 더 좁은 글자로 찾으세요.")
                    break
                out.append(row)
            return "\n".join(out)
        if page is not None:
            unit = next((u for u in units if u.get("page") == page), None)
            if unit is None:
                pages = [u["page"] for u in units if u.get("page")]
                known = f"있는 범위: {min(pages)}~{max(pages)}" if pages else "이 형식에는 쪽 구분이 없습니다(sheet 또는 line으로 읽으세요)"
                raise ToolError("not-found", f"D{doc['n']} 원본에 {page}쪽이 없습니다. {known}", "있는 번호로 다시 부르세요.")
        elif sheet:
            unit = next((u for u in units if (u.get("sheet") or "").casefold() == sheet.casefold()), None)
            if unit is None:
                names = ", ".join(u["sheet"] for u in units if u.get("sheet")) or "시트 없음"
                raise ToolError("not-found", f"D{doc['n']} 원본에 '{sheet}' 시트가 없습니다. 있는 시트: {names}", "있는 이름으로 다시 부르세요.")
        else:
            unit = next((u for u in units if u.get("lines")), units[0] if units else None)
            if unit is None:
                return f"결과: D{doc['n']} 원본에 읽을 글자가 없습니다 — {method}\n다음: flag 로 사람에게 원문 대조를 요청하세요."
        data = self._source_unit(doc, unit["key"])
        rows = data["lines"]
        heading = [f"결과: D{doc['n']} 원본 {data['label']} — {method}"]
        if data.get("note"):
            heading.append(f"주의: {data['note']}")
        if data["kind"] == "scan":
            pair = f", page={data['page']}" if data.get("page") else ""
            return "\n".join(heading + [f"다음: 원본 글자 층이 없어 직접 대조할 수 없습니다. 결과(read(id=\"D{doc['n']}\"{pair}))는 OCR이 읽은 것이므로 "
                                        f"flag(id=\"D{doc['n']}\"{pair}, note=\"…\")로 사람에게 원본 그림과 대조를 요청하세요."])
        if not rows:
            return "\n".join(heading + ["다음: 이 단위에는 글자가 없습니다. 다른 쪽·시트를 보세요."])
        first = 1
        if start:
            if data.get("sheet"):
                first = next((i for i, row in enumerate(rows, 1) if (row.get("row") or 0) >= start), len(rows) + 1)
            else:
                first = start
        prefixes = (data["label"] + " · ", data["label"] + " ")
        body, used, last = [], 0, first - 1
        for position in range(first, len(rows) + 1):
            row = rows[position - 1]
            ref = next((row["ref"][len(prefix):] for prefix in prefixes if row["ref"].startswith(prefix)), row["ref"])
            text = f"{ref}: {row['text']}"
            if used + len(text) + 1 > READ_LIMIT and body:
                break
            body.append(text if len(text) <= READ_LIMIT else text[:READ_LIMIT] + "…")
            used += len(text) + 1
            last = position
        where = "page=" + str(data["page"]) if data.get("page") else f"sheet=\"{data['sheet']}\"" if data.get("sheet") else ""
        pair = f"read(id=\"D{doc['n']}\"" + (f", {where}" if where else "") + ")"
        heading[0] += f" · 줄 {first}-{last}/{len(rows)}"
        heading.insert(1, f"다음: 같은 위치의 파싱 결과는 {pair}로 읽어 비교하세요. 원본에 있는데 결과에 없거나 다른 글이면 flag로 올립니다.")
        tail = []
        if last < len(rows):
            nxt = rows[last].get("row") if data.get("sheet") else last + 1
            tail.append(f"… 이어 읽기: source(id=\"D{doc['n']}\"" + (f", {where}" if where else "") + f", line={nxt}) — 남은 줄 {len(rows) - last:,}")
        others = [u for u in units if u["key"] != data["key"] and u.get("lines")]
        if others and not start:
            tail.append("다른 단위: " + ", ".join(f"{u['label']}" for u in others[:12]) + (f" 외 {len(others) - 12}개" if len(others) > 12 else ""))
        return "\n".join(heading + body + tail)

    # ------------------------------------------------------------------ 도구: verify(자동 대조)
    def verify(self, id: str, page=None, sheet: str = "", severity: str = "", offset=None) -> str:
        doc = self.find_doc(id)
        page, sheet, offset = as_int(page), as_text(sheet), as_int(offset) or 0
        severity = as_text(severity).lower()
        severity = {"높음": "high", "보통": "medium", "낮음": "low"}.get(severity, severity)
        if severity and severity not in ("high", "medium", "low"):
            raise ToolError("bad-arg", "severity는 high(높음), medium(보통), low(낮음) 중 하나입니다.")
        try:
            index = self.api.get(f"/api/live/documents/{doc['id']}/verify", limit=1)
        except ApiError as exc:
            if exc.status == 409:
                raise ToolError("no-source", exc.detail, f"doc(id=\"D{doc['n']}\")로 상태를 보거나, 원본을 직접 볼 수 없으면 flag 로 사람에게 확인을 요청하세요.") from None
            raise
        units = index["units"]
        unit_key = None
        if page is not None or sheet:
            chosen = [u for u in units if (page is not None and u.get("page") == page) or (sheet and (u.get("sheet") or "").casefold() == sheet.casefold())]
            if not chosen:
                raise ToolError("not-found", f"D{doc['n']}에 그 위치가 없습니다.", "verify(id=…)를 위치 없이 불러 단위 목록을 보세요.")
            units, unit_key = chosen, chosen[0]["key"]
        # 원장에서 우선순위 순으로 20곳(높음 먼저). 전체 수와 다음 쪽 위치를 함께 받는다(상세 400곳 밖으로 잘리는 일이 없다).
        data = self.api.get(f"/api/live/documents/{doc['id']}/verify", run=index["run_id"], limit=20, offset=offset,
                            unit=unit_key, severity=severity or None)
        spots = data["spots"]
        self._spots[doc["id"]] = (data["run_id"], spots)
        flagged = {}
        try:
            for review in self.api.get("/api/live/reviews", doc=doc["id"], limit=1000)["reviews"]:
                if review.get("run_id") == data["run_id"] and (review.get("finding_id") or review.get("spot")):
                    flagged[review.get("finding_id") or review["spot"]] = review
        except (ApiError, KeyError, TypeError):
            pass
        summary = data["summary"]
        coverage = summary.get("coverage")
        matched = data.get("spots_matched", len(spots))
        stale = "" if data.get("is_latest", True) and data.get("document_status") == "completed" else " — 이전 성공본(is_stale) 기준"
        scope = (f"{units[0]['label']} " if unit_key else "") + ({"high": "높음 ", "medium": "보통 ", "low": "낮음 "}[severity] if severity else "")
        counts = f"(높음 {summary['high']}, 보통 {summary['medium']}, 낮음 {summary['low']})" if data.get("spots_total") else ""
        head = (f"결과: D{doc['n']} 원본 대조 — 의심 {data.get('spots_total', len(spots))}곳{counts}"
                + (f", 그중 {scope.strip()} {matched}곳" if scope else "")
                + (f", 원본 글자의 {coverage:.0%}를 결과에서 찾음" if coverage is not None else "") + stale)
        gate = data.get("gate") or {}
        lines = [head]
        if gate:
            blocking = [r["message"] for r in gate.get("reasons", []) if r.get("blocking") and r.get("code") not in ("findings", "open_reviews", "confirmed_wrong")]
            lines.append(f"판정 상태: {gate.get('label')}" + (f" — {_clip(blocking[0], 160)}" if blocking and gate.get("state") != "needs_review" else ""))
        lines += [(f"다음: 의심 지점마다 source 와 read 로 같은 위치를 읽어 직접 비교하세요. 사람이 눈으로 봐야 할 곳은 flag(id=\"D{doc['n']}\", spot=\"S번호\", note=\"무엇이 다른지\")로 올립니다."
                   if spots else f"다음: 자동 대조로는 차이가 없습니다. 표 구조·읽는 순서·그림 속 글자는 자동 대조가 보지 않으니, 중요한 문서는 flag 로 사람에게 원문 대조를 요청하세요."),
                  f"기준: {data['method']} · 파서 {data.get('parser') or '-'} · 규칙 {data.get('rule_version') or '-'}"]
        for note in data.get("notes", [])[:6]:
            lines.append(f"참고: {note}")
        if len(units) > 1:
            shown = []
            for unit in units:
                if unit["state"] == "scan":
                    shown.append(f"{unit['label']} 스캔(글자 층 없음)")
                elif unit["state"] in ("hidden", "empty", "garbled"):
                    shown.append(f"{unit['label']} {UNIT_STATES[unit['state']]}")
                elif unit["coverage"] is not None and (unit["coverage"] < 0.995 or unit["spots"] or len(units) <= 12):
                    shown.append(f"{unit['label']} {unit['coverage']:.0%}" + (f" 의심{unit['spots']}" if unit["spots"] else ""))
            if shown:
                lines.append("단위: " + " · ".join(shown[:40]) + (f" 외 {len(shown) - 40}개" if len(shown) > 40 else ""))
        if spots:
            lines.append(f"의심 지점(우선순위 순, {offset + 1}~{offset + len(spots)}번째 / {matched}곳):")
        for spot in spots:
            where = spot["ref"] or spot["label"]
            result_at = f" → 결과 줄 {spot['line']}" + (f"-{spot['line_end']}" if spot.get("line_end") and spot["line_end"] != spot["line"] else "") if spot.get("line") else ""
            mark = flagged.get(spot.get("id")) or flagged.get(spot["key"])
            tag = f" [이미 V{mark['id']} {VERDICT_LABELS.get(mark['status'], mark['status'])}]" if mark else ""
            lines.append(f"{spot['key']} [{SEVERITY_WORDS[spot['severity']]}] {where}{result_at}: {_clip(spot['message'], 220)}{tag}")
            if spot.get("source") and spot.get("source_hit"):
                lines.append(f"    원본: {_clip(spot['source'], 200)}")
            if spot.get("result"):
                label = "결과(있어야 할 자리 앞 줄)" if spot.get("result_role") == "before" else "결과"
                lines.append(f"    {label}: {_clip(spot['result'], 200)}")
        following = (data.get("page") or {}).get("next")
        if following is not None:
            where = (f", page={page}" if page is not None else "") + (f", sheet=\"{sheet}\"" if sheet else "") + (f", severity=\"{severity}\"" if severity else "")
            lines.append(f"… 나머지 {matched - following}곳: verify(id=\"D{doc['n']}\"{where}, offset={following})")
        lines.append(f"원문 대조: {self.link(doc)}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ 도구: flag(검수 요청) / verdicts(사람 판정)
    def flag(self, id: str, spot: str = "", page=None, sheet: str = "", cell: str = "", line=None,
             note: str = "", source_text: str = "", result_text: str = "") -> str:
        doc = self.find_doc(id)
        spot, note = as_text(spot).upper(), as_text(note)
        page, line = as_int(page), as_int(line)
        payload: dict = {"document_id": doc["id"], "origin": "agent"}
        if spot:
            spot = spot if not spot.startswith("F") else "F" + spot[1:].lower()
            if not re.fullmatch(r"S\d{1,6}|F[0-9a-f]{12}", spot):
                raise ToolError("bad-arg", "spot에는 verify가 준 S번호(또는 F로 시작하는 finding ID)를 넣으세요. 예: spot=\"S3\"")
            payload["spot"] = spot
            cached = self._spots.get(doc["id"])
            if cached:
                payload["run_id"] = cached[0]
            # 화면에 받은 한 쪽이 아니라 원장에서 찾는다(우선순위 밖으로 잘린 지점도 올릴 수 있다).
            try:
                known = self.api.get(f"/api/live/documents/{doc['id']}/verify/spots/{spot}", run=payload.get("run_id"))
            except ApiError as exc:
                if exc.status in (404, 409):
                    raise ToolError("not-found", f"{spot}는 D{doc['n']}의 자동 대조 지점이 아닙니다.", f"verify(id=\"D{doc['n']}\")로 S번호를 다시 확인하세요.") from None
                raise
            payload["run_id"] = known.get("run_id") or payload.get("run_id")
            payload["finding_id"] = known.get("id")
            if note:
                note = f"{note} — 자동 대조 {spot}: {known['message']}"
        elif not note:
            raise ToolError("bad-arg", "spot(S번호) 또는 note(사람이 무엇을 확인할지)를 넣으세요.",
                            "예: flag(id=\"D12\", spot=\"S3\") 또는 flag(id=\"D12\", page=3, line=120, note=\"표 3행의 단위가 원본과 같은지\")")
        for key, value in (("page", page), ("sheet", sheet), ("cell", as_text(cell).upper()), ("line", line),
                           ("source_text", as_text(source_text)[:2000]), ("result_text", as_text(result_text)[:2000])):
            if value:
                payload[key] = value
        if note:
            payload["note"] = note[:2000]
        batch = self._latest_batch()
        if batch and any(item.get("doc") == doc["id"] for item in batch["items"]):
            payload["batch"] = batch["n"]
        try:
            review = self.api.post("/api/live/reviews", payload)
        except ApiError as exc:
            if exc.status in (404, 409, 422):
                raise ToolError("bad-arg" if exc.status == 422 else "not-found", exc.detail or "검수 요청을 만들 수 없습니다.",
                                f"verify(id=\"D{doc['n']}\")로 지점을 다시 확인하세요.") from None
            raise
        where = " ".join(part for part in (
            f"{review['page']}{'슬라이드' if doc['format'] in ('PPTX', 'PPTM') else '쪽'}" if review.get("page") else "",
            f"{review['sheet']}!{review['cell']}" if review.get("sheet") and review.get("cell") else review.get("sheet") or "",
            f"결과 줄 {review['line']}" if review.get("line") else "") if part)
        link = self.link(doc, page=review.get("page"), sheet=review.get("sheet"), cell=review.get("cell"), line=review.get("line"),
                         check=f"V{review['id']}", run=review.get("run_id"))
        if not review.get("created", True):
            return (f"결과: 이미 올린 검수 요청 V{review['id']}입니다(상태: {VERDICT_LABELS.get(review['status'], review['status'])}).\n"
                    f"다음: 다른 의심 지점을 확인하거나, 끝났으면 올린 검수 요청 목록을 사용자에게 알리세요.\n원문 대조: {link}")
        return (f"결과: 검수 요청을 올렸습니다 — V{review['id']} · D{doc['n']} {where}".rstrip() + "\n"
                f"다음: 다른 의심 지점을 계속 확인하세요. 끝나면 사용자에게 '콘솔 에이전트 작업 → 검수 요청'이나 아래 링크에서 원문 대조로 확인해 달라고 알립니다.\n"
                f"확인할 것: {_clip(review['note'], 300)}\n원문 대조: {link}")

    def verdicts(self, state: str = "all", id: str = "") -> str:
        state = (as_text(state) or "all").lower()
        state = {"확인전": "open", "확인 전": "open", "열림": "open", "미확인": "open", "맞음": "correct", "정상": "correct",
                 "틀림": "wrong", "오류": "wrong", "보류": "unclear", "전체": "all"}.get(state, state)
        if state not in ("all", *VERDICT_LABELS):
            raise ToolError("bad-arg", "state는 open(확인 전), correct(맞음), wrong(틀림), unclear(보류), all 중 하나입니다.")
        doc = self.find_doc(id) if as_text(id) else None
        data = self.api.get("/api/live/reviews", status=None if state == "all" else state, doc=doc["id"] if doc else None, limit=200)
        reviews, counts = data["reviews"], data["counts"]
        scope = f"D{doc['n']} " if doc else ""
        overall = ", ".join(f"{VERDICT_LABELS[key]} {counts[key]}" for key in VERDICT_LABELS if counts.get(key)) or "없음"
        head = (f"결과: {scope}검수 요청 {VERDICT_LABELS[state]} {len(reviews)}건 (전체: {overall})" if state != "all"
                else f"결과: {scope}검수 요청 {overall}")
        if not reviews:
            return head + "\n다음: verify 로 의심 지점을 찾아 flag 로 올리세요."
        lines = [head, "다음: '틀림'은 사람이 원문 대조로 확인한 파싱 오류입니다. 같은 유형(숫자·기호·표 칸)이 다른 문서에도 있는지 verify 로 확인하고, "
                       "유형별로 묶어 사용자에게 보고하세요. '확인 전'은 아직 사람이 보지 않은 것입니다."]
        for review in reviews[:40]:
            where = " ".join(part for part in (
                f"{review['page']}쪽" if review.get("page") else "", f"{review['sheet']}!{review['cell']}" if review.get("cell") else review.get("sheet") or "",
                f"줄 {review['line']}" if review.get("line") else "") if part)
            text = f"V{review['id']} D{review.get('document_seq') or '?'} {where} [{VERDICT_LABELS.get(review['status'], review['status'])}] {_clip(review['note'], 160)}"
            if review.get("source_hit") or review.get("result_hit"):
                produced = f"'{_clip(review['result_hit'], 40)}'" if review.get("result_hit") else "없음"
                text += f" | 원본 '{_clip(review.get('source_hit') or '', 40)}' → 결과 {produced}"
            if review.get("comment"):
                text += f" | 사람 메모: {_clip(review['comment'], 160)}"
            if review.get("is_latest_run") is False:
                text += " (그 뒤 다시 파싱됨)"
            lines.append(text)
        if len(reviews) > 40:
            lines.append(f"… 외 {len(reviews) - 40}건은 state 나 id 로 좁혀 보세요.")
        return "\n".join(lines)

    # ------------------------------------------------------------------ 도구: chunk / compare
    def chunk(self, id: str, strategy: str = "compare", size=512) -> str:
        from app.chunking import STRATEGY_KINDS, SIZE_RANGE

        strategy = as_text(strategy).lower()
        kinds = ["fixed", "recursive", "element"] if strategy == "compare" else [strategy]
        size = as_int(size)
        low, high = SIZE_RANGE["tokens"]
        if not size or not low <= size <= high:
            raise ToolError("bad-arg", f"size는 {low}~{high} 사이의 추정 토큰 수입니다.")
        if not all(kind in STRATEGY_KINDS and kind not in ("semantic", "context", "hybrid") for kind in kinds):
            raise ToolError("bad-arg", "지원하지 않는 청킹 방식입니다.", "compare, fixed, recursive, markdown, sentence, element, parent_child, page 중 선택하세요.")
        doc = self.find_doc(id)
        data = self.api.post("/api/retrieval/chunk", {
            "source": {"doc_id": doc["id"]}, "embed": False, "summary_only": True, "limit_tokens": size,
            "strategies": [{"kind": k, "params": {"unit": "tokens", "size": size}} for k in kinds],
        })
        rows = []
        for result in data["results"]:
            if result.get("error") or not result.get("stats"):
                raise ToolError("chunk", result.get("error") or "청킹 결과가 없습니다.")
            stats = result["stats"]
            rows.append(f"{result['kind']}: 청크 {stats['count']}개, 추정 토큰 p95 {stats['tokens']['p95']} · 최대 {stats['tokens']['max']}, "
                        f"목표 초과 {stats['over_limit']}, 원문 포함률 {stats['coverage']:.1%}, 중복률 {stats['duplication']:.1%}, "
                        f"나뉜 표 {stats['tables_split']}/{stats['tables_total']}")
        stale = bool(data["source"]["is_stale"])
        return "\n".join([f"결과: D{doc['n']} 청킹 비교(목표 {size} 추정 토큰)" + (" — 이전 성공본(is_stale)" if stale else ""),
                          "다음: 청킹 지표만 전하세요. 검색 품질은 임베딩 평가를 한 경우에만 말합니다. 콘솔 '청킹 비교'에서 청크를 직접 볼 수 있습니다.",
                          *rows])

    def compare(self, id: str) -> str:
        doc = self.find_doc(id)
        runs = self.runs(doc["id"])
        if len(runs) < 2:
            raise ToolError("not-found", f"D{doc['n']}은 성공 실행이 {len(runs)}회라 비교할 이전 실행이 없습니다.",
                            f"parse 에 target=\"D{doc['n']}\" 을 넣어 다시 파싱한 뒤 비교하세요.")
        new_run, old_run = runs[0], runs[1]
        new, old = self.run_metrics(doc["id"], new_run), self.run_metrics(doc["id"], old_run)
        same_text = new["sha"] == old["sha"]
        same = same_text and old["warn"] == new["warn"]
        lines = [f"결과: D{doc['n']} " + ("두 실행의 본문과 경고가 같습니다" if same else "본문은 같고 경고가 바뀌었습니다" if same_text else "본문이 바뀌었습니다") +
                 f" ({_short_time(old_run['completed_at'])} → {_short_time(new_run['completed_at'])})",
                 "다음: 바뀐 줄이 원본과 맞는지 verify 로 대조하세요." if not same_text else "다음: 사용자에게 변화 없음으로 보고하세요."]
        for key, name in (("chars", "글자"), ("lines", "줄"), ("tables", "표 행"), ("numbers", "숫자"), ("broken", "깨진 글자"), ("pages", "쪽")):
            if old[key] != new[key] or key in ("chars", "tables"):
                lines.append(f"{name}: {old[key]} → {new[key]}")
        old_w, new_w = [c for c, _ in old["warn"]], [c for c, _ in new["warn"]]
        lines.append(f"경고: {','.join(old_w) or '없음'} → {','.join(new_w) or '없음'}")
        lines.append(f"파서: {old_run['parser']} {old_run['parser_version']} → {new_run['parser']} {new_run['parser_version']}, "
                     f"OCR {_on(old_run['ocr_enabled'])} → {_on(new_run['ocr_enabled'])}, 시간 {_seconds(old_run['duration_ms'])}s → {_seconds(new_run['duration_ms'])}s")
        if doc["status"] != "completed":
            lines.insert(1, "주의: 이전 성공본(is_stale) 두 회차의 비교입니다.")
        if not same_text:
            old_md = self.run_detail(doc["id"], old_run["run_id"])["markdown"].splitlines()
            new_md = self.run_detail(doc["id"], new_run["run_id"])["markdown"].splitlines()
            shown = 0
            for row in difflib.unified_diff(old_md, new_md, lineterm="", n=0):
                if row.startswith(("---", "+++", "@@")):
                    continue
                lines.append("바뀐 줄 " + _clip(row, 160))
                shown += 1
                if shown >= 20:
                    break
        return "\n".join(lines)

    # ------------------------------------------------------------------ 호출 기록
    def call(self, name: str, args: dict, waiter: Waiter | None = None) -> tuple[str, bool]:
        started = time.monotonic()
        self._waiter = waiter or Waiter()
        key = name + json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
        # 같은 도구·같은 인자를 2분 안에 다시 부르면 기록에만 표시한다(모델에게는 막지도 경고하지도 않는다).
        repeat = bool(self._last_call and self._last_call[0] == key and started - self._last_call[1] < 120
                      and name not in ("wait", "status"))
        self._touched = []
        entry = {"ts": _iso(), "tool": name, "args": args, "kind": None, "repeat": repeat, "session": self.session}
        try:
            text = self.dispatch(name, args)
            error = False
        except ToolError as exc:
            entry["kind"], error = exc.kind, True
            text = f"결과: 실패 ({exc.kind})\n원인: {exc}" + (f"\n다음: {exc.hint}" if exc.hint else "")
        except ServerDown as exc:
            entry["kind"], error = "server-down", True
            text = f"결과: 실패 (server-down)\n원인: {exc}\n다음: 사용자에게 콘솔을 켜 달라고 요청하세요."
        except ApiError as exc:
            entry["kind"], error = ("busy" if exc.status in (409, 503) else "api"), True
            text = f"결과: 실패 (서버 {exc.status})\n원인: {exc.detail}\n다음: 잠시 뒤 다시 시도하거나 사용자에게 알리세요."
        except Exception as exc:  # noqa: BLE001 — 모델에게는 짧게, 기록에는 자세히
            entry["kind"], error = "internal", True
            entry["trace"] = traceback.format_exc(limit=6)
            text = f"결과: 실패 (internal)\n원인: 작업 도구 내부 오류 {type(exc).__name__}\n다음: 사용자에게 알리세요. 같은 호출을 반복하지 마세요."
        self._waiter = Waiter()
        entry["ms"] = round((time.monotonic() - started) * 1000)
        entry["result"] = text.split("\n", 1)[0][:200]
        entry["text"] = text[:CALL_TEXT_LIMIT]
        entry["docs"] = list(self._touched)[:TOUCHED_LIMIT]
        self._last_call = (key, time.monotonic())
        try:
            self.store.append_call(entry)
        except OSError:
            pass
        return text, error

    def dispatch(self, name: str, args: dict) -> str:
        spec = TOOL_ARGS.get(name)
        if spec is None:
            hint = "검수 결과 보고는 verdicts, 묶음 결과는 wait(batch=\"B번호\")입니다." if name == "report" else "status 부터 부르세요."
            raise ToolError("bad-arg", f"'{name}' 도구는 없습니다. 있는 도구: {', '.join(TOOL_ARGS)}", hint)
        args = {key: value for key, value in (args or {}).items() if value is not None}
        if name == "parse":
            args.pop("confirm", None)  # 확인 단계는 없다. 이전 안내를 따르는 모델이 보내도 받는다
        # 약한 모델이 자주 하는 변형: 인자 이름을 다르게 부르거나, 필수 인자를 다른 이름으로 넣는다.
        renamed = {}
        for key, value in args.items():
            canonical = ARG_ALIASES.get(key.lower(), key.lower())
            if canonical == "target" and "id" in spec:
                canonical = "id"
            if canonical == "id" and name == "parse":
                canonical = "target"
            if canonical == "target" and name == "files":
                canonical = "folder"
            if canonical == "folder" and name == "parse":
                canonical = "target"
            if canonical == "find" and name == "flag":
                canonical = "note"
            if canonical in renamed and renamed[canonical] != value:
                raise ToolError("bad-arg", f"{canonical} 값이 둘입니다.")
            renamed[canonical] = value
        unknown = [key for key in renamed if key not in spec]
        if unknown:
            raise ToolError("bad-arg", f"{name}에서 쓰지 않는 인자: {', '.join(unknown)}",
                            "가능한 인자: " + (", ".join(spec) or "없음"))
        required = REQUIRED.get(name)
        if required and not as_text(renamed.get(required)):
            raise ToolError("bad-arg", f"{name} 에는 {required} 가 필요합니다.", EXAMPLES[name])
        for key in spec:
            if key not in renamed or key in ("size", "offset", "page", "line", "reparse"):
                continue
            value = renamed[key]
            if isinstance(value, (dict, list, bool)) and not (key == "target" and isinstance(value, list)):
                raise ToolError("bad-arg", f"{key}에 문자열을 넣으세요.")
            renamed[key] = as_text(value)
        if name == "parse":
            return self.parse(renamed["target"], as_bool(renamed.get("reparse")))
        return getattr(self, name)(**renamed)


VERDICT_WORDS = {"ok": "경고 없음", "warn": "경고", "empty": "글자 없음", "fail": "실패", "unsup": "미지원", "run": "처리 중", "new": "미처리"}
VERDICT_LABELS = {"open": "확인 전", "correct": "맞음", "wrong": "틀림", "unclear": "보류"}
SEVERITY_WORDS = {"high": "높음", "medium": "보통", "low": "낮음"}
UNIT_STATES = {"hidden": "숨김", "empty": "글자 없음", "garbled": "글자 층 깨짐", "scan": "스캔"}
LEDGER_WORDS = {"added": "추가", "modified": "변경", "moved": "이동", "unchanged": "그대로", "missing": "사라짐", "unreadable": "읽지 못함", "duplicates": "같은 내용"}
SKIP_WORDS = {"lock": "Office 잠금 파일", "hidden": "숨김·시스템 파일", "empty": "0바이트", "unreadable": "읽기 실패"}


def _skip_reason(path, size, supported):
    if not size:
        return "empty"
    extension = source_format(path)
    if supported is not None and extension not in supported:
        return "ext-" + (extension.lower() or "none")
    return ""


def _skip_label(code: str) -> str:
    return "처리 경로 없는 확장자 " + code[4:] if code.startswith("ext-") else SKIP_WORDS.get(code, code)


TOOL_ARGS = {
    "status": ["check"],
    "files": ["folder", "offset", "state", "batch"],
    "parse": ["target", "reparse"],
    "wait": ["batch"],
    "docs": ["state", "before"],
    "doc": ["id"],
    "verify": ["id", "page", "sheet", "severity", "offset"],
    "source": ["id", "page", "sheet", "line", "find"],
    "read": ["id", "page", "sheet", "line", "find"],
    "flag": ["id", "spot", "page", "sheet", "cell", "line", "note", "source_text", "result_text"],
    "verdicts": ["state", "id"],
    "compare": ["id"],
    "chunk": ["id", "strategy", "size"],
}
REQUIRED = {"parse": "target", "doc": "id", "verify": "id", "source": "id", "read": "id", "flag": "id", "compare": "id", "chunk": "id"}
EXAMPLES = {
    "parse": "예: parse(target=\"C:/docs/보고서.pdf\") 또는 parse(target=\"*.pdf\") 또는 parse(target=\"D12\"). 경로의 \\ 대신 / 를 써도 됩니다.",
    "doc": "예: doc(id=\"D12\")",
    "verify": "예: verify(id=\"D12\") 또는 verify(id=\"D12\", page=3)",
    "source": "예: source(id=\"D12\", page=3) 또는 source(id=\"D12\", sheet=\"요약\") 또는 source(id=\"D12\", find=\"0.5 mL\")",
    "read": "예: read(id=\"D12\", page=3) 또는 read(id=\"D12\", line=120)",
    "flag": "예: flag(id=\"D12\", spot=\"S3\") 또는 flag(id=\"D12\", page=3, line=120, note=\"표 단위가 원본과 같은지\")",
    "chunk": '예: chunk(id="D12", strategy="compare", size=512)',
    "compare": "예: compare(id=\"D12\")",
}
ARG_ALIASES = {
    "path": "target", "file": "target", "files": "target", "filename": "target", "file_path": "target", "folder_path": "target",
    "doc_id": "id", "document": "id", "document_id": "id", "number": "id", "doc": "id", "name": "id",
    "page_number": "page", "pages": "page", "p": "page", "slide": "page", "slide_number": "page", "sheet_name": "sheet",
    "query": "find", "search": "find", "text": "find",
    "row": "line", "start": "line", "start_line": "line", "line_number": "line", "from_line": "line", "offset_line": "line",
    "address": "cell", "cell_address": "cell", "spot_id": "spot", "s": "spot",
    "comment": "note", "reason": "note", "message": "note", "description": "note", "memo": "note",
    "original": "source_text", "original_text": "source_text", "source_snippet": "source_text", "expected": "source_text",
    "parsed": "result_text", "parsed_text": "result_text", "actual": "result_text", "output": "result_text", "result": "result_text",
    "batch_id": "batch", "status": "state", "filter": "state", "verdict": "state", "force": "reparse", "again": "reparse",
    "dir": "folder", "directory": "folder",
}
