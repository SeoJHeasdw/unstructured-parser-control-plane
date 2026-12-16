"""OpenAI 호환 모델 연결 설정과 연결 확인. 표준 라이브러리만 사용한다. 환경변수 설명은 .env.example."""
from dataclasses import dataclass
import json
import os
import ssl
import time
from urllib import error, request

PREFIXES = (("primary", "MODEL"), ("secondary", "MODEL2"))


@dataclass(frozen=True)
class ModelConnection:
    key: str
    label: str
    base_url: str
    api_key: str
    model_id: str

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model_id)

    def public(self) -> dict:
        return {"key": self.key, "label": self.label, "base_url": self.base_url, "model_id": self.model_id, "api_key_set": bool(self.api_key), "configured": self.configured}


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


def _call(conn: ModelConnection, method: str, path: str, body: dict | None = None) -> tuple[int, str]:
    base = conn.base_url
    if path == "/models":
        for suffix in ("/chat/completions", "/embeddings", "/rerank", "/ranking", "/classify"):
            if base.endswith(suffix):
                base = base.removesuffix(suffix)
                break
    url = base if base.endswith(path) else base + path
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if conn.api_key:
        headers["Authorization"] = f"Bearer {conn.api_key}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = request.Request(url, data=data, headers=headers, method=method)
    with request.urlopen(req, timeout=_timeout(), context=_context()) as response:
        return response.status, response.read(512_000).decode("utf-8", "replace")


def _scrub(conn: ModelConnection, text: str) -> str:
    text = text.replace(conn.api_key, "***") if conn.api_key else text
    return " ".join(text.split())[:400]


def _failure(conn: ModelConnection, exc: Exception, started: float) -> dict:
    latency = round((time.monotonic() - started) * 1000)
    if isinstance(exc, error.HTTPError):
        try:
            detail = exc.read(4000).decode("utf-8", "replace")
        except Exception:
            detail = ""
        return {"ok": False, "status": exc.code, "latency_ms": latency, "error": _scrub(conn, f"HTTP {exc.code} {detail}")}
    if isinstance(exc, error.URLError):
        return {"ok": False, "status": None, "latency_ms": latency, "error": _scrub(conn, f"연결 실패: {exc.reason}")}
    return {"ok": False, "status": None, "latency_ms": latency, "error": _scrub(conn, f"{type(exc).__name__}: {exc}")}


# 서버마다 받는 추론 끄기 항목이 달라(vLLM chat_template_kwargs, OpenRouter reasoning, Ollama reasoning_effort) 함께 보내고, 거절하면 줄인다.
NO_THINKING = ({"chat_template_kwargs": {"enable_thinking": False}, "reasoning": {"effort": "none"}, "reasoning_effort": "none"},
               {"chat_template_kwargs": {"enable_thinking": False}}, {})
_OPTION_REJECTED = (400, 422, 500, 502)
_accepted: dict[tuple[str, str], int] = {}


class ThinkingOnly(ValueError):
    """출력 한도를 추론에 다 쓰고 답을 내지 않았다."""


def _completion(conn: ModelConnection, messages: list[dict], max_tokens: int) -> tuple[int, str, str]:
    key = (conn.base_url, conn.model_id)
    variant = _accepted.get(key, 0)
    while True:
        body = {"model": conn.model_id, "messages": messages, "max_tokens": max_tokens, "temperature": 0, **NO_THINKING[variant]}
        try:
            status, text = _call(conn, "POST", "/chat/completions", body)
        except error.HTTPError as exc:
            if exc.code in _OPTION_REJECTED and variant < len(NO_THINKING) - 1:
                variant += 1
                continue
            raise
        payload = json.loads(text)
        choice = payload["choices"][0]
        message = choice["message"]
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "".join(part["text"] for part in content if isinstance(part, dict) and part.get("type", "text") == "text")
        if not isinstance(content, str):
            raise ValueError()
        _accepted[key] = variant
        thinking = content.lstrip().startswith("<think>")
        if "</think>" in content:
            content = content.partition("</think>")[2]
        elif thinking:
            content = ""
        if not content.strip() and (thinking or choice.get("finish_reason") == "length"
                                    or message.get("reasoning") or message.get("reasoning_content")):
            raise ThinkingOnly()
        return status, str(payload.get("model") or conn.model_id), content.strip()


def answer(conn: ModelConnection, prompt: str, data: str, *, max_tokens: int) -> str:
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": data}]
    return _completion(conn, messages, max_tokens)[2]


def suggest_boundary(conn: ModelConnection, prompt: str, lines: str, *, max_tokens: int = 256) -> str:
    return answer(conn, prompt, lines, max_tokens=max_tokens)


def check_chat(conn: ModelConnection, *, decision: bool = False) -> dict:
    started = time.monotonic()
    prompt = "12는 5보다 큽니까? YES 또는 NO로만 답하세요." if decision else "연결 확인입니다. OK라고만 답하세요."
    try:
        status, model, reply = _completion(conn, [{"role": "user", "content": prompt}], 256)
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
    except Exception as exc:  # noqa: BLE001
        return _failure(conn, exc, started)
    return {"ok": True, "status": status, "latency_ms": round((time.monotonic() - started) * 1000), "models": ids[:200]}
