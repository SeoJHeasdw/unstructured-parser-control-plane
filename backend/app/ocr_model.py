"""문서 OCR 모델 연결(OpenAI 호환 비전 API). 설정은 화면 '모델 연결' 저장값 또는 .env의 OCR_*(.env.example)이다.

모델 출력은 Markdown으로 맞춘다: OTSL·HTML 표 → Markdown 표, LaTeX 기호(\\(\\pm\\)) → 일반 기호, 반복 폭주 자르기.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from html.parser import HTMLParser
import json
import os
import re
import threading
import time
from urllib import error, request

from app.llm import _context, _scrub
from app.netenv import proxy_hint
from app.ocr_timing import OcrCall
from app.textnorm import to_script

MODES = ("auto", "region", "page")
PAGE_MODELS = ("schift", "unlimited-ocr", "deepseek-ocr")  # 이름으로 알 수 있는 쪽 단위 모델
KINDS = ("document", "general")
DEFAULTS = {"mode": "auto", "text_prompt": "OCR:", "table_prompt": "Table Recognition:", "page_prompt": "document parsing."}
_TRANSCRIBE = ("이 그림에 보이는 글자를 원문 그대로 빠짐없이 옮겨 적으세요. 번역·요약·설명·추측을 하지 말고, 읽을 수 없는 글자는 [?]로 적으세요. "
               "숫자·단위·기호(±, ≤, ≥, °C, µ)는 보이는 대로 적고 계산하거나 고치지 마세요. ")
GENERAL_DEFAULTS = {"mode": "auto",
                    "text_prompt": _TRANSCRIBE + "읽은 글자만 출력하세요. 글자가 없으면 아무것도 출력하지 마세요.",
                    "table_prompt": _TRANSCRIBE + "표는 HTML <table>로 적고 표만 출력하세요.",
                    "page_prompt": _TRANSCRIBE + "위에서 아래 순서로 적고 표는 HTML <table>로 적으세요. 읽은 글자만 출력하고, 글자가 없으면 아무것도 출력하지 마세요."}
CONCURRENCY_DEFAULT, CONCURRENCY_MAX = 4, 16
MAIN_LABEL, READER_LABEL = "비전 모델", "문서 OCR 모델"
MAX_TOKENS = {"document": 4096, "general": 8192}
CHECK_TOKENS = {"document": 256, "general": 2048}  # 추론을 못 끄는 모델은 생각에도 같은 한도를 쓴다
# 연결 확인용 그림: '시험성적서 판정: 적합' / 'OCR TEST 12.5 mg/mL'(560x150 PNG)
TEST_TEXT = "12.5"
TEST_KOREAN = "시험성적서"
TEST_PNG = (
    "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"
)


@dataclass(frozen=True)
class OcrConnection:
    label: str
    base_url: str
    api_key: str
    model_id: str
    mode: str = "auto"
    text_prompt: str = DEFAULTS["text_prompt"]
    table_prompt: str = DEFAULTS["table_prompt"]
    page_prompt: str = DEFAULTS["page_prompt"]
    kind: str = "document"
    concurrency: int = CONCURRENCY_DEFAULT
    key: str = "ocr"  # ocr: 비전 모델(메인) · doc_ocr: 글자 읽기를 맡는 문서 OCR 모델(선택)

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model_id)

    def public(self) -> dict:
        return {"key": self.key, "label": self.label, "base_url": self.base_url, "model_id": self.model_id,
                "api_key_set": bool(self.api_key), "configured": self.configured, "mode": self.mode, "model_kind": self.kind,
                "text_prompt": self.text_prompt, "table_prompt": self.table_prompt, "page_prompt": self.page_prompt,
                "concurrency": self.concurrency}


@dataclass(frozen=True)
class Method:
    mode: str    # region | page
    prompt: str  # 그림 전체를 한 번 읽을 때의 지시문
    reason: str
    prompt_field: str = "text_prompt"


def choose_method(conn: OcrConnection, layout_ready: bool) -> Method:
    """설정이 auto면 쪽·영역 방식을 고른다. 사람이 정해 둔 값(region·page)이 있으면 그대로 쓴다."""
    if conn.mode == "region":
        return Method("region", conn.text_prompt, "직접 지정" + ("" if layout_ready else ". 이 PC에 레이아웃 모델이 없어 그림 전체를 한 번 읽습니다"))
    if conn.mode == "page":
        return Method("page", conn.page_prompt, "직접 지정", "page_prompt")
    if conn.kind == "general":
        return Method("page", conn.page_prompt, "자동: 범용 비전 모델은 쪽 전체를 한 번 읽습니다", "page_prompt")
    if any(name in conn.model_id.lower() for name in PAGE_MODELS):
        return Method("page", conn.page_prompt, "자동: 쪽 단위 모델입니다", "page_prompt")
    if layout_ready:
        return Method("region", conn.text_prompt, "자동: 이 PC의 레이아웃 모델로 영역을 나눠 읽습니다")
    return Method("page", conn.text_prompt, "자동: 이 PC에 레이아웃 모델이 없어 쪽 전체를 한 번 읽습니다. 영역 단위 모델이면 빽빽한 쪽에서 품질이 떨어집니다")


def prompt_defaults(kind: str) -> dict:
    return GENERAL_DEFAULTS if kind == "general" else DEFAULTS


def load_ocr(environ=None, prefix: str = "OCR") -> OcrConnection:
    environ = os.environ if environ is None else environ
    reader = prefix != "OCR"
    mode = environ.get(f"{prefix}_MODE", "").strip().lower()
    kind = "document" if reader else environ.get("OCR_KIND", "").strip().lower()
    kind = kind if kind in KINDS else "document"
    defaults = prompt_defaults(kind)
    label = environ.get(f"{prefix}_LABEL", "").strip()
    return OcrConnection(
        label=(READER_LABEL if reader else MAIN_LABEL) if label in ("", "OCR 모델") else label,
        base_url=environ.get(f"{prefix}_BASE_URL", "").strip().rstrip("/"),
        api_key=environ.get(f"{prefix}_API_KEY", "").strip(),
        model_id=environ.get(f"{prefix}_MODEL", "").strip(),
        mode=mode if mode in MODES else defaults["mode"],
        text_prompt=environ.get(f"{prefix}_TEXT_PROMPT", "").strip() or defaults["text_prompt"],
        table_prompt=environ.get(f"{prefix}_TABLE_PROMPT", "").strip() or defaults["table_prompt"],
        page_prompt=environ.get(f"{prefix}_PAGE_PROMPT", "").strip() or defaults["page_prompt"],
        kind=kind,
        concurrency=concurrency(environ, prefix),
        key="doc_ocr" if reader else "ocr",
    )


def load_reader(environ=None) -> OcrConnection:
    return load_ocr(environ, "DOC_OCR")


def load_models(environ=None) -> tuple[OcrConnection, OcrConnection]:
    """(비전 모델, 글자를 읽는 모델). 하나만 연결돼 있으면 둘 다 그 연결이다."""
    main, reader = load_ocr(environ), load_reader(environ)
    if not reader.configured:
        return main, main
    return (main if main.configured else reader), reader


def concurrency(environ=None, prefix: str = "OCR") -> int:
    environ = os.environ if environ is None else environ
    try:
        return max(1, min(CONCURRENCY_MAX, int(str(environ.get(f"{prefix}_CONCURRENCY", "")).strip() or CONCURRENCY_DEFAULT)))
    except ValueError:
        return CONCURRENCY_DEFAULT


def _timeout() -> float:
    try:
        return max(10.0, float(os.environ.get("OCR_TIMEOUT", "180")))
    except ValueError:
        return 180.0


class OcrError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Reading:
    text: str
    truncated: bool = False  # 출력 한도에 걸려 답이 중간에 끊김(finish_reason=length)
    model: str = ""          # 게이트웨이가 응답에 적은 모델 이름(별칭 뒤의 실제 모델일 수 있음)
    thought: bool = False    # 추론 글이 함께 옴(추론이 꺼지지 않음)


class _GatewayError(Exception):
    """HTTP 200 본문에 담긴 오류."""

    def __init__(self, code):
        super().__init__(str(code))
        self.code = code if isinstance(code, int) else None


_FATAL = (400, 401, 403, 404, 422)  # 설정 문제는 다시 해도 같다
transient_failures = 0  # 잠시 뒤에는 될 수 있는 실패(연결·시간 초과·429·5xx)로 끝난 호출 수
picture_failures = 0    # 그중 게이트웨이는 답하는데 그 그림에서만 난 실패
_count = threading.Lock()
on_attempt = None       # 요청 한 번이 끝날 때마다 부른다(오래 걸리는 문서가 멈춘 것이 아님을 알린다)
_OPTION_REJECTED = (400, 422, 500, 502)
_TEMPLATE_OFF = {"chat_template_kwargs": {"enable_thinking": False}}  # vLLM
# 추론 끄기 요청. 서버마다 항목이 달라 함께 보내고(OpenRouter reasoning, Ollama reasoning_effort), 거절하면 뒤의 것으로 줄인다.
_NO_THINKING = ({**_TEMPLATE_OFF, "reasoning": {"effort": "none"}, "reasoning_effort": "none"}, _TEMPLATE_OFF, {})
_accepted: dict[tuple[str, str], int] = {}  # (주소, 모델) → 게이트웨이가 받아들인 _NO_THINKING 순번


def _content(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return "".join(part.get("text") or "" for part in content if isinstance(part, dict) and part.get("type", "text") == "text")
    return content or ""


def _reading(payload: dict) -> Reading:
    if not payload.get("choices") and payload.get("error"):
        detail = payload["error"]
        raise _GatewayError(detail.get("code") if isinstance(detail, dict) else None)
    choice = payload["choices"][0]
    message, raw = choice["message"], _content(choice["message"])
    thought = bool(message.get("reasoning") or message.get("reasoning_content") or "</think>" in raw or raw.lstrip().startswith("<think>"))
    return Reading(unwrap(raw), choice.get("finish_reason") == "length", str(payload.get("model") or "")[:200], thought)


def _attempted() -> None:
    if on_attempt:
        on_attempt()


def is_transient(status: int | None) -> bool:
    return status is None or status in (408, 429) or status >= 500


def failure_mark() -> tuple[int, int]:
    return transient_failures, picture_failures


def failed_since(mark: tuple[int, int]) -> str:
    """mark 뒤로 잠시 뒤에는 될 수 있는 실패가 있었는지: 'gateway'(게이트웨이 장애), 'picture'(그 그림만), 없으면 ''."""
    failed, own = transient_failures - mark[0], picture_failures - mark[1]
    return "" if failed <= 0 else "picture" if own >= failed else "gateway"


def blame_picture() -> None:
    global picture_failures
    with _count:
        picture_failures += 1


def recognize(conn: OcrConnection, png: bytes, prompt: str, max_tokens: int | None = None, attempts: int = 3,
              *, trace: OcrCall | None = None, timeout: float | None = None) -> Reading:
    """그림 한 장(PNG)을 모델에 보내 글자를 받는다. 실패하면 attempts번까지 다시 시도한다.
    범용 비전 모델에는 추론 끄기를 함께 보내고, 게이트웨이가 그 항목을 거절하면(400·422·500·502) 줄여서 다시 보낸다.
    시간 초과면 같은 답을 끝까지 기다리지 않게 출력 한도를 줄여 한 번만 더 묻는다(온도 0이라 같은 요청은 같은 답을 길게 쓴다)."""
    body = {"model": conn.model_id, "temperature": 0, "max_tokens": max_tokens or MAX_TOKENS[conn.kind], "stream": False,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode("ascii")}}]}]}
    key = (conn.base_url, conn.model_id)
    variant = _accepted.get(key, 0) if conn.kind == "general" else len(_NO_THINKING) - 1
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if conn.api_key:
        headers["Authorization"] = f"Bearer {conn.api_key}"
    url = conn.base_url if conn.base_url.endswith("/chat/completions") else conn.base_url + "/chat/completions"
    reason, attempt, code, late = "알 수 없음", 0, None, 0
    while attempt < attempts:
        req = request.Request(url, data=json.dumps({**body, **_NO_THINKING[variant]}).encode("utf-8"), headers=headers, method="POST")
        code, wait = None, 1.5 * (attempt + 1)
        started = time.perf_counter()
        try:
            with request.urlopen(req, timeout=timeout or _timeout(), context=_context()) as response:
                reading = _reading(json.loads(response.read(8_000_000).decode("utf-8", "replace")))
        except error.HTTPError as exc:
            code, reason = exc.code, f"HTTP {exc.code}{_detail(conn, exc)}"
            if code == 429:
                wait = _retry_after(exc, wait)
            late += code in (408, 504)
        except _GatewayError as exc:
            code, reason = exc.code, f"게이트웨이 오류 {exc.code}" if exc.code else "게이트웨이 오류 응답"
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            reason = type(exc).__name__
            if isinstance(getattr(exc, "reason", exc), TimeoutError):
                late += 1
                if trace:
                    trace.timeouts += 1
        else:
            if trace:
                trace.thought = reading.thought
            if conn.kind == "general":
                _accepted[key] = variant
            return reading
        finally:
            if trace:
                trace.attempts.append((started, time.perf_counter()))
                trace.rate_limited += code == 429
                trace.server_errors += code is not None and 500 <= code < 600
            _attempted()
        if code in _OPTION_REJECTED and variant < len(_NO_THINKING) - 1:
            variant += 1
            continue
        if code in _FATAL or late > 1:
            break
        if late:
            body["max_tokens"] = min(body["max_tokens"], (max_tokens or MAX_TOKENS[conn.kind]) // 4)
        attempt += 1
        if attempt < attempts:
            time.sleep(wait)
    if is_transient(code):
        global transient_failures
        with _count:
            transient_failures += 1
    hint = proxy_hint(url, code)
    raise OcrError(f"OCR 모델 호출에 실패했습니다({reason}). OCR 연결 설정과 게이트웨이 상태를 확인해 주세요." + (" " + hint if hint else ""), code)


def _detail(conn: OcrConnection, exc: error.HTTPError) -> str:
    """게이트웨이가 적은 원인 한 줄(키는 지움). 요청 본문을 되돌려 주는 서버가 있어 길이를 짧게 자른다."""
    try:
        payload = json.loads(exc.read(4000).decode("utf-8", "replace"))
        detail = payload.get("error", payload)
        message = detail.get("message") or detail.get("detail") if isinstance(detail, dict) else detail
        return ": " + _scrub(conn, message)[:160] if isinstance(message, str) and message.strip() else ""
    except Exception:  # noqa: BLE001 — 원인 글이 없어도 상태 코드는 보인다
        return ""


def _retry_after(exc: error.HTTPError, fallback: float) -> float:
    try:
        return min(30.0, max(fallback, float(exc.headers.get("Retry-After", ""))))
    except (TypeError, ValueError):
        return fallback


def check_ocr(conn: OcrConnection, layout_ready: bool = False) -> dict:
    """글자가 든 작은 그림 하나를 읽혀 주소·키·모델·형식을 함께 확인한다(사용자가 누른 경우에만). 한국어 줄을 읽었는지도 알린다."""
    started = time.monotonic()
    try:
        reading = recognize(conn, base64.b64decode(TEST_PNG), choose_method(conn, layout_ready).prompt,
                            max_tokens=CHECK_TOKENS[conn.kind], attempts=1)
    except OcrError as exc:
        return {"ok": False, "status": exc.status, "latency_ms": round((time.monotonic() - started) * 1000), "error": str(exc), "model": conn.model_id}
    reply = _scrub(conn, normalize(reading.text))[:200]
    ok = bool(re.search(rf"(?<![+−.0-9-]){re.escape(TEST_TEXT)}(?![.0-9])", reply))
    result = {"ok": ok, "status": 200, "latency_ms": round((time.monotonic() - started) * 1000), "model": _scrub(conn, reading.model or conn.model_id), "reply": reply}
    notes = []
    if ok and TEST_KOREAN not in "".join(reply.split()):
        notes.append(f"숫자는 읽었지만 한국어 줄({TEST_KOREAN})은 읽지 못했습니다.")
    if ok and reading.thought:
        notes.append("추론이 꺼지지 않았습니다. 읽기는 하지만 느리고, 빽빽한 쪽에서 답이 끊길 수 있습니다.")
    if notes:
        result["note"] = " ".join(notes)
    if not ok:
        result["error"] = (THINKING_ONLY if reading.truncated and not reply else
                           "응답은 왔지만 시험 그림의 글자(OCR TEST 12.5 mg/mL)를 읽지 못했습니다. 모델과 지시문을 확인해 주세요.")
    return result


THINKING_ONLY = ("모델이 출력 한도를 다 쓰고도 글자를 내지 않았습니다(추론이 켜진 모델일 수 있음). "
                 "OCR 연결의 모델 종류를 '범용 비전 모델'로 바꾸거나 게이트웨이에서 추론을 꺼 주세요.")


# ---------------------------------------------------------------- 출력 정리

_FENCE = re.compile(r"(?:(?P<lead>[^\n]{0,120}:)\s*\n+)?```(?:markdown|md|html|text|plaintext)?[ \t]*\n(?P<body>.*?)(?:\n```)?\s*", re.S | re.I)


def unwrap(text: str) -> str:
    """범용 모델이 글자 앞뒤에 붙이는 것을 뗀다: 추론 블록(<think>…</think>), 답 전체를 감싼 코드 블록과 그 앞의 안내 한 줄.
    안내 줄에 숫자가 있으면 문서 내용일 수 있어 그대로 둔다."""
    head, mark, rest = text.partition("</think>")
    if mark:
        text = rest
    elif text.lstrip().startswith("<think>"):
        return ""  # 생각만 하다 끊긴 답
    match = _FENCE.fullmatch(text.strip())
    if match and "```" not in match.group("body") and not re.search(r"\d", match.group("lead") or ""):
        return match.group("body")
    return text


_OTSL = re.compile(r"<(fcel|ecel|lcel|ucel|xcel|nl)>")
_SYMBOLS = {r"\pm": "±", r"\mp": "∓", r"\geq": "≥", r"\ge": "≥", r"\leq": "≤", r"\le": "≤", r"\times": "×",
            r"\mu": "µ", r"^\circ": "°", r"^{\circ}": "°", r"\circ": "°", r"\degree": "°", r"\%": "%", r"\sim": "~",
            r"\approx": "≈", r"\neq": "≠", r"\cdot": "·"}
_DET = re.compile(r"<\|det\|>\s*([a-z_]+)\s*\[\[?\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\]\]?\s*<\|/det\|>", re.I)
_FURNITURE = {"header", "footer", "page_number", "page_header", "page_footer"}


def _md_cell(text: str) -> str:
    return " ".join(text.replace("|", "\\|").split())


def grid_markdown(grid: list[list[str]]) -> str:
    """병합 칸: 가로로 이어진 칸은 비우고(값은 맨 왼쪽 칸에만), 세로로 이어진 칸은 행마다 값을 반복한다(Docling 결과와 같은 규칙)."""
    width = max((len(row) for row in grid), default=0)
    if not width:
        return ""
    rows = [[_md_cell(cell) for cell in row] + [""] * (width - len(row)) for row in grid]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(row) + " |" for row in rows[1:]]
    return "\n".join(lines)


def otsl_markdown(block: str) -> str:
    parts = _OTSL.split(block)
    rows, row = [], []
    if parts[0].strip():
        row.append(["fcel", parts[0].strip()])
    for index in range(1, len(parts), 2):
        tag, content = parts[index], parts[index + 1]
        if tag == "nl":
            rows.append(row)
            row = [["fcel", content.strip()]] if content.strip() else []
        else:
            row.append([tag, content.strip()])
    if row:
        rows.append(row)
    grid = []
    for r, cells in enumerate(rows):
        out = []
        for c, (tag, content) in enumerate(cells):
            if tag == "lcel" and out:
                out.append("")
            elif tag in ("ucel", "xcel") and r and c < len(grid[r - 1]):
                out.append(grid[r - 1][c])
            else:
                out.append(content)
        grid.append(out)
    return grid_markdown([row for row in grid if row])


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[list[tuple[str, int, int]]] = []
        self.cell: list[str] | None = None
        self.span = (1, 1)

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            values = dict(attrs)

            def number(name):
                try:
                    return max(1, min(100, int(values.get(name) or 1)))
                except ValueError:
                    return 1
            self.cell, self.span = [], (number("colspan"), number("rowspan"))
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            if not self.rows:
                self.rows.append([])
            self.rows[-1].append(("".join(self.cell).strip(), *self.span))
            self.cell = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


def html_table_markdown(table: str) -> str:
    parser = _TableParser()
    parser.feed(table)
    grid: list[list[str | None]] = []
    for r, cells in enumerate(parser.rows):
        while len(grid) <= r:
            grid.append([])
        c = 0
        for text, colspan, rowspan in cells:
            while c < len(grid[r]) and grid[r][c] is not None:
                c += 1
            for dr in range(rowspan):
                while len(grid) <= r + dr:
                    grid.append([])
                target = grid[r + dr]
                while len(target) < c + colspan:
                    target.append(None)
                for dc in range(colspan):
                    target[c + dc] = text if dc == 0 else ""
            c += colspan
    return grid_markdown([[cell or "" for cell in row] for row in grid if row])


def delatex(text: str) -> str:
    """짧은 인라인 수식(\\(…\\), $…$) 안의 기호를 일반 문자로. 긴 수식은 그대로 둔다."""
    def inline(body: str) -> str:
        for key in sorted(_SYMBOLS, key=len, reverse=True):
            body = body.replace(key, _SYMBOLS[key])
        body = re.sub(r"\\(?:mathrm|text|mathbf)\{([^}]*)\}", r"\1", body)
        # 10^{-3} → 10⁻³, m^2 → m², CO_2 → CO₂. 유니코드 첨자로 다 바꿀 수 없는 것은 그대로 둔다(부분 변환은 뜻을 흐린다).
        body = re.sub(r"\^\{([^{}]{1,8})\}|\^([0-9])", lambda m: to_script(m.group(1) or m.group(2), "sup") or m.group(0), body)
        body = re.sub(r"_\{([^{}]{1,8})\}|_([0-9])", lambda m: to_script(m.group(1) or m.group(2), "sub") or m.group(0), body)
        return body.replace("{", "").replace("}", "").strip()
    return re.sub(r"\\\((.{1,60}?)\\\)|\$([^$\n]{1,60})\$", lambda m: inline(m.group(1) if m.group(1) is not None else m.group(2)), text)


_SCRIPT = re.compile(r"(\d?)<(sup|sub)\b[^>]*>(.{1,12}?)</\2\s*>", re.I | re.S)
_ORDINAL = re.compile(r"(?:st|nd|rd|th)", re.I)


def scripts(text: str) -> str:
    """모델 출력의 <sup>·<sub>를 태그를 지우기 전에 처리한다.
    - 숫자·부호 첨자(m<sup>2</sup>, 10<sup>-3</sup>, CO<sub>2</sub>) → 유니코드 첨자(m², 10⁻³, CO₂). 지우면 단위·차수가 바뀐다.
    - 숫자 뒤 서수 접미사(10<sup>th</sup>) → 평문 10th(검색에 충분하고 뜻이 그대로).
    - 그 밖(각주 표시 <sup>a</sup> 등) → 태그를 남긴다. 앞 낱말에 붙여 'Assaya'처럼 만들지 않는다."""
    def replace(match: re.Match) -> str:
        digit, kind, body = match.group(1), match.group(2).lower(), match.group(3)
        converted = to_script(body, kind)
        if converted is not None:
            return digit + converted
        if kind == "sup" and digit and _ORDINAL.fullmatch(body.strip()):
            return digit + body.strip()
        return digit + f"<{kind}>{body}</{kind}>"
    return _SCRIPT.sub(replace, text)


def cut_repetition(text: str) -> tuple[str, bool]:
    """끝까지 5번 이상 이어진 15~300자 구절 중 가장 일찍 시작한 것의 첫 구절만 남긴다.
    구절 사이 공백의 길이는 달라도 된다. 끝 글자가 공백이 아니면 앞 구절이 끝날 위치가 하나로 정해진다."""
    end = len(text.rstrip())
    best, keep = end, len(text)
    trailing = len(text) - end
    min_size = max(1, 15 - trailing)
    max_size = min(300, len(text) // 5, end)
    for size in range(min_size, max_size + 1):
        start = end - size
        phrase = text[start:start + max(15, size)]
        count = 1
        while start >= len(phrase):
            previous = start
            while previous and text[previous - 1].isspace():
                previous -= 1
            previous -= size
            if previous < 0 or previous + len(phrase) > start or not text.startswith(phrase, previous):
                break
            start = previous
            count += 1
        if count >= 5 and start < best:
            best, keep = start, start + len(phrase)
            if not best:
                break
    return text[:keep], keep < len(text)


def det_blocks(text: str) -> list[tuple[str, tuple[int, int, int, int], str]]:
    """쪽 방식 모델의 '<|det|>종류 [x0,y0,x1,y1]<|/det|>내용' 블록. 좌표는 0~999."""
    marks = list(_DET.finditer(text))
    blocks = []
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
        kind = mark.group(1).lower()
        box = tuple(int(mark.group(i)) for i in range(2, 6))
        blocks.append((kind, box, text[mark.end():end].strip()))
    return blocks


def normalize(text: str) -> str:
    """모델 출력 → Markdown. 표 토큰·HTML 표 변환, 기호 정리, 쪽 방식 블록 태그 제거(머리말·쪽 번호는 뺀다)."""
    if _DET.search(text):
        parts = []
        for kind, _, content in det_blocks(text):
            if kind in _FURNITURE or kind == "image" or not content:
                continue
            parts.append(("## " if kind == "title" else "") + content)
        text = "\n\n".join(parts)
    if _OTSL.search(text):
        text = "\n\n".join(otsl_markdown(block) if _OTSL.search(block) else block for block in re.split(r"\n\s*\n", text))
    text = scripts(text)
    text = re.sub(r"<table\b.*?</table>", lambda m: "\n\n" + html_table_markdown(m.group(0)) + "\n\n", text, flags=re.S | re.I)
    text = re.sub(r"</?(?:div|span|p|b|i|u)\b[^>]*>", "", text, flags=re.I)
    text = delatex(text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
