"""PDF 한 쪽의 글자 층을 화면에 보이는 글과 표로 읽는다(pypdfium2 글자 좌표, 모델 없음). 파서와 원본 글자(자동 대조)가 같이 쓴다.

- 글자마다 자리·크기를 읽어 작게 올려·내려 쓴 숫자를 위·아래첨자로 적는다(10⁶, H₂O).
- 한 줄 안에서 글꼴이 바뀌어 저장 순서가 섞인 글자는 화면 자리(왼쪽부터)로 다시 놓는다.
- 줄 끝 붙임표는 남긴다(SE-⏎HPLC → SE-HPLC). PDFium은 이 자리를 '낱말이 이어짐' 표시로 바꿔 붙임표가 없어진다.
- 괘선으로 그린 표는 칸으로 읽는다(pdf_rulings). 세로로 병합한 칸의 값은 행마다 적고, 가로로 병합한 칸은 맨 왼쪽 칸에 적는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import re

from app.pdf_layers import PageLayers, hidden_chars, symbol_chars
from app.pdf_rulings import Box, Grid, Region, Rulings, bands, collect, drawing, grids
from app.textnorm import to_script

SMALLER = 0.82            # 옆 글자보다 이 비율 이하로 작아야 첨자
RAISED = (0.15, 0.78)     # 옆 글자 크기에 견준 올림 폭(더 높으면 윗주·윗줄)
LOWERED = (0.04, 0.45)
PAGE_FRAME = 0.35         # 쪽 높이의 이 비율을 넘는 전체 너비 칸은 표의 칸이 아니라 쪽 테두리 안 본문
_HANGUL = re.compile(r"[가-힣一-鿿]")
_LATIN = re.compile(r"[0-9A-Za-z)%]")


@dataclass(slots=True)
class Glyph:
    index: int
    text: str
    left: float
    top: float      # 글자 몸통(기준선 위 0.7em)의 위
    right: float
    base: float     # 기준선
    size: float
    upright: bool
    beside: Glyph | None = None  # 첨자가 붙은 글자(칸은 그 글자를 따른다: 첫 행 위첨자는 윗선에 걸친다)

    @property
    def middle(self) -> tuple[float, float]:
        level = self.beside or self
        return (self.left + self.right) / 2, (level.top + level.base) / 2


@dataclass
class Table:
    rows: list[list[str]]
    box: Box
    xs: list[float]                               # 열 경계(이웃 쪽 표와 같은 표인지 볼 때)
    merged: list[list[bool]] = field(default_factory=list)  # 세로로 병합한 칸인지(rows와 같은 자리)


@dataclass
class PageText:
    blocks: list[str | Table]
    removed: dict[str, str]
    page_box: Box
    drawing: tuple[Rulings, list] | None = None  # 쪽에 그린 선과 보이는 글자의 줄(도식의 연결을 읽는 pdf_links가 쓴다)

    @property
    def tables(self) -> list[Table]:
        return [block for block in self.blocks if isinstance(block, Table)]

    @property
    def text(self) -> str:
        """표를 행 글자로 편 쪽 글."""
        return "\n".join(block if isinstance(block, str) else "\n".join(" | ".join(row) for row in block.rows) for block in self.blocks)


# ---------------------------------------------------------------- 글자 읽기

def _direction(a: float, b: float) -> int:
    """글이 나아가는 방향(쪽 좌표): 0 오른쪽, 1 위, 2 왼쪽, 3 아래. 기울어진 글은 -1."""
    length = math.hypot(a, b)
    if length < 1e-6:
        return 0
    for direction, (x, y) in enumerate(((1, 0), (0, 1), (-1, 0), (0, -1))):
        if (a * x + b * y) / length > 0.995:
            return direction
    return -1


_TURNS = (lambda x, y: (x, -y), lambda x, y: (y, x), lambda x, y: (-x, y), lambda x, y: (-y, -x))


class _Chars:
    """쪽의 글자를 저장 순서대로 읽는다. lines: PDFium이 나눈 줄마다 (글자 번호, 글자, Glyph 또는 None(만들어 넣은 공백))."""

    def __init__(self, textpage):
        import ctypes
        import pypdfium2.raw as raw
        from app.pdf_layers import _handle
        handle, count = textpage.raw, textpage.count_chars()
        matrix, rect = raw.FS_MATRIX(), raw.FS_RECTF()
        objects: dict[int, tuple] = {}
        found: list[tuple] = []
        votes = [0, 0, 0, 0]
        lead = 0
        for index in range(count):
            code = raw.FPDFText_GetUnicode(handle, index)
            if 0xD800 <= code < 0xDC00:
                lead = code
                continue
            if 0xDC00 <= code < 0xE000:
                code = 0x10000 + ((lead - 0xD800) << 10) + (code - 0xDC00) if lead else 0xFFFD
            lead = 0
            if code == 0:
                continue
            char = chr(code)
            if code in (0x02, 0xFFFE) and raw.FPDFText_IsHyphen(handle, index):
                char = "-"
            address = _handle(raw.FPDFText_GetTextObject(handle, index))
            if address is None or char in "\r\n":
                found.append((index, char, None))
                continue
            facts = objects.get(address)
            if facts is None:
                raw.FPDFText_GetMatrix(handle, index, matrix)
                direction = _direction(matrix.a, matrix.b)
                facts = objects[address] = (raw.FPDFText_GetFontSize(handle, index) * math.hypot(matrix.c, matrix.d), matrix.e, matrix.f, direction)
            raw.FPDFText_GetLooseCharBox(handle, index, ctypes.byref(rect))
            if facts[3] >= 0 and not char.isspace():
                votes[facts[3]] += 1
            found.append((index, char, (facts, rect.left, rect.bottom, rect.right, rect.top)))
        self.direction = votes.index(max(votes))
        self.turn = turn = _TURNS[self.direction]
        self.lines: list[list[tuple[int, str, Glyph | None]]] = [[]]
        for index, char, placed in found:
            if placed is None:
                if char == "\n":
                    self.lines.append([])
                elif char != "\r":
                    self.lines[-1].append((index, char, None))
                continue
            (size, e, f, direction), left, bottom, right, top = placed
            (x0, y0), (x1, y1) = turn(left, bottom), turn(right, top)
            base = turn(e, f)[1]
            low, high = min(y0, y1), max(y0, y1)
            if direction != self.direction or not low - size <= base <= high + size:
                size = size if size > 0 else high - low
                base = high
            size = size if size > 0 else high - low
            self.lines[-1].append((index, char, Glyph(index, char, min(x0, x1), base - 0.7 * size, max(x0, x1), base, size, direction == self.direction)))

        self.lines, self.numbers = _whole_lines(self.lines)
        for line in self.lines:
            near = None
            for _, _, glyph in line:
                if glyph is None or glyph.text.isspace():
                    continue
                if near is not None and glyph.left - near.right < 4 * near.size and _offset(glyph, near):
                    glyph.beside = near
                else:
                    near = glyph

    def glyphs(self):
        return (glyph for line in self.lines for _, _, glyph in line if glyph is not None)


# ---------------------------------------------------------------- 줄

def _offset(glyph: Glyph, near: Glyph) -> str | None:
    """near 옆에서 작게 올려 쓴 글자면 'sup', 내려 쓴 글자면 'sub'."""
    if glyph.size > SMALLER * near.size or not glyph.upright or not near.upright:
        return None
    lift = (near.base - glyph.base) / near.size
    if RAISED[0] <= lift <= RAISED[1]:
        return "sup"
    if LOWERED[0] <= -lift <= LOWERED[1]:
        return "sub"
    return None


def _scripts(line: list[Glyph]) -> dict[int, str]:
    """왼쪽부터 놓인 한 줄의 글자 → 첨자로 바꿔 적을 글자 {글자 번호: 유니코드 첨자}."""
    kinds: list[str | None] = [None] * len(line)

    def sweep(order) -> None:
        near = previous = None
        for i in order:
            glyph = line[i]
            if glyph.text.isspace():
                continue
            if previous is not None and max(glyph.left - previous.right, previous.left - glyph.right) > 0.6 * max(glyph.size, near.size):
                near = None  # 떨어진 글은 첨자가 붙은 글이 아니다
            kind = _offset(glyph, near) if near is not None else None
            if kind is None:
                near = glyph
            elif kinds[i] is None:
                kinds[i] = kind
            previous = glyph

    sweep(range(len(line)))
    if any(a.size < SMALLER * b.size for a, b in zip(line, line[1:])):
        sweep(range(len(line) - 1, -1, -1))  # 줄 첫머리 첨자(¹⁾ 주석, ³H)는 오른쪽 글자에 견준다
    out: dict[int, str] = {}
    start = 0
    while start < len(line):
        end = start + 1
        if kinds[start] is not None:
            while end < len(line) and kinds[end] == kinds[start]:
                end += 1
            body = "".join(glyph.text for glyph in line[start:end])
            shown = to_script(body, kinds[start])
            if shown is None and kinds[start] == "sup" and body in ("o", "O") and end < len(line) and line[end].text in "CF":
                shown = "°"
            if shown is not None and len(shown) == end - start:
                out.update({glyph.index: char for glyph, char in zip(line[start:end], shown)})
        start = end
    return out


def _stacked(line: list[Glyph]) -> list[Glyph]:
    """위·아래첨자를 겹쳐 쓴 자리(SO₄²⁻)는 아래첨자를 먼저 적는다."""
    out: list[Glyph] = []
    near = None
    i = 0
    while i < len(line):
        if near is None or _offset(line[i], near) is None:
            near = line[i] if not line[i].text.isspace() else near
            out.append(line[i])
            i += 1
            continue
        end = i
        while end < len(line) and _offset(line[end], near) is not None:
            end += 1
        group = line[i:end]
        low, high = [g for g in group if g.base > near.base], [g for g in group if g.base <= near.base]
        stacked = low and high and min(g.left for g in high) < max(g.right for g in low) - 0.5 and min(g.left for g in low) < max(g.right for g in high) - 0.5
        out += low + high if stacked else group
        i = end
    return out


def _shared(a: Glyph, b: Glyph) -> float:
    """두 글자 몸통이 위아래로 겹친 비율(작은 쪽 기준). 줄이 다르면 0에 가깝다."""
    return (min(a.base, b.base) - max(a.top, b.top)) / max(min(a.base - a.top, b.base - b.top), 1e-6)


def _same_line(a: Glyph, b: Glyph) -> bool:
    return _shared(a, b) >= 0.3


def _visual_lines(glyphs: list[Glyph]) -> list[list[Glyph]]:
    """글자를 화면의 줄로 묶어 위에서 아래로, 줄 안은 왼쪽부터 놓는다."""
    lines: list[list[Glyph]] = []
    for glyph in sorted(glyphs, key=lambda g: (-round(g.size, 1), g.index)):
        best = None
        for line in lines:
            if _same_line(line[0], glyph) and (best is None or _shared(line[0], glyph) > _shared(best[0], glyph)):
                best = line
        if best is None:
            lines.append([glyph])
        else:
            best.append(glyph)
    lines.sort(key=lambda line: line[0].base)
    return [_stacked(sorted(line, key=lambda g: (g.left, g.index))) for line in lines]


def _spacing(a: Glyph, b: Glyph) -> bool:
    """한글과 영문·숫자가 만나는 자리의 좁은 틈(글자 크기의 1/4쯤)인지."""
    mixed = _HANGUL.match(a.text) and _LATIN.match(b.text) or _LATIN.match(a.text) and _HANGUL.match(b.text)
    return bool(mixed) and -0.1 <= (b.left - a.right) / max(a.size, b.size, 1e-6) <= 0.32


class _Writer:
    """놓인 글자를 글로 적는다. spaced: PDFium이 낱말 사이에 공백을 만들어 넣은 자리 {뒤 글자 번호: 앞 글자 번호}.
    ending: 줄 끝에 저장된 공백 글자의 번호."""

    def __init__(self, symbols: dict[int, str], lines: list):
        self.symbols = symbols
        self.spaced: dict[int, int] = {}
        self.tight: set[int] = set()  # 한글과 영문·숫자 사이를 조판이 살짝 띄운 자리의 뒤 글자(공백이 아니다: 2027년)
        self.ending: set[int] = set()
        stores_spaces = any(glyph is not None and char == " " for line in lines for _, char, glyph in line)
        for line in lines:
            before, gap = None, False
            for index, char, glyph in line:
                if glyph is None:
                    gap = gap or char.isspace()
                    continue
                if gap and before is not None:
                    if stores_spaces and _spacing(before, glyph):
                        self.tight.add(index)
                    else:
                        self.spaced[index] = before.index
                before, gap = glyph, False
            if len(line) > 1 and line[-1][2] is not None and line[-1][1].isspace():
                self.ending.add(line[-1][0])
        widths = sorted((glyph.right - glyph.left) / glyph.size for line in lines for _, char, glyph in line
                        if glyph is not None and char == " " and glyph.right - glyph.left > 0.05 * glyph.size)
        self.space = widths[len(widths) // 2] if widths else 0.35  # 공백 폭(글자 크기에 견준 비율)
        self.by_word = False  # 낱말 단위로 줄을 바꾸는 문서인지(_wrapping)

    def line(self, line: list[Glyph]) -> str:
        shown = _scripts(line)
        out, previous = "", None
        for glyph in line:
            if glyph.text.isspace() and glyph.right - glyph.left < 0.05 * glyph.size:
                continue  # 폭 없는 공백: 글자 사이가 떨어져 있는지로 정한다
            if previous is not None and not glyph.text.isspace() and not previous.text.isspace():
                apart = glyph.left - previous.right
                if self.spaced.get(glyph.index) == previous.index or glyph.index != previous.index + 1 and glyph.index not in self.tight and apart > 0.22 * max(glyph.size, previous.size):
                    out += " "
            out += self.symbols.get(glyph.index) or shown.get(glyph.index) or glyph.text
            previous = glyph
        return " ".join(out.split())


# ---------------------------------------------------------------- 표 칸

@dataclass
class _CellLine:
    text: str
    left: float
    right: float
    first: float     # 첫 글자 폭
    head: float      # 첫 낱말 폭
    tail: float      # 마지막 낱말 폭
    spaced: bool     # 줄 끝에 공백 글자가 저장되어 있음(낱말 사이에서 줄이 바뀜)
    size: float


def _cell_lines(glyphs: list[Glyph], writer: _Writer) -> list[_CellLine]:
    out = []
    for line in _visual_lines(glyphs):
        solid = [glyph for glyph in line if not glyph.text.isspace()]
        if not solid:
            continue
        text = writer.line(line)
        starts = [solid[0]] + [glyph for previous, glyph in zip(solid, solid[1:])
                               if glyph.index in writer.spaced or glyph.index != previous.index + 1]
        head = max((glyph.right for glyph in solid if len(starts) == 1 or glyph.left < starts[1].left), default=solid[0].right)
        out.append(_CellLine(text, solid[0].left, solid[-1].right, solid[0].right - solid[0].left, head - solid[0].left,
                             solid[-1].right - starts[-1].left, line[-1].text.isspace() or solid[-1].index + 1 in writer.ending, max(glyph.size for glyph in solid)))
    return out


def _inner(lines: list[_CellLine], box: Box) -> float:
    """칸 안쪽 여백을 뺀 폭. 여백은 글이 칸 옆면에 가장 가까이 간 거리로 본다."""
    margin = min(max(min(min(line.left - box[0], box[2] - line.right) for line in lines), 0.5), 8.0)
    return box[2] - box[0] - 2 * margin


def _wrapping(cells: list[tuple[list[_CellLine], Box]], space: float) -> bool:
    """이 쪽의 칸들이 한글을 낱말 단위로 줄바꿈했는지. 공백과 글자 하나가 더 들어갈 자리가 있는데 줄을 바꿨으면 낱말 단위다.
    그런 곳 없이 줄바꿈이 여럿이면 글자 단위로 본다."""
    breaks = 0
    for lines, box in cells:
        inner = _inner(lines, box) if len(lines) > 1 else 0.0
        for line, following in zip(lines, lines[1:]):
            room = inner - (line.right - line.left)
            if not _HANGUL.match(following.text) or room >= following.head + space * following.size:
                continue
            breaks += 1
            if room > following.first + space * following.size + 0.5:
                return True
    return breaks < 4


def _join(lines: list[_CellLine], box: Box, writer: _Writer) -> str:
    """칸 너비 때문에 나뉜 줄을 잇는다: 낱말 가운데에서 끊긴 줄은 붙이고 나머지는 한 칸 띄운다.
    줄 끝에 공백 글자가 저장되어 있으면 그 공백으로, 없으면 칸 너비와 낱말 폭으로 정한다."""
    if not lines:
        return ""
    if len(lines) > 1 and all(len(line.text) == 1 for line in lines):
        return "".join(line.text for line in lines)  # 좁은 칸에 세로로 쓴 이름
    out = lines[0].text
    inner = _inner(lines, box)
    loose = any(re.search(r"\d,\s", line.text) for line in lines)
    for previous, line in zip(lines, lines[1:]):
        a, b = previous.text, line.text
        full = inner - (previous.right - previous.left) < line.first + 0.15
        if previous.spaced:
            glue = False
        elif re.search(r"[0-9A-Za-z가-힣)][-/~∼～(]$", a) or b[0] in "),.%℃" or (a[-1] == "," and b[0].isdigit() and a[-2:-1].isdigit() and not loose):
            glue = True
        elif a[-1].isascii() and a[-1].isalpha() and b[0].isascii() and b[0].isalpha() or a[-1].isdigit() and b[0].isdigit():
            glue = full and " " not in a and previous.right - previous.left > 0.6 * inner
        elif _HANGUL.match(b[0]) and (_HANGUL.match(a[-1]) or a[-1].isdigit()) or b[0] == "(" and _HANGUL.match(a[-1]):
            glue = full and (not writer.by_word or len(a) <= 3 and previous.tail + line.head > inner)
        else:
            glue = False
        out += b if glue else " " + b
    return out


# ---------------------------------------------------------------- 표

def _inside(inner: Box, outer: Box) -> bool:
    return inner[0] >= outer[0] - 1 and inner[1] >= outer[1] - 1 and inner[2] <= outer[2] + 1 and inner[3] <= outer[3] + 1


def _grid_cells(grid: Grid, others: list[Grid], glyphs: list[Glyph], page_height: float) -> tuple[set[int], dict[int, list[Glyph]]]:
    """(표에서 뺀 칸, 칸마다 놓인 글자). 쪽 테두리처럼 본문을 담은 전체 너비 칸은 표에서 뺀다."""
    width = len(grid.xs) - 1
    released: set[int] = set()
    for number, region in enumerate(grid.regions):
        if region.columns == width:
            box = grid.region_box(region)
            if box[3] - box[1] > PAGE_FRAME * page_height or any(len(other.xs) > 2 and _inside(other.box, box) for other in others):
                released.add(number)
    cells: dict[int, list[Glyph]] = {}
    for glyph in glyphs:
        number = grid.region_at(*glyph.middle)
        if number is not None and number not in released:
            cells.setdefault(number, []).append(glyph)
    return released, cells


def _read_grid(grid: Grid, released: set[int], cells: dict[int, list[Glyph]], writer: _Writer) -> list[tuple[Table, set[int]]]:
    """격자 하나 → 표들과 그 표가 쓴 글자 번호. 표에서 뺀 전체 너비 칸의 위·아래는 서로 다른 표다."""
    cut = {row for number in released for row in range(grid.regions[number].row, grid.regions[number].row + grid.regions[number].rows)}
    parts: list[list[int]] = []
    for row in range(len(grid.ys) - 1):
        if row in cut:
            continue
        if parts and parts[-1][-1] == row - 1:
            parts[-1].append(row)
        else:
            parts.append([row])
    placed = {glyph.index: number for number, members in cells.items() for glyph in members}
    out = []
    for rows in parts:
        table = _part(grid, rows, cells, placed, writer)
        if table is not None:
            out.append(table)
    return out


def _part(grid: Grid, rows: list[int], cells: dict[int, list[Glyph]], placed: dict[int, int], writer: _Writer) -> tuple[Table, set[int]] | None:
    numbers = sorted({number for row in rows for number in grid.owner[row]})
    regions: dict[int, Region] = {number: grid.regions[number] for number in numbers}
    columns = sorted({region.column for region in regions.values()})
    kept = sorted({region.row for region in regions.values()})
    filled = [number for number in numbers if any(not glyph.text.isspace() for glyph in cells.get(number, ()))]
    if len(columns) < 2 or len(filled) < 2:
        return None
    members = [glyph for number in filled for glyph in cells[number]]
    if not members or _crossed(members, placed, regions, writer):
        return None
    texts: dict[int, str] = {}
    for number in filled:
        turned = sorted((g for g in cells[number] if not g.upright), key=lambda g: g.index)
        lines = _cell_lines([g for g in cells[number] if g.upright], writer)
        texts[number] = " ".join(part for part in (_join(lines, grid.region_box(regions[number]), writer), _turned(turned, writer)) if part)
    body = [[texts.get(grid.owner[row][column], "") if regions[grid.owner[row][column]].column == column else "" for column in columns] for row in kept]
    table = Table(body, (grid.xs[0], grid.ys[rows[0]], grid.xs[-1], grid.ys[rows[-1] + 1]), [*(grid.xs[column] for column in columns), grid.xs[-1]],
                  [[sum(1 for at in kept if grid.owner[at][column] == grid.owner[row][column]) > 1 for column in columns] for row in kept])
    return table, {glyph.index for glyph in members}


def _turned(glyphs: list[Glyph], writer: _Writer) -> str:
    """돌려 쓴 글은 저장 순서대로 읽는다."""
    out, previous = "", None
    for glyph in glyphs:
        if previous is not None and (glyph.index in writer.spaced or glyph.index != previous.index + 1):
            out += " "
        out += writer.symbols.get(glyph.index) or glyph.text
        previous = glyph
    return " ".join(out.split())


def _crossed(members: list[Glyph], placed: dict[int, int], regions: dict[int, Region], writer: _Writer) -> bool:
    """붙어 있는 글자가 세로선을 넘나들면 표가 아니라 도형·차트 위의 글이다."""
    by_index = {glyph.index: glyph for glyph in members}
    pairs = crossing = 0
    for glyph in members:
        following = by_index.get(glyph.index + 1)
        if following is None or following.index in writer.spaced or glyph.text.isspace() or following.text.isspace() or not _same_line(glyph, following):
            continue
        pairs += 1
        here, there = regions.get(placed[glyph.index]), regions.get(placed[following.index])
        if here is not there and following.left - glyph.right < 0.15 * glyph.size and following.left >= glyph.left:
            crossing += 1
    return crossing > 0.03 * pairs


def _read_bands(left: float, right: float, ys: list[float], glyphs: list[Glyph], writer: _Writer) -> list[tuple[Table, set[int]]]:
    """가로선만 나란한 표들. 선 사이 띠마다 글이 여러 묶음으로 떨어져 있는지 보고, 그런 띠가 둘 이상 이어지는 곳을 표로 읽는다."""
    inside = [g for g in glyphs if left - 2 <= g.middle[0] <= right + 2 and ys[0] <= g.middle[1] <= ys[-1] and g.upright and not g.text.isspace()]
    lines: list[list[list[list[Glyph]]]] = [[] for _ in ys[1:]]   # 띠마다 줄 → 떨어진 글 묶음들
    for line in _visual_lines(inside):
        chunks = [[line[0]]]
        for previous, glyph in zip(line, line[1:]):
            if glyph.left - max(g.right for g in chunks[-1]) > max(5.0, 0.8 * glyph.size):
                chunks.append([])
            chunks[-1].append(glyph)
        lines[min(sum(1 for y in ys[1:-1] if y <= line[0].middle[1]), len(lines) - 1)].append(chunks)
    found, start = [], 0
    while start < len(lines):
        end = start
        while end < len(lines) and _tabular(lines[end]):
            end += 1
        if end - start >= 2:
            table = _band_table(left, right, ys[start:end + 1], lines[start:end], writer)
            if table is not None:
                found.append(table)
        start = max(end, start + 1)
    return found


def _tabular(lines: list[list[list[Glyph]]]) -> bool:
    """떨어진 짧은 글 묶음이 여럿인 줄이 대부분인 띠(두 단 본문처럼 묶음마다 글이 길면 아니다)."""
    several = [chunks for chunks in lines if len(chunks) > 1]
    long = sum(1 for chunks in several if sum(len(chunk) for chunk in chunks) / len(chunks) > 30)
    return bool(several) and len(several) >= 0.5 * len(lines) and long <= 0.4 * len(several)


def _band_table(left: float, right: float, ys: list[float], bands_: list[list[list[list[Glyph]]]], writer: _Writer) -> tuple[Table, set[int]] | None:
    """모든 줄에서 비어 있는 세로 띠를 열 경계로 본다. 첫 열이 빈 줄은 위 행에 이어지는 글이다."""
    lines = [(band, chunks) for band, group in enumerate(bands_) for chunks in group]
    several = [chunks for _, chunks in lines if len(chunks) > 1]
    spans = sorted((min(g.left for g in chunk), max(g.right for g in chunk)) for chunks in several for chunk in chunks)
    merged = [list(spans[0])]
    for start, end in spans[1:]:
        if start - merged[-1][1] < 4.0:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    if len(merged) < 2:
        return None
    edges = [left, *((a[1] + b[0]) / 2 for a, b in zip(merged, merged[1:])), right]
    column = lambda glyph: min(max(sum(1 for edge in edges[1:-1] if glyph.middle[0] > edge), 0), len(edges) - 2)  # noqa: E731
    rows: list[tuple[int, list[list[str]]]] = []
    for band, chunks in lines:
        cells: list[list[Glyph]] = [[] for _ in merged]
        for chunk in chunks:
            for glyph in chunk:
                cells[column(chunk[0])].append(glyph)
        texts = [writer.line(cell) if cell else "" for cell in cells]
        if rows and rows[-1][0] == band and not texts[0]:
            for into, text in zip(rows[-1][1], texts):  # 첫 열이 빈 줄: 위 행이 이어진다
                if text:
                    into.append(text)
        else:
            rows.append((band, [[text] if text else [] for text in texts]))
    body = [[" ".join(cell) for cell in cells] for _, cells in rows]
    if len(body) < 2 or any(sum(1 for row in body if row[at]) < 2 for at in range(len(merged))):
        return None
    return Table(body, (left, ys[0], right, ys[-1]), edges), {glyph.index for _, chunks in lines for chunk in chunks for glyph in chunk}


# ---------------------------------------------------------------- 쪽

def _reordered(line: list[tuple[int, str, Glyph | None]]) -> list[Glyph] | None:
    """한 줄인데 저장 순서가 화면 순서(왼쪽부터)와 다르면 화면 순서로 놓은 글자. 아니면 None."""
    glyphs = [glyph for _, _, glyph in line if glyph is not None]
    solid = [glyph for glyph in glyphs if not glyph.text.isspace()]
    if len(solid) < 2 or not any(b.left < a.left - 0.3 * min(a.size, b.size) for a, b in zip(solid, solid[1:])):
        return None
    largest = max(solid, key=lambda g: g.size)
    if not all(glyph.upright and _same_line(largest, glyph) for glyph in solid):
        return None
    return _stacked(sorted(glyphs, key=lambda g: (g.left, g.index)))


def _whole_lines(lines):
    """첨자·다른 글꼴 때문에 PDFium이 둘로 나눈 같은 화면 줄을 잇는다(SO₄²⁻의 '2-'가 다음 줄로 떨어진다)."""
    out: list[list[tuple[int, str, Glyph | None]]] = []
    numbers: list[int] = []  # 이은 줄 → PDFium 줄 번호
    for number, line in enumerate(lines):
        solid = [glyph for _, _, glyph in line if glyph is not None and not glyph.text.isspace()]
        if out and solid:
            before = [glyph for _, _, glyph in out[-1] if glyph is not None and not glyph.text.isspace()]
            if before and _continues(before, solid):
                out[-1] = out[-1] + line
                continue
        out.append(line)
        numbers.append(number)
    return out, numbers


def _continues(before: list[Glyph], after: list[Glyph]) -> bool:
    largest = max(before + after, key=lambda g: g.size)
    if not all(glyph.upright and _same_line(largest, glyph) for glyph in before + after):
        return False
    left, right = (min(g.left for g in before), max(g.right for g in before)), (min(g.left for g in after), max(g.right for g in after))
    return max(left[0], right[0]) - min(left[1], right[1]) < 0.6 * largest.size


def read_page(page, textpage, layers: PageLayers | None, *, keep_covered: bool = False, keep_outside: bool = False, tables: bool = True,
              columns: tuple[int, int] | None = None) -> PageText:
    """화면에 보이는 글자 층을 글과 표로 읽는다. CropBox 밖 글자와 가린 글자는 빼서 removed에 남긴다(파싱 설정 pdf_cropped·pdf_covered).
    tables=False면 표도 줄 글자로 둔다(파싱 설정 pdf_tables=lines, 표를 칸으로 읽기 전 실행의 대조).
    columns: 오른쪽 단이 먼저 저장된 쪽의 (오른쪽 단 첫 줄, 왼쪽 단 첫 줄). 왼쪽 단부터 적는다."""
    chars = _Chars(textpage)
    cut = hidden_chars(page, textpage, layers, keep_covered=keep_covered, keep_outside=keep_outside)
    dropped = {*cut["outside"], *cut["covered"]} if cut else set()
    symbols = symbol_chars(page, textpage)
    writer = _Writer(symbols, chars.lines)
    width, height = page.get_size()
    if chars.direction % 2 != int(page.get_rotation() or 0) // 90 % 2:
        width, height = height, width
    found: list[tuple[Table, set[int]]] = []
    drawn = None
    if tables:
        shown = [glyph for glyph in chars.glyphs() if glyph.index not in dropped]
        rulings = collect(page, chars.turn)
        found = _tables(rulings, shown, writer, height)
        drawn = rulings, [[entry for entry in line if entry[0] not in dropped] for line in chars.lines] if dropped else chars.lines
    owner = {index: number for number, (_, used) in enumerate(found) for index in used}
    blocks: list[str | Table] = []
    lines: list[str] = []
    placed: set[int] = set()

    def flush() -> None:
        if lines:
            blocks.append("\n".join(lines))
            lines.clear()

    order = list(range(len(chars.lines)))
    if columns is not None and not found:
        start, split = columns
        order.sort(key=lambda at: (0 if chars.numbers[at] < start else 1 if chars.numbers[at] >= split else 2, at))
    for line in (chars.lines[at] for at in order):
        rest = [entry for entry in line if entry[0] not in dropped and entry[0] not in owner]
        solid = any(not char.isspace() for _, char, _ in rest)
        changed = len(rest) != len(line)
        if solid or not changed:
            text = _line_text(rest, writer, symbols)
            lines.append(text.strip(" ") if changed else text)
        for index, _, _ in line:
            number = owner.get(index)
            if number is not None and number not in placed:
                placed.add(number)
                flush()
                blocks.append(found[number][0])
    flush()
    removed = {}
    if cut:
        everything = {index: char for line in chars.lines for index, char, _ in line}
        for reason, indexes in cut.items():
            text = " ".join("".join(everything.get(index, "") for index in indexes).split())
            if text:
                removed[reason] = text
    return PageText(blocks, removed, (0.0, 0.0, width, height), drawn)


def _line_text(line: list[tuple[int, str, Glyph | None]], writer: _Writer, symbols: dict[int, str]) -> str:
    ordered = _reordered(line)
    if ordered is not None:
        return writer.line(ordered)
    shown = _scripts([glyph for _, _, glyph in line if glyph is not None])
    out: list[str] = []
    for index, char, glyph in line:
        if index in writer.tight:
            while out and out[-1].isspace():
                out.pop()
        out.append(symbols.get(index) or shown.get(index) or char)
    return "".join(out)


def _tables(rulings: Rulings, glyphs: list[Glyph], writer: _Writer, height: float) -> list[tuple[Table, set[int]]]:
    every = [grid for grid in grids(rulings) if len(grid.xs) > 2 and not drawing(grid, rulings.boxes)]
    drafts = [draft for draft in ((grid, *_grid_cells(grid, [other for other in every if other is not grid], glyphs, height)) for grid in every)
              if not any(number in draft[2] for number in draft[0].leaking)]  # 테두리가 뚫린 칸에 글이 있으면 상자·화살표 그림이다
    writer.by_word = _wrapping([(lines, grid.region_box(grid.regions[number])) for grid, _, cells in drafts for number, members in cells.items()
                                if (lines := _cell_lines([glyph for glyph in members if glyph.upright], writer))], writer.space)
    found: list[tuple[Table, set[int]]] = []
    for grid, released, cells in drafts:
        if not any(_inside(grid.box, table.box) for table, _ in found):  # 표 안의 표는 바깥 칸의 글로 이미 읽었다
            found += _read_grid(grid, released, cells, writer)
    for left, right, ys in bands(rulings):
        if any(table.box[1] < ys[-1] and ys[0] < table.box[3] for table, _ in found):
            continue
        used = {index for _, indexes in found for index in indexes}
        found += _read_bands(left, right, ys, [glyph for glyph in glyphs if glyph.index not in used], writer)
    return found


def continued_columns(before: Table, after: Table) -> list[tuple[int, str]]:
    """앞 쪽 표가 다음 쪽 첫 표로 이어질 때, 앞에서 병합한 칸이 이어져 빈 것으로 보이는 열 [(열 번호, 머리글)]."""
    if len(before.xs) != len(after.xs) or any(abs(a - b) > 3 for a, b in zip(before.xs, after.xs)):
        return []
    first = 1 if len(after.rows) > 1 and after.rows[0] == before.rows[0] else 0  # 쪽마다 되풀이한 머리행
    if not any(after.rows[first]):
        return []
    return [(at, before.rows[0][at]) for at, (above, below) in enumerate(zip(before.rows[-1], after.rows[first]))
            if above and not below and (before.merged and before.merged[-1][at] or after.merged and after.merged[first][at])]
