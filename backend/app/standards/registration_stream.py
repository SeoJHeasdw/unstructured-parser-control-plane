"""등록 요청의 수명과 SSE 구독을 분리하고 마지막 수신 번호부터 이어 보낸다."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import json
import re
from time import monotonic

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

FACTS = 4
PREVIEWED = ("question", "plan", "combined", "describe")
PACE = 0.2  # 추론 글을 화면에 보내는 간격(초)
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


def early(proposal):
    """모델의 답과 상관없이 사전만으로 낸 후보."""
    if run := _live():
        run.emit("early", proposal)


def waiting():
    """요청을 보냈고 아직 한 글자도 오지 않았다. 게이트웨이가 밀리면 여기서 오래 머문다."""
    if (run := _live()) and run.writing:
        run.report("waiting")


def spent():
    """모델에 보낸 요청 하나가 끝났다. 기다린 시간과 받은 양을 알린다."""
    if run := _live():
        run.settle()


def check():
    if (run := _live()) and run.cancelled:
        raise Cancelled()


def preview_callback():
    run = _live()
    return run.receive if run and run.writing else None


def _visible(content):
    text = content.lstrip()
    return content.partition("</think>")[2] if text.startswith("<think>") or "<think>".startswith(text) else content


class Meter:
    """요청 하나가 어디에 시간을 썼는지: 첫 글자까지, 추론, 답. 토큰은 조각 수로 어림한다."""

    def __init__(self):
        self.started = monotonic()
        self.first = self.answered = None
        self.thinking = self.answer = 0

    def add(self, thought, answering):
        now = monotonic()
        self.first = self.first or now
        if thought:
            self.thinking += max(1, len(thought) // 4)
        elif answering:
            self.answered = self.answered or now
            self.answer += 1

    def thought_for(self):
        return (self.answered or monotonic()) - self.first if self.first and self.thinking else 0

    def summary(self):
        now = monotonic()
        spans = {"wait": (self.first or now) - self.started, "thinking": self.thought_for(),
                 "answer": now - self.answered if self.answered else 0}
        return {"wait": round(spans["wait"], 1),
                **{key: {"tokens": getattr(self, key), "seconds": round(spans[key], 1)} for key in ("thinking", "answer")}}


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
        self.meter = None
        self.thought, self.thought_at = "", 0
        self.done = False
        self.worker = asyncio.create_task(asyncio.to_thread(self._work, execute))

    def _work(self, execute):
        try:
            with track(self):
                self.emit("result", execute())
        except Cancelled:
            self.emit("failure", {"status": 499, "message": "중지했습니다."})
        except HTTPException as exc:
            code = getattr(exc, "code", "")
            self.emit("failure", {"status": exc.status_code, "message": exc.detail, **({"code": code} if code else {})})
        except Exception:
            self.emit("failure", {"status": 500, "message": "요청 처리에 실패했습니다. 작업표를 다시 확인하세요."})

    def report(self, name):
        if self.cancelled:
            raise Cancelled()
        if name.startswith("retry_"):
            self.drafts = []
        elif name not in ("thinking", "waiting"):
            if name in PREVIEWED and (name != self.writing or self.meter is None):
                self.meter = Meter()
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

    def receive(self, content, thought=""):
        """모델이 보낸 조각마다 불린다. content는 지금까지의 본문, thought는 이번 조각의 추론 글이다."""
        answering = bool(_visible(content).strip())
        self.report(self.writing if answering else "thinking")
        self.meter.add(thought, answering)
        self.thought += thought
        if self.thought and (answering or monotonic() - self.thought_at >= PACE):
            self.think()
        {"question": self.preview, "plan": self.opening, "combined": self.candidates,
         "describe": lambda text: self.preview(text, "definition")}[self.writing](content)

    def think(self):
        if self.thought:
            self.emit("thinking", {"text": self.thought, "tokens": self.meter.thinking, "seconds": round(self.meter.thought_for(), 1)})
            self.thought, self.thought_at = "", monotonic()

    def settle(self):
        if self.meter:
            self.think()
            self.emit("spent", self.meter.summary())
            self.meter = None

    def preview(self, content, field="answer"):
        text, _ = _first_field(content, field, 1600)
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
