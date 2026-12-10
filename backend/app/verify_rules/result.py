"""결과 쪽 증거: 결과 Markdown을 대조할 형태로 읽은 것(ResultView)과 결과 줄 묶음의 대조 색인(ResultIndex)."""
from __future__ import annotations

from collections import Counter, defaultdict

from app.fidelity.report import SUPPLEMENT_MARK
from app.source_text import SourceUnit
from app.verify_rules.normalize import SHEET_HEADING, clip, compact, result_plain, tokens as split_tokens


class ResultView:
    """결과 줄(raw)과 정리한 글(plain), 결과 끝 보충 추출 줄, 원본 단위(쪽·시트)별 결과 줄 영역(regions)과
    (시트, 행) → [(결과 줄, 시작 열, 열 수)](rows). 결과에 원문 위치가 없으면 located가 False이고 영역이 비어 있다."""

    def __init__(self, source, markdown: str, locations: list[dict], fmt: str):
        self.source, self.fmt = source, fmt
        self.raw = markdown.split("\n")
        self.plain = {n: result_plain(line) for n, line in enumerate(self.raw, start=1)}
        mark = next((n for n, line in enumerate(self.raw, start=1) if line.strip() == SUPPLEMENT_MARK), None)
        self.supplement: set[int] = set(range(mark, len(self.raw) + 1)) if mark else set()
        self.regions, self.rows, self.located = self._map_regions(locations)
        self._owner: dict[int, str] | None = None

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
            for key in keys:
                regions[key].append(n)
        return regions, rows, True

    def owner(self, n: int) -> str | None:
        """결과 줄 n이 속한 원본 단위 키. 두 단위 영역에 걸친 줄은 영역을 먼저 가진 단위."""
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
                for token in split_tokens(self.plain[n]):
                    index[token.norm].add(n)
            self._tokens = index
        return self._tokens

    @property
    def counts(self) -> Counter:
        if self._counts is None:
            self._counts = Counter(t.norm for n in self.numbers for t in split_tokens(self.plain[n]))
        return self._counts

    def line_at(self, offset: int) -> int | None:
        return self.owner[offset] if 0 <= offset < len(self.owner) else (self.owner[-1] if self.owner else None)
