"""OpenAI 호환 모델 연결 설정과 연결 확인. 표준 라이브러리만 사용한다. 환경변수 설명은 .env.example."""
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from http.client import HTTPException, RemoteDisconnected
import json
import os
import re
import ssl
import time
from urllib import error, request

from app.netenv import proxy_hint

PREFIXES = (("primary", "MODEL"), ("secondary", "MODEL2"))


@dataclass(frozen=True)
class ModelConnection:
    key: str
    label: str
    base_url: str
    api_key: str
    model_id: str
    reasoning: str = field(default="auto", kw_only=True)

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model_id)

    def public(self) -> dict:
        return {"key": self.key, "label": self.label, "base_url": self.base_url, "model_id": self.model_id, "api_key_set": bool(self.api_key), "configured": self.configured,
                **({"reasoning": self.reasoning} if self.reasoning != "auto" else {})}


def load_connections(environ=os.environ) -> tuple[ModelConnection, ...]:
    connections = []
    for index, (key, prefix) in enumerate(PREFIXES, start=1):
        base = environ.get(f"{prefix}_BASE_URL", "").strip()
        model = environ.get(f"{prefix}_ID", "").strip()
        if index > 1 and not base and not model:
            continue
        connections.append(ModelConnection(key=key, label=environ.get(f"{prefix}_LABEL", "").strip() or f"모델 {index}", base_url=base.rstrip("/"), api_key=environ.get(f"{prefix}_API_KEY", "").strip(), model_id=model))
    return tuple(connections)


def _context() -> ssl.SSLContext:
    bundle = os.environ.get("MODEL_CA_BUNDLE", "").strip()
    return ssl.create_default_context(cafile=bundle or None)


def _timeout() -> float:
    try:
        return max(3.0, float(os.environ.get("MODEL_TIMEOUT", "30")))
    except ValueError:
        return 30.0


# 스트리밍 없는 생성은 답 전체가 끝나야 첫 바이트가 온다. 같은 게이트웨이의 OCR_TIMEOUT 기본값과 같게 기다린다.
CHAT_TIMEOUT = 180.0


def _chat_timeout() -> float:
    return max(_timeout(), CHAT_TIMEOUT)


def _call(conn: ModelConnection, method: str, path: str, body: dict | None = None, *, attempt=None, preview=None) -> tuple[int, str]:
    base = conn.base_url
    if path == "/models":
        for suffix in ("/chat/completions", "/embeddings", "/rerank", "/ranking", "/classify"):
            if base.endswith(suffix):
                base = base.removesuffix(suffix)
                break
    url = base if base.endswith(path) else base + path
    headers = {"Accept": "text/event-stream" if preview else "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if conn.api_key:
        headers["Authorization"] = f"Bearer {conn.api_key}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = request.Request(url, data=data, headers=headers, method=method)
    timeout, context = _chat_timeout() if path == "/chat/completions" else _timeout(), _context()
    started = time.perf_counter_ns()
    if attempt is not None:
        attempt.update(request_bytes=len(data or b""), response_bytes=None, status=None, error=None)
    try:
        with request.urlopen(req, timeout=timeout, context=context) as response:
            if attempt is not None:
                attempt["status"] = response.status
            if preview and "application/json" not in getattr(response, "headers", {}).get("Content-Type", "").lower():
                return response.status, _read_stream(response, preview, attempt)
            raw = response.read(512_000)
            if attempt is not None:
                attempt["response_bytes"] = len(raw)
            return response.status, raw.decode("utf-8", "replace")
    except Exception as exc:
        if attempt is not None:
            if isinstance(exc, error.HTTPError):
                attempt.update(status=exc.code, error="http")
                if exc.code in (429, 503) and exc.headers:
                    attempt["retry_after"] = exc.headers.get("Retry-After")
            elif isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
                attempt["error"] = "timeout"
            else:
                attempt["error"] = "transport"
        exc.sent = len(data or b""), (time.perf_counter_ns() - started) / 1_000_000_000
        raise
    finally:
        if attempt is not None:
            attempt["elapsed_ms"] = (time.perf_counter_ns() - started) / 1_000_000


def _scrub(conn: ModelConnection, text: str) -> str:
    text = text.replace(conn.api_key, "***") if conn.api_key else text
    return " ".join(text.split())[:400]


def _http_error(conn: ModelConnection, exc: error.HTTPError) -> str:
    return _scrub(conn, f"HTTP {exc.code} {_detail(exc)}")


def _detail(exc: error.HTTPError) -> str:
    """오류 본문. 한 번만 읽을 수 있어 예외에 적어 둔다."""
    if "detail" not in exc.__dict__:
        try:
            exc.detail = exc.read(4000).decode("utf-8", "replace")
        except Exception:
            exc.detail = ""
    return exc.detail


_DROPPED = (RemoteDisconnected, ConnectionResetError, ConnectionAbortedError, BrokenPipeError)


def _with_proxy_hint(conn: ModelConnection, exc: Exception, text: str) -> str:
    if not isinstance(exc, (OSError, HTTPException)):  # 응답은 받았으나 형식이 다른 것
        return text
    hint = proxy_hint(conn.base_url, exc.code if isinstance(exc, error.HTTPError) else None)
    return f"{text.rstrip('.')}. {hint}" if hint else text


def chat_failure(conn: ModelConnection, exc: Exception) -> str:
    """채팅 생성 호출이 실패한 까닭. API 키는 가린다."""
    return _with_proxy_hint(conn, exc, _chat_failure(conn, exc))


def _chat_failure(conn: ModelConnection, exc: Exception) -> str:
    if isinstance(exc, error.HTTPError):
        return _http_error(conn, exc)
    if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
        return f"{_chat_timeout():g}초 안에 답이 오지 않았습니다(MODEL_TIMEOUT으로 늘릴 수 있음)"
    if isinstance(getattr(exc, "reason", exc), _DROPPED) and hasattr(exc, "sent"):
        size, seconds = exc.sent
        return f"게이트웨이가 {seconds:.0f}초 만에 답 없이 연결을 끊었습니다(보낸 크기 {size / 1024:.1f}KB)"
    if isinstance(exc, error.URLError):
        return _scrub(conn, f"연결 실패: {exc.reason}")
    if isinstance(exc, (ValueError, KeyError, IndexError, TypeError)):
        return "OpenAI 호환 채팅 응답 형식이 아닙니다"
    return _scrub(conn, f"{type(exc).__name__}: {exc}")


def _failure(conn: ModelConnection, exc: Exception, started: float) -> dict:
    latency = round((time.monotonic() - started) * 1000)
    if isinstance(exc, error.HTTPError):
        return {"ok": False, "status": exc.code, "latency_ms": latency, "error": _with_proxy_hint(conn, exc, _http_error(conn, exc))}
    if isinstance(exc, error.URLError):
        return {"ok": False, "status": None, "latency_ms": latency, "error": _with_proxy_hint(conn, exc, _scrub(conn, f"연결 실패: {exc.reason}"))}
    return {"ok": False, "status": None, "latency_ms": latency, "error": _with_proxy_hint(conn, exc, _scrub(conn, f"{type(exc).__name__}: {exc}"))}


# 서버마다 받는 추론 끄기 항목이 달라(vLLM chat_template_kwargs, OpenRouter reasoning, Ollama reasoning_effort) 함께 보내고, 거절하면 줄인다.
NO_THINKING = ({"chat_template_kwargs": {"enable_thinking": False}, "reasoning": {"effort": "none"}, "reasoning_effort": "none"},
               {"chat_template_kwargs": {"enable_thinking": False}}, {})
_OPTION_REJECTED = (400, 422, 500, 502)
def _effort(level):
    return ({"reasoning_effort": level, "chat_template_kwargs": {"clear_thinking": True, "reasoning_effort": level}},
            {"reasoning_effort": level}, {})


REASONING = {"auto": NO_THINKING, "template": ({"chat_template_kwargs": {"enable_thinking": False}},), "low": _effort("low")}
_CHAT_OPTIONS = {**REASONING, "medium": _effort("medium"), "high": _effort("high")}
# 추론을 끄라고 보내는 방식. 추론을 끌 수 없는 모델의 채팅 템플릿은 none처럼 모르는 값을 최대 추론으로 읽기도 한다.
_QUIET = ("auto", "template")
_accepted: dict[tuple[str, str, str], int] = {}
_unstreamed: set[tuple[str, str, str]] = set()
# 500·502와 빈 스트림은 옵션을 거절한 것인지 잠깐의 장애인지 한 번으로 알 수 없다. 이만큼 잇따르면 거절로 본다.
_DOUBTS = 3
_doubts: Counter = Counter()
_reasoners: set[tuple[str, str]] = set()
_ceilings: dict[tuple[str, str], int] = {}
_NO_ROOM = re.compile(r"max_(?:completion_)?tokens|context (?:length|window)", re.I)
# 추론과 답을 함께 담는 한도. 다 쓰라는 뜻이 아니라 끝나지 않는 추론을 끊는 자리다.
LONG_ANSWER = 32768


class IncompleteReply(ValueError):
    """생성이 중단됐거나 요청하지 않은 도구 호출이 반환됐다."""


class StreamRefused(IncompleteReply):
    """글자를 하나도 받지 못한 채 스트림이 끝났다."""


class OutputLimit(IncompleteReply):
    """최종 답변을 출력하던 중 한도에 도달했다."""


class ThinkingOnly(ValueError):
    """추론만 하고 답을 내지 않았다. cut이면 출력 한도에 닿아 끊겼다."""

    def __init__(self, max_tokens=0, cut=False):
        super().__init__()
        self.max_tokens, self.cut = max_tokens, cut


class _Reasoned(Exception):
    """추론을 끄라고 보냈는데 추론이 온다."""


def _suspect(key, what, seen):
    """잇따라 본 횟수가 차면 참. 보지 않은 요청이 하나라도 있으면 다시 센다."""
    _doubts[key, what] = _doubts[key, what] + 1 if seen else 0
    return _doubts[key, what] >= _DOUBTS


def _notify(observe, attempt, payload):
    if observe is None or "request_bytes" not in attempt:
        return
    try:
        usage = payload.get("usage") if isinstance(payload, dict) else None
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = usage.get(key) if isinstance(usage, dict) else None
            attempt[key] = value if type(value) is int and value >= 0 else None
        observe(attempt)
    except Exception:
        pass


def _content(message):
    content = message.get("content") or ""
    if isinstance(content, list):
        content = "".join(part["text"] for part in content if isinstance(part, dict) and part.get("type", "text") in ("text", "output_text"))
    if not isinstance(content, str):
        raise ValueError()
    return content


def _inline_thought(text):
    """추론을 본문에 <think>로 적는 모델의 추론 글. 닫는 표시가 조각나 오면 그 앞까지다."""
    head, _, rest = text.lstrip().partition("<think>")
    if head:
        return ""
    body, closed, _ = rest.partition("</think>")
    return body[:body.rfind("<")] if not closed and "<" in body[-8:] else body


def _read_stream(response, preview, attempt):
    """preview에는 지금까지 받은 본문과 이번 조각의 추론 글을 준다."""
    fields = []
    total = 0
    text = ""
    finish = None
    thinking = False
    inline = 0
    payload = {}
    while True:
        line = response.readline(512_001)
        total += len(line)
        if attempt is not None:
            attempt["response_bytes"] = total
        if len(line) > 512_000 or total > 64_000_000:
            raise IncompleteReply()
        if not line:
            if finish is None:
                raise IncompleteReply() if text or thinking else StreamRefused()
            break
        if total == len(line) and line.startswith(b"{"):
            return line.decode("utf-8")
        line = line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            fields.append(line[5:].lstrip())
        if line or not fields:
            continue
        data = b"\n".join(fields)
        fields.clear()
        if data == b"[DONE]":
            break
        part = json.loads(data)
        if "error" in part:
            raise IncompleteReply() if text or thinking else StreamRefused()
        if part.get("usage"):
            payload["usage"] = part["usage"]
        for choice in part.get("choices", []):
            if choice.get("index", 0) != 0:
                continue
            delta = choice.get("delta") or {}
            if delta.get("tool_calls") or delta.get("function_call"):
                raise IncompleteReply()
            content = _content(delta)
            thought = delta.get("reasoning_content") or delta.get("reasoning") or ""
            if thought:
                thinking = True
                preview(text, thought if isinstance(thought, str) else "")
            if content:
                text += content
                if len(text) > 512_000:
                    raise IncompleteReply()
                inside = _inline_thought(text)
                preview(text, inside[inline:])
                inline = max(inline, len(inside))
            finish = choice.get("finish_reason") or finish
    payload["choices"] = [{"message": {"content": text, "reasoning": thinking}, "finish_reason": finish}]
    return json.dumps(payload)


def _completion(conn: ModelConnection, messages: list[dict], max_tokens: int, *, temperature: float = 0,
                require_complete=False, observe: Callable[[dict], None] | None = None, before_send=None, preview=None) -> tuple[int, str, str]:
    model = (conn.base_url, conn.model_id)
    limit, mode = max_tokens, conn.reasoning
    if mode in _QUIET and model in _reasoners:
        mode, limit = "low", max(max_tokens, LONG_ANSWER)
    limit = min(limit, _ceilings.get(model, limit))
    key = (*model, mode)
    options = _CHAT_OPTIONS[mode]
    first = variant = rejected = _accepted.get(key, 0)
    refused = empty = False
    streaming = bool(preview) and key not in _unstreamed
    if not streaming:
        preview = None

    def quiet():
        return mode in _QUIET and bool(options[variant])

    def watch(text, thought=""):
        if quiet() and thought.strip():
            raise _Reasoned()
        preview(text, thought)

    while True:
        body = {"model": conn.model_id, "messages": messages, "max_tokens": limit,
                "temperature": temperature, **options[variant]}
        if preview:
            body["stream"] = True
        payload = None
        louder = False
        attempt = None if observe is None else dict(max_tokens=limit, truncated=False, retry=False)
        if before_send:
            before_send(len(json.dumps(body).encode("utf-8")))
        try:
            if preview:
                status, text = _call(conn, "POST", "/chat/completions", body, attempt=attempt, preview=watch)
            elif attempt is None:
                status, text = _call(conn, "POST", "/chat/completions", body)
            else:
                status, text = _call(conn, "POST", "/chat/completions", body, attempt=attempt)
            payload = json.loads(text)
            choice = payload["choices"][0]
            message = choice["message"]
            cut = choice.get("finish_reason") == "length"
            if attempt is not None:
                attempt["truncated"] = cut
            content = _content(message)
            thinking = content.lstrip().startswith("<think>")
            if "</think>" in content:
                content = content.partition("</think>")[2]
            elif thinking:
                content = ""
            thinking = bool(thinking or message.get("reasoning") or message.get("reasoning_content"))
            silent = not content.strip() and (thinking or cut)
            louder = quiet() and (thinking or silent)
            if louder and silent and attempt is not None:
                attempt["retry"] = True
        except _Reasoned:
            louder = silent = True
            if attempt is not None:
                attempt.update(error=None, retry=True)
        except error.HTTPError as exc:
            if exc.code in (400, 422) and limit > 1024 and _NO_ROOM.search(_detail(exc)):
                limit = _ceilings[model] = limit // 2
                if attempt is not None:
                    attempt["retry"] = True
                continue
            # 잠깐의 장애로 고른 추론 강도를 버리지 않는다. 아무 옵션 없이 보내는 것은 거절됐을 때뿐이다.
            last = len(options) - (1 if exc.code in (400, 422) or mode in _QUIET else 2)
            if exc.code in _OPTION_REJECTED and variant < last:
                if attempt is not None:
                    attempt["retry"] = True
                variant += 1
                if exc.code in (400, 422):
                    rejected = variant
                continue
            if preview and exc.code in _OPTION_REJECTED:
                if attempt is not None:
                    attempt["retry"] = True
                refused = exc.code in (400, 422)
                preview, variant, rejected = None, first, first
                continue
            raise
        except StreamRefused:
            if attempt is not None:
                attempt.update(error="response", retry=True)
            preview, empty = None, True
            continue
        except Exception:
            if attempt is not None and attempt.get("response_bytes") is not None:
                attempt["error"] = "response"
            raise
        finally:
            _notify(observe, attempt, payload)
        _accepted[key] = variant if _suspect(key, "options", variant > rejected) else rejected
        if refused or streaming and _suspect(key, "stream", empty):
            _unstreamed.add(key)
        if louder:
            _reasoners.add(model)
            if silent:
                return _completion(conn, messages, max_tokens, temperature=temperature, require_complete=require_complete,
                                   observe=observe, before_send=before_send, preview=preview)
        if require_complete and message.get("tool_calls"):
            raise IncompleteReply()
        if silent:
            raise ThinkingOnly(limit, cut)
        if require_complete and cut:
            raise OutputLimit()
        if require_complete and choice.get("finish_reason") not in (None, "stop"):
            raise IncompleteReply()
        return status, str(payload.get("model") or conn.model_id), content.strip()


def answer(conn: ModelConnection, prompt: str, data: str, *, max_tokens: int, temperature: float = 0,
           require_complete=False, observe: Callable[[dict], None] | None = None, before_send=None, preview=None) -> str:
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": data}]
    return _completion(conn, messages, max_tokens, temperature=temperature, require_complete=require_complete,
                       observe=observe, before_send=before_send, preview=preview)[2]


def suggest_boundary(conn: ModelConnection, prompt: str, lines: str, *, max_tokens: int = 256) -> str:
    return answer(conn, prompt, lines, max_tokens=max_tokens)


def check_chat(conn: ModelConnection, *, decision: bool = False) -> dict:
    started = time.monotonic()
    prompt = "12는 5보다 큽니까? YES 또는 NO로만 답하세요." if decision else "연결 확인입니다. OK라고만 답하세요."
    try:
        status, model, reply = _completion(conn, [{"role": "user", "content": prompt}],
                                            2048 if conn.reasoning == "low" else 256)
    except ThinkingOnly:
        problem = "추론만 하거나 출력 한도에 도달해 답변이 없습니다. 게이트웨이의 추론 설정을 확인하세요."
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        problem = "OpenAI 호환 채팅 응답 형식이 아닙니다. 주소와 모델의 채팅 지원 여부를 확인하세요."
    except Exception as exc:
        return _failure(conn, exc, started)
    else:
        result = {"status": status, "latency_ms": round((time.monotonic() - started) * 1000),
                  "model": _scrub(conn, model), "reply": _scrub(conn, reply)}
        if not reply:
            return {**result, "ok": False, "error": "게이트웨이가 빈 답변을 보냈습니다."}
        if decision and reply.upper() != "YES":
            return {**result, "ok": False, "error": "시험 질문에 기대한 판단값 YES를 받지 못했습니다."}
        return {**result, "ok": True}
    return {"ok": False, "status": 200, "latency_ms": round((time.monotonic() - started) * 1000), "error": problem}


def list_models(conn: ModelConnection) -> dict:
    started = time.monotonic()
    try:
        status, text = _call(conn, "GET", "/models")
        payload = json.loads(text)
        items = payload if isinstance(payload, list) else payload["data"]
        ids = sorted({str(item.get("id")) for item in items if isinstance(item, dict) and item.get("id")})
    except Exception as exc:
        return _failure(conn, exc, started)
    return {"ok": True, "status": status, "latency_ms": round((time.monotonic() - started) * 1000), "models": ids[:200]}
