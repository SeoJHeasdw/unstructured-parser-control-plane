"""PDF 글자 층의 글자를 자리와 함께 읽고 줄·칸의 글로 적는다(pypdfium2, 모델 없음). 쪽 읽기(pdf_page)와 정렬로 찾는 표(pdf_aligned)가 함께 쓴다.

- 글자마다 자리·크기를 읽어 작게 올려·내려 쓴 숫자를 위·아래첨자로 적는다(10⁶, H₂O).
- 줄 끝 붙임표는 남긴다(SE-⏎HPLC → SE-HPLC). PDFium은 이 자리를 '낱말이 이어짐' 표시로 바꿔 붙임표가 없어진다.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math
import re

from app.pdf_equation import LETTERS, equation_font, straighten
from app.pdf_rulings import Box
from app.textnorm import to_script

SMALLER = 0.82            # 옆 글자보다 이 비율 이하로 작아야 첨자
RAISED = (0.15, 0.78)     # 옆 글자 크기에 견준 올림 폭(더 높으면 윗주·윗줄)
LOWERED = (0.04, 0.45)
WORD_GAP = 0.14           # 글자 폭(다음 글자까지 나아가는 거리)끼리의 틈이 글자 크기의 이만큼이면 낱말 사이. 흔한 글꼴의 공백은 0.2~0.3이다
SHADOW = 0.3              # 그림자가 어긋난 거리(글자 크기에 견준 값)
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
    run: int = 0    # 글자를 그린 텍스트 개체(칸마다 따로 그리는 프로그램이 많다)
    beside: Glyph | None = None  # 첨자가 붙은 글자(칸은 그 글자를 따른다: 첫 행 위첨자는 윗선에 걸친다)

    @property
    def middle(self) -> tuple[float, float]:
        level = self.beside or self
        return (self.left + self.right) / 2, (level.top + level.base) / 2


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


def font_name(textpage, index: int) -> str:
    import ctypes
    import pypdfium2.raw as raw
    flags = ctypes.c_int()
    buffer = ctypes.create_string_buffer(max(raw.FPDFText_GetFontInfo(textpage, index, None, 0, ctypes.byref(flags)), 1))
    raw.FPDFText_GetFontInfo(textpage, index, buffer, len(buffer), ctypes.byref(flags))
    return buffer.value.decode("utf-8", "replace")


TURNS = (lambda x, y: (x, -y), lambda x, y: (y, x), lambda x, y: (-x, y), lambda x, y: (-y, -x))


_GRID = 100_000             # FPDF_PageToDevice는 정수 좌표를 주므로 이 크기의 가상 화면에서 비율을 얻는다


def to_fraction(page, x: float, y: float) -> tuple[float, float]:
    import ctypes
    import pypdfium2.raw as raw
    dx, dy = ctypes.c_int(), ctypes.c_int()
    raw.FPDF_PageToDevice(page.raw, 0, 0, _GRID, _GRID, 0, x, y, ctypes.byref(dx), ctypes.byref(dy))
    return dx.value / _GRID, dy.value / _GRID


def turned_box(turn, box: tuple[float, float, float, float]) -> list[float]:
    """PDF 좌표의 상자를 글이 놓인 방향의 쪽 좌표(왼쪽, 위, 오른쪽, 아래)로. 의심점의 bbox는 이 좌표다."""
    xs, ys = zip(turn(box[0], box[1]), turn(box[2], box[3]))
    return [round(value, 1) for value in (min(xs), min(ys), max(xs), max(ys))]


def box_fraction(page, turn, box: tuple[float, float, float, float]) -> list[float]:
    """글이 놓인 방향의 쪽 좌표 상자(왼쪽, 위, 오른쪽, 아래)를 쪽 그림에 대한 비율로."""
    (a, b), (c, d) = turn(1, 0), turn(0, 1)     # 직각으로만 돌리므로 전치가 역변환이다
    corners = [to_fraction(page, a * u + b * v, c * u + d * v) for u, v in ((box[0], box[1]), (box[2], box[3]))]
    xs, ys = zip(*corners)
    return [max(0.0, min(xs)), max(0.0, min(ys)), min(1.0, max(xs)), min(1.0, max(ys))]


class Chars:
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
        equation: set[int] = set()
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
            if "\ue000" <= char <= "\ue1ff" and equation_font(font_name(handle, index)):
                equation.add(index)
                char = LETTERS.get(char, char)
            address = _handle(raw.FPDFText_GetTextObject(handle, index))
            if address is None or char in "\r\n":
                found.append((index, char, None))
                continue
            facts = objects.get(address)
            if facts is None:
                raw.FPDFText_GetMatrix(handle, index, matrix)
                direction = _direction(matrix.a, matrix.b)
                facts = objects[address] = (raw.FPDFText_GetFontSize(handle, index) * math.hypot(matrix.c, matrix.d), matrix.e, matrix.f, direction, len(objects))
            raw.FPDFText_GetLooseCharBox(handle, index, ctypes.byref(rect))
            if facts[3] >= 0 and not char.isspace():
                votes[facts[3]] += 1
            found.append((index, char, (facts, rect.left, rect.bottom, rect.right, rect.top)))
        self.direction = votes.index(max(votes))
        self.turn = turn = TURNS[self.direction]
        self.lines: list[list[tuple[int, str, Glyph | None]]] = [[]]
        for index, char, placed in found:
            if placed is None:
                if char == "\n":
                    self.lines.append([])
                elif char != "\r":
                    self.lines[-1].append((index, char, None))
                continue
            (size, e, f, direction, run), left, bottom, right, top = placed
            (x0, y0), (x1, y1) = turn(left, bottom), turn(right, top)
            base = turn(e, f)[1]
            low, high = min(y0, y1), max(y0, y1)
            if index in equation and char == "\ue06d":     # 분수의 가로 막대: 기준선이 아니라 막대가 그려진 높이가 자리다
                ends = [turn(x, y) for x, y in (textpage.get_charbox(index)[:2], textpage.get_charbox(index)[2:])]
                level = (ends[0][1] + ends[1][1]) / 2
                self.lines[-1].append((index, char, Glyph(index, char, min(x0, x1), level, max(x0, x1), level, high - low, direction == self.direction, run)))
                continue
            if direction != self.direction or not low - size <= base <= high + size:
                size = size if size > 0 else high - low
                base = high
            size = size if size > 0 else high - low
            self.lines[-1].append((index, char, Glyph(index, char, min(x0, x1), base - 0.7 * size, max(x0, x1), base, size, direction == self.direction, run)))

        self.lines, self.numbers = whole_lines(straighten(self.lines, equation))
        for line in self.lines:
            near = None
            for _, _, glyph in line:
                if glyph is None or glyph.text.isspace():
                    continue
                if near is not None and glyph.left - near.right < 4 * near.size and offset(glyph, near):
                    glyph.beside = near
                else:
                    near = glyph

    def drop_twins(self, hidden: set[int] = frozenset()) -> None:
        """그림을 통째로 두 번 그려 같은 자리에 똑같이 겹친 글자는 화면에 하나로 보인다. 나중 것을 빼되, 앞의 것이 가려 보이지 않으면(hidden) 보이는 것을 남긴다."""
        def place(char, glyph) -> tuple:
            return char, round(glyph.left, 1), round(glyph.right, 1), round(glyph.base, 1)

        shown = {place(char, glyph) for line in self.lines for index, char, glyph in line if glyph is not None and index not in hidden} if hidden else set()
        seen: set[tuple] = set()
        kept = []
        for line, number in zip(self.lines, self.numbers):
            twins = set()
            for index, char, glyph in line:
                if glyph is None or char.isspace() or glyph.right - glyph.left <= 0.05 * glyph.size:
                    continue
                spot = place(char, glyph)
                if spot in seen or index in hidden and spot in shown:
                    twins.add(index)
                    continue
                seen.add(spot)
            if twins:
                line = [entry for entry in line if entry[0] not in twins]
                if all(char.isspace() for _, char, _ in line):
                    continue
            kept.append((line, number))
        self.lines, self.numbers = [line for line, _ in kept], [number for _, number in kept]

    def shadows(self, dropped: set[int]) -> set[int]:
        """같은 글을 조금 어긋나게 두 번 그린 그림자의 글자. PDFium은 두 글을 'LLiimmiitt'처럼 섞거나 두 줄로 준다.
        한 줄의 글자가 거의 모두 같은 거리만큼 어긋나 겹쳤을 때만이라 'll'·'11'은 그대로 둔다."""
        spots: dict[tuple[str, int, int], list[Glyph]] = {}
        out: set[int] = set()

        def near(glyph: Glyph):
            column, row = int(glyph.left // 20), int(glyph.base // 20)
            for x in (column - 1, column, column + 1):
                for y in (row - 1, row, row + 1):
                    for other in spots.get((glyph.text, x, y), ()):
                        if other.run != glyph.run and abs(other.size - glyph.size) < 0.1 and max(abs(glyph.left - other.left), abs(glyph.base - other.base)) < SHADOW * glyph.size:
                            yield other

        for line in self.lines:
            solid = [glyph for index, char, glyph in line if glyph is not None and glyph.upright and index not in dropped and not char.isspace()]
            for glyph in solid:
                spots.setdefault((glyph.text, int(glyph.left // 20), int(glyph.base // 20)), []).append(glyph)
            shifts = Counter()
            for glyph in (glyph for glyph in solid if glyph.text.isalnum()):      # 목차의 점선은 점끼리 겹쳐 그린다
                shifts.update({(round(glyph.left - other.left), round(glyph.base - other.base)) for other in near(glyph)
                               if other.index < glyph.index and min(other.right, glyph.right) - max(other.left, glyph.left) > 0.3 * (glyph.right - glyph.left)})
            if not shifts or shifts.most_common(1)[0][1] < 3:
                continue
            x, y = shifts.most_common(1)[0][0]
            twins = {glyph.index for glyph in solid if any(other.index < glyph.index and other.index not in out and abs(glyph.left - other.left - x) <= 1 and abs(glyph.base - other.base - y) <= 1 for other in near(glyph))}
            rest = len(solid) - len(twins)
            if len(twins) >= 0.8 * rest:
                out |= twins
        return out

    def part_dropped(self, dropped: set[int]) -> None:
        """뺀 글자와 섞여 있던 자리의 띄어쓰기를 남은 글자의 틈으로 다시 정한다. PDFium은 거의 같은 자리에 겹친 두 줄의 글자를 가로 자리대로 섞어 주어, 그 사이에는 공백이 없거나 가린 줄의 공백이 있다."""
        count = 0
        for line in self.lines:
            if not any(index in dropped for index, _, _ in line):
                continue
            solid = [at for at, (index, char, glyph) in enumerate(line) if glyph is not None and index not in dropped and not char.isspace()]
            for first, last in reversed(list(zip(solid, solid[1:]))):
                before, after, between = line[first][2], line[last][2], line[first + 1:last]
                if not any(index in dropped and not char.isspace() for index, char, _ in between) or not (before.upright and after.upright) \
                        or not same_line(before, after) or after.left < before.left:
                    continue
                kept = [entry for entry in between if entry[2] is not None]      # PDFium이 만든 공백만 뺀다
                if after.left - before.right >= WORD_GAP * max(before.size, after.size) and not any(char.isspace() and index not in dropped for index, char, _ in kept):
                    count += 1
                    kept.append((-70_000 - count, " ", None))
                line[first + 1:last] = kept

    def part_words(self) -> None:
        """영문 낱말 사이를 좁게 조판해 PDFium이 공백을 넣지 않은 자리에 공백을 넣는다. 그 줄의 글자 사이보다 뚜렷이 벌어진 곳만이다."""
        count = 0
        for line in self.lines:
            gaps = {}
            for at, ((_, char, before), (_, following, glyph)) in enumerate(zip(line, line[1:]), start=1):
                if before is not None and glyph is not None and before.upright and glyph.upright and char.isascii() and following.isascii() and following.isalnum() \
                        and (char.isalnum() or char in ",;:)") and abs(before.base - glyph.base) < 0.1 and abs(before.size - glyph.size) < 0.1:
                    gaps[at] = (glyph.left - before.right) / glyph.size
            usual = sorted(gap for at, gap in gaps.items() if line[at][1].isalpha() and line[at - 1][1].isalpha())
            if len(usual) < 10:
                continue
            limit = max(0.09, usual[int(0.85 * (len(usual) - 1))] + 0.07)
            for at in sorted((at for at, gap in gaps.items() if gap >= limit), reverse=True):
                if line[at - 1][1].isupper() and line[at][1].islower() and (at < 2 or not line[at - 2][1].isalnum()) and gaps[at] < 0.18:
                    continue                    # 'Work'의 W처럼 넓게 띄워 놓인 첫 글자
                count += 1
                line.insert(at, (-50_000 - count, " ", None))

    def put_dots(self, dots: list[Box]) -> None:
        """그림으로 그린 가운뎃점을 글자 사이의 제자리에 넣는다. 점 앞뒤에 PDFium이 만든 빈칸은 뺀다."""
        for number, (left, top, right, bottom) in enumerate(dots):
            middle = (top + bottom) / 2
            for line in self.lines:
                solid = [(at, glyph) for at, (_, _, glyph) in enumerate(line) if glyph is not None and glyph.upright and not glyph.text.isspace()]
                found = next(((a, b) for a, b in zip(solid, solid[1:]) if a[1].right - 0.5 <= left and right <= b[1].left + 0.5 and b[1].left - a[1].right <= 1.6 * a[1].size
                              and 0.1 <= (a[1].base - middle) / a[1].size <= 0.6 and right - left <= 0.3 * a[1].size), None)
                if found is None:
                    continue
                (first, before), (last, after) = found
                index = -10_000 - number
                between = [entry for entry in line[first + 1:last] if entry[2] is not None and not entry[1].isspace()]
                if not between:
                    line[first + 1:last] = [(index, "·", Glyph(index, "·", before.right, before.top, after.left, before.base, before.size, True, before.run))]
                break

    def glyphs(self):
        return (glyph for line in self.lines for _, _, glyph in line if glyph is not None)


# ---------------------------------------------------------------- 줄

def offset(glyph: Glyph, near: Glyph) -> str | None:
    """near 옆에서 작게 올려 쓴 글자면 'sup', 내려 쓴 글자면 'sub'."""
    if not glyph.upright or not near.upright:
        return None
    lift = (near.base - glyph.base) / near.size
    if glyph.size > SMALLER * near.size:            # 크기는 그대로 두고 올려만 쓴 숫자(m³)
        return "sup" if glyph.text in "0123456789" and near.text.isalpha() and near.text.isascii() and 0.2 <= lift <= 0.5 and -0.1 * near.size <= glyph.left - near.right <= 0.75 * near.size else None
    if RAISED[0] <= lift <= RAISED[1]:
        return "sup"
    if LOWERED[0] <= -lift <= LOWERED[1]:
        return "sub"
    return None


def scripts(line: list[Glyph]) -> dict[int, str]:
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
            kind = offset(glyph, near) if near is not None else None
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
            if shown is None and body[-1:] == "," and (letters := to_script(body[:-1], kinds[start])):       # '-ᵍ, ʲ'처럼 빈칸을 두고 이어지는 첨자
                shown = letters + ","
            if shown is None and kinds[start] == "sup" and body in ("o", "O") and end < len(line) and line[end].text in "CF":
                shown = "°"
            if shown is not None and len(shown) == end - start:
                out.update({glyph.index: char for glyph, char in zip(line[start:end], shown)})
        start = end
    return out


def stacked(line: list[Glyph]) -> list[Glyph]:
    """위·아래첨자를 겹쳐 쓴 자리(SO₄²⁻)는 아래첨자를 먼저 적는다."""
    out: list[Glyph] = []
    near = None
    i = 0
    while i < len(line):
        if near is None or offset(line[i], near) is None:
            near = line[i] if not line[i].text.isspace() else near
            out.append(line[i])
            i += 1
            continue
        end = i
        while end < len(line) and offset(line[end], near) is not None:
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


def same_line(a: Glyph, b: Glyph) -> bool:
    return _shared(a, b) >= 0.3


def beside_big(line: list[Glyph]) -> list[list[Glyph]]:
    """왼쪽부터 놓은 한 줄 → 이어 적을 조각들. 큰 글자 옆에 작은 글을 두 줄로 쌓아 놓은 자리는 윗줄과 아랫줄을 나눈다. 큰 글자에 붙은 위·아래첨자는 나누지 않는다."""
    solid = [glyph for glyph in line if not glyph.text.isspace()]
    most = max((glyph.size for glyph in solid), default=0.0)
    small = [glyph for glyph in solid if glyph.upright and glyph.size < 0.6 * most]
    if len(small) < 4:
        return [line]
    rows: list[list[Glyph]] = []                # 작은 글의 줄마다, 넓게 떨어진 자리에서 나눈 토막
    for glyph in small:
        row = next((row for row in rows if _shared(row[-1], glyph) >= 0.3 and glyph.left - row[-1].right < 2 * glyph.size), None)
        if row is None:
            rows.append([glyph])
        else:
            row.append(glyph)
    rows = [row for row in rows if len(row) >= 2]
    big = [glyph for glyph in solid if glyph.size >= 0.6 * most]
    for above in rows:
        for below in rows:
            left, right = min(above[0].left, below[0].left), max(above[-1].right, below[-1].right)
            over = min(above[-1].right, below[-1].right) - max(above[0].left, below[0].left)
            if above[0].base >= below[0].base or _shared(above[0], below[0]) >= 0.3 or over < 0.5 * min(above[-1].right - above[0].left, below[-1].right - below[0].left):
                continue
            if any(glyph.right > left - 0.4 * most and glyph.left < right for glyph in big):      # 붙어 있으면 첨자이거나 글 속의 작은 글이다
                continue
            held = {glyph.index for glyph in (*above, *below)}
            rest = [glyph for glyph in line if glyph.index not in held and not (glyph.text.isspace() and left <= glyph.left <= right)]
            before, after = [glyph for glyph in rest if glyph.left < left], [glyph for glyph in rest if glyph.left >= left]
            return [part for part in (before, above, below, *(beside_big(after) if after else [])) if any(not glyph.text.isspace() for glyph in part)]
    return [line]


def visual_lines(glyphs: list[Glyph]) -> list[list[Glyph]]:
    """글자를 화면의 줄로 묶어 위에서 아래로, 줄 안은 왼쪽부터 놓는다."""
    lines: list[list[Glyph]] = []
    for glyph in sorted(glyphs, key=lambda g: (-round(g.size, 1), g.index)):
        best = None
        for line in lines:
            if same_line(line[0], glyph) and (best is None or _shared(line[0], glyph) > _shared(best[0], glyph)):
                best = line
        if best is None:
            lines.append([glyph])
        else:
            best.append(glyph)
    lines.sort(key=lambda line: line[0].base)
    return [stacked(part) for line in lines for part in beside_big(sorted(line, key=lambda g: (g.left, g.index)))]


def _spacing(a: Glyph, b: Glyph, most: float = 0.32) -> bool:
    """한글과 영문·숫자가 만나는 자리의 좁은 틈(글자 크기의 1/4쯤)인지."""
    mixed = _HANGUL.match(a.text) and _LATIN.match(b.text) or _LATIN.match(a.text) and _HANGUL.match(b.text)
    return bool(mixed) and -0.1 <= (b.left - a.right) / max(a.size, b.size, 1e-6) <= most


def _stray(line: list) -> list[int]:
    out, before = [], None
    for index, char, glyph in line:
        if glyph is None:
            continue
        if not char.isspace():
            before = glyph
        elif before is not None and not -0.5 <= (glyph.left - before.right) / max(glyph.size, 1e-6) <= 3.0:
            out.append(index)
    return out


class Writer:
    """놓인 글자를 글로 적는다. spaced: PDFium이 낱말 사이에 공백을 만들어 넣은 자리 {뒤 글자 번호: 앞 글자 번호}.
    ending: 줄 끝에 저장된 공백 글자의 번호. stray: 앞 글자 옆이 아니라 줄의 다른 곳에 놓인 공백(한글과 공백의 글꼴이 다르면 공백만 뒤에 모아 저장된다)."""

    def __init__(self, symbols: dict[int, str], lines: list):
        self.symbols = symbols
        self.spaced: dict[int, int] = {}
        self.tight: set[int] = set()  # 한글과 영문·숫자 사이를 조판이 살짝 띄운 자리의 뒤 글자(공백이 아니다: 2027년)
        self.ending: set[int] = set()
        self.parted: dict[int, int] = {}  # 저장된 공백 글자가 사이에 있는 두 글자 {뒤 글자 번호: 앞 글자 번호}
        self.stray = {index for line in lines for index in _stray(line)}
        stores_spaces = any(glyph is not None and char == " " for line in lines for _, char, glyph in line)
        for line in lines:
            before, gap = None, False
            for index, char, glyph in line:
                if glyph is None:
                    gap = gap or char.isspace()
                    continue
                if gap and before is not None:
                    if stores_spaces and _spacing(before, glyph, 0.28 if self.stray else 0.32):
                        self.tight.add(index)
                    else:
                        self.spaced[index] = before.index
                before, gap = glyph, False
            solid, gap = None, False
            for index, char, glyph in line:
                if glyph is None:
                    continue
                if char.isspace():
                    gap = gap or index not in self.stray and glyph.right - glyph.left > 0.05 * glyph.size
                    continue
                if gap and solid is not None:
                    self.parted[index] = solid
                solid, gap = index, False
            for index, _, glyph in line:
                if index in self.stray and glyph.right - glyph.left > 0.05 * glyph.size:
                    self._place(glyph, [other for _, char, other in line if other is not None and not char.isspace()])
            if len(line) > 1 and line[-1][2] is not None and line[-1][1].isspace() and line[-1][0] not in self.stray:
                self.ending.add(line[-1][0])
        widths = sorted((glyph.right - glyph.left) / glyph.size for line in lines for _, char, glyph in line
                        if glyph is not None and char == " " and glyph.right - glyph.left > 0.05 * glyph.size)
        self.space = widths[len(widths) // 2] if widths else 0.35  # 공백 폭(글자 크기에 견준 비율)
        self.words = Counter(word.strip(".,;:!?()[]{}<>「」『』“”‘’\"'·") for line in lines for word in "".join(char for _, char, _ in line).split()[1:-1])   # 줄 가운데에 온전히 놓인 낱말
        self.by_word = False  # 낱말 단위로 줄을 바꾸는 문서인지(wrapping)

    def _place(self, space: Glyph, solid: list[Glyph]) -> None:
        """따로 모아 저장된 공백을 실제로 놓인 두 글자 사이의 공백으로 적는다."""
        after = min((glyph for glyph in solid if abs(glyph.left - space.right) <= 0.2 * space.size), key=lambda glyph: abs(glyph.left - space.right), default=None)
        before = min((glyph for glyph in solid if abs(glyph.right - space.left) <= 0.2 * space.size), key=lambda glyph: abs(glyph.right - space.left), default=None)
        if after is not None and before is not None:
            self.spaced[after.index] = before.index
            self.tight.discard(after.index)

    def line(self, line: list[Glyph]) -> str:
        shown = scripts(line)
        out, previous = "", None
        for glyph in line:
            if glyph.text.isspace() and glyph.right - glyph.left < 0.05 * glyph.size:
                continue  # 폭 없는 공백: 글자 사이가 떨어져 있는지로 정한다
            if previous is not None and not glyph.text.isspace() and not previous.text.isspace():
                apart = glyph.left - previous.right
                if previous.index in (self.spaced.get(glyph.index), self.parted.get(glyph.index)) or glyph.index != previous.index + 1 and glyph.index not in self.tight and apart > 0.22 * max(glyph.size, previous.size):
                    out += " "
            out += self.symbols.get(glyph.index) or shown.get(glyph.index) or glyph.text
            previous = glyph
        return " ".join(out.split())


# ---------------------------------------------------------------- 표 칸

@dataclass
class CellLine:
    text: str
    left: float
    right: float
    first: float     # 첫 글자 폭
    head: float      # 첫 낱말 폭
    tail: float      # 마지막 낱말 폭
    spaced: bool     # 줄 끝에 공백 글자가 저장되어 있음(낱말 사이에서 줄이 바뀜)
    size: float
    base: float = 0.0


def cell_lines(glyphs: list[Glyph], writer: Writer) -> list[CellLine]:
    out = []
    for line in visual_lines(glyphs):
        solid = [glyph for glyph in line if not glyph.text.isspace()]
        if not solid:
            continue
        text = writer.line(line)
        starts = [solid[0]] + [glyph for previous, glyph in zip(solid, solid[1:])
                               if glyph.index in writer.spaced or glyph.index != previous.index + 1]
        head = max((glyph.right for glyph in solid if len(starts) == 1 or glyph.left < starts[1].left), default=solid[0].right)
        out.append(CellLine(text, solid[0].left, solid[-1].right, solid[0].right - solid[0].left, head - solid[0].left,
                             solid[-1].right - starts[-1].left, line[-1].text.isspace() or solid[-1].index + 1 in writer.ending, max(glyph.size for glyph in solid), solid[0].base))
    return out


def _margin(lines: list[CellLine], box: Box) -> float:
    """글이 칸 옆면에 가장 가까이 간 거리."""
    return max(min(min(line.left - box[0], box[2] - line.right) for line in lines), 0.5)


def cell_padding(cells: list[tuple[list[CellLine], Box]]) -> float:
    """표의 칸 안쪽 여백. 여러 칸의 글이 닿아 있는 가장 좁은 거리로 보고, 가운데에 놓인 짧은 글만 있는 칸에도 쓴다."""
    found = sorted(_margin(lines, box) for lines, box in cells)
    return next((a for a, b in zip(found, found[1:]) if b - a <= 0.5), 8.0)


def _inner(lines: list[CellLine], box: Box, padding: float) -> float:
    """칸 안쪽 여백을 뺀 폭. 짧은 이름만 있는 칸은 칸을 채우지 않아 제 글로는 여백을 알 수 없으므로 표의 여백을 쓴다."""
    short = all(len(line.text) <= 6 and " " not in line.text for line in lines)
    return box[2] - box[0] - 2 * min(_margin(lines, box), padding if short else 8.0, 8.0)


def wrapping(cells: list[tuple[list[CellLine], Box, float]], space: float) -> bool:
    """이 쪽의 칸들이 한글을 낱말 단위로 줄바꿈했는지. 공백과 글자 하나가 더 들어갈 자리가 있는데 줄을 바꿨으면 낱말 단위다.
    그런 곳 없이 줄바꿈이 여럿이면 글자 단위로 본다."""
    breaks = 0
    for lines, box, padding in cells:
        inner = _inner(lines, box, padding) if len(lines) > 1 else 0.0
        for line, following in zip(lines, lines[1:]):
            room = inner - (line.right - line.left)
            if not _HANGUL.match(following.text) or room >= following.head + space * following.size:
                continue
            breaks += 1
            if room > following.first + space * following.size + 0.5:
                return True
    return breaks < 4


_UNIT = re.compile(r"(?:년|월|일|개|건|회|명|원|점|차|호|시|분|초|배|천|백|만|억|층|인|대|식|급|종|단|등|톤|매|부|쪽|권|주|세|위|조|항|학|학년|퍼센트|여)")


def broken(a: str, b: str, words: Counter, usual: bool) -> bool:
    """한글과 한글 사이에서 바뀐 칸 안의 줄이 낱말 가운데에서 끊긴 것인지. 분명한 근거가 없으면 usual(그 쪽의 줄바꿈 방식)을 따른다."""
    from app.pdf_paragraphs import _cut, _last
    if re.search(r"(?:^|(?:^|\s)[가-힣] )[가-힣] [가-힣]$", a):
        return False                    # 벌려 쓴 이름 아래의 다른 이름
    left, right = _last(a), b.split()[0]
    if _cut(left, right, words):
        return True
    return usual and not (len(left) > 2 and re.search(r"(?:[을를의]|에서|으로|하고|하여|하는|또는)$", left) and not any((left + right[:1]) in word for word in words))


_SPREAD = re.compile(r"(?!.*[및또더못]|.* 등$|.*할 수|.*수 있|그 외|[년월일금원 ]+$)\(?[가-힣](?: [가-힣]){1,8}(?:\s?\([^)]*\)|\d?\)|[⁰¹²³⁴-⁹]+\)?|[⁾)])*")       # 칸 너비에 맞춰 글자를 벌려 쓴 줄('졸 업', '참 가 율(%)')


def join_lines(lines: list[CellLine], box: Box, writer: Writer, padding: float = 8.0) -> str:
    """칸 너비 때문에 나뉜 줄을 잇는다: 낱말 가운데에서 끊긴 줄은 붙이고 나머지는 한 칸 띄운다.
    줄 끝에 공백 글자가 저장되어 있으면 그 공백으로, 없으면 칸 너비와 낱말 폭으로 정한다."""
    if not lines:
        return ""
    if len(lines) > 1 and all(len(line.text) == 1 for line in lines):
        return "".join(line.text for line in lines)  # 좁은 칸에 세로로 쓴 이름
    spread = [1 < len(lines) <= 5 and all(len(line.text) <= 18 for line in lines) and _SPREAD.fullmatch(line.text) is not None for line in lines]
    texts = [re.sub(r"(?<=[가-힣]) (?=[가-힣])", "", line.text) if loose else line.text for line, loose in zip(lines, spread)]      # 여러 줄로 나눠 쓴 이름에서만 붙인다
    out = texts[0]
    inner = _inner(lines, box, padding)
    loose = any(re.search(r"\d,\s", line.text) for line in lines)
    for at, (previous, line) in enumerate(zip(lines, lines[1:]), start=1):
        a, b = previous.text, texts[at]
        full = inner - (previous.right - previous.left) < line.first + 0.15
        if previous.spaced or spread[at - 1] or spread[at]:
            glue = False
        elif re.search(r"[0-9A-Za-z가-힣)][-/~∼～(]$", a) or b[0] in "),.%℃" or (a[-1] == "," and b[0].isdigit() and a[-2:-1].isdigit() and not loose):
            glue = True
        elif a[-1].isdigit() and b[0].isdigit():
            glue = full and len(lines) == 2 and len(a) >= 5 and a.isdigit() and b.isdigit() and len(b) < len(a)  # 긴 번호 하나. 그 밖에는 줄마다 다른 값이다
        elif a[-1].isascii() and a[-1].isalpha() and b[0].isascii() and b[0].isalpha():
            another = a[-1].islower() and re.match("[A-Z][a-z]", b) and line.base - previous.base > 1.5 * previous.size   # 줄을 띄워 적은 다른 이름
            glue = full and " " not in a and not another and previous.right - previous.left > 0.6 * inner
        elif _HANGUL.match(b[0]) and (_HANGUL.match(a[-1]) or a[-1].isdigit()) or b[0] == "(" and _HANGUL.match(a[-1]):
            glue = full and (not writer.by_word or len(a) <= 3 and previous.tail + line.head > inner)
            if full and _HANGUL.match(a[-1]) and _HANGUL.match(b[0]):       # 글자 단위와 낱말 단위 줄바꿈이 섞인 쪽도 있다
                glue = broken(a, b, writer.words, glue)
            elif a[-1].isdigit() and not _UNIT.match(b):
                glue = False
        else:
            glue = False
        out += b if glue else " " + b
    return out


def _screen_lines(line):
    """PDFium이 줄바꿈 없이 이어 준 화면 줄들. 줄 끝 괄호와 줄머리 빈칸을 따로 그린 PDF에서, 아래 줄이 왼쪽 끝에서 다시 시작하는데도 한 줄로 준다."""
    start, first, before = 0, None, None
    for at, (_, _, glyph) in enumerate(line):
        if glyph is None or glyph.text.isspace() or not glyph.upright:
            continue
        if before is not None and before.text != "-" and glyph.base - before.base >= 0.9 * max(glyph.size, before.size) and glyph.left < min(first + 4 * glyph.size, before.left):
            cut = at
            while line[cut - 1][2] is not None and line[cut - 1][2] is not before and abs(line[cut - 1][2].base - glyph.base) < abs(line[cut - 1][2].base - before.base):
                cut -= 1
            upper = line[start:cut]
            while upper and upper[-1][2] is None:
                upper = upper[:-1]
            yield upper
            start, first = cut, None
        before = glyph
        first = glyph.left if first is None else min(first, glyph.left)
    yield line[start:]


def whole_lines(lines):
    """화면의 줄로 맞춘다: PDFium이 이어 준 두 줄은 나누고, 첨자·다른 글꼴 때문에 둘로 나눈 같은 줄은 잇는다(SO₄²⁻의 '2-'가 다음 줄로 떨어진다)."""
    out: list[list[tuple[int, str, Glyph | None]]] = []
    numbers: list[int] = []  # 이은 줄 → PDFium 줄 번호
    for number, line in ((number, part) for number, line in enumerate(lines) for part in _screen_lines(line)):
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
    if not any(glyph.upright for glyph in before + after):      # 여백에 세로로 눕혀 쓴 글
        a, b = before[-1], after[0]
        return abs(a.left - b.left) < 0.1 and abs(a.right - b.right) < 0.1 and abs(a.size - b.size) < 0.1 and abs(a.base - b.base) < 1.1 * a.size
    if not all(glyph.upright and same_line(largest, glyph) for glyph in before + after):
        return False
    left, right = (min(g.left for g in before), max(g.right for g in before)), (min(g.left for g in after), max(g.right for g in after))
    return max(left[0], right[0]) - min(left[1], right[1]) < 0.6 * largest.size
