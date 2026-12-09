"""파싱 결과를 원본 글자(source_text)와 자동으로 대조해 사람이 봐야 할 곳(의심 지점, S번호)을 고른다. 판정이 아니라 후보다."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
import html
import math
import re
import unicodedata

from app.adapters.text import DELIMITERS, decode_table
from app.fidelity.report import SUPPLEMENT_MARK
from app.qc import assign_ids, priority, reason, rule_key
from app.source_text import SourceLine, SourceText, SourceUnit
from app.textnorm import LIST_NUMERAL, is_special
from app.xlsx_controls import column_letters

SEVERITY = ("high", "medium", "low")
MAX_SPOTS = 400
MAX_FINDINGS = 20_000
_GRID_DIFF_ROWS = 20_000

_HTML_COMMENT = re.compile(r"<!--.*?-->")
_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$")
# 줄 앞 글머리 기호(여러 개·기울임 표시 안쪽 포함). Docling이 목록 표시로 바꾸는 기호를 담고, 뜻이 있는 ✓·✗·※는 뺀다.
_BULLETS = re.compile(r"^(?:[^\S\n]*[*_]?[-*+•·▪●○■□◦‣⁃–∙▫►▶▸➤➢⁌⁍][^\S\n]+)+", re.MULTILINE)
# 파서가 번호 매기기 서식으로 만든 목록 표시(원본 XML에는 글자로 없음): 1. · (1) · 1.2. · 제1조 · ① · ⑴ · I. · a) · (가) · ㄱ. · 십일. · 스물하나. · 가.1. · →1.
_LIST_MARKER = re.compile(r"^\s*(?:[-*+]\s+)?(?P<marker>(?:[^\w\s()]{1,2}\s?)?\(?(?:제\s?(?:" + LIST_NUMERAL + r")\s?[조항장절관편]"
                          r"|(?:" + LIST_NUMERAL + r")(?:\.(?:" + LIST_NUMERAL + r"))*[.)．、]|[①-⑳㉑-㉟㊱-㊿⑴-⒇⒈-⒛㉠-㉻㈀-㈜])\)?)\s")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+")
_SHEET_HEADING = re.compile(r"^## 시트: (.+)$")  # Docling 어댑터가 시트 내용 앞에 넣는 제목
_QUOTE = re.compile(r"^\s*>\s?")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)\s]*\)")
_ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")
_EMPHASIS = re.compile(r"\*\*|__|~~")
_TOKEN = re.compile(r"\d+(?:[.,:/]\d+)*|[^\W\d_]+|[^\w\s]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")
_GARBLED = re.compile("[\ue000-\uf8ff\ufffd]")
_DIGIT = re.compile(r"\d")
_MEANINGFUL = set("%‰°<>=≤≥±~")  # 숫자와 함께 뜻이 바뀌는 ASCII·기호


def _sensitive(text: str) -> bool:
    return any(ch.isdigit() or ch in _MEANINGFUL or is_special(ch) for ch in text)


# 판정·비교를 뜻하는 낱말: 한 글자만 바뀌어도(적합 → 부적합) 결론이 뒤집힌다. 한 글자 낱말(예·유·무)은 낱말 전체가 같을 때만.
_VERDICT_WORDS = frozenset(w.casefold() for w in (
    "적합", "부적합", "합격", "불합격", "승인", "불승인", "미승인", "반려", "통과", "불통과", "양호", "불량", "정상", "비정상", "이상",
    "일치", "불일치", "충족", "미충족", "만족", "불만족", "완료", "미완료", "유효", "무효", "보류", "폐기", "해당", "비해당", "있음", "없음",
    "예", "아니오", "아니요", "가능", "불가", "이하", "미만", "초과", "이내",
    "pass", "passed", "fail", "failed", "ok", "ng", "yes", "no", "approved", "rejected", "accept", "accepted", "reject", "conforms",
    "complies", "conform", "release", "released", "hold", "valid", "invalid", "true", "false", "positive", "negative", "detected", "nd"))
_VERDICT_STEMS = tuple(w for w in _VERDICT_WORDS if len(w) >= 2 and "가" <= w[0] <= "힣")


_LATIN_HEAD = re.compile(r"[A-Za-z]+")


def _verdict(word: str) -> bool:
    w = word.casefold()
    if w in _VERDICT_WORDS or (len(w) >= 2 and "가" <= w[0] <= "힣" and w.startswith(_VERDICT_STEMS)):
        return True
    head = _LATIN_HEAD.match(w)  # 'PASS로'처럼 로마자 낱말에 조사가 붙은 낱말
    return bool(head) and head.end() < len(w) and head.group(0) in _VERDICT_WORDS


def _appended(cell: str, choices: list[str], row_values: str) -> bool:
    """결과 칸이 원본 값을 담고 원본에 없는 글이 더 붙었는지(같은 행 다른 칸 값이 합쳐진 것은 아님)."""
    for choice in sorted((c for c in choices if c), key=len, reverse=True):
        at = cell.find(choice)
        if at < 0:
            continue
        rest = cell[:at] + cell[at + len(choice):]
        others = row_values.replace(choices[0], "", 1)
        return bool(rest) and rest not in others
    return False


def _numeric(norm: str) -> bool:
    return bool(norm) and norm[0].isdigit()


def _critical(tokens: list, i1: int, i2: int) -> bool:
    """tokens[i1:i2]가 바뀌면 뜻이 뒤집히는 자리인지: 판정어, 숫자 바로 뒤의 단위, 숫자 앞 부호·부등호."""
    for i in range(i1, min(i2, len(tokens))):
        norm = tokens[i].norm
        if _verdict(norm) or _sensitive(norm):
            return True
        if i > 0 and (_numeric(tokens[i - 1].norm) or tokens[i - 1].norm in ("°", "%")) and norm[:1].isalpha():
            return True  # 숫자 뒤 단위(°C → °F, bar → mbar)
        if norm in ("-", "+", "~", "/") and i + 1 < len(tokens) and _numeric(tokens[i + 1].norm):
            return True
    return False



_IGNORED = set("|*_`\\\u200b\u200c\u200d\u2060\ufeff\u00ad")
_FOLD = str.maketrans({
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-", "\ufe63": "-", "\uff0d": "-",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u2026": "...",
    "\u30fb": "·", "\u2219": "·", "\u22c5": "·", "\uff5e": "~", "\u00a0": " ", "\u3000": " ", "\u2007": " ", "\u202f": " ",
    "\ufb01": "fi", "\ufb02": "fl",
})
IMAGE_MARK = "<!-- image -->"  # Docling이 그림 자리에 남기는 표시
# 콘솔이 결과에 넣는 이름표(원본 글이 아니다): 역방향 검사에서 원본으로 설명된 것으로 본다.
_CONSOLE_LABEL = re.compile(r"\[양식\s*입력값\]|^\s*(?:체크박스|글상자)\s+[A-Z]{1,3}\d+\s*:|발표자\s*메모\(\s*슬라이드\s*\d+\s*\)\s*:|^\s*메모\s*\d+\s*(?:\([^)]*\))?\s*:|^Word\s*메모\s*\d+\s*개$|^\s*시트\s*:|^(?:Line|Bar|Pie|Area|Scatter|Column|Doughnut|Radar|Bubble|Stock|Surface)"
                            r"(?: chart)?$|^_\(.*\)_$|^\(본문 없음\)$", re.IGNORECASE)
_MAIL_STRUCTURE = re.compile(r"^\s*(?:\||#|_\()")  # 메일 결과의 헤더·첨부 표, 제목, 콘솔 안내
_CHART_KIND = re.compile(r"^(?:Line|Bar|Pie|Area|Scatter|Column|Doughnut|Radar|Bubble|Stock|Surface)(?: chart)?$", re.IGNORECASE)
MAX_IMAGE_SPOTS = 30
PICTURE_LABEL = "[그림 속 글자]"
SUPPLEMENT_OCR = "[그림 OCR"
_PICTURE_PLACE = re.compile(r"\[그림 (?:OCR\]|[A-Z]{1,3}\d+\])")  # 통합문서 셀 위 그림 자리(xlsx_controls.PICTURE_MARK)·그 자리에 넣은 OCR 글
DESCRIPTION_MARK = "[그림 설명"  # 모델이 만든 그림 설명: 원본 글자가 아니므로 숫자 대조에서 뺀다


def fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(_FOLD)


# str.isspace()가 참인 글자 전부(Python 3.12·3.13 유니코드 표 기준, 테스트가 전체 범위와 대조).
_WHITESPACE = "\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
_COMPACT = {**_FOLD, **{ord(ch): None for ch in _WHITESPACE}, **{ord(ch): None for ch in _IGNORED}}


def compact(text: str) -> str:
    """fold 뒤 공백·표 꾸밈 글자를 뺀 글(대조의 기준 형태)."""
    return unicodedata.normalize("NFC", text).translate(_COMPACT)


def result_plain(line: str) -> str:
    if _SEPARATOR.match(line):
        return ""
    text = _HTML_COMMENT.sub(" ", line)
    text = _BR.sub(" ", text)
    text = _HEADING.sub("", text)
    text = _QUOTE.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _EMPHASIS.sub("", text)
    text = _ESCAPE.sub(r"\1", text)
    return _BULLETS.sub("", html.unescape(text))  # 목록 표시('- ')와 굵게 쓴 기호('**●** ')를 걷은 뒤 기호


def cell_plain(text: str) -> str:
    """표 칸 하나의 글. 줄 앞 Markdown 표시(목록 기호·제목·인용·구분선)는 칸 안에서 글자 그대로다('■ 2구간', '-', '# 1')."""
    text = _HTML_COMMENT.sub(" ", text)
    text = _BR.sub(" ", text)
    text = _LINK.sub(r"\1", text)
    text = _EMPHASIS.sub("", text)
    text = _ESCAPE.sub(r"\1", text)
    return html.unescape(text)


def source_plain(line: str) -> str:
    return _BULLETS.sub("", line)


def numbers(text: str) -> list[str]:
    out = []
    for match in _NUMBER.finditer(fold(text)):
        value = match.group(0)
        if _THOUSANDS.fullmatch(value):
            value = value.replace(",", "")
        out.append(value)
    return out


_CELL_SPLIT = re.compile(r"(?<!\\)\|")
_COLUMN = re.compile(r"([A-Z]{1,3})\d+")
_CSV_COLUMN = re.compile(r"(\d+)열")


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


def _cells(raw: str) -> list[str]:
    """표 행의 칸 값(대조 기준 형태)."""
    return [value_key(cell_plain(part)) for part in _row_parts(raw)]


def _cell_texts(raw: str) -> list[str]:
    """표 행의 칸 글(사람에게 보이는 형태). _cells와 같은 순서·길이."""
    return [" ".join(cell_plain(part).split()) for part in _row_parts(raw)]


def _column_index(cell: str) -> int:
    match = _COLUMN.fullmatch(cell)
    if not match:
        return 0
    number = 0
    for ch in match.group(1):
        number = number * 26 + ord(ch) - 64
    return number


def _csv_column(cell: str) -> int:
    match = _CSV_COLUMN.search(cell)
    return int(match.group(1)) if match else 0


def specials(text: str) -> Counter:
    return Counter(ch for ch in fold(text) if is_special(ch))


@dataclass
class _Token:
    norm: str
    start: int
    end: int


def _tokens(text: str) -> list[_Token]:
    """천 단위 쉼표는 같은 숫자로 본다(1234 = 1,234)."""
    folded = fold(text)
    out = []
    for m in _TOKEN.finditer(folded):
        norm = m.group(0)
        if norm[0].isdigit() and "," in norm and _THOUSANDS.fullmatch(norm):
            norm = norm.replace(",", "")
        out.append(_Token(norm, m.start(), m.end()))
    return out


def _compact_map(text: str) -> list[int]:
    """fold(text)의 글자 위치 → compact(text)의 위치(마지막 원소는 compact 길이). compact는 fold에서 공백·꾸밈 글자만 뺀 글이다."""
    out, kept = [], 0
    for ch in fold(text):
        out.append(kept)
        if ch not in _WHITESPACE and ch not in _IGNORED:
            kept += 1
    out.append(kept)
    return out


def _clip(text: str, center: int = 0, width: int = 160) -> str:
    text = " ".join(text.split())
    if len(text) <= width:
        return text
    start = max(0, min(center - width // 3, len(text) - width))
    return ("…" if start else "") + text[start:start + width] + ("…" if start + width < len(text) else "")


class _Index:
    def __init__(self, numbers_: list[int], plain: dict[int, str]):
        self.numbers = numbers_
        self.plain = plain
        chunks, owner = [], []
        self.start: dict[int, int] = {}
        offset = 0
        for n in numbers_:
            c = compact(plain[n])
            chunks.append(c)
            owner.extend([n] * len(c))
            self.start[n] = offset
            offset += len(c)
        self.text = "".join(chunks)
        self.owner = owner
        self.position = {n: i for i, n in enumerate(numbers_)}
        self._tokens: dict[str, set[int]] | None = None
        self._counts: Counter | None = None

    @property
    def tokens(self) -> dict[str, set[int]]:
        if self._tokens is None:
            index: dict[str, set[int]] = defaultdict(set)
            for n in self.numbers:
                for token in _tokens(self.plain[n]):
                    index[token.norm].add(n)
            self._tokens = index
        return self._tokens

    @property
    def counts(self) -> Counter:
        if self._counts is None:
            self._counts = Counter(t.norm for n in self.numbers for t in _tokens(self.plain[n]))
        return self._counts

    def line_at(self, offset: int) -> int | None:
        return self.owner[offset] if 0 <= offset < len(self.owner) else (self.owner[-1] if self.owner else None)


class Verifier:
    def __init__(self, source: SourceText, markdown: str, locations: list[dict], parser: str | None, fmt: str,
                 evidence: dict | None = None):
        self.source, self.fmt, self.parser = source, fmt.upper(), parser or ""
        self.evidence = evidence or {}
        self.markdown = markdown
        self.reasons: list[dict] = []
        self.checks: list[dict] = []
        self.contract = False           # 형식 계약(통과 후보 기준)을 모두 채웠는지
        self.hidden_pages: list[str] = []
        self.hidden_conflicts = 0
        self.hidden_agreed = 0
        self.chart_tally = Counter()
        self.chart_partial: list[str] = []
        # TXT·MD·LOG는 결과가 원본 글 그대로라 원본 줄도 결과와 같은 기준으로 본다.
        self.source_plain = result_plain if self.fmt in ("TXT", "MD", "LOG") else source_plain
        self.raw = markdown.split("\n")
        self.plain = {n: result_plain(line) for n, line in enumerate(self.raw, start=1)}
        self.notes: list[str] = []
        self.spots: list[dict] = []
        self.units: list[dict] = []
        self._regions, self._rows, self.located = self._map_regions(locations)
        self.whole = _Index(list(self.plain), self.plain)
        self.supplement_text = "".join(compact(self.plain[n]) for n in sorted(self._supplement))
        self.source_all = compact("".join(self._source_text(line) for unit in source.units for line in unit.lines))
        self.source_numbers = {n for unit in source.units for line in unit.lines for n in numbers(self._source_text(line))}
        self.supplement_hits = 0
        self.unlocated: list[str] = []
        self._result_spots: set[tuple[str, int]] = set()  # (종류, 결과 줄)
        self._line_spot: dict[int, dict] = {}              # 결과 줄 → 그 줄의 원본 줄 차이 지점
        self._dropped: set[int] = set()                    # 묶음 처리로 뺀 지점의 id()
        self.hidden_missing: list[str] = []
        self.unread_result_lines = 0                       # 원본을 상한까지만 읽어 대조하지 않은 결과 줄·행
        self._table_rows: dict[int, tuple[str, list[str]]] = {}  # 결과 표 줄 → (압축한 글, 칸) — 위치 없는 표 대조에서 줄마다 한 번만 계산
        # 결과 줄마다 원본 글로 설명된 글자(compact 기준). 끝에 설명되지 않은 글(결과에만 있는 글)을 찾는다.
        self._covered: dict[int, bytearray] = {}
        self._reverse_lines: set[int] = set()   # 역방향 검사 대상 결과 줄(글 단위로 대조한 줄)
        self._changed_lines: set[int] = set()   # 정방향에서 이미 '다름'으로 짚은 결과 줄
        self._unit_counts: Counter = Counter()  # 지금 대조하는 원본 단위의 낱말 수
        self._sheet_lines: dict[str, set[int]] | None = None
        self._line_owner: dict[int, str] | None = None
        self._sheet_names: set[str] = set()
        self._charts: dict[str, list[dict]] = {}
        self._grid_index: dict[int, dict] = {}
        self._result_tokens: Counter | None = None
        self._source_tokens: Counter | None = None
        self._shown_compact: str | None = None
        if source.truncated and not self.located:
            # 원본을 앞부분만 읽었으면 결과도 그 범위까지만 본다. 결과 전체와 세면 뒤쪽의 같은 글 때문에 앞의 차이를 놓친다.
            cut = self._read_cut()
            if cut is not None:
                self.unread_result_lines = sum(1 for n in self.plain if n > cut and compact(self.plain[n]))
                self.whole = _Index([n for n in self.plain if n <= cut], self.plain)

    def _map_regions(self, locations: list[dict]):
        mark = next((n for n, line in enumerate(self.raw, start=1) if line.strip() == SUPPLEMENT_MARK), None)
        self._supplement = set(range(mark, len(self.raw) + 1)) if mark else set()
        owner: dict[int, set[str]] = defaultdict(set)
        rows: dict[tuple[str, int], list[tuple[int, int, int]]] = defaultdict(list)  # (시트, 행) → [(결과 줄, 시작 열, 열 수)]
        paged = self.fmt in ("PDF", "PPTX", "PPTM")
        sheets = self.fmt in ("XLSX", "XLSM")
        for loc in locations or []:
            start, end = loc.get("start_line") or 0, loc.get("end_line") or 0
            key = None
            if paged and loc.get("page"):
                key = f"p{loc['page']}"
            elif sheets and loc.get("sheet"):
                key = f"sheet:{loc['sheet']}"
            if key is None:
                continue
            for n in range(max(1, start), min(len(self.raw), end) + 1):
                owner[n].add(key)
                if sheets and loc.get("row") and start == end:
                    rows[(loc["sheet"], loc["row"])].append((n, loc.get("column") or 1, loc.get("columns") or 0))
        if not owner:
            return {}, rows, False
        titled: dict[int, str] = {}
        if sheets:
            known = {key for keys in owner.values() for key in keys} | {unit.key for unit in self.source.units if unit.sheet}
            current = None
            for n, line in enumerate(self.raw, start=1):
                if n in self._supplement:
                    break
                heading = _SHEET_HEADING.match(line)
                if heading:
                    current = f"sheet:{heading.group(1)}" if f"sheet:{heading.group(1)}" in known else None
                if current:
                    titled[n] = current
        regions: dict[str, list[int]] = defaultdict(list)
        previous: set[str] = set()
        following: dict[int, set[str]] = {}
        upcoming: set[str] = set()
        for n in range(len(self.raw), 0, -1):
            if n in owner:
                upcoming = owner[n]
            following[n] = upcoming
        for n in range(1, len(self.raw) + 1):
            if n in self._supplement:
                continue
            keys = owner.get(n)
            if keys:
                previous = keys
            elif n in titled:
                keys = {titled[n]}
            else:
                keys = previous | following.get(n, set())
            for key in keys:
                regions[key].append(n)
        return regions, rows, True

    def _read_cut(self) -> int | None:
        """원본에서 읽은 마지막 줄들이 끝나는 결과 줄. 찾지 못하면 None(결과 전체와 대조)."""
        tail = [c for c in (compact(self._source_text(line)) for unit in self.source.units for line in unit.lines[-3:]) if c][-3:]
        probe = "".join(tail)
        if len(probe) < 8:
            return None
        at = self.whole.text.rfind(probe)
        return self.whole.line_at(at + len(probe) - 1) if at >= 0 else None

    def _source_text(self, line: SourceLine) -> str:
        """원본 줄의 대조용 글. 글 문서의 표 행은 그대로 둔다: 칸 앞 기호('● 시료 보관')는 칸 값이고 결과 표 줄('| ● …')도 걷지 않는다.
        Markdown·TXT 원본은 결과와 같은 Markdown이라 표 행도 결과 줄처럼 정리한다(링크·강조 표시)."""
        return line.text if line.columns is not None and self.source_plain is source_plain else self.source_plain(line.text)

    def _coverage(self, n: int) -> bytearray:
        cov = self._covered.get(n)
        if cov is None:
            cov = self._covered[n] = bytearray(len(compact(self.plain[n])))
        return cov

    def _cover(self, index: _Index, start: int, end: int) -> None:
        """index.text의 [start, end)를 원본으로 설명된 글로 표시한다."""
        position = max(0, start)
        end = min(end, len(index.text))
        while position < end:
            n = index.owner[position]
            base = index.start[n]
            cov = self._coverage(n)
            stop = min(end, base + len(cov))
            cov[position - base:stop - base] = b"\x01" * (stop - position)
            position = stop

    def _covered_range(self, index: _Index, start: int, end: int) -> bool:
        position = start
        while position < end:
            n = index.owner[position]
            base = index.start[n]
            cov = self._covered.get(n)
            stop = min(end, base + len(compact(self.plain[n])))
            if cov is None or not all(cov[position - base:stop - base]):
                return False
            position = stop
        return True

    def _claim(self, index: _Index, c: str, prefer: int) -> int:
        """c가 나오는 곳 중 아직 설명되지 않은 곳(prefer 이후 먼저)을 원본으로 설명된 글로 표시한다. 찾은 위치(없으면 -1)."""
        first = -1
        for begin in ((prefer, 0) if prefer > 0 else (0,)):
            at = index.text.find(c, begin)
            while at >= 0:
                if first < 0:
                    first = at
                if not self._covered_range(index, at, at + len(c)):
                    self._cover(index, at, at + len(c))
                    return at
                at = index.text.find(c, at + 1)
        return first

    def _cover_tokens(self, tokens: list[tuple[_Token, int]]) -> None:
        """결과 낱말(낱말, 결과 줄)들을 원본으로 설명된 글로 표시한다."""
        maps: dict[int, list[int]] = {}
        for token, n in tokens:
            mapping = maps.get(n)
            if mapping is None:
                mapping = maps[n] = _compact_map(self.plain[n])
            cov = self._coverage(n)
            a, b = mapping[token.start], mapping[token.end]
            cov[a:b] = b"\x01" * (b - a)

    def _claim_elsewhere(self, index: _Index, text: str, token: bool) -> None:
        """다른 줄에서 찾은 원본 글(순서·줄바꿈 차이)을 그 자리의 결과 글로 설명된 것으로 표시한다. 낱말은 낱말 경계로만."""
        if not token:
            self._claim(index, text, -1)
            return
        for n in sorted(index.tokens.get(text) or ()):
            if n in self._supplement:
                continue
            mapping = None
            cov = self._coverage(n)
            for candidate in _tokens(self.plain[n]):
                if candidate.norm != text:
                    continue
                mapping = mapping or _compact_map(self.plain[n])
                a, b = mapping[candidate.start], mapping[candidate.end]
                if a < b and not all(cov[a:b]):
                    cov[a:b] = b"\x01" * (b - a)
                    return

    def _token_count(self, norm: str, side: str) -> int:
        """낱말 하나가 결과·원본 전체에 낱말로 나온 횟수('적합'은 '부적합' 안을 세지 않는다)."""
        if side == "result":
            if self._result_tokens is None:
                self._result_tokens = Counter(t.norm for n in self.whole.numbers for t in _tokens(self.plain[n]))
            return self._result_tokens[norm]
        if self._source_tokens is None:
            self._source_tokens = Counter(t.norm for unit in self.source.units for line in unit.lines
                                          for t in _tokens(self._source_text(line)))
        return self._source_tokens[norm]

    def _index_for(self, unit: SourceUnit) -> tuple[_Index, bool]:
        if self.located and unit.key in self._regions:
            return _Index(self._regions[unit.key], self.plain), True
        if self.located and unit.lines and unit.kind not in ("scan", "hidden"):
            self.unlocated.append(unit.label)
        return self.whole, False

    def spot(self, unit: SourceUnit, severity: str, kind: str, message: str, ref: str = "", line: int | None = None,
             line_end: int | None = None, source: str = "", source_hit: str = "", result: str = "", result_hit: str = "",
             cell: str | None = None, result_role: str = "same") -> dict:
        entry = {"severity": severity, "kind": kind, "message": message, "unit": unit.key, "label": unit.label,
                 "page": unit.page, "sheet": unit.sheet, "cell": cell, "ref": ref or unit.label, "line": line,
                 "line_end": line_end or line, "source": source, "source_hit": source_hit, "result": result,
                 "result_hit": result_hit, "result_role": result_role}
        self.spots.append(entry)
        return entry

    def _drop(self, entries) -> None:
        # 지점마다 list.remove 하면 제곱 시간이 든다.
        drop = {id(entry) for entry in entries}
        if drop:
            self._dropped |= drop
            self.spots = [entry for entry in self.spots if id(entry) not in drop]

    def result_text(self, line: int | None, center_text: str = "") -> str:
        if not line:
            return ""
        raw = self.raw[line - 1]
        position = raw.find(center_text) if center_text else 0
        return _clip(raw, max(position, 0))

    def run(self) -> dict:
        furniture = self._furniture()
        for unit in self.source.units:
            if unit.kind == "chart":
                self.units.append(self._check_chart(unit))
                continue
            if unit.kind == "alternative":
                self.units.append(self._check_alternative(unit))
                continue
            if self.fmt == "CSV" and self.source.records is not None:
                stats = self._check_csv_grid(unit)
                if stats is None:
                    stats = self._check_cells(unit)
            elif self.fmt in ("XLSX", "XLSM") or (self.fmt == "CSV" and unit.lines and unit.lines[0].cells is not None):
                stats = self._check_cells(unit)
            else:
                stats = self._check_text(unit, furniture)
            self.units.append(stats)
        self._reverse_check()
        self._image_ocr_lines()
        self._image_unread()
        if self.fmt == "PDF" and self.parser == "pdf-text":
            self.notes.append("이 결과는 원본과 같은 PDF 글자 층으로 파싱했습니다(pdf-text). 글자 누락은 거의 드러나지 않으니 "
                              "표 구조·읽는 순서는 원문 대조로 사람이 확인하세요.")
        if self.fmt in ("XLSX", "XLSM"):
            self.notes.append("파서도 같은 저장 값(openpyxl)을 읽습니다. 빠진 시트·행·칸과 표기 차이를 찾는 데 쓰입니다.")
        if furniture:
            self.notes.append(f"쪽마다 반복되는 줄 {len(furniture)}종(머리말·꼬리말·쪽 번호)은 대조에서 뺐습니다.")
        if self.unlocated:
            self.notes.append("결과 줄의 원문 위치가 기록되지 않은 " + ", ".join(self.unlocated[:6]) + (f" 외 {len(self.unlocated) - 6}개" if len(self.unlocated) > 6 else "")
                              + "은(는) 문서 전체와 대조했습니다.")
        if self.hidden_missing:
            self.notes.append("원본에서 숨긴 " + ", ".join(self.hidden_missing[:6]) + "의 내용은 결과에 없습니다(파서는 화면에 보이지 않는 시트·슬라이드·메일 대체 본문을 넣지 않음). 필요하면 원본에서 확인하세요.")
        if self.supplement_hits:
            self.notes.append(f"원래 위치가 아니라 결과 끝의 '보충 추출'에서만 찾은 글 {self.supplement_hits}곳이 있습니다(충실도 경고 supplement).")
        if self.located is False and self.fmt in ("PDF", "PPTX", "PPTM", "XLSX", "XLSM") and any(u.lines for u in self.source.units):
            self.notes.append("결과에 원문 위치(쪽·시트)가 기록되지 않아 단위 구분 없이 문서 전체와 대조했습니다.")
        if self.source.truncated:
            self.notes.append("원본이 커서 앞부분만 대조했습니다." + (f" 결과의 뒤쪽 {self.unread_result_lines:,}줄(행)은 대조하지 않았습니다(의심점으로도, 확인으로도 세지 않음)."
                                                               if self.unread_result_lines else ""))
        self.notes.extend(self.source.notes)
        self._judge()
        unit_rank = {unit.key: index for index, unit in enumerate(self.source.units)}
        for spot in self.spots:
            spot.setdefault("source_layer", self._layer_of(spot))
        ordered = sorted(enumerate(self.spots), key=lambda pair: (unit_rank.get(pair[1]["unit"], len(unit_rank)), pair[1]["line"] or 0, pair[0]))
        spots = [entry for _, entry in ordered]
        assign_ids(spots)
        ranked = priority(spots, unit_rank)
        dropped = 0
        if len(spots) > MAX_FINDINGS:
            keep = {id(entry) for entry in ranked[:MAX_FINDINGS]}
            dropped = len(spots) - MAX_FINDINGS
            spots = [entry for entry in spots if id(entry) in keep]
            self.reasons.append(reason("findings_capped", f"의심점이 {len(spots) + dropped:,}곳이라 우선순위가 높은 {MAX_FINDINGS:,}곳만 상세를 남겼습니다. "
                                       f"상세가 없는 {dropped:,}곳은 미해결로 셉니다(앞의 지점을 모두 확인해도 통과 후보가 되지 않습니다).", omitted=dropped))
        for number, entry in enumerate(spots, start=1):
            entry["key"] = f"S{number}"
        counts = Counter(entry["severity"] for entry in spots)
        source_chars = sum(u["source_chars"] for u in self.units)
        matched = sum(u["matched_chars"] for u in self.units)
        summary = {"units": len(self.units), "checked": sum(1 for u in self.units if u["state"] == "checked"),
                   "source_chars": source_chars, "matched_chars": matched,
                   "coverage": round(matched / source_chars, 4) if source_chars else None,
                   "spots": len(spots), **{name: counts.get(name, 0) for name in SEVERITY},
                   "scan_units": sum(1 for u in self.units if u["kind"] == "scan")}
        top = sorted(spots, key=lambda e: e["rank"])
        return {"method": self.source.method, "format": self.fmt, "parser": self.parser, "rule_version": rule_key(),
                "source_layer": self.source.layer, "summary": summary, "units": self.units, "spots": spots,
                "spots_total": len(spots) + dropped, "omitted": dropped, "top": [entry["key"] for entry in top[:20]], "notes": self.notes,
                "reasons": self.reasons, "checks": self.checks, "contract": self.contract}

    def _layer_of(self, spot: dict) -> str:
        if spot["kind"] == "image_ocr" or spot["kind"] == "scan_ocr":
            return "ocr_model"
        return self.source.layer

    def _judge(self) -> None:
        units = self.units
        scans = [u["label"] for u in units if u["state"] == "scan"]
        garbled = [u["label"] for u in units if u["state"] == "garbled"]
        hidden_layer = self.hidden_pages
        if scans:
            self.reasons.append(reason("scan", f"글자 층이 없는 {_names(scans)}: 결과 글자는 OCR 모델이 읽은 것이라 원본 그림과 사람이 대조해야 합니다."))
        if garbled:
            self.reasons.append(reason("source_garbled", f"원본 글자 층이 깨진 {_names(garbled)}: 자동 대조를 할 수 없습니다."))
        if hidden_layer:
            agreed = f" 그림 OCR과 값이 같은 그림 {self.hidden_agreed}개도 모델 판독이라 운영 승인 근거로 쓰지 않습니다." if self.hidden_agreed else ""
            self.reasons.append(reason("hidden_layer", f"그림 위의 보이지 않는 글자 층에서 읽은 {_names(hidden_layer)}: 결과와 대조 기준이 같은 숨은 층이라 "
                                       "화면에 보이는 값과 같은지 확인되지 않았습니다." + agreed))
        if self.source.truncated:
            self.reasons.append(reason("truncated", "원본이 커서 앞부분만 대조했습니다." + (f" 결과의 뒤쪽 {self.unread_result_lines:,}줄(행)은 확인하지 않은 범위입니다."
                                                                                 if self.unread_result_lines else ""), unread=self.unread_result_lines))
        if self.unlocated or (self.located is False and self.fmt in ("PDF", "PPTX", "PPTM", "XLSX", "XLSM") and any(u.lines for u in self.source.units)):
            self.reasons.append(reason("unlocated", "결과 줄의 원문 위치가 없는 단위는 문서 전체와 대조해 빠짐·순서를 단위별로 확인하지 못했습니다."))
        if self.hidden_missing:
            self.reasons.append(reason("hidden_excluded", f"원본에서 숨긴 {_names(self.hidden_missing)}는 결과에 없고 대조에서 뺐습니다. 필수 범위인지 업무 기준으로 정하세요.",
                                       blocking=False))
        if self.supplement_hits:
            self.reasons.append(reason("supplement", f"결과 끝 '보충 추출'에서만 찾은 글 {self.supplement_hits}곳: 원래 위치가 아닙니다.", blocking=False))
        if self.fmt == "PDF" and self.parser == "pdf-text":
            self.reasons.append(reason("shared_layer", "결과와 대조 기준이 같은 PDF 글자 층입니다. 글자 전달만 확인했고 표 구조·읽는 순서·화면에 보이는 값은 "
                                       "확인하지 않았습니다."))
        if self.fmt in ("XLSX", "XLSM"):
            self.reasons.append(reason("shared_layer", "파서와 대조 기준이 같은 저장 값입니다. 빠진 시트·행·칸은 찾지만 저장 값 자체가 맞는지는 확인하지 않습니다.",
                                       blocking=False))
        if self.fmt == "MSG":
            self.reasons.append(reason("shared_layer", "파서와 대조 기준이 같은 MSG 속성 스트림입니다. 빠진 헤더·본문 줄·첨부는 찾지만 속성 값 자체가 맞는지는 확인하지 않습니다.",
                                       blocking=False))
        if self.source.unread:
            self.reasons.append(reason("source_unread", "원본에 있지만 대조 기준으로 읽지 못한 부분: " + ", ".join(self.source.unread[:4])
                                       + (f" 외 {len(self.source.unread) - 4}개" if len(self.source.unread) > 4 else "") + ". 사람이 원본을 열어 확인해야 합니다."))
        if not self.contract and self.fmt != "CSV":
            self.reasons.append(reason("no_contract", f"{self.fmt + ' ' if self.fmt else '이 '}형식은 아직 통과 후보 기준(형식 계약)을 검증하지 않았습니다. 기록 모드로 사람이 계속 검수합니다."))
        if self.chart_tally:
            tally = self.chart_tally
            if tally["no_cache"]:
                self.reasons.append(reason("chart_no_cache", f"차트 계열 {tally['no_cache']}개는 표시값(캐시)이 저장되지 않아 셀 값만 확인했습니다(차트 표시값 미확인)."))
            if tally["unresolved"]:
                self.reasons.append(reason("chart_unresolved", f"차트 계열 {tally['unresolved']}개는 참조(여러 영역·외부 통합문서·이름 정의)를 해석하지 못했습니다."))
            if tally["literal"]:
                self.reasons.append(reason("chart_literal", f"차트 계열 {tally['literal']}개는 셀 참조 없이 차트 안에 값을 직접 넣었습니다(원본 셀과 대조할 수 없음)."))
            if self.chart_partial:
                self.reasons.append(reason("chart_partial", "점이 많아 앞부분만 대조한 차트 계열이 있습니다(부분 검증: " + ", ".join(self.chart_partial[:4])
                                           + (f" 외 {len(self.chart_partial) - 4}개" if len(self.chart_partial) > 4 else "") + ")."))
            charts = [u for u in units if u["kind"] == "chart"]
            incomplete = tally["no_cache"] or tally["unresolved"] or tally["literal"] or self.chart_partial
            self.checks.append({"id": "chart_values", "label": "차트 (범주, 값) ↔ 원본 셀", "source_layer": "xlsx_chart_cache", "derived_from": "independent",
                                "state": "done" if not incomplete else "partial" if tally["match"] or tally["conflict"] or tally["partial"] else "unverified",
                                "detail": f"차트 {len(charts)}개 · 계열 일치 {tally['match']} · 충돌 {tally['conflict']} · 부분 검증 {tally['partial']}"
                                          + (f"({', '.join(self.chart_partial[:3])})" if self.chart_partial else "")
                                          + f" · 캐시 없음 {tally['no_cache']} · 해석 못 함 {tally['unresolved']}"})
        units = [u for u in units if u["kind"] != "chart"]
        checked = sum(1 for u in units if u["state"] == "checked")
        excluded = sum(1 for u in units if u["state"] in ("hidden", "empty"))
        unverified = sum(1 for u in units if u["state"] in ("scan", "garbled"))
        label = "제자리 셀 값" if self.fmt in ("CSV", "XLSX", "XLSM") else "본문 글자 보존"
        independent = not (self.fmt == "PDF" and self.parser == "pdf-text") and self.fmt not in ("XLSX", "XLSM", "MSG")
        self.checks.insert(0, {"id": "preserved", "label": label, "method": self.source.method, "source_layer": self.source.layer,
                               "derived_from": "independent" if independent else "same_layer",
                               "units": len(units), "checked": checked, "excluded": excluded, "unverified": unverified,
                               "state": "done" if checked and not unverified else "partial" if checked else "unverified"})
        if self.fmt == "PDF":
            visible = "unverified" if scans or hidden_layer or self.parser == "pdf-text" else "partial"
            if hidden_layer:
                self.checks.append({"id": "hidden_layer", "label": "보이지 않는 글자 층", "state": "unverified", "source_layer": "pdf_hidden_layer",
                                    "derived_from": "same_layer", "detail": f"그림 위 숨은 층 {_names(hidden_layer)} · 같은 그림 OCR과 항목·값·단위 다름 {self.hidden_conflicts} · 같음 {self.hidden_agreed}"})
            self.checks.append({"id": "visible", "label": "화면에 보이는 값", "state": visible,
                                "detail": "보이는 글자를 따로 읽은 근거(픽셀 판독)가 없습니다." if visible == "unverified" else
                                          "레이아웃 모델의 결과를 글자 층과 대조했습니다(글꼴의 글자 대응이 맞다고 가정)."})

    def _unit_order(self, key: str) -> int:
        for index, unit in enumerate(self.source.units):
            if unit.key == key:
                return index
        return len(self.source.units)

    def _furniture(self) -> set[str]:
        # Docling PDF 경로만 쪽 머리말·꼬리말을 결과 본문에서 뺀다(글자 층 파서 pdf-text는 그대로 둔다).
        if self.fmt != "PDF" or self.parser == "pdf-text":
            return set()
        units = [unit for unit in self.source.units if unit.lines]
        if len(units) < 3:
            return set()
        seen: Counter = Counter()
        for unit in units:
            seen.update(self._edge_shapes(unit))
        threshold = max(3, math.ceil(len(units) * 0.5))
        return {shape for shape, count in seen.items() if count >= threshold and shape}

    def _edge_shapes(self, unit: SourceUnit) -> set[str]:
        shapes = [_DIGIT.sub("#", compact(self._source_text(line))) for line in unit.lines]
        shapes = [shape for shape in shapes if shape]
        return set(shapes[:3] + shapes[-3:])

    def _check_text(self, unit: SourceUnit, furniture: set[str]) -> dict:
        stats = {"key": unit.key, "label": unit.label, "page": unit.page, "sheet": unit.sheet, "kind": unit.kind,
                 "note": unit.note, "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0,
                 "numbers_extra": 0, "spots": 0, "state": "checked", "result_lines": []}
        index, located = self._index_for(unit)
        unit_lines = self._regions.get(unit.key, []) if located else []
        if unit_lines:
            stats["result_lines"] = [unit_lines[0], unit_lines[-1]]
        before = len(self.spots)
        if unit.kind == "scan":
            stats["state"] = "scan"
            text_lines = [n for n in unit_lines if compact(self.plain[n])]
            if text_lines:
                sample = next((self.raw[n - 1] for n in text_lines if compact(self.plain[n])), "")
                self.spot(unit, "high", "scan_ocr", f"{unit.label}은 원본에 글자 층이 없습니다(스캔·그림). 결과 글자 {len(text_lines)}줄은 "
                          "OCR 모델이 읽은 것이라 숫자·단위·기호를 원본 그림과 사람이 대조해야 합니다.",
                          line=text_lines[0], line_end=text_lines[-1], result=_clip(sample))
            elif located or self.located:
                self.spot(unit, "high", "scan_empty", f"{unit.label}은 원본 글자 층도 결과 글자도 없습니다. 그림만 있는 쪽인지, "
                          "OCR이 꺼져 있거나 놓친 글자가 있는지 원본을 보고 확인하세요.")
            else:
                self.spot(unit, "high", "scan_ocr", f"{unit.label}은 원본에 글자 층이 없습니다(스캔·그림). 결과에서 이 쪽의 줄을 "
                          "구분할 수 없으니 원본 그림과 결과를 사람이 대조하세요.")
            stats["spots"] = len(self.spots) - before
            return stats
        if unit.kind == "garbled":
            stats["state"] = "garbled"
            self.spot(unit, "high", "source_garbled", f"{unit.label}의 원본 글자 층이 깨져 있어(글꼴의 유니코드 대응 없음) 자동 대조를 "
                      "할 수 없습니다. 결과 글자가 원본 화면과 같은지 사람이 확인하세요.",
                      line=unit_lines[0] if unit_lines else None, line_end=unit_lines[-1] if unit_lines else None)
            stats["spots"] = len(self.spots) - before
            return stats
        lines = []
        edges = {id(line) for line in unit.lines[:3] + unit.lines[-3:]}
        for line in unit.lines:
            plain = self._source_text(line)
            c = compact(plain)
            if not c or line.furniture or (id(line) in edges and _DIGIT.sub("#", c) in furniture):
                continue
            lines.append((line, plain, c))
        if not lines:
            stats["state"] = "empty" if unit.kind in ("text", "empty") else unit.kind
            if unit.kind == "hidden":
                stats["state"] = "hidden"
            stats["coverage"] = None
            return stats
        source_compact = "".join(c for _, _, c in lines)
        self._unit_counts = Counter(t.norm for _, plain, _ in lines for t in _tokens(plain))
        total = sum(len(c) for _, _, c in lines)
        matched = 0
        cursor, anchor = 0, None
        flagged: dict[int, dict] = {}   # 원본 줄 번호(lines 안의 순서) → 의심 지점
        best_for: dict[int, int | None] = {}
        line_spots = 0
        needed: dict[str, int] = {}
        reported: Counter = Counter()
        pending: list[int] = []
        verbatim: set[int] = set()
        for position, (line, plain, c) in enumerate(lines):
            found = index.text.find(c, cursor)
            if 0 <= found <= cursor + max(200, 2 * len(c)):
                matched += len(c)
                verbatim.add(position)
                self._cover(index, found, found + len(c))
                cursor = found + len(c)
                anchor = index.line_at(found)
                best_for[position] = anchor
                continue
            anywhere = found if found >= 0 else index.text.find(c)
            if anywhere >= 0:
                if len(c) >= 4 and c not in needed:
                    needed[c] = source_compact.count(c) - index.text.count(c)
                deficit = needed.get(c, 0)
                if deficit <= 0 or reported[c] >= deficit:
                    matched += len(c)
                    verbatim.add(position)
                    self._claim(index, c, anywhere)
                    cursor = max(cursor, anywhere + len(c)) if found >= 0 else cursor
                    anchor = index.line_at(anywhere) if found >= 0 else anchor
                    best_for[position] = index.line_at(anywhere)
                    continue
                reported[c] += 1
                severity = "high" if _sensitive(plain) else "medium"
                entry = self.spot_entry(unit, severity, "missing",
                                        f"원본 {line.ref}의 글이 원본에는 {source_compact.count(c)}번, 결과에는 {index.text.count(c)}번 나옵니다(같은 글 하나가 빠짐).",
                                        line.ref, anchor, plain, plain.strip(), self.result_text(anchor), "", "before")
                best_for[position] = anchor
                self.spots.append(entry)
                flagged[position] = entry
                line_spots += 1
                continue
            if len(c) >= 4 and c in self.supplement_text:
                matched += len(c)
                self.supplement_hits += 1
                continue
            pending.append(position)
        # 그대로 찾은 줄이 모두 결과에 자리를 잡은 뒤에 남은 줄을 맞춘다: 빠진 줄을 아직 짝이 정해지지 않은 다른 줄과 짝짓지 않게.
        for position in pending:
            line, plain, c = lines[position]
            anchor = next((best_for[p] for p in range(position - 1, -1, -1) if best_for.get(p) is not None), None)
            result = self._diff_row(unit, index, line, plain, c, anchor) if line.columns else None
            if result is None:
                result = self._diff_line(unit, index, line, plain, c, source_compact, anchor)
            self._cover_tokens(result["equal"])
            best_for[position] = result["best"]
            matched += max(0, len(c) - result["missing"])
            if result["spot"] is not None:
                self.spots.append(result["spot"])
                flagged[position] = result["spot"]
                if result["spot"]["line"]:
                    self._result_spots.add(("number", result["spot"]["line"]))
                    self._line_spot.setdefault(result["spot"]["line"], result["spot"])
                line_spots += 1
        stats["source_chars"], stats["matched_chars"] = total, matched
        stats["coverage"] = round(matched / total, 4) if total else None
        if unit.kind == "hidden" and total and self._hidden_share(lines, verbatim) < 0.5:
            self._drop(flagged.values())
            self.hidden_missing.append(unit.label)
            stats["state"] = "hidden"
            stats["spots"] = len(self.spots) - before
            return stats
        collapsed = total >= 40 and matched / total < 0.4
        if collapsed:
            self._drop(flagged.values())
            flagged.clear()
            sample_line, sample_plain, _ = lines[0]
            self.spot(unit, "high", "unit_missing",
                      f"{unit.label} 원본 글자의 {100 - round(matched * 100 / total)}%가 결과에서 보이지 않습니다"
                      f"(원본 {total:,}자 · 결과에서 찾은 {matched:,}자). 쪽 전체가 빠졌거나 순서·글자가 크게 다를 수 있습니다.",
                      ref=sample_line.ref, line=unit_lines[0] if unit_lines else None, line_end=unit_lines[-1] if unit_lines else None,
                      source=_clip(sample_plain))
        read_until = None
        if self.source.truncated:
            # 원본을 상한까지만 읽었다: 마지막으로 맞춘 결과 줄 뒤는 대조하지 않은 범위다(차이로 세지도, 해결로 세지도 않는다).
            read_until = max((n for n in best_for.values() if n is not None), default=0)
            self.unread_result_lines = max(self.unread_result_lines, sum(1 for n in index.numbers if n > read_until and compact(self.plain[n])))
        if not collapsed:
            self._reverse_lines.update(n for n in index.numbers if read_until is None or n <= read_until)
        source_numbers = Counter(n for _, plain, _ in lines for n in numbers(plain))
        result_numbers = Counter(n for line_no in index.numbers for n in numbers(self.plain[line_no]))
        missing_numbers = source_numbers - result_numbers
        stats["numbers_missing"] = sum(missing_numbers.values())
        spotted_lines = {entry["line"] for entry in self.spots if entry["unit"] == unit.key}
        extra = 0
        for line_no in index.numbers if not collapsed else ():
            if line_no in self._supplement or ("number", line_no) in self._result_spots:
                continue
            if read_until is not None and line_no > read_until:
                continue
            raw = self.raw[line_no - 1]
            if PICTURE_LABEL in raw or SUPPLEMENT_OCR in raw or DESCRIPTION_MARK in raw:
                continue
            marker = _LIST_MARKER.match(fold(self.plain[line_no]))
            ordinal = set(numbers(marker.group("marker"))) if marker else set()
            for value in dict.fromkeys(numbers(self.plain[line_no])):
                if value in ordinal:
                    continue
                if value in source_numbers or value in self.source_numbers or (len(value) < 2 and "." not in value):
                    continue
                extra += 1
                if line_no not in spotted_lines:
                    spotted_lines.add(line_no)
                    self._result_spots.add(("number", line_no))
                    self.spot(unit, "medium", "extra_number", f"결과의 숫자 '{value}'가 원본 {unit.label}에 없습니다(OCR 오인·글자 붙음·다른 쪽 내용일 수 있음).",
                              line=line_no, result=self.result_text(line_no, value), result_hit=value)
        stats["numbers_extra"] = extra
        lost = specials("".join(plain for _, plain, _ in lines)) - specials("".join(self.plain[n] for n in index.numbers))
        for ch, count in lost.items() if not collapsed else ():
            position = next((p for p, (_, plain, _) in enumerate(lines) if ch in fold(plain)), None)
            if position is None:
                continue
            line, plain, _ = lines[position]
            if position in flagged:
                entry = flagged[position]
                entry["severity"] = "high"
                entry["message"] += f" 기호 '{ch}' {count}건이 이 단위 결과에 없습니다."
                continue
            best = best_for.get(position)
            self.spot(unit, "high", "symbol", f"기호 '{ch}'가 원본 {unit.label}에 {count}건 더 있습니다(결과에서 빠지거나 다른 글자로 바뀜).",
                      ref=line.ref, line=best, source=_clip(plain, fold(plain).find(ch)), source_hit=ch,
                      result=self.result_text(best))
        broken = 0
        for line_no in index.numbers:
            if ("garbled", line_no) in self._result_spots:
                continue
            if _GARBLED.search(self.raw[line_no - 1]):
                self._result_spots.add(("garbled", line_no))
                found = _GARBLED.search(self.raw[line_no - 1]).group(0)
                existing = self._line_spot.get(line_no)
                if existing is not None and id(existing) not in self._dropped:
                    existing["severity"] = "high"
                    existing["message"] += f" 결과에 깨진 글자(U+{ord(found):04X})가 있습니다."
                    continue
                broken += 1
                self.spot(unit, "high", "garbled", f"결과에 깨진 글자(U+{ord(found):04X})가 있습니다. 원본의 해당 글자를 확인하세요.",
                          line=line_no, result=self.result_text(line_no, found), result_hit=found)
        self._hidden_layer(unit, unit_lines or index.numbers)
        stats["hidden_regions"] = len(unit.regions)
        stats["spots"] = len(self.spots) - before
        return stats

    def _hidden_layer(self, unit: SourceUnit, lines: list[int]) -> None:
        if not unit.regions:
            return
        self.hidden_pages.append(unit.label)
        blocks: list[str] = []          # 결과 줄의 '[그림 속 글자]' 묶음
        current: list[str] | None = None
        for n in lines:
            raw = self.raw[n - 1]
            if PICTURE_LABEL in raw:
                current = []
                blocks.append("")
                continue
            if current is not None and not raw.strip():
                current = None
            elif current is not None:
                blocks[-1] = (blocks[-1] + "\n" + self.plain[n]).strip()
        by_box = ((self.evidence.get("picture_ocr") or {}).get(str(unit.page)) or []) if self.evidence.get("kind") == "pdf" else []
        for region in unit.regions:
            text = region.get("text") or ""
            hidden = numbers(text)
            if not hidden and (region.get("chars") or 0) < 4:
                continue
            target = next((n for n in lines if hidden and PICTURE_LABEL not in self.raw[n - 1]
                           and any(value in numbers(self.plain[n]) for value in hidden)), lines[0] if lines else None)
            ocr_text, pairing = _same_picture(region, by_box, blocks, len(unit.regions))
            verdict, details = measure_match(text, ocr_text) if ocr_text is not None else ("unpaired", [])
            hit = hidden[0] if hidden else _clip(text, 0, 40)
            if verdict == "agree":
                self.hidden_agreed += 1
                continue
            if verdict == "conflict":
                self.hidden_conflicts += 1
                first = details[0]
                described = "; ".join(f"항목 {d['label'] or '(이름 없음)'} — 숨은 층 {d['hidden']}, 그림 OCR {d['ocr']}" for d in details[:6])
                entry = self.spot(unit, "high", "hidden_conflict",
                                  f"{unit.label} 그림: 보이지 않는 글자 층과 같은 그림의 OCR이 항목·값·단위에서 다릅니다({described}). "
                                  "원본 그림에서 실제로 보이는 값을 확인하세요.",
                                  ref=f"{unit.label} 그림", line=target, source=_clip(text), source_hit=first["hidden_value"],
                                  result=self.result_text(target, first["hidden_value"]), result_hit=first["ocr_value"])
                entry["conflicts"] = details[:20]
            else:
                why = {"unpaired": "같은 그림의 OCR 결과가 없어" if pairing == "none" else "이 묶음이 어느 그림 OCR과 짝인지 정할 수 없어",
                       "unaligned": "같은 그림의 OCR과 항목·값·단위의 대응을 정할 수 없어",
                       "no_values": "값을 찾지 못해"}.get(verdict, "")
                entry = self.spot(unit, "high" if hidden else "medium", "hidden_layer",
                                  f"{unit.label} 그림 위의 보이지 않는 글자 층에서 읽은 '{_clip(text, 0, 60)}'"
                                  + (f"의 값 {', '.join(hidden[:6])}" if hidden else "")
                                  + f"은(는) 화면에 보이는 값으로 확인되지 않았습니다({why} 파서와 대조가 같은 숨은 층만 읽음). 원본 그림과 대조하세요.",
                                  ref=f"{unit.label} 그림", line=target, source=_clip(text), source_hit=hit,
                                  result=self.result_text(target, hit if hidden else ""), result_hit=hit if hidden else "")
                if ocr_text:
                    entry["ocr_text"] = _clip(ocr_text, 0, 200)
            entry["source_layer"] = "pdf_hidden_layer"
            entry["bbox"] = region.get("bbox")

    def _diff_line(self, unit, index: _Index, line, plain: str, c: str, source_compact: str, anchor: int | None) -> dict:
        tokens = _tokens(plain)
        outcome = {"best": None, "missing": len(c), "spot": None, "equal": []}
        if not tokens:
            return outcome
        scores: Counter = Counter()
        anchor_at = index.position.get(anchor) if anchor is not None else None
        full: dict[int, bool] = {}
        for norm in {token.norm for token in tokens}:
            owners = index.tokens.get(norm)
            if owners and len(owners) <= 400:
                weight = 1.0 / len(owners)
                for n in owners:
                    if n in self._supplement:  # 보충 추출은 따로 본다(원래 자리가 아니다)
                        continue
                    if n not in full:  # 다른 원본 줄로 이미 모두 설명된 결과 줄은 이 줄의 짝이 아니다
                        cov = self._covered.get(n)
                        full[n] = bool(cov) and all(cov)
                    if not full[n]:
                        scores[n] += weight
        if anchor_at is not None:
            for n in list(scores):
                if abs(index.position[n] - anchor_at) <= 3:
                    scores[n] *= 1.5
        if not scores:
            hit = plain.strip()
            severity = "high" if _sensitive(hit) or any(_verdict(t.norm) for t in tokens) else "medium" if len(c) >= 6 else "low"
            outcome["spot"] = self.spot_entry(unit, severity, "missing", f"원본 {line.ref}의 글이 결과에 없습니다.", line.ref,
                                              anchor, plain, hit, self.result_text(anchor), "", "before")
            return outcome
        best = max(scores, key=lambda n: (scores[n], -n))
        outcome["best"] = best
        at = index.position[best]
        source_norms = [t.norm for t in tokens]

        def align(numbers_: list[int]):
            found = [(token, n) for n in numbers_ for token in _tokens(self.plain[n])]
            ops = SequenceMatcher(None, source_norms, [t.norm for t, _ in found], autojunk=False).get_opcodes()
            return found, ops, sum(i2 - i1 for tag, i1, i2, _, _ in ops if tag == "equal")

        # 가장 닮은 결과 줄 하나와 먼저 맞춘다. 원본 한 줄이 결과 여러 줄에 걸친 경우에만 앞뒤 줄을 붙인다
        # (앞뒤 줄의 같은 낱말에 맞춰져 바뀐 글을 놓치지 않게: '±1.0 °C' → '°F'가 다음 행의 '°C'와 맞는 경우).
        result_tokens, opcodes, aligned = align([best])
        if aligned < len(tokens):
            window = index.numbers[max(0, at - 1): at + 2]
            if len(window) > 1:
                wide = align(window)
                if wide[2] >= aligned + 2 or (aligned < 0.6 * len(tokens) and wide[2] > aligned):
                    result_tokens, opcodes, aligned = wide
        outcome["equal"] = [result_tokens[j] for tag, _, _, j1, j2 in opcodes if tag == "equal" for j in range(j1, j2)]
        trusted = len(tokens) >= 3 and aligned / len(tokens) >= 0.6
        segments = []
        folded = fold(plain)
        for tag, i1, i2, j1, j2 in opcodes:
            if tag in ("equal", "insert"):
                continue
            original = folded[tokens[i1].start:tokens[i2 - 1].end]
            seg = compact(original)
            if not seg:
                continue
            single = i2 - i1 == 1
            short = len(seg) <= 3
            whole = index is self.whole  # 위치 없는 결과: 결과 전체와 원본 전체를 센다(단위끼리 세면 다른 단위의 같은 글로 넘어간다)
            if single:  # 낱말 하나는 낱말로 센다('적합'은 '부적합' 안에서 세지 않는다)
                norm = tokens[i1].norm
                elsewhere = self._token_count(norm, "result") >= self._token_count(norm, "source")
                expected = self._token_count(norm, "source") if whole else self._unit_counts[norm]
                in_unit = not (short and trusted) and index.counts[norm] >= expected and (len(seg) > 1 or not seg.isdigit())
            else:
                elsewhere = self.whole.text.count(seg) >= self.source_all.count(seg)
                in_unit = not (short and trusted) and index.text.count(seg) >= (self.source_all if whole else source_compact).count(seg) \
                    and (len(seg) > 1 or not seg.isdigit())
            if in_unit:
                self._claim_elsewhere(index, tokens[i1].norm if single else seg, single)
                continue  # 같은 단위의 다른 곳에 있다(줄바꿈·표 칸·순서 차이)
            if len(seg) >= 4 and seg in self.supplement_text:
                self.supplement_hits += 1
                continue
            moved = index is not self.whole and elsewhere
            if moved:
                self._claim_elsewhere(self.whole, tokens[i1].norm if single else seg, single)
            produced = ""
            produced_line = result_tokens[j1][1] if j1 < len(result_tokens) else (result_tokens[-1][1] if result_tokens else best)
            produced_tokens = [t for t, _ in result_tokens[j1:j2]] if tag == "replace" else []
            if tag == "replace" and j2 > j1:
                first, last = result_tokens[j1], result_tokens[j2 - 1]
                if first[1] == last[1]:
                    produced = fold(self.plain[first[1]])[first[0].start:last[0].end]
                else:
                    produced = fold(self.plain[first[1]])[first[0].start:]
            critical = _critical(tokens, i1, i2) or _critical([t for t, _ in result_tokens], j1, j2) if tag == "replace" else _critical(tokens, i1, i2)
            segments.append({"tag": tag, "original": original, "seg": seg, "moved": moved, "produced": produced, "line": produced_line,
                             "critical": critical, "produced_tokens": produced_tokens})
        if not segments:
            outcome["missing"] = 0
            return outcome
        if len(tokens) >= 3 and aligned / len(tokens) < 0.34:
            for entry in segments:
                entry["tag"], entry["produced"] = "delete", ""
                entry["line"] = anchor if anchor is not None else entry["line"]
            outcome["best"] = anchor
            outcome["equal"] = []
        real = [s for s in segments if not s["moved"]]
        if real and len(tokens) >= 3 and aligned / len(tokens) < 0.34 and sum(len(s["seg"]) for s in real) >= 0.5 * len(c):
            real = segments = [{"tag": "delete", "original": plain.strip(), "seg": c, "moved": False, "produced": "",
                                "line": anchor if anchor is not None else real[0]["line"], "critical": _critical(tokens, 0, len(tokens))}]
        outcome["missing"] = sum(len(s["seg"]) for s in real)
        shown = (real or segments)[:3]
        hit = " … ".join(s["original"] for s in shown)
        produced = " … ".join(s["produced"] for s in shown if s["produced"])
        target_line = shown[0]["line"]
        if not real:
            kind, severity = "moved", "low"
            message = f"원본 {line.ref}의 '{_clip(hit, 0, 60)}'이(가) 이 단위가 아닌 다른 곳에서만 보입니다(순서·위치 확인)."
        else:
            changed = any(s["tag"] == "replace" and s["produced"] for s in real)
            kind = "changed" if changed else "missing"
            sensitive = any(_sensitive(s["original"]) or s["critical"] for s in real)
            size = sum(len(s["seg"]) for s in real)
            severity = "high" if sensitive else "medium" if size >= 6 else "low"
            if changed:
                message = f"원본 '{_clip(hit, 0, 60)}'이(가) 결과에서 '{_clip(produced, 0, 60)}'(으)로 다릅니다."
                self._changed_lines.update(s["line"] for s in real if s["produced"] and s["line"])
            elif hit == plain.strip():
                message = f"원본 {line.ref}의 글이 결과에 없습니다(있어야 할 자리: 결과 줄 {target_line} 근처)." if target_line else f"원본 {line.ref}의 글이 결과에 없습니다."
            else:
                message = f"원본 '{_clip(hit, 0, 60)}'이(가) 결과에 없습니다."
        outcome["spot"] = self.spot_entry(unit, severity, kind, message, line.ref, target_line, plain, hit,
                                          self.result_text(target_line, shown[0]["produced"]), produced,
                                          "before" if hit == plain.strip() and not produced else "same")
        return outcome

    def spot_entry(self, unit, severity, kind, message, ref, line, source, source_hit, result, result_hit, result_role="same") -> dict:
        """result_role: 결과 문맥이 그 줄 자체(same)인지, 빠진 글이 있어야 할 자리의 앞 줄(before)인지."""
        center = fold(source).find(source_hit.split(" … ")[0]) if source_hit else 0
        return {"severity": severity, "kind": kind, "message": message, "unit": unit.key, "label": unit.label,
                "page": unit.page, "sheet": unit.sheet, "cell": None, "ref": ref, "line": line, "line_end": line,
                "source": _clip(source, max(center, 0)), "source_hit": source_hit, "result": result, "result_hit": result_hit,
                "result_role": result_role}

    def _row_cells(self, n: int) -> list[str]:
        row = self._table_rows.get(n)
        if row is None:
            raw = self.raw[n - 1]
            row = self._table_rows[n] = (value_key(raw.replace("\\|", "")), _cells(raw))
        return row[1]

    def _diff_row(self, unit: SourceUnit, index: _Index, line, plain: str, c: str, anchor: int | None) -> dict | None:
        """원본 표 행을 결과 표 행과 칸 단위로 맞춘다(칸 순서 바뀜·칸 값 바뀜·빠진 칸·덧붙은 칸). 맞는 결과 행이 없으면 None."""
        wanted = [cell for cell in (value_key(column) for column in line.columns) if cell]
        if len(wanted) < 2:
            return None
        scores: Counter = Counter()
        for norm in {token.norm for token in _tokens(plain)}:
            owners = index.tokens.get(norm)
            if owners and len(owners) <= 400:
                for n in owners:
                    scores[n] += 1.0 / len(owners)
        near = index.position.get(anchor) if anchor is not None else None
        best, best_hits = None, 0.0
        need = Counter(wanted)
        for n, _ in scores.most_common(12):
            if n in self._supplement or not self.raw[n - 1].lstrip().startswith("|") or _SEPARATOR.match(self.raw[n - 1]):
                continue
            got = Counter(cell for cell in self._row_cells(n) if cell)
            hits = sum((need & got).values())
            close = near is not None and abs(index.position[n] - near) <= 2
            if hits < max(2, 0.5 * len(wanted)) or (not close and hits < len(wanted) - 2):
                continue  # 다른 행: 빠진 행을 닮은 다른 행에 붙이지 않는다
            if self._covered.get(n) and all(self._covered[n]):
                continue  # 이미 다른 원본 행과 맞춘 결과 행
            hits += 0.5 if close else 0
            if hits > best_hits:
                best, best_hits = n, hits
        if best is None:
            return None
        got_cells = [cell for cell in self._row_cells(best) if cell]
        outcome = {"best": best, "missing": 0, "spot": None, "equal": []}
        if got_cells == wanted:
            self._cover(index, index.start[best], index.start[best] + len(compact(self.plain[best])))
            return outcome
        problems: list[tuple[str, str, str]] = []  # (종류, 원본 칸, 결과 칸)
        if Counter(got_cells) == need:
            moved = [(a, b) for a, b in zip(wanted, got_cells) if a != b]
            problems.append(("swapped", " · ".join(a for a, _ in moved[:4]), " · ".join(b for _, b in moved[:4])))
        else:
            ops = SequenceMatcher(None, wanted, got_cells, autojunk=False).get_opcodes()
            deleted = [cell for tag, i1, i2, _, _ in ops if tag == "delete" for cell in wanted[i1:i2]]
            inserted = [cell for tag, _, _, j1, j2 in ops if tag == "insert" for cell in got_cells[j1:j2]]
            for tag, i1, i2, j1, j2 in ops:
                if tag == "equal":
                    continue
                left, right = wanted[i1:i2], got_cells[j1:j2]
                if tag == "replace" and "".join(left) == "".join(right):
                    continue  # 칸이 합쳐지거나 나뉨(글은 같음)
                if tag == "replace":
                    for k in range(max(len(left), len(right))):
                        a = left[k] if k < len(left) else ""
                        b = right[k] if k < len(right) else ""
                        problems.append(("changed" if a and b else "missing" if a else "added", a, b))
                elif tag == "delete":
                    problems.extend(("swapped" if cell in inserted else "missing", cell, "") for cell in left)
                else:
                    problems.extend(("added", "", cell) for cell in right if cell not in deleted)
        if not problems:
            self._cover(index, index.start[best], index.start[best] + len(compact(self.plain[best])))
            return outcome
        self._changed_lines.add(best)
        missing_chars = sum(len(a) for kind, a, _ in problems if kind in ("changed", "missing"))
        outcome["missing"] = missing_chars
        critical = any(_sensitive(a + b) or any(_verdict(t.norm) for t in _tokens(a + " " + b)) for _, a, b in problems)
        kinds = {kind for kind, _, _ in problems}
        names = {"changed": "값이 다른 칸", "missing": "빠진 칸", "added": "원본에 없는 칸", "swapped": "자리가 바뀐 칸"}
        described = "; ".join(
            f"{names[kind]} " + (f"'{_clip(a, 0, 30)}' → '{_clip(b, 0, 30)}'" if a and b else f"'{_clip(a or b, 0, 30)}'")
            for kind, a, b in problems[:4]) + (f" 외 {len(problems) - 4}곳" if len(problems) > 4 else "")
        kind = "changed" if "changed" in kinds else "cell_swapped" if kinds == {"swapped"} else "missing" if "missing" in kinds else "added"
        first = problems[0]
        outcome["spot"] = self.spot_entry(unit, "high" if critical else "medium", kind,
                                          f"원본 {line.ref}의 표 행이 결과 행과 칸 단위로 다릅니다: {described}.",
                                          line.ref, best, plain, first[1], self.result_text(best, first[2]), first[2])
        return outcome

    def _reverse_check(self) -> None:
        """결과 줄에서 원본 글로 설명되지 않는 조각(결과에만 있는 글)을 찾는다. 원본 → 결과 대조는 결과에 글이 덧붙은 경우
        ('적합' → '부적합', 칸 값 뒤 숫자)를 원본 글이 결과 안에 있으므로 통과시킨다."""
        if self.fmt in ("XLSX", "XLSM", "CSV") or not self._reverse_lines:
            return
        busy = {entry["line"] for entry in self.spots if entry["kind"] in ("extra_number", "garbled", "changed", "cell_swapped", "image_ocr")}
        ocr_block = self._ocr_block_lines()
        for n in sorted(self._reverse_lines):
            if n in self._supplement or n in self._changed_lines or n in busy or n in ocr_block:
                continue
            raw = self.raw[n - 1]
            if PICTURE_LABEL in raw or SUPPLEMENT_OCR in raw or DESCRIPTION_MARK in raw:
                continue
            if self.fmt in ("EML", "MSG") and _MAIL_STRUCTURE.match(raw):
                continue
            plain = self.plain[n]
            cov = self._coverage(n)
            if not cov or all(cov):
                continue
            mapping = _compact_map(plain)
            folded = fold(plain)
            for match in _CONSOLE_LABEL.finditer(folded.strip()):
                offset = len(folded) - len(folded.lstrip())
                a, b = mapping[match.start() + offset], mapping[match.end() + offset]
                cov[a:b] = b"\x01" * (b - a)
            marker = _LIST_MARKER.match(folded)
            if marker:
                a, b = mapping[marker.start("marker")], mapping[marker.end("marker")]
                cov[a:b] = b"\x01" * (b - a)
            tokens = _tokens(plain)
            fragments: list[tuple[list[int], bool]] = []
            for i, token in enumerate(tokens):
                a, b = mapping[token.start], mapping[token.end]
                if a == b or all(cov[a:b]):
                    continue
                attached = any(cov[a:b])
                if fragments and fragments[-1][0][-1] == i - 1:
                    fragments[-1][0].append(i)
                    fragments[-1] = (fragments[-1][0], fragments[-1][1] or attached)
                else:
                    fragments.append(([i], attached))
            found = []
            for members, attached in fragments:
                norms = [tokens[i].norm for i in members]
                text = folded[tokens[members[0]].start:tokens[members[-1]].end]
                symbols = any(ch in _MEANINGFUL or is_special(ch) for ch in text)
                if not attached:
                    numbers_ = [x for x in norms if _numeric(x)]
                    letters = sum(len(x) for x in norms if x[:1].isalpha())
                    verdict = any(_verdict(x) for x in norms)
                    hangul = sum(1 for x in norms for ch in x if "가" <= ch <= "힣")
                    wordy = hangul >= 2 or letters - hangul >= 3  # 한국어 낱말은 두 글자로도 뜻이 있다
                    if numbers_ and all(len(x) < 2 for x in numbers_) and not wordy and not verdict and not symbols:
                        continue  # 한 자리 번호(목록·쪽 번호)
                    if not numbers_ and not wordy and not verdict and not symbols:
                        continue  # 문장 부호·한 글자 조사
                critical = _critical(tokens, members[0], members[-1] + 1) or (attached and any(
                    _verdict(tokens[i].norm) or _numeric(tokens[i].norm) for i in members))
                found.append((text, attached, critical))
            if not found:
                continue
            shown = found[:3]
            parts = []
            for text, attached, _ in shown:
                parts.append(f"'{_clip(text, 0, 40)}'" + ("(원본 글에 덧붙음)" if attached else ""))
            unit = self._unit_of_line(n)
            self.spot(unit, "high" if any(critical for _, _, critical in found) else "medium", "added",
                      f"결과의 {', '.join(parts)}{' 외 ' + str(len(found) - 3) + '곳' if len(found) > 3 else ''}은(는) 원본 글로 설명되지 않습니다"
                      "(원본에 없거나 원본보다 많이 나옴, 원본 글에 다른 글이 붙음).",
                      line=n, result=self.result_text(n, shown[0][0]), result_hit=shown[0][0])

    def _unit_of_line(self, n: int) -> SourceUnit:
        if self._line_owner is None:
            self._line_owner = {}
            for key, lines in self._regions.items():
                for line in lines:
                    self._line_owner.setdefault(line, key)
        owner = self._line_owner.get(n)
        if owner:
            unit = self.source.unit(owner)
            if unit is not None:
                return unit
        return next((u for u in self.source.units if u.kind not in ("chart", "alternative") and u.lines), None) or SourceUnit(key="result", label="결과")

    def _ocr_block_lines(self) -> set[int]:
        """'[그림 속 글자]' 표시 아래 빈 줄까지(OCR 모델이 읽은 글)."""
        lines, inside = set(), False
        for n, raw in enumerate(self.raw, start=1):
            if PICTURE_LABEL in raw:
                inside = True
                lines.add(n)
            elif inside and not raw.strip():
                inside = False
            elif inside:
                lines.add(n)
        return lines

    def _image_unread(self) -> None:
        """OCR을 적용하지 않은 그림: 그림 속 글자·표는 결과에도 원본 글자 층에도 없어 기계 대조로는 드러나지 않는다."""
        if any(PICTURE_LABEL in raw or SUPPLEMENT_OCR in raw for raw in self.raw):
            return  # 그림 OCR을 적용한 결과: 읽은 글은 image_ocr 지점으로 사람이 본다
        places: list[tuple[SourceUnit, int | None, str]] = []
        for n, raw in enumerate(self.raw, start=1):
            if IMAGE_MARK in raw and n not in self._supplement:
                following = [self.plain[k].strip() for k in range(n + 1, min(n + 7, len(self.raw) + 1)) if self.plain[k].strip()][:2]
                if any(_CHART_KIND.match(line) for line in following):
                    continue  # 차트 그림: 숫자는 차트 데이터 표로 냈고 원본 차트와 대조한다
                places.append((self._unit_of_line(n), n, "이 그림"))
        picture_ocr = self.evidence.get("picture_ocr") or {} if self.evidence.get("kind") == "pdf" else {}
        for unit in self.source.units:
            if unit.pictures and unit.kind == "text" and str(unit.page) not in picture_ocr and not any(
                    p[0].key == unit.key for p in places):
                lines = self._regions.get(unit.key) or []
                places.append((unit, lines[0] if lines else None, f"{unit.label}의 큰 그림 {unit.pictures}개"))
            if unit.key == "attachments":  # 메일 본문 그림: 텍스트 본문을 냈어도 메일 프로그램은 HTML과 그 그림을 보여 준다
                for line in unit.lines:
                    if line.ref.startswith("본문 그림") and line.columns:
                        row = f"| {line.columns[0]} |"
                        n = next((k for k, raw in enumerate(self.raw, start=1) if raw.lstrip().startswith(row)), None)
                        places.append((unit, n, f"메일 본문 그림(위치 {line.columns[0]})"))
        for unit, n, where in places[:MAX_IMAGE_SPOTS]:
            self.spot(unit, "medium", "image_unread",
                      f"{where} 속 글자는 읽지 않았습니다(그림 OCR 미적용). 원본 글자 층에도 없어 자동 대조로는 확인할 수 없습니다. "
                      "그림에 글자·숫자·표가 있으면 원본을 보고 확인하세요.", line=n, result=self.result_text(n) if n else "")
        if len(places) > MAX_IMAGE_SPOTS:
            self.notes.append(f"그림 OCR을 적용하지 않은 그림 {len(places):,}개 중 앞 {MAX_IMAGE_SPOTS}개만 의심점으로 남겼습니다.")

    def _check_alternative(self, unit: SourceUnit) -> dict:
        """메일의 표시하지 않은 HTML 본문에만 있는 글: 결과(텍스트 본문)에 없으면 사람이 HTML 본문을 봐야 한다."""
        stats = {"key": unit.key, "label": unit.label, "page": None, "sheet": None, "kind": unit.kind, "note": unit.note,
                 "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0, "numbers_extra": 0, "spots": 0,
                 "state": "checked", "result_lines": []}
        missing = [line for line in unit.lines if compact(line.text) not in self.whole.text]
        total = sum(len(compact(line.text)) for line in unit.lines)
        stats.update(source_chars=total, matched_chars=total - sum(len(compact(line.text)) for line in missing))
        stats["coverage"] = round(stats["matched_chars"] / total, 4) if total else None
        if missing:
            sample = " / ".join(_clip(line.text, 0, 40) for line in missing[:4])
            self.spot(unit, "high" if any(_sensitive(line.text) for line in missing) else "medium", "alternative_only",
                      f"메일의 HTML 본문에만 있는 글 {len(missing)}줄이 결과에 없습니다(결과는 같은 메일의 텍스트 본문을 냈고, 메일 프로그램은 "
                      f"보통 HTML 본문을 보여 줍니다): {sample}" + (" …" if len(missing) > 4 else ""),
                      ref=missing[0].ref, source=_clip(missing[0].text), source_hit=missing[0].text.strip())
            stats["spots"] = 1
        return stats

    def _hidden_share(self, lines: list[tuple], verbatim: set[int]) -> float:
        """숨긴 단위가 결과에 들어갔는지: 보이는 단위에 없는 줄 중 결과에 그대로 있는 비율. 초안 슬라이드처럼 보이는 쪽과 거의 같은
        숨긴 단위는 같은 줄이 보이는 쪽 결과로 찾아지고 다른 줄이 '바뀜'으로 맞춰지므로 그 줄들로 넣었는지 판단하지 않는다."""
        if self._shown_compact is None:
            self._shown_compact = "\n".join(compact(line.text) for u in self.source.units if u.kind != "hidden" for line in u.lines)
        distinct = [(position, c) for position, (_, _, c) in enumerate(lines) if c not in self._shown_compact]
        total = sum(len(c) for _, c in distinct)
        return sum(len(c) for position, c in distinct if position in verbatim) / total if total else 0.0

    def _check_cells(self, unit: SourceUnit) -> dict:
        stats = {"key": unit.key, "label": unit.label, "page": unit.page, "sheet": unit.sheet, "kind": unit.kind,
                 "note": unit.note, "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0,
                 "numbers_extra": 0, "spots": 0, "state": "checked", "result_lines": []}
        if not unit.lines:
            stats["state"] = "hidden" if unit.kind == "hidden" else "empty"
            return stats
        index, located = self._index_for(unit)
        unit_lines = self._regions.get(unit.key, []) if located else []
        if unit_lines:
            stats["result_lines"] = [unit_lines[0], unit_lines[-1]]
        table_lines = [n for n in index.numbers if self.raw[n - 1].lstrip().startswith("|") and not _SEPARATOR.match(self.raw[n - 1])]
        by_order = self.fmt == "CSV"
        before = len(self.spots)
        total = matched = row_spots = 0
        last_line = None
        mapped_targets: set[int] = set()
        grid = {(line.row, _column_index(cell["cell"])): [value_key(t) for t in (cell["value"], *cell.get("alts", [])) if compact(t)]
                for line in unit.lines for cell in (line.cells or []) if line.row} if unit.sheet else {}
        for line in unit.lines:
            cells = line.cells or []
            options = [[value_key(text) for text in (cell["value"], *cell.get("alts", [])) if compact(text)] for cell in cells]
            size = sum(len(compact(cell["value"])) for cell in cells)
            total += size
            target, start_column, span = None, 1, 0
            if unit.sheet and self._rows.get((unit.sheet, line.row)):
                target, start_column, span = self._rows[(unit.sheet, line.row)][0]
            elif by_order and line.row and line.row <= len(table_lines):
                target = table_lines[line.row - 1]
            elif not unit.sheet or not located:
                target = self._best_row(table_lines, options)
            if target is None:
                target = self._best_row(table_lines, options)
            result_cells = _cells(self.raw[target - 1]) if target else []
            result_texts = _cell_texts(self.raw[target - 1]) if target else []
            # 원본 칸 하나만 나타낸 표 밖 줄(예: '체크박스 F9: ☑ 확인'): 짧은 값도 그 줄 안에 있으면 맞다
            single = bool(target) and span == 1 and not self.raw[target - 1].lstrip().startswith("|")
            # 같은 시트 행이 결과에서 여러 줄로 나뉜 경우(표 머리글과 따로 떨어진 병합 칸 글 등): 다른 줄도 그 행이다.
            alternates = [(_cells(self.raw[t - 1]), sp == 1 and not self.raw[t - 1].lstrip().startswith("|"))
                          for t, _, sp in (self._rows.get((unit.sheet, line.row)) or [])[1:]] if unit.sheet and located else []
            missing, shifted = [], []
            used: set[int] = set()  # 원본 칸과 맞춘 결과 칸 위치
            row_values = "".join(choices[0] for choices in options if choices)
            for cell, choices in zip(cells, options):
                if not choices:
                    continue
                if alternates and not (result_cells and any(choice in result_cells for choice in choices)) and any(
                        any(choice in alt_cells for choice in choices)
                        or any(choice and choice in "".join(alt_cells) for choice in choices if len(choice) >= 4 or alt_single)
                        for alt_cells, alt_single in alternates):
                    matched += len(compact(cell["value"]))
                    continue
                position = _column_index(cell["cell"]) - start_column if unit.sheet else _csv_column(cell["cell"]) - 1
                if unit.sheet and unit.skipped_cols:  # 결과에서 뺀 숨긴 열만큼 앞당겨진다
                    position -= sum(1 for column in unit.skipped_cols if start_column <= column < _column_index(cell["cell"]))
                here = result_cells[position] if 0 <= position < len(result_cells) else ""
                if here in choices:
                    matched += len(compact(cell["value"]))
                    used.add(position)
                elif any(choice in result_cells for choice in choices):
                    matched += len(compact(cell["value"]))
                    used.update(k for k, value in enumerate(result_cells) if value in choices)
                    if unit.sheet and target and located:
                        shifted.append((cell, None))
                elif here and _PICTURE_PLACE.search(result_texts[position]) and any(choice and choice in here for choice in choices):
                    matched += len(compact(cell["value"]))
                    used.add(position)
                elif here and not single and _appended(here, choices, row_values):
                    missing.append((cell, result_texts[position]))  # 제자리 칸에 원본 값 + 원본에 없는 글('온습도계' → '온습도계37.4', '1.25bar' → '1.25mbar')
                    used.add(position)
                elif any(choice and choice in "".join(result_cells[max(0, position - 1):position + 2] if here else result_cells)
                         for choice in choices if len(choice) >= 4 or single):
                    matched += len(compact(cell["value"]))  # 칸이 합쳐졌거나 줄바꿈이 다르다(제자리 칸 앞뒤에서만: 다른 칸의 같은 글로 넘어가지 않게)
                elif len(choices[0]) >= 4 and choices[0] in self.supplement_text:
                    matched += len(compact(cell["value"]))
                else:
                    produced = result_texts[position] if 0 <= position < len(result_cells) and result_cells[position] else ""
                    missing.append((cell, produced))
            if target:
                last_line = target
            added = self._added_cells(unit, line.row, result_cells, result_texts, used, start_column, grid) \
                if unit.sheet and located and target and not single and self._rows.get((unit.sheet, line.row)) else []
            if added:
                mapped_targets.add(target)
                self._added_spot(unit, line, target, added)
                row_spots += 1
            if target:
                mapped_targets.add(target)
            if not missing and not shifted:
                continue
            row_spots += 1
            line_no = target or last_line
            for cell, produced in missing:
                ref = f"{unit.sheet}!{cell['cell']}" if unit.sheet else f"{line.ref} {cell['cell'].split()[-1]}"
                message = (f"{unit.label} {line.ref}: 원본 칸 {cell['cell']} '{_clip(cell['value'], 0, 40)}'"
                           + (f"이(가) 결과의 같은 칸에서 '{_clip(produced, 0, 40)}'(으)로 다릅니다." if produced else "이(가) 결과의 같은 행에 없습니다."))
                self.spot(unit, "high" if _sensitive(cell["value"]) else "medium", "cell_changed" if produced else "cell_missing", message,
                          ref=ref, line=line_no, source=_clip(line.text), source_hit=cell["value"], result=self.result_text(line_no),
                          result_hit=produced or "", cell=cell["cell"] if unit.sheet else None)
            if shifted:
                shown = shifted[:4]
                names = ", ".join(f"{cell['cell']} '{_clip(cell['value'], 0, 40)}'" for cell, _ in shown)
                more = f" 외 {len(shifted) - len(shown)}칸" if len(shifted) > len(shown) else ""
                ref = f"{unit.sheet}!{shown[0][0]['cell']}" if unit.sheet else f"{line.ref} {shown[0][0]['cell'].split()[-1]}"
                self.spot(unit, "low", "cell_moved", f"{unit.label} {line.ref}: 원본 칸 {names}{more}이(가) 결과의 같은 행 다른 칸에 있습니다(열 밀림 확인).",
                          ref=ref, line=line_no, source=_clip(line.text), source_hit=shown[0][0]["value"], result=self.result_text(line_no),
                          cell=shown[0][0]["cell"] if unit.sheet else None)
        if unit.kind == "hidden" and total and matched / total < 0.5:
            del self.spots[before:]
            self.hidden_missing.append(unit.label)
            stats.update(source_chars=total, matched_chars=matched, coverage=round(matched / total, 4), state="hidden")
            return stats
        if unit.sheet and located and unit.kind != "hidden":
            self._sheet_extras(unit, unit_lines, mapped_targets, grid)
        stats["source_chars"], stats["matched_chars"] = total, matched
        stats["coverage"] = round(matched / total, 4) if total else None
        stats["spots"] = len(self.spots) - before
        return stats

    def _added_cells(self, unit: SourceUnit, row: int, result_cells: list[str], result_texts: list[str], used: set[int],
                     start_column: int, grid: dict) -> list[tuple[str, str, str]]:
        """원본 행에서 빈 칸인데 결과 칸에 값이 있는 곳: (칸 주소, 결과 값, 결과 칸 글). 세로 병합(위 칸 값 반복)과 같은 행의 다른 원본 값은 뺀다."""
        out = []
        by_row = self._grid_rows(grid)
        column, skipped = start_column, set(unit.skipped_cols)
        for k, value in enumerate(result_cells):
            while column in skipped:
                column += 1
            here, column = column, column + 1
            if not value or k in used or grid.get((row, here)) or _PICTURE_PLACE.match(result_texts[k]):
                continue
            if any(value in choices for column_, choices in by_row.get(row, ())):
                continue  # 같은 행 다른 칸의 값(열 밀림은 다른 지점이 짚는다)
            above = next((grid[(r, here)] for r in range(row - 1, max(0, row - 500), -1) if grid.get((r, here))), None)
            if above and value in above:
                continue  # 세로 병합: 파서는 이어지는 행마다 값을 반복한다
            out.append((f"{column_letters(here)}{row}", value, result_texts[k]))
        return out

    def _grid_rows(self, grid: dict) -> dict:
        key = id(grid)
        if self._grid_index.get(key) is None:
            rows: dict[int, list] = defaultdict(list)
            for (r, c), choices in grid.items():
                rows[r].append((c, choices))
            self._grid_index = {key: rows}
        return self._grid_index[key]

    def _added_spot(self, unit: SourceUnit, line, target: int, added: list[tuple[str, str, str]]) -> None:
        names = ", ".join(f"{cell} '{_clip(text, 0, 30)}'" for cell, _, text in added[:4]) + (f" 외 {len(added) - 4}칸" if len(added) > 4 else "")
        self.spot(unit, "high" if any(_sensitive(value) or _verdict(value) for _, value, _ in added) else "medium", "cell_added",
                  f"{unit.label} {line.ref}: 원본에서 빈 칸인 {names}에 결과 값이 있습니다(원본에 없는 값).",
                  ref=f"{unit.sheet}!{added[0][0]}", line=target, source=_clip(line.text), result=self.result_text(target, added[0][2]),
                  result_hit=added[0][2], cell=added[0][0])

    def _sheet_extras(self, unit: SourceUnit, region: list[int], mapped: set[int], grid: dict) -> None:
        """시트 영역에서 원본 행과 맞추지 않은 결과 줄(차트 데이터 표·차트 제목·글상자 등)을 원본 차트·셀 값과 대조한다."""
        if self._sheet_lines is None:  # 시트마다 한 번 세면 시트 수 × 행 수가 된다(1,000시트 통합문서)
            self._sheet_lines = defaultdict(set)
            for (sheet, _), entries in self._rows.items():
                self._sheet_lines[sheet].update(t for t, _, _ in entries)
            self._sheet_names = {value_key(u.sheet) for u in self.source.units if u.sheet}
            self._charts = defaultdict(list)
            for u in self.source.units:
                if u.kind == "chart" and u.chart:
                    self._charts[u.chart.get("host")].append(u.chart)
        rows_here = self._sheet_lines[unit.sheet]
        charts = self._charts.get(unit.sheet, [])
        expected: dict[str, list[list[str]]] = {}  # 범주 → 계열 값 후보들
        names: set[str] = set()
        titles = {value_key(chart.get("title") or "") for chart in charts if chart.get("title")}
        for chart in charts:
            for series in chart.get("series") or []:
                names.add(value_key(str(series.get("name") or "")))
                cats = series.get("category_cache") or {}
                cats = [cats.get(str(i), cats.get(i)) for i in range(len(series.get("values") or []))] if isinstance(cats, dict) and cats else \
                    list(series.get("categories") or series.get("category_cells") or [])
                cache = series.get("cache") or {}
                for i, value in enumerate(series.get("values") or []):
                    category = value_key(_value_text(cats[i])) if i < len(cats) and cats[i] not in (None, "") else str(i + 1)
                    shown = [_value_text(value)] + ([str(cache.get(str(i), cache.get(i)))] if cache else [])
                    expected.setdefault(category, []).append(shown)
        source_text = None
        sheets = self._sheet_names
        for n in region:
            if n in self._supplement or n in mapped:
                continue  # 원본 행과 맞춘 줄(같은 행의 나머지 줄·차트 제목처럼 행 위치만 받은 줄은 여기서 본다)
            raw = self.raw[n - 1]
            plain = self.plain[n].strip()
            if _CHART_KIND.match(plain) or (_HEADING.match(raw) and _CONSOLE_LABEL.match(plain)):
                continue
            plain = _CONSOLE_LABEL.sub("", plain).strip()
            key = value_key(plain)
            if not key or _SEPARATOR.match(raw):
                continue
            if source_text is None:
                source_text = "".join(choice for choices in grid.values() for choice in choices)
            if n in rows_here and not raw.lstrip().startswith("|") and key in source_text:
                continue
            if PICTURE_LABEL in raw or SUPPLEMENT_OCR in raw or DESCRIPTION_MARK in raw:
                continue
            if key in titles or (_HEADING.match(raw) and key in sheets):
                continue  # 차트 제목, 시트 이름 제목
            if raw.lstrip().startswith("|"):
                cells = _cells(raw)
                filled = [cell for cell in cells if cell]
                if not filled or all(cell in names for cell in filled):
                    continue  # 차트 표 머리글(계열 이름)
                texts = _cell_texts(raw)
                category = cells[0]
                if category in expected and charts:
                    shown = list(zip(cells[1:], texts[1:]))
                    wrong = [(value, text, options) for (value, text), options in zip(shown, zip(*expected[category])) if value and not any(
                        _same_value(value, option) for option in options)] if len(expected[category]) == 1 else [
                        (value, text, options) for (value, text), options in zip(shown, expected[category]) if value and not any(
                            _same_value(value, option) for option in options)]
                    if wrong:
                        _, text, options = wrong[0]
                        self.spot(unit, "high", "chart_table",
                                  f"{unit.label}의 차트 데이터 표 '{texts[0]}' 행 값 '{text}'이(가) 원본 차트 값({', '.join(map(str, options[:2]))})과 다릅니다.",
                                  ref=f"차트 표 {texts[0]}", line=n, source=f"원본 차트 {texts[0]} = {options[0]}", source_hit=str(options[0]),
                                  result=self.result_text(n, text), result_hit=text)
                    continue
                if all(cell in source_text for cell in filled):
                    continue  # 원본 셀 값(같은 표를 한 번 더 냄)
                visible = [text for cell, text in zip(cells, texts) if cell]
                self.spot(unit, "high" if any(_sensitive(cell) for cell in filled) else "medium", "added",
                          f"{unit.label} 결과 행 '{_clip(' | '.join(visible), 0, 60)}'은(는) 원본 셀·차트 값으로 설명되지 않습니다.",
                          line=n, result=self.result_text(n, visible[0]), result_hit=visible[0])
                continue
            if key in source_text or any(key in value_key(line.text) for line in unit.lines):
                continue
            self.spot(unit, "high" if _sensitive(plain) else "medium", "added",
                      f"{unit.label} 결과 줄 '{_clip(plain, 0, 60)}'은(는) 원본 셀·차트 제목으로 설명되지 않습니다.",
                      line=n, result=self.result_text(n), result_hit=plain)

    def _check_chart(self, unit: SourceUnit) -> dict:
        stats = {"key": unit.key, "label": unit.label, "page": None, "sheet": unit.sheet, "kind": "chart", "note": unit.note,
                 "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0, "numbers_extra": 0, "spots": 0,
                 "state": "checked", "result_lines": [], "series": []}
        before = len(self.spots)
        chart = unit.chart or {}
        title = chart.get("title") or unit.label

        def conflict(series, name, message, cell=None, source="", source_hit="", result="", result_hit=""):
            sheet = series.get("sheet")
            self.spot(unit, "high", "chart_conflict", f"차트 '{title}' 계열 '{name}' " + message + " 어느 값이 보고서·화면에 쓰였는지 원본에서 확인하세요.",
                      ref=f"{sheet}!{cell}" if cell else f"차트 '{title}'", source=source, source_hit=source_hit, result=result,
                      result_hit=result_hit, cell=cell)
            self.spots[-1]["sheet"] = sheet
            self.spots[-1]["source_layer"] = "xlsx_chart_cache"

        for series in chart.get("series", []):
            name = series.get("name") or series.get("formula") or "계열"
            cache = {int(k): v for k, v in (series.get("cache") or {}).items()} if series.get("cache") is not None else None
            cat_cache = {int(k): v for k, v in (series.get("category_cache") or {}).items()}
            cells, values = series.get("cells") or [], series.get("values") or []
            cat_cells = series.get("category_cells") or []
            total = int(series.get("points_total") or len(cells))
            checked = len(cells)
            if series.get("literal") and not cells:
                state = "literal"
            elif not series.get("resolved"):
                state = "unresolved"
            elif cache is None:
                state = "no_cache"
            else:
                state = "match"
                cached_count = series.get("cache_count")
                extra = sorted(index for index in cache if index >= total)
                if (cached_count is not None and cached_count != total) or extra:
                    state = "conflict"
                    shown = ", ".join(f"{index + 1}번째 {cache[index]}" for index in extra[:5])
                    conflict(series, name, f"점 개수가 다릅니다: 참조 셀 {total:,}개, 차트에 저장된 점 {cached_count if cached_count is not None else len(cache):,}개"
                             + (f"(캐시에만 있는 점: {shown})." if extra else "."),
                             source=f"참조 {series.get('formula') or ''} = 셀 {total:,}개", source_hit=f"{total:,}",
                             result=f"차트 캐시 점 {cached_count if cached_count is not None else len(cache):,}개" + (f" · {shown}" if extra else ""),
                             result_hit=str(cache[extra[0]]) if extra else str(cached_count))
                for index, (cell, value) in enumerate(zip(cells, values)):
                    cached = cache.get(index)
                    cat_cell = cat_cells[index] if index < len(cat_cells) else None
                    cat_shown = cat_cache.get(index)
                    value_ok = _same_value(value, cached)
                    category_ok = not cat_cells or not cat_cache or _same_category(cat_cell, cat_shown)
                    if value_ok and category_ok:
                        continue
                    state = "conflict"
                    cell_pair = f"({_value_text(cat_cell) if cat_cell not in (None, '') else '범주 없음'}, {'빈 칸' if value in (None, '') else _value_text(value)})"
                    cache_pair = f"({cat_shown if cat_shown not in (None, '') else '범주 없음'}, {'없음' if cached in (None, '') else cached})"
                    what = "범주와 값" if not value_ok and not category_ok else "값" if not value_ok else "범주"
                    conflict(series, name, f"{index + 1}번째 점의 {what}이(가) 다릅니다: 원본 셀 {series['sheet']}!{cell} {cell_pair} ↔ 차트에 저장된 표시 {cache_pair}.",
                             cell=cell, source=f"셀 {series['sheet']}!{cell} (범주, 값) = {cell_pair}",
                             source_hit=_value_text(value) if not value_ok else _value_text(cat_cell),
                             result=f"차트 '{title}' 저장된 표시 (범주, 값) = {cache_pair}",
                             result_hit=str(cached) if not value_ok else str(cat_shown))
                if state == "match" and checked < total:
                    state = "partial"
            if state in ("partial", "conflict") and checked < total:
                self.chart_partial.append(f"'{title}'·'{name}' {checked:,}/{total:,}")
            self.chart_tally[state] += 1
            stats["series"].append({"name": name, "state": state, "sheet": series.get("sheet"), "points": total, "checked": checked})
        states = {item["state"] for item in stats["series"]}
        stats["state"] = ("conflict" if "conflict" in states else "unverified" if states & {"no_cache", "unresolved"}
                          else "partial" if "partial" in states else "checked") if states else "empty"
        stats["spots"] = len(self.spots) - before
        return stats

    def _check_csv_grid(self, unit: SourceUnit) -> dict | None:
        grid = decode_table(self.markdown)
        if grid is None:
            self.reasons.append(reason("grid_unavailable", "결과가 콘솔 CSV 표 문법이 아니어서 주소별 칸 대조를 하지 못했습니다(값 기준 대조로 바꿈)."))
            return None
        stats = {"key": unit.key, "label": unit.label, "page": unit.page, "sheet": unit.sheet, "kind": unit.kind,
                 "note": unit.note, "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0,
                 "numbers_extra": 0, "spots": 0, "state": "checked", "result_lines": [1, len(grid) + 1] if grid else []}
        records = [[_newlines(value) for value in row] for row in self.source.records or []]
        if self.source.truncated and records:
            records = records[:-1]  # 글자 상한에서 잘린 마지막 레코드는 온전하지 않을 수 있다
        width = max((len(row) for row in records), default=0)
        result_width = max((len(row) for row in grid), default=0)
        source_rows = [tuple(row + [""] * (width - len(row))) for row in records]
        result_rows = [tuple(row) for row in grid]
        if self.source.truncated:
            self.unread_result_lines += max(0, len(result_rows) - len(source_rows))
            result_rows = result_rows[:len(source_rows)]
        before = len(self.spots)
        total = sum(len(compact(value)) for row in records for value in row)
        stats["source_chars"] = total
        if width != result_width and records and grid:
            self.spot(unit, "high", "grid_width", f"원본 표는 {width}열인데 결과 표는 {result_width}열입니다(구분자·칸 나눔이 다름).",
                      ref="머리 행", line=1, source=_clip(" | ".join(records[0])), result=self.result_text(1))
        n, m = len(source_rows), len(result_rows)
        head = 0
        while head < min(n, m) and source_rows[head] == result_rows[head]:
            head += 1
        tail = 0
        while tail < min(n, m) - head and source_rows[n - 1 - tail] == result_rows[m - 1 - tail]:
            tail += 1
        matched_rows = head + tail
        diffs: list[tuple[str, int | None, int | None]] = []  # (종류, 원본 레코드 0부터, 결과 행 0부터)
        s_mid, r_mid = source_rows[head:n - tail], result_rows[head:m - tail]
        if s_mid or r_mid:
            if len(s_mid) + len(r_mid) <= _GRID_DIFF_ROWS:
                opcodes = SequenceMatcher(None, s_mid, r_mid, autojunk=False).get_opcodes()
            else:
                opcodes = [("replace", 0, len(s_mid), 0, len(r_mid))]
                self.notes.append(f"차이 나는 행이 {len(s_mid):,}행이 넘어 행 정렬 없이 순서대로 비교했습니다.")
            if self.source.truncated and tail == 0 and (len(opcodes) > 1 or head) and opcodes[-1][0] != "equal":
                # 잘린 경계에서는 결과 창과 원본이 한두 행 어긋날 수 있다(앞에서 빠지거나 생긴 행만큼). 경계의 차이는 판단하지 않는다.
                tag, i1, i2, j1, j2 = opcodes.pop()
                self.unread_result_lines += max(i2 - i1, j2 - j1)
            for tag, i1, i2, j1, j2 in opcodes:
                if tag == "equal":
                    matched_rows += i2 - i1
                    continue
                pairs = max(i2 - i1, j2 - j1) if tag == "replace" else 0
                for k in range(pairs):
                    i = head + i1 + k if i1 + k < i2 else None
                    j = head + j1 + k if j1 + k < j2 else None
                    diffs.append(("pair" if i is not None and j is not None else "missing" if i is not None else "extra", i, j))
                if tag == "delete":
                    diffs.extend(("missing", head + i, None) for i in range(i1, i2))
                elif tag == "insert":
                    diffs.extend(("extra", None, head + j) for j in range(j1, j2))
        source_count = Counter(source_rows)
        result_count = Counter(result_rows)
        waiting: dict[tuple, list[int]] = defaultdict(list)
        for kind, i, _ in diffs:
            if kind == "missing":
                waiting[source_rows[i]].append(i)
        moved: dict[int, int] = {}
        for kind, _, j in diffs:
            if kind == "extra" and waiting.get(result_rows[j]):
                moved[j] = waiting[result_rows[j]].pop(0)
        moved_sources = set(moved.values())
        matched = sum(len(compact(v)) for i in range(head) for v in records[i]) + sum(len(compact(v)) for i in range(n - tail, n) for v in records[i])
        paired = {i for kind, i, _ in diffs if i is not None}
        mid_equal = set(range(head, n - tail)) - paired
        matched += sum(len(compact(v)) for i in mid_equal for v in records[i])
        row_spots = 0
        for kind, i, j in diffs:
            if kind == "pair":
                a, b = source_rows[i], result_rows[j]
                cells = [(c, a[c] if c < len(a) else None, b[c] if c < len(b) else None) for c in range(max(len(a), len(b)))]
                diff = [(c, x, y) for c, x, y in cells if (x or "") != (y or "")]
                matched += sum(len(compact(x or "")) for c, x, y in cells if (x or "") == (y or ""))
                if not diff:
                    continue
                row_spots += 1
                self._grid_pair_spot(unit, i, j, records[i], diff, source_count, result_count, a, b)
            elif kind == "missing" and i in moved_sources:
                matched += sum(len(compact(v)) for v in records[i])
            elif kind == "missing":
                row_spots += 1
                text = " | ".join(records[i])
                severity = "high" if _sensitive(text) else "medium"
                line = _record_line(j if j is not None else min(i, m), m)
                self.spot(unit, severity, "row_missing", f"원본 {i + 1}행이 결과에 없습니다.", ref=f"{i + 1}행", line=line,
                          source=_clip(text), source_hit=text.strip(), result=self.result_text(line), result_role="before",
                          cell=f"{i + 1}행")
            elif j in moved:
                row_spots += 1
                i = moved[j]
                line = _record_line(j, m)
                self.spot(unit, "medium", "row_moved", f"원본 {i + 1}행이 결과 {j + 1}번째 행 자리에 있습니다(행 순서 바뀜).",
                          ref=f"{i + 1}행", line=line, source=_clip(" | ".join(records[i])), result=self.result_text(line), cell=f"{i + 1}행")
            else:
                row_spots += 1
                row = result_rows[j]
                text = " | ".join(row)
                same = next((k + 1 for k, other in enumerate(source_rows) if other == row), None) if source_count[row] else None
                severity = "high" if _sensitive(text) else "medium"
                message = (f"결과 {j + 1}번째 행은 원본에 없는 행입니다" + (f"(원본 {same}행과 같은 내용 — 중복)." if same else "."))
                line = _record_line(j, m)
                self.spot(unit, severity, "row_extra", message, ref=f"결과 {j + 1}번째 행", line=line,
                          result=self.result_text(line), result_hit=text.strip(), cell=f"{j + 1}행")
        stats["matched_chars"] = min(matched, total)
        stats["coverage"] = round(min(matched, total) / total, 4) if total else None
        stats["spots"] = len(self.spots) - before
        self._csv_contract(records, width, row_spots, matched_rows, n)
        return stats

    def _grid_pair_spot(self, unit, i, j, record, diff, source_count, result_count, a, b) -> None:
        line = _record_line(j, None)
        row_text = _clip(" | ".join(record))
        if a in result_count and b in source_count and a != b and source_count[a] == result_count[a] and source_count[b] == result_count[b]:
            self.spot(unit, "medium", "row_moved", f"원본 {i + 1}행의 내용이 결과에서 다른 순서에 있습니다(행 순서 바뀜).",
                      ref=f"{i + 1}행", line=line, source=row_text, result=self.result_text(line), cell=f"{i + 1}행")
            return
        used: set[int] = set()
        for c1, x1, y1 in diff:
            for c2, x2, y2 in diff:
                if c1 < c2 and c1 not in used and c2 not in used and x1 == y2 and x2 == y1 and x1 != x2:
                    used.update((c1, c2))
                    self.spot(unit, "high" if _sensitive(a[c1] + a[c2]) else "medium", "cell_swapped",
                              f"원본 {i + 1}행 {c1 + 1}열 '{_clip(a[c1], 0, 30)}'과 {c2 + 1}열 '{_clip(a[c2], 0, 30)}'이 결과에서 서로 바뀌었습니다.",
                              ref=f"{i + 1}행 {c1 + 1}열", line=line, source=row_text, source_hit=x1 or "", result=self.result_text(line),
                              result_hit=y1 or "", cell=f"{i + 1}행 {c1 + 1}열")
        for c, x, y in diff:
            if c in used:
                continue
            if not x:
                kind, message = "cell_added", f"원본 {i + 1}행 {c + 1}열은 빈 칸인데 결과에 '{_clip(y or '', 0, 40)}'이(가) 있습니다(원본에 없는 값)."
            elif not y:
                kind, message = "cell_missing", f"원본 {i + 1}행 {c + 1}열 '{_clip(x, 0, 40)}'이(가) 결과에서 빈 칸입니다."
            else:
                kind, message = "cell_changed", f"원본 {i + 1}행 {c + 1}열 '{_clip(x, 0, 40)}'이(가) 결과에서 '{_clip(y, 0, 40)}'(으)로 다릅니다."
            self.spot(unit, "high" if _sensitive((x or "") + (y or "")) else "medium", kind, message, ref=f"{i + 1}행 {c + 1}열", line=line,
                      source=row_text, source_hit=x or "", result=self.result_text(line), result_hit=y or "", cell=f"{i + 1}행 {c + 1}열")

    def _csv_contract(self, records, width, row_spots, matched_rows, n) -> None:
        evidence = self.evidence if self.evidence.get("kind") == "csv" else {}
        names = DELIMITERS
        if not evidence:
            self.reasons.append(reason("no_evidence", "이 실행에는 구분자·인코딩 근거가 기록되지 않았습니다(이전 버전에서 파싱). 다시 파싱하면 기록됩니다."))
        else:
            if not evidence.get("delimiter_certain"):
                chosen = evidence.get("delimiter")
                stats = {c.get("delimiter"): c for c in evidence.get("delimiter_candidates") or []}
                details = []
                for alt in evidence.get("delimiter_alternatives") or []:
                    c = stats.get(alt, {})
                    if c.get("share", 0) >= 0.9 and c.get("width", 0) > 1:
                        details.append(f"{names.get(alt, alt)}(으)로 읽어도 {c['width']}열로 일관되게 나뉩니다")
                    elif c:
                        details.append(f"{names.get(alt, alt)}(으)로 읽으면 표본 {c.get('rows', 0)}행 중 {round(c.get('multi', 0) * 100)}%가 여러 칸으로 "
                                       f"나뉩니다(가장 흔한 열 수 {c.get('width')}, {round(c.get('share', 0) * 100)}%)")
                    else:
                        details.append(f"{names.get(alt, alt)}도 후보입니다")
                self.reasons.append(reason("delimiter_ambiguous",
                                           f"구분자를 {names.get(chosen, chosen)}(으)로 골라 {evidence.get('width')}열로 읽었지만, "
                                           + ("; ".join(details) or "다른 구분자도 후보입니다")
                                           + ". 원천 형식으로 구분자를 지정해 다시 파싱해야 통과 후보가 됩니다.",
                                           delimiter=chosen, alternatives=evidence.get("delimiter_alternatives") or []))
            if not evidence.get("encoding_certain"):
                self.reasons.append(reason("encoding_uncertain", f"인코딩을 {evidence.get('encoding')}(으)로 추정했습니다(UTF-8이 아님). 다른 인코딩으로도 "
                                           "읽힐 수 있어 원천 형식으로 인코딩을 지정해 다시 파싱해야 통과 후보가 됩니다.", encoding=evidence.get("encoding")))
        ragged = sum(1 for row in records if len(row) < width)
        if ragged:
            self.reasons.append(reason("ragged", f"열 수가 모자란 원본 레코드 {ragged:,}개(빈 줄 포함)는 결과 표에서 빈 칸으로 채워져 "
                                       "'칸 없음'과 '빈 칸'을 구별할 수 없습니다."))
        checked = n and not self.source.truncated
        self.checks.append({"id": "csv_grid", "label": "CSV 주소별 칸 대조(양방향)", "state": "done" if checked else "partial",
                            "detail": f"원본 레코드 {n:,}개 · 열 {width} · 같은 행 {matched_rows:,}개 · 다른 행 {row_spots:,}개",
                            "derived_from": "same_contract", "source_layer": "csv_records"})
        if evidence and evidence.get("delimiter_certain") and evidence.get("encoding_certain") and not ragged and checked:
            self.contract = True

    def _best_row(self, table_lines: list[int], options: list[list[str]]) -> int | None:
        wanted = [choices for choices in options if choices]
        if not wanted or not table_lines:
            return None
        anchor = max(wanted, key=lambda choices: len(choices[0]))[0]
        best, score = None, 0
        rows = self._table_rows
        for n in table_lines:
            row = rows.get(n)
            if row is None:
                raw = self.raw[n - 1]
                row = rows[n] = (value_key(raw.replace("\\|", "")), _cells(raw))
            if anchor not in row[0]:
                continue
            cells = row[1]
            hits = sum(1 for choices in wanted if any(choice in cells for choice in choices))
            if hits > score:
                best, score = n, hits
        return best

    def _image_ocr_lines(self) -> None:
        count = 0
        pseudo = SourceUnit(key="ocr", label="그림 속 글자")
        for n, raw in enumerate(self.raw, start=1):
            if SUPPLEMENT_OCR in raw or PICTURE_LABEL in raw:
                count += 1
                owner = next((key for key, lines in self._regions.items() if n in lines), None)
                unit = next((u for u in self.source.units if u.key == owner), pseudo)
                self.spot(unit, "medium", "image_ocr", "그림 속 글자를 OCR 모델로 읽어 넣은 줄입니다. 원본 그림의 글자와 같은지 사람이 확인하세요.",
                          line=n, result=_clip(raw))


def verify(source: SourceText, markdown: str, locations: list[dict], parser: str | None, fmt: str,
           evidence: dict | None = None) -> dict:
    return Verifier(source, markdown, locations, parser, fmt, evidence).run()


_MEASURE = re.compile(r"[-+−]?\d+(?:[.,]\d+)*")
_UNIT = re.compile(r"\s*([A-Za-zµμ°℃%‰Ω][A-Za-z0-9µμ°℃%‰Ω/·²³⁻]{0,7})")
_LABEL_WORD = re.compile(r"[^\W\d_][\w\-]*")


def measurements(text: str) -> list[dict]:
    folded = fold(text)
    out, cursor = [], 0
    for match in _MEASURE.finditer(folded):
        if match.start() < cursor:
            continue
        label = " ".join(_LABEL_WORD.findall(folded[cursor:match.start()])[-3:]).casefold()
        unit_match = _UNIT.match(folded, match.end())
        unit = unit_match.group(1) if unit_match else ""
        cursor = unit_match.end() if unit_match else match.end()
        raw = match.group(0).replace("−", "-")
        value = raw.replace(",", "") if _THOUSANDS.fullmatch(raw.lstrip("+-")) else raw.replace(",", ".")
        out.append({"label": label, "value": value, "unit": unit.casefold().replace("°c", "℃").replace("μ", "µ"), "text": (raw + (" " + unit if unit else "")).strip()})
    return out


def _same_number(a: str, b: str) -> bool:
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
    except ValueError:
        return a == b


def measure_match(hidden_text: str, ocr_text: str) -> tuple[str, list[dict]]:
    """돌려주는 값: agree · conflict(차이 목록) · unaligned · no_values."""
    left, right = measurements(hidden_text), measurements(ocr_text)
    if not left:
        return "no_values", []
    labels_l, labels_r = [m["label"] for m in left], [m["label"] for m in right]
    unique = all(labels_l) and len(set(labels_l)) == len(labels_l) and all(labels_r) and len(set(labels_r)) == len(labels_r)
    if unique and set(labels_l) == set(labels_r):
        pairs = [(m, next(o for o in right if o["label"] == m["label"])) for m in left]
    elif labels_l == labels_r and len(left) == len(right):
        pairs = list(zip(left, right))
    else:
        return "unaligned", []
    details = [{"label": a["label"], "hidden": a["text"], "ocr": b["text"], "hidden_value": a["value"], "ocr_value": b["value"]}
               for a, b in pairs if not (_same_number(a["value"], b["value"]) and a["unit"] == b["unit"])]
    return ("conflict", details) if details else ("agree", [])


def _overlap_share(a, b) -> float:
    inter = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _same_picture(region: dict, by_box: list[dict], blocks: list[str], regions: int) -> tuple[str | None, str]:
    """돌려주는 값: (같은 그림의 OCR 글 또는 None, 짝지은 방법)."""
    box = region.get("bbox")
    if by_box and box:
        best = max(by_box, key=lambda item: _overlap_share(box, item.get("bbox") or (0, 0, 0, 0)))
        if _overlap_share(box, best.get("bbox") or (0, 0, 0, 0)) >= 0.5:
            return best.get("text") or "", "box"
        return None, "none"
    if regions == 1 and len(blocks) == 1:
        return blocks[0], "only"
    return None, "ambiguous" if blocks else "none"


def _value_text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _same_category(cell, cached) -> bool:
    """날짜 범주는 차트 캐시에 Excel 날짜 일련번호(1900 체계)로 저장될 수 있다."""
    if cached in (None, "") or cell in (None, ""):
        return (cached in (None, "")) == (cell in (None, ""))
    if isinstance(cell, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+)?", cell):
        try:
            from datetime import date, timedelta
            serial = float(cached)
            return (date(1899, 12, 30) + timedelta(days=int(serial))).isoformat() == cell[:10]
        except (TypeError, ValueError, OverflowError):
            return str(cached).strip()[:10] == cell[:10]
    return _same_value(cell, cached)


def _same_value(cell, cached) -> bool:
    """차트 캐시는 보통 전체 자릿수로 저장된다."""
    if cached in (None, ""):
        return cell in (None, "")
    if cell in (None, ""):
        return False
    try:
        return math.isclose(float(cell), float(cached), rel_tol=1e-9, abs_tol=1e-12)
    except (TypeError, ValueError):
        return str(cell).strip() == str(cached).strip()


def _newlines(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _record_line(index: int | None, rows: int | None) -> int:
    """결과 표의 행 번호(0부터) → 결과 줄. 2줄은 구분선이다."""
    if index is None:
        return 1
    if rows is not None:
        index = min(index, max(rows - 1, 0))
    return 1 if index == 0 else index + 2


def _names(labels: list[str]) -> str:
    return ", ".join(labels[:6]) + (f" 외 {len(labels) - 6}개" if len(labels) > 6 else "")


def image_only(markdown: str, fmt: str, parser: str | None) -> dict:
    lines = [n for n, line in enumerate(markdown.split("\n"), start=1) if compact(result_plain(line))]
    spots = []
    if lines:
        sample = markdown.split("\n")[lines[0] - 1]
        spots.append({"key": "S1", "severity": "high", "kind": "image_ocr", "unit": "image", "label": "이미지", "page": None,
                      "sheet": None, "cell": None, "ref": "이미지", "line": lines[0], "line_end": lines[-1], "source": "",
                      "source_hit": "", "result": _clip(sample), "result_hit": "", "result_role": "same", "source_layer": "ocr_model",
                      "message": f"이미지 원본은 글자 층이 없습니다. 결과 글자 {len(lines)}줄은 OCR 모델이 읽은 것이라 원본 그림과 사람이 대조해야 합니다."})
    assign_ids(spots)
    priority(spots, {"image": 0})
    return {"method": "이미지(글자 층 없음)", "format": fmt.upper(), "parser": parser or "", "rule_version": rule_key(),
            "source_layer": "image", "summary": {
                "units": 1, "checked": 0, "source_chars": 0, "matched_chars": 0, "coverage": None, "spots": len(spots),
                "high": len(spots), "medium": 0, "low": 0, "scan_units": 1},
            "units": [{"key": "image", "label": "이미지", "page": None, "sheet": None, "kind": "scan", "note": "글자 층 없음",
                       "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0, "numbers_extra": 0,
                       "spots": len(spots), "state": "scan", "result_lines": [lines[0], lines[-1]] if lines else []}],
            "spots": spots, "spots_total": len(spots), "top": [s["key"] for s in spots], "notes": [],
            "reasons": [reason("image_only", "이미지 원본은 글자 층이 없어 기계 대조 근거가 없습니다. 원본 그림과 사람이 대조해야 합니다.")],
            "checks": [{"id": "preserved", "label": "본문 글자 보존", "state": "unverified", "method": "이미지(글자 층 없음)",
                        "source_layer": "image", "derived_from": "none", "units": 1, "checked": 0, "excluded": 0, "unverified": 1}],
            "contract": False}
