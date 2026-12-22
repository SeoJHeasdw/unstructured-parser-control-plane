"""PDF 쪽에서 선으로 칸이 다 나뉘지 않은 표를 글자의 정렬로 읽는다(모델 없음).

열은 여러 줄에 걸쳐 비어 있는 세로 띠로 나눈다. 행은 가로선·배경의 가장자리와 줄 간격으로 나누되, 칸 너비를 다 채워 줄이 바뀐 글은
한 칸으로 잇는다. 같은 줄들을 행으로 묶는 방법이 여럿이면 어긋남(빈자리가 있는데 줄이 바뀜, 한 칸만 찬 행, 값만 늘어선 칸)이 가장 적은 것을 고른다.
어느 쪽인지 정할 수 없으면 표로 만들지 않고 `Doubt`로 남긴다(자동 대조가 사람에게 돌린다).
"""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
import math
import re

from app.pdf_glyphs import Glyph, Writer, cell_lines, join_lines, wrapping
from app.pdf_rulings import Box, Rulings

WORD = 0.15          # 글자 크기에 견준 틈: 이보다 벌어지면 다른 낱말
TOUCHING = 0.03      # 따로 그린 글이 이만큼이라도 떨어져 있으면 다른 낱말(칸 여백이 거의 없는 표)
APART = 0.9          # 이보다 벌어지면 떨어진 글 묶음
LANE = 0.6           # 열 사이 빈 띠의 최소 폭
SHORT_LANE = 0.9     # 줄이 몇 개 없을 때의 최소 폭(낱말 사이 공백이 우연히 겹칠 수 있다)
REACH = 4.2          # 다음 줄까지의 거리가 글자 크기의 이 배를 넘으면 다른 덩어리
MIN_ROWS = 3
MAX_LINES = 400
UNIT = re.compile(r"[%‰℃℉°µμΩA-Za-z][A-Za-z0-9/·%²³⁻¹°.]{0,6}|개|건|회|명|원|만원|일|시간|분|초|년|월|호|차|대|식|점")
COMPARE = frozenset("≤≥<>=±~∼+-")
PROSE = 34           # 묶음 하나의 평균 글자 수가 이보다 길면 여러 단 본문


@dataclass(slots=True)
class Word:
    glyphs: list[Glyph]
    left: float
    right: float

    @property
    def text(self) -> str:
        return "".join(glyph.text for glyph in self.glyphs)


@dataclass
class TextLine:
    words: list[Word]
    top: float
    base: float
    size: float

    @property
    def left(self) -> float:
        return self.words[0].left

    @property
    def right(self) -> float:
        return self.words[-1].right

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)

    def chunks(self, gap: float = APART) -> list[list[Word]]:
        out = [[self.words[0]]]
        for before, word in zip(self.words, self.words[1:]):
            if word.left - before.right > gap * self.size:
                out.append([])
            out[-1].append(word)
        return out


@dataclass
class Aligned:
    rows: list[list[str]]
    box: Box
    edges: list[float]
    used: set[int]


@dataclass
class Doubt:
    """표로 보이지만 칸을 정하지 못한 자리. kind: lines(줄 글자로 남음) · rows(여러 행이 한 행에 있음) · columns(떨어진 값들이 한 칸에 있음) ·
    edge(표 바로 위·아래에 같은 열에 맞는 줄이 표 밖으로 남음)."""
    kind: str
    box: Box
    text: str                       # 그 자리의 첫 글(결과에서 줄을 찾는 데 쓴다)
    rows: int = 0
    ready: bool = False             # 칸은 정해지지만 파싱 설정이나 예전 실행이라 칸으로 읽지 않은 자리
    used: set[int] = field(default_factory=set)


@dataclass
class _Piece:
    """한 줄에서 한 열에 든 글."""
    line: int
    column: int
    words: list[Word]
    top: float
    base: float
    size: float

    @property
    def width(self) -> float:
        return self.words[-1].right - self.words[0].left

    @property
    def glyphs(self) -> list[Glyph]:
        return [glyph for word in self.words for glyph in word.glyphs]

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)


# ---------------------------------------------------------------- 줄

def text_lines(glyphs: list[Glyph]) -> list[TextLine]:
    """바로 선 글자를 화면의 줄로 묶는다. 같은 기준선의 글자를 먼저 묶고, 높이가 겹치는 묶음(첨자·다른 글꼴)을 잇는다."""
    strips: dict[tuple[int, int], list[Glyph]] = {}
    for glyph in glyphs:
        if glyph.upright and not glyph.text.isspace():
            strips.setdefault((round(glyph.base * 2), round(glyph.size)), []).append(glyph)
    lines: list[tuple[float, float, list[Glyph]]] = []
    for strip in sorted(strips.values(), key=lambda group: -group[0].size):
        top, base = strip[0].top, strip[0].base
        best, most = None, 0.3
        for entry in lines:
            shared = (min(entry[1], base) - max(entry[0], top)) / max(min(entry[1] - entry[0], base - top), 1e-6)
            if shared >= most:
                best, most = entry, shared
        if best is None:
            lines.append((top, base, list(strip)))
        else:
            best[2].extend(strip)
    out = []
    for top, base, members in sorted(lines, key=lambda entry: entry[1]):
        members.sort(key=lambda g: (g.left, g.index))
        size = max(glyph.size for glyph in members)
        words = [Word([members[0]], members[0].left, members[0].right)]
        for glyph in members[1:]:
            word = words[-1]
            if word.text in COMPARE and glyph.left - word.right <= 0.5 * size:
                word.glyphs.append(glyph)   # 부등호와 값은 한 덩어리다(≤ 3.38)
                word.right = max(word.right, glyph.right)
            elif glyph.left - word.right > (WORD if glyph.run == word.glyphs[-1].run else TOUCHING) * size:
                words.append(Word([glyph], glyph.left, glyph.right))
            else:
                word.glyphs.append(glyph)
                word.right = max(word.right, glyph.right)
        out.append(TextLine(words, top, base, size))
    return out


# ---------------------------------------------------------------- 열

def _spans(lines: list[TextLine], gap: float) -> list[tuple[float, float]]:
    """줄들의 글이 덮은 가로 구간. gap보다 좁은 틈은 잇는다."""
    out: list[list[float]] = []
    for left, right in sorted((word.left, word.right) for line in lines for word in line.words):
        if out and left - out[-1][1] < gap:
            out[-1][1] = max(out[-1][1], right)
        else:
            out.append([left, right])
    return [(a, b) for a, b in out]


def _size(lines: list[TextLine]) -> float:
    sizes = sorted(line.size for line in lines)
    return sizes[len(sizes) // 2]


def _lane(lines: list[TextLine]) -> float:
    return (LANE if len(lines) >= 5 else SHORT_LANE) * _size(lines)


def _whole_cells(lines: list[TextLine]) -> bool:
    """한 칸의 글을 한 번에 그린 쪽인지. 낱말마다 따로 그리는 프로그램(Chrome)의 PDF에서는 따로 그린 자리가 칸 사이라는 뜻이 아니다."""
    near = [a.glyphs[-1].run == b.glyphs[0].run for line in lines for a, b in zip(line.words, line.words[1:])
            if WORD * line.size < b.left - a.right <= 0.45 * line.size]
    return sum(near) >= 0.08 * len(near)


def _columns(lines: list[TextLine], whole: bool | None = None) -> list[tuple[float, float]]:
    """줄들의 열 구간. 여러 묶음인 줄로 먼저 정하고, 한 열에만 든 줄(가운데 맞춤 때문에 따로 놓인 긴 글)로 넓힌다.
    whole(_whole_cells)을 주면 낱말 사이만큼 좁은 경계까지 나눈다."""
    several = [line for line in lines if len(line.chunks()) > 1] or lines
    spans = _spans(several, _lane(several))
    alone = [line for line in lines if len(line.chunks()) == 1 and not _crosses(line, spans)]
    spans = _spans(several + alone, _lane(several)) if alone else spans
    return spans if whole is None else _cut(spans, several + alone, whole)


def _even(values: list[float]) -> float | None:
    """대부분(머리글 하나쯤 빼고)이 모인 자리. 없으면 None."""
    if len(values) < 3:
        return None
    ordered = sorted(values)
    keep = max(3, math.ceil(0.7 * len(ordered)))
    width, at = min((ordered[k + keep - 1] - ordered[k], ordered[k]) for k in range(len(ordered) - keep + 1))
    return at + width / 2 if width <= 0.8 else None


def _ragged(values: list[float], size: float) -> bool:
    """자리가 들쭉날쭉한지. 같은 글이 되풀이되어 몇 자리에 몰린 것은 아니다."""
    if len(values) < 3 or max(values) - min(values) <= 0.4 * size:
        return False
    return Counter(round(value) for value in values).most_common(1)[0][1] <= 0.6 * len(values)


def _cut(spans: list[tuple[float, float]], lines: list[TextLine], whole: bool) -> list[tuple[float, float]]:
    """낱말 사이만큼 좁은 열 경계(Excel에서 뽑은 PDF)를 찾아 구간을 나눈다. 어느 줄의 낱말도 지나지 않는 틈 가운데 맞춤선이 있거나(_boundary)
    그 자리가 대부분의 줄에서 넓게 비어 있는 것만 열 경계다."""
    size = _size(lines)
    out: list[tuple[float, float]] = []
    for left, right in spans:
        inside = [words for line in lines if (words := [word for word in line.words if word.left < right and word.right > left])]
        narrow: list[list[float]] = []
        body = inside[1:] if len(inside) > MIN_ROWS else inside
        for a, b in sorted((word.left, word.right) for words in body for word in words):
            if narrow and a - narrow[-1][1] < TOUCHING * size:
                narrow[-1][1] = max(narrow[-1][1], b)
            else:
                narrow.append([a, b])
        start, edge, cut = 0, left, left - size
        for k in range(1, len(narrow)):
            at = (narrow[k - 1][1] + narrow[k][0]) / 2
            if body is not inside and any(word.left < at < word.right and min(at - word.left, word.right - at) > 0.4 * size for word in inside[0]):
                continue                    # 머리글이 이 자리를 덮었다(끝이 살짝 걸친 가운데 맞춤 머리글은 넘긴다)
            parts = [([w for w in words if cut < (w.left + w.right) / 2 < at], [w for w in words if (w.left + w.right) / 2 > at]) for words in inside]
            if _boundary([(x, y) for x, y in parts if x or y], size, whole):
                out.append((edge, narrow[k - 1][1]))
                start, edge, cut = k, narrow[k][0], at
        out.append((edge, right))
    return out


def _boundary(parts: list[tuple[list[Word], list[Word]]], size: float, whole: bool) -> bool:
    """줄마다 (틈의 왼쪽 글, 오른쪽 글)이 서로 다른 열인지. 한 번에 그린 줄의 글과, 값과 단위 사이는 열 경계가 아니다.
    whole: 한 칸의 글을 한 번에 그리는 PDF라, 모든 줄에서 따로 그린 자리는 칸 사이로 볼 수 있다."""
    both = [(before, after) for before, after in parts if before and after]
    if len(both) >= 3 and sum(1 for before, after in both if after[0].left - before[-1].right > LANE * size) >= 0.5 * len(both):
        return True
    head = parts[0]
    together = sum(1 for before, after in both if before[-1].glyphs[-1].run == after[0].glyphs[0].run)
    if head[0] and head[1] and head[1][0].left - head[0][-1].right > LANE * size and not (whole and together > 0.5 * (len(both) - 1)):
        return True                     # 머리글이 떨어져 있고 아래 글도 그 자리를 지나지 않는다
    if together > 0.1 * len(both):
        return False
    lefts, rights = [before for before, _ in parts if before], [after for _, after in parts if after]
    if len(lefts) < 3 or len(rights) < 3 or sum(1 for words in rights if UNIT.fullmatch(words[0].text)) >= 0.5 * len(rights):
        return False
    start, end = _even([words[0].left for words in rights]), _even([words[-1].right for words in lefts])
    if start is not None:
        lefts = [before for before, after in both if abs(after[0].left - start) <= 0.8] if len(both) >= 3 else lefts
        end = _even([words[-1].right for words in lefts])
    if whole and len(both) >= 3:
        gaps = [after[0].left - before[-1].right for before, after in both]
        if start is not None and end is not None and _even([words[0].left for words in lefts]) is not None:
            return bool(parts[0][0] and parts[0][1])      # 폭이 같은 글끼리 이어진 자리(온도계 08)는 머리글도 나뉘어 있어야 열이다
        return start is not None or end is not None or max(gaps) - min(gaps) > 0.3 * size
    if end is not None:
        lefts = [words for words in lefts if abs(words[-1].right - end) <= 0.8]
        return _ragged([words[0].left for words in lefts], size) and (start is not None or _ragged([words[0].left for words in rights], size))
    return start is not None and _ragged([words[-1].right for words in lefts], size)


def _crosses(line: TextLine, spans: list[tuple[float, float]]) -> bool:
    """이 줄의 붙은 글이 열 사이 띠를 지나는지. 좁게 붙은 두 칸(앞 칸이 길어 뒤 칸에 닿을 듯한 줄)은 지나는 것이 아니다."""
    for chunk in line.chunks():
        left, right = chunk[0].left, chunk[-1].right
        for a, b in zip(spans, spans[1:]):
            if left < a[1] and right > b[0] and not any(
                    u.right < v.left and u.left < b[0] and v.right > a[1] and v.left >= a[1] - 1 and u.right <= b[0] + 1
                    and (v.left - u.right > 0.45 * line.size or abs(v.left - b[0]) <= 1 or abs(u.right - a[1]) <= 1) for u, v in zip(chunk, chunk[1:])):
                return True
    return False


def _fused(spans: list[tuple[float, float]], lines: list[TextLine]) -> list[tuple[float, float]]:
    """한 줄도 함께 차지 않은 이웃 구간은 한 열이다(가운데에 놓인 머리글과 왼쪽에 놓인 값)."""
    out = list(spans)
    k = 0
    while k + 1 < len(out):
        both = any(_touches(line, out[k]) and _touches(line, out[k + 1]) for line in lines)
        if both:
            k += 1
        else:
            out[k:k + 2] = [(out[k][0], out[k + 1][1])]
            k = max(k - 1, 0)
    return out


def _parted(line: TextLine, spans: list[tuple[float, float]]) -> bool:
    """칸 사이가 좁아 한 묶음으로 보이지만, 열마다 따로 그린 글이 둘 이상인 줄인지."""
    parts = [part for left, right in spans if (part := [word for word in line.words if word.left < right and word.right > left])]
    return len(parts) > 1 and sum(map(len, parts)) == len(line.words) and all(a[-1].glyphs[-1].run != b[0].glyphs[0].run for a, b in zip(parts, parts[1:]))


def _touches(line: TextLine, span: tuple[float, float]) -> bool:
    return any(word.left < span[1] and word.right > span[0] for word in line.words)


# ---------------------------------------------------------------- 행

def _shape(text: str) -> str:
    """값의 모양: 숫자는 9, 로마자는 A, 한글은 가로 줄인 글."""
    return re.sub(r"\s+", "", re.sub(r"[가-힣]+", "가", re.sub(r"[A-Za-z]+", "A", re.sub(r"[0-9]+", "9", text))))


def _hard(above: _Piece, below: _Piece, width: float) -> bool:
    """위 줄에 다음 낱말이 들어갈 자리가 있는데 줄이 바뀌었거나, 같은 모양의 값이 늘어선 것: 한 칸 안의 줄바꿈이 아니라 다른 행이다."""
    head = below.words[0].right - below.words[0].left
    if above.width + 0.25 * above.size + head <= width - 0.3 * above.size:
        return True
    if len(above.words) == len(below.words) == 1 and above.text[-1] not in "-/,(·" and len(above.text) < 8:
        return True                         # 짧은 낱말이 하나씩 늘어선 칸
    shape = _shape(above.text)
    return "9" in shape and shape == _shape(below.text)


def _flows(above: _Piece, below: _Piece, width: float) -> bool:
    """칸 너비를 채운 긴 글이 아래 줄로 이어지는지."""
    return len(above.text) >= 8 and " " in above.text and below.line - above.line <= 2 and not _hard(above, below, width)


@dataclass
class _Reading:
    rows: list[list[list[_Piece]]]   # 행 → 열 → 위에서 아래로 놓인 줄
    faults: float


def _group(pieces: list[list[_Piece]], linked, widths: list[float]) -> _Reading:
    """이어진 줄을 칸으로, 위아래로 겹치는 칸을 행으로 묶는다."""
    blocks: list[tuple[float, float, int, list[_Piece]]] = []
    faults = 0.0
    for column, members in enumerate(pieces):
        run: list[_Piece] = []
        for piece in members:
            if run and linked(run[-1], piece):
                faults += _hard(run[-1], piece, widths[column])
                run.append(piece)
                continue
            if run:
                blocks.append((run[0].top, run[-1].base, column, run))
            run = [piece]
        if run:
            blocks.append((run[0].top, run[-1].base, column, run))
    blocks.sort(key=lambda block: (block[0] + block[1]) / 2)
    rows: list[list] = []            # [위, 아래, 열 → 칸들]
    for top, base, column, run in blocks:
        height = base - top
        if rows and (min(rows[-1][1], base) - max(rows[-1][0], top)) > 0.3 * min(rows[-1][1] - rows[-1][0], height):
            row = rows[-1]
            row[0], row[1] = min(row[0], top), max(row[1], base)
            faults += 2 * (column in row[2])      # 같은 열의 이어지지 않은 두 칸이 한 행에 겹쳤다
            row[2].setdefault(column, []).extend(run)
        else:
            rows.append([top, base, {column: list(run)}])
    for column, width in enumerate(widths):     # 칸 너비를 채운 글이 대부분 아래 행으로 이어지면 한 칸을 여러 행으로 가른 것이다
        pairs = [(above[2][column][-1], below[2][column][0], 0 in above[2] and 0 in below[2]) for above, below in zip(rows, rows[1:])
                 if column in above[2] and column in below[2]]
        flowing = [named for upper, lower, named in pairs if _flows(upper, lower, width)]
        if len(flowing) >= 0.5 * len(pairs):
            faults += flowing.count(False)
    out = []
    for number, (top, _, cells) in enumerate(rows):
        faults += number > 0 and top - rows[number - 1][0] < 0.9 * min(run[0].size for run in cells.values())   # 한 줄 높이보다 가까운 두 행은 없다
        if number and len(cells) <= max(1, 0.34 * len(widths)):
            # 바로 위 칸 글에 이어질 수 있는 글만 있는 행이면 행이 아니라 줄바꿈으로 의심한다
            above = rows[number - 1][2]
            faults += all(column in above and not _hard(above[column][-1], run[0], widths[column]) for column, run in cells.items()) or 0.5 * (0 not in cells)
        deep = sorted((len(run) for run in cells.values()), reverse=True)
        if len(deep) > 1 and deep[1] >= 3:
            faults += deep[1] - 2                 # 두 칸이 나란히 여러 줄이면 한 칸의 줄바꿈으로 보기 어렵다
        out.append([sorted(cells.get(column, []), key=lambda piece: piece.base) for column in range(len(widths))])
    return _Reading(out, faults)


def _marks(values: list[float], tolerance: float) -> list[float]:
    out: list[list[float]] = []
    for value in sorted(values):
        if out and value - out[-1][-1] <= tolerance:
            out[-1].append(value)
        else:
            out.append([value])
    return [group[-1] for group in out]


def read_rows(pieces: list[list[_Piece]], widths: list[float], fences: list[float], header: bool) -> tuple[_Reading, bool]:
    """(가장 어긋남이 적은 행 읽기, 믿을 수 있는지). fences: 가로선·배경 가장자리의 높이. header: 첫 띠가 머리행인지."""
    band = lambda piece: bisect_right(fences, (piece.top + piece.base) / 2)  # noqa: E731
    pairs = [(a, b) for members in pieces for a, b in zip(members, members[1:]) if band(a) == band(b)]
    lines = {piece.line for members in pieces for piece in members}
    filled = Counter(piece.line for members in pieces for piece in members)
    busy = Counter(line_band for line_band, count in {(band(piece), piece.line): filled[piece.line] for members in pieces for piece in members}.items() if count > 1
                   for line_band in (line_band[0],))
    everything = {band(piece) for members in pieces for piece in members}
    if len(fences) >= 2 and len(everything) >= MIN_ROWS and sum(1 for number in everything if busy[number] <= 1) >= 0.8 * len(everything):
        # 가로선이 행마다 있다
        reading = _group(pieces, lambda a, b: band(a) == band(b), widths)
        return _merged_bands(reading, band), True
    first = min(everything)

    def fenced(test):
        return lambda a, b: band(a) == band(b) and (header and band(a) == first and len(fences) > 0 and len(everything) > 1 or test(a, b))

    readings: list[_Reading] = [_group(pieces, fenced(lambda a, b: False), widths)]
    for limit in _marks([b.base - a.base for a, b in pairs], 0.12 * min((piece.size for members in pieces for piece in members), default=1.0)):
        if limit <= 2.4 * max(a.size for a, _ in pairs):
            readings.append(_group(pieces, fenced(lambda a, b, limit=limit: b.base - a.base <= limit + 0.01), widths))
    # 줄 간격이 행 간격과 같은 표: 그 줄에 이어지는 글만 있을 때 잇는다
    follows = {id(b): not _hard(a, b, widths[b.column]) for a, b in pairs}
    named = {piece.line for piece in pieces[0]}
    trailing = {line for line in lines if (named and line not in named or filled[line] < 0.5 * len(widths))
                and all(follows.get(id(piece), False) for members in pieces for piece in members if piece.line == line)}
    if trailing:
        near = min(b.base - a.base for a, b in pairs) + 0.2
        readings.append(_group(pieces, fenced(lambda a, b: b.line in trailing and b.line == a.line + 1 and b.base - a.base <= near), widths))
    readings += _anchored(pieces, widths, band)
    best = min(readings, key=lambda reading: (reading.faults, len(reading.rows)))
    outline = lambda reading: [[len(cell) for cell in row] for row in reading.rows]  # noqa: E731
    body = len(best.rows) - 2           # 머리행을 묶는 방법만 다른 읽기는 같은 것으로 본다
    others = [reading for reading in readings if (outline(reading)[-body:] != outline(best)[-body:] if header and body >= MIN_ROWS else outline(reading) != outline(best))]
    margin = min((reading.faults for reading in others), default=best.faults + 9) - best.faults
    return best, best.faults <= 0.2 * max(len(best.rows), 3) and margin >= 1


def _anchored(pieces: list[list[_Piece]], widths: list[float], band) -> list[_Reading]:
    """첫 열의 글마다 한 행으로 보고 나머지 글을 가까운 행에 둔다. 줄 간격과 행 간격이 같아 간격으로는 나눌 수 없는 표(세로 가운데·위·아래 맞춤)."""
    anchors = pieces[0]
    if len(anchors) < MIN_ROWS or any(not _hard(a, b, widths[0]) for a, b in zip(anchors[1:], anchors[2:])):
        return []
    marks = [(piece.top + piece.base) / 2 for piece in anchors]
    out = []
    for mode in ("middle", "top", "bottom"):
        rows: list[list[list[_Piece]]] = [[[piece], *([] for _ in widths[1:])] for piece in anchors]
        faults, lost = 0.0, False
        for column, members in enumerate(pieces[1:], start=1):
            for piece in members:
                at = (piece.top + piece.base) / 2
                if mode == "middle":
                    row = min(range(len(marks)), key=lambda k: abs(marks[k] - at))
                elif mode == "top":
                    row = max(bisect_right(marks, at + 0.3 * piece.size) - 1, 0)
                else:
                    row = min(sum(1 for mark in marks if mark < at - 0.3 * piece.size), len(marks) - 1)
                lost = lost or band(piece) != band(anchors[row])
                rows[row][column].append(piece)
        if lost:
            continue
        for number, row in enumerate(rows):
            for column, cell in enumerate(row[1:], start=1):
                if not cell:
                    continue
                spot = {"middle": (cell[0].top + cell[-1].base) / 2, "top": (cell[0].top + cell[0].base) / 2, "bottom": (cell[-1].top + cell[-1].base) / 2}[mode]
                faults += abs(spot - marks[number]) > 0.35 * cell[0].size
                faults += sum(_hard(a, b, widths[column]) for a, b in zip(cell, cell[1:]))
        out.append(_Reading(rows, faults))
    return out


def _spread(pieces: list[list[_Piece]], widths: list[float], fences: list[float]) -> _Reading | None:
    """첫 열이 여러 행을 묶은 이름(세로 가운데에 한 번만 적은 분류)이면 묶음의 행마다 그 이름을 둔 읽기.
    이름마다 자기 묶음의 한가운데에 놓이고, 묶음들이 빈 행 없이 표 전체를 나눌 때만 그렇게 본다."""
    if len(widths) < 3 or len(pieces[0]) < 2:
        return None
    others = [[], *pieces[1:]]
    first = min(piece.line for members in others for piece in members)
    reading, sure = read_rows(others, widths, fences, header=True)
    labels = [piece for piece in pieces[0] if piece.line != first]
    if not sure or not labels or pieces[0][0].line != first or len(labels) >= 0.7 * (len(reading.rows) - 1):
        return None
    middles = []
    for row in reading.rows[1:]:
        spots = [piece for cell in row for piece in cell]
        middles.append((min(piece.top for piece in spots) + max(piece.base for piece in spots)) / 2)
    pitch = (middles[-1] - middles[0]) / max(len(middles) - 1, 1)
    rows, start, groups = [[[pieces[0][0]], *reading.rows[0][1:]]], 0, []
    for label in labels:
        at = (label.top + label.base) / 2
        end = next((k for k in range(start, len(middles)) if abs((middles[start] + middles[k]) / 2 - at) <= 0.3 * pitch), None)
        if end is None:
            return None
        rows += [[[label], *reading.rows[k + 1][1:]] for k in range(start, end + 1)]
        groups.append((label, range(start + 1, end + 2)))
        start = end + 1
    if start != len(middles) or all(len(group) == 1 for _, group in groups):
        return None
    for column in range(1, len(widths)):    # 이름처럼 묶음마다 가운데에 한 번만 적은 다른 열
        marks = [[piece for k in group for piece in rows[k][column]] for _, group in groups]
        if len(groups) > 1 and all(len(found) == 1 and abs(found[0].base - label.base) <= 0.3 * pitch for found, (label, _) in zip(marks, groups)):
            for found, (_, group) in zip(marks, groups):
                for k in group:
                    rows[k][column] = found
    return _Reading(rows, reading.faults)


def _merged_bands(reading: _Reading, band) -> _Reading:
    """한 띠에 든 줄은 모두 한 행이다."""
    rows: dict[int, list[list[_Piece]]] = {}
    for row in reading.rows:
        number = next(band(piece) for cell in row for piece in cell)
        into = rows.setdefault(number, [[] for _ in row])
        for column, cell in enumerate(row):
            into[column].extend(cell)
    return _Reading([[sorted(cell, key=lambda piece: piece.base) for cell in rows[number]] for number in sorted(rows)], reading.faults)


# ---------------------------------------------------------------- 표

def _fences(rulings: Rulings, left: float, right: float, top: float, bottom: float) -> list[float]:
    """표 너비의 대부분에 걸친 가로선과 배경 가장자리의 높이."""
    found: list[list] = []
    for line in sorted((line for group in (rulings.across, rulings.shades[0]) for line in group
                        if top <= line.at <= bottom and line.end > left and line.start < right), key=lambda line: line.at):
        if found and line.at - found[-1][0] <= 2.5:
            found[-1][1].append((line.start, line.end))
        else:
            found.append([line.at, [(line.start, line.end)]])
    out = []
    for at, spans in found:
        reached, total = left, 0.0
        for a, b in sorted(spans):
            a, b = max(a, reached), min(b, right)
            if b > a:
                total += b - a
                reached = b
        if total >= 0.6 * (right - left):
            out.append(at)
    return out


NAME_GAP = 0.5       # 머리글 사이로 보는 틈


def _names(line: TextLine, whole: bool) -> list[list[Word]]:
    """머리행의 칸 이름마다 그 낱말들. 한 칸의 글을 한 번에 그린 쪽에서는 따로 그렸고 낱말 사이보다 벌어진 자리에서도 나눈다."""
    out = [[line.words[0]]]
    for before, word in zip(line.words, line.words[1:]):
        gap = (word.left - before.right) / line.size
        if gap > NAME_GAP or whole and gap > 0.3 and before.glyphs[-1].run != word.glyphs[0].run:
            out.append([])
        out[-1].append(word)
    return out


def _placed(line: TextLine, starts: list[float]) -> dict[int, list[Word]]:
    """머리글의 왼쪽 끝(starts)으로 나눈 열마다 그 줄의 낱말. 낱말 사이만큼 띄고 이어지는 글이 열의 시작이 아닌 자리에 오면 옆 칸으로 넘친 글이다."""
    held: dict[int, list[Word]] = {}
    before, last = None, -1
    for word in line.words:
        column = bisect_right(starts, word.left + 1.5) - 1
        if before is not None and column > last and word.left - before.right <= 0.45 * line.size and abs(word.left - starts[column]) > 1.5 \
                and not (word.text[:1].isdigit() and word.glyphs[0].run != before.glyphs[-1].run):
            column = last
        held.setdefault(column, []).append(word)
        before, last = word, column
    return held


def _fits(line: TextLine, starts: list[float]) -> dict[int, list[Word]] | None:
    """열마다 그 줄의 낱말(_placed). 칸을 벗어났거나 한 칸에 떨어진 값이 둘 들면 None. 왼쪽에 맞춘 글이 비어 있는 옆 칸으로 넘친 것은 된다."""
    held = _placed(line, starts)
    for column, words in held.items():
        if column < 0:
            return None
        spilled = column + 1 < len(starts) and words[-1].right > starts[column + 1] + 0.5
        if spilled and (column + 1 in held or abs(words[0].left - starts[column]) > 1.5):
            return None
        for a, b in zip(words, words[1:]):
            if b.left - a.right > APART * line.size or a.text[-1:].isdigit() and b.text[:1].isdigit() and a.glyphs[-1].run != b.glyphs[0].run:
                return None
    return held


def _by_names(lines: list[TextLine], whole: bool) -> tuple[list[TextLine], list[tuple[float, float]]] | None:
    """머리글의 왼쪽 끝이 열의 시작인 표(Excel의 기본 맞춤: 글은 왼쪽, 숫자는 오른쪽). 숫자가 다음 열의 머리글과 붙어 보여 빈 띠로는 나눌 수 없다.
    아래 줄의 모든 낱말이 제 머리글과 다음 머리글 사이에 들고 한 칸에 떨어진 값이 둘 들지 않을 때만 그 열을 쓴다.
    왼쪽에 맞춘 글이 비어 있는 옆 칸으로 넘친 것은 된다. (머리행부터의 줄, 열 구간)."""
    for skipped in (0, 1):
        head, body = lines[skipped], lines[skipped + 1:]
        names = _names(head, whole)
        if skipped and len(_names(lines[0], whole)) >= len(names) or len(body) < MIN_ROWS - 1:
            break
        if len(names) < 3:
            continue
        starts = [chunk[0].left for chunk in names]
        rights = [chunk[-1].right for chunk in names]
        inside = all(a < b for a, b in zip(rights, starts[1:]))
        apart = False                       # 빈 띠로는 나뉘지 않는 자리가 있는지(머리글이 옆 열의 값과 세로로 겹치거나 닿을 듯하다)
        for line in body:
            held = _fits(line, starts)
            inside = inside and held is not None
            if not inside:
                break
            for column, words in held.items():
                following = starts[column + 1] if column + 1 < len(starts) else math.inf
                if words[-1].right <= following + 0.5:
                    rights[column] = max(rights[column], words[-1].right)
                    apart = apart or following - words[-1].right < SHORT_LANE * line.size
        if inside and apart:
            return lines[skipped:], [(start, min(right, starts[k + 1] - 0.5) if k + 1 < len(starts) else right) for k, (start, right) in enumerate(zip(starts, rights))]
    return None


def _under(names: list[list[Word]], found: list[tuple[float, float]], size: float) -> list[tuple[float, float]] | None:
    """값 열마다 제 머리글의 왼쪽 끝과 다음 머리글의 왼쪽 끝 사이에 하나씩 들면, 값이 없는 열까지 머리글마다 한 열로 둔 구간. 아니면 None."""
    starts = [chunk[0].left for chunk in names]
    held: dict[int, tuple[float, float]] = {}
    for left, right in found:
        at = bisect_right(starts, left + 0.3 * size) - 1
        if at < 0 or at in held or at + 1 < len(starts) and right >= starts[at + 1]:
            return None
        held[at] = (left, right)
    out = [(start, max(chunk[-1].right, held.get(k, (start, start))[1])) for k, (start, chunk) in enumerate(zip(starts, names))]
    return out if len(held) >= 2 and all(a[1] < b[0] for a, b in zip(out, out[1:])) else None


def _adrift(head: TextLine, body: list[TextLine], span: tuple[float, float]) -> bool:
    """이 구간에 머리글이 없거나, 머리글이 값들과 좌우로 전혀 겹치지 않는지(옆 열의 머리글이 붙어 온 것)."""
    names = [word for word in head.words if word.left < span[1] and word.right > span[0]]
    values = [word for line in body for word in line.words if word.left < span[1] and word.right > span[0]]
    return bool(values) and (not names or max(word.right for word in values) <= min(word.left for word in names) + 0.5
                             or max(word.right for word in names) <= min(word.left for word in values) + 0.5)


def _by_header(lines: list[TextLine], whole: bool, spans: list[tuple[float, float]]) -> tuple[list[TextLine], list[tuple[float, float]]] | None:
    """머리글은 왼쪽, 값은 오른쪽에 맞춰 머리글이 옆 열의 값과 겹쳐 보이는 표. 머리글만 있는 열과, 머리글이 없거나 값 위에 놓이지 않은 열이 함께 생기면,
    아래 줄만으로 나눈 열의 수가 머리글의 수와 같거나 머리글 사이마다 하나씩 드는지 보고 그 열을 쓴다. (머리행부터의 줄, 열 구간)."""
    for skipped in (0, 1):
        head, body = lines[skipped], lines[skipped + 1:]
        if skipped and len(lines[0].chunks(NAME_GAP)) >= len(head.chunks(NAME_GAP)):
            break                           # 첫 줄이 표 위의 제목일 때만 둘째 줄을 머리글로 본다
        if len(body) < MIN_ROWS or all(any(_touches(line, span) for line in body) for span in spans) or not any(_adrift(head, body, span) for span in spans):
            continue
        found = _fused(_columns(body, whole), body)
        names = _names(head, whole)
        if len(names) < 3:
            continue
        if len(found) == len(names):
            return lines[skipped:], found
        if (placed := _under(names, found, head.size)) is not None:
            return lines[skipped:], placed
    return None


def _ruled_part(lines: list[TextLine], spans: list[tuple[float, float]], rulings: Rulings) -> list[TextLine] | None:
    """끝이 같은 가로선이 둘 이상인데 그 너비 밖에 놓인 열이 있으면(표 옆의 여백 글), 가로선 안쪽 글만 남긴 줄들."""
    top, bottom = lines[0].top - 1.5 * lines[0].size, lines[-1].base + 1.5 * lines[-1].size
    rules = [rule for group in (rulings.across, rulings.shades[0]) for rule in group if top <= rule.at <= bottom]
    for rule in rules:
        same = {round(other.at) for other in rules if abs(other.start - rule.start) <= 4 and abs(other.end - rule.end) <= 4}
        held = [span for span in spans if rule.start - 2 <= span[0] and span[1] <= rule.end + 2]
        outside = [span for span in spans if span[1] < rule.start or span[0] > rule.end]
        if max(same) - min(same) > lines[0].size and len(held) > 1 and outside and len(held) + len(outside) == len(spans):
            out = []
            for line in lines:
                words = [word for word in line.words if word.left >= rule.start - 2 and word.right <= rule.end + 2]
                if words:
                    out.append(TextLine(words, line.top, line.base, line.size))
            return out
    return None


def _prose(pieces: list[list[_Piece]], widths: list[float]) -> bool:
    """열마다 글이 아래로 이어지는 여러 단 본문인지(표라면 이름·값처럼 이어지지 않는 열이 있다)."""
    flowing = []
    for members, width in zip(pieces, widths):
        pairs = [(a, b) for a, b in zip(members, members[1:]) if b.base - a.base <= 2.2 * a.size]
        flowing.append(bool(pairs) and sum(1 for a, b in pairs if _flows(a, b, width)) >= 0.5 * len(pairs))
    wordy = all(members and sum(len(piece.words) for piece in members) >= 3.5 * len(members) and sum(len(piece.text) for piece in members) >= 20 * len(members)
                for members in pieces)
    return wordy or all(flowing)


def _texts(rows: list[list[list[_Piece]]], edges: list[tuple[float, float]], writer: Writer) -> list[list[str]]:
    """칸마다 놓인 줄을 글로 적는다. 칸 너비 때문에 나뉜 낱말은 잇는다."""
    cells = [[cell_lines([glyph for piece in cell for glyph in piece.glyphs], writer) if cell else [] for cell in row] for row in rows]
    boxes = [(left - 0.5, 0.0, right + 0.5, 0.0) for left, right in edges]
    before = writer.by_word
    writer.by_word = wrapping([(lines, boxes[column]) for row in cells for column, lines in enumerate(row) if lines], writer.space)
    out = [[join_lines(lines, boxes[column], writer) for column, lines in enumerate(row)] for row in cells]
    writer.by_word = before
    return out


def _pieces(lines: list[TextLine], edges: list[float], spans: list[tuple[float, float]]) -> list[list[_Piece]]:
    """줄마다 열에 든 글. 열 사이 띠를 지나는 글(여러 열에 걸친 머리글)은 시작한 열에 둔다."""
    out: list[list[_Piece]] = [[] for _ in edges[1:]]
    for number, line in enumerate(lines):
        held: dict[int, list[Word]] = {}
        previous = None
        spanning = _crosses(line, spans)
        for word in line.words:
            column = min(max(bisect_right(edges, (word.left + word.right) / 2) - 1, 0), len(edges) - 2)
            if spanning and previous is not None and word.left - previous[1].right <= 0.45 * line.size:
                column = previous[0]
            held.setdefault(column, []).append(word)
            previous = column, word
        for column, words in held.items():
            out[column].append(_Piece(number, column, words, line.top, line.base, line.size))
    return out


def _after_blank_row(above: list[TextLine], line: TextLine, pitches: list[float]) -> bool:
    """값이 없는 행 하나를 건너뛴 같은 표의 줄인지: 행 간격이 고르고 꼭 두 행만큼 떨어졌으며, 글마다 위 행들의 같은 자리에 같은 모양(숫자·글)이 있다."""
    even = sorted(pitches)[len(pitches) // 2]
    if max(pitches[-4:]) - min(pitches[-4:]) > 0.12 * line.size or abs(line.base - above[-1].base - 2 * even) > 0.2 * line.size:
        return False
    shape = lambda chunk: _shape("".join(word.text for word in chunk))  # noqa: E731
    numeric = lambda chunk: not re.search("[A가]", shape(chunk))  # noqa: E731
    numbers = 0
    for chunk in line.chunks():
        same = [other for before in above for other in [*before.chunks(), *([word] for word in before.words)] if other[0].left < chunk[-1].right and other[-1].right > chunk[0].left]
        if not any(numeric(other) == numeric(chunk) for other in same):
            return False
        numbers += numeric(chunk)
    first = shape(line.chunks()[0])
    return numbers >= 2 or "9" in first and any(shape(before.chunks()[0]) == first for before in above)


def _run(lines: list[TextLine], start: int, fenced, whole: bool) -> int:
    """start에서 시작해 같은 열에 맞는 줄이 이어지는 끝(다음 줄 번호)."""
    end, spans, pitches = start + 1, _spans(lines[start:start + 1], APART * lines[start].size), []
    last = start + 1                    # 여러 묶음인 줄까지의 끝
    heads = [[chunk[0].left for chunk in names] for line in lines[start:start + 2] if len(names := _names(line, whole)) >= 3]
    while end < len(lines) and end - start < MAX_LINES:
        line, before = lines[end], lines[end - 1]
        size = _size(lines[start:end])
        pitch = line.base - before.base
        usual = sorted(pitches)[len(pitches) // 2] if pitches else 0.0
        if pitch > REACH * size or len(pitches) >= 3 and pitch > 2.2 * max(usual, 1.3 * size) or line.size > 1.35 * size or line.size < 0.6 * size:
            break
        several = len(line.chunks()) > 1
        held = lines[start + 1:end] if end - start >= 3 else lines[start:end]   # 첫 줄은 여러 열에 걸친 머리글일 수 있다
        spans = _columns(held)
        several = several or whole and _parted(line, spans)
        if _crosses(line, spans):
            if several and end - start <= 2:      # 머리행이 여러 줄이면 아래 줄의 열을 따른다
                pass
            elif several and any(_fits(line, starts) and all(_fits(each, starts) for each in lines[max(start + 2, end - 2):end]) for starts in heads):
                pass                              # 머리글 칸 안에 놓였거나 비어 있는 옆 칸으로 넘친 글
            elif not (end + 1 < len(lines) and end - start >= 3 and not several and pitch <= 1.25 * max(usual, 1.0)
                      and lines[end + 1].base - line.base <= 1.25 * max(usual, 1.0)
                      and len(lines[end + 1].chunks()) > 1 and not _crosses(lines[end + 1], spans)):
                break
        if len(pitches) >= 3 and pitch > (1.6 if several else 1.25) * max(pitches):
            if not (several and _after_blank_row(lines[max(start + 1, end - 4):end], line, pitches)):
                break                       # 행 간격보다 더 띄운 줄: 다음 표나 그 제목
        else:
            pitches.append(pitch)
        end += 1
        if several:
            last = end
    spans = _columns(lines[start:last], whole)
    while last < end:
        above = lines[max(start, last - 2):last]
        if _follows(above, lines[last], spans, fenced):
            last += 1                   # 마지막 행의 칸에서 이어지는 글
        elif last + 1 < end and lines[last + 1].base - lines[last].base <= 0.9 * lines[last].size and _follows(above, lines[last + 1], spans, fenced):
            last += 2                   # 가운데 맞춤 때문에 첫 칸보다 위에 놓인 긴 글로 시작하는 마지막 행
        else:
            break
    return last


def _follows(above: list[TextLine], line: TextLine, spans: list[tuple[float, float]], fenced) -> bool:
    """표 아래의 한 묶음 줄이 바로 위 칸 글에 이어지거나, 첫 칸만 찬 마지막 행인지."""
    if line.right <= spans[0][1] + 1 and line.base - above[-1].base <= 2.8 * line.size:
        first = [word for word in above[-1].words if word.left < spans[0][1]]
        shape = _shape(line.text)
        return bool(first) and "9" in shape and shape == _shape(" ".join(word.text for word in first))
    span = next((span for span in spans[1:] if span[0] - 1 <= line.left and line.right <= span[1] + 0.6 * line.size), None)
    if span is None or fenced(above[-1], line):
        return False
    for before in reversed(above):
        words = [word for word in before.words if word.left < span[1] and word.right > span[0]]
        if words:
            head = line.words[0].right - line.words[0].left
            full = words[-1].right - words[0].left + head + 0.25 * line.size > span[1] - span[0] or abs(words[0].left - line.left) <= 1
            return line.base - before.base <= 1.9 * line.size and full
    return False


def _boxed(lines: list[TextLine], rulings: Rulings) -> bool:
    """글 묶음마다 따로 상자를 그려 둔 그림(흐름도·조직도·카드)인지. 표의 칸 배경은 서로 붙어 있고 그림의 상자는 떨어져 있다."""
    boxes = sorted({box for box, _ in rulings.outlines}, key=lambda box: (box[2] - box[0]) * (box[3] - box[1]))
    if len(boxes) < 3:
        return False
    held: Counter = Counter()
    rows: set[Box] = set()               # 한 줄에 여러 묶음이 든 상자는 카드가 아니라 표의 행 배경이다
    total = 0
    for line in lines:
        seen = set()
        for chunk in line.chunks():
            total += 1
            x, y = (chunk[0].left + chunk[-1].right) / 2, (line.top + line.base) / 2
            holder = next((box for box in boxes if box[0] <= x <= box[2] and box[1] <= y <= box[3]), None)
            if holder is not None:
                held[holder] += 1
                if holder in seen:
                    rows.add(holder)
                seen.add(holder)
    apart = [box for box in held if box not in rows and not any(other is not box and min(box[3], other[3]) - max(box[1], other[1]) > 0.5 * (box[3] - box[1])
                                            and (abs(other[0] - box[2]) <= 3.5 or abs(other[2] - box[0]) <= 3.5) for other in held)]
    return len(apart) >= 3 and sum(held[box] for box in apart) >= 0.5 * total


def find_tables(glyphs: list[Glyph], rulings: Rulings, writer: Writer) -> tuple[list[Aligned], list[Doubt]]:
    """괘선으로 칸이 나뉘지 않은 글자에서 정렬로 찾은 표와, 표로 보이지만 칸을 정하지 못한 자리."""
    lines = text_lines(glyphs)
    whole = _whole_cells(lines)
    tables: list[Aligned] = []
    doubts: list[Doubt] = []

    def fenced(above: TextLine, below: TextLine) -> bool:
        return any(above.base - 1 <= rule.at <= below.top + 1 and rule.end > below.left and rule.start < below.right for rule in rulings.across)

    at = 0
    while at < len(lines):
        if len(lines[at].chunks()) < 2:
            at += 1
            continue
        end = _run(lines, at, fenced, whole)
        if end - at < MIN_ROWS:
            at += 1
            continue
        found = _table(lines[at:end], rulings, writer, whole)
        if found is None:
            at += 1 if end - at < 6 else 2
            continue
        (tables if isinstance(found, Aligned) else doubts).append(found)
        at = end
    return tables, doubts


def _table(lines: list[TextLine], rulings: Rulings, writer: Writer, whole: bool) -> Aligned | Doubt | None:
    size = _size(lines)
    best = None
    for skipped in range(0, min(3, len(lines) - 2)):      # 여러 열에 걸친 머리글은 열을 정할 때 뺀다
        spans = _fused(_columns(lines[skipped:], None if skipped else whole), lines[skipped:])
        if any(not _crosses(line, spans) for line in lines[:skipped]):
            continue
        if best is None or len(spans) > len(best):
            best = spans
    spans = best or []
    named = _by_names(lines, whole)
    titled = named or _by_header(lines, whole, spans)
    over: list[list[Word]] = []                            # 머리글 위의 묶음 이름('온도'·'유량')
    if titled is not None:
        groups = _names(lines[0], whole) if len(titled[0]) < len(lines) else []
        starts = [chunk[0].left for chunk in _names(titled[0][0], whole)]
        if len(groups) > 1 and all(min(abs(chunk[0].left - start) for start in starts) <= 0.5 * size for chunk in groups):
            over = groups
        above = lines[0]
        lines, spans = titled
    if len(spans) < 2:
        return None
    if (inside := _ruled_part(lines, spans, rulings)) is not None:
        return _table(inside, rulings, writer, whole) if len(inside) >= MIN_ROWS else None
    several = [line for line in lines if len(line.chunks()) > 1]
    chunks = [chunk for line in several for chunk in line.chunks()]
    if sum(len(word.glyphs) for chunk in chunks for word in chunk) / len(chunks) > PROSE:
        return None
    edges = [spans[0][0] - size, *((a[1] + b[0]) / 2 for a, b in zip(spans, spans[1:])), spans[-1][1] + size]
    left, right = spans[0][0], spans[-1][1]
    fences = _fences(rulings, left, right, lines[0].top - 1.5 * size, lines[-1].base + 1.5 * size)
    inner = [at for at in fences if lines[0].base < at < lines[-1].top]
    if len(spans) == 2 and len(inner) < 2:
        return None                                        # 이름과 값 두 줄짜리 목록은 줄 글자로도 뜻이 남는다
    if _boxed(lines, rulings):
        return None
    pieces = _pieces(lines, edges, spans)
    if named is not None:
        placed = [_placed(line, starts) for line in lines]
        pieces = [[_Piece(number, column, held[column], line.top, line.base, line.size) for number, (line, held) in enumerate(zip(lines, placed)) if column in held]
                  for column in range(len(spans))]
    if titled is not None:                                 # 머리글은 놓인 자리가 아니라 차례로 열에 맞춘다
        for column, (members, chunk) in enumerate(zip(pieces, _names(lines[0], whole))):
            members[:] = [_Piece(0, column, chunk, lines[0].top, lines[0].base, lines[0].size), *(piece for piece in members if piece.line)]
    widths = [max((piece.width for piece in members), default=0.0) for members in pieces]
    if _prose(pieces, widths):
        return None
    reading, sure = read_rows(pieces, widths, inner, header=True)
    if len(reading.rows) < MIN_ROWS:
        return None
    if (spread := _spread(pieces, widths, inner)) is not None:
        reading, sure = spread, True
    box = (left, lines[0].top, right, lines[-1].base)
    used = {glyph.index for line in lines for word in line.words for glyph in word.glyphs}
    filled = [sum(1 for cell in row if cell) for row in reading.rows]
    if sum(filled) < (0.25 if named else 0.45) * len(spans) * len(filled) or sum(1 for count in filled if count > 1) < 0.6 * len(filled):
        return None
    if not sure:
        return Doubt("lines", box, lines[0].text, len(reading.rows), used=used)
    if over:
        top: list[list[_Piece]] = [[] for _ in spans]
        for chunk in over:
            column = min(range(len(starts)), key=lambda k: abs(starts[k] - chunk[0].left))
            top[column] = [_Piece(-1, column, chunk, above.top, above.base, above.size)]
        reading.rows.insert(0, top)
        box = (left, above.top, right, box[3])
        used |= {glyph.index for word in above.words for glyph in word.glyphs}
    return Aligned(_texts(reading.rows, spans, writer), box, edges, used)


# ---------------------------------------------------------------- 만든 표가 글자의 자리와 맞는지

def loose_ends(table: Box, xs: list[float], glyphs: list[Glyph]) -> list[Doubt]:
    """표 바로 위·아래에 표의 열에 맞는 줄이 표 밖에 남았는지. glyphs: 표에 들지 않은 글자."""
    left, top, right, bottom = table
    out = []
    for line in text_lines([glyph for glyph in glyphs if glyph.right > left and glyph.left < right]):
        if not (-0.8 * line.size <= top - line.base <= 1.4 * line.size or -0.8 * line.size <= line.top - bottom <= 1.4 * line.size):
            continue
        columns = {min(max(bisect_right(xs, (word.left + word.right) / 2) - 1, 0), len(xs) - 2) for word in line.words}
        inside = all(any(a - 1 <= chunk[0].left and chunk[-1].right <= b + 1 for a, b in zip(xs, xs[1:])) for chunk in line.chunks())
        if inside and (len(columns) > 1 or line.base > bottom and columns != {0} and len(xs) > 3):
            out.append(Doubt("edge", (line.left, line.top, line.right, line.base), line.text, 1))
    return out


def packed_cells(cells: list[list[Glyph]], box: Box) -> Doubt | None:
    """한 열의 여러 행에서 같은 자리가 넓게 비어 있으면(사이 세로선이 없는 두 열) 알린다. cells: 그 열의 행마다 놓인 글자."""
    lines = [line for cell in cells for line in text_lines(cell)[:1]]
    apart = [line for line in lines if len(line.chunks()) > 1]
    if len(apart) < MIN_ROWS or len(apart) < 0.5 * len(lines) or len(_spans(apart, SHORT_LANE * _size(apart))) < 2:
        return None
    return Doubt("columns", box, apart[0].text, len(apart))


# ---------------------------------------------------------------- 괘선 표의 한 행에 든 여러 행

def split_row(cells: list[list[Glyph]], edges: list[float], writer: Writer) -> tuple[list[list[str]] | None, bool]:
    """괘선으로 나눈 한 행에 가로선 없이 여러 행이 들어 있으면 나눈 행들. (나눈 행 또는 None, 여러 행으로 보이지만 정하지 못했는지)."""
    lines = text_lines([glyph for cell in cells for glyph in cell])
    if len(lines) < 2:
        return None, False
    owner = {id(glyph): column for column, cell in enumerate(cells) for glyph in cell}
    pieces: list[list[_Piece]] = [[] for _ in cells]
    for number, line in enumerate(lines):
        held: dict[int, list[Word]] = {}
        for word in line.words:
            parts: dict[int, list[Glyph]] = {}
            for glyph in word.glyphs:
                parts.setdefault(owner[id(glyph)], []).append(glyph)
            for column, members in parts.items():
                held.setdefault(column, []).append(Word(members, members[0].left, max(g.right for g in members)))
        for column, words in held.items():
            pieces[column].append(_Piece(number, column, words, line.top, line.base, line.size))
    deep = sorted((len(members) for members in pieces if members), reverse=True)
    if len(deep) < 2 or deep[1] < 2:
        return None, False
    widths = [max((piece.width for piece in members), default=0.0) for members in pieces]
    reading, sure = read_rows(pieces, widths, [], header=False)
    if len(reading.rows) < 2:
        return None, False
    count = len(reading.rows)
    whole = _group(pieces, lambda a, b: True, widths).faults - reading.faults   # 한 행으로 볼 때 더 어긋나는 정도
    paired = sum(1 for row in reading.rows if sum(1 for cell in row if cell) > 1)
    lone = any(members and sum(1 for row in reading.rows if row[column]) == 1 for column, members in enumerate(pieces))
    if whole < 2 or paired < 0.5 * count:
        return None, False
    if count == 2 and (lone or not any(len(members) == 2 and "9" in _shape(members[0].text) and _shape(members[0].text) == _shape(members[1].text) for members in pieces)):
        return None, False              # 두 줄로 쓴 머리글('판독값 / 평균')과 가를 근거가 없다
    if not sure or lone and count > 2 and not reading.rows[0][0] or any(not row[0] for row in reading.rows):
        return None, count >= 3
    spans = [(edges[k] + 1, edges[k + 1] - 1) for k in range(len(cells))]
    return _texts(reading.rows, spans, writer), False
