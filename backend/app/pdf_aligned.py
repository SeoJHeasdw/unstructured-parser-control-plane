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

from app import pdf_lanes
from app.pdf_glyphs import SMALLER, Glyph, Writer, cell_lines, cell_padding, join_lines, offset, wrapping
from app.pdf_rulings import Box, Rulings
from app.pdf_sketch import Sketches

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
_LISTED = re.compile(r"[-–—−•·ㆍ․‣▪■□◆◇○●◦ㅇ※*▶▷►✓￮￭∘❍❏❑◈▫]\s?\S")
_ORDERED = re.compile(r"(?!(?:e\.\s?g|i\.\s?e)\b)(?:\(?(?:\d{1,2}|[가-하]|[a-zA-Z]|[IVXⅠ-Ⅻ]+)[.)]|[①-⑳])\s*\S")
_MARK = re.compile(r"[-–—−•·ㆍ․‣▪■□◆◇○●◦ㅇoO※*▶▷►✓￮￭∘❍❏❑◈▫\uf000-\uf0ff]|\(?(?:\d{1,2}|[가-하]|[a-zA-Z]|[ivx]{2,5})[.)]|\d{1,2}(?:\.\d{1,2}){1,3}\.?|[①-⑳]")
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
    spaced: bool = False            # 행 사이가 줄 간격보다 눈에 띄게 벌어져 행이 분명한 표


@dataclass
class Doubt:
    """표로 보이지만 칸을 정하지 못한 자리. kind: lines(줄 글자로 남음) · rows(여러 행이 한 행에 있음) · columns(떨어진 값들이 한 칸에 있음) ·
    edge(표 바로 위·아래에 같은 열에 맞는 줄이 표 밖으로 남음) · drawing(도식·그래프 안의 글) ·
    tinted(글 없이 색으로만 표시한 칸)."""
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

def _raised(strip: list[Glyph], members: list[Glyph]) -> bool:
    """strip의 글자가 모두 members의 글자 바로 뒤에 올려 쓴 첨자인지(줄보다 높이 올라가 높이가 거의 겹치지 않는 첨자)."""
    near = strip[0]
    if near.size > SMALLER * members[0].size or len(strip) > 60:
        return False
    before = None
    for glyph in sorted(strip, key=lambda g: g.left):
        if not (before is not None and glyph.left - before.right <= 0.3 * glyph.size
                or any(-0.1 * other.size <= glyph.left - other.right <= 0.3 * other.size and offset(glyph, other) == "sup" for other in members)):
            return False
        before = glyph
    return True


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
            best = next((entry for entry in lines if entry[1] - 1.2 * entry[2][0].size < base < entry[1] and _raised(strip, entry[2])), None)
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


def read_rows(pieces: list[list[_Piece]], widths: list[float], fences: list[float], header: bool, lone: bool = False) -> tuple[_Reading, bool]:
    """(가장 어긋남이 적은 행 읽기, 믿을 수 있는지). fences: 가로선·배경 가장자리의 높이. header: 첫 띠가 머리행인지. lone: 띠 안에서 행 간격으로 떨어져 홀로 놓인 줄을 제 행으로 둘지."""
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
        merged = _merged_bands(reading, band)
        return _lone_lines(merged, widths) if lone else merged, True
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


def _topped(pieces: list[list[_Piece]]) -> _Reading | None:
    """첫 열과 또 한 열이 늘 같은 높이에 함께 있고 그 사이의 줄이 모두 위 행에 이어지는 표(위 맞춤). 가운데 맞춤으로도 읽히면 정하지 않는다."""
    held = [{piece.line: piece for piece in members} for members in pieces]
    if not held[0]:
        return None
    total = max(line for column in held for line in column) + 1
    for column in held[1:]:
        starts = sorted(column)
        if len(starts) < 5 or starts[0] or not set(starts[1:]) <= set(held[0]):       # 머리행의 첫 칸은 비어 있을 수 있다
            continue
        counts = [after - at - 1 for at, after in zip(starts, [*starts[1:], total])]
        below = 0                       # 가운데 맞춤이면 행마다 위아래 줄 수가 같다
        for count in counts:
            below = count - below
            if below < 0:
                break
        if below == 0:
            continue
        rows: list[list[list[_Piece]]] = []
        nearer, good = 0, True
        base, size = 0.0, pieces[0][0].size
        for line in range(total):
            found = [(at, members[line]) for at, members in enumerate(held) if line in members]
            if line in column:
                rows.append([[] for _ in pieces])
                start = column[line].base
                after = next((column[other].base for other in starts if other > line), None)
            elif found and after is not None:
                here = found[0][1].base
                if len(found) == 1 and not found[0][0] and here - base > max(1.7 * size, after - here - 0.2 * size) and after - here > 1.7 * size:      # 위아래로 떨어진 묶음 제목('STATUS')
                    rows.append([[found[0][1]], *([] for _ in pieces[1:])])
                    base = start = here
                    continue
                good = good and here - base <= after - here + 0.2 * size
                nearer += here - base < after - here - 0.3 * size
                good = good and all(rows[-1][at] or 2 * (here - start) < after - here for at, _ in found)
            for at, piece in found:
                base = piece.base
                rows[-1][at].append(piece)
        if good and nearer:
            return _Reading(rows, 0.0)
    return None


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


def _lone_lines(reading: _Reading, widths: list[float]) -> _Reading:
    """이름과 같은 높이의 값 위에, 이름 없이 행 간격만큼 떨어져 홀로 놓인 줄('and')을 제 행으로 뗀다. 칸을 채워 접힌 글은 떼지 않는다."""
    names = [piece.base for row in reading.rows for piece in row[0]]
    pitch = min((below - above for above, below in zip(names, names[1:])), default=0.0)
    rows: list[list[list[_Piece]]] = []
    for row in reading.rows:
        lines = sorted({piece.line: piece.base for cell in row for piece in cell}.items(), key=lambda entry: entry[1])
        top = [piece for cell in row for piece in cell if piece.line == lines[0][0]]
        if rows and len(lines) > 1 and len(top) == 1 and row[0] and row[0][0].line == lines[1][0]:
            piece, before = top[0], max(other.base for cell in rows[-1] for other in cell)
            under = next((other for other in row[piece.column] if other.line == lines[1][0]), None)
            if under is not None and min(piece.base - before, under.base - piece.base) >= 0.9 * pitch and _hard(piece, under, widths[piece.column]):
                rows.append([[piece] if column == piece.column else [] for column in range(len(row))])
                row = [[other for other in cell if other is not piece] for cell in row]
        rows.append(row)
    return _Reading(rows, reading.faults)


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
    padding = cell_padding([(lines, boxes[column]) for row in cells for column, lines in enumerate(row) if lines])
    writer.by_word = wrapping([(lines, boxes[column], padding) for row in cells for column, lines in enumerate(row) if lines], writer.space)
    out = [[join_lines(lines, boxes[column], writer, padding) for column, lines in enumerate(row)] for row in cells]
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


def _same_columns(above: list[TextLine], line: TextLine) -> bool:
    """세 묶음 넘게 위의 한 줄과 같은 자리에서 시작하고 끝 묶음의 모양('Class 2')도 같은 줄: 행 사이가 고르지 않아도(그림이 든 행) 같은 표다."""
    chunks = line.chunks()
    if len(chunks) < 3:
        return False
    for before in above:
        others = before.chunks()
        if (sum(any(abs(chunk[0].left - other[0].left) <= 1 for other in others) for chunk in chunks) >= 3
                and abs(chunks[-1][0].left - others[-1][0].left) <= 1 and "9" in (shape := _shape("".join(word.text for word in chunks[-1])))
                and shape == _shape("".join(word.text for word in others[-1]))):
            return True
    return False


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
        same = pitch <= 1.5 * REACH * size and _same_columns(lines[start:end], line)
        if not same and (pitch > REACH * size or len(pitches) >= 3 and pitch > 2.2 * max(usual, 1.3 * size)) or line.size > 1.35 * size or line.size < 0.6 * size:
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
            if not (same or several and _after_blank_row(lines[max(start + 1, end - 4):end], line, pitches)):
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
    span = next((span for span in spans[1:] if span[0] - 1 <= line.left and line.right <= span[1] + (2.0 if span is spans[-1] and abs(line.left - span[0]) <= 1 else 0.6) * line.size), None)       # 마지막 열은 지금까지의 글보다 넓을 수 있다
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


def find_tables(glyphs: list[Glyph], rulings: Rulings, writer: Writer, lone: bool = False) -> tuple[list[Aligned], list[Doubt]]:
    """괘선으로 칸이 나뉘지 않은 글자에서 정렬로 찾은 표와, 표로 보이지만 칸을 정하지 못한 자리."""
    lines = text_lines(glyphs)
    whole = _whole_cells(lines)
    tables: list[Aligned] = []
    doubts: list[Doubt] = []
    sketches = Sketches(rulings)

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
        found = _table(lines[at:end], rulings, writer, whole, lone)
        if found is None:
            at += 1 if end - at < 6 else 2
            continue
        if sketches.hold(found.box, found.edges[1:-1] if isinstance(found, Aligned) else []):
            found = Doubt("drawing", found.box, lines[at].text)
        (tables if isinstance(found, Aligned) else doubts).append(found)
        at = end
    for doubt in [doubt for doubt in doubts if doubt.kind == "lines"]:
        if doubt not in doubts or (found := _by_lanes(lines, doubt, writer)) is None or sketches.hold(found.box, found.edges[1:-1]) or any(table.used & found.used and not table.used <= found.used for table in tables):
            continue
        tables = [table for table in tables if not table.used & found.used] + [found]
        doubts = [other for other in doubts if not other.used & found.used]
    for table in list(tables):              # 크게 벌어진 행 앞에서 끊긴 표: 행 사이가 분명히 벌어졌거나 앞부분이 똑같이 읽힐 때만 다시 읽은 것을 쓴다
        if table not in tables or len(table.edges) < 4 or (found := _by_lanes(lines, table, writer)) is None or not found.used >= table.used or found.box[1] < table.box[1] - 1:
            continue
        if (found.spaced or found.rows[:len(table.rows) - 1] == table.rows[:-1]) and not any(other.used & found.used and not other.used <= found.used for other in tables):
            tables = [other for other in tables if not other.used & found.used] + [found]
            doubts = [other for other in doubts if not other.used & found.used]
    return tables, doubts


def _by_lanes(lines: list[TextLine], doubt: Doubt | Aligned, writer: Writer) -> Aligned | None:
    """칸을 정하지 못한 자리를, 쪽 내내 열 자리가 같은 표의 한 토막으로 보고 위아래로 넓혀 다시 읽는다(app/pdf_lanes.py)."""
    middle = min(range(len(lines)), key=lambda k: abs(lines[k].top - doubt.box[1]))
    starts = pdf_lanes.lanes(lines, middle)
    if len(starts) < 3 or not pdf_lanes.fits(lines[middle], starts):
        return None
    first, last = pdf_lanes.region(lines, middle, starts)
    held = lines[first:last]
    if len(held) < MIN_ROWS or (rows := pdf_lanes.rows(held, starts)) is None:
        return None
    if sum(len(word.glyphs) for line in held for word in line.words) > PROSE * sum(1 for row in rows for cell in row if cell) * 2:
        return None
    size = _size(held)
    spans = [(start, max(words[-1].right for row in rows for _, words in row[column]) if any(row[column] for row in rows) else start) for column, start in enumerate(starts)]
    edges = [starts[0] - size, *(start - 0.5 * size for start in starts[1:]), max(right for _, right in spans) + size]
    pieces = [[[_Piece(number, column, words, held[number].top, held[number].base, held[number].size) for number, words in cell] for column, cell in enumerate(row)] for row in rows]
    return Aligned(_texts(pieces, spans, writer), (starts[0], held[0].top, max(right for _, right in spans), held[-1].base), edges, {glyph.index for line in held for word in line.words for glyph in word.glyphs},
                   pdf_lanes.spaced(held, rows))


_BLANK = re.compile(r".*[:：]|\(?(?:인|서명|서명 또는 인|인감|날인)\)?|[.년월일\s]*")


def _to_fill_in(lines: list[TextLine]) -> bool:
    """이름표와 채워 넣을 빈자리뿐인 서명란·날짜란인지."""
    ends = [" ".join(word.text for word in line.chunks()[-1]) for line in lines]
    signed = sum(1 for line, end in zip(lines, ends) if _BLANK.fullmatch(end) and re.search(r"[:：]|년|\.|서명|날인", line.text) or re.search(r"(?:귀\s?하|귀\s?중)$", line.text))
    return signed >= 0.6 * len(lines)


def _labelled(lines: list[TextLine]) -> bool:
    """'발 행 일 2015년 2월'처럼 벌려 쓴 이름표와 값 하나뿐인 목록인지."""
    parts = [[re.sub(r"\W", "", "".join(word.text for word in chunk)) for chunk in line.chunks()] for line in lines]
    spread = [row for row in parts if len(row) >= 3 and all(len(text) == 1 for text in row[:-1])]
    return len(spread) >= 0.6 * len(lines) and all(len(row) <= 2 or row in spread for row in parts)


def _spelled(lines: list[TextLine]) -> bool:
    """'회  사  명 :'처럼 이름을 한 글자씩 벌려 쓴 서식 줄이 대부분인지: 글자마다 칸으로 나누면 이름이 토막 난다."""
    found = 0
    for line in lines:
        texts = ["".join(word.text for word in chunk) for chunk in line.chunks(0.5)]
        end = next((k for k, text in enumerate(texts) if text[:1] in ":："), 0)
        found += end > 1 and sum(1 for text in texts[:end] if re.fullmatch("[가-힣]", text)) >= max(2, end - 1)
    return found >= 0.6 * len(lines)


def _side_by_side(lines: list[TextLine]) -> bool:
    """글머리 기호가 붙은 긴 글이 두 단으로 나란한지(발표 자료). 단마다 따로 읽는 글이다."""
    lanes: list[float] = []
    size, long = _size(lines), 0
    for line in lines:
        chunks = [" ".join(word.text for word in chunk) for chunk in line.chunks()]
        starts = [chunk[0].left for chunk in line.chunks()]
        lanes += [left for left, text in zip(starts, chunks) if (_MARK.fullmatch(text.split()[0]) or _LISTED.match(text)) and all(abs(left - other) > 0.5 * size for other in lanes)]
        long += all(len(text) >= 12 for text in chunks if not _MARK.fullmatch(text))
        if len(chunks) > 4:
            return False
    return len(lanes) == 2 and abs(lanes[0] - lanes[1]) > 10 * size and long >= 0.6 * len(lines)


def _marks_ahead(line: TextLine) -> int:
    """줄머리에 따로 놓인 글머리 기호·번호의 수."""
    chunks = ["".join(word.text for word in chunk) for chunk in line.chunks()]
    return next((k for k, text in enumerate(chunks) if not _MARK.fullmatch(text)), len(chunks))


def _listing(lines: list[TextLine]) -> bool:
    """글머리 기호나 번호를 내어 쓴 목록인지: 여러 묶음인 줄이 모두 기호와 글 한 묶음이고, 기호 없는 줄은 그 글의 왼쪽 끝에 맞춘다.
    양쪽 맞춤이라 살짝 벌어진 긴 글줄은 된다."""
    starts, others, margins = [], [], []
    for line in lines:
        chunks, marks = line.chunks(), _marks_ahead(line)
        if len(chunks) - marks > 1 and (len(line.text) < 40 or any(b[0].left - a[-1].right > 1.6 * line.size for a, b in zip(chunks[marks:], chunks[marks + 1:]))):
            return False
        if 0 < marks < len(chunks):
            starts.append(chunks[marks][0].left)
            margins.append(line.left)
        elif len(line.words) > 1 and _MARK.fullmatch(line.words[0].text):       # 번호가 길어 글과 붙어 보이는 줄
            starts.append(line.words[1].left)
        elif len(line.text) < 30 or not any(abs(line.left - left) <= 2.5 for left in margins):      # 번호 아래까지 나와 이어지는 긴 글줄은 된다
            others.append(line.left)
    return bool(starts) and (bool(others) or len(margins) < len(lines)) and all(min(abs(start - left) for start in starts) <= 2.5 for left in others)


def _numbered(lines: list[TextLine], whole: bool, writer: Writer) -> Aligned | None:
    """선 없는 '번호와 이름 · 설명' 표: 번호 붙은 이름의 높이에서 여러 줄의 설명이 시작한다. 첫 줄이 번호 없는 두 이름이면 머리행이다."""
    spans = _fused(_columns(lines, whole), lines)
    numbers = [word.text for line in lines[1:] for word in line.words if word.right <= spans[0][1] + 1]
    if len(spans) == 3 and all(_MARK.fullmatch(text) for text in numbers):
        spans = [(spans[0][0], spans[1][1]), spans[2]]
    if len(spans) != 2:
        return None
    size = _size(lines)
    edges = [spans[0][0] - size, (spans[0][1] + spans[1][0]) / 2, spans[1][1] + size]
    pieces = _pieces(lines, edges, spans)
    head = [members[0] for members in pieces if members and members[0].line == 0]
    if len(head) == 2 and not _ORDERED.match(head[0].text):
        pieces = [members[1:] for members in pieces]
    else:
        head = []
    if not all(pieces) or sum(len(piece.text) for piece in pieces[0]) > 30 * len(pieces[0]):
        return None
    widths = [max(piece.width for piece in members) for members in pieces]
    reading = _level_rows(pieces, widths, apart_names=True)
    if reading is None or len(reading.rows) < 4 or any(not cell for row in reading.rows for cell in row):
        return None
    rows = [[[piece] for piece in head], *reading.rows] if head else reading.rows
    used = {glyph.index for line in lines for word in line.words for glyph in word.glyphs}
    return Aligned(_texts(rows, spans, writer), (spans[0][0], lines[0].top, spans[1][1], lines[-1].base), edges, used)


def _justified(lines: list[TextLine]) -> bool:
    """양쪽 맞춤 본문인지: 줄마다 낱말 사이가 고르게 벌어져 있고 오른쪽 끝이 같다. 표는 칸 안의 틈과 열 사이의 틈이 다르다."""
    right, size = max(line.right for line in lines), _size(lines)
    even = 0
    for line in lines:
        gaps = [b.left - a.right for a, b in zip(line.words, line.words[1:]) if a.text[-1] not in ".:;?!"]     # 문장 사이는 두 칸 띄우기도 한다
        wordy = sum(1 for word in line.words if sum(char.isalpha() for char in word.text) >= 0.6 * len(word.text))
        even += len(gaps) >= 3 and max(gaps) - min(gaps) <= 0.3 * size and wordy >= 0.7 * len(line.words) and line.right >= right - 0.6 * size
    return even >= max(2, 0.5 * len(lines))


def _table(lines: list[TextLine], rulings: Rulings, writer: Writer, whole: bool, lone: bool = False) -> Aligned | Doubt | None:
    if _to_fill_in(lines) or _labelled(lines) or _spelled(lines) or _justified(lines):
        return None
    size, given = _size(lines), lines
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
        return _table(inside, rulings, writer, whole, lone) if len(inside) >= MIN_ROWS else None
    several = [line for line in lines if len(line.chunks()) > 1]
    chunks = [chunk for line in several for chunk in line.chunks()]
    if not chunks or sum(len(word.glyphs) for chunk in chunks for word in chunk) / len(chunks) > PROSE:
        return None
    edges = [spans[0][0] - size, *((a[1] + b[0]) / 2 for a, b in zip(spans, spans[1:])), spans[-1][1] + size]
    left, right = spans[0][0], spans[-1][1]
    fences = _fences(rulings, left, right, lines[0].top - 1.5 * size, lines[-1].base + 1.5 * size)
    inner = [at for at in fences if lines[0].base < at < lines[-1].top]
    if len(inner) < 2 and _listing(lines):
        return None
    if len(spans) <= 3 and len(inner) < 2 and (found := _numbered(given, whole, writer)) is not None:
        return found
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
    reading, sure = read_rows(pieces, widths, inner, header=True, lone=lone)
    if len(reading.rows) < MIN_ROWS:
        return None
    if (spread := _spread(pieces, widths, inner)) is not None:
        reading, sure = spread, True
    stray = any(not row[0] and sum(1 for cell in row if cell) == 1 for row in reading.rows[1:])      # 칸 하나만 찬 이름 없는 행: 접힌 글일 수 있다
    if (not sure or stray) and len(spans) > 2 and (topped := _topped(pieces)) is not None:
        reading, sure = topped, True
    box = (left, lines[0].top, right, lines[-1].base)
    used = {glyph.index for line in lines for word in line.words for glyph in word.glyphs}
    filled = [sum(1 for cell in row if cell) for row in reading.rows]
    if sum(filled) < (0.25 if named else 0.45) * len(spans) * len(filled) or sum(1 for count in filled if count > 1) < 0.6 * len(filled):
        return None
    if not sure and (_side_by_side(given) or all(len(_values(line)) <= 2 for line in given)):
        return None                                        # 두 단으로 나란히 쓴 글, 이름과 값 하나씩인 목록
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


def _spread_label(line: TextLine) -> bool:
    """칸 너비에 맞춰 한 글자씩 벌려 쓴 이름표('비 품 관 리')나 채워 넣을 빈 서식('년 월 일', '. . .')인지."""
    texts = ["".join(char for word in chunk for char in re.sub("부터|까지", "", word.text) if char.isalnum()) for chunk in line.chunks()]
    return all(len(text) <= 1 and not text.isascii() or not text for text in texts)


def _values(line: TextLine) -> list[str]:
    """줄에서 떨어져 놓인 값들. 벌려 쓴 이름('과   장')과 비워 둔 괄호('(    )부문')는 하나로 센다."""
    out: list[str] = []
    for text in (" ".join(word.text for word in chunk) for chunk in line.chunks()):
        spread = out and re.fullmatch("[가-힣]", text) and re.fullmatch("[가-힣]|(?:[가-힣] )+[가-힣]", out[-1])
        if spread or out and (out[-1].count("(") > out[-1].count(")") or text.startswith(")")):
            out[-1] += " " + text
        else:
            out.append(text)
    return out


def _still_paired(lines: list[TextLine]) -> bool:
    """값이 떨어져 있어도 한 칸에 둔 글로 뜻이 남는지: 채워 넣을 서식이거나, 행마다 빠짐없이 이름 뒤에 같은 수의 값이 있다."""
    held = [_values(line) for line in lines]
    apart = [values for values in held if len(values) > 1]
    if not apart:
        return True
    blanks = sum(1 for values in apart if sum(1 for text in values if re.search(r"[:：]\s*(?:\(\s*\))?$", text) or not re.search(r"\w", text) or _BLANK.fullmatch(text)) >= 0.5 * len(values))
    if blanks == len(apart):
        return True
    body = held if len(held[0]) == len(held[-1]) else held[1:]        # 머리글은 두 값에 이름 하나일 때가 많다
    return len({len(values) for values in body}) == 1 and not any(_VALUE.fullmatch(values[0]) for values in body)


def packed_cells(cells: list[list[Glyph]], box: Box) -> Doubt | None:
    """한 열의 여러 행에서 같은 자리가 넓게 비어 있으면(사이 세로선이 없는 두 열) 알린다. cells: 그 열의 행마다 놓인 글자."""
    lines = [line for cell in cells for line in text_lines(cell)[:1]]
    for line in lines:                          # 글머리 기호 뒤의 틈은 열 사이가 아니다
        if 0 < (marks := _marks_ahead(line)) < len(line.chunks()):
            line.words = [word for chunk in line.chunks()[marks:] for word in chunk]
    apart = [line for line in lines if len(line.chunks()) > 1 and not _spread_label(line)]
    if len(apart) < MIN_ROWS or len(apart) < 0.5 * len(lines) or len(_spans(apart, SHORT_LANE * _size(apart))) < 2:
        return None
    if _still_paired(lines):
        return None
    return Doubt("columns", box, apart[0].text, len(apart))


# ---------------------------------------------------------------- 괘선 표의 한 행에 든 여러 행

def _beside_list(pieces: list[list[_Piece]]) -> bool:
    """글머리 기호 목록이 든 칸 하나와 그 가운데 높이에 놓인 짧은 이름표뿐인지(두 줄로 접힌 '세부/내용'). 여러 행이 아니라 한 행이다."""
    tall = max(pieces, key=len)
    if sum(1 for piece in tall if _LISTED.match(piece.text)) < max(2, 0.4 * len(tall)):
        return False
    top, base = tall[0].top, tall[-1].base
    for members in pieces:
        if members is tall or len(members) < 2:
            continue
        size, height = members[0].size, members[-1].base - members[0].top
        close = all(b.base - a.base <= 2.4 * size for a, b in zip(members, members[1:]))
        if not close or height > 0.6 * (base - top) or abs(members[0].top + members[-1].base - top - base) > 2 * size or any(_LISTED.match(piece.text) for piece in members):
            return False
    return True


_VALUE = re.compile(r"[-–—−+△▲▽▼]?[\d.,]*\d[\d.,/:]*\s*[%A-Za-z℃°]{0,4}[)*]?|[-–—−.*×xX]|N/?A", re.I)


def _start(text: str) -> str:
    return "9" if text[:1].isdigit() else "가" if "가" <= text[:1] <= "힣" else "a" if text[:1].isalpha() else text[:1]


def _counted(members: list[_Piece]) -> bool:
    """줄마다 같은 모양으로 시작하고 숫자가 든 칸('12~13년 /팀장', '14~15년 /PD')."""
    return len({_start(piece.text) for piece in members}) == 1 and all(any(char.isdigit() for char in piece.text) for piece in members) \
        and (all(_VALUE.fullmatch(piece.text) for piece in members) or not _ORDERED.match(members[0].text))


def _under_name(pieces: list[list[_Piece]], widths: list[float]) -> _Reading | None:
    """앞 열에는 묶음 이름이 한 번만 있고 나머지 열은 모두 같은 줄마다 값이 있는 칸: 줄마다 한 행으로 나누고 이름을 행마다 둔다."""
    named = next((column for column, members in enumerate(pieces) if len(members) != 1), len(pieces))
    others = [members for members in pieces[named:] if members]
    if not named or len(others) < 2:
        return None
    at = [piece.line for piece in others[0]]
    if len(at) < 2 or any([piece.line for piece in members] != at for members in others):
        return None
    wordy = [(members, width) for members, width in zip(pieces[named:], widths[named:]) if members and not all(_VALUE.fullmatch(piece.text) for piece in members) and not (len(members) > 2 and _counted(members))]
    if len(others) - len(wordy) < max(2, 0.6 * len(others)) or any(not _hard(a, b, width) for members, width in wordy for a, b in zip(members, members[1:])):
        return None
    first, last = others[0][0], others[0][-1]
    pitch = (last.base - first.base) / (len(at) - 1)
    if any(min(abs(name[0].base - first.base), abs(name[0].base - (first.base + last.base) / 2)) > 0.3 * pitch for name in pieces[:named]):
        return None
    return _Reading([[*pieces[:named], *([members[k]] if members else [] for members in pieces[named:])] for k in range(len(at))], 0.0)


def _same_value(pieces: list[list[_Piece]]) -> bool:
    """값이 하나씩인 칸들 옆에서, 여러 줄인 칸이 모두 같은 글('Not / predetermined')인 행인지. 두 줄로 접힌 같은 값이다."""
    tall = [members for members in pieces if len(members) > 1]
    single = [members for members in pieces if len(members) == 1]
    texts = {tuple(piece.text for piece in members) for members in tall}
    return len(tall) > 1 and len(texts) == 1 and len(single) >= len(tall) and not any(_VALUE.fullmatch(text) for text in next(iter(texts)))


def _paragraphs(pieces: list[list[_Piece]], widths: list[float]) -> bool:
    """이름 하나에 칸마다 제 문단들이 든 행인지: 나란히 시작하는 문단이 셋이 안 되거나, 짝 없는 문단이 섞여 있다."""
    others = [(members, width) for members, width in zip(pieces[1:], widths[1:]) if len(members) > 1]
    if not pieces[0] or len(others) < 1 or sum(len(piece.text) for members, _ in others for piece in members) < 12 * sum(len(members) for members, _ in others):
        return False
    names = pieces[0]
    if any(_LISTED.match(piece.text) for piece in names[1:]) or any(sum(1 for piece in members[1:] if _ORDERED.match(piece.text)) >= 2 for members in pieces):
        return False                            # 이름이 여럿이면 어느 문단이 어느 이름의 것인지가 뜻이다
    if any(b.base - a.base > 1.8 * a.size for a, b in zip(names, names[1:])) or len(names) > 0.7 * max(len(members) for members, _ in others) \
            and not all(sum(1 for a, b in zip(members, members[1:]) if b.base - a.base > 1.5 * a.size) >= 2 for members, _ in others):
        return False
    starts = [{members[0].line, *(b.line for a, b in zip(members, members[1:]) if b.base - a.base > 1.5 * a.size or _hard(a, b, width))} for members, width in others]
    beside = max((len(a & b) for k, a in enumerate(starts) for b in starts[k + 1:]), default=0)
    return beside < 3 or beside <= 0.7 * max(map(len, starts))


def _wrapped(pieces: list[list[_Piece]]) -> bool:
    """줄 수가 서로 다른 짧은 이름을 칸마다 세로 가운데에 맞춘 행(머리글)인지. 여러 행이 합쳐진 것이면 칸의 줄 수나 놓인 자리가 같지 않다."""
    held = [members for members in pieces if members]
    noted = lambda members: any(piece.text.startswith("(") for piece in members[1:])  # noqa: E731  이름 아래에 괄호로 붙인 설명
    if len({len(members) for members in held}) < 2 or any(len(members) > 1 and _VALUE.fullmatch(piece.text) or len(piece.text) > 12 and not (len(members) > 1 and noted(members) or len(members) == 1)
                                                         for members in held for piece in members):
        return False
    size = held[0][0].size
    middles = [(members[0].top + members[-1].base) / 2 for members in held]
    return max(middles) - min(middles) <= 0.35 * size and all(b.base - a.base <= 1.8 * size for members in held for a, b in zip(members, members[1:]))


def _own_lists(pieces: list[list[_Piece]]) -> bool:
    """칸마다 따로 매긴 목록(목차 두 단, '위규 사항 | 처리 기준')인지. 어느 줄끼리 짝인지는 뜻이 없으므로 한 행이다.
    기호만 붙은 목록이 줄마다 나란하면 짝이 뜻일 수 있어 아니다."""
    held = [members for members in pieces if members]
    middle = (min(members[0].top for members in held) + max(members[-1].base for members in held)) / 2
    tall = [members for members in held if len(members) > 3 or len(members) > 1 and (abs((members[0].top + members[-1].base) / 2 - middle) > members[0].size or _LISTED.match(members[0].text))]
    marks = [[piece.line for piece in members if _LISTED.match(piece.text) or _ORDERED.match(piece.text)] for members in tall]
    if len(tall) < 2 or any(len(found) < max(2, 0.3 * len(members)) for found, members in zip(marks, tall)):
        return False
    if all(sum(1 for piece in members if _ORDERED.match(piece.text)) >= 0.6 * len(found) for found, members in zip(marks, tall)):
        return max(map(len, tall)) >= 5
    level = [len(set(marks[0]) & set(found)) for found in marks[1:]]
    return any(shared <= 0.5 * min(len(marks[0]), len(found)) or max(len(marks[0]), len(found)) >= 1.5 * min(len(marks[0]), len(found)) for shared, found in zip(level, marks[1:]))


def _apart_lists(pieces: list[list[_Piece]]) -> bool:
    """머리글 아래에 이름을 끝까지 늘어놓은 단들인지(나라 목록): 셋 이상의 단이 모두 첫 줄부터 빈 줄 없이 이어지다 서로 다른 곳에서 끝난다
    (스무 줄이 넘으면 두 단은 같은 곳에서 끝나도 된다)."""
    tall = [members for members in pieces if len(members) > 1]
    return len(tall) >= 3 and len(tall) == len(pieces) and max(map(len, tall)) >= 10 and len({len(members) for members in tall}) >= len(tall) - (max(map(len, tall)) >= 20) \
        and max(members[0].base for members in tall) - min(members[0].base for members in tall) <= 0.5 * tall[0][0].size \
        and all(b.base - a.base <= 1.8 * a.size for members in tall for a, b in zip(members, members[1:])) \
        and not any(_VALUE.fullmatch(piece.text) for members in tall for piece in members)


def _level_rows(pieces: list[list[_Piece]], widths: list[float], apart_names: bool = False) -> _Reading | None:
    """첫 열의 번호 붙은 항목 이름과 다른 열 글의 첫 줄을 같은 높이에 맞춘 칸: 이름마다 한 행.
    글 덩어리가 이름의 높이에서 시작하지 않으면 정하지 않고, 한 덩어리가 이름 둘에 걸치면 두 이름을 한 행에 둔다.
    apart_names: 이름마다 설명이 그 높이에서 시작하고, 설명 안의 띄운 문단은 위 이름에 딸린 것으로 본다."""
    starts = [piece for piece in pieces[0] if _ORDERED.match(piece.text)]
    if len(starts) < 3 or len(pieces) < 2 or pieces[0][0] is not starts[0]:
        return None
    lines = [piece.line for piece in starts]
    joined: set[int] = set()                    # 앞 이름과 한 행에 둘 이름
    placed: list[list[tuple[int, _Piece]]] = []
    blocks = 0
    for column, members in enumerate(pieces[1:], start=1):
        close = 1.35 * min((b.base - a.base for a, b in zip(members, members[1:])), default=0.0)
        row, held = -1, []
        for before, piece in zip([None, *members], members):
            level = lines.index(piece.line) if piece.line in lines else -1
            apart = before is None or piece.base - before.base > close
            if apart and level < 0:
                if not apart_names or before is None:
                    return None
                held.append((row, piece))
                continue
            if apart_names and level >= 0 and not apart:
                return None
            if apart or level >= 0 and (before.text[-1] in ".다)" or _hard(before, piece, widths[column])):
                row, blocks = level, blocks + 1
            elif level >= 0:
                joined.add(level)
            held.append((row, piece))
        placed.append(held)
    if blocks < 3 or not any(a[0] == b[0] for held in placed for a, b in zip(held, held[1:])):
        return None                             # 모두 한 줄이면 줄 간격으로 이미 나뉜다
    rows: list[list[list[_Piece]]] = []
    at = {}
    for number, start in enumerate(starts):
        if number not in joined:
            rows.append([[] for _ in pieces])
        at[number] = len(rows) - 1
        end = starts[number + 1].line if number + 1 < len(starts) else pieces[0][-1].line + 1
        rows[-1][0] += [piece for piece in pieces[0] if start.line <= piece.line < end]
    for column, held in enumerate(placed, start=1):
        for row, piece in held:
            rows[at[row]][column].append(piece)
    return _Reading(rows, 0.0) if len(rows) >= 3 else None


def _stacked(pieces: list[list[_Piece]]) -> bool:
    """이름과 같은 높이를 가운데로 하여 값과 그 설명을 쌓은 행('≥ 70% / IPC / (NM)')인지: 여러 줄인 칸이 모두 괄호 설명으로 끝난다."""
    if not pieces[0] and len(pieces) > 1:
        return _stacked(pieces[1:])             # 아래 행까지 병합한 분류 이름
    tall = [members for members in pieces[1:] if len(members) > 1]
    if not pieces[0] or len(tall) < 2 or any(members[0].text.startswith("(") or not members[-1].text.endswith(")") for members in tall):
        return False
    middles = [(members[0].top + members[-1].base) / 2 for members in (pieces[0], *tall)]
    return max(middles) - min(middles) <= 0.8 * pieces[0][0].size and len(pieces[0]) < max(map(len, tall)) \
        and sum(1 for members in tall if members[-1].text.startswith("(")) >= 0.5 * len(tall)


def _in_step(pieces: list[list[_Piece]]) -> _Reading | None:
    """번호 붙은 항목과 그 배점, 설명이 칸마다 같은 수로 위에서부터 차례차례 놓인 행: 항목마다 한 행으로 나눈다. 항목 앞 칸의 묶음 이름은 행마다 둔다.
    높이가 조금 어긋나도 되지만, 어느 칸에서든 다음 항목은 앞 항목이 모두 끝난 아래에서 시작해야 한다."""
    parted: list[list[list[_Piece]] | None] = []
    ordered = scored = 0
    for members in pieces:
        starts = [at for at, piece in enumerate(members) if _ORDERED.match(piece.text) and not _SCORE.fullmatch(piece.text)]
        numbered = bool(starts)
        if not starts:
            starts = [at for at, piece in enumerate(members) if _LISTED.match(piece.text)]
        if len(starts) > 2 and starts[0] == 0:
            ordered += numbered
            parted.append([members[a:b] for a, b in zip(starts, [*starts[1:], len(members)])])
        elif len(members) > 2 and all(_SCORE.fullmatch(piece.text) for piece in members):
            scored += 1
            parted.append([[piece] for piece in members])
        else:
            parted.append(None)
    items = [groups for groups in parted if groups]
    names = next((at for at, groups in enumerate(parted) if groups), 0)
    if not ordered or not scored or len(items) != len(pieces) - names or names > 1 or len({len(groups) for groups in items}) > 1:
        return None
    count = len(items[0])
    for k in range(count - 1):
        if max(groups[k][-1].base for groups in items) > min(groups[k + 1][0].top for groups in items):
            return None
    return _Reading([[*pieces[:names], *(groups[k] for groups in items)] for k in range(count)], 0.0)


_SCORE = re.compile(r"[(\[]?\s*\d+(?:\.\d+)?\s*점?\s*[)\]]?")


def _inner_width(members: list[_Piece], left: float, right: float) -> float:
    return right - left - 2 * max(1.0, min(8.0, min(piece.words[0].left for piece in members) - left))


def _had_room(a: _Piece, b: _Piece, inner: float) -> bool:
    """다음 줄의 첫 낱말을 윗줄에 넣을 자리가 있었는지."""
    return inner - a.width >= b.words[0].right - b.words[0].left + 0.9 * a.size


def _severed(reading: _Reading, pieces: list[list[_Piece]], spans: list[tuple[float, float]]) -> int:
    """이 행 나눔이 문장 한가운데를 자르는 행 경계의 수: 자리가 없어 줄을 바꾸었고 아랫줄이 소문자 낱말로 이어진다."""
    inner = [_inner_width(members, left, right) if members else 0.0 for members, (left, right) in zip(pieces, spans)]

    def cut(above: list[_Piece], below: list[_Piece], width: float) -> bool:
        return bool(above and below and re.search(r"[A-Za-z]{2}", above[-1].text) and above[-1].text[-1] not in ".:;" and re.match(r"[a-z]{2}", below[0].text)
                    and not _had_room(above[-1], below[0], width))
    return sum(any(cut(*held) for held in zip(above, below, inner)) for above, below in zip(reading.rows, reading.rows[1:]))


def _folded(pieces: list[list[_Piece]], spans: list[tuple[float, float]], head: bool) -> bool:
    """여러 줄인 칸이 모두 칸 너비에서 접힌 글인지: 어느 줄이든 다음 줄의 첫 낱말까지 넣을 자리가 없었다.
    값만 있는 칸이나 목록이 있으면 아니고, 줄 수가 모두 같으면 긴 문장이 접힌 칸이 있어야 한다. 머리행(head)은 이름 안에서 줄을 바꾼 곳이 조금 있어도 된다."""
    tall = [(members, span) for members, span in zip(pieces, spans) if len(members) > 1]
    if len(tall) < 2:
        return False
    loose = pairs = 0
    for members, (left, right) in tall:
        if all(_VALUE.fullmatch(piece.text) for piece in members) or not head and any(_LISTED.match(piece.text) or _ORDERED.match(piece.text) for piece in members[1:]):
            return False
        inner = _inner_width(members, left, right)
        loose += sum(_had_room(a, b, inner) for a, b in zip(members, members[1:]))
        pairs += len(members) - 1
    if loose > (0.2 * pairs if head and len(tall) > 2 else 0):
        return False
    return len({len(members) for members, _ in tall}) > 1 or any(len(members) > 2 and sum(len(piece.text) for piece in members) >= 15 * len(members) for members, _ in tall)


def _one_name(members: list[_Piece]) -> bool:
    """줄마다 다른 이름이 아니라 한 이름을 나눠 쓴 칸인지: 줄이 모두 이음말('및')이나 아직 닫히지 않은 괄호, 아래에 단 괄호로 이어진다."""
    opened = 0
    for a, b in zip(members, members[1:]):
        opened += a.text.count("(") - a.text.count(")")
        if not (opened > 0 or b.text.startswith("(") or _JOINING.fullmatch(a.text) or _JOINING.fullmatch(b.text) or re.search(r"\s(?:및|또는|and|or)$", a.text)):
            return False
    return len(members) > 1


def _name_block(members: list[_Piece]) -> bool:
    """이름 하나만 든 칸인지: 비었거나 한 줄이거나, 붙여 쓴 짧은 두세 줄('수집·이용/항목')이거나, 좁은 칸에서 서너 글자마다 접힌 이름."""
    if len(members) < 2:
        return True
    pitches = [b.base - a.base for a, b in zip(members, members[1:])]
    if any(_LISTED.match(piece.text) or _ORDERED.match(piece.text) or _VALUE.fullmatch(piece.text) for piece in members) or max(pitches) > 1.4 * min(pitches):
        return False
    return len(members) <= 3 and all(len(piece.text) <= 14 for piece in members) or all(len(piece.text) <= 4 for piece in members)


def _one_record(pieces: list[list[_Piece]]) -> bool:
    """이름이 하나뿐인 행이라, 칸마다 줄 수가 달라도 모두 그 이름의 내용인지. 다른 칸에 번호 붙은 이름이 여럿이거나 두 칸이 줄마다 짝을 이루면 아니다."""
    if not _name_block(pieces[0]):
        return False
    several = [members for members in pieces[1:] if len(members) > 1]
    counted = [members for members in several if _counted(members)]
    if any(one is not other and [piece.line for piece in one] == [piece.line for piece in other] for one in counted for other in several):
        return False                            # 줄마다 같은 모양의 값이 옆 칸의 줄과 나란하다
    tall = [members for members in several if not _name_block(members)]
    if len(tall) < 2:
        return True
    if any(sum(1 for piece in members if _ORDERED.match(piece.text)) > 1 for members in tall):
        return False
    for k, one in enumerate(tall):
        for other in tall[k + 1:]:
            if [piece.text for piece in one] == [piece.text for piece in other]:
                continue
            marks = [[piece.line for piece in members if _LISTED.match(piece.text)] for members in (one, other)]
            if len(marks[0]) > 2 and marks[0] == marks[1]:
                return False                    # 같은 높이에서 시작하는 같은 수의 항목
    return True


def _long_lists(pieces: list[list[_Piece]]) -> bool:
    """여러 단으로 나눠 실은 긴 목록(직업 분류, 나라 이름)인지: 칸마다 열 줄이 넘고 첫 줄 높이가 같으며, 값만 있는 칸이 없고 줄 수나 놓인 높이가 어긋난다."""
    if any(len(members) < 10 or sum(1 for piece in members if _VALUE.fullmatch(piece.text)) > 0.2 * len(members) for members in pieces if members):
        return False
    held = [[piece.line for piece in members] for members in pieces if members]
    marked = all(sum(1 for piece in members if _LISTED.match(piece.text)) >= 0.4 * len(members) for members in pieces if members)
    return len(held) > (1 if marked else 2) and len({lines[0] for lines in held}) == 1 and any(lines != held[0] for lines in held)


_JOINING = re.compile(r"및|또는|and|or|&|[~∼～]")


def split_row(cells: list[list[Glyph]], edges: list[float], writer: Writer, head: bool = False) -> tuple[list[list[str]] | None, bool]:
    """괘선으로 나눈 한 행에 가로선 없이 여러 행이 들어 있으면 나눈 행들. (나눈 행 또는 None, 여러 행으로 보이지만 정하지 못했는지). head: 표의 첫 행인지."""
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
    upright = [members for members in pieces if len(members) < 3 or not all(re.fullmatch("[가-힣]", piece.text) for piece in members)]     # 아래로 한 글자씩 쓴 이름은 한 줄로 친다
    deep = sorted((len(members) for members in upright if members), reverse=True)
    if (stepped := _in_step(pieces)) is not None:
        return _texts(stepped.rows, [(edges[k] + 1, edges[k + 1] - 1) for k in range(len(cells))], writer), False
    if len(deep) < 2 or deep[1] < 2 or _beside_list(pieces) or _wrapped(pieces) or _same_value(pieces) or _stacked(pieces) or _own_lists(pieces) or _apart_lists(pieces):
        return None, False
    widths = [max((piece.width for piece in members), default=0.0) for members in pieces]
    spans = [(edges[k] + 1, edges[k + 1] - 1) for k in range(len(cells))]
    if _folded(pieces, spans, head) or len(deep) == 2 and _one_name(pieces[0]):
        return None, False
    if (grouped := _under_name(pieces, widths) or _level_rows(pieces, widths)) is not None:
        return _texts(grouped.rows, spans, writer), False
    reading, sure = read_rows(pieces, widths, [], header=False)
    if len(reading.rows) < 2:
        return None, False
    count = len(reading.rows)
    if _severed(reading, pieces, spans) >= max(1, 0.3 * (count - 1)):
        return None, sum(1 for piece in pieces[0] if _ORDERED.match(piece.text) or _LISTED.match(piece.text)) > 1 and not _long_lists(pieces)
    whole = _group(pieces, lambda a, b: True, widths).faults - reading.faults   # 한 행으로 볼 때 더 어긋나는 정도
    paired = sum(1 for row in reading.rows if sum(1 for cell in row if cell) > 1)
    lone = any(members and sum(1 for row in reading.rows if row[column]) == 1 for column, members in enumerate(pieces))
    if whole < 2 or paired < 0.5 * count:
        return None, False
    if count == 2 and (lone or not any(len(members) == 2 and "9" in _shape(members[0].text) and _shape(members[0].text) == _shape(members[1].text) for members in pieces)):
        return None, False              # 두 줄로 쓴 머리글('판독값 / 평균')과 가를 근거가 없다
    if head and count <= 4 and not any(_VALUE.fullmatch(piece.text) for members in pieces for piece in members):
        return None, False              # 여러 줄로 쓴 머리글
    if not sure or lone and count > 2 and not reading.rows[0][0] or any(not row[0] for row in reading.rows):
        titles = head and len(pieces[0]) == 1 and not any(_VALUE.fullmatch(members[0].text) and not re.search("이상|이하|미만|초과", members[-1].text) for members in pieces if members)   # 이름마다 줄 수가 다른 머리행
        return None, count >= 3 and not titles and not _paragraphs(pieces, widths) and not _one_record(pieces) and not _long_lists(pieces)
    return _texts(reading.rows, spans, writer), False
