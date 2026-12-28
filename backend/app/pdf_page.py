"""PDF 한 쪽의 글자 층을 화면에 보이는 글과 표로 읽는다(pypdfium2 글자 좌표, 모델 없음). 파서와 원본 글자(자동 대조)가 같이 쓴다.

- 글자마다 자리·크기를 읽어 작게 올려·내려 쓴 숫자를 위·아래첨자로 적는다(10⁶, H₂O).
- 한 줄 안에서 글꼴이 바뀌어 저장 순서가 섞인 글자는 화면 자리(왼쪽부터)로 다시 놓는다.
- 줄 끝 붙임표는 남긴다(SE-⏎HPLC → SE-HPLC). PDFium은 이 자리를 '낱말이 이어짐' 표시로 바꿔 붙임표가 없어진다.
- 괘선으로 그린 표는 칸으로 읽는다(pdf_rulings). 세로로 병합한 칸의 값은 행마다 적고, 가로로 병합한 칸은 맨 왼쪽 칸에 적는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import re

from app.pdf_aligned import Doubt, _spread_label, find_tables, loose_ends, packed_cells, split_row, text_lines
from app.pdf_equation import flatten, plus_minus
from app.pdf_links import all_linked
from app.pdf_glyphs import beside_big, Chars, Glyph, Writer, cell_lines, cell_padding, join_lines, same_line, scripts, stacked, visual_lines, wrapping
from app.pdf_paragraphs import Line, joined, measured
from app.pdf_layers import PageLayers, hidden_chars, symbol_chars
from app.pdf_rulings import THIN, TOUCH, Box, Grid, Region, Rulings, bands, collect, drawing, grids, plotted

_CLOSING = ".,)」』]·:;"
READING = 6               # 결과에 적는 글이 달라지는 변경마다 올린다
ENOUGH_CELLS = 12            # 글이 든 칸이 이만큼이면 상자 몇 개를 이은 그림이 아니다
PAGE_FRAME = 0.35         # 쪽 높이의 이 비율을 넘는 전체 너비 칸은 표의 칸이 아니라 쪽 테두리 안 본문


@dataclass
class Table:
    rows: list[list[str]]
    box: Box
    xs: list[float]                               # 열 경계(이웃 쪽 표와 같은 표인지 볼 때)
    merged: list[list[bool]] = field(default_factory=list)  # 세로로 병합한 칸인지(rows와 같은 자리)
    label: str = ""                               # 다른 표의 칸에 든 표: 그 칸에도 같은 이름을 적는다


@dataclass
class PageText:
    blocks: list[str | Table]
    removed: dict[str, str]
    page_box: Box
    drawing: tuple[Rulings, list] | None = None  # 쪽에 그린 선과 보이는 글자의 줄(도식의 연결을 읽는 pdf_links가 쓴다)
    doubts: list[Doubt] = field(default_factory=list)  # 표로 보이지만 칸을 정하지 못했거나, 설정 때문에 칸으로 읽지 않은 자리
    glyphs: list[Glyph] = field(default_factory=list)  # 보이는 글자(모델이 나눈 경계와 맞춰 볼 때)
    direction: int = 0          # 쪽의 글이 나아가는 방향(pdf_glyphs.TURNS)

    @property
    def tables(self) -> list[Table]:
        return [block for block in self.blocks if isinstance(block, Table)]

    @property
    def text(self) -> str:
        """표를 행 글자로 편 쪽 글."""
        return "\n".join(block if isinstance(block, str) else "\n".join(" | ".join(row) for row in block.rows) for block in self.blocks)


# ---------------------------------------------------------------- 표

def _inside(inner: Box, outer: Box) -> bool:
    return inner[0] >= outer[0] - 1 and inner[1] >= outer[1] - 1 and inner[2] <= outer[2] + 1 and inner[3] <= outer[3] + 1


def _laid_over(grid: Grid, glyphs: list[Glyph], boxes: list[Box]) -> set[int]:
    """표 위에 얹은 글상자(각주 상자)에 든 글자 번호: 상자 안의 낱말이 칸 경계에 잘리면 그 상자의 글은 표의 칸이 아니다."""
    solid = [glyph for glyph in glyphs if not glyph.text.isspace()]
    cuts = []
    for before, glyph in zip(solid, solid[1:]):
        if glyph.index == before.index + 1 and glyph.upright and abs(glyph.left - before.right) < 0.12 * glyph.size and same_line(before, glyph) and before.text.isalnum() and glyph.text.isalnum():
            a, b = grid.region_at(*before.middle), grid.region_at(*glyph.middle)
            if a is not None and b is not None and a != b:
                cuts.append(glyph.middle)
    if len(cuts) < 2:
        return set()
    boxes = sorted((box for box in boxes if not _inside(grid.box, box)), key=lambda box: (box[2] - box[0]) * (box[3] - box[1]))
    around = [next((box for box in boxes if box[0] < x < box[2] and box[1] < y < box[3]), None) for x, y in cuts]       # 자른 자리마다 그것을 담은 가장 작은 상자
    holding = {box for box in around if box is not None and around.count(box) > 1}
    return {glyph.index for glyph in glyphs for box in holding if box[0] <= glyph.middle[0] <= box[2] and box[1] <= glyph.middle[1] <= box[3]}


def _open_columns(grid: Grid, cells: dict[int, list[Glyph]]) -> None:
    """세로선이 머리글에만 있는 통계표: 여러 열에 걸친 본문 칸의 글이 줄마다 위쪽 열 자리에 떨어져 놓였으면 그 칸을 열마다 나눈다."""
    for number, members in list(cells.items()):
        region = grid.regions[number]
        if region.columns < 2 or number in grid.arms or number in grid.arms.values():
            continue
        lines = text_lines([glyph for glyph in members if glyph.upright and not glyph.text.isspace()])
        if len(lines) < 2:
            continue
        edges = grid.xs[region.column:region.column + region.columns + 1]
        several = 0
        for line in lines:
            at = [sum(1 for edge in edges[1:-1] if (word.left + word.right) / 2 > edge) for word in line.words]
            several += len(set(at)) > 1
            if any(word.left < edges[k] - 1 or word.right > edges[k + 1] + 1 for word, k in zip(line.words, at)) \
                    or any(a != b and after.left - before.right < 0.45 * line.size for a, b, before, after in zip(at, at[1:], line.words, line.words[1:])):
                break
        else:
            values = sum(1 for line in lines for word in line.words if any(char.isdigit() for char in word.text)) / sum(len(line.words) for line in lines)
            if several < 0.8 * len(lines) or len(lines) < 4 and values < 0.5:
                continue
            parts = [number, *range(len(grid.regions), len(grid.regions) + region.columns - 1)]
            for k, part in enumerate(parts):
                piece = Region(region.row, region.column + k, region.rows, 1)
                if k:
                    grid.regions.append(piece)
                else:
                    grid.regions[number] = piece
                for row in range(region.row, region.row + region.rows):
                    grid.owner[row][region.column + k] = part
                held = [glyph for glyph in members if sum(1 for edge in edges[1:-1] if glyph.middle[0] > edge) == k]
                cells.pop(part, None)
                if held:
                    cells[part] = held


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
    before, held = None, None
    for glyph in glyphs:
        number = grid.region_at(*glyph.middle)
        if glyph.text in _CLOSING and before is not None and glyph.index == before.index + 1 and held is not None and number != held and -0.3 * glyph.size < glyph.left - before.right < 0.15 * glyph.size \
                and same_line(before, glyph):
            number = held                       # 줄 끝에서 칸 밖으로 밀려난 문장 부호
        before, held = glyph, number
        if number is not None and number not in released:
            cells.setdefault(number, []).append(glyph)
    return released, cells


def _tinted(grid: Grid, cells: dict[int, list[Glyph]], fills: list[Box]) -> Doubt | None:
    """글 없이 색으로만 표시한 칸(일정표의 막대, 선택한 칸): 같은 행에 칠하지 않은 빈 칸이 함께 있을 때만 뜻이 있는 색으로 본다."""
    if not fills or len(grid.ys) < 3 or len(grid.xs) < 4:
        return None
    blank: dict[int, list[tuple[int, bool]]] = {}
    for number, region in enumerate(grid.regions):
        if not region.column or not region.row or region.columns > 1 or any(not glyph.text.isspace() for glyph in cells.get(number, ())):
            continue
        left, top, right, bottom = grid.region_box(region)
        size = max((right - left) * (bottom - top), 1e-6)
        shade = sum(max(0.0, min(right, box[2]) - max(left, box[0])) * max(0.0, min(bottom, box[3]) - max(top, box[1])) for box in fills) / size
        blank.setdefault(region.row, []).append((region.column, shade >= 0.6))
    rows = [row for row in blank.values() if any(tinted for _, tinted in row) and any(not tinted for _, tinted in row) and len(row) > 2]
    marked = [column for row in rows for column, tinted in row if tinted]
    if len(rows) < 2 or len(set(marked)) < 2:                       # 한 열만 모두 칠한 것은 쓰지 않는 칸이다
        return None
    text = next(("".join(glyph.text for glyph in members).strip() for _, members in sorted(cells.items()) if any(not glyph.text.isspace() for glyph in members)), "")
    return Doubt("tinted", grid.box, text[:60], len(marked))


def _read_grid(grid: Grid, released: set[int], cells: dict[int, list[Glyph]], writer: Writer, split: _Split) -> list[tuple[Table, set[int]]]:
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
        table = _part(grid, rows, cells, placed, writer, split)
        if table is not None:
            out.append(table)
    return out


def _parted(grid: Grid, region: Region, glyphs: list[Glyph], columns: list[int], writer: Writer) -> dict[tuple[int, int], str]:
    """가로로 병합된 칸의 한 줄 글이 아래 열마다 떨어져 놓였으면 열마다 나눈 글. 여러 열에 걸친 머리글이면 빈 값."""
    inside = [column for column in columns if region.column <= column < region.column + region.columns]
    if len(inside) < 2 or region.rows > 1:
        return {}
    lines = text_lines([glyph for glyph in glyphs if glyph.upright])
    if len(lines) != 1 or len(lines[0].chunks()) < 2 or _spread_label(lines[0]) and not re.fullmatch(r"[-–—−\s]+", lines[0].text):
        return {}
    edges = [grid.xs[column] for column in inside] + [grid.xs[region.column + region.columns]]
    out: dict[tuple[int, int], str] = {}
    for chunk in lines[0].chunks():
        at = next((k for k in range(len(inside)) if edges[k] - 1 <= chunk[0].left and chunk[-1].right <= edges[k + 1] + 1), None)
        if at is None or (region.row, inside[at]) in out:
            return {}
        out[region.row, inside[at]] = writer.line([glyph for word in chunk for glyph in word.glyphs])
    return {(region.row, column): out.get((region.row, column), "") for column in inside}


@dataclass
class _Split:
    """괘선으로 나눈 한 행에 가로선 없이 여러 행이 든 표(머리행 아래에만 선이 있는 표)를 글자 정렬로 나눈다. apply가 아니면 알리기만 한다."""
    writer: Writer
    apply: bool
    doubts: list[Doubt] = field(default_factory=list)

    def rows(self, table: Table, glyphs: list[list[list[Glyph]]]) -> None:
        body, merged = [], []
        packed: list[tuple[list[list[Glyph]], list[str], bool]] = []   # 여러 행이 합쳐진 채로 둔 행
        for at, (row, held) in enumerate(zip(table.rows, glyphs)):
            spans = any(table.merged[at])      # 세로로 병합한 칸이 있는 행은 나누지 않고 알리기만 한다
            parts, unsure = split_row([[] if spans and table.merged[at][column] else cell for column, cell in enumerate(held)], table.xs, self.writer, head=at == 0 and len(table.rows) > 1)
            if parts and self.apply and not spans:
                body += parts
                merged += [table.merged[at]] * len(parts)
                continue
            if parts or unsure:
                if self.apply:
                    row = [cell if table.merged[at][column] else " ".join(line.text for line in cell_lines([g for g in held[column] if g.upright], self.writer)) or cell
                           for column, cell in enumerate(row)]
                packed.append((held, row, bool(parts) and not spans))
            body.append(row)
            merged.append(table.merged[at])
        if packed:
            solid = [glyph for held, _, _ in packed for cell in held for glyph in cell if not glyph.text.isspace()]
            box = (table.xs[0], min(g.top for g in solid), table.xs[-1], max(g.base for g in solid))
            self.doubts.append(Doubt("rows", box, next(cell for cell in packed[0][1] if cell), len(packed), ready=all(ready for _, _, ready in packed)))
        for at in range(len(table.xs) - 1):
            parted = packed_cells([held[at] for held in glyphs], (table.xs[at], table.box[1], table.xs[at + 1], table.box[3]))
            if parted is not None:
                self.doubts.append(parted)
        table.rows, table.merged = body, merged


def _part(grid: Grid, rows: list[int], cells: dict[int, list[Glyph]], placed: dict[int, int], writer: Writer, split: _Split) -> tuple[Table, set[int]] | None:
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
    under: dict[tuple[int, int], str] = {}      # 사이 선이 빠져 병합된 것으로 보이는 칸에서 열마다 떨어져 놓인 글(행, 열)
    for number in filled:
        under.update(_parted(grid, regions[number], cells[number], columns, writer))
        turned = sorted((g for g in cells[number] if not g.upright), key=lambda g: g.index)
        lines = cell_lines([g for g in cells[number] if g.upright], writer)
        texts[number] = " ".join(part for part in (join_lines(lines, grid.text_box(regions[number]), writer, grid.padding), _turned(turned, writer)) if part)
    body = [[under.get((regions[grid.owner[row][column]].row, column), texts.get(grid.owner[row][column], "") if regions[grid.owner[row][column]].column == column else "")
             for column in columns] for row in kept]
    table = Table(body, (grid.xs[0], grid.ys[rows[0]], grid.xs[-1], grid.ys[rows[-1] + 1]), [*(grid.xs[column] for column in columns), grid.xs[-1]],
                  [[sum(1 for at in kept if grid.owner[at][column] == grid.owner[row][column]) > 1 for column in columns] for row in kept])
    split.rows(table, [[cells.get(grid.owner[row][column], []) if regions[grid.owner[row][column]].column == column else [] for column in columns] for row in kept])
    return table, {glyph.index for glyph in members}


def _turned(glyphs: list[Glyph], writer: Writer) -> str:
    """돌려 쓴 글은 저장 순서대로 읽는다."""
    out, previous = "", None
    for glyph in glyphs:
        if previous is not None and (glyph.index in writer.spaced or glyph.index != previous.index + 1):
            out += " "
        out += writer.symbols.get(glyph.index) or glyph.text
        previous = glyph
    return " ".join(out.split())


def _crossed(members: list[Glyph], placed: dict[int, int], regions: dict[int, Region], writer: Writer) -> bool:
    """붙어 있는 글자가 세로선을 넘나들면 표가 아니라 도형·차트 위의 글이다."""
    by_index = {glyph.index: glyph for glyph in members}
    pairs = crossing = 0
    for glyph in members:
        following = by_index.get(glyph.index + 1)
        if following is None or following.index in writer.spaced or glyph.text.isspace() or following.text.isspace() or not same_line(glyph, following):
            continue
        pairs += 1
        here, there = regions.get(placed[glyph.index]), regions.get(placed[following.index])
        if here is not there and following.left - glyph.right < 0.15 * glyph.size and following.left >= glyph.left:
            crossing += 1
    return crossing > 0.03 * pairs


def _read_bands(left: float, right: float, ys: list[float], glyphs: list[Glyph], writer: Writer) -> list[tuple[Table, set[int]]]:
    """가로선만 나란한 표들. 선 사이 띠마다 글이 여러 묶음으로 떨어져 있는지 보고, 그런 띠가 둘 이상 이어지는 곳을 표로 읽는다."""
    inside = [g for g in glyphs if left - 2 <= g.middle[0] <= right + 2 and ys[0] <= g.middle[1] <= ys[-1] and g.upright and not g.text.isspace()]
    lines: list[list[list[list[Glyph]]]] = [[] for _ in ys[1:]]   # 띠마다 줄 → 떨어진 글 묶음들
    for line in visual_lines(inside):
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


def _band_table(left: float, right: float, ys: list[float], bands_: list[list[list[list[Glyph]]]], writer: Writer) -> tuple[Table, set[int]] | None:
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

def _reordered(line: list[tuple[int, str, Glyph | None]]) -> list[list[Glyph]] | None:
    """한 줄인데 저장 순서가 화면 순서(왼쪽부터)와 다르면 화면 순서로 놓은 조각들. 아니면 None."""
    glyphs = [glyph for _, _, glyph in line if glyph is not None]
    solid = [glyph for glyph in glyphs if not glyph.text.isspace()]
    if len(solid) < 2 or not any(b.left < a.left - 0.3 * min(a.size, b.size) for a, b in zip(solid, solid[1:])):
        return None
    largest = max(solid, key=lambda g: g.size)
    if not all(glyph.upright and same_line(largest, glyph) for glyph in solid):
        return None
    return [stacked(part) for part in beside_big(sorted(glyphs, key=lambda g: (g.left, g.index)))]


def _struck(rulings: Rulings, glyphs: list[Glyph]) -> dict[int, tuple[str, str]]:
    """취소선을 그은 글의 {글자 번호: (앞, 뒤)에 붙일 표시}. 글자의 가운데 높이를 지나고 그은 글의 양 끝에 맞는 선만 취소선이다
    (밑줄은 기준선 아래, 표의 선은 글보다 길거나 글을 지나지 않고, 화살표와 도형의 변은 끝에 작은 다각형이 닿아 있다)."""
    tips = [point for head in rulings.heads if min(max(axis) - min(axis) for axis in zip(*head)) > THIN / 2 for point in head]
    marks: dict[int, tuple[str, str]] = {}
    solid = [glyph for glyph in glyphs if glyph.upright and not glyph.text.isspace()]
    for line in rulings.across:
        under = sorted((glyph for glyph in solid if 0.12 * glyph.size <= glyph.base - line.at <= 0.5 * glyph.size
                        and line.start - 0.5 <= (glyph.left + glyph.right) / 2 <= line.end + 0.5), key=lambda glyph: glyph.left)
        if len(under) < 2 or abs(under[0].left - line.start) > 0.35 * under[0].size or abs(under[-1].right - line.end) > 0.35 * under[-1].size:
            continue
        if any(abs(y - line.at) <= TOUCH and min(abs(x - line.start), abs(x - line.end)) <= TOUCH for x, y in tips):
            continue
        for glyph, mark in ((under[0], ("~~", "")), (under[-1], ("", "~~"))):
            old = marks.get(glyph.index, ("", ""))
            marks[glyph.index] = (mark[0] or old[0], old[1] or mark[1])
    return marks


def _underlines(line, down: list, glyphs: list[Glyph]) -> bool:
    """글의 양 끝에 맞춰 기준선 바로 아래에 그은 선인지. 두 끝이 모두 세로선에 닿은 것은 글이 칸을 채운 표의 선이다."""
    if all(any(abs(other.at - end) <= 1 and other.start - TOUCH <= line.at <= other.end + TOUCH for other in down) for end in (line.start, line.end)):
        return False
    above = [glyph for glyph in glyphs if glyph.upright and not glyph.text.isspace() and -0.05 * glyph.size <= line.at - glyph.base <= 0.35 * glyph.size
             and line.start - 1 <= (glyph.left + glyph.right) / 2 <= line.end + 1]
    if len(above) < 2:
        return False
    first, last = min(above, key=lambda glyph: glyph.left), max(above, key=lambda glyph: glyph.right)
    return abs(first.left - line.start) <= 0.35 * first.size and abs(last.right - line.end) <= 0.35 * last.size


def _by_sight(lines: list[list[tuple[int, str, Glyph | None]]], dropped: set[int], owner: dict[int, int], tables: list[Box]) -> list[int] | None:
    """저장 순서가 화면의 위아래와 어긋난 한 단짜리 쪽이면 화면 순서로 놓은 줄 번호. 나란히 놓인 글이 두 줄 이상이면(여러 단·글상자) 어느 쪽을 먼저 읽을지
    자리로 정할 수 없어 저장 순서를 둔다."""
    boxes: list[tuple[float, float, float, float]] = []     # 저장 순서의 덩어리: 위, 아래, 왼쪽, 오른쪽
    members: list[list[int]] = []
    seen: dict[int, int] = {}
    size = lambda box: (box[2] - box[0]) * (box[3] - box[1])  # noqa: E731
    around = {at: max((k for k, other in enumerate(tables) if _inside(box, other)), key=lambda k: size(tables[k])) for at, box in enumerate(tables)}     # 안쪽 표는 바깥 표와 함께 옮긴다
    outer: set[int] = set()                                 # 바깥 표의 글이 든 줄
    for number, line in enumerate(lines):
        solid = [glyph for index, _, glyph in line if glyph is not None and index not in dropped and not glyph.text.isspace()]
        table = next((owner[glyph.index] for glyph in solid if glyph.index in owner), None)
        if table is not None:
            if around[table] == table:
                outer.add(number)
            table = around[table]
        if table is None and not solid:
            if members:
                members[-1].append(number)
            continue
        if any(not glyph.upright for glyph in solid):
            return None
        if table is not None and table in seen:
            members[seen[table]].append(number)
            continue
        if table is not None:
            seen[table] = len(members)
            left, top, right, base = tables[table]
        else:
            left, top, right, base = min(g.left for g in solid), min(g.top for g in solid), max(g.right for g in solid), max(g.base for g in solid)
            over = next((around[at] for at, box in enumerate(tables) if around[at] in seen and _inside((left, top, right, base), box)), None)
            if over is not None:                        # 표 위에 얹은 글상자의 글은 그 표 바로 뒤에 둔다
                members[seen[over]].append(number)
                continue
        boxes.append((top, base, left, right))
        members.append([number])
    if all(b[1] > a[0] + 0.3 * (a[1] - a[0]) for a, b in zip(boxes, boxes[1:])):
        return None
    rows: list[list[int]] = []
    beside = 0
    for k in sorted(range(len(boxes)), key=lambda k: boxes[k]):
        top, base, left, right = boxes[k]
        last = [boxes[j] for j in rows[-1]] if rows else []
        if last and min(base, max(box[1] for box in last)) - max(top, min(box[0] for box in last)) > 0.5 * min(base - top, last[0][1] - last[0][0]):
            if any(left < box[3] and box[2] < right for box in last):
                return None                             # 겹쳐 놓인 글
            rows[-1].append(k)
            beside += 1
        else:
            rows.append([k])
    if beside > 1:
        return None
    held = set(seen.values())
    placed = [number for row in rows for k in sorted(row, key=lambda k: boxes[k][2])
              for number in (sorted(members[k], key=lambda number: number not in outer) if k in held else members[k])]
    return [*(number for number in range(len(lines)) if number not in set(placed)), *placed]


def read_page(page, textpage, layers: PageLayers | None, *, keep_covered: bool = False, keep_outside: bool = False, keep_unseen: bool = False, tables: bool = True, aligned: bool = True, strikes: bool = False,
              columns: tuple[int, int] | None = None, grids: list[Grid] | None = None, reading: int = 1) -> PageText:
    """화면에 보이는 글자 층을 글과 표로 읽는다. CropBox 밖 글자, 가린 글자, 그려도 보이지 않는 글자는 빼서 removed에 남긴다(파싱 설정 pdf_cropped·pdf_covered·pdf_unseen).
    tables=False면 표도 줄 글자로 둔다(파싱 설정 pdf_tables=lines, 표를 칸으로 읽기 전 실행의 대조).
    aligned=False면 괘선으로 다 나뉘지 않은 표는 칸으로 만들지 않고 doubts에만 남긴다(파싱 설정 pdf_aligned_tables=lines, 그 전 실행의 대조).
    strikes: 취소선을 그은 글을 '~~글~~'로 적는다(파서만. 원본 글자는 글자 그대로 읽는다).
    columns: 오른쪽 단이 먼저 저장된 쪽의 (오른쪽 단 첫 줄, 왼쪽 단 첫 줄). 왼쪽 단부터 적는다.
    grids: 모델이 줄과 칸을 나눈 표의 경계(pdf_model_grid). 그 자리의 글자는 이 경계로 먼저 나눈다.
    reading: 읽는 방식의 판(READING). 2부터 칸 안에 든 표를 따로 적고 그 칸에는 이름만 남기며, 획으로 그린 가운뎃점을 읽는다. 3부터 칸 안에 든 한 줄짜리 표도 그렇게 적는다. 4부터 칸 안 글의 밑줄을 표의 선으로 보지 않는다. 5부터 뺀 글자와 겹쳐 있던 글의 띄어쓰기를 다시 정하고, 그림자로 두 번 그린 글을 한 번 적는다. 6부터 값마다 밑줄을 그은 목록에서 밑줄 없이 홀로 놓인 줄을 제 행으로 둔다. 앞선 판으로 만든 결과는 그 판으로 대조한다."""
    chars = Chars(textpage)
    cut = hidden_chars(page, textpage, layers, keep_covered=keep_covered, keep_outside=keep_outside, keep_unseen=keep_unseen)
    dropped = {index for indexes in cut.values() for index in indexes} if cut else set()
    rulings = collect(page, chars.turn) if tables else None
    if rulings is not None and reading > 1:
        chars.drop_twins(dropped)
        chars.part_words()
        chars.put_dots(rulings.dots)
    if reading > 4:
        dropped |= chars.shadows(dropped)
        if dropped:
            chars.part_dropped(dropped)
    symbols = symbol_chars(page, textpage)
    formulas = []
    if rulings is not None and reading > 1:
        symbols.update(plus_minus(chars.lines, rulings.across, rulings.strokes))
        chars.lines, chars.numbers, formulas = flatten(chars.lines, chars.numbers, rulings.across, rulings.down, symbols, rulings.strokes)
    writer = Writer(symbols, chars.lines)
    width, height = page.get_size()
    if chars.direction % 2 != int(page.get_rotation() or 0) // 90 % 2:
        width, height = height, width
    found: list[tuple[Table, set[int]]] = []
    drawn, doubts, shown = None, [], []
    if tables:
        shown = [replace(glyph, text=symbols[glyph.index]) if len(symbols.get(glyph.index, "")) == 1 else glyph for glyph in chars.glyphs() if glyph.index not in dropped]
        plain = dict(symbols)
        if strikes:
            faces = {glyph.index: glyph.text for glyph in shown}
            symbols.update({index: before + symbols.get(index, faces[index]) + after for index, (before, after) in _struck(rulings, shown).items()})
        found, doubts = _tables(rulings, shown, writer, height, aligned and not (layers is not None and layers.hidden_page), grids or [], reading)
        if layers is not None and layers.drawn:         # 숫자·영문이 그림이라 글자의 자리로 표를 가늠할 수 없다. 쪽 전체를 사람이 보라고 따로 알린다
            doubts = [doubt for doubt in doubts if doubt.kind == "rows"]
        doubts += [Doubt("formula", box, text) for box, text in formulas]
        drawn = rulings, [[(index, plain.get(index, char), glyph) for index, char, glyph in line if index not in dropped] for line in chars.lines]
    owner = {index: number for number, (_, used) in enumerate(found) for index in used}
    beside = _in_label_order([table for table, _ in found])
    blocks: list[str | Table] = []
    lines: list[Line] = []
    placed: set[int] = set()

    def flush() -> None:
        if lines:
            blocks.append("\n".join(joined(lines, writer) if aligned else [line.text for line in lines]))
            lines.clear()

    order = list(range(len(chars.lines)))
    if columns is not None and not found:
        start, split = columns
        order.sort(key=lambda at: (0 if chars.numbers[at] < start else 1 if chars.numbers[at] >= split else 2, at))
    elif aligned and not (layers is not None and layers.hidden_page):
        order = _by_sight(chars.lines, dropped, owner, [table.box for table, _ in found]) or order
    for line in (chars.lines[at] for at in order):
        rest = [entry for entry in line if entry[0] not in dropped and entry[0] not in owner]
        solid = any(not char.isspace() for _, char, _ in rest)
        changed = len(rest) != len(line)
        if solid or not changed:
            text = _line_text(rest, writer, symbols)
            lines.append(measured(text.strip(" ") if changed else text, [glyph for _, _, glyph in rest if glyph is not None], writer))
        for index, _, _ in line:
            number = owner.get(index)
            if number is not None and number not in placed:
                number = next((other for other in beside.get(number, ()) if other not in placed), number)
                placed.add(number)
                flush()
                if found[number][0].label:
                    blocks.append(found[number][0].label)
                blocks.append(found[number][0])
    flush()
    removed = {}
    if cut:
        everything = {index: char for line in chars.lines for index, char, _ in line}
        for reason, indexes in cut.items():
            text = " ".join("".join(everything.get(index, "") for index in indexes).split())
            if text:
                removed[reason] = text
    page_text = PageText(blocks, removed, (0.0, 0.0, width, height), drawn, doubts, shown, chars.direction)
    if sketched := [doubt for doubt in doubts if doubt.kind == "drawing"]:      # 쪽마다 한 번만 알리고, 화살표를 모두 읽은 도식은 알리지 않는다
        boxes = [doubt.box for doubt in sketched]
        whole = Doubt("drawing", (min(box[0] for box in boxes), min(box[1] for box in boxes), max(box[2] for box in boxes), max(box[3] for box in boxes)), sketched[0].text)
        page_text.doubts = [doubt for doubt in doubts if doubt.kind != "drawing"] + ([] if all_linked(page_text) else [whole])
    return page_text


def _line_text(line: list[tuple[int, str, Glyph | None]], writer: Writer, symbols: dict[int, str]) -> str:
    ordered = _reordered(line)
    if ordered is not None:
        return " ".join(writer.line(part).strip() for part in ordered) if len(ordered) > 1 else writer.line(ordered[0])
    shown = scripts([glyph for _, _, glyph in line if glyph is not None])
    out: list[str] = []
    before, moved = None, False
    for index, char, glyph in line:
        if index in writer.stray:
            moved = True
            continue
        if glyph is not None and not char.isspace():
            if moved and before is not None and out and not out[-1].isspace() and glyph.left - before.right > 0.22 * glyph.size:
                out.append(" ")
            before, moved = glyph, False
        if index in writer.tight:
            while out and out[-1].isspace():
                out.pop()
        out.append(symbols.get(index) or shown.get(index) or char)
    return "".join(out)


def _inner_grids(every: list[Grid], single: bool) -> dict[int, tuple[int, int]]:
    """다른 격자의 한 칸 안에 온전히 든 격자 {격자 번호: (바깥 격자, 그 칸)}. 가장 가까운 바깥 격자를 고른다. single: 한 줄짜리 표도 넣는다."""
    out: dict[int, tuple[int, int]] = {}
    for at, grid in enumerate(every):
        holders = [(k, number) for k, other in enumerate(every) if k != at for number, region in enumerate(other.regions)
                   if region.columns < len(other.xs) - 1 and _inside(grid.box, other.region_box(region))]
        if holders and (single or len(grid.ys) > 2):
            out[at] = min(holders, key=lambda held: _size_of(every[held[0]]))
    return out


def _size_of(grid: Grid) -> float:
    left, top, right, bottom = grid.box
    return (right - left) * (bottom - top)


def _set_apart(drafts: list, writer: Writer, single: bool) -> dict[int, str]:
    """칸 안의 표를 바깥 칸의 글에서 빼고 그 자리에 이름을 적는다. {drafts 번호: 이름}"""
    names: dict[int, str] = {}
    inner = _inner_grids([grid for grid, _, _ in drafts], single)
    for at in sorted(inner, key=lambda at: (drafts[at][0].ys[0], drafts[at][0].xs[0])):
        (grid, _, cells), (holder, number) = drafts[at], inner[at]
        if sum(1 for members in cells.values() if any(not glyph.text.isspace() for glyph in members)) < (4 if len(grid.ys) > 2 else 2) or number in drafts[holder][1]:
            continue
        kept = drafts[holder][2].get(number, [])
        inside = {glyph.index for members in cells.values() for glyph in members}
        size = max((glyph.size for members in cells.values() for glyph in members))
        names[at] = f"[안쪽 표 {len(names) + 1}]"
        left, top, _, _ = grid.box
        mark = Glyph(-1 - at, names[at], left, top, left + 4 * size, top + 0.7 * size, size, True)
        drafts[holder][2][number] = [*(glyph for glyph in kept if glyph.index not in inside), mark]
    return names


def _in_label_order(tables: list[Table]) -> dict[int, list[int]]:
    """이름을 붙인 안쪽 표 → 같은 바깥 표에 든 안쪽 표들(이름 차례). 저장 순서가 뒤섞여도 화면에 놓인 차례로 적는다."""
    groups: dict[int | None, list[int]] = {}
    for at, table in enumerate(tables):
        if table.label:
            holders = [k for k, other in enumerate(tables) if k != at and not other.label and _inside(table.box, other.box)]
            groups.setdefault(min(holders, default=None), []).append(at)
    return {at: sorted(group, key=lambda k: int(re.sub(r"\D", "", tables[k].label))) for group in groups.values() for at in group}


_PAGE_NUMBER = re.compile(r"[-–—]?(\d{1,4})[-–—]?")


def _sides(glyphs: list[Glyph]) -> list[list[Glyph]]:
    """가로로 긴 한 장에 두 쪽을 나란히 놓은 것이면 왼쪽과 오른쪽 글자. 맨 아래에 이어지는 쪽 번호 둘이 따로 있고, 그 사이에 위에서 아래까지 빈 띠가 있을 때만 나눈다."""
    solid = [glyph for glyph in glyphs if not glyph.text.isspace()]
    bottom = max((glyph.base for glyph in solid), default=0.0)
    last = text_lines([glyph for glyph in solid if glyph.base > bottom - 2 * glyph.size])
    chunks = last[-1].chunks() if last else []
    found = [_PAGE_NUMBER.fullmatch("".join(word.text for word in chunk)) for chunk in chunks]
    if len(chunks) != 2 or not all(found) or int(found[1][1]) != int(found[0][1]) + 1:
        return [glyphs]
    left, right = ((chunk[0].left + chunk[-1].right) / 2 for chunk in chunks)
    middle, reach = (left + right) / 2, 0.2 * (right - left)
    edges = sorted((glyph.left, glyph.right) for glyph in solid if glyph.right > middle - reach and glyph.left < middle + reach)
    at, lane = middle - reach, None
    for a, b in [*edges, (middle + reach, middle + reach)]:
        if a - at >= 1.5 * last[-1].size and (lane is None or a - at > lane[1] - lane[0]):
            lane = at, a
        at = max(at, b)
    if lane is None:
        return [glyphs]
    cut = (lane[0] + lane[1]) / 2
    return [[glyph for glyph in glyphs if glyph.right <= cut], [glyph for glyph in glyphs if glyph.right > cut]]


def _closed(grid: Grid, cells: dict[int, list[Glyph]]) -> bool:
    """테두리가 뚫린 칸에 글이 있는 격자는 상자·화살표 그림이라 표가 아니다. 칸이 많은 표의 가장자리에 한 칸만 뚫렸으면 표 옆에 적은 글이라, 그 글만 표에서 뺀다."""
    open_ = [number for number in grid.leaking if any(not glyph.text.isspace() for glyph in cells.get(number, ()))]
    if not open_:
        return not any(number in cells for number in grid.leaking)
    if len(open_) > 1 or len(cells) < ENOUGH_CELLS or grid.regions[open_[0]].rows > 1:
        return False
    del cells[open_[0]]
    return True


def _tables(rulings: Rulings, glyphs: list[Glyph], writer: Writer, height: float, aligned: bool, given: list[Grid], reading: int = 1) -> tuple[list[tuple[Table, set[int]]], list[Doubt]]:
    every = grids(replace(rulings, across=[line for line in rulings.across if not _underlines(line, rulings.down, glyphs)]) if reading > 3 else rulings)
    known = {tuple(round(value / 4) for value in box) for box, _ in rulings.outlines}
    rulings.outlines += [(grid.box, True) for grid in every if len(grid.regions) == 1 and tuple(round(value / 4) for value in grid.box) not in known]     # 네 변을 따로 그린 상자
    every = [grid for grid in every if len(grid.xs) > 2 and not plotted(grid, rulings.slants)]
    shaded = rulings.shaded
    every = [grid for grid in every if not drawing(grid, [box for box in rulings.boxes if not any(other is not grid and _inside(other.box, grid.box) and _inside(box, other.box) for other in every)], shaded)]
    laid = [_laid_over(grid, glyphs, [box for box, _ in rulings.outlines]) for grid in every]
    drafts = [draft for draft in ((grid, *_grid_cells(grid, [other for other in every if other is not grid], [glyph for glyph in glyphs if glyph.index not in over] if over else glyphs, height))
                                  for grid, over in zip(every, laid)) if _closed(draft[0], draft[2])]
    for grid, _, cells in drafts:
        _open_columns(grid, cells)
    tinted = [doubt for grid, _, cells in drafts if reading > 1 and (doubt := _tinted(grid, cells, rulings.fills)) is not None]
    names = _set_apart(drafts, writer, reading > 2) if reading > 1 else {}
    modeled = [(grid, *_grid_cells(grid, [], glyphs, float("inf"))) for grid in given]
    for grid, _, cells in modeled:
        for number, members in cells.items():
            if grid.regions[number].columns == 1 and (solid := [glyph for glyph in members if not glyph.text.isspace()]):
                column, (left, right) = grid.regions[number].column, (min(g.left for g in solid), max(g.right for g in solid))
                before = grid.reach.get(column, (left, right))
                grid.reach[column] = min(before[0], left), max(before[1], right)
    wrapped = []
    for grid, _, cells in [*drafts, *modeled]:
        held = [(lines, grid.text_box(grid.regions[number])) for number, members in cells.items()
                if (lines := cell_lines([glyph for glyph in members if glyph.upright], writer))]
        grid.padding = cell_padding(held)
        wrapped += [(lines, box, grid.padding) for lines, box in held]
    writer.by_word = wrapping(wrapped, writer.space)
    found: list[tuple[Table, set[int]]] = []
    for grid, released, cells in modeled:
        check = _Split(writer, False)
        read = _read_grid(grid, released, cells, writer, check)
        found += [] if check.doubts else read               # 모델이 나눈 행에도 여러 행이 들어 있으면 따르지 않는다
    taken = {index for _, indexes in found for index in indexes}
    split = _Split(writer, aligned)
    for at, (grid, released, cells) in enumerate(drafts):
        if taken:
            cells = {number: kept for number, members in cells.items() if (kept := [glyph for glyph in members if glyph.index not in taken])}
        if at in names or not any(_inside(grid.box, table.box) for table, _ in found):  # 이름을 붙이지 않은 표 안의 표는 바깥 칸의 글로 이미 읽었다
            read = _read_grid(grid, released, cells, writer, split)
            if at in names and read and any(names[at] in cell for table, _ in found for row in table.rows for cell in row):
                read[0][0].label = names[at]
            found += read
    held = {index for _, indexes in found for index in indexes}
    lined, doubts = [], []
    for side in _sides(glyphs):             # 한 장에 두 쪽을 놓은 PDF: 표가 두 쪽에 걸치지 않는다
        tables, unsure = find_tables([glyph for glyph in side if glyph.index not in held], rulings, writer, reading > 5)
        lined, doubts = lined + tables, doubts + unsure
    if aligned:
        found += [(Table(item.rows, item.box, item.edges, [[False] * len(row) for row in item.rows]), item.used) for item in lined]
    for left, right, ys in bands(rulings):
        if any(box[1] < ys[-1] and ys[0] < box[3] for box in [*(table.box for table, _ in found), *(doubt.box for doubt in doubts if aligned)]):
            continue
        used = {index for _, indexes in found for index in indexes}
        found += _read_bands(left, right, ys, [glyph for glyph in glyphs if glyph.index not in used], writer)
    if not aligned:
        doubts += [Doubt("lines", item.box, next(cell for cell in item.rows[0] if cell), len(item.rows), True, item.used) for item in lined]
    held = {index for _, indexes in found for index in indexes}
    doubts = split.doubts + [doubt for doubt in doubts if not doubt.used & held]
    if aligned:
        rest = [glyph for glyph in glyphs if glyph.index not in held]
        doubts += [end for item in lined for end in loose_ends(item.box, item.edges, rest)]
    return found, doubts + tinted


def continued_columns(before: Table, after: Table) -> list[tuple[int, str]]:
    """앞 쪽 표가 다음 쪽 첫 표로 이어질 때, 앞에서 병합한 칸이 이어져 빈 것으로 보이는 열 [(열 번호, 머리글)]."""
    if len(before.xs) != len(after.xs) or any(abs(a - b) > 3 for a, b in zip(before.xs, after.xs)):
        return []
    first = 1 if len(after.rows) > 1 and after.rows[0] == before.rows[0] else 0  # 쪽마다 되풀이한 머리행
    if not any(after.rows[first]):
        return []
    return [(at, before.rows[0][at]) for at, (above, below) in enumerate(zip(before.rows[-1], after.rows[first]))
            if above and not below and (before.merged and before.merged[-1][at] or after.merged and after.merged[first][at])]
