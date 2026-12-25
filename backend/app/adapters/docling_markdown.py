"""Docling 문서 → 저장할 Markdown. 글자 서식 표시·표·링크를 읽는 데 필요한 만큼만 적는다.

Docling은 서식이 바뀌는 글 조각마다 표시를 따로 붙이고(굵은 2와 굵은 위첨자 nd → '**2****nd**'), 표는 가장 긴 칸에 맞춰 공백과 '-'를 채운다.
여기서는 서식을 글자 단위로 모아 이어진 곳에 한 쌍만 적고, 표는 채움 없이 적는다.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from app.adapters.base import MARKDOWN_TEXT

# 서식 조각의 앞뒤에 잠시 두는 글자. 유니코드가 글에 쓰지 않는다고 정한 값(비문자)이라 원본 글과 섞이지 않는다.
_OPEN = {"~~": "\ufdd0", "**": "\ufdd1", "*": "\ufdd2"}
_CLOSE = {"~~": "\ufdd3", "**": "\ufdd4", "*": "\ufdd5"}
_KIND = {**{mark: (style, True) for style, mark in _OPEN.items()}, **{mark: (style, False) for style, mark in _CLOSE.items()}}
_ANY = re.compile("[\ufdd0-\ufdd5]")
_SAME_LINK = re.compile(r"\[([^\[\]\n]*)\](\([^()\s]+\))\[([^\[\]\n]*)\]\2")
_TABLE = re.compile(r"^\|.*\|\n\|(?:[ :-]*-[ :-]*\|)+(?:\n\|.*\|)*$", re.M)
_QUOTE = re.compile(r"^(\s*(?:(?:[-*+]|\d+[.)])\s+)*)>", re.M)
_WHOLE = re.compile(r"^\*{2,3}([^*]+)\*{2,3}$")

Range = tuple[int, int]


def _punctuation(ch: str) -> bool:
    return unicodedata.category(ch)[0] in "PS"


def _reads(text: str, start: int, end: int) -> bool:
    """이 자리의 표시가 Markdown에서 서식으로 읽히는지(CommonMark의 여닫는 규칙). '**(1)**항목'은 별표가 글자로 남는다."""
    before, after = text[start - 1:start], text[end:end + 1]
    return (not _punctuation(text[start]) or not before or before.isspace() or _punctuation(before)) \
        and (not _punctuation(text[end - 1]) or not after or after.isspace() or _punctuation(after))


def _ranges(text: str, on: list[bool]) -> list[Range]:
    """서식이 이어진 구간. 사이에 공백만 있으면 잇고, 양 끝 공백은 뺀다."""
    out: list[Range] = []
    for index, ch in enumerate(text):
        if not on[index] or ch.isspace():
            continue
        if out and (out[-1][1] == index or not text[out[-1][1]:index].strip()):
            out[-1] = (out[-1][0], index + 1)
        else:
            out.append((index, index + 1))
    return out


def _line(text: str, on: dict[str, list[bool]]) -> str:
    chosen: list[tuple[int, int, str]] = []
    for style in ("~~", "**", "*"):                         # 뜻이 큰 표시부터. 먼저 고른 표시와 엇갈리거나 맞닿는 표시는 뺀다
        chosen += [(start, end, style) for start, end in _ranges(text, on[style])
                   if style == "~~" or any(ch.isalnum() for ch in text[start:end]) and _reads(text, start, end)
                   and all(a <= start and end <= b or start <= a and b <= end or end < a or b < start for a, b, _ in chosen)]
    starts: dict[int, str] = {}
    ends: dict[int, str] = {}
    for start, end, style in sorted(chosen, key=lambda span: span[0] - span[1]):    # 긴 것이 바깥
        starts[start] = starts.get(start, "") + style
        ends[end] = style + ends.get(end, "")
    return "".join(ends.get(index, "") + starts.get(index, "") + text[index:index + 1] for index in range(len(text) + 1))


def tidy(marked: str) -> str:
    """서식 조각의 앞뒤 표시를 모아 줄마다 이어진 곳에 한 쌍씩 적는다."""
    if not _ANY.search(marked):
        return _joined_links(marked)
    depth = dict.fromkeys(_OPEN, 0)
    chars: list[str] = []
    on: dict[str, list[bool]] = {style: [] for style in _OPEN}
    for ch in marked:
        if ch in _KIND:
            style, opens = _KIND[ch]
            depth[style] += 1 if opens else -1
            continue
        chars.append(ch)
        for style in on:
            on[style].append(depth[style] > 0)
    out, at = [], 0
    for text in "".join(chars).split("\n"):
        out.append(_line(text, {style: flags[at:at + len(text)] for style, flags in on.items()}))
        at += len(text) + 1
    return _joined_links("\n".join(out))


def _joined_links(text: str) -> str:
    """서식 때문에 나뉜 같은 링크를 하나로 잇는다."""
    while "](" in text and (joined := _SAME_LINK.sub(r"[\1\3]\2", text)) != text:
        text = joined
    return text


def _row(line: str) -> list[str]:
    return [" ".join(cell.split()).replace("&#124;", "\\|") for cell in line.strip()[1:-1].split("|")]


def compact(table: str) -> str:
    """폭을 맞춘 공백과 긴 '-'를 뺀 표. 머리글 행은 Markdown에서 늘 굵게 보이므로 칸 전체를 감싼 굵게 표시를 뺀다."""
    lines = table.split("\n")
    rows = [_row(lines[0]), *map(_row, lines[2:])]
    rows[0] = [_WHOLE.sub(r"\1", cell) for cell in rows[0]]
    out = ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join([out[0], "|" + " --- |" * len(rows[0]), *out[1:]])


@lru_cache(maxsize=1)
def _serializer_class():
    from docling_core.transforms.serializer.markdown import MarkdownDocSerializer

    class Clean(MarkdownDocSerializer):
        def serialize_bold(self, text: str, **kwargs):
            return _OPEN["**"] + text + _CLOSE["**"]

        def serialize_italic(self, text: str, **kwargs):
            return _OPEN["*"] + text + _CLOSE["*"]

        def serialize_strikethrough(self, text: str, **kwargs):
            return _OPEN["~~"] + text + _CLOSE["~~"]

        def serialize_hyperlink(self, text: str, hyperlink, **kwargs):
            shown = _ANY.sub("", text).strip()
            target = str(hyperlink)
            if target.startswith("#"):                      # 문서 안 책갈피(목차)는 결과에 없는 자리다
                return text
            # 보이는 글이 주소와 같으면 두 번 적지 않는다.
            if shown.rstrip("/") in (target.rstrip("/"), target.removeprefix("mailto:"), _plain_path(target).rstrip("/")):
                return text
            return super().serialize_hyperlink(text=text, hyperlink=hyperlink, **kwargs)

    return Clean


def _plain_path(target: str) -> str:
    from urllib.parse import unquote
    path = unquote(target)
    return path.removeprefix("file:///").removeprefix("file:")


def _literal(text: str, items: list) -> str:
    """줄머리의 >와 #는 문서의 글자다(부등호, '# of samples'). 그대로 두면 인용·제목으로 그려져 '>= 100'이 '= 100'이 된다."""
    if text.startswith("```"):
        return text
    text = _QUOTE.sub(r"\1\>", text)
    for item in items:
        own = getattr(item, "text", "") or ""
        if re.match(r"#{1,6}\s", own) and item.label not in ("title", "section_header"):
            text = re.sub("^" + re.escape(own[:12]), lambda match: "\\" + match[0], text, flags=re.M)
    return text


def markdown_pieces(document, layers=None) -> list:
    """직렬화 조각들. 조각의 글을 빈 줄로 이으면 저장할 Markdown이다."""
    from docling_core.transforms.serializer.markdown import MarkdownParams
    from docling_core.types.doc.document import DEFAULT_CONTENT_LAYERS, DOCUMENT_TOKENS_EXPORT_LABELS
    serializer = _serializer_class()(doc=document, params=MarkdownParams(
        labels=DOCUMENT_TOKENS_EXPORT_LABELS, layers=layers or DEFAULT_CONTENT_LAYERS, **MARKDOWN_TEXT))
    pieces = [piece for piece in serializer.get_parts() if piece.text]
    for piece in pieces:
        piece.text = _TABLE.sub(lambda match: compact(match[0]), _literal(tidy(piece.text), piece.get_unique_doc_items()))
    return pieces


def to_markdown(document, layers=None) -> str:
    return "\n\n".join(piece.text for piece in markdown_pieces(document, layers))
