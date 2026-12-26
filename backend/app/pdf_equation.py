"""PDF의 식을 한 줄 글로 적는다. 한글(HWP) 수식 글꼴은 글자를 사설 영역(U+E0xx)에 두고 분수를 막대 글자 위아래의 글로 그리며, 다른 프로그램은 분수와 근호를 선으로 그린다."""
from __future__ import annotations

from dataclasses import replace
import string

_BAR = "\ue06d"
_RUNS = {0xE000: string.ascii_uppercase + string.ascii_lowercase + "1234567890", 0xE042: "%*()-=+[]{}|;:", 0xE052: ",./<>", 0xE05A: "→∫√", 0xE067: "∑∏",
         0xE078: "⎧⎨⎩⎪⎛⎜⎝⎞⎟⎠", 0xE085: "ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩαβγδεζηθικλμνξοπρστυφχψω", 0xE0C8: "°", 0xE0E5: string.ascii_lowercase, 0xE100: "⎡⎢⎤⎣⎦⎥"}
LETTERS = {chr(start + at): char for start, run in _RUNS.items() for at, char in enumerate(run)} | {"\ue03e": ""}
_PIECES = {"⎧": "{", "⎛": "(", "⎞": ")", "⎡": "[", "⎤": "]", **dict.fromkeys("⎨⎩⎪⎜⎝⎟⎠⎢⎣⎦⎥", "")}     # 큰 괄호는 위 조각만 괄호로 적는다


def equation_font(name: str) -> bool:
    return "hyhwpeq" in name.casefold() or "hancomeqn" in name.casefold()


def _side(glyphs: list) -> str:
    text = "".join(_PIECES.get(glyph.text, glyph.text) for glyph in sorted(glyphs, key=lambda glyph: (glyph.left, glyph.index)) if not glyph.text.isspace())
    return text if text.isalnum() or text.startswith("(") and text.endswith(")") and text.count("(") == 1 else f"({text})"


def straighten(lines: list, marks: set[int]) -> list:
    """수식 글자(marks: 글자 번호)가 있는 줄들. 분수는 '(분자)/(분모)'로, 여러 줄로 갈라진 수식은 한 줄로 모은다."""
    if not marks:
        return lines
    place = {}
    glyphs = []
    for number, line in enumerate(lines):
        for _, _, glyph in line:
            if glyph is not None:
                place[glyph.index] = number
                if glyph.upright and not glyph.text.isspace():
                    glyphs.append(glyph)
    gone: set[int] = set()
    fractions = {}
    for bar in sorted((glyph for glyph in glyphs if glyph.text == _BAR), key=lambda glyph: glyph.right - glyph.left):
        inside = [glyph for glyph in glyphs if glyph is not bar and glyph.index not in gone and bar.left - 1 <= (glyph.left + glyph.right) / 2 <= bar.right + 1
                  and glyph.text != _BAR and abs((glyph.top + glyph.base) / 2 - bar.base) <= 1.6 * glyph.size]
        above, below = ([glyph for glyph in inside if (glyph.top + glyph.base) / 2 < bar.base], [glyph for glyph in inside if (glyph.top + glyph.base) / 2 >= bar.base])
        if not above or not below:
            continue
        size = max(glyph.size for glyph in inside)
        whole = replace(bar, text=f"{_side(above)}/{_side(below)}", size=size, top=bar.base - 0.35 * size, base=bar.base + 0.35 * size)
        gone |= {bar.index, *(glyph.index for glyph in inside)}
        glyphs = [glyph for glyph in glyphs if glyph.index not in gone] + [whole]
        gone.discard(bar.index)
        fractions[bar.index] = whole
    if not fractions:
        return [[(index, _PIECES.get(char, char), replace(glyph, text=_PIECES.get(char, char)) if glyph is not None and index in marks else glyph)
                 for index, char, glyph in line if index not in marks or _PIECES.get(char, char)] for line in lines]
    rows: list[tuple[int, list]] = []                        # (놓을 줄, 한 줄로 모은 글자)
    left = {glyph.index: glyph for glyph in glyphs if glyph.index in marks}
    for whole in sorted(fractions.values(), key=lambda glyph: (glyph.base, glyph.left)):
        if whole.index not in left:
            continue
        middle = (whole.top + whole.base) / 2
        near = sorted((glyph for glyph in glyphs if abs((glyph.top + glyph.base) / 2 - middle) <= 1.2 * whole.size and (glyph.index in marks or not glyph.text[0].isalnum())),
                      key=lambda glyph: glyph.left)
        row = [whole]
        for side in (reversed(near[:near.index(whole)]), near[near.index(whole) + 1:]):
            for glyph in side:
                if min(abs(glyph.left - other.right) for other in row) > 1.5 * whole.size and min(abs(other.left - glyph.right) for other in row) > 1.5 * whole.size:
                    break
                row.append(glyph)
        row = [replace(glyph, text=_PIECES.get(glyph.text, glyph.text), size=whole.size, top=whole.top, base=whole.base) for glyph in sorted(row, key=lambda glyph: glyph.left)]
        rows.append((min(place[glyph.index] for glyph in row), [(glyph.index, glyph.text, glyph) for glyph in row if glyph.text]))
        gone |= {glyph.index for glyph in row}
        for glyph in row:
            left.pop(glyph.index, None)
    out = []
    for number, line in enumerate(lines):
        kept = [entry for entry in line if entry[0] not in gone]
        if any(glyph is not None for _, _, glyph in kept) or len(kept) == len(line):
            out.append(kept)
        out += [row for at, row in rows if at == number]
    return out


# ---------------------------------------------------------------- 막대를 선으로 그린 분수, 근호, 위아래에 범위를 적은 ∑, 큰 괄호

_EQUALS = frozenset("=＝≥≤≈<>")
_SUMS = frozenset("∑∏∫Σ")
_JOINS = _EQUALS | frozenset("×÷·∙⋅*+＋-−－–±/／")
_OPENS, _CLOSES = frozenset("(（[［{〔"), frozenset(")）]］}〕")
FAR = 6                  # '=' 앞뒤는 탭으로 벌려 쓰기도 한다(글자 크기에 견준 거리)
_SHRUNK = -30_000        # 줄인 식에 붙이는 번호의 시작
_TALL = frozenset(map(chr, range(0x239B, 0x23B4)))       # 여러 조각으로 그린 큰 괄호


def _written(glyphs: list, symbols: dict[int, str]) -> str:
    from app.pdf_glyphs import scripts
    ordered = sorted(glyphs, key=lambda glyph: (glyph.left, glyph.index))
    small = scripts(ordered)
    out, before = "", None
    for glyph in ordered:
        if before is not None and glyph.left - before.right > 0.18 * max(glyph.size, before.size) \
                and not (glyph.index <= _SHRUNK and out[-1] in _OPENS or before.index <= _SHRUNK and symbols.get(glyph.index, glyph.text) in _CLOSES):
            out += " "
        out += symbols.get(glyph.index) or small.get(glyph.index) or glyph.text
        before = glyph
    return out


def plus_minus(lines: list, across: list, strokes: list) -> dict[int, str]:
    """'+'에만 밑줄을 그어 쓴 ±. 작은 글자의 밑줄은 괘선으로 치지 않을 만큼 짧아 획에서도 찾는다."""
    rules = [(line.at, line.start, line.end) for line in across] + [(a[1], *sorted((a[0], b[0]))) for a, b in (points for points in strokes if len(points) == 2) if abs(a[1] - b[1]) <= 0.2]
    return {index: "±" for line in lines for index, char, glyph in line if char == "+" and glyph is not None
            and any(abs(start - glyph.left) <= 1.2 and abs(end - glyph.right) <= 1.2 and 0 <= at - glyph.base <= 0.3 * glyph.size for at, start, end in rules)}


def _roots(across: list, strokes: list, size: float) -> list[tuple[float, float, float, float, float]]:
    """근호를 그린 선: 오른쪽 위로 올라간 짧은 획의 끝에서 가로선이 이어진다. (기호의 왼쪽, 가로선의 왼쪽, 오른쪽, 위, 아래)."""
    rises, tops = [], [(line.start, line.end, line.at) for line in across]
    for points in strokes:
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            (x0, y0), (x1, y1) = ((ax, ay), (bx, by)) if ay > by else ((bx, by), (ax, ay))
            if 0.05 * (y0 - y1) < x1 - x0 < 0.8 * (y0 - y1) and 0.6 * size <= y0 - y1 <= 5 * size:
                rises.append((x0, y0, x1, y1))
            elif abs(ay - by) <= 0.5:
                tops.append((min(ax, bx), max(ax, bx), (ay + by) / 2))
    out = {}
    for x0, y0, x1, y1 in rises:
        for start, end, at in tops:
            if abs(start - x1) <= 1.2 and abs(at - y1) <= 1.2 and end - start >= 0.5 * size:
                out[round(start), round(at)] = x0, start, end, at, y0
    return list(out.values())


class _Formulas:
    """한 쪽의 식을 안쪽부터 한 글자처럼 줄여 간다."""

    def __init__(self, glyphs: list, across: list, down: list, symbols: dict[int, str], strokes: list):
        self.symbols, self.down = symbols, down
        self.pool = {glyph.index: glyph for glyph in glyphs}
        self.reach = {}                          # 줄인 글자 → 실제로 놓인 (위, 아래)
        self.parts: dict[int, set[int]] = {}     # 줄인 글자 → 원래 글자 번호
        self.failed: list[tuple[tuple, str]] = []
        sizes = sorted(glyph.size for glyph in glyphs)
        self.size = sizes[len(sizes) // 2]
        self.roots = _roots(across, strokes, self.size)
        self.signs = {}                          # √를 글자로 그린 근호의 그 글자
        for glyph in glyphs:
            if self.shown(glyph) != "√":
                continue
            line = next((line for line in across if abs(line.start - glyph.right) <= 0.3 * glyph.size and 0.4 * glyph.size <= glyph.base - line.at <= 2.2 * glyph.size and line.end - line.start >= 0.5 * self.size), None)
            if line is not None:
                mark = glyph.left, line.start, line.end, line.at, glyph.base + 0.3 * glyph.size
                self.roots.append(mark)
                self.signs[mark] = glyph
        # 표의 선은 세로선에 닿는다. 근호의 가로선도 분수의 막대가 아니다
        self.bars = [line for line in across if line.end - line.start >= 0.8 * self.size
                     and not any(abs(line.at - at) <= 1.5 and abs(line.start - start) <= 1.5 for _, start, _, at, _ in self.roots)
                     and not any(upright.start - 2 <= line.at <= upright.end + 2 and line.start - 1.5 <= upright.at <= line.end + 1.5 for upright in down)]

    def shown(self, glyph) -> str:
        return self.symbols.get(glyph.index, glyph.text)

    def written(self, glyphs: list) -> str:
        return _written(glyphs, self.symbols)

    def span(self, glyph) -> tuple[float, float]:
        return self.reach.get(glyph.index, (glyph.top, glyph.base))

    def parted(self, left: float, right: float, at: float) -> bool:
        return any(line.start < at < line.end and left <= line.at <= right for line in self.down)

    def within(self, left: float, right: float) -> list:
        return [glyph for glyph in self.pool.values() if left - 2 <= (glyph.left + glyph.right) / 2 <= right + 2]

    def alone(self, row: list) -> bool:
        """이 줄의 글이 양옆의 다른 글과 이어지지 않는지(문장의 한 도막이 아닌지)."""
        left, right, base, size = min(g.left for g in row), max(g.right for g in row), row[0].base, max(g.size for g in row)
        held = {glyph.index for glyph in row}
        return not any(glyph.index not in held and abs(glyph.base - base) <= 0.4 * size and (-0.5 * size <= left - glyph.right <= size or -0.5 * size <= glyph.left - right <= size)
                       for glyph in self.pool.values())

    def shrink(self, used: list, text: str, left: float, right: float, base: float, size: float):
        whole = replace(used[0], index=_SHRUNK - len(self.parts), text=text, left=left, right=right, base=base, top=base - 0.7 * size, size=size, beside=None, upright=True)
        self.reach[whole.index] = min(self.span(g)[0] for g in used), max(self.span(g)[1] for g in used)
        self.parts[whole.index] = {index for glyph in used for index in self.parts.get(glyph.index, {glyph.index})}
        for glyph in used:
            del self.pool[glyph.index]
        self.pool[whole.index] = whole
        return whole

    def fail(self, used: list) -> None:
        first = min(self.span(glyph)[1] for glyph in used) + 0.5 * self.size
        box = min(g.left for g in used), min(self.span(g)[0] for g in used), max(g.right for g in used), max(self.span(g)[1] for g in used)
        self.failed.append((box, self.written([glyph for glyph in used if self.span(glyph)[1] <= first])))

    # ------------------------------------------------------------ 분수

    def beside(self, bar, size: float):
        """막대 바로 옆, 글자 가운데 높이에 놓인 연산 기호·괄호나 앞서 줄인 식."""
        for glyph in self.pool.values():
            if abs(glyph.base - 0.3 * glyph.size - bar.at) > 0.35 * size:
                continue
            left, right = bar.start - glyph.right, glyph.left - bar.end
            char = self.shown(glyph)
            before, after = -0.5 * size <= left <= (3 if char in _EQUALS else 1.5) * size, -0.5 * size <= right <= 1.5 * size
            if (before and (char in _JOINS | _OPENS or char in "xX" and self.alone([glyph])) or after and (char in _JOINS | _CLOSES or char in "xX" and self.alone([glyph]))
                    or glyph.index in self.parts and (before or after)) and not self.parted(min(glyph.right, bar.end), max(glyph.left, bar.start), bar.at):
                return glyph
        return None

    def holder(self, bar, size: float) -> bool:
        """더 긴 막대의 분자·분모나 근호 안에 든 막대인지."""
        return any(other is not bar and other.start - 2 <= bar.start and bar.end <= other.end + 2 and other.end - other.start > bar.end - bar.start + 2
                   and 0.5 * size < abs(other.at - bar.at) <= 2.2 * size and self.beside(other, size) is not None for other in self.bars) \
            or any(start - 2 <= bar.start and bar.end <= end + 2 and top < bar.at < bottom for _, start, end, top, bottom in self.roots)

    def fraction(self, bar) -> bool:
        inside = self.within(bar.start, bar.end)
        near = [glyph for glyph in inside if abs(glyph.base - 0.3 * glyph.size - bar.at) <= 1.6 * glyph.size]
        if not near:
            return False
        size = max(glyph.size for glyph in near)
        above = [glyph for glyph in inside if -0.1 * size <= bar.at - self.span(glyph)[1] <= 1.1 * size]
        below = [glyph for glyph in inside if -0.4 * size <= self.span(glyph)[0] - bar.at <= 0.9 * size and self.span(glyph)[1] > bar.at + 0.55 * size]
        if above and self.underlined(bar, above, size):
            return self.under_rule(bar, above, below, size)
        if not above or not below:
            return False
        level = all(max(g.base for g in part) - min(g.base for g in part) <= 0.45 * size for part in (above, below))
        if self.beside(bar, size) is None and not self.holder(bar, size):
            return False
        used = [*above, *below]
        top, bottom = min(self.span(g)[0] for g in above), max(self.span(g)[1] for g in below)
        more = [glyph for glyph in inside if glyph not in used and (0 <= top - self.span(glyph)[1] <= 0.7 * size or 0 <= self.span(glyph)[0] - bottom <= 0.45 * size)]
        rows = [[glyph for glyph in more if (self.span(glyph)[1] <= top) is upper] for upper in (True, False)]
        extra = [glyph for row in rows if row and self.alone(row) and not any(line is not bar and abs(line.at - self.span(row[0])[1]) <= 0.9 * size and line.start < row[0].right and line.end > row[0].left
                                                                             for line in self.bars) for glyph in row]
        self.bars.remove(bar)
        if extra or not level:
            self.fail(used + extra)
            return False
        self.shrink(used, f"({self.written(above)})/({self.written(below)})", bar.start, bar.end, bar.at + 0.3 * size, size)
        return True

    def underlined(self, bar, above: list, size: float) -> bool:
        """'=' 뒤의 글에 그은 밑줄인지."""
        base = above[0].base
        if not 0 <= bar.at - base <= 0.35 * size or max(g.base for g in above) - min(g.base for g in above) > 0.45 * size:
            return False
        sign = max((glyph for glyph in self.pool.values() if abs(glyph.base - base) <= 0.15 * size and glyph.right <= bar.start + 0.5 * size and glyph not in above), key=lambda glyph: glyph.right, default=None)
        return sign is not None and self.shown(sign) in _EQUALS and bar.start - sign.right <= FAR * size and not self.parted(sign.right, bar.start, base)

    def under_rule(self, bar, above: list, below: list, size: float) -> bool:
        """밑줄로 그린 분수: 분모는 막대 바로 아래에 따로 놓여 있다."""
        self.bars.remove(bar)
        run = list(below)
        for glyph in sorted((glyph for glyph in self.pool.values() if below and glyph not in below and abs(glyph.base - below[0].base) <= 0.45 * size), key=lambda glyph: glyph.left):
            if 0 <= glyph.left - max(g.right for g in run) + 0.5 * size <= 1.5 * size:
                run.append(glyph)               # 막대보다 오른쪽으로 나간 분모
        if not run:
            following = min((glyph for glyph in self.pool.values() if abs(glyph.base - above[0].base) <= 0.15 * size and glyph.left >= bar.end - 0.5 * size and glyph not in above), key=lambda glyph: glyph.left, default=None)
            if following is not None and self.shown(following) in _EQUALS and following.left - bar.end <= 2 * size and any(self.shown(glyph) in _JOINS or self.shown(glyph) in "xX" for glyph in above):
                self.fail(above)                # '= 0.5 mg x 2 L =': 분모가 다음 쪽으로 넘어갔다
            return False
        left, right = min(g.left for g in run), max(g.right for g in run)
        if left < bar.start - 2 and right > bar.end + 2 and (right - left) > 1.5 * (bar.end - bar.start) or not self.alone(run) or self.shown(min(run, key=lambda glyph: glyph.left)) in _OPENS:
            return False                        # 밑줄 친 값 아래의 본문이나 '(부가세 별도)'
        if abs((left + right) - (bar.start + bar.end)) / 2 <= max(size, 0.12 * (bar.end - bar.start)) or bar.start - 2 <= left and right <= bar.end + 2:
            self.shrink([*above, *run], f"({self.written(above)})/({self.written(run)})", bar.start, bar.end, above[0].base, size)
            return True
        if left >= bar.start - 2:
            self.fail([*above, *run])
        return False

    # ------------------------------------------------------------ 근호·∑·큰 괄호

    def root(self, mark) -> bool:
        left, start, end, top, bottom = mark
        inside = [glyph for glyph in self.within(start, end) if glyph is not self.signs.get(mark) and top - 1 <= self.span(glyph)[0] + 0.35 * glyph.size and self.span(glyph)[1] <= bottom + 0.6 * glyph.size]
        if not inside:
            self.roots.remove(mark)
            return False
        size = max(glyph.size for glyph in inside)
        level = [glyph.base for glyph in inside if glyph.size > 0.75 * size]
        if max(level) - min(level) > 0.45 * size or any(not -0.8 * size <= glyph.base - max(level) <= 0.45 * size for glyph in inside):       # 첨자는 높이가 달라도 된다
            return False
        sign = [self.signs[mark]] if mark in self.signs else []
        self.shrink([*inside, *sign], f"√({self.written(inside)})", left, end, inside[0].base, size)
        self.roots.remove(mark)
        return True

    def sums(self) -> None:
        for sign in [glyph for glyph in self.pool.values() if self.shown(glyph) in _SUMS]:
            near = [glyph for glyph in self.pool.values() if glyph is not sign and glyph.size <= 0.75 * sign.size
                    and sign.left - 0.6 * sign.size <= (glyph.left + glyph.right) / 2 <= sign.right + 0.6 * sign.size]
            above = [glyph for glyph in near if 0.55 * sign.size <= sign.base - glyph.base <= 1.5 * sign.size]
            below = [glyph for glyph in near if 0.25 * sign.size <= glyph.base - sign.base <= 1.2 * sign.size]
            above = [glyph for glyph in above if max(other.base for other in above) - glyph.base <= 0.45 * glyph.size]      # 바로 위·아래 한 줄만 범위다
            below = [glyph for glyph in below if glyph.base - min(other.base for other in below) <= 0.45 * glyph.size]
            if above and below and len(above) <= 6 and any(self.shown(glyph) == "=" for glyph in below):
                used = {glyph.index for glyph in (sign, *above, *below)}
                size = max((g.size for g in self.pool.values() if abs(g.base - sign.base) <= 0.45 * sign.size and g.index not in used), default=sign.size)
                self.shrink([sign, *above, *below], f"{self.shown(sign)}_{{{self.written(below)}}}^{{{self.written(above)}}}", sign.left, sign.right, sign.base, size)

    def brackets(self, strokes: list) -> None:
        """여러 줄을 묶은 큰 괄호(행렬, 경우를 나눈 식)."""
        pairs = []
        shapes = [points for points in strokes if len(points) == 4 and abs(points[0][1] - points[1][1]) <= 0.5 and abs(points[2][1] - points[3][1]) <= 0.5 and abs(points[1][0] - points[2][0]) <= 0.5]
        for a in shapes:
            for b in shapes:
                high = abs(a[1][1] - a[2][1])
                if a[0][0] > a[1][0] and b[0][0] < b[1][0] and a[1][0] < b[1][0] and high >= 1.8 * self.size and max(a[0][0] - a[1][0], b[1][0] - b[0][0]) <= 0.4 * high \
                        and abs(min(a[1][1], a[2][1]) - min(b[1][1], b[2][1])) <= 1 and abs(max(a[1][1], a[2][1]) - max(b[1][1], b[2][1])) <= 1:
                    pairs.append((a[1][0], min(a[1][1], a[2][1]), b[1][0], max(a[1][1], a[2][1])))
        glyphs = list(self.pool.values())
        big = [glyph for glyph in glyphs if self.shown(glyph) in _OPENS | _CLOSES and glyph.size >= 1.8 * self.size]
        for a in big:
            match = next((b for b in sorted(big, key=lambda glyph: glyph.left) if self.shown(a) in _OPENS and self.shown(b) in _CLOSES and b.left > a.right and abs(a.base - b.base) <= 2), None)
            if match is not None:
                pairs.append((a.left, a.base - 0.8 * a.size, match.right, a.base + 0.25 * a.size))
        columns: dict[int, list] = {}
        for glyph in glyphs:
            if self.shown(glyph) in _TALL:
                columns.setdefault(round(glyph.left / 3), []).append(glyph)
        for pieces in columns.values():
            if len(pieces) > 1:
                pairs.append((min(g.left for g in pieces), min(g.top for g in pieces), max(g.right for g in pieces) + 12 * self.size, max(g.base for g in pieces)))
        for left, top, right, bottom in pairs:
            held = [glyph for glyph in glyphs if left < (glyph.left + glyph.right) / 2 < right and top - 2 <= glyph.base - 0.35 * glyph.size <= bottom + 2
                    and glyph not in big and self.shown(glyph) not in _TALL and glyph.text.strip()]
            rows = sorted({round(glyph.base) for glyph in held if glyph.size >= 0.8 * self.size})
            if len(held) > 2 and any(b - a >= 0.9 * self.size for a, b in zip(rows, rows[1:])) and not any(box[0] <= left + 1 and box[1] <= top + 1 and box[2] >= right - 1 for box, _ in self.failed):
                self.fail(held)

    def reduce(self, strokes: list) -> None:
        again = True
        while again:
            again = False
            for bar in sorted(self.bars, key=lambda line: line.end - line.start):
                again = self.fraction(bar) or again
            for mark in sorted(self.roots, key=lambda mark: mark[2] - mark[1]):
                again = self.root(mark) or again
        for left, start, end, top, bottom in self.roots:
            self.fail([glyph for glyph in self.within(start, end) if top - 1 <= self.span(glyph)[1] and self.span(glyph)[0] <= bottom + 1])
        self.sums()
        self.brackets(strokes)

    # ------------------------------------------------------------ 한 줄로 모으기

    def folded(self, whole) -> list[tuple[object, set[int]]]:
        """식의 가운데 높이에 두 줄로 접어 놓은 이름('입찰가격평가 / 배점한도')을 한 글자처럼 적은 것과 그 글자들."""
        size = whole.size

        def part(low: float, high: float) -> list:
            return sorted((glyph for glyph in self.pool.values() if glyph.index > _SHRUNK and low * size <= glyph.base - whole.base <= high * size), key=lambda glyph: glyph.left)

        upper, lower = part(-0.75, -0.3), part(0.3, 0.75)
        out = []
        while upper and lower:
            a, b = ([row[0]] for row in (upper, lower))
            for row, run in ((upper, a), (lower, b)):
                while len(row) > len(run) and row[len(run)].left - run[-1].right <= size:
                    run.append(row[len(run)])
            if a[0].left < b[-1].right and b[0].left < a[-1].right:
                left, right = min(a[0].left, b[0].left), max(a[-1].right, b[-1].right)
                if not any(abs(glyph.base - whole.base) <= 0.25 * size and glyph.left < right and glyph.right > left for glyph in self.pool.values()):
                    out.append((replace(whole, index=_SHRUNK * 2 - len(out), text=f"{self.written(a)} {self.written(b)}", left=left, right=right), {glyph.index for glyph in [*a, *b]}))
                upper, lower = upper[len(a):], lower[len(b):]
            elif a[0].left < b[0].left:
                upper = upper[len(a):]
            else:
                lower = lower[len(b):]
        return out

    def line(self, whole, slashes: list) -> tuple[object, set[int]]:
        """줄인 식과 그 양옆에 이어지는 글을 한 줄로 적은 것과, 그 줄이 쓴 글자."""
        size = whole.size
        folded = self.folded(whole)
        names = {glyph.index: held for glyph, held in folded}
        level = lambda glyph: abs(glyph.base - whole.base) <= 0.45 * max(size, glyph.size)  # noqa: E731
        row = sorted((glyph for glyph in [*self.pool.values(), *slashes, *(glyph for glyph, _ in folded)] if glyph is not whole and (level(glyph) or glyph.beside is not None and level(glyph.beside))
                      and not any(glyph.index in held for held in names.values())), key=lambda glyph: glyph.left)
        chain = [whole]
        for side, step in ((reversed([glyph for glyph in row if glyph.right <= whole.left + 0.5 * size]), -1), ([glyph for glyph in row if glyph.left >= whole.right - 0.5 * size], 1)):
            edge = whole
            for glyph in side:
                gap = edge.left - glyph.right if step < 0 else glyph.left - edge.right
                if gap > (FAR if self.shown(glyph) in _EQUALS or self.shown(edge) in _EQUALS else 4) * size or self.parted(min(edge.right, glyph.right), max(edge.left, glyph.left), glyph.base - 0.3 * size):
                    break
                chain.append(glyph)
                edge = glyph
        members = {index for glyph in chain for index in names.get(glyph.index) or self.parts.get(glyph.index, {glyph.index})}
        out = replace(whole, text=self.written(chain), left=min(glyph.left for glyph in chain), right=max(glyph.right for glyph in chain))
        for index in {glyph.index for glyph in chain} | members:
            self.pool.pop(index, None)
        return out, members


def flatten(lines: list, numbers: list[int], across: list, down: list, symbols: dict[int, str], strokes: list = ()) -> tuple[list, list[int], list]:
    """선으로 그린 분수·근호와 위아래에 범위를 적은 ∑를 한 줄로 적은 줄들, 그 줄 번호, 한 줄로 적지 못한 식의 (상자, 글).
    분수의 막대는 옆의 연산 기호·괄호와 같은 높이에 있거나, '=' 뒤 글의 밑줄이면서 분모가 그 가운데 아래에 따로 놓인 가로선이다.
    strokes: 끝이 열린 선의 꼭짓점. 근호와, 글자가 아니라 비스듬한 선으로 그린 '/'를 여기서 찾는다."""
    glyphs = [glyph for line in lines for _, _, glyph in line if glyph is not None and glyph.upright and not glyph.text.isspace()]
    if not glyphs:
        return lines, numbers, []
    found = _Formulas(glyphs, across, down, symbols, strokes)
    corners = [(start, top) for _, start, _, top, _ in found.roots]
    found.reduce(strokes)
    slashes = []
    for number, points in enumerate(strokes):
        (x0, y0), (x1, y1) = sorted((points[0], points[-1]), key=lambda point: point[1])
        size = (y1 - y0) / 1.2
        if len(points) == 2 and 4 <= size <= 40 and 0.05 * size < x0 - x1 < size and not any(abs(x0 - x) <= 1.2 and abs(y0 - y) <= 1.2 for x, y in corners):
            slashes.append(replace(glyphs[0], index=-20_000 - number, text="/", left=x1, right=x0, size=size, base=y1 - 0.2 * size, top=y1 - 0.9 * size, beside=None))
    place = {glyph.index: number for number, line in enumerate(lines) for _, _, glyph in line if glyph is not None}
    gone: set[int] = set()
    written: list[tuple[int, object]] = []
    for index in list(found.parts):
        whole = found.pool.get(index)
        if whole is None or any(box[1] - whole.size < whole.base < box[3] + whole.size and box[0] - 6 * whole.size < whole.right and whole.left < box[2] + 6 * whole.size for box, _ in found.failed):
            continue
        line, members = found.line(whole, slashes)
        written.append((min(place[member] for member in members if member in place), line))
        gone |= members
    if not written:
        return lines, numbers, found.failed
    out, kept_numbers = [], []
    for number, line in enumerate(lines):
        for at, glyph in written:
            if at == number:
                out.append([(glyph.index, glyph.text, glyph)])
                kept_numbers.append(numbers[number])
        kept = [entry for entry in line if entry[0] not in gone]
        if len(kept) == len(line) or any(glyph is not None and not glyph.text.isspace() for _, _, glyph in kept):
            out.append(kept)
            kept_numbers.append(numbers[number])
    return out, kept_numbers, found.failed
