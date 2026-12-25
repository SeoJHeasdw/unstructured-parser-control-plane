"""결과 쪽 증거: 결과 Markdown을 대조할 형태로 읽은 것(ResultView), 결과 줄 묶음의 대조 색인(ResultIndex),
결과 글자 중 원본 글로 설명된 것의 기록(Coverage)."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
import re

from app.fidelity.report import SUPPLEMENT_MARK
from app.source_text import SourceUnit
from app.verify_rules.normalize import (BULLETS, IGNORED, LIST_MARKER, SEPARATOR, SHEET_HEADING, WHITESPACE, Token, cell_texts, cells, clip,
                                        compact, compact_map, fold, head_bullets, result_text, tokens as split_tokens, value_key)


_ITEM_MARKER = re.compile(LIST_MARKER.pattern.removeprefix("^"))
_ITEM_BULLET = re.compile(r"\s*[-*+]\s+")


def _matches_word_list(text: str, paragraphs: list[tuple[bool, str]]) -> bool:
    """결과 칸이 원본 문단들과 같은지. 번호 매기기가 걸린 문단(True) 앞에는 원본에 글자로 없는 번호·글머리표가 올 수 있다."""
    text = fold(text) + " "  # 글 없이 번호만 있는 문단의 표시도 공백으로 끝나게
    offset = 0
    for listed, paragraph in paragraphs:
        original = fold(" ".join(paragraph.split()))
        starts = [marker.end() for marker in (_ITEM_MARKER.match(text, offset), _ITEM_BULLET.match(text, offset)) if listed and marker]
        starts.append(offset + len(text[offset:]) - len(text[offset:].lstrip()))
        start = next((at for at in starts if text.startswith(original, at)), None)
        if start is None:
            return False
        offset = start + len(original)
    return not text[offset:].strip()


class ResultView:
    """결과 줄(raw)과 정리한 글(plain), 결과 끝 보충 추출 줄, 원본 단위(쪽·시트)별 결과 줄 영역(regions)과
    (시트, 행) → [(결과 줄, 시작 열, 열 수)](rows). 결과에 원문 위치가 없으면 located가 False이고 영역이 비어 있다."""

    def __init__(self, source, markdown: str, locations: list[dict], fmt: str):
        self.source, self.fmt = source, fmt
        self.raw = markdown.split("\n")
        self.plain: dict[int, str] = {}
        self.heads: Counter = Counter()  # 줄 앞에서 걷어 낸 글머리 기호의 수
        for n, line in enumerate(self.raw, start=1):
            text = result_text(line)
            self.plain[n] = plain = BULLETS.sub("", text)
            if len(plain) != len(text):
                self.heads.update(head_bullets(text))
        mark = next((n for n, line in enumerate(self.raw, start=1) if line.strip() == SUPPLEMENT_MARK), None)
        self.supplement: set[int] = set(range(mark, len(self.raw) + 1)) if mark else set()
        self.supplement_text = "".join(compact(self.plain[n]) for n in sorted(self.supplement))
        self.regions, self.rows, self.located = self._map_regions(locations)
        self._owner: dict[int, str] | None = None
        self._table_rows: dict[int, tuple[str, list[str]]] = {}
        self._row_keys: Counter | None = None
        if fmt in ("DOCX", "DOCM"):
            self._word_lists()

    def _word_lists(self):
        rows = [line for unit in self.source.units for line in unit.lines if line.columns]
        if not any(row.list_columns for row in rows):
            return
        targets = [n for n, raw in enumerate(self.raw, 1) if n not in self.supplement and
                   raw.lstrip().startswith("|") and not SEPARATOR.match(raw)]
        if len(rows) != len(targets):
            return
        for row, n in zip(rows, targets):
            if not row.list_columns:
                continue
            shown = cell_texts(self.raw[n - 1])
            if len(shown) != len(row.columns):
                continue
            if all(value_key(actual) == value_key(expected) or
                   (i in row.list_columns and _matches_word_list(actual, row.list_columns[i]))
                   for i, (actual, expected) in enumerate(zip(shown, row.columns))):
                self.plain[n] = row.text

    def _map_regions(self, locations: list[dict]):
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
                if n in self.supplement:
                    break
                heading = SHEET_HEADING.match(line)
                if heading:
                    current = f"sheet:{heading.group(1)}" if f"sheet:{heading.group(1)}" in known else None
                if current:
                    titled[n] = current
        regions: dict[str, list[int]] = defaultdict(list)
        rank = {unit.key: index for index, unit in enumerate(self.source.units)}
        previous: set[str] = set()
        following: dict[int, set[str]] = {}
        upcoming: set[str] = set()
        for n in range(len(self.raw), 0, -1):
            if n in owner:
                upcoming = owner[n]
            following[n] = upcoming
        for n in range(1, len(self.raw) + 1):
            if n in self.supplement:
                continue
            keys = owner.get(n)
            if keys:
                previous = keys
            elif n in titled:
                keys = {titled[n]}
            else:
                keys = previous | following.get(n, set())
            for key in sorted(keys, key=lambda key: (rank.get(key, len(rank)), key)):  # 집합 순서는 문자열 해시라 프로세스마다 다르다
                regions[key].append(n)
        return regions, rows, True

    def owner(self, n: int) -> str | None:
        """결과 줄 n이 속한 원본 단위 키. 여러 단위 영역에 걸친 줄은 영역이 먼저 시작한 단위(같은 줄에서 시작하면 문서 앞 단위)."""
        if self._owner is None:
            self._owner = {}
            for key, lines in self.regions.items():
                for line in lines:
                    self._owner.setdefault(line, key)
        return self._owner.get(n)

    def unit_of_line(self, n: int) -> SourceUnit:
        """결과 줄 n의 원본 단위. 위치가 없으면 글이 있는 첫 단위(없으면 '결과')."""
        owner = self.owner(n)
        if owner:
            unit = self.source.unit(owner)
            if unit is not None:
                return unit
        return next((u for u in self.source.units if u.kind not in ("chart", "alternative") and u.lines), None) or SourceUnit(key="result", label="결과")

    def table_row(self, n: int) -> tuple[str, list[str]]:
        """결과 표 줄 n의 (칸 경계를 뺀 대조 글, 칸 값). 위치 없는 표 대조가 같은 줄을 여러 번 보므로 한 번만 계산한다."""
        row = self._table_rows.get(n)
        if row is None:
            raw = self.raw[n - 1]
            row = self._table_rows[n] = (value_key(raw.replace("\\|", "")), cells(raw))
        return row

    def is_row(self, n: int) -> bool:
        raw = self.raw[n - 1]
        return raw.lstrip().startswith("|") and not SEPARATOR.match(raw)

    @property
    def row_keys(self) -> Counter:
        """결과 표 행의 첫 칸 값(빈 칸은 건너뜀)마다 나온 행 수."""
        if self._row_keys is None:
            self._row_keys = Counter(next((cell for cell in self.table_row(n)[1] if cell), "") for n in self.plain if self.is_row(n))
        return self._row_keys

    def text_at(self, line: int | None, center_text: str = "") -> str:
        """의심점에 보이는 결과 문맥: 결과 줄 원문을 center_text 가까이에서 자른다."""
        if not line:
            return ""
        raw = self.raw[line - 1]
        position = raw.find(center_text) if center_text else 0
        return clip(raw, max(position, 0))


class ResultIndex:
    def __init__(self, numbers_: list[int], plain: dict[int, str]):
        self.numbers = numbers_
        self.plain = plain
        chunks, owner = [], []
        self.start: dict[int, int] = {}
        self.size: dict[int, int] = {}  # 결과 줄마다 대조 글의 길이
        offset = 0
        previous, digit_end = 0, False
        for n in numbers_:
            c = compact(plain[n])
            if c and digit_end and c[0].isdigit():  # 줄이 바뀐 두 숫자를 한 숫자로 잇지 않는다
                chunks.append(" ")
                owner.append(previous)
                offset += 1
            if c:
                previous, digit_end = n, c[-1].isdigit()
            chunks.append(c)
            owner.extend([n] * len(c))
            self.start[n] = offset
            self.size[n] = len(c)
            offset += len(c)
        self.text = "".join(chunks)
        self.owner = owner
        self.position = {n: i for i, n in enumerate(numbers_)}
        self._tokens: dict[str, set[int]] | None = None
        self._counts: Counter | None = None
        self._shapes: dict[int, tuple[str, list[int]]] = {}

    @property
    def tokens(self) -> dict[str, set[int]]:
        if self._tokens is None:
            index: dict[str, set[int]] = defaultdict(set)
            for n in self.numbers:
                for token in split_tokens(self.plain[n]):
                    index[token.norm].add(n)
            self._tokens = index
        return self._tokens

    @property
    def counts(self) -> Counter:
        if self._counts is None:
            self._counts = Counter(t.norm for n in self.numbers for t in split_tokens(self.plain[n]))
        return self._counts

    def spaced_before(self, at: int) -> bool:
        """대조 글 위치 at 앞이 줄머리이거나 결과 줄에서 띄어쓰기·칸 경계였는지."""
        n = self.owner[at]
        if at == self.start[n]:
            return True
        folded, mapping = self._shape(n)
        position = bisect_right(mapping, at - self.start[n]) - 2
        while position >= 0 and folded[position] in IGNORED and folded[position] != "|":
            position -= 1
        return position < 0 or folded[position] == "|" or folded[position] in WHITESPACE

    def _shape(self, n: int) -> tuple[str, list[int]]:
        shape = self._shapes.get(n)
        if shape is None:
            shape = self._shapes[n] = (fold(self.plain[n]), compact_map(self.plain[n]))
        return shape

    def line_at(self, offset: int) -> int | None:
        return self.owner[offset] if 0 <= offset < len(self.owner) else (self.owner[-1] if self.owner else None)


class Coverage:
    """결과 줄마다 원본 글로 설명된 글자(compact 기준 위치마다 1). 본문 글 규칙이 원본 줄을 결과에서 찾을 때 표시하고,
    결과에만 있는 글 규칙이 표시되지 않은 글자를 찾는다. checked: 글 단위로 대조한 결과 줄, changed: '다름'으로 짚은 결과 줄."""

    def __init__(self, view: ResultView):
        self.plain, self.supplement = view.plain, view.supplement
        self.lines: dict[int, bytearray] = {}
        self.checked: set[int] = set()
        self.changed: set[int] = set()
        self.spare_heads: Counter = Counter()  # 원본에서만 줄머리로 걷어 낸 글머리 기호의 수

    def line(self, n: int) -> bytearray:
        cov = self.lines.get(n)
        if cov is None:
            cov = self.lines[n] = bytearray(len(compact(self.plain[n])))
        return cov

    def full(self, n: int) -> bool:
        """결과 줄 n이 이미 다른 원본 글로 모두 설명됐는지."""
        cov = self.lines.get(n)
        return bool(cov) and all(cov)

    def free_tokens(self, n: int) -> list[Token]:
        """결과 줄 n의 낱말 중 아직 원본 글로 설명되지 않은 글자가 있는 것."""
        found = split_tokens(self.plain[n])
        cov = self.lines.get(n)
        if not cov or not any(cov):
            return found
        mapping = compact_map(self.plain[n])
        return [token for token in found if not all(cov[mapping[token.start]:mapping[token.end]])]

    def cover(self, index: ResultIndex, start: int, end: int) -> None:
        """index.text의 [start, end)를 원본으로 설명된 글로 표시한다."""
        position = max(0, start)
        end = min(end, len(index.text))
        while position < end:
            n = index.owner[position]
            base = index.start[n]
            cov = self.line(n)
            stop = min(end, base + len(cov))
            cov[position - base:stop - base] = b"\x01" * max(0, stop - position)
            position = max(stop, position + 1)  # 줄 사이 틈은 어느 줄의 글자도 아니다

    def covered_range(self, index: ResultIndex, start: int, end: int) -> bool:
        position = start
        while position < end:
            n = index.owner[position]
            base = index.start[n]
            cov = self.lines.get(n)
            stop = min(end, base + (len(cov) if cov is not None else len(compact(self.plain[n]))))
            if stop > position and (cov is None or not all(cov[position - base:stop - base])):
                return False
            position = max(stop, position + 1)
        return True

    def claim(self, index: ResultIndex, c: str, prefer: int) -> int:
        """c가 나오는 곳 중 아직 설명되지 않은 곳(prefer 이후 먼저)을 원본으로 설명된 글로 표시한다. 찾은 위치(없으면 -1)."""
        first = -1
        for begin in ((prefer, 0) if prefer > 0 else (0,)):
            at = index.text.find(c, begin)
            while at >= 0:
                if first < 0:
                    first = at
                if not self.covered_range(index, at, at + len(c)):
                    self.cover(index, at, at + len(c))
                    return at
                at = index.text.find(c, at + 1)
        return first

    def own_line(self, index: ResultIndex, c: str) -> int:
        """이 글만 있고 아직 설명되지 않은 결과 줄의 자리(없으면 -1)."""
        at = index.text.find(c)
        while at >= 0:
            n = index.owner[at]
            if index.start[n] == at and index.size[n] == len(c) and not self.covered_range(index, at, at + len(c)):
                return at
            at = index.text.find(c, at + 1)
        return -1

    def cover_tokens(self, tokens: list) -> None:
        """결과 낱말 (낱말, 결과 줄)들을 원본으로 설명된 글로 표시한다."""
        maps: dict[int, list[int]] = {}
        for token, n in tokens:
            mapping = maps.get(n)
            if mapping is None:
                mapping = maps[n] = compact_map(self.plain[n])
            cov = self.line(n)
            a, b = mapping[token.start], mapping[token.end]
            cov[a:b] = b"\x01" * (b - a)

    def claim_elsewhere(self, index: ResultIndex, text: str, token: bool) -> None:
        """다른 줄에서 찾은 원본 글(순서·줄바꿈 차이)을 그 자리의 결과 글로 설명된 것으로 표시한다. 낱말은 낱말 경계로만."""
        if not token:
            self.claim(index, text, -1)
            return
        for n in sorted(index.tokens.get(text) or ()):
            if n in self.supplement:
                continue
            mapping = None
            cov = self.line(n)
            for candidate in split_tokens(self.plain[n]):
                if candidate.norm != text:
                    continue
                mapping = mapping or compact_map(self.plain[n])
                a, b = mapping[candidate.start], mapping[candidate.end]
                if a < b and not all(cov[a:b]):
                    cov[a:b] = b"\x01" * (b - a)
                    return
