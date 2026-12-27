"""EML(인터넷 메일) 파서(표준 라이브러리 email).

- 대표 본문: multipart/alternative는 HTML 본문(multipart/related 안 포함)에 텍스트 본문에 없는 글이 있으면 HTML을, 같은 글이면
  text/plain을 낸다(메일 프로그램은 HTML을 보여 준다. 같은 본문을 두 번 넣지 않는다).
  HTML 표는 Markdown 표로 옮긴다. 스크립트·스타일은 버린다. 외부 그림·링크는 열지 않는다.
- 주요 헤더(보낸 사람·받는 사람·참조·날짜·제목)는 본문 위 표로.
- 첨부는 목록(이름·형식·크기·MIME 위치)만 남긴다. 내용은 app/contained.py가 꺼내 별도 문서로 읽는다.
- 본문 안 CID 그림은 수와 위치만 남긴다. HTML 본문이 cid:로 참조한 그림은 파일명이 있어도 본문 그림이고, 참조하지 않은 그림은
  '본문에서 참조 안 함'으로 표시한다.
- 첨부 메일(message/rfc822, 그리고 application/octet-stream 등으로 붙었지만 .eml이거나 메일 헤더로 시작하는 첨부)은
  부모 위치(예: 1.3)를 붙여 같은 방식으로 아래에 펼친다(깊이 3까지, 넘으면 그 위치를 본문에 남긴다).
- 본문이 없고 첨부만 있는 메일은 실패가 아니다(본문 0건 정상).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import email
import email.policy
from email.message import EmailMessage, Message
from html.parser import HTMLParser
from pathlib import Path
import platform
import re

from app.adapters.base import ParsedDocument, ParserError
from app.adapters.pdf_text import clean
from app.config import Settings
from app.format_readers.html_flow import HIDDEN_STYLE, open_markup
from app.notices import notice

PARSER = "python-eml"
VERSION = f"stdlib-email-{platform.python_version()}"
MAX_DEPTH = 3
_HEADERS = (("from", "보낸 사람"), ("to", "받는 사람"), ("cc", "참조"), ("date", "날짜"))
ATTACHMENT_WARNING = "이 결과에는 목록만 있고 첨부 내용은 넣지 않습니다. 콘솔은 첨부마다 별도 문서로 읽고, 읽지 않은 첨부는 판정에 남깁니다."


_VOID = {"br", "img", "hr", "meta", "link", "input", "wbr", "area", "base", "col", "embed", "param", "source", "track"}


class _Text(HTMLParser):
    """HTML 본문 → 글. 블록 태그는 줄바꿈, 스크립트·스타일·head와 숨긴 요소(hidden·display:none)는 버린다."""
    _BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol", "blockquote", "pre", "hr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.hide: tuple[str, int] | None = None
        self.lists: list[int | None] = []  # 열린 목록(바깥 → 안쪽)의 다음 번호. 글머리표 목록은 None

    def handle_starttag(self, tag, attrs):
        if self.hide:
            if tag == self.hide[0] and tag not in _VOID:
                self.hide = (tag, self.hide[1] + 1)
            return
        values = dict(attrs)
        if tag not in _VOID and ("hidden" in values or HIDDEN_STYLE.search(values.get("style") or "")):
            self.hide = (tag, 1)
        elif tag in ("script", "style", "head", "title"):
            self.skip += 1
        elif tag in self._BLOCK:
            self.out.append("\n")
            if tag in ("ol", "ul"):
                start = values.get("start") or "1"
                self.lists.append((int(start) if start.isdigit() else 1) if tag == "ol" else None)
            elif tag == "li" and self.lists:
                self.out.append("- " if self.lists[-1] is None else f"{self.lists[-1]}. ")
                self.lists[-1] = None if self.lists[-1] is None else self.lists[-1] + 1

    def handle_endtag(self, tag):
        if self.hide:
            if tag == self.hide[0]:
                self.hide = (tag, self.hide[1] - 1) if self.hide[1] > 1 else None
            return
        if tag in ("script", "style", "head", "title"):
            self.skip = max(0, self.skip - 1)
        elif tag in self._BLOCK:
            self.out.append("\n")
            if tag in ("ol", "ul") and self.lists:
                self.lists.pop()

    def handle_data(self, data):
        if not self.skip and not self.hide:
            self.out.append(data)


_TABLE = re.compile(r"<(/?)table\b[^>]*>", re.I)


def _swap_tables(markup: str, swap) -> str:
    """바깥 표마다 swap(표 HTML)로 바꾼다. 칸 안에 든 표는 태그를 띄어쓰기로 바꿔 그 칸의 글로 둔다."""
    out, at, depth, start = [], 0, 0, 0
    for tag in _TABLE.finditer(markup):
        if not tag.group(1):
            start = tag.start() if depth == 0 else start
            depth += 1
        elif depth:
            depth -= 1
            if depth == 0:
                table, head = markup[start:tag.end()], re.match(r"<table\b[^>]*>", markup[start:], re.I).end()
                inner = []
                level = 0
                for piece in re.split(r"(<[^>]*>)", table[head:-len(tag.group(0))]):
                    opened = _TABLE.fullmatch(piece)
                    level += 1 if opened and not opened.group(1) else 0
                    inner.append(" " if level and re.match(r"</?(?:table|tbody|thead|tfoot|tr|td|th|caption|colgroup|col)\b", piece, re.I) else piece)
                    level -= 1 if opened and opened.group(1) else 0
                out += [markup[at:start], swap(table[:head] + "".join(inner) + tag.group(0))]
                at = tag.end()
    return "".join([*out, markup[at:]])


def html_text(markup: str) -> str:
    from app.ocr_model import html_table_markdown
    markup, _ = open_markup(markup)
    tables: list[str] = []

    def keep(table: str) -> str:
        tables.append(html_table_markdown(table))
        return f"\n\ue000T{len(tables) - 1}\ue000\n"
    markup = _swap_tables(markup, keep)
    parser = _Text()
    parser.feed(markup)
    parser.close()
    text = "".join(parser.out).replace("\xa0", " ")
    text = "\n".join(" ".join(line.split()) for line in text.split("\n"))
    text = clean(text)
    return re.sub("\ue000T(\\d+)\ue000", lambda m: "\n" + tables[int(m.group(1))] + "\n", text)


_NOT_WORD = re.compile(r"[\W_]+")


def html_part(part: Message) -> Message | None:
    """대체 본문 하나의 HTML: text/html이거나 본문 그림과 묶인 multipart/related 안의 text/html."""
    if part.get_content_type() == "text/html":
        return part
    if part.get_content_type() == "multipart/related":
        children = list(part.iter_parts()) if isinstance(part, EmailMessage) else part.get_payload()
        return next((child for child in children if child.get_content_type() == "text/html"), None)
    return None


def html_only(markup: str, plain: str) -> list[str]:
    """HTML 본문의 줄·표 칸 중 텍스트 본문에 없는 글(띄어쓰기·문장 부호·인용 표시 > 는 보지 않는다)."""
    known = _NOT_WORD.sub("", re.sub(r"(?m)^[ \t>]+", "", plain)).casefold()
    extra = []
    for line in html_text(markup).split("\n"):
        pieces = line.strip().strip("|").split("|") if line.lstrip().startswith("|") else [line]
        extra += [piece.strip() for piece in pieces if len(key := _NOT_WORD.sub("", piece).casefold()) >= 2 and key not in known]
    return extra


def choose_body(plain: str, markup: str, preference: str = "auto") -> str:
    """같은 본문의 두 표현 중 낼 것: 'plain'·'html'. auto는 choose_alternative와 같은 기준."""
    if not plain.strip() or not markup.strip():
        return "html" if markup.strip() else "plain"
    return preference if preference in ("html", "plain") else "html" if html_only(markup, plain) else "plain"


def choose_alternative(children: list[Message], preference: str = "auto") -> Message | None:
    """multipart/alternative에서 내보낼 표현 하나(파싱 설정 mail_body). auto: HTML에만 있는 글이 있으면 HTML(메일 프로그램이 보여
    주는 쪽), 같은 글이면 표 꾸밈 없는 텍스트 본문. html·plain: 그 표현이 있으면 그것. 한쪽만 있으면 그쪽."""
    plain = next((c for c in children if c.get_content_type() == "text/plain" and _content(c).strip()), None)
    rich = next((c for c in children if html_part(c) is not None), None)
    if plain is not None and rich is not None:
        return rich if choose_body(_content(plain), _content(html_part(rich)) or " ", preference) == "html" else plain
    return plain or rich or next((c for c in children if c.is_multipart()), None)


def _content(part: Message) -> str:
    try:
        value = part.get_content()
    except (LookupError, ValueError, AssertionError):
        payload = part.get_payload(decode=True) or b""
        value = payload.decode(part.get_content_charset() or "utf-8", "replace")
    return value if isinstance(value, str) else ""


def _size(part: Message) -> int:
    payload = part.get_payload(decode=True)
    return len(payload) if isinstance(payload, (bytes, bytearray)) else 0


_CID = re.compile(r"""cid:([^"'\s)>]+)""", re.I)
_MAIL_HEADERS = re.compile(rb"^(?:Received|Return-Path|From|To|Subject|Date|Message-ID|MIME-Version|Content-Type)\s*:", re.I | re.M)


def _referenced(part: Message) -> set[str]:
    """이 메일(첨부 메일 안은 빼고)의 HTML 본문이 cid:로 참조한 그림 Content-ID."""
    from urllib.parse import unquote
    found: set[str] = set()
    if part.get_content_type() == "message/rfc822":
        return found
    if part.is_multipart():
        for child in (part.iter_parts() if isinstance(part, EmailMessage) else part.get_payload()):
            found |= _referenced(child)
    elif part.get_content_type() == "text/html":
        found |= {unquote(value).strip("<>").lower() for value in _CID.findall(_content(part))}
    return found


def _attached_mail(part: Message, filename: str | None) -> Message | None:
    """message/rfc822가 아닌 형식으로 붙은 메일(받은편지 원본.eml을 octet-stream으로)."""
    if part.get_content_type() in ("message/rfc822", "text/plain", "text/html") or part.get_content_maintype() in ("image", "audio", "video"):
        return None
    payload = part.get_payload(decode=True)
    if not isinstance(payload, (bytes, bytearray)) or not payload.strip():
        return None
    named = bool(filename) and filename.lower().endswith(".eml")
    head = bytes(payload[:4096])
    if not named and len(set(match.lower() for match in _MAIL_HEADERS.findall(head))) < 3:
        return None
    try:
        inner = email.message_from_bytes(bytes(payload), policy=email.policy.default)
    except Exception:  # noqa: BLE001 — 메일이 아니면 일반 첨부로 둔다
        return None
    return inner if inner.keys() and (inner.get("from") or inner.get("subject") or inner.get("date")) else None


def _cell(value: str) -> str:
    return value.replace("\\", "\\\\").replace("|", "\\|")


def _human(size: int) -> str:
    return f"{size:,} B" if size < 1024 else f"{size / 1024:,.1f} KB" if size < 1024 * 1024 else f"{size / 1024 / 1024:,.1f} MB"


@dataclass(frozen=True)
class AttachedFile:
    address: str
    name: str
    mime: str
    size: int
    read: Callable[[], bytes] | None = None     # 없으면 메일에 파일이 들어 있지 않다
    note: str | None = None                     # 꺼내지 않는 이유(app/contained.py NOTES)


class _Mail:
    def __init__(self, preference: str = "auto"):
        self.preference = preference
        self.referenced: set[str] = set()
        self.lines: list[str] = []
        self.attachments = 0
        self.inline_images = 0
        self.image_places: list[str] = []
        self.nested = 0
        self.bodies = 0
        self.warnings: list[str] = []
        self.files: list[AttachedFile] = []

    def message(self, message: Message, address: str, depth: int) -> None:
        level = "#" * min(1 + depth, 6)
        subject = str(message.get("subject") or "").strip()
        if depth:
            self.lines += ["", f"{level} 첨부 메일 (위치 {address}): {subject or '(제목 없음)'}", ""]
        else:
            self.lines += [f"# {subject or '(제목 없음)'}", ""]
        rows = [(label, " ".join(str(message.get(key)).split())) for key, label in _HEADERS if message.get(key)]
        if rows:
            self.lines += ["| 항목 | 값 |", "|---|---|"] + ["| " + label + " | " + _cell(value) + " |" for label, value in rows] + [""]
        bodies, attachments, nested, images = [], [], [], []
        self.referenced = _referenced(message)
        self._walk(message, address, bodies, attachments, nested, images, shown=True)
        if bodies:
            self.bodies += 1
            for text in bodies:
                self.lines += [text, ""]
        else:
            self.lines += ["_(본문 없음)_", ""]
        if images:
            # 표시한 본문이 하나여도 그림은 메일의 모든 MIME 부분에서 센다(글 본문이 있어 내보내지 않은 HTML 본문 안 그림 포함).
            self.inline_images += len(images)
            self.lines += [f"{level}# 본문 그림 {len(images)}개 (읽지 않음)", "", "| 위치 | 형식 | 크기 | 연결 | 속한 본문 |", "|---|---|---|---|---|"]
            for where, ctype, size, cid, shown, name in images:
                link = _cell("cid:" + cid) if cid else "—"
                if name:
                    link += f" · 이름 {_cell(name)}"
                if cid and cid.lower() not in self.referenced:
                    link += " · 본문에서 참조 안 함"
                self.lines.append(f"| {where} | {ctype} | {_human(size)} | {link} | "
                                  f"{'표시한 본문' if shown else '표시하지 않은 대체 본문(HTML 등)'} |")
                self.image_places.append(where + ("" if shown else "(표시하지 않은 대체 본문)"))
            self.lines.append("")
        if attachments:
            self.attachments += len(attachments)
            self.lines += [f"{level}# 첨부 {len(attachments)}개", "", "| 이름 | 형식 | 크기 | 위치 |", "|---|---|---|---|"]
            for name, ctype, size, where in attachments:
                self.lines.append(f"| {_cell(name)} | {ctype} | {_human(size)} | {where} |")
            self.lines.append("")
        for inner, where, note in nested:
            self.nested += 1
            if depth + 1 >= MAX_DEPTH:
                self.warnings.append(notice("mail-deep", f"첨부 메일이 {MAX_DEPTH}단계보다 깊어 위치 {where} 아래는 펼치지 않았습니다."))
                subject = " ".join(str(inner.get("subject") or "").split()) or "(제목 없음)"
                self.files.append(AttachedFile(where, f"{subject}.eml", "message/rfc822", _size(inner), note="too-deep"))
                self.lines += ["", f"{'#' * min(2 + depth, 6)} 첨부 메일 (위치 {where}): {subject}", "",
                               f"_(깊이 한도 {MAX_DEPTH}단계: 이 메일의 본문·첨부는 펼치지 않음. 원본 메일에서 확인하세요.)_", ""]
                continue
            self.message(inner, where, depth + 1)
            if note:
                self.lines += [f"_({note})_", ""]

    def _walk(self, part: Message, address: str, bodies: list[str], attachments: list, nested: list, images: list, *, shown: bool) -> None:
        """shown: 이 부분이 내보내는 대표 본문 쪽인지. 아니어도(같은 본문의 다른 표현) 그림·첨부·첨부 메일은 모두 센다."""
        ctype = part.get_content_type()
        if ctype == "message/rfc822":
            payload = part.get_payload()
            inner = payload[0] if isinstance(payload, list) and payload else payload
            if isinstance(inner, Message):
                nested.append((inner, address, ""))
            return
        if part.is_multipart():
            children = list(part.iter_parts()) if isinstance(part, EmailMessage) else part.get_payload()
            if ctype == "multipart/alternative":
                chosen = choose_alternative(children, self.preference)  # 같은 본문의 다른 표현은 하나만 내보낸다
                for index, child in enumerate(children, start=1):
                    self._walk(child, f"{address}.{index}", bodies, attachments, nested, images, shown=shown and child is chosen)
                return
            for index, child in enumerate(children, start=1):
                self._walk(child, f"{address}.{index}", bodies, attachments, nested, images, shown=shown)
            return
        filename = part.get_filename()
        disposition = part.get_content_disposition()
        cid = (part.get("content-id") or "").strip().strip("<>")
        inner = _attached_mail(part, filename) if filename or disposition == "attachment" or ctype == "application/octet-stream" else None
        if inner is not None:
            nested.append((inner, address, f"위치 {address}의 첨부 '{filename or '이름 없음'}'은 {ctype} 형식으로 붙었지만 메일이라 펼쳤습니다"))
        elif ctype.startswith("image/") and cid and cid.lower() in self.referenced:
            # 본문 HTML이 cid:로 참조한 그림은 파일명·첨부 표시가 있어도 본문 그림이다.
            images.append((address, ctype, _size(part), cid, shown, filename))
        elif filename or disposition == "attachment":
            self._attach(attachments, filename or f"이름 없는 첨부 {address}", ctype, part, address)
        elif ctype == "text/plain":
            text = clean(_content(part), quoted=True) if shown else ""
            if text.strip():
                bodies.append(text)
        elif ctype == "text/html":
            text = html_text(_content(part)) if shown else ""
            if text.strip():
                bodies.append(text)
        elif ctype.startswith("image/"):
            images.append((address, ctype, _size(part), cid, shown, None))
        elif _size(part):
            self._attach(attachments, f"이름 없는 부분 {address}", ctype, part, address)

    def _attach(self, attachments: list, name: str, ctype: str, part: Message, address: str) -> None:
        attachments.append((name, ctype, _size(part), address))
        self.files.append(AttachedFile(address, name, ctype, _size(part), lambda: part.get_payload(decode=True) or b""))


def attached_files(path: Path) -> list[AttachedFile]:
    """결과의 첨부 목록에 적는 파일(펼친 첨부 메일의 첨부 포함)과, 깊이 한도로 펼치지 않은 첨부 메일."""
    mail = _Mail()
    mail.message(email.message_from_bytes(path.read_bytes(), policy=email.policy.default), "1", 0)
    return mail.files


def parse_eml(path: Path, settings: Settings, options: dict | None = None) -> ParsedDocument:
    """options: mail_body(auto·html·plain) — 텍스트·HTML 대체 본문 중 낼 것(app/parse_policy.py)."""
    data = path.read_bytes()
    try:
        message = email.message_from_bytes(data, policy=email.policy.default)
    except Exception as exc:  # noqa: BLE001 — 손상된 MIME
        raise ParserError("메일(MIME) 구조를 읽을 수 없습니다.", code="format_unrecognized") from exc
    if not message.keys():
        raise ParserError("메일 헤더를 찾지 못했습니다. EML 파일인지 확인해 주세요.", code="format_unrecognized")
    mail = _Mail((options or {}).get("mail_body") or "auto")
    mail.message(message, "1", 0)
    warnings = list(mail.warnings)
    if mail.attachments:
        warnings.insert(0, notice("attach-list", f"첨부 {mail.attachments}개: {ATTACHMENT_WARNING}"))
    if mail.inline_images:
        places = ", ".join(mail.image_places[:6]) + (f" 외 {len(mail.image_places) - 6}개" if len(mail.image_places) > 6 else "")
        warnings.append(notice("img-skip", f"본문 안 그림 {mail.inline_images}개는 읽지 않았습니다(그림 속 글자 없음). 위치: {places}."))
    if not mail.bodies:
        warnings.append(notice("no-body", "본문이 없는 메일입니다(첨부만 있음). 실패가 아닙니다."))
    markdown = "\n".join(mail.lines).strip()
    markdown = re.sub(r"\n{3,}", "\n\n", markdown)
    evidence = {"kind": "eml", "bodies": mail.bodies, "attachments": mail.attachments, "nested": mail.nested, "inline_images": mail.inline_images}
    return ParsedDocument(markdown, PARSER, VERSION, warnings=warnings, evidence=evidence)
