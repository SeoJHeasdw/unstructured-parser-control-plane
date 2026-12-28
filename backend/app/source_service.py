"""원천 장부 작업: 원천 폴더를 지난 장부와 비교(판정까지)하고, 반영(필요한 파일만 문서함에 가져오고 장부를 고침)한다.

한 번에 작업 하나를 백그라운드 스레드에서 돌린다. 진행은 메모리에 두고, 끝난 결과는 SQLite(source_store)에 둔다.
화면에서는 비교와 반영을 따로 누르고, 작업 도구(parse에 폴더)는 폴더 하나로 원천을 찾거나 만들어 비교 뒤 바로 반영한다.
"""
from __future__ import annotations

import logging
from pathlib import Path
import shutil
import threading
import time
import unicodedata

from app import source_ledger
from app.capacity import DiskFull, disk_full, require_space
from app.folder_import import ImportPathError, hidden, locate, relative, resolve_roots, root_candidates
from app.service import Conflict, DocumentService, InvalidName, MissingDocument, QueueUnavailable
from app.source_store import EMPTY_NOTE, UNSUPPORTED_NOTE, SourceStore, StaleScan, row_format

logger = logging.getLogger(__name__)

NAME_LIMIT = 60
_NAME_BAD = set('/\\:*?"<>|')
BUSY = "다른 원천 작업이 진행 중입니다. 끝난 뒤 다시 시도하세요."
STALE = "이 비교를 시작한 뒤 다른 비교를 장부에 반영했습니다. 다시 비교하세요."


class SourceError(Exception):
    """요청을 받을 수 없음(400)."""


class Busy(Exception):
    """다른 원천 작업이 돌고 있음(409)."""


def check_name(name: str) -> str:
    text = (name or "").strip()
    if not text or len(text) > NAME_LIMIT or any(ch in _NAME_BAD or ord(ch) < 32 for ch in text):
        raise SourceError(f"원천 이름은 1~{NAME_LIMIT}자이고 / \\ : * ? \" < > | 를 쓸 수 없습니다.")
    return text


def name_from_folder(folder: Path, taken: set[str]) -> str:
    """폴더 이름으로 만든 원천 이름. 같은 이름이 있으면 ' (2)'처럼 번호를 붙인다."""
    base = "".join("_" if ch in _NAME_BAD or ord(ch) < 32 else ch for ch in unicodedata.normalize("NFC", folder.name)).strip()
    base = base[:NAME_LIMIT - 5].strip() or "원천"
    name, count = base, 1
    while name in taken:
        count += 1
        name = f"{base} ({count})"
    return name


def allowed_roots() -> list[Path]:
    given, _ = root_candidates()
    roots, _ = resolve_roots(given)
    return roots


class SourceService:
    def __init__(self, documents: DocumentService):
        self.documents = documents
        self.store = SourceStore(documents.settings.database)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.job: dict | None = None

    def start(self) -> None:
        self.store.initialize()
        self.store.recover()
        if left := self.store.unqueued():
            self._launch({"kind": "apply", "scan_id": left[0][0]["id"], "source_id": left[0][0]["source_id"], "phase": "queueing",
                          "files": 0, "files_done": 0, "bytes": 0, "bytes_done": 0, "started": time.time()}, self._resume_queue, left)

    def _resume_queue(self, left: list[tuple[dict, list[str]]]) -> None:
        for scan, ids in left:
            self._finish_queue(scan["id"], scan["outcome"], set(ids))

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)

    # ------------------------------------------------------------ 원천
    def folder(self, root_index: int, folder: str) -> tuple[Path, str]:
        """허용 폴더 번호와 그 안의 상대 경로 → (허용 폴더, 정리한 상대 경로). 폴더가 아니면 SourceError."""
        roots = allowed_roots()
        if not 0 <= root_index < len(roots):
            raise SourceError("허용 폴더를 찾을 수 없습니다. .env의 DOCOPS_AGENT_ROOTS를 확인하세요.")
        root = roots[root_index]
        try:
            path = locate(root, folder)
        except ImportPathError as exc:
            raise SourceError(str(exc)) from None
        if not path.is_dir():
            raise SourceError("폴더가 아닙니다.")
        return root, "" if path == root else relative(root, path)

    def _located(self, root: str, folder: str) -> Path:
        """저장한 허용 폴더·상대 경로가 지금도 허용 폴더 안의 폴더인지."""
        base = Path(root)
        if base not in allowed_roots():
            raise SourceError(f"이 원천의 폴더({root})가 지금 허용 폴더에 없습니다. .env의 DOCOPS_AGENT_ROOTS를 확인하세요.")
        try:
            path = locate(base, folder) if folder else base
        except ImportPathError as exc:
            raise SourceError(str(exc)) from None
        if not path.is_dir():
            raise SourceError("원천 폴더가 없습니다.")
        return path

    def create(self, name: str, root_index: int, folder: str) -> dict:
        name = check_name(name)
        root, rel = self.folder(root_index, folder)
        if any(source["name"] == name for source in self.store.sources()):
            raise SourceError("같은 이름의 원천이 있습니다.")
        return self.store.create_source(name, str(root), rel)

    def update(self, source_id: str, *, name: str | None = None, root_index: int | None = None, folder: str | None = None) -> dict:
        source = self.get(source_id)
        if name is not None:
            name = check_name(name)
            if name != source["name"] and any(other["name"] == name for other in self.store.sources()):
                raise SourceError("같은 이름의 원천이 있습니다.")
        root = rel = None
        if root_index is not None:
            root_path, rel = self.folder(root_index, folder or "")
            root = str(root_path)
        with self._lock:
            if root is not None and self.job and self.job["source_id"] == source_id:
                raise Busy("원천 비교·반영이 끝난 뒤 폴더를 바꾸세요.")
            return self.store.update_source(source_id, name=name, root=root, folder=rel)

    def remove(self, source_id: str) -> None:
        """원천과 그 장부·비교 기록을 지운다. 문서함의 문서는 그대로 둔다."""
        self.get(source_id)
        with self._lock:
            if self.job and self.job["source_id"] == source_id:
                raise Busy("이 원천의 비교·반영이 진행 중입니다. 끝난 뒤 지우세요.")
            self.store.delete_source(source_id)

    def get(self, source_id: str) -> dict:
        source = self.store.source(source_id)
        if not source:
            raise KeyError(source_id)
        return source

    def scan_of(self, source_id: str, scan_id: str) -> dict:
        scan = self.store.scan(scan_id)
        if not scan or scan["source_id"] != source_id:
            raise KeyError(scan_id)
        job = self.job
        if job and job["scan_id"] == scan_id:
            scan["progress"] = dict(job)
        return scan

    def _matches(self, rows: list[dict]):
        groups: dict[tuple[str, str], list[dict]] = {}
        left: dict[str, str] = {}
        for row in rows:
            if row["verdict"] not in source_ledger.PRESENT:
                continue
            fmt = row["match_format"] = row_format(row)
            if not row["size"]:
                left[row["key"]] = EMPTY_NOTE
            elif not fmt:
                left[row["key"]] = UNSUPPORTED_NOTE
            else:
                groups.setdefault((row["sha256"], fmt), []).append(row)
        return groups, left, self.store.documents_by_content(list(groups))

    def _place(self, source: dict) -> Path | None:
        try:
            return (locate(Path(source["root"]), source["folder"]) if source["folder"] else Path(source["root"])).resolve()
        except (ImportPathError, OSError):
            return None

    def run_folder(self, path: str) -> dict:
        """작업 도구가 폴더를 파싱할 때: 그 폴더의 원천(없으면 폴더 이름으로 만든다)을 비교하고 바로 반영한다.

        mode: ledger(비교 시작·진행 중), inside(등록한 원천 폴더의 하위 폴더), contains(등록한 원천 폴더를 품은 폴더).
        inside·contains는 장부를 건드리지 않는다. 다른 원천 작업이 돌고 있으면 scan 없이 돌려주고 다시 부르면 된다.
        """
        target = Path(path or "").expanduser()
        if not target.is_absolute():
            raise SourceError("폴더의 전체 경로를 보내세요.")
        try:
            target = target.resolve(strict=True)
        except OSError:
            raise SourceError("폴더가 없습니다.") from None
        if not target.is_dir():
            raise SourceError("폴더가 아닙니다.")
        root = next((base for base in allowed_roots() if target == base or base in target.parents), None)
        if root is None:
            raise SourceError("콘솔의 허용 폴더(DOCOPS_AGENT_ROOTS) 밖의 폴더입니다.")
        if any(hidden(part) for part in target.relative_to(root).parts):
            raise SourceError("숨김 폴더입니다.")
        sources = self.store.sources()
        places = [(source, self._place(source)) for source in sources]
        chosen = next((source for source, place in places if place == target), None)
        if chosen is None:
            outer = [source["name"] for source, place in places if place and place in target.parents]
            if outer:
                return {"mode": "inside", "source": None, "sources": outer, "scan": None}
            inner = [source["name"] for source, place in places if place and target in place.parents]
            if inner:
                return {"mode": "contains", "source": None, "sources": inner, "scan": None}
            rel = "" if target == root else relative(root, target)
            chosen = self.store.create_source(name_from_folder(target, {source["name"] for source in sources}), str(root), rel)
        with self._lock:
            job = dict(self.job) if self.job else None
        if job and job["source_id"] == chosen["id"]:
            return {"mode": "ledger", "source": chosen, "sources": [], "scan": self.scan_of(chosen["id"], job["scan_id"])}
        try:
            scan = self.scan(chosen["id"], auto=True)
        except Busy:
            return {"mode": "ledger", "source": chosen, "sources": [], "scan": None, "waiting": BUSY}
        return {"mode": "ledger", "source": self.get(chosen["id"]), "sources": [], "scan": scan}

    # ------------------------------------------------------------ 작업
    def _launch(self, job: dict, target, *args) -> None:
        with self._lock:
            if self.job:
                raise Busy(BUSY)
            self._stop.clear()
            self.job = job
            self._thread = threading.Thread(target=self._guard, args=(target, *args), name="source-ledger", daemon=True)
            self._thread.start()

    def _guard(self, target, *args) -> None:
        try:
            target(*args)
        except Exception:
            logger.exception("원천 작업 실패")
        finally:
            with self._lock:
                self.job = None

    def scan(self, source_id: str, *, auto: bool = False) -> dict:
        """auto: 판정이 끝나면 바로 반영한다(사라진 파일은 지난번의 10% 이하일 때만 삭제로 기록, 파싱은 접수하지 않음)."""
        source = self.get(source_id)
        folder = self._located(source["root"], source["folder"])
        with self._lock:
            if self.job:
                raise Busy(BUSY)
        scan = self.store.create_scan(source, source["root"], source["folder"])
        job = {"kind": "scan", "scan_id": scan["id"], "source_id": source_id, "phase": "listing", "files": 0, "files_done": 0,
               "bytes": 0, "bytes_done": 0, "started": time.time(), "auto": auto}
        try:
            self._launch(job, self._scan_then_apply if auto else self._scan, scan, folder, source["name"])
        except Busy:
            self.store.fail_scan(scan["id"], "다른 원천 작업이 진행 중이었습니다.")
            raise
        return self.scan_of(source_id, scan["id"])

    def _scan_then_apply(self, scan: dict, folder: Path, name: str) -> None:
        rows = self._scan(scan, folder, name, then="applying")
        if rows is None:
            return
        done = self.store.scan(scan["id"])
        record = not done["counts"]["missing_alert"]
        self.job.update(kind="apply", phase="importing", files=0, files_done=0, bytes=0, bytes_done=0)
        self._apply(done, name, folder, record, False, "agent", rows)

    def _scan(self, scan: dict, folder: Path, name: str, then: str = "ready") -> list[dict] | None:
        job, started = self.job, time.monotonic()
        try:
            found = list(source_ledger.walk(folder))
            job.update(phase="hashing", files=len(found), bytes=sum(item.size for item in found))
            stop = self._stop.is_set

            def advance(count: int) -> None:
                job["bytes_done"] += count

            for item in found:
                if item.error:
                    job["files_done"] += 1
                    continue
                try:
                    item.sha256 = source_ledger.digest(folder / item.path, advance, stop)
                except OSError as exc:
                    item.error = f"읽을 수 없음: {exc.strerror or exc}"
                job["files_done"] += 1
            job.update(phase="matching", fill_done=0, fill_total=0)

            def filled(done: int, total: int) -> None:
                job.update(fill_done=done, fill_total=total)

            self.documents.fill_source_hashes(filled, stop)
            if stop():
                raise source_ledger.Interrupted
            previous = self.store.previous(scan["source_id"])
            rows = source_ledger.classify(previous, found)
            groups, left, docs = self._matches(rows)
            counts = source_ledger.counts(rows)
            needs = {"new": 0, "new_contents": 0, "new_bytes": 0, "unparsed": 0, "parsed": 0, "failed": 0, "processing": 0, "left_out": len(left)}
            for key, members in groups.items():
                doc = docs.get(key)
                if doc is None:
                    needs["new"] += len(members)
                    needs["new_contents"] += 1
                    needs["new_bytes"] += members[0]["size"]
                else:
                    status = doc["status"]
                    needs["parsed" if status == "completed" else "unparsed" if status == "uploaded"
                          else "processing" if status == "processing" else "failed"] += len(members)
            counts["needs"] = needs
            counts["parse_candidates"] = needs["new_contents"] + sum(doc["status"] == "uploaded" for doc in docs.values())
            counts["missing_alert"] = source_ledger.missing_alert(len(previous), counts["missing"])
            self.store.finish_scan(scan["id"], rows, files=len(found), size=job["bytes"], seconds=time.monotonic() - started,
                                   previous_present=len(previous), counts=counts, state=then)
            return rows
        except source_ledger.Interrupted:
            self.store.fail_scan(scan["id"], "서버를 멈춰 비교를 끝내지 못했습니다. 다시 비교하세요.")
        except OSError as exc:
            self.store.fail_scan(scan["id"], f"폴더를 읽을 수 없습니다: {exc.strerror or exc}")
        except Exception as exc:
            self.store.fail_scan(scan["id"], f"비교 중 오류: {type(exc).__name__}")
            raise
        return None

    def apply(self, source_id: str, scan_id: str, *, record_missing: bool, parse: bool, via: str = "screen") -> dict:
        scan = self.scan_of(source_id, scan_id)
        source = self.get(source_id)
        if scan["state"] != "ready":
            raise SourceError("판정이 끝난 비교만 반영할 수 있습니다.")
        if (source["root"], source["folder"]) != (scan["root"], scan["folder"]):
            raise Conflict("원천 폴더가 바뀌었습니다. 현재 폴더로 다시 비교해 주세요.")
        if scan["base_scan_id"] != source["last_scan_id"]:
            raise Conflict(STALE)
        folder = self._located(scan["root"], scan["folder"])
        with self._lock:
            if self.job:
                raise Busy(BUSY)
        if not self.store.set_state(scan_id, "applying", ("ready",)):
            raise SourceError("판정이 끝난 비교만 반영할 수 있습니다.")
        job = {"kind": "apply", "scan_id": scan_id, "source_id": source_id, "phase": "importing", "files": 0, "files_done": 0,
               "bytes": 0, "bytes_done": 0, "started": time.time()}
        try:
            self._launch(job, self._apply, self.store.scan(scan_id), source["name"], folder, record_missing, parse, via)
        except Busy:
            self.store.set_state(scan_id, "ready", ("applying",))
            raise
        return self.scan_of(source_id, scan_id)

    def _apply(self, scan: dict, name: str, folder: Path, record_missing: bool, parse: bool, via: str,
               rows: list[dict] | None = None) -> None:
        job = self.job
        try:
            if rows is None:
                rows = self.store.scan_rows(scan["id"], source_ledger.PRESENT)
            groups, left, docs = self._matches(rows)
            todo = [members[0] for key, members in groups.items() if key not in docs]
            job.update(files=len(todo), bytes=sum(row["size"] for row in todo))
            links: dict[str, str] = {}
            skipped: dict[str, str] = {}
            candidates: set[str] = set()
            imported = 0
            label = f"원천 '{name}' 비교 {scan['seq']}"

            def advance(count: int) -> None:
                job["bytes_done"] = min(job["bytes_done"] + count, end)

            for key, members in groups.items():
                doc = docs.get(key)
                copying = doc is None
                end = job["bytes_done"] + members[0]["size"]
                for row in members:
                    if self._stop.is_set():
                        raise source_ledger.Interrupted
                    path = folder / row["path"]
                    try:
                        if doc is None:
                            require_space(shutil.disk_usage(self.documents.settings.runtime_dir).free, row["size"])
                            doc = self.documents.store_local(path, f"{label}: {row['path']}", expected_sha256=row["sha256"], progress=advance)
                            imported += 1
                        elif not source_ledger.still_matches(path, row, self._stop.is_set):
                            raise Conflict("비교한 뒤 파일 내용이 바뀌었습니다.")
                        links[row["key"]] = doc["id"]
                        if parse and doc["status"] == "uploaded":
                            candidates.add(doc["id"])
                    except Conflict as exc:
                        skipped[row["key"]] = str(exc)
                    except InvalidName as exc:
                        skipped[row["key"]] = f"문서함에 넣을 수 없는 이름: {exc}"
                    except OSError as exc:
                        if disk_full(exc):
                            raise DiskFull("데이터 폴더의 공간이 모자라 새 파일 등록을 멈췄습니다. 공간이 생기면 이어서 등록합니다.") from None
                        skipped[row["key"]] = f"읽을 수 없음: {exc.strerror or exc}"
                if copying:
                    job["files_done"] += 1
                    job["bytes_done"] = end
            job["phase"] = "recording"
            outcome = {"imported": imported, "linked": len(links), "skipped": len(skipped), "left_out": len(left), "queued": 0, "not_queued": 0,
                       **({"queueing": True} if parse else {})}
            options = {"record_missing": record_missing, "parse": parse, "via": via}
            self.store.apply(scan, links, skipped, record_missing=record_missing, options=options, outcome=outcome, notes=left)
            if parse:
                job["phase"] = "queueing"
                self._finish_queue(scan["id"], outcome, candidates)
        except DiskFull as exc:
            # 여기까지 복사한 문서는 해시로 다시 찾으므로 반영을 다시 시작하면 남은 파일부터 이어진다.
            self.store.set_error(scan["id"], str(exc))
            self.store.set_state(scan["id"], "ready", ("applying",))
        except StaleScan:
            self.store.set_state(scan["id"], "ready", ("applying",))
            self.store.set_error(scan["id"], STALE)
        except source_ledger.Interrupted:
            self.store.set_state(scan["id"], "ready", ("applying",))
        except Exception:
            self.store.set_state(scan["id"], "ready", ("applying",))
            raise

    def _finish_queue(self, scan_id: str, outcome: dict, ids: set[str]) -> None:
        queued, refused = self._queue(ids)
        self.store.set_outcome(scan_id, {**{key: value for key, value in outcome.items() if key != "queueing"},
                                         "queued": outcome["queued"] + queued, "not_queued": refused})

    def _queue(self, ids: set[str]) -> tuple[int, int]:
        """파싱한 적 없는 문서만 묶음 작업으로 접수한다."""
        queued = refused = 0
        for doc_id in sorted(ids):
            try:
                doc = self.documents.get(doc_id)
                if doc["status"] != "uploaded":
                    continue
                self.documents.enqueue(doc_id, unattended=True)
                queued += 1
            except (Conflict, QueueUnavailable, MissingDocument):
                refused += 1
        return queued, refused

    def discard(self, source_id: str, scan_id: str) -> dict:
        self.scan_of(source_id, scan_id)
        if not self.store.discard(scan_id):
            raise SourceError("판정이 끝났거나 실패한 비교만 버릴 수 있습니다.")
        return self.scan_of(source_id, scan_id)
