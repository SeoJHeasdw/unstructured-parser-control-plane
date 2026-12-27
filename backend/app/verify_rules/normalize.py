"""대조 기준 글 형태: 글자 접기·공백 빼기(compact, 숫자 사이 틈은 남긴다), 결과 줄·표 칸·원본 줄 정리, 숫자·낱말·칸 나누기, 결과의 콘솔 표시.
모든 대조 규칙이 원본과 결과를 같은 형태로 바꿔 비교하려고 쓴다."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import html
import re
import unicodedata

from app.textnorm import LIST_NUMERAL, SUPERSCRIPT_LETTERS, is_special

_HTML_COMMENT = re.compile(r"<!--.*?-->")
_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")
# 줄 앞 글머리 기호(여러 개·기울임 표시 안쪽 포함). Docling이 목록 표시로 바꾸는 기호를 담고, 뜻이 있는 ✓·✗·※는 뺀다.
BULLETS = re.compile(r"^(?:[^\S\n]*[*_]?[-*+•·▪●○■□◦‣⁃–∙▫►▶▸➤➢⁌⁍][^\S\n]+)+", re.MULTILINE)
# 파서가 번호 매기기 서식으로 만든 목록 표시(원본 XML에는 글자로 없음): 1. · (1) · 1.2. · 제1조 · ① · ⑴ · I. · a) · (가) · ㄱ. · 십일. · 스물하나. · 가.1. · →1.
LIST_MARKER = re.compile(r"^\s*(?:[-*+]\s+)?(?P<marker>(?:[^\w\s()]{1,2}\s?)?\(?(?:제\s?(?:" + LIST_NUMERAL + r")\s?[조항장절관편]"
                         r"|(?:" + LIST_NUMERAL + r")(?:\.(?:" + LIST_NUMERAL + r"))*(?:[.)．、]|(?<=\d)-)|[①-⑳㉑-㉟㊱-㊿⑴-⒇⒈-⒛㉠-㉻㈀-㈜])\)?)\s")
HEADING = re.compile(r"^\s{0,3}#{1,6}\s+")
SHEET_HEADING = re.compile(r"^## 시트: (.+)$")  # Docling 어댑터가 시트 내용 앞에 넣는 제목
_QUOTE = re.compile(r"^\s*(?:>\s?)+")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)\s]*\)")
_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
_EMPHASIS = re.compile(r"\*\*|__|(?<!~)~~(?!~)")
_TOKEN = re.compile(r"\d+(?:[.,:/]\d+)*|[^\W\d_]+|[^\w\s]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")
GARBLED = re.compile("[\ue000-\uf8ff\ufffd]")
DIGIT = re.compile(r"\d")

IGNORED = set("|*_`\\\u200b\u200c\u200d\u2060\ufeff\u00ad")
FOLD = str.maketrans({
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-", "\ufe63": "-", "\uff0d": "-",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u2026": "...",
    "\u30fb": "·", "\u2219": "·", "\u22c5": "·", "\uff5e": "~", "\u00a0": " ", "\u3000": " ", "\u2007": " ", "\u202f": " ",
    "\ufb01": "fi", "\ufb02": "fl", "\u00b5": "\u03bc", "™": "TM", "℠": "SM",
    **{raised: plain for plain, raised in SUPERSCRIPT_LETTERS.items()},
})
IMAGE_MARK = "<!-- image -->"  # Docling이 그림 자리에 남기는 표시
# 콘솔이 결과에 넣는 이름표(원본 글이 아니다): 결과에만 있는 글 검사에서 원본으로 설명된 것으로 본다.
CONSOLE_LABEL = re.compile(r"\[양식\s*입력값\]|^\s*(?:체크박스|글상자)\s+[A-Z]{1,3}\d+\s*:|발표자\s*메모\(\s*슬라이드\s*\d+\s*\)\s*:|^\s*댓글\(\s*슬라이드\s*\d+[^)]*\)\s*:|^\s*셀\s*메모\s+[A-Z]{1,3}\d+\s*(?:\([^)]*\))?\s*:|^\s*메모\s*\d+\s*(?:\([^)]*\))?\s*:|^Word\s*메모\s*\d+\s*개$|^\s*시트\s*:|^(?:Line|Bar|Pie|Area|Scatter|Column|Doughnut|Radar|Bubble|Stock|Surface)"
                           r"(?: chart)?$|^_\(.*\)_$|^\(본문 없음\)$", re.IGNORECASE)
EQUATION = re.compile(r"\$\$?[^$\n]*\\[A-Za-z]+[^$\n]*\$\$?")  # 파서가 수식(OMML)을 LaTeX로 적은 곳: 원본 글자 층에는 수식이 없다
# 메일 결과에서 콘솔이 만든 줄(제목 없는 메일의 제목, 그림·첨부 목록 제목, 안내)과 헤더·첨부 표의 머리글
MAIL_STRUCTURE = re.compile(r"^\s*(?:_\(|#+ (?:\(제목 없음\)$|본문 그림 \d+개|첨부 \d+개))")
MAIL_TABLE = re.compile(r"^\| (?:항목 \| 값|이름 \| 형식 \| 크기 \| 위치|위치 \| 형식 \| 크기 \| 연결(?: \| 속한 본문)?) \|$")
# ZIP 결과에서 콘솔이 만든 줄(app/adapters/zip_list.py): 제목, 줄인 목록 안내, 표 머리글.
ZIP_LIST_LINE = re.compile(r"^(?:# 압축 파일 목록|_\(.*\)_|\| 이름 \| 크기 \|)$")
CHART_KIND = re.compile(r"^(?:Line|Bar|Pie|Area|Scatter|Column|Doughnut|Radar|Bubble|Stock|Surface)(?: chart)?$", re.IGNORECASE)
PICTURE_LABEL = "[그림 속 글자]"
SUPPLEMENT_OCR = "[그림 OCR"
PICTURE_PLACE = re.compile(r"\[그림 (?:OCR\]|[A-Z]{1,3}\d+\])")  # 통합문서 셀 위 그림 자리(xlsx_controls.PICTURE_MARK)·그 자리에 넣은 OCR 글
DESCRIPTION_MARK = "[그림 설명"  # 모델이 만든 그림 설명: 원본 글자가 아니므로 숫자 대조에서 뺀다
SHAPE_LINKS = "[도형 연결"  # 도식의 상자 글을 연결 순서로 다시 적은 줄: 그 글은 본문에서 이미 대조한다


def unlayered(raw: str) -> bool:
    """원본 글자 층과 대조하지 않는 줄: 그림을 읽은 글, 모델의 설명, 도형 연결."""
    return PICTURE_LABEL in raw or SUPPLEMENT_OCR in raw or DESCRIPTION_MARK in raw or SHAPE_LINKS in raw


def fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(FOLD)


# str.isspace()가 참인 글자 전부(Python 3.12·3.13 유니코드 표 기준, 테스트가 전체 범위와 대조).
WHITESPACE = "\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
# 숫자와 숫자 사이의 공백·칸 경계는 뜻이 있다('1 2.5'와 '12.5'). 대조 글에 빈칸 하나로 남긴다.
_KEPT_GAP = "\x00"
_COMPACT = {**FOLD, **{ord(ch): None for ch in WHITESPACE}, **{ord(ch): None for ch in IGNORED}, ord(_KEPT_GAP): " "}
_IGNORED_CLASS = "".join(re.escape(ch) for ch in sorted(IGNORED - {"|"}))
_GAP_CLASS = "".join(re.escape(ch) for ch in WHITESPACE) + "|"
_DIGIT_GAP = re.compile(f"(?<=[0-9])[{_IGNORED_CLASS}]*[{_GAP_CLASS}][{_IGNORED_CLASS}{_GAP_CLASS}]*(?=[0-9])")


def compact(text: str) -> str:
    """fold 뒤 공백·표 꾸밈 글자를 뺀 글(대조의 기준 형태). 숫자 사이의 띄어쓰기·칸 경계만 빈칸 하나로 남는다."""
    return _DIGIT_GAP.sub(_KEPT_GAP, unicodedata.normalize("NFC", text)).translate(_COMPACT)


def result_plain(line: str) -> str:
    return BULLETS.sub("", result_text(line))  # 목록 표시('- ')와 굵게 쓴 기호('**●** ')를 걷은 뒤 기호


def result_text(line: str) -> str:
    """결과 줄에서 Markdown 표시를 걷은 글(줄 앞 글머리 기호는 남는다)."""
    if SEPARATOR.match(line):
        return ""
    text = _HTML_COMMENT.sub(" ", line)
    text = _BR.sub(" ", text)
    text = HEADING.sub("", text)
    text = _QUOTE.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _EMPHASIS.sub("", text)
    text = _ESCAPE.sub(r"\1", text)
    return html.unescape(text)


def cell_plain(text: str) -> str:
    """표 칸 하나의 글. 줄 앞 Markdown 표시(목록 기호·제목·인용·구분선)는 칸 안에서 글자 그대로다('■ 2구간', '-', '# 1')."""
    text = _HTML_COMMENT.sub(" ", text)
    text = _BR.sub(" ", text)
    text = _LINK.sub(r"\1", text)
    text = _EMPHASIS.sub("", text)
    text = _ESCAPE.sub(r"\1", text)
    return html.unescape(text)


def source_plain(line: str) -> str:
    return BULLETS.sub("", line)


def head_bullets(text: str) -> str:
    """줄 앞에서 걷어 내는 글머리 기호들('-'·'*'·'+'는 부호·곱하기·목록 표시와 겹쳐 뺀다)."""
    return "".join(ch for match in BULLETS.finditer(text) for ch in fold(match.group(0)) if ch not in "-*+_ " and not ch.isspace())


def source_line(line, fmt: str) -> str:
    """원본 줄(SourceLine)의 대조용 글. TXT·MD·LOG는 결과가 원본 글 그대로라 원본 줄도 결과 줄과 같은 기준으로 정리한다(링크·강조 표시, 표 행 포함).
    다른 형식의 글 문서 표 행은 그대로 둔다: 칸 앞 기호('● 시료 보관')는 칸 값이고 결과 표 줄('| ● …')도 걷지 않는다."""
    if fmt in ("TXT", "MD", "LOG"):
        return result_plain(line.text)
    text = html.unescape(line.text)             # 웹에서 내보낸 글에 남은 '&nbsp;': 결과 줄도 풀어서 견준다
    return text if line.columns is not None else source_plain(text)


def numbers(text: str) -> list[str]:
    out = []
    for match in _NUMBER.finditer(fold(text)):
        value = match.group(0)
        if THOUSANDS.fullmatch(value):
            value = value.replace(",", "")
        out.append(value)
    return out


_CELL_SPLIT = re.compile(r"(?<!\\)\|")
_GROUPING = re.compile(r"(?<![\d.,])(\d{1,3})((?:,\d{3})+)(?![\d,])")


def value_key(text: str) -> str:
    """칸 값 비교 기준: compact에서 천 단위 쉼표만 뺀다(1,234 = 1234)."""
    c = compact(text)
    return _GROUPING.sub(lambda m: m.group(1) + m.group(2).replace(",", ""), c) if "," in c else c


def _row_parts(raw: str) -> list[str]:
    parts = _CELL_SPLIT.split(raw.strip())
    if parts and not parts[0].strip():
        parts = parts[1:]
    if parts and not parts[-1].strip():
        parts = parts[:-1]
    return parts


def cells(raw: str) -> list[str]:
    """표 행의 칸 값(대조 기준 형태)."""
    return [value_key(cell_plain(part)) for part in _row_parts(raw)]


def cell_texts(raw: str) -> list[str]:
    """표 행의 칸 글(사람에게 보이는 형태). cells와 같은 순서·길이."""
    return [" ".join(cell_plain(part).split()) for part in _row_parts(raw)]


def bounded(text: str, start: int, end: int) -> bool:
    """대조 글 text[start:end]가 더 긴 숫자의 일부가 아닌지('99.2'는 '99.21'·'199.2'의 일부다)."""
    if start and text[start].isdigit():
        if text[start - 1].isdigit() or (text[start - 1] in ".," and start >= 2 and text[start - 2].isdigit()):
            return False
    if end < len(text) and text[end - 1].isdigit():
        if text[end].isdigit() or (text[end] in ".," and end + 1 < len(text) and text[end + 1].isdigit()):
            return False
    return True


def holds(text: str, value: str) -> bool:
    """대조 글 안에 값이 온전히 있는지(더 긴 숫자의 일부는 아니다)."""
    at = text.find(value) if value else -1
    while at >= 0:
        if bounded(text, at, at + len(value)):
            return True
        at = text.find(value, at + 1)
    return False


def join_values(values: list[str]) -> str:
    """대조 기준 칸 값들을 이은 글. 맞닿은 두 숫자는 한 숫자로 잇지 않는다."""
    out = ""
    for value in values:
        out += (" " if out and value and out[-1].isdigit() and value[0].isdigit() else "") + value
    return out


def specials(text: str) -> Counter:
    return Counter(ch for ch in fold(text) if is_special(ch))


@dataclass
class Token:
    norm: str
    start: int
    end: int


def tokens(text: str) -> list[Token]:
    """천 단위 쉼표는 같은 숫자로 본다(1234 = 1,234)."""
    folded = fold(text)
    out = []
    for m in _TOKEN.finditer(folded):
        norm = m.group(0)
        if norm[0].isdigit() and "," in norm and THOUSANDS.fullmatch(norm):
            norm = norm.replace(",", "")
        out.append(Token(norm, m.start(), m.end()))
    return out


def compact_map(text: str) -> list[int]:
    """fold(text)의 글자 위치 → compact(text)의 위치(마지막 원소는 compact 길이). compact는 fold에서 공백·꾸밈 글자만 뺀 글이다
    (숫자 사이 틈은 그 첫 글자가 빈칸 하나로 남는다)."""
    folded = fold(text)
    gaps = {match.start() for match in _DIGIT_GAP.finditer(folded)}
    out, kept = [], 0
    for position, ch in enumerate(folded):
        out.append(kept)
        if position in gaps or (ch not in WHITESPACE and ch not in IGNORED):
            kept += 1
    out.append(kept)
    return out


def clip(text: str, center: int = 0, width: int = 160) -> str:
    text = " ".join(text.split())
    if len(text) <= width:
        return text
    start = max(0, min(center - width // 3, len(text) - width))
    return ("…" if start else "") + text[start:start + width] + ("…" if start + width < len(text) else "")
