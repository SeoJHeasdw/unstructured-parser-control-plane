"""등록 요청의 수명과 SSE 구독을 분리하고 마지막 수신 번호부터 이어 보낸다."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import json
import re

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

FACTS = 4
PREVIEWED = ("question", "plan", "combined")
NAME = re.compile(r"[가-힣A-Za-z0-9 ]{1,80}")
# 여는 말은 앞으로 할 일만 담는다. 사실을 단정하는 문장은 인용 없이 보일 수 없다.
OPENING = re.compile(r"[^<>{}\n]{4,90}(?:겠습니다|볼게요|할게요|드릴게요)[.!]?")



class Cancelled(Exception):
    """담당자가 요청을 중지했다."""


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


def _live():
    run = _current.get()
    return run if isinstance(run, Run) else None


def live():
    """화면이 이 요청의 진행을 받아 보고 있는지."""
    return _live() is not None


def found(kind, total, items):
    """모델을 부르기 전에 서버가 확인한 사실(찾은 구간, 맞은 사전 항목)."""
    if run := _live():
        run.emit("found", {"kind": kind, "total": total, "items": items[:FACTS]})


def say(text):
    if run := _live():
        run.say(text)


def check():
    if (run := _live()) and run.cancelled:
        raise Cancelled()


def preview_callback():
    run = _live()
    return run.receive if run and run.writing else None


def _visible(content):
    return content.partition("</think>")[2] if content.lstrip().startswith("<think>") else content


def _first_field(content, name, limit):
    """미완성 JSON에서 첫 필드의 문자열과 닫혔는지 여부. escape가 잘리면 다음 조각을 기다린다."""
    content = _visible(content)
    start = re.match(r'^\s*\{\s*"' + name + r'"\s*:\s*"', content)
    if not start:
        return "", False
    part = content[start.end()-1:start.end()+limit*6]
    try:
        text, closed = json.JSONDecoder().raw_decode(part)[0], True
    except ValueError:
        try:
            text, closed = json.loads(part + '"'), False
        except ValueError:
            return "", False
    if "<" in text or any(0xD800 <= ord(c) <= 0xDFFF for c in text):
        return "", False
    return text[:limit], closed


def _names(content):
    """미완성 후보 JSON에서 값이 닫힌 이름만 목록별로 읽는다. 설명·인용은 검사 전이라 읽지 않는다."""
    content = _visible(content)
    lists = list(re.finditer(r'"(standard|nonstandard)"\s*:\s*\[', content))
    result = []
    for start, end in zip(lists, [*lists[1:], None]):
        body = content[start.end():end.start() if end else None]
        for item in re.finditer(r'(?<!\\)"name"\s*:\s*("(?:[^"\\]|\\.)*")', body):
            try:
                name = json.loads(item[1]).strip()
            except ValueError:
                continue
            if NAME.fullmatch(name) and re.search("[가-힣]", name):
                result.append({"kind": start[1], "name": name})
    return result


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
        self.stage = self.writing = ""
        self.cancelled = False
        self.shown = ""
        self.said = False
        self.drafts = []
        self.done = False
        self.worker = asyncio.create_task(asyncio.to_thread(self._work, execute))

    def _work(self, execute):
        try:
            with track(self):
                self.emit("result", execute())
        except Cancelled:
            self.emit("failure", {"status": 499, "message": "중지했습니다."})
        except HTTPException as exc:
            self.emit("failure", {"status": exc.status_code, "message": exc.detail})
        except Exception:
            self.emit("failure", {"status": 500, "message": "요청 처리에 실패했습니다. 작업표를 다시 확인하세요."})

    def report(self, name):
        if self.cancelled:
            raise Cancelled()
        if name.startswith("retry_"):
            self.drafts = []
        elif name != "thinking":
            self.writing = name if name in PREVIEWED else ""
        if self.stage != name:
            self.stage = name
            self.emit("stage", name)

    def emit(self, kind, value):
        self.loop.call_soon_threadsafe(self._append, kind, value)

    def _append(self, kind, value):
        self.frames.append(_frame(len(self.frames)+1, kind, value))
        self.done = kind in ("result", "failure")
        self.ready.set()

    def receive(self, content):
        """모델이 보낸 조각마다 불린다. 아직 추론만 받았으면 빈 글이다."""
        self.report(self.writing if _visible(content).strip() else "thinking")
        {"question": self.preview, "plan": self.opening, "combined": self.candidates}[self.writing](content)

    def preview(self, content):
        text, _ = _first_field(content, "answer", 1600)
        if len(text) > len(self.shown) and text.startswith(self.shown):
            self.emit("delta", text[len(self.shown):])
            self.shown = text

    def say(self, text):
        text = text.strip() if isinstance(text, str) else ""
        if not self.said and OPENING.fullmatch(text):
            self.said = True
            self.emit("say", text)

    def opening(self, content):
        text, closed = _first_field(content, "say", 100)
        if closed:
            self.say(text)

    def candidates(self, content):
        names = _names(content)
        for item in names[len(self.drafts):]:
            self.emit("draft", item)
        self.drafts = names if len(names) > len(self.drafts) else self.drafts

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

    def cancel(self, rid, key):
        if run := self.runs.get((rid, key)):
            run.cancelled = True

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
