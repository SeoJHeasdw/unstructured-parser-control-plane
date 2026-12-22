"""자리만으로 칸을 정하지 못한 PDF 표의 줄·칸 경계를 모델이 읽은 표에서 얻는다. 글자는 늘 글자 층의 것을 쓴다.

모델의 답(HTML·OTSL·Markdown 표)을 글자 층의 글자와 칸마다 맞춰 본다. 글이 든 칸과 빈 칸의 자리가 모두 같고, 열이 서로 겹치지 않고,
칸의 글이 맞을 때만 경계(Grid)를 낸다. 모델이 글자를 조금 다르게 읽는 것은 받아들인다(그 글자는 결과에 들어가지 않는다).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
import html
from html.parser import HTMLParser
import re
import unicodedata

from app.pdf_aligned import UNIT, TextLine, Word, _shape, packed_cells, text_lines
from app.pdf_glyphs import Glyph
from app.pdf_rulings import Grid, Region

ALIKE = 0.75            # 표 전체에서 모델의 글과 글자 층의 글이 같아야 하는 비율
CELL_ALIKE = (0.3, 0.45)  # 칸 하나하나에서 같아야 하는 비율: 짧은 칸(자모 SHORT개까지), 긴 칸
SHORT = 12
LONGER = 0.3            # 칸의 글이 모델이 읽은 글보다 이 비율 넘게 길거나 짧으면 다른 줄이 섞인 것이다(오독은 길이를 크게 바꾸지 않는다)
WIDE = 0.55             # 글자 크기에 견준 틈: 이보다 벌어진 낱말 사이는 띄어쓰기로 보기 어렵다
MAX_LINES = 160
MAX_ROW_LINES = 14      # 한 행에 들 수 있는 줄 수
_TAG = re.compile(r"</?(?:sup|sub|b|i|u|p|span|strong|em)\b[^>]*>", re.I)
_OTSL = re.compile(r"<(fcel|ecel|lcel|ucel|xcel|nl)>")
_TABLE = re.compile(r"<table\b.*?</table>", re.S | re.I)
_PIPES = re.compile(r"(?:^[ \t]*\|.*\|[ \t]*(?:\n|\Z)){2,}", re.M)
_RULE = re.compile(r"\s*:?-+:?\s*")
_SAME = str.maketrans({"–": "-", "—": "-", "‐": "-", "‑": "-", "−": "-", "~": "~", "∼": "~", "～": "~", "〜": "~", "·": ".", "ㆍ": ".", "・": ".", "’": "'", "‘": "'", "“": '"', "”": '"'})


def key(text: str) -> str:
    """맞춰 볼 때 쓰는 글: 공백·서식 표시를 빼고 모양이 같은 글자를 하나로. 한글은 자모로 풀어 비슷하게 잘못 읽은 글자(압력계 → 알려겠)도 닮게 본다."""
    text = unicodedata.normalize("NFKD", html.unescape(_TAG.sub("", text))).translate(_SAME)
    return re.sub(r"[\s*`\\$_{}^]", "", text)


@dataclass
class Read:
    """모델이 읽은 칸 하나."""
    row: int
    column: int
    rows: int
    columns: int
    text: str


# ---------------------------------------------------------------- 모델의 답 → 칸

class _Html(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[list[tuple[str, int, int]]] = []
        self.cell: list[str] | None = None
        self.span = (1, 1)

    def _close(self) -> None:
        if self.cell is not None:
            if not self.rows:
                self.rows.append([])
            self.rows[-1].append(("".join(self.cell), *self.span))
            self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._close()
            self.rows.append([])
        elif tag in ("td", "th"):
            self._close()
            values = dict(attrs)
            self.cell = []
            self.span = tuple(max(1, min(60, int(value))) if (value := (values.get(name) or "1").strip()).isdigit() else 1 for name in ("rowspan", "colspan"))
        elif tag == "br" and self.cell is not None:
            self.cell.append("\n")

    def handle_endtag(self, tag):
        if tag in ("td", "th", "tr", "table"):
            self._close()

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


def _placed(rows: list[list[tuple[str, int, int]]]) -> list[Read]:
    taken: set[tuple[int, int]] = set()
    out = []
    for r, cells in enumerate(rows):
        c = 0
        for text, down, across in cells:
            while (r, c) in taken:
                c += 1
            down = min(down, len(rows) - r)
            taken.update((r + i, c + j) for i in range(down) for j in range(across))
            out.append(Read(r, c, down, across, text))
            c += across
    return out


def _otsl(text: str) -> list[Read]:
    parts = _OTSL.split(text)
    rows: list[list[tuple[str, str]]] = [[]]
    for tag, content in zip(parts[1::2], parts[2::2]):
        if tag == "nl":
            rows.append([])
        else:
            rows[-1].append((tag, content.strip()))
    out: list[Read] = []
    owner: dict[tuple[int, int], Read] = {}
    for r, cells in enumerate(row for row in rows if row):
        for c, (tag, content) in enumerate(cells):
            held = owner.get((r, c - 1)) if tag == "lcel" else owner.get((r - 1, c)) if tag in ("ucel", "xcel") else None
            if held is None:
                held = Read(r, c, 1, 1, content)
                out.append(held)
            held.rows, held.columns = max(held.rows, r - held.row + 1), max(held.columns, c - held.column + 1)
            owner[r, c] = held
    return out


def _piped(block: str) -> list[Read]:
    rows = [re.split(r"(?<!\\)\|", line.strip())[1:-1] for line in block.strip().split("\n")]
    return _placed([[(cell, 1, 1) for cell in row] for row in rows if not all(_RULE.fullmatch(cell) for cell in row)])


def read_table(answer: str) -> tuple[list[Read], str] | None:
    """모델의 답에 든 표 하나와 표 밖의 글. 표가 없거나 여럿이면(그 자리가 표 하나가 아니다) None."""
    if _OTSL.search(answer):
        return _tidy(_otsl(answer)), ""
    found = list(_TABLE.finditer(answer)) or list(_PIPES.finditer(answer))
    if len(found) != 1:
        return None
    block = found[0].group(0)
    if block.lstrip().startswith("|"):
        reads = _piped(block)
    else:
        parser = _Html()
        parser.feed(block)
        parser.close()
        reads = _placed(parser.rows)
    return _tidy(reads), answer[:found[0].start()] + "\n" + answer[found[0].end():]


def _tidy(reads: list[Read]) -> list[Read]:
    """글이 하나도 시작하지 않는 행과 열은 자리를 알 수 없어 뺀다."""
    held = [read for read in reads if key(read.text)]
    rows, columns = sorted({read.row for read in held}), sorted({read.column for read in held})

    def shrink(start: int, count: int, kept: list[int]) -> tuple[int, int]:
        inside = [at for at, number in enumerate(kept) if start <= number < start + count]
        return (inside[0], len(inside)) if inside else (0, 0)

    out = []
    for read in reads:
        (row, down), (column, across) = shrink(read.row, read.rows, rows), shrink(read.column, read.columns, columns)
        if down and across:
            out.append(Read(row, column, down, across, read.text))
    return out


# ---------------------------------------------------------------- 칸 ↔ 글자 층

def _apart(seen: Counter, wanted: Counter) -> int:
    """두 글에서 서로 짝이 없는 글자 수."""
    return seen.total() + wanted.total() - 2 * (seen & wanted).total()


def _cuts(lines: list[TextLine]) -> list[float]:
    """열 경계가 될 수 있는 가로 자리(낱말 가운데를 다르게 나누는 자리마다 하나). 많은 줄의 글을 가르는 자리는 뺀다."""
    words = [word for line in lines for word in line.words]
    middles = sorted((word.left + word.right) / 2 for word in words)
    out, last = [], None
    for left in sorted({round(word.left, 1) for word in words}):
        at = left - 0.05
        before = sum(1 for middle in middles if middle < at)
        crossed = sum(1 for word in words if word.left + 0.5 < at < word.right - 0.5)
        if 0 < before < len(middles) and before != last and crossed <= max(2, 0.3 * len(lines)):
            out.append(at)
            last = before
    return out


def _columns(lines: list[TextLine], reads: list[Read], count: int) -> list[float] | None:
    """열마다 모델이 읽은 글과 가장 잘 맞는 경계(안쪽 자리 count-1개)."""
    wanted = [Counter("".join(key(read.text) for read in reads if read.column == column and read.columns == 1)) for column in range(count)]
    cuts = [float("-inf"), *_cuts(lines), float("inf")]
    if len(cuts) < count + 1 or len(cuts) > 220:
        return None
    words = sorted(((word.left + word.right) / 2, key(word.text)) for line in lines for word in line.words)
    between: list[Counter] = []
    for a, b in zip(cuts, cuts[1:]):
        between.append(Counter("".join(text for middle, text in words if a <= middle < b)))
    costs: dict[int, tuple[float, tuple[int, ...]]] = {0: (0.0, ())}
    for column in range(count):
        after: dict[int, tuple[float, tuple[int, ...]]] = {}
        for start, (cost, chosen) in costs.items():
            held: Counter = Counter()
            for end in range(start + 1, len(cuts) - (count - column - 1)):
                held.update(between[end - 1])
                if held.total() > 2 * wanted[column].total() + 40:
                    break
                if column == count - 1 and end != len(cuts) - 1:
                    continue
                total = cost + _apart(held, wanted[column])
                if end not in after or total < after[end][0]:
                    after[end] = (total, (*chosen, end))
        costs = after
    if len(cuts) - 1 not in costs:
        return None
    return [cuts[at] for at in costs[len(cuts) - 1][1][:-1]]


def _rows(lines: list[TextLine], held: list[list[list[Word]]], owner: list[list[int]], reads: list[Read], outside: str) -> tuple[int, list[int]] | None:
    """줄을 행에 나눈 자리: (표의 첫 줄, 행마다 끝 줄). held: 줄마다 열마다 든 낱말. 모델이 표 밖의 글로 읽은 첫 줄·끝 줄은 뺀다."""
    texts = [["".join(key(word.text) for word in words) for words in line] for line in held]
    wanted = [Counter(key(read.text)) for read in reads]
    whole = ["".join(line) for line in texts]
    lead = 0
    while lead < len(whole) and whole[lead] and whole[lead] in outside:
        lead += 1
    tail = len(whole)
    while tail > lead and whole[tail - 1] and whole[tail - 1] in outside:
        tail -= 1

    def cost(row: int, start: int, end: int) -> float:
        total = 0
        for number in set(owner[row]):
            read = reads[number]
            seen = Counter("".join(texts[line][column] for line in range(start, end) for column in range(read.column, read.column + read.columns)))
            total += _apart(seen, wanted[number]) if read.rows == 1 else seen.total() - (seen & wanted[number]).total()
        return total

    steps = [max(below.base - above.base, 0.1) for above, below in zip(lines, lines[1:])]
    apart = [(step / min(steps) - 1) for step in steps]       # 같은 행의 줄은 가깝다. 글만으로 비기면 가까운 줄과 묶는다

    states: dict[int, tuple[float, tuple[int, ...]]] = {start: (0.0, (start,)) for start in range(0, lead + 1)}
    for row in range(len(owner)):
        after: dict[int, tuple[float, tuple[int, ...]]] = {}
        size = sum(wanted[number].total() for number in set(owner[row]))
        for start, (before, chosen) in states.items():
            for end in range(start + 1, min(len(held) - (len(owner) - row - 1), start + MAX_ROW_LINES) + 1):
                if end > start + 1 and sum(len(text) for text in whole[start:end]) > 2 * size + 20:
                    break
                total = before + cost(row, start, end) + sum(min(2 * apart[at], 4) for at in range(start, end - 1))
                if end not in after or total < after[end][0]:
                    after[end] = (total, (*chosen, end))
        states = after
    ends = [(total, chosen) for end, (total, chosen) in states.items() if end >= tail]
    if not ends:
        return None
    chosen = min(ends)[1]
    return chosen[0], list(chosen[1:])


def fit(answer: str, glyphs: list[Glyph]) -> Grid | None:
    """모델의 답을 그 자리의 글자에 맞춘 경계. 하나라도 맞지 않으면 None."""
    found = read_table(answer)
    if found is None or any(not glyph.upright for glyph in glyphs if not glyph.text.isspace()):
        return None
    reads, outside = found
    if not reads:
        return None
    height, width = max(read.row + read.rows for read in reads), max(read.column + read.columns for read in reads)
    lines = text_lines(glyphs)
    if width < 2 or height < 2 or not height <= len(lines) <= MAX_LINES:
        return None
    owner = [[-1] * width for _ in range(height)]
    for number, read in enumerate(reads):
        for row in range(read.row, read.row + read.rows):
            for column in range(read.column, read.column + read.columns):
                if owner[row][column] >= 0:
                    return None
                owner[row][column] = number
    for row in range(height):                          # 모델이 칸을 덜 적은 행은 빈 칸으로 채운다
        for column in range(width):
            if owner[row][column] < 0:
                owner[row][column] = len(reads)
                reads.append(Read(row, column, 1, 1, ""))
    cuts = _columns(lines, reads, width)
    if cuts is None:
        return None
    held = [[[] for _ in range(width)] for _ in lines]
    for line, cells in zip(lines, held):
        for word in line.words:
            cells[sum(1 for cut in cuts if cut <= (word.left + word.right) / 2)].append(word)
    ends = _rows(lines, held, owner, reads, key(outside))
    if ends is None:
        return None
    first, ends = ends
    seen: list[list[Word]] = [[] for _ in reads]
    stacked: list[list[str]] = [[] for _ in reads]         # 칸마다 줄로 나눈 글
    for line in range(first, ends[-1]):
        row = sum(1 for end in ends if end <= line)
        for column in range(width):
            seen[owner[row][column]] += held[line][column]
            if held[line][column]:
                stacked[owner[row][column]].append(" ".join(word.text for word in held[line][column]))
    if not _agree(reads, seen) or _joined_rows(reads, stacked):
        return None
    xs = _edges(reads, seen, width)
    if xs is None or any(_packed([words for read, words in zip(reads, seen) if read.column == column and read.columns == 1]) for column in range(width)):
        return None
    if _between_names(reads, seen, owner):
        return None
    middles = [(line.top + line.base) / 2 for line in lines]
    ys = [lines[first].top - 1.0, *((middles[end - 1] + middles[end]) / 2 for end in ends[:-1]), max(line.base for line in lines[first:ends[-1]]) + 1.0]
    if _listed(reads) or any(b <= a for a, b in zip(ys, ys[1:])) or _joined_columns(reads, height) or _parted_columns(reads, owner):
        return None
    return Grid(xs, ys, [Region(read.row, read.column, read.rows, read.columns) for read in reads], owner)


def _packed(cells: list[list[Word]]) -> bool:
    """두 열을 한 열로 읽은 답인지: 한 열의 여러 행에서 같은 자리가 넓게 비어 있거나, 띄어쓰기보다 넓게 벌어졌거나, 앞 글의 너비가 달라도(또는 앞 글이 없어도) 뒷 글이 늘 같은 자리에서 시작한다."""
    if packed_cells([[glyph for word in words for glyph in word.glyphs] for words in cells], (0.0, 0.0, 0.0, 0.0)) is not None:
        return True
    rows = [words for words in cells if words]
    wide = sum(1 for words in rows if any(word.left - before.right > WIDE * word.glyphs[0].size for before, word in zip(words, words[1:])))
    if wide >= 2 and wide >= 0.3 * sum(1 for words in rows if len(words) > 1):
        return True
    for left in {round(word.left) for words in rows for before, word in zip(words, words[1:]) if word.left > before.right}:
        parted = [words for words in rows if len(words) > 1 and words[0].left < left - 1]
        found = [(round(before.right - words[0].left), word.text) for words in parted for before, word in zip(words, words[1:])
                 if abs(word.left - left) <= 1 and word.left > before.right]
        alone = sum(1 for words in rows if abs(words[0].left - left) <= 1)
        if len(found) >= 0.8 * len(parted) and len(found) + alone >= 3 and (alone or len({width for width, _ in found}) > 1) \
                and len({text for _, text in found}) > 1 and not all(UNIT.fullmatch(text) for _, text in found):
            return True
    return False


def _joined_rows(reads: list[Read], stacked: list[list[str]]) -> bool:
    """두 행을 한 행으로 읽은 답인지: 한 칸에 모양이 같은 값(번호·날짜·수치)이나, 같은 열의 다른 행에 홀로 있는 값이 줄마다 하나씩 있다.
    칸 너비 때문에 바뀐 글은 두 줄의 모양이 다르다."""
    alone: dict[int, Counter] = {}
    for read, lines in zip(reads, stacked):
        if len(lines) == 1:
            alone.setdefault(read.column, Counter())[lines[0]] += 1
    for read, lines in zip(reads, stacked):
        if read.rows == 1 and len(lines) > 1:
            shapes = {_shape(line) for line in lines}
            if len(shapes) == 1 and "9" in next(iter(shapes)) or all(alone.get(read.column, Counter())[line] for line in lines):
                return True
    return False


def _joined_columns(reads: list[Read], height: int) -> bool:
    """머리글은 나뉘었는데 아래 행마다 두 열을 한 칸으로 읽었는지. 붙어 보이는 두 열(오른쪽 맞춤 숫자와 왼쪽 맞춤 글)을 나누지 못한 답이다.
    머리글의 묶음 이름, 첫 열부터 걸친 이름(합계), 전체 너비 줄은 정상적인 병합이다."""
    plain = [row for row in range(height) if all(read.columns == 1 for read in reads if read.row == row)]
    start = plain[0] if plain else height
    return any(read.columns > 1 and read.row > start and read.column > 0 for read in reads)


def _listed(reads: list[Read]) -> bool:
    """한 행의 여러 칸에 줄을 나눈 목록이 나란히 있는지. 어느 줄끼리 짝인지는 모델의 답에도 없어 사람이 봐야 한다."""
    rows = Counter(read.row for read in reads if read.rows == 1 and len([line for line in read.text.split("\n") if line.strip()]) > 1)
    return any(count > 1 for count in rows.values())


def _between_names(reads: list[Read], seen: list[list[Word]], owner: list[list[int]]) -> bool:
    """머리글만 있고 값이 없는 열 쪽으로, 제 머리글과 겹치지 않게 놓인 값이 있는지. 맞춤이 다르면 옆 열의 값일 수 있어(번호는 오른쪽, 머리글은 왼쪽)
    모델이 가까운 머리글을 골라도 믿을 수 없다."""
    width = len(owner[0])
    names = [seen[owner[0][column]] if reads[owner[0][column]].columns == 1 and reads[owner[0][column]].rows == 1 else [] for column in range(width)]
    bodies = [[seen[number] for number in dict.fromkeys(row[column] for row in owner[1:]) if seen[number] and reads[number].columns == 1] for column in range(width)]
    for column, (name, body) in enumerate(zip(names, bodies)):
        for beside, step in ((column - 1, -1), (column + 1, 1)):
            if name and 0 <= beside < width and names[beside] and not bodies[beside]:
                left, right = min(word.left for word in name), max(word.right for word in name)
                if any(max(word.right for word in words) <= left if step < 0 else min(word.left for word in words) >= right for words in body):
                    return True
    return False


def _parted_columns(reads: list[Read], owner: list[list[int]]) -> bool:
    """한 열의 머리글과 값을 이웃한 두 열로 갈라 읽었는지: 값만 있는 열 옆에 머리글만 있는 열이 있다(맞춤이 서로 다른 열에서 생긴다)."""
    filled = [[bool(key(reads[number].text)) for number in row] for row in owner]
    named = [full and reads[number].columns == 1 for full, number in zip(filled[0], owner[0])]
    valued = [any(row[column] for row in filled[1:]) for column in range(len(owner[0]))]
    bare = [not named[column] and valued[column] for column in range(len(named))]
    empty = [named[column] and not valued[column] for column in range(len(named))]
    return any(bare[a] and empty[a + 1] or empty[a] and bare[a + 1] for a in range(len(named) - 1))


def _agree(reads: list[Read], seen: list[list[Word]]) -> bool:
    same = total = 0.0
    off = 0
    for read, words in zip(reads, seen):
        wanted, text = key(read.text), key("".join(word.text for word in words))
        if bool(wanted) != bool(text):
            return False
        if not wanted:
            continue
        alike = 1.0 if wanted == text else SequenceMatcher(None, wanted, text, autojunk=False).ratio()
        if alike < CELL_ALIKE[len(wanted) > SHORT] and len(wanted) > 3:
            return False
        off += abs(len(wanted) - len(text)) > max(2.0, LONGER * len(wanted))
        same += alike * (len(wanted) + len(text))
        total += len(wanted) + len(text)
    return total > 0 and same >= ALIKE * total and off <= 0.02 * len(reads)


def _edges(reads: list[Read], seen: list[list[Word]], width: int) -> list[float] | None:
    """열 경계. 이웃한 열의 글이 가로로 겹치면 None."""
    reach: list[list[float]] = [[float("inf"), float("-inf")] for _ in range(width)]
    for read, words in zip(reads, seen):
        if read.columns == 1:
            for word in words:
                reach[read.column] = [min(reach[read.column][0], word.left), max(reach[read.column][1], word.right)]
    if any(left > right for left, right in reach) or any(b[0] < a[1] - 0.5 for a, b in zip(reach, reach[1:])):
        return None
    every = [word for words in seen for word in words]
    return [min(word.left for word in every) - 1.0, *((a[1] + b[0]) / 2 for a, b in zip(reach, reach[1:])), max(word.right for word in every) + 1.0]


# ---------------------------------------------------------------- 실행의 판정 근거

def as_dict(grid: Grid) -> dict:
    """실행의 근거에 남길 경계. 원본 글자를 읽을 때도 같은 경계로 읽는다."""
    return {"xs": [round(x, 2) for x in grid.xs], "ys": [round(y, 2) for y in grid.ys],
            "spans": [[region.row, region.column, region.rows, region.columns] for region in grid.regions if region.rows > 1 or region.columns > 1]}


def from_dict(data: dict) -> Grid | None:
    xs, ys = [float(x) for x in data.get("xs") or []], [float(y) for y in data.get("ys") or []]
    height, width = len(ys) - 1, len(xs) - 1
    if height < 1 or width < 1:
        return None
    regions = [Region(*map(int, span)) for span in data.get("spans") or []]
    owner = [[-1] * width for _ in range(height)]
    for number, region in enumerate(regions):
        for row in range(region.row, min(region.row + region.rows, height)):
            for column in range(region.column, min(region.column + region.columns, width)):
                owner[row][column] = number
    for row in range(height):
        for column in range(width):
            if owner[row][column] < 0:
                owner[row][column] = len(regions)
                regions.append(Region(row, column, 1, 1))
    return Grid(xs, ys, regions, owner)
