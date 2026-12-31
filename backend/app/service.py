"""Local storage and processing orchestration."""
from collections import OrderedDict
import hashlib
import json
import logging
import math
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
import os
import time
from pathlib import Path
import re
import shutil
import tempfile
import threading
from uuid import uuid4

from app.adapters.base import ParserError, UnsupportedFormat
from app.adapters.docling import WORKBOOKS
from app.adapters.ocr import FRESH_OCR
from app.adapters.registry import TEXT_FORMATS
from app import contained
from app.capacity import DiskFull, disk_full, require_space
from app.config import Settings
from app.connection_store import stored_environ
from app.fidelity import OOXML_FORMATS, prepare_copy, prepared_copy_path
from app.filelock import try_lock, unlock
from app.format_readers.ooxml import check_archive
from app.formats import IMAGE_FORMATS, MODERN, extension_of
from app.legacy_office import modern_copy
from app.notices import codes_of
from app.parse_worker import Crashed, Interrupted, ParseProcess, Stalled
from app.parsing import INTERNAL_ERROR, WORK_PREFIX, ParseEngine
from app.repository import DocumentRepository, now, ocr_counts, result_name
from app import chunk_index, keepawake, ocr_model, original_view, qc, run_plan, search
from app.chunk_qc import MAX_FINDINGS as MAX_CHUNK_FINDINGS, annotate as annotate_chunks
from app.chunking import ChunkingError
from app.parse_policy import chosen
from app.run_plan import RunPlan, source_dialect
from app.source_store import SourceStore
from app.source_text import SourceText, SourceUnavailable, read_source
from app.verify import MAX_SPOTS, image_only, verify as verify_result
from app.structure import Budget, inspect_file

logger = logging.getLogger(__name__)
_ID = re.compile(r"^[0-9a-f]{32}$")
GATEWAY_RETRY_MINUTES = (1, 5, 15, 60, 180)  # 모델 게이트웨이가 잠시 응답하지 않을 때 묶음 작업을 다시 시도하는 간격
IDLE_SECONDS = 300                           # 이만큼 할 일이 없으면 파서 프로세스를 하나만 남긴다(하나에 약 0.3GB)
MAX_CRASHES = 2                              # 같은 문서를 처리하다 이만큼 죽으면 그 문서는 실패로 남기고 넘어간다
CRASHED = "이 파일을 처리하는 중에 파서가 두 번 종료되어 건너뛰었습니다(메모리 부족이나 손상된 파일). 다른 문서는 계속 처리합니다."
STALLED = "{minutes}분 동안 진행이 없어 이 파일의 처리를 중단했습니다. 다른 문서는 계속 처리합니다."

def _review_ref(review: dict) -> dict:
    return {"id": review["id"], "status": review["status"], "comment": review.get("comment"), "origin": review.get("origin"),
            "page": review.get("page"), "sheet": review.get("sheet"), "cell": review.get("cell"), "line": review.get("line"),
            "decided_at": review.get("decided_at")}


class MissingDocument(Exception): pass
class MissingRun(Exception): pass
class Conflict(Exception): pass
class QueueUnavailable(Exception): pass
class InvalidName(Exception): pass

def clean_name(filename: str | None) -> tuple[str, str]:
    if not filename:
        raise InvalidName("파일명이 필요합니다.")
    name = run_plan.file_name(filename)
    if not name or name in {".", ".."}:
        raise InvalidName("유효한 파일명이 필요합니다.")
    suffix = Path(name).suffix[1:]
    extension = extension_of(name)
    if len(name) > 220:
        name = name[:200] + ("." + suffix if extension else "")
    return name, extension

def check_options(fmt: str, options: dict) -> None:
    try:
        run_plan.check_options(fmt, options)
    except run_plan.OptionError as exc:
        raise Conflict(str(exc)) from None


class DocumentService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.repo = DocumentRepository(settings.database)
        self.engine = ParseEngine(settings)
        self.parsers = self.engine.parsers
        self.lock_file = None
        self._lock_guard = threading.Lock()
        self._admission_lock = threading.Lock()
        self._take_lock = threading.Lock()   # 같은 첨부가 든 두 메일을 함께 파싱해도 문서를 하나만 만든다
        self._stopping = threading.Event()
        self._wake = threading.Event()
        stall = settings.parse_stall_minutes * 60
        # 작업자마다 파서 프로세스 하나. 파싱과 '다시 대조'는 스레드가 달라 프로세스도 따로 둔다(처음 쓸 때 띄운다).
        count = max(1, settings.parse_workers, settings.waiting_workers) if settings.isolate_parser else 0
        self._processes = [ParseProcess(settings, stall) for _ in range(count)]
        self._checkers = [ParseProcess(settings, stall) for _ in range(max(1, settings.parse_workers) if count else 0)]
        self._workers: list[threading.Thread] = []
        self._working = 0
        # 원본은 문서마다 바뀌지 않으므로 읽은 원본 글자를 잠시 캐시한다.
        self._cache_lock = threading.Lock()
        self._sources: OrderedDict[tuple, SourceText] = OrderedDict()
        self._modern: OrderedDict[str, tuple[int, Path, str]] = OrderedDict()  # 구형 Office 원본 보기용 사본: 문서 → (원본 시각, 사본, 형식)
        # 같은 실행은 한 번만 대조하고, 서버 프로세스 안에서 하는 대조는 한 번에 하나만 한다(PDFium은 스레드에 안전하지 않다).
        self._qc_runs = [threading.Lock() for _ in range(64)]
        self._qc_here = threading.Lock()
        # run_id → 접수할 때 정한 실행 조건(RunPlan). process가 꺼내 쓰고, 처리하지 못한 실행은 지운다.
        self._run_plans: dict[str, RunPlan] = {}
        self.policies = run_plan.policy_store(settings)
        self._reverifier: threading.Thread | None = None
        self.reverify_state = {"state": "idle", "total": 0, "stale": 0, "done": 0, "failed": 0, "rule_version": qc.rule_key()}
        self.chunk_settings = chunk_index.ChunkSettings(settings.runtime_dir)
        self._chunk_lock = threading.Lock()
        self._chunk_wake = threading.Event()
        self._chunker: threading.Thread | None = None
        self.chunk_state = {"state": "idle", "total": 0, "done": 0, "failed": 0}

    def start(self) -> None:
        self.settings.runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.settings.uploads.mkdir(mode=0o700, exist_ok=True)
        self.settings.results.mkdir(mode=0o700, exist_ok=True)
        self.settings.structures.mkdir(mode=0o700, exist_ok=True)
        self.settings.work.mkdir(mode=0o700, exist_ok=True)
        self.lock_file = (self.settings.runtime_dir / "server.lock").open("a+")
        try:
            try_lock(self.lock_file)
        except OSError as exc:
            self.lock_file.close()
            self.lock_file = None
            raise RuntimeError("이 데이터 폴더를 사용하는 다른 문서 처리 서버가 이미 실행 중입니다.") from exc
        try:
            self._clear_work()
            self.repo.initialize()
            reconciled = self.repo.reconcile_latest(self.settings.results)
            if reconciled:
                logger.info("Latest success pointers reconciled: %s", reconciled)
            for doc_id, run_id in self.repo.recover_jobs(MAX_CRASHES):
                self._fail(doc_id, run_id, CRASHED, "worker_crashed")
            self.repo.recover_interrupted()
            self._stopping.clear()
            self._workers = [threading.Thread(target=self._run_worker, args=(slot,), name=f"document-parser-{slot + 1}", daemon=True)
                             for slot in range(max(1, len(self._processes)))]
            self._working = len(self._workers)
            for worker in self._workers:
                worker.start()
            if self.settings.qc_reverify:
                self._reverifier = threading.Thread(target=self._reverify, name="qc-reverify", daemon=True)
                self._reverifier.start()
            if self.settings.chunk_index:
                self._chunker = threading.Thread(target=self._index_chunks, name="chunk-index", daemon=True)
                self._chunker.start()
                self._chunk_wake.set()
        except BaseException:
            self._release_lock()
            raise

    def _clear_work(self) -> None:
        # 이 서비스가 만든 이름(_WORK_PREFIX)만, 잠금을 얻은 뒤 지운다.
        for leftover in self.settings.work.glob(WORK_PREFIX + "*"):
            shutil.rmtree(leftover, ignore_errors=True)

    def _release_lock(self) -> None:
        with self._lock_guard:
            if self.lock_file:
                unlock(self.lock_file)
                self.lock_file.close()
                self.lock_file = None

    def stop(self) -> None:
        with self._admission_lock:
            self._stopping.set()
        self._wake.set()
        deadline = time.monotonic() + 10
        for worker in self._workers:
            worker.join(timeout=max(0.0, deadline - time.monotonic()))
        if any(worker.is_alive() for worker in self._workers):
            self.repo.release_jobs()  # 프로세스가 먼저 끝나도 다음 시작에서 이어서 처리한다
        if self._reverifier:
            self._reverifier.join(timeout=10)
        self._chunk_wake.set()
        if self._chunker:
            self._chunker.join(timeout=5)
        # 파싱이 종료보다 오래 가면 작업자가 끝날 때 잠금을 푼다. 프로세스가 먼저 끝나면 OS가 잠금을 푼다.
        if all(not thread or not thread.is_alive() for thread in (*self._workers, self._reverifier, self._chunker)):
            self._release_lock()

    def _parsing_pending(self) -> bool:
        return self.repo.has_jobs(ready_by=time.time())

    def _reverify(self) -> None:
        """현재 대조 규칙의 원장이 없는 최신 성공 실행을 다시 대조한다. 원본만 다시 읽는다(파싱·외부 호출 없음)."""
        state = self.reverify_state
        try:
            needed = self.repo.qc_needed(qc.rule_key())
        except Exception as exc:
            logger.warning("QC re-verification skipped (%s)", type(exc).__name__)
            state["state"] = "failed"
            return
        state.update(state="running" if needed else "done", total=len(needed), stale=sum(1 for _, _, stale in needed if stale))
        todo, turn = iter(needed), threading.Lock()

        def check(process: ParseProcess | None) -> None:
            try:
                while not self._stopping.is_set():
                    # 사용자가 요청한 파싱이 대기·진행 중이면 먼저 보낸다(한 PC에서 둘이 겹치면 파싱이 몇 배 느려진다).
                    if self._parsing_pending():
                        if process:
                            process.close()  # 기다리는 동안 메모리를 파싱에 내준다
                        self._stopping.wait(0.2)
                        continue
                    with turn:
                        item = next(todo, None)
                    if item is None:
                        return
                    failed = 0
                    try:
                        self.ensure_qc(item[0], item[1], **({"process": process} if process else {}))
                    except Interrupted:
                        return
                    except Exception as exc:  # noqa: BLE001 — 원본을 읽을 수 없는 문서는 '대조 불가'로 남는다
                        failed = 1
                        logger.info("QC re-verification failed for one run (%s)", type(exc).__name__)
                    with turn:
                        state["done"] += 1
                        state["failed"] += failed
            finally:
                if process:
                    process.close()

        helpers = [threading.Thread(target=check, args=(process,), name="qc-reverify", daemon=True) for process in self._checkers[1:]] if needed else []
        for helper in helpers:
            helper.start()
        if needed:
            check(self._checkers[0] if self._checkers else None)
        for helper in helpers:
            helper.join()
        state["state"] = "stopped" if self._stopping.is_set() and state["done"] < state["total"] else "done"

    def _index_chunks(self) -> None:
        """지금 전략의 청크 묶음이 없는 최신 성공 실행을 나눈다(외부 호출 없음). 파싱이 끝나거나 전략이 바뀌면 깨어난다."""
        state = self.chunk_state
        while not self._stopping.is_set():
            self._chunk_wake.wait()
            self._chunk_wake.clear()
            if self._stopping.is_set():
                break
            try:
                needed = self.repo.chunks_needed(chunk_index.strategy_key(self.chunk_settings.current()[0]))
            except Exception as exc:
                logger.warning("Chunk indexing skipped (%s)", type(exc).__name__)
                state["state"] = "failed"
                continue
            state.update(state="running" if needed else "done", total=len(needed), done=0, failed=0)
            for doc_id, _ in needed:
                # 사용자가 요청한 파싱이 대기·진행 중이면 먼저 보낸다.
                while self._parsing_pending() and not self._stopping.is_set():
                    self._stopping.wait(0.2)
                if self._stopping.is_set():
                    break
                try:
                    if self.chunk_now(doc_id)["state"] != "ready":
                        state["failed"] += 1
                except Exception as exc:  # noqa: BLE001 — 한 문서의 실패가 나머지를 막지 않는다
                    state["failed"] += 1
                    logger.info("Chunking failed for one document (%s)", type(exc).__name__)
                state["done"] += 1
            state["state"] = "stopped" if self._stopping.is_set() else "done"

    def chunk_now(self, doc_id: str) -> dict:
        """문서의 최신 성공 실행을 지금 전략으로 나눠 저장한다. 나누지 못하면 그 이유를 실패 묶음으로 남긴다(다시 시도하지 않음)."""
        strategy = self.chunk_settings.current()[0]
        key = chunk_index.strategy_key(strategy)
        with self._chunk_lock:
            doc = self.get(doc_id)
            if not doc.get("latest_run"):
                raise Conflict("완료된 파싱 결과가 없습니다.")
            saved = self.repo.chunk_set(doc_id)
            if saved and saved["run_id"] == doc["latest_run"] and saved["strategy_key"].startswith("doc:"):
                return self.chunk_view(doc_id)
            if not doc.get("source_sha256"):
                self._fill_source_hash(doc)
            try:
                result = self.result(doc_id)
            except Conflict as exc:
                self.repo.save_chunks(doc_id, doc["latest_run"], key, strategy, chunks=[], error=str(exc))
            else:
                try:
                    chunks = chunk_index.build(result["markdown"], result.get("locations"), strategy)
                except ChunkingError as exc:
                    self.repo.save_chunks(doc_id, result["run_id"], key, strategy, chunks=[], error=str(exc))
                else:
                    self.repo.save_chunks(doc_id, result["run_id"], key, strategy, chunks=chunks, text_sha256=chunk_index.text_hash(result["markdown"]),
                                          terms=[search.index_text(chunk) for chunk in chunks])
        return self.chunk_view(doc_id)

    def _fill_source_hash(self, doc: dict) -> None:
        """원본 파일의 SHA-256(같은 원본 파일을 알아볼 때 쓴다). 원본을 읽을 수 없으면 비워 둔다."""
        try:
            with self._source_path(doc).open("rb") as handle:
                self.repo.set_source_sha256(doc["id"], hashlib.file_digest(handle, "sha256").hexdigest())
        except (Conflict, OSError):
            pass

    def fill_source_hashes(self, progress: Callable[[int, int], None] | None = None, stop: Callable[[], bool] | None = None) -> int:
        """원본 해시가 없는 문서의 해시를 채운다(원천 장부가 같은 원본을 문서함에서 찾을 수 있게). progress(끝낸 수, 전체)."""
        docs = self.repo.without_source_sha256()
        for index, doc in enumerate(docs, 1):
            if stop and stop():
                break
            self._fill_source_hash(doc)
            if progress:
                progress(index, len(docs))
        return len(docs)

    def search(self, query: str, limit: int = 10) -> dict:
        """저장 청크의 키워드 검색. 결과마다 걸린 검수 지점을 지금 원장과 사람 판정으로 붙인다."""
        return self.search_response(query, search.present(search.rank(self.repo, query), limit))

    def search_response(self, query: str, results: list[dict]) -> dict:
        by_doc: dict[tuple[str, str], list[dict]] = {}
        folded = [place for item in results for place in item["same"]]
        for item in [*results, *folded]:
            by_doc.setdefault((item["doc_id"], item["run_id"]), []).append(item["chunk"])
        primary = {item["doc_id"] for item in results}
        clean = {r["id"] for r in self.repo.qc_overview_for(qc.rule_key(), list({p["doc_id"] for p in folded} - primary))
                 if self._qc_state(r) in ("no_findings", "pass_candidate") and not r["reviews"] and not r["spots_total"]}
        for (doc_id, run_id), chunks in by_doc.items():
            if doc_id in clean:
                continue
            try:
                markdown = self.parse_run(doc_id, run_id)["markdown"]
                entries, _ = self.chunk_findings(doc_id, run_id, MAX_CHUNK_FINDINGS)
            except Exception:  # noqa: BLE001 — 원장을 못 읽어도 결과는 보인다
                continue
            annotate_chunks([{"chunks": chunks}], markdown, entries, None)
        for place in folded:
            chunk = place.pop("chunk")
            place.update(flags=chunk.get("flags", []), qc_counts=chunk.get("qc_counts", {}))
        return {"query": query, "marks": search.marks(query), "terms": [term for term, _ in search.query_terms(query)],
                "engine": "fts5" if self.repo.fts else "scan", "results": results}

    def search_status(self) -> dict:
        key = chunk_index.strategy_key(self.chunk_settings.current()[0])
        return {**self.repo.search_stats(), "pending": len(self.repo.chunks_needed(key)), "engine": "fts5" if self.repo.fts else "scan",
                "indexing": dict(self.chunk_state)}

    def chunk_view(self, doc_id: str) -> dict:
        """문서의 저장 청크와 상태(none·pending·failed·ready). 의심점은 지금 원장과 사람 판정으로 붙인다."""
        doc = self.get(doc_id)
        strategy = self.chunk_settings.current()[0]
        key = chunk_index.strategy_key(strategy)
        base = {"strategy": strategy, "strategy_label": chunk_index.strategy_label(strategy), "run_id": doc.get("latest_run"),
                "is_stale": bool(doc.get("latest_run")) and doc["status"] != "completed", "chunks": [], "error": None, "created_at": None, "qc": None}
        if not doc.get("latest_run"):
            return {**base, "state": "none"}
        found = self.repo.chunk_set(doc_id)
        if found and found["strategy_key"].startswith("doc:") and found["run_id"] == doc["latest_run"]:
            key = found["strategy_key"]
            strategy = json.loads(found["strategy"])
            base.update(custom=True, strategy=strategy, strategy_label=chunk_index.strategy_label(strategy))
        if not found or found["run_id"] != doc["latest_run"] or found["strategy_key"] != key:
            return {**base, "state": "pending", "indexing": self.chunk_state["state"] == "running"}
        base.update(created_at=found["created_at"], revision=found["revision"] or key,
                    embedding=json.loads(found["embedding"]) if found["embedding"] else None)
        if found["state"] != "ready":
            return {**base, "state": "failed", "error": found["error"]}
        chunks = self.repo.chunk_rows(doc_id, found["run_id"], key)
        try:
            markdown = self.result(doc_id)["markdown"]
            entries, gate = self.chunk_findings(doc_id, found["run_id"], MAX_CHUNK_FINDINGS)
        except Exception:  # noqa: BLE001 — 원장을 못 읽어도 청크는 보인다
            return {**base, "state": "ready", "chunks": chunks}
        annotate_chunks([{"chunks": chunks}], markdown, entries, None)
        statuses = [(entry.get("review") or {}).get("status") for entry in entries]
        return {**base, "state": "ready", "chunks": chunks,
                "qc": {"state": gate.get("state"), "label": gate.get("label"), "unresolved": gate.get("unresolved"), "attached": len(entries),
                       "wrong": statuses.count("wrong"), "unclear": statuses.count("unclear")}}

    def replace_document_chunks(self, doc_id, run_id, revision, strategy, chunks, digest, *, reset=False):
        with self._chunk_lock:
            key = chunk_index.strategy_key(strategy) if reset else "doc:" + uuid4().hex
            self.repo.save_chunks(doc_id, run_id, key, strategy, chunks=chunks, text_sha256=digest, expected=revision,
                                  terms=[search.index_text(chunk) for chunk in chunks])
            return self.chunk_view(doc_id)

    def update_chunk_strategy(self, spec: dict | None) -> dict:
        """저장 청크 전략을 바꾸고(None이면 기본), 모든 문서를 새 전략으로 다시 나누게 깨운다. 쓸 수 없는 전략은 ChunkingError."""
        self.chunk_settings.update(spec)
        self._chunk_wake.set()
        return self.chunk_settings.listing()

    def _fail(self, doc_id: str, run_id: str, message: str, code: str) -> None:
        self._run_plans.pop(run_id, None)
        doc = self.repo.get(doc_id)
        if doc:
            self.repo.finish(doc_id, run_id, status="failed", parser=doc.get("parser"), parser_version=None, result_file=None,
                             error=message, error_code=code)

    def _open_slot(self, slot: int) -> bool:
        """parse_workers를 넘는 작업자는 OCR 모델의 동시 호출 수가 그만큼 클 때만 일한다(설정에서 바꾸면 바로 따른다)."""
        if slot < max(1, self.settings.parse_workers):
            return True
        conn = ocr_model.load_models(stored_environ(self.settings.runtime_dir))[1]
        return conn.configured and conn.concurrency > slot

    def _run_worker(self, slot: int = 0) -> None:
        worked = time.monotonic()
        try:
            while not self._stopping.is_set():
                job = None
                try:
                    if not self._open_slot(slot):
                        keepawake.hold(False)
                        self._processes[slot].close()
                        self._stopping.wait(2)
                        continue
                    job = self.repo.next_job(time.time())
                    if job is None:
                        keepawake.hold(self.repo.has_jobs())  # 다시 시도를 기다리는 문서가 있으면 깨어 있는다
                        if slot and self._processes and time.monotonic() - worked > IDLE_SECONDS:
                            self._processes[slot].close()  # 일이 없는 파서의 메모리를 돌려준다. 하나는 다음 문서를 바로 받게 둔다
                        self._wake.wait(1)
                        self._wake.clear()
                        continue
                    worked = time.monotonic()
                    keepawake.hold(True)
                    try:
                        self.process(job["document_id"], job["run_id"], slot)
                    except Interrupted:
                        self.repo.release_jobs(job["run_id"])
                        break
                    worked = time.monotonic()
                    # 처리가 끝났거나 미뤘다. 어느 쪽도 아니면 남은 작업이 '처리 중'으로 굳지 않게 지운다.
                    left = self.repo.job(job["run_id"])
                    if left and left["running"]:
                        self.repo.drop_job(job["run_id"])
                    self._chunk_wake.set()
                except Exception as exc:  # noqa: BLE001 — 작업자는 죽지 않는다(DB 잠금·디스크 부족 포함)
                    logger.error("Worker task failed (%s)", type(exc).__name__)
                    if job:
                        try:
                            self._fail(job["document_id"], job["run_id"], INTERNAL_ERROR, "internal_error")
                        except Exception:
                            logger.error("Could not record failed task")
                    self._stopping.wait(5)
        finally:
            keepawake.hold(False)
            if self._processes:
                self._processes[slot].close()
            with self._lock_guard:
                self._working -= 1
                last = not self._working
            if last and self._stopping.is_set():
                self._release_lock()

    def get(self, doc_id: str) -> dict:
        if not _ID.fullmatch(doc_id):
            raise MissingDocument()
        doc = self.repo.get(doc_id)
        if not doc:
            raise MissingDocument()
        return doc

    async def store(self, filename: str, chunks: AsyncIterator[bytes]) -> dict:
        name, extension = clean_name(filename)
        doc_id = uuid4().hex
        suffix = f".{extension.lower()}" if extension else ""
        final_name = doc_id + suffix
        final_path = self.settings.uploads / final_name
        temp_path = self.settings.uploads / f"{doc_id}.part"
        total = 0
        sha = hashlib.sha256()
        fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as out:
                async for chunk in chunks:
                    total += len(chunk)
                    sha.update(chunk)
                    out.write(chunk)
            os.replace(temp_path, final_path)
            try:
                return self.repo.create(doc_id, name, extension, total, final_name, source_sha256=sha.hexdigest())
            except BaseException:
                final_path.unlink(missing_ok=True)
                raise
        finally:
            temp_path.unlink(missing_ok=True)

    def store_local(self, source: Path, origin: str, *, expected_sha256: str | None = None,
                    progress: Callable[[int], None] | None = None, name: str | None = None, message: str | None = None) -> dict:
        """expected_sha256: 복사한 바이트의 해시가 다르면(비교한 뒤 파일이 바뀜) 저장하지 않고 Conflict."""
        name, extension = clean_name(name or source.name)
        doc_id = uuid4().hex
        suffix = f".{extension.lower()}" if extension else ""
        final_name = doc_id + suffix
        final_path = self.settings.uploads / final_name
        temp_path = self.settings.uploads / f"{doc_id}.part"
        total = 0
        sha = hashlib.sha256()
        fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as out, source.open("rb") as handle:
                while chunk := handle.read(1024 * 1024):
                    total += len(chunk)
                    sha.update(chunk)
                    out.write(chunk)
                    if progress:
                        progress(len(chunk))
            digest = sha.hexdigest()
            if expected_sha256 and digest != expected_sha256:
                raise Conflict("비교한 뒤 파일 내용이 바뀌었습니다.")
            os.replace(temp_path, final_path)
            try:
                return self.repo.create(doc_id, name, extension, total, final_name,
                                        message or f"허용 폴더에서 가져와 로컬에 저장했습니다({origin}). 아직 처리하지 않았습니다.", source_sha256=digest)
            except BaseException:
                final_path.unlink(missing_ok=True)
                raise
        finally:
            temp_path.unlink(missing_ok=True)

    def same_original(self, source: Path, candidates: list[dict], digest: str) -> dict | None:
        """candidates(이름·크기가 같은 기존 문서) 중 저장된 원본의 SHA-256까지 같은 것."""
        for doc in candidates:
            if doc.get("source_sha256") and doc["source_sha256"] != digest:
                continue
            try:
                path = self._source_path(doc)
                with path.open("rb") as handle:
                    if hashlib.file_digest(handle, "sha256").hexdigest() == digest:
                        return doc
            except (Conflict, OSError):
                continue
        return None

    def plan(self, fmt: str, options: dict | None = None) -> RunPlan:
        """실행 조건을 지금 정한다(app/run_plan.py). 형식에 맞지 않는 옵션은 Conflict."""
        try:
            return run_plan.resolve(fmt, options, self.policies)
        except run_plan.OptionError as exc:
            raise Conflict(str(exc)) from None

    def begin(self, doc_id: str, options: dict | None = None, *, plan: RunPlan | None = None, queue: bool = False,
              unattended: bool = False) -> tuple[dict, str]:
        """처리를 접수한다(문서를 processing으로). 실행 조건은 여기서 정해 process가 그대로 쓴다.
        queue가 아니면 호출자가 process를 직접 부른다."""
        doc = self.get(doc_id)
        plan = plan or self.plan(doc["format"], options)
        run_id = uuid4().hex
        stored = json.dumps({"explicit": plan.explicit, "options": plan.options, "policies": plan.policies}, ensure_ascii=False)
        if not queue:
            self._run_plans[run_id] = plan
        if not self.repo.claim(doc_id, run_id, self.parsers.parser_name(doc["format"]), stored if queue else None, unattended):
            self._run_plans.pop(run_id, None)
            raise Conflict("이미 처리 중인 문서입니다.")
        return self.get(doc_id), run_id

    def enqueue(self, doc_id: str, options: dict | None = None, *, unattended: bool = False) -> dict:
        """options: 사용자가 지정한 원천 계약(텍스트·CSV의 encoding, csv_delimiter)과 파싱 옵션(app/parse_policy.py 항목).
        파싱 설정은 접수할 때 정해진다: 대기 중에 설정 화면에서 바꿔도 이미 접수한 처리는 바뀌지 않는다.
        unattended: 지켜보는 사람이 없는 묶음 작업. 모델 게이트웨이가 응답하지 않으면 실패로 끝내지 않고 나중에 다시 한다."""
        with self._admission_lock:
            doc = self.get(doc_id)
            plan = self.plan(doc["format"], options)
            if doc["latest_run"] and not unattended:  # 결과를 보고 다시 누른 처리는 모델에 새로 묻는다
                plan = replace(plan, options={**plan.options, FRESH_OCR: "on"})
            if doc["status"] == "processing":
                raise Conflict("이미 처리 중인 문서입니다.")
            if self._stopping.is_set() or not any(worker.is_alive() for worker in self._workers):
                self.repo.record_event(doc_id, doc["status"], "처리 워커를 사용할 수 없어 요청을 접수하지 못했습니다.")
                raise QueueUnavailable("처리 워커를 사용할 수 없습니다. 잠시 후 다시 시도해 주세요.")
            processing_doc, _ = self.begin(doc_id, plan=plan, queue=True, unattended=unattended)
        self._wake.set()
        return processing_doc

    def _retry_later(self, run_id: str, job: dict | None, failed: str) -> bool:
        """failed가 'picture'(게이트웨이는 답하는데 그 그림만 실패)면 한 번만 더 해 보고, 그 뒤에는 읽은 데까지를 결과로 낸다."""
        if not job or not job["unattended"] or job["tries"] >= (1 if failed == "picture" else len(GATEWAY_RETRY_MINUTES)):
            return False
        minutes = GATEWAY_RETRY_MINUTES[job["tries"]]
        reason = "OCR 모델이 일부 그림을 읽지 못해" if failed == "picture" else "모델 게이트웨이가 응답하지 않아"
        self.repo.defer_job(run_id, time.time() + minutes * 60, message=f"{reason} {minutes}분 뒤에 다시 처리합니다.")
        return True

    def process(self, doc_id: str, run_id: str, slot: int = 0) -> None:
        parser = self._processes[slot] if self._processes else None
        result_path = None
        temp_path = None
        plan = self._run_plans.pop(run_id, None)
        job = self.repo.job(run_id)
        if plan is None and job:
            plan = RunPlan(**json.loads(job["plan"]))
        explicit = plan.explicit if plan else None
        committed = False
        transient = ""
        try:
            doc = self.get(doc_id)
            source_name = doc["source_file"]
            if source_name != Path(source_name).name or not source_name.startswith(doc_id):
                raise ParserError("저장된 파일 경로를 확인할 수 없습니다.")
            path = self.settings.uploads / source_name
            extension = doc["format"]
            if plan is None:  # begin을 거치지 않은 실행 ID: 지금 값으로 정한다
                plan = self.plan(extension)
            started = time.perf_counter()
            result_name = f"{doc_id}-{run_id}.md"
            result_path = self.settings.results / result_name
            temp_path = self.settings.results / f"{doc_id}-{run_id}.tmp"
            temp_path.unlink(missing_ok=True)  # 중단된 앞선 시도가 남긴 것
            if parser:
                done, transient = parser.call(("convert", path, extension, plan.options, plan.policies, temp_path), self._stopping)
            else:
                before = ocr_model.failure_mark()
                fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8", newline="") as output:
                        done = self.engine.convert(path, extension, plan.options, plan.policies, output)
                finally:
                    transient = ocr_model.failed_since(before)
            if transient and self._retry_later(run_id, job, transient):
                return
            duration_ms = round((time.perf_counter() - started) * 1000)
            files, follow = self._take_out(self.get(doc_id), path, plan, parser) if extension in contained.CONTAINERS else (None, [])
            os.replace(temp_path, result_path)
            try:
                committed = self.repo.finish(doc_id, run_id, status="completed", parser=done.parser,
                                             parser_version=done.parser_version, result_file=result_name, error=None,
                                             warnings=done.warnings, warning_codes=codes_of(done.warnings), ocr_enabled=done.ocr_enabled, duration_ms=duration_ms,
                                             locations=[location.model_dump() for location in done.locations], fidelity=done.fidelity,
                                             evidence=done.evidence, options=explicit, qc_version=qc.rule_key(), contained=files, follow=follow)
                if follow:
                    self._wake.set()
            finally:
                if not committed:
                    result_path.unlink(missing_ok=True)
        except Interrupted:
            raise
        except Crashed:
            if job and not job["crashes"]:
                self.repo.defer_job(run_id, time.time(), crashed=True, message="파서가 처리 중에 종료되어 뒤에서 한 번 더 시도합니다.")
                return
            self._fail(doc_id, run_id, CRASHED, "worker_crashed")
        except Stalled:
            self._fail(doc_id, run_id, STALLED.format(minutes=self.settings.parse_stall_minutes), "parse_stalled")
        except UnsupportedFormat as exc:
            self.repo.finish(doc_id, run_id, status="unsupported", parser=None, parser_version=None, result_file=None, error=str(exc), error_code=exc.code)
        except ParserError as exc:
            if (failed := transient or getattr(exc, "transient", "")) and self._retry_later(run_id, job, failed):
                return
            self._fail(doc_id, run_id, str(exc), exc.code)
        except Exception as exc:
            # Avoid logging raw document contents, file names, or exception text.
            logger.error("Document processing failed (%s)", type(exc).__name__)
            self._fail(doc_id, run_id, INTERNAL_ERROR, "internal_error")
        finally:
            if temp_path:
                temp_path.unlink(missing_ok=True)
        if committed:
            try:
                self.ensure_qc(doc_id, run_id, **({"process": parser} if parser else {}))
            except Interrupted:
                pass  # 원장은 '미평가'로 남아 다음 시작 때 다시 대조한다
            except Exception as exc:  # noqa: BLE001 — 원장은 '미평가'로 남고 조회할 때 다시 계산한다
                logger.info("QC after parse skipped (%s)", type(exc).__name__)

    def _take_out(self, doc: dict, path: Path, plan: RunPlan, parser: ParseProcess | None) -> tuple[list[dict], list[tuple]]:
        """메일의 첨부나 ZIP 속 파일을 꺼내 문서로 등록한다. (안에 든 파일의 행, 이어서 파싱할 문서). 꺼내지 못한 것은 이유를 남긴다."""
        limits = contained.Limits(read=chosen(plan.policies, "attached_files") == "read", archives=doc["format"] != "ZIP" and not doc["zip_level"],
                                  deep=doc["level"] >= contained.MAX_LEVEL, zip_files=self.settings.zip_max_files,
                                  zip_bytes=self.settings.zip_max_mb * 1024 * 1024)
        folder = Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=self.settings.work))
        try:
            try:
                require_space(shutil.disk_usage(self.settings.runtime_dir).free, max(limits.zip_bytes if doc["format"] == "ZIP" else 0, doc["size_bytes"]))
                task = (path, doc["format"], folder, limits)
                items = parser.call(("unpack", *task), self._stopping)[0] if parser else contained.unpack(*task)
            except DiskFull:
                items = [contained.Item("", "안에 든 파일", 0, "no-space")]
            except Interrupted:
                raise
            except Exception as exc:  # noqa: BLE001 — 꺼내지 못해도 이 문서의 결과는 남기고, 읽지 않았다고 적는다
                logger.warning("Taking out contained files failed (%s)", type(exc).__name__)
                items = [contained.Item("", "안에 든 파일", 0, "failed")]
            rows, follow = [], {}
            for item in items:
                child = self._register(doc, item, folder) if item.file else None
                rows.append({"address": item.address, "name": item.name, "size": item.size, "note": item.note, "child_id": child["id"] if child else None})
                if child and (child["status"] == "uploaded" or child.get("retry")) and child["id"] not in follow:
                    fmt = child["format"]
                    retry = child.get("retry") or {}
                    options = json.loads(retry.get("options") or "{}")
                    policies = (json.loads(retry.get("evidence") or "{}") or {}).get("policies") or {}
                    next_plan = self.plan(fmt, {**policies, **options} if retry else None)
                    follow[child["id"]] = (child["id"], uuid4().hex, self.parsers.parser_name(fmt),
                                           json.dumps({"explicit": next_plan.explicit, "options": next_plan.options, "policies": next_plan.policies}, ensure_ascii=False), retry.get("run_id"))
            return rows, list(follow.values())
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _register(self, doc: dict, item: contained.Item, folder: Path) -> dict | None:
        """꺼낸 파일의 문서. 같은 내용·형식의 문서가 이미 있으면 그것을 쓴다. 등록하지 못하면 item.note에 이유를 남긴다."""
        source = folder / item.file
        try:
            with source.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            fmt = clean_name(item.name)[1]
            with self._take_lock:
                child = SourceStore(self.settings.database).documents_by_content([(digest, fmt)]).get((digest, fmt))
                created = child is None
                if created:
                    require_space(shutil.disk_usage(self.settings.runtime_dir).free, item.size)
                    where = f"‘{doc['name']}’(D{doc['seq']})"
                    child = self.store_local(source, "", expected_sha256=digest, name=item.name,
                                             message=f"{where}에서 꺼내 로컬에 저장했습니다. 위치: {item.address}")
                child["retry"] = self.repo.set_level(child["id"], doc["level"] + 1, doc["zip_level"] + (doc["format"] == "ZIP"), created=created)
            return child
        except (DiskFull, OSError) as exc:
            item.note = "no-space" if isinstance(exc, DiskFull) or disk_full(exc) else "failed"
        except (InvalidName, Conflict):
            item.note = "failed"
        finally:
            source.unlink(missing_ok=True)
        return None

    def contained(self, doc_id: str) -> dict:
        """이 문서 안에 든 파일(files)과, 이 문서가 첨부·ZIP 항목으로 든 문서(inside)."""
        self.get(doc_id)
        files = []
        rows = self.repo.contained(doc_id)
        checked = [{"id": row["child_id"], "status": row["status"]} for row in rows if row["child_id"]]
        self._attach_qc(checked)
        verdicts = {child["id"]: child["qc"] for child in checked}
        for row in rows:
            child = {"id": row["child_id"], "seq": row["doc_seq"], "name": row["doc_name"], "format": row["format"], "status": row["status"],
                     "error_code": row["error_code"], "qc": verdicts[row["child_id"]]} if row["child_id"] else None
            files.append({"address": row["address"], "name": row["name"], "size_bytes": row["size"], "note": row["note"], "document": child,
                          "unread": row["unread"], "unread_inside": row["unread_inside"], "reason": contained.why(row) if row["unread"] or row["note"] else None})
        unread = self.repo.unread_files(doc_id)
        return {"files": files, "unread": len(unread), "working": sum(1 for row in unread if row["status"] == "processing"), "inside": self.repo.containers([doc_id]).get(doc_id, [])}

    def _attach_inside(self, docs: list[dict]) -> None:
        found = self.repo.containers(doc["id"] for doc in docs if doc["level"])
        for doc in docs:
            if parents := found.get(doc["id"]):
                doc["inside"] = {**parents[0], "count": len(parents)}

    def _source_path(self, doc: dict) -> Path:
        source_name = doc["source_file"]
        if source_name != Path(source_name).name or not source_name.startswith(doc["id"]):
            raise Conflict("저장된 파일 경로를 확인할 수 없습니다.")
        return self.settings.uploads / source_name

    def original(self, doc_id: str) -> tuple[dict, Path]:
        doc = self.get(doc_id)
        path = self._source_path(doc)
        if not path.is_file():
            raise Conflict("저장된 원본 파일을 찾을 수 없습니다.")
        return doc, path

    def display_original(self, doc_id: str) -> tuple[dict, Path, Path | None]:
        """원문 보기(브라우저)용 Word 원본: 기호 글꼴(Wingdings·Symbol) 글자만 파서 사본과 같은 유니코드 기호로 바꾼 사본.
        구형 Word·PowerPoint(DOC·PPT)는 브라우저가 그릴 수 있는 새 형식 사본이다(파서가 읽는 것과 같은 사본).
        브라우저에는 기호 글꼴이 없을 수 있다. (문서, 보낼 파일, 다 보낸 뒤 지울 임시 폴더 | None). 바꿀 글자가 없으면 원본 그대로."""
        doc, path = self.original(doc_id)
        fmt = doc["format"]
        if fmt in MODERN:
            path, fmt = self._modern_view(doc, path)
        if fmt not in ("DOCX", "DOCM"):
            return doc, path, None
        workdir = Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=self.settings.work))
        target = prepared_copy_path(workdir, fmt)
        try:
            changed = prepare_copy(path, target, fmt, only_if_changed=True, symbols_only=True).changed
        except Exception as exc:  # noqa: BLE001 — 사본을 못 만들면 원본을 그대로 보인다
            logger.warning("Display copy skipped (%s)", type(exc).__name__)
            changed = False
        if not changed:
            shutil.rmtree(workdir, ignore_errors=True)
            return doc, path, None
        return doc, target, workdir

    def _modern_view(self, doc: dict, path: Path) -> tuple[Path, str]:
        """구형 Office 원본의 새 형식 사본(원본 보기용). 시트를 넘길 때마다 다시 만들지 않게 최근 몇 개를 작업 폴더에 둔다."""
        stamp = path.stat().st_mtime_ns
        with self._cache_lock:
            kept = self._modern.get(doc["id"])
            if kept is not None and kept[0] == stamp and kept[1].is_file():
                self._modern.move_to_end(doc["id"])
                return kept[1], kept[2]
        workdir = Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=self.settings.work))
        try:
            copy = modern_copy(path, doc["format"], workdir)
        except ParserError as exc:
            shutil.rmtree(workdir, ignore_errors=True)
            raise Conflict(str(exc)) from exc
        with self._cache_lock:
            replaced = self._modern.pop(doc["id"], None)
            self._modern[doc["id"]] = (stamp, copy.path, copy.format)
            stale = [replaced] if replaced else []
            while len(self._modern) > 4:
                stale.append(self._modern.popitem(last=False)[1])
        for _, old, _ in stale:
            shutil.rmtree(old.parent, ignore_errors=True)
        return copy.path, copy.format

    def source_image(self, doc_id: str, frame: int) -> tuple[bytes, int]:
        """그림 원본의 한 프레임(1부터)을 PNG로: 브라우저가 못 그리는 TIFF·여러 쪽 그림, EXIF 방향 적용. (PNG, 프레임 수)"""
        doc, path = self.original(doc_id)
        if doc["format"] not in IMAGE_FORMATS:
            raise Conflict("그림 원본이 아닙니다.")
        from app.adapters.ocr import RENDER_PIXELS, _png, fit_pixels
        try:
            from PIL import Image, ImageOps
            # 보기는 요청한 한 장만 그린다: OCR 예산(프레임 수·전체 화소)이 아니라 그 장의 해상도만 본다.
            with Image.open(path, formats=sorted(set(IMAGE_FORMATS.values()))) as image:
                if image.format != IMAGE_FORMATS[doc["format"]]:
                    raise Conflict("확장자와 실제 이미지 형식이 다릅니다.")
                total = int(getattr(image, "n_frames", 1) or 1)
                if not 1 <= frame <= total:
                    raise Conflict(f"프레임은 1~{total}입니다.")
                image.seek(frame - 1)
                return _png(fit_pixels(ImageOps.exif_transpose(image).copy(), RENDER_PIXELS)), total
        except Conflict:
            raise
        except Exception as exc:  # noqa: BLE001 — 손상·지원하지 않는 그림
            raise Conflict("그림 원본을 읽을 수 없습니다.") from exc

    def _pdf_original(self, doc_id: str):
        doc, path = self.original(doc_id)
        if doc["format"] != "PDF":
            raise Conflict("PDF 원본이 아닙니다.")
        return path

    def source_page(self, doc_id: str, page: int) -> tuple[bytes, int]:
        """PDF 원본 한 쪽(1부터)을 PNG로. (PNG, 쪽 수)"""
        path = self._pdf_original(doc_id)
        try:
            return original_view.page(path, page)
        except original_view.ViewError as exc:
            raise Conflict(str(exc)) from exc

    def source_page_find(self, doc_id: str, page: int, needle: str, ignore_spaces: bool = False) -> dict:
        """PDF 원본 한 쪽에서 찾은 글자의 상자(그 쪽 그림에 대한 비율). 원본 글자 찾기와 같은 기준이다."""
        path = self._pdf_original(doc_id)
        try:
            return original_view.find(path, page, needle, ignore_spaces)
        except original_view.ViewError as exc:
            raise Conflict(str(exc)) from exc

    def source_page_locate(self, doc_id: str, page: int, text: str, near: list[str], nth: int, box: str) -> dict:
        """결과의 칸·줄이나 자동 대조의 상자가 PDF 원본 한 쪽의 어디인지(그 쪽 그림에 대한 비율)."""
        path = self._pdf_original(doc_id)
        try:
            corners = tuple(float(value) for value in box.split(",")) if box else None
        except ValueError as exc:
            raise Conflict("상자는 왼쪽,위,오른쪽,아래 숫자 네 개입니다.") from exc
        if corners is not None and (len(corners) != 4 or not all(map(math.isfinite, corners))) or not corners and not text.strip():
            raise Conflict("찾을 글이나 상자가 필요합니다.")
        try:
            return original_view.locate(path, page, text, near, nth, corners)
        except original_view.ViewError as exc:
            raise Conflict(str(exc)) from exc

    def source_media(self, doc_id: str, part: str) -> tuple[bytes, str]:
        """통합문서 안 그림 한 장(원본 보기의 셀 위 그림·칸 안 그림): (바이트, 형식)."""
        doc, path = self.original(doc_id)
        fmt = doc["format"]
        if fmt == "XLS":
            path, fmt = self._modern_view(doc, path)
        if fmt not in WORKBOOKS:
            raise Conflict("통합문서 원본이 아닙니다.")
        try:
            return original_view.media(path, part)
        except original_view.ViewError as exc:
            raise Conflict(str(exc)) from exc

    def source_preview(self, doc_id: str, sheet: str | None, cell: str) -> dict:
        doc, path = self.original(doc_id)
        fmt = doc["format"]
        if fmt == "XLS":
            path, fmt = self._modern_view(doc, path)
        try:
            if fmt in WORKBOOKS:
                return original_view.sheet(path, sheet, cell)
            if fmt in TEXT_FORMATS:
                text = self.parsers.text.read_source(path, limit=60_001)
                return {"kind": "text", "text": text[:60_000], "truncated": len(text) > 60_000}
        except original_view.ViewError as exc:
            raise Conflict(str(exc)) from exc
        except (ParserError, OSError) as exc:
            raise Conflict(str(exc) if isinstance(exc, ParserError) else "저장된 원본을 읽을 수 없습니다.") from exc
        raise Conflict("이 형식은 원본 파일로 열어 확인할 수 있습니다.")

    # ------------------------------------------------------------ 원본 글자·자동 대조
    def source_text(self, doc_id: str, dialect: dict | None = None) -> tuple[dict, SourceText]:
        """파서와 별개로 읽은 원본 글자(app/source_text.py). dialect: 그 실행에 기록된 인코딩·구분자."""
        doc, path = self.original(doc_id)
        key = (doc_id, (dialect or {}).get("encoding"), (dialect or {}).get("delimiter"), (dialect or {}).get("hidden"),
               tuple(sorted(((dialect or {}).get("policies") or {}).items())), json.dumps((dialect or {}).get("model_tables"), sort_keys=True))
        with self._cache_lock:
            cached = self._sources.get(key)
            if cached is not None:
                self._sources.move_to_end(key)
                return doc, cached
        try:
            if doc["format"] in OOXML_FORMATS:
                check_archive(path)  # 압축 폭탄·위험 경로
            source = read_source(path, doc["format"], self.settings, dialect)
        except SourceUnavailable as exc:
            raise Conflict(str(exc)) from exc
        except ParserError as exc:
            raise Conflict(str(exc)) from exc
        except OSError as exc:
            raise Conflict("저장된 원본을 읽을 수 없습니다.") from exc
        with self._cache_lock:
            self._sources[key] = source
            while len(self._sources) > 3:
                self._sources.popitem(last=False)
        return doc, source

    def source_text_for(self, doc_id: str, run_id: str | None = None) -> tuple[dict, SourceText, dict]:
        """원본 글자와 읽은 조건(basis). run_id가 있으면 그 실행을 만든 조건(파싱 설정·인코딩·구분자·숨긴 칸)으로 읽고,
        없으면 문서 기본 보기(추천 기본값)다. 이 문서의 성공 실행이 아니면 MissingRun."""
        if run_id is None:
            doc, source = self.source_text(doc_id)
            return doc, source, run_plan.basis(doc["format"], None, None)
        doc = self.get(doc_id)
        run = self._run_for(doc_id, run_id)
        stored = self.repo.parse_run(doc_id, run["run_id"]) or {}
        try:
            evidence = json.loads(stored["evidence"]) if stored.get("evidence") else None
        except ValueError as exc:
            raise Conflict("저장된 실행 근거를 읽을 수 없습니다.") from exc
        _, source = self.source_text(doc_id, source_dialect(doc["format"], evidence))
        return doc, source, run_plan.basis(doc["format"], run["run_id"], evidence)

    def _run_for(self, doc_id: str, run_id: str | None) -> dict:
        runs = self.repo.parse_runs(doc_id)
        if not runs:
            raise Conflict("성공한 파싱 결과가 없어 원본과 대조할 수 없습니다.")
        if run_id is None:
            return next((run for run in runs if run["is_latest"]), runs[0])
        run = next((run for run in runs if run["run_id"] == run_id), None)
        if run is None:
            raise MissingRun()
        return run

    @contextmanager
    def _qc_turn(self, run_id: str, apart: bool) -> Iterator[None]:
        with self._qc_runs[hash(run_id) % len(self._qc_runs)]:
            if apart:
                yield
            else:
                with self._qc_here:
                    yield

    def ensure_qc(self, doc_id: str, run_id: str, *, process: ParseProcess | None = None) -> dict:
        """그 실행의 자동 대조 원장(현재 규칙 버전). process를 주면 원본 읽기와 대조를 그 파서 프로세스에서 한다."""
        ledger = self.repo.qc_run(doc_id, run_id, qc.rule_key())
        if ledger and ledger["state"] == "done":
            return json.loads(ledger["result"])
        with self._qc_turn(run_id, process is not None):
            ledger = self.repo.qc_run(doc_id, run_id, qc.rule_key())
            if ledger and ledger["state"] == "done":
                return json.loads(ledger["result"])
            doc = self.get(doc_id)
            stored = self.parse_run(doc_id, run_id)
            started = time.perf_counter()
            if doc["format"] in IMAGE_FORMATS or doc["format"] == "SVG":
                result = image_only(stored["markdown"], doc["format"], stored["parser"])
            else:
                evidence = stored.get("evidence") or {}
                try:
                    if process:
                        result = self._assess_apart(process, doc_id, stored, evidence)
                    else:
                        _, source = self.source_text(doc_id, source_dialect(doc["format"], evidence))
                        result = verify_result(source, stored["markdown"], stored["locations"], stored["parser"], doc["format"], evidence)
                except Conflict as exc:
                    self.repo.mark_qc(doc_id, run_id, qc.rule_key(), "unavailable", str(exc))
                    raise
            spots = result.pop("spots")
            header = {**result, "computed_at": now()}
            self.repo.save_qc(doc_id, run_id, qc.rule_key(), header, spots,
                              qc.machine_state(result["spots_total"], result["reasons"]),
                              round((time.perf_counter() - started) * 1000), qc.settled_state(result["reasons"]))
            return header

    def _assess_apart(self, process: ParseProcess, doc_id: str, stored: dict, evidence: dict) -> dict:
        doc, path = self.original(doc_id)
        try:
            state, value = process.call(("assess", path, doc["format"], stored["markdown"], stored["locations"], stored["parser"], evidence),
                                        self._stopping)[0]
        except (Crashed, Stalled):
            raise Conflict("원본을 대조하는 중에 파서가 종료되거나 멈췄습니다.") from None
        if state != "done":
            raise Conflict(value)
        return value

    def verify(self, doc_id: str, run_id: str | None = None, *, severity: list[str] | None = None, unit: str | None = None,
               kind: list[str] | None = None, order: str = "priority", offset: int = 0, limit: int = MAX_SPOTS,
               unreviewed: bool = False) -> dict:
        """파싱 결과를 원본 글자와 자동 대조한 원장(판정이 아니라 사람이 볼 곳의 후보)."""
        doc = self.get(doc_id)
        run = self._run_for(doc_id, run_id)
        header = self.ensure_qc(doc_id, run["run_id"])
        verdicts, counts = self.repo.review_verdicts(doc_id, run["run_id"])
        spots, matched = self.repo.qc_findings(doc_id, run["run_id"], qc.rule_key(), severity=severity, unit=unit, kind=kind,
                                               order=order, offset=offset, limit=limit,
                                               exclude_statuses=("correct", "wrong", "unclear") if unreviewed else None)
        top_spots, _ = self.repo.qc_findings(doc_id, run["run_id"], qc.rule_key(), order="priority", limit=20)
        stale = run["is_latest"] and doc["status"] != "completed"
        history = self.repo.qc_history(doc_id, run["run_id"], qc.rule_key())
        reasons = list(header.get("reasons", []))
        if history:
            before = history[0]
            reasons.append(qc.reason("rules_changed", f"대조 규칙이 바뀌어 이 실행을 다시 대조했습니다(이전 규칙 {before['rule_version']}: 의심점 "
                                     f"{before['spots_total'] or 0}곳 → 지금 {header.get('spots_total', 0)}곳). 이전 검수 판정과 근거(V번호·메모)는 그대로입니다.",
                                     blocking=False, previous=before["rule_version"]))
        if not run["is_latest"]:
            reasons.append(qc.reason("newer_success", "이 실행 뒤에 더 최근의 성공 결과가 있습니다.", blocking=False))
        unread = self.repo.unread_at_run(doc_id, run["run_id"]) if doc["format"] in contained.CONTAINERS else []
        if unread is None:
            reasons.append(qc.reason("files_unknown", "이 실행의 첨부·내부 파일 처리 기록이 없어 확인할 수 없습니다."))
        elif unread:
            reasons.append(qc.unread_files_reason(len(unread), [(row["name"], contained.why(row)) for row in unread[:3]]))
        stored = self.repo.qc_all(doc_id, run["run_id"], qc.rule_key())
        omitted = max(0, int(header.get("spots_total") or 0) - len(stored))  # 상세 없이 센 차이(전체 상한을 넘음)
        gate = qc.gate(stored, reasons, verdicts, counts.get("open", 0) + counts.get("unclear", 0), counts.get("wrong", 0),
                       stale=stale, omitted=omitted)
        following = offset + len(spots)
        if readings := self.repo.spot_readings(doc_id, run["run_id"]):
            spots = [{**spot, "reading": readings[spot["id"]]} if spot.get("id") in readings else spot for spot in spots]
        return {"id": doc_id, "run_id": run["run_id"], "completed_at": run["completed_at"], "parser_version": run["parser_version"],
                **header, "qc_state": "done", "spots": spots, "spots_matched": matched,
                "page": {"offset": offset, "limit": limit, "order": order, "next": following if following < matched else None},
                "top_spots": top_spots, "gate": gate, "verdicts": verdicts, "rule_history": history,
                "is_latest": bool(run["is_latest"]), "document_status": doc["status"]}

    def chunk_findings(self, doc_id: str, run_id: str, limit: int) -> tuple[list[dict], dict]:
        """청크에 붙일 검수 항목('맞음'이 아닌 것)과 문서 판정 상태(gate)."""
        data = self.verify(doc_id, run_id, limit=1)
        reviews = self.repo.run_reviews(doc_id, run_id)
        by_finding: dict[str, dict] = {}
        for review in reviews:
            if review["finding_id"] and review["finding_id"] not in by_finding:
                by_finding[review["finding_id"]] = review
        resolved = {fid for fid, review in by_finding.items() if review["status"] == "correct"}
        spots, _ = self.repo.qc_findings(doc_id, run_id, qc.rule_key(), order="priority", limit=limit, exclude_statuses=("correct",))
        entries: list[dict] = []
        for spot in spots:
            review = by_finding.get(spot.get("id") or "")
            entries.append({**spot, "review": _review_ref(review) if review else None})
        known = {spot.get("id") for spot in spots}
        for review in reviews:
            if review["status"] == "correct" or not review["line"] or (review["finding_id"] and review["finding_id"] in known):
                continue
            if review["finding_id"] and review["finding_id"] in resolved:
                continue
            entries.append({"key": f"V{review['id']}", "id": review["finding_id"], "severity": review["severity"] or "medium",
                            "kind": review["kind"], "message": review["note"], "page": review["page"], "sheet": review["sheet"],
                            "cell": review["cell"], "line": review["line"], "line_end": review["line_end"] or review["line"],
                            "source_hit": review["source_hit"] or "", "result_hit": review["result_hit"] or "", "review": _review_ref(review)})
        weight = {"wrong": 0, "unclear": 1, "open": 2}
        entries.sort(key=lambda entry: (weight.get((entry.get("review") or {}).get("status"), 3), entry.get("rank", 10**9)))
        return entries, data.get("gate") or {}

    def finding(self, doc_id: str, run_id: str | None, ref: str) -> dict:
        """원장의 의심점 하나(S번호 또는 finding ID)."""
        self.get(doc_id)
        run = self._run_for(doc_id, run_id)
        self.ensure_qc(doc_id, run["run_id"])
        if not (qc.SPOT_KEY.fullmatch(ref) or qc.FINDING_ID.fullmatch(ref)):
            raise Conflict("S번호(예: S3) 또는 finding ID(F로 시작하는 13자리)를 넣으세요.")
        spot = self.repo.qc_finding(doc_id, run["run_id"], qc.rule_key(), ref)
        if spot is None:
            raise Conflict(f"{ref} 자동 대조 지점이 없습니다. 자동 대조를 다시 확인하세요.")
        return {**spot, "run_id": run["run_id"], "rule_version": qc.rule_key()}

    def reread(self, doc_id: str, run_id: str | None, ref: str) -> dict:
        """의심점의 자리를 원본에서 오려 OCR 모델로 다시 읽고 기록한다. 결과와 판정은 바꾸지 않는다."""
        from app import reread
        from app.adapters.ocr import ModelOcr
        spot = self.finding(doc_id, run_id, ref)
        path = self._pdf_original(doc_id)
        if not spot.get("bbox") or not spot.get("page"):
            raise Conflict("이 의심점은 원본의 자리가 기록되지 않아 다시 읽을 수 없습니다.")
        ocr = ModelOcr(self.settings, options={FRESH_OCR: "on"})
        if not ocr.configured:
            raise Conflict("OCR 모델이 연결되지 않았습니다. '모델 연결 > 비전·OCR 모델'에서 연결한 뒤 다시 읽으세요.")
        (box,), = original_view.locate(path, spot["page"], "", [], 0, tuple(spot["bbox"]))["hits"]
        try:
            text = ocr.reread(reread.picture(path, spot["page"], box)).text
        except ParserError as exc:
            raise Conflict(f"모델이 답하지 않았습니다. {exc}") from exc
        return self.repo.save_spot_reading(doc_id, spot["run_id"], spot["id"], {
            "text": text, "model": ocr.judge_name, "same_model": spot.get("source_layer") == "ocr_model" and not ocr.split,
            **reread.compare(text, spot.get("source") or "", spot.get("result") or "")})

    @staticmethod
    def _qc_state(row: dict) -> str | None:
        """목록·깔때기용 문서 판정 상태(최신 성공 실행, 사람 판정 합침)."""
        if not row["result_file"]:
            return None
        if row["qc_state"] in (None, "pending"):
            return "pending"
        if row["qc_state"] != "done":
            return "unavailable"
        reviews = row["reviews"]
        unresolved = max(0, (row["spots_total"] or 0) - row["resolved"])
        if unresolved or reviews.get("open") or reviews.get("unclear") or reviews.get("wrong"):
            return "needs_review"
        if row["unread_files"]:
            return "undetermined"
        return row["settled"] or ("undetermined" if row["blocking"] else "pass_candidate")

    def qc_patterns(self, seed: int) -> dict:
        version = qc.rule_key()
        return {"rule_version": version, **self.repo.qc_patterns(version, seed=seed)}

    def qc_sample(self, mode: str, limit: int, seed: int) -> dict:
        version = qc.rule_key()
        return {"rule_version": version, **self.repo.qc_sample(version, mode=mode, limit=limit, seed=seed)}

    def qc_summary(self) -> dict:
        """처리 깔때기: 반입 전체 → 파싱 완료 → 자동 대조 → 판정 상태. 마지막 단계만 보고 처리율을 말하지 않도록 분모를 함께 준다."""
        rows = self.repo.qc_overview_all(qc.rule_key())
        out = {"rule_version": qc.rule_key(), "documents": len(rows), "taken_out": sum(1 for row in rows if row["level"]), "parsed": 0, "qc_done": 0, "qc_pending": 0,
               "qc_unavailable": 0, "states": {state: 0 for state in ("needs_review", "undetermined", "no_findings", "pass_candidate")},
               "not_parsed": {}, "human_decided": 0, "processing": 0, "qc_stale": 0, "reverify": dict(self.reverify_state)}
        out["previous_results"] = {}
        for row in rows:
            if row["status"] == "processing":
                out["processing"] += 1
            state = self._qc_state(row)
            if state is not None and row["status"] != "completed":
                out["previous_results"][row["status"]] = out["previous_results"].get(row["status"], 0) + 1
                state = None
            if state is None:
                if row["status"] != "processing":
                    key = row["error_code"] or row["status"]
                    out["not_parsed"][key] = out["not_parsed"].get(key, 0) + 1
                continue
            out["parsed"] += 1
            if state == "pending":
                out["qc_pending"] += 1
                if row["stale"]:
                    out["qc_stale"] += 1
                continue
            if state == "unavailable":
                out["qc_unavailable"] += 1
                continue
            out["qc_done"] += 1
            out["states"][state] += 1
            if any(row["reviews"].get(status) for status in ("correct", "wrong", "unclear")):
                out["human_decided"] += 1
        return out

    def documents_page(self, *, query: str = "", status: str = "all", formats: list[str] | None = None, sort: str = "recent",
                       cursor: str | None = None, limit: int = 50, qc_state: str | None = None) -> dict:
        stamp = self.repo.stamp()  # 읽기 전에 잡는다: 읽는 사이에 바뀌면 화면이 다음 확인에서 다시 읽는다

        def matches(row: dict) -> bool:
            return row["status"] == "completed" and self._qc_state(row) == qc_state

        page = self.repo.list_page(query=query, status=status, formats=formats, sort=sort, cursor=cursor, limit=limit,
                                   qc_filter=(qc.rule_key(), matches) if qc_state else None)
        self._attach_qc(page["documents"])
        self._attach_chunks(page["documents"])
        self._attach_inside(page["documents"])
        return {**page, "stamp": stamp}

    def documents_by_id(self, ids: list[str]) -> list[dict]:
        docs = self.repo.get_many([doc_id for doc_id in ids if _ID.fullmatch(doc_id)])
        self._attach_qc(docs)
        self._attach_chunks(docs)
        self._attach_inside(docs)
        return docs

    def _attach_chunks(self, docs: list[dict]) -> None:
        if not docs:
            return
        key = chunk_index.strategy_key(self.chunk_settings.current()[0])
        rows = self.repo.chunk_overview_for(doc["id"] for doc in docs)
        for doc in docs:
            row = rows.get(doc["id"])
            if not row or not row["latest"]:
                doc["chunks"] = None
            elif row["run_id"] != row["latest"] or (row["strategy_key"] != key and not row["strategy_key"].startswith("doc:")):
                doc["chunks"] = {"state": "pending", "count": 0}
            elif row["state"] != "ready":
                doc["chunks"] = {"state": "failed", "count": 0, "error": row["error"]}
            else:
                doc["chunks"] = {"state": "ready", "count": row["chunk_count"]}

    def _attach_qc(self, docs: list[dict]) -> None:
        if not docs:
            return
        rows = {row["id"]: row for row in self.repo.qc_overview_for(qc.rule_key(), [doc["id"] for doc in docs])}
        for doc in docs:
            row = rows.get(doc["id"])
            state = self._qc_state(row) if row else None
            label = "규칙 변경 · 다시 대조 대기" if state == "pending" and row and row["stale"] else qc.STATE_LABELS.get(state, "")
            previous = bool(state) and doc["status"] != "completed"
            if previous:
                label = f"이전 성공본 · {label}"
            doc["qc"] = {"state": state, "label": label, "previous": previous, "wrong": (row["reviews"].get("wrong", 0) if row else 0),
                         "unresolved": max(0, (row["spots_total"] or 0) - row["resolved"]) if row and state not in (None, "pending", "unavailable") else None} if state else None

    # ------------------------------------------------------------ 검수 요청(V번호)
    def create_review(self, payload: dict) -> tuple[dict, bool]:
        doc = self.get(payload["document_id"])
        fields = dict(payload)
        run_id = fields.get("run_id")
        if run_id is None:
            runs = self.repo.parse_runs(doc["id"])
            latest = next((run for run in runs if run["is_latest"]), runs[0] if runs else None)
            fields["run_id"] = latest["run_id"] if latest else None
        elif not self.repo.parse_run(doc["id"], run_id):
            raise MissingRun()
        ref = fields.get("finding_id") or fields.get("spot")
        if ref:
            if not fields["run_id"]:
                raise Conflict("성공한 파싱 결과가 없어 자동 대조 지점을 찾을 수 없습니다.")
            spot = self.finding(doc["id"], fields["run_id"], ref)
            fields["spot"], fields["finding_id"], fields["rule_version"] = spot["key"], spot["id"], spot["rule_version"]
            for key, value in (("kind", spot["kind"]), ("severity", spot["severity"]), ("page", spot["page"]),
                               ("sheet", spot["sheet"]), ("cell", spot["cell"]), ("line", spot["line"]), ("line_end", spot["line_end"]),
                               ("ref", spot["ref"]), ("source_text", spot["source"]), ("source_hit", spot["source_hit"]),
                               ("result_text", spot["result"]), ("result_hit", spot["result_hit"])):
                if fields.get(key) in (None, "") and value not in (None, ""):
                    fields[key] = value
            fields["note"] = fields.get("note") or spot["message"]
        if not (fields.get("note") or "").strip():
            raise Conflict("무엇을 확인할지(note)를 적어 주세요.")
        fields["kind"] = fields.get("kind") or ("agent" if fields.get("origin") == "agent" else "manual")
        return self.repo.create_review(doc["id"], fields)

    def parse_runs(self, doc_id: str) -> list[dict]:
        self.get(doc_id)
        return self.repo.parse_runs(doc_id)

    def parse_run(self, doc_id: str, run_id: str) -> dict:
        self.get(doc_id)
        run = self.repo.parse_run(doc_id, run_id) if _ID.fullmatch(run_id) else None
        if run is None:
            raise MissingRun()
        try:
            markdown = (self.settings.results / run.pop("result_key")).read_text(encoding="utf-8")
            evidence = json.loads(run["evidence"]) if run.get("evidence") else None
            return {**run, "markdown": markdown, "warnings": json.loads(run["warnings"]), "locations": json.loads(run["locations"]),
                    "fidelity": json.loads(run["fidelity"]) if run.get("fidelity") else None,
                    "evidence": evidence, **ocr_counts(evidence),
                    "options": json.loads(run["options"]) if run.get("options") else None,
                    "warning_codes": json.loads(run["warning_codes"]) if run.get("warning_codes") else None}
        except (OSError, ValueError) as exc:
            raise Conflict("저장된 실행 결과를 읽을 수 없습니다.") from exc

    def inspect(self, doc_id: str) -> dict:
        """구조(하위 문서·링크)를 분석해 결과를 보관한다."""
        doc = self.get(doc_id)
        result = inspect_file(self._source_path(doc), doc["name"], Budget(signatures=self.settings.drm_signatures))
        payload = {"id": doc_id, "name": doc["name"], "format": doc["format"], "inspected_at": now(), **result}
        target = self.settings.structures / f"{doc_id}.json"
        temp = self.settings.structures / f"{doc_id}.{uuid4().hex}.tmp"
        with open(temp, "w", encoding="utf-8") as output:
            json.dump(payload, output, ensure_ascii=False)
        os.replace(temp, target)
        return payload

    def structure(self, doc_id: str) -> dict:
        self.get(doc_id)
        try:
            return json.loads((self.settings.structures / f"{doc_id}.json").read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise Conflict("구조 분석 결과가 없습니다.") from exc
        except (OSError, ValueError) as exc:
            raise Conflict("저장된 구조 분석 결과를 읽을 수 없습니다.") from exc

    def result(self, doc_id: str) -> dict:
        doc = self.get(doc_id)
        if not doc["result_file"]:
            raise Conflict("완료된 파싱 결과가 없습니다.")
        run_id = doc["latest_run"]
        if run_id is None:
            raise Conflict("저장된 결과를 확인할 수 없습니다.")
        parser = doc.get("result_parser")
        parser_version = doc.get("result_parser_version")
        if not parser or not parser_version:
            raise Conflict("저장된 결과 정보를 확인할 수 없습니다.")
        run = self.repo.parse_run(doc_id, run_id)
        try:
            markdown = (self.settings.results / (run["result_key"] if run else result_name(doc_id, run_id))).read_text(encoding="utf-8")
        except OSError as exc:
            raise Conflict("저장된 결과 파일을 찾을 수 없습니다.") from exc
        try:
            warnings = json.loads(doc.get("result_warnings") or "[]")
            if not isinstance(warnings, list) or any(not isinstance(warning, str) for warning in warnings):
                warnings = []
        except (ValueError, TypeError):
            warnings = []
        fidelity = None
        if run and run.get("fidelity"):
            try:
                fidelity = json.loads(run["fidelity"])
            except ValueError:
                fidelity = None
        try:
            codes = json.loads(run["warning_codes"]) if run and run.get("warning_codes") else None
        except ValueError:
            codes = None
        timing = None
        if doc["format"] == "PDF" and run and run.get("evidence"):
            try:
                evidence = json.loads(run["evidence"])
                if isinstance(evidence, dict):
                    timing = evidence.get("ocr_timing")
            except ValueError:
                pass
        return {"id": doc_id, "markdown": markdown, "parser": parser, "parser_version": parser_version, "is_stale": doc["status"] != "completed", "warnings": warnings, "fidelity": fidelity,
                "duration_ms": run.get("duration_ms") if run else None, "ocr_timing": timing,
                "warning_codes": codes if codes is not None and len(codes) == len(warnings) else None,
                "run_id": run_id, "locations": json.loads(run["locations"]) if run and run.get("locations") else []}
