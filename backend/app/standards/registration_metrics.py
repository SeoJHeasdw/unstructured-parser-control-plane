"""등록 도우미 요청 하나에서 발생한 논리 호출과 HTTP 전송 기록."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial
import json
from time import monotonic_ns

from fastapi import HTTPException

from app.standards import registration_stream
from app.standards import assist, registration_budget, registration_prompts as prompts

_calls: ContextVar[list[dict] | None] = ContextVar("registration_calls", default=None)
LIMITS = (4096, 8192)
_FIELDS = ("기본 지시", "담당자 요청", "추가 지시", "최근 대화", "선택 자료", "원천", "컬럼", "근거", "사전", "도메인 후보", "후보",
           "용어", "구성 단어", "단어 관계")


@contextmanager
def collect(observer, registration, line=None):
    if observer is None:
        yield
        return
    calls = []
    token = _calls.set(calls)
    try:
        yield
    finally:
        _calls.reset(token)
        try:
            observer({"registration": registration, "line": line, "calls": calls})
        except Exception:
            pass


def attempt_observer():
    calls = _calls.get()
    return calls[-1]["attempts"].append if calls else None


def ask(stage, chat, task, payload, *, sent=None, retry_output=False):
    registration_stream.stage(stage)
    prompt, payload, temperature = prompts.compose(stage, task, payload)
    payload = registration_budget.fit(prompt, payload)
    if sent is not None:
        sent.update(h["id"] for h in payload["근거"])
    if temperature and chat:
        chat = partial(chat, temperature=temperature)

    def run():
        if not retry_output or not chat:
            return assist.ask(chat, prompt, payload, policy="")
        try:
            return assist.ask(partial(chat, max_tokens=LIMITS[0]), prompt, payload, policy="")
        except (assist.ThinkingOnly, assist.OutputLimit) as exc:
            thinking = isinstance(exc, assist.ThinkingOnly)
            if thinking and exc.max_tokens >= LIMITS[1]:
                raise
            registration_stream.stage("retry_thinking" if thinking else "retry_output")
            if calls and calls[-1]["attempts"]:
                calls[-1]["attempts"][-1]["retry"] = True
            return assist.ask(partial(chat, max_tokens=LIMITS[1]), prompt, payload, policy="")

    calls = _calls.get()
    if calls is None:
        return run()
    call = {"stage": stage, "temperature": temperature, "attempts": [], "error": None, "verified": 0, "rejected": 0}
    calls.append(call)
    try:
        call["prompt_bytes"] = len(prompt.encode())
        call["field_bytes"] = {key: len(json.dumps(payload[key], ensure_ascii=False).encode())
                               for key in _FIELDS if key in payload}
    except Exception:
        pass
    started = monotonic_ns()
    try:
        return run()
    except HTTPException as exc:
        call["error"] = {409: "unconfigured", 422: "invalid_json", 502: "model"}.get(exc.status_code, "other")
        raise
    finally:
        call["elapsed_ms"] = (monotonic_ns() - started) / 1_000_000


def citation(item, hits):
    registration_stream.stage("verify")
    calls = _calls.get()
    try:
        proof = assist.citation(item, hits)
    except HTTPException:
        if calls:
            calls[-1]["rejected"] += 1
        raise
    if calls:
        calls[-1]["verified"] += 1
    return proof


def summarize(reports):
    """단계별 합계. 일부 전송이라도 사용량이 빠지면 해당 합계는 미상이다."""
    groups = {}
    for report in reports:
        for call in report["calls"]:
            groups.setdefault(call["stage"], []).append(call)
    result = {}
    for stage, calls in groups.items():
        attempts = [a for call in calls for a in call["attempts"]]
        totals = {"calls": len(calls), "attempts": len(attempts), "retries": sum(a["retry"] for a in attempts),
                  "verified": sum(c["verified"] for c in calls), "rejected": sum(c["rejected"] for c in calls),
                  "request_bytes": sum(a["request_bytes"] for a in attempts),
                  "call_ms": sum(c["elapsed_ms"] for c in calls),
                  "elapsed_ms": sum(a["elapsed_ms"] for a in attempts)}
        for key in ("response_bytes", "prompt_tokens", "completion_tokens", "total_tokens"):
            values = [a[key] for a in attempts if a[key] is not None]
            totals[key] = sum(values) if values and len(values) == len(attempts) else None
        result[stage] = totals
    return result
