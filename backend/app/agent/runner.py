"""작업 도구가 만든 묶음을 콘솔 서버가 이어서 등록·접수한다: OpenCode를 닫아도, 서버를 다시 켜도 남은 파일이 처리된다.

묶음 기록(runtime/agent)과 진행 규칙은 작업 도구의 것(app/agent/ops.py)을 그대로 쓰고, HTTP 대신 서비스를 직접 부른다.
묶음 기록은 이 PC의 작업 도구만 쓰며, 파일을 읽을 허용 폴더는 묶음을 만들 때 적혀 있다.
"""
from __future__ import annotations

import logging
import re
import threading
import time

from app.agent.client import ApiError
from app.agent.ops import HEARTBEAT_SECONDS, Ops
from app.folder_import import file_sha256
from app.service import Conflict, DocumentService, InvalidName, MissingDocument, QueueUnavailable
from app.source_service import Busy, SourceError, SourceService

logger = logging.getLogger(__name__)


_SCAN = re.compile(r"/api/live/sources/([^/]+)/scans/([^/]+)(/items|/apply)?")


class ServiceApi:
    """Ops가 묶음을 진행할 때 쓰는 API 호출을 서비스 호출로 바꾼다."""

    base = None
    fixed = True

    def __init__(self, service: DocumentService, sources: SourceService | None = None):
        self.service = service
        self.sources = sources

    def _sources(self, fn, *args, **kwargs):
        if self.sources is None:
            raise ApiError(404, "원천 장부가 없습니다.")
        try:
            return fn(*args, **kwargs)
        except SourceError as exc:
            raise ApiError(400, str(exc)) from None
        except (Busy, Conflict) as exc:
            raise ApiError(409, str(exc)) from None
        except KeyError:
            raise ApiError(404, "원천이나 비교를 찾을 수 없습니다.") from None

    def get(self, path: str, **params):
        if path == "/api/live/parsers":
            return {"routes": self.service.parsers.routes()}
        if path.startswith("/api/live/sources/"):
            match = _SCAN.fullmatch(path)
            if match and match.group(3) == "/items":
                self._sources(self.sources.scan_of, match.group(1), match.group(2))
                return self.sources.store.scan_items(match.group(2), verdict=params.get("verdict", ""),
                                                     offset=int(params.get("offset", 0)), limit=int(params.get("limit", 100)))
            if match:
                return self._sources(self.sources.scan_of, match.group(1), match.group(2))
            return self._sources(self.sources.get, path.rsplit("/", 1)[-1])
        ids = params.get("ids")
        if ids:
            return {"documents": self.service.repo.get_many(ids.split(","))}
        return {"documents": self.service.repo.list_all()}

    def post(self, path: str, payload: dict | None = None, timeout: float | None = None):
        payload = payload or {}
        if path == "/api/live/sources/runs":
            return self._sources(self.sources.run_folder, payload.get("path", ""))
        match = _SCAN.fullmatch(path)
        if match and match.group(3) == "/apply":
            return self._sources(self.sources.apply, match.group(1), match.group(2), record_missing=bool(payload.get("record_missing")),
                                 parse=bool(payload.get("parse")), via=payload.get("via", "agent"))
        doc_id = path.split("/")[-2]
        try:
            return self.service.enqueue(doc_id, unattended=True)
        except MissingDocument:
            raise ApiError(404, "문서를 찾을 수 없습니다.") from None
        except Conflict as exc:
            raise ApiError(409, str(exc)) from None
        except QueueUnavailable as exc:
            raise ApiError(503, str(exc)) from None

    def upload(self, path, name: str):
        try:
            return self.service.store_local(path, str(path))
        except InvalidName as exc:
            raise ApiError(400, str(exc)) from None

    def source_digest(self, doc_id: str) -> str:
        try:
            return file_sha256(self.service.original(doc_id)[1])
        except (Conflict, MissingDocument):
            raise ApiError(409, "저장된 원본 파일을 찾을 수 없습니다.") from None


class BatchRunner:
    def __init__(self, service: DocumentService, sources: SourceService | None = None):
        self.service = service
        self.sources = sources
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        ops = Ops(self.service.settings.runtime_dir, api=ServiceApi(self.service, self.sources), roots=[], server=True)
        self._beat(ops, time.time())
        # 한 회차가 길어도 표시가 낡지 않게 따로 남긴다.
        for name, target in (("batch-runner", self._run), ("batch-heartbeat", self._heartbeat)):
            thread = threading.Thread(target=target, args=(ops,), name=name, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=10)

    def _beat(self, ops: Ops, at: float) -> None:
        try:
            with ops.store.locked():
                ops.store.save("runner", {"at": at})
        except Exception as exc:  # noqa: BLE001 — 표시를 못 남겨도 처리는 계속한다
            logger.warning("Batch runner heartbeat failed (%s)", type(exc).__name__)

    def _heartbeat(self, ops: Ops) -> None:
        while not self._stop.wait(HEARTBEAT_SECONDS / 3):
            self._beat(ops, time.time())
        self._beat(ops, 0)

    def _run(self, ops: Ops) -> None:
        while not self._stop.is_set():
            delay = 2.0
            try:
                if ops.has_unfinished():
                    delay = ops.pump_once() or delay
            except Exception as exc:  # noqa: BLE001 — 한 회차의 실패가 이어 가기를 끝내지 않는다
                logger.warning("Batch runner round failed (%s)", type(exc).__name__)
                delay = 10.0
            self._stop.wait(delay)
