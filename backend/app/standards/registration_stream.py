"""등록 요청의 수명과 SSE 구독을 분리하고 마지막 수신 번호부터 이어 보낸다."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import json
import re

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

_current = ContextVar("registration_progress", default=None)


@contextmanager
def track(operation):
    token = _current.set(operation)
    try:
        yield
    finally:
        _current.reset(token)


def stage(name):
    run = _current.get()
    if run is not None:
        run.report(name)


def answer_callback():
    run = _current.get()
    return run.preview if isinstance(run, Run) and run.stage == "question" else None


def _answer_prefix(content):
    # 미완성 JSON에서 첫 필드인 answer 문자열만 읽는다. escape가 잘리면 다음 조각을 기다린다.
    if content.lstrip().startswith("<think>"):
        content = content.partition("</think>")[2]
    start = re.match(r'^\s*\{\s*"answer"\s*:\s*"', content)
    if not start:
        return ""
    part = content[start.end()-1:start.end()+9600]
    try:
        text, _ = json.JSONDecoder().raw_decode(part)
    except ValueError:
        try:
            text = json.loads(part + '"')
        except ValueError:
            return ""
    if "<" in text or any(0xD800 <= ord(c) <= 0xDFFF for c in text):
        return ""
    return text[:1600]


def _frame(seq, kind, value):
    return f"id: {seq}\nevent: {kind}\ndata: {json.dumps(value)}\n\n"


def response(iterator):
    return StreamingResponse(iterator, media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class Run:
    def __init__(self, execute):
        self.loop = asyncio.get_running_loop()
        self.frames = []
        self.ready = asyncio.Event()
        self.stage = ""
        self.shown = ""
        self.done = False
        self.worker = asyncio.create_task(asyncio.to_thread(self._work, execute))

    def _work(self, execute):
        try:
            with track(self):
                self.emit("result", execute())
        except HTTPException as exc:
            self.emit("failure", {"status": exc.status_code, "message": exc.detail})
        except Exception:
            self.emit("failure", {"status": 500, "message": "요청 처리에 실패했습니다. 작업표를 다시 확인하세요."})

    def report(self, name):
        if self.stage != name:
            self.stage = name
            self.emit("stage", name)

    def emit(self, kind, value):
        self.loop.call_soon_threadsafe(self._append, kind, value)

    def _append(self, kind, value):
        self.frames.append(_frame(len(self.frames)+1, kind, value))
        self.done = kind in ("result", "failure")
        self.ready.set()

    def preview(self, content):
        text = _answer_prefix(content)
        if len(text) > len(self.shown) and text.startswith(self.shown):
            self.emit("delta", text[len(self.shown):])
            self.shown = text

    async def follow(self, after):
        while True:
            while after < len(self.frames):
                yield self.frames[after]
                after += 1
            if self.done:
                return
            self.ready.clear()
            try:
                await asyncio.wait_for(self.ready.wait(), 10)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"


class Streams:
    def __init__(self):
        self.runs = {}

    def start(self, rid, key, execute):
        identity = rid, key
        if identity in self.runs:
            raise HTTPException(409, "이미 접수한 요청입니다.")
        run = self.runs[identity] = Run(execute)
        run.worker.add_done_callback(lambda _: run.loop.call_later(300, self.runs.pop, identity, None))
        return response(run.follow(0))

    def resume(self, rid, key, after):
        run = self.runs.get((rid, key))
        if run is None or after > len(run.frames):
            raise HTTPException(410, "연결 복구 시간이 지났거나 서버가 재시작됐습니다. 저장된 행을 다시 확인하세요.")
        return response(run.follow(after))


async def bulk(store, job, after):
    from app.standards import recommendation_jobs

    loop = asyncio.get_running_loop()
    changed = asyncio.Event()
    with store.on_commit(lambda: loop.call_soon_threadsafe(changed.set)):
        while True:
            changed.clear()
            batch = await asyncio.to_thread(recommendation_jobs.events, store, job, after)
            if batch["events"]:
                after = batch["after"]
                yield _frame(after, "progress", batch["events"])
                if len(batch["events"]) == 200:
                    continue
            try:
                await asyncio.wait_for(changed.wait(), 10)
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
