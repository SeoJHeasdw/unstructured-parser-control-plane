"""PDF 쪽에 그린 선(괘선)으로 표의 칸을 찾는다(모델 없음).

프로그램마다 괘선을 다르게 그린다: 획을 준 선, 칸마다 그린 사각형, 얇게 채운 사각형, 점선을 이루는 작은 점. 모두 가로·세로 선으로 펴고,
서로 닿는 선 묶음마다 격자를 만든 뒤 사이에 선이 없는 이웃 칸을 이어 병합 칸으로 읽는다.
좌표는 글이 놓인 방향으로 돌린 쪽 좌표다(오른쪽·아래로 커진다). 칸 모양이 직사각형으로 떨어지지 않으면 표로 보지 않는다.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field

THIN = 3.0          # 채운 사각형을 선으로 보는 폭(pt)
TOUCH = 3.0         # 선과 선이 닿았다고 보는 거리
SNAP_X = 5.0        # 이보다 좁은 열·낮은 행에는 글자가 들어가지 않는다(겹선·어긋난 선을 한 줄로 본다)
SNAP_Y = 4.0
SHORT = 6.0         # 이보다 짧은 선은 괘선이 아니다
WALL = 0.5          # 칸 옆면의 이 비율 이상에 선이 있으면 막힌 면
MAX_PAIRS = 4_000_000  # 도면처럼 선이 많은 쪽은 격자를 만들지 않는다
Box = tuple[float, float, float, float]  # 왼쪽, 위, 오른쪽, 아래


@dataclass(slots=True)
class Line:
    at: float       # 가로선이면 y, 세로선이면 x
    start: float
    end: float


@dataclass(slots=True)
class Region:
    """병합까지 푼 칸 하나."""
    row: int
    column: int
    rows: int
    columns: int


@dataclass
class Grid:
    xs: list[float]
    ys: list[float]
    regions: list[Region]
    owner: list[list[int]] = field(default_factory=list)  # [행][열] → regions 번호
    leaking: set[int] = field(default_factory=set)        # 바깥 테두리가 뚫린 칸(표라면 비어 있어야 한다)
    arms: dict[int, int] = field(default_factory=dict)    # ㄱ자 칸에서 떼어 낸 띠 → 이름이 놓인 칸
    reach: dict[int, tuple[float, float]] = field(default_factory=dict)  # 그려진 선이 없는 격자: 열마다 글이 놓인 폭(열 → 왼쪽, 오른쪽)
    padding: float = 8.0                                  # 칸 안쪽 여백
    holding: list[Box] = field(default_factory=list)      # 테두리가 바깥 선에 붙은 표가 든 칸들

    @property
    def box(self) -> Box:
        return self.xs[0], self.ys[0], self.xs[-1], self.ys[-1]

    def region_box(self, region: Region) -> Box:
        return (self.xs[region.column], self.ys[region.row], self.xs[region.column + region.columns], self.ys[region.row + region.rows])

    def text_box(self, region: Region) -> Box:
        """줄바꿈을 볼 때의 칸 상자. 선이 없으면 열 경계는 어림값이라 글이 놓인 폭을 쓴다."""
        left, top, right, bottom = self.region_box(region)
        return self.reach.get(region.column, (left, right))[0], top, self.reach.get(region.column + region.columns - 1, (left, right))[1], bottom

    def region_at(self, x: float, y: float) -> int | None:
        if not (self.xs[0] <= x <= self.xs[-1] and self.ys[0] <= y <= self.ys[-1]):
            return None
        column = min(bisect_right(self.xs, x) - 1, len(self.xs) - 2)
        row = min(bisect_right(self.ys, y) - 1, len(self.ys) - 2)
        return self.arms.get(self.owner[row][column], self.owner[row][column])


# ---------------------------------------------------------------- 선 모으기

def _matrix(raw_object):
    import pypdfium2.raw as raw
    matrix = raw.FS_MATRIX()
    if not raw.FPDFPageObj_GetMatrix(raw_object, matrix):
        return 1.0, 0.0, 0.0, 1.0, 0.0, 0.0
    return matrix.a, matrix.b, matrix.c, matrix.d, matrix.e, matrix.f


def _chain(obj):
    """도형 좌표 → 쪽 좌표. 양식 개체(Form XObject) 안이면 그 개체들의 변환도 곱한다."""
    steps = []
    while obj is not None:
        steps.append(_matrix(obj.raw))
        obj = obj.container

    def apply(x: float, y: float) -> tuple[float, float]:
        for a, b, c, d, e, f in steps:
            x, y = a * x + c * y + e, b * x + d * y + f
        return x, y
    return apply


def _visible(obj, getter) -> bool:
    import ctypes
    r, g, b, a = (ctypes.c_uint(0) for _ in range(4))
    return not getter(obj.raw, ctypes.byref(r), ctypes.byref(g), ctypes.byref(b), ctypes.byref(a)) or a.value > 0


def _tinted(obj) -> bool:
    """흰색으로 보이지 않는 색으로 칠했는지."""
    import ctypes
    import pypdfium2.raw as raw
    r, g, b, a = (ctypes.c_uint(0) for _ in range(4))
    return bool(raw.FPDFPageObj_GetFillColor(obj.raw, ctypes.byref(r), ctypes.byref(g), ctypes.byref(b), ctypes.byref(a))) and a.value > 40 and min(r.value, g.value, b.value) < 235


def _subpaths(obj, place) -> tuple[list[list[tuple[float, float]]], list[list[tuple[float, float]]]]:
    """(곧은 선으로만 된 부분 경로, 곡선이 섞인 부분 경로)의 꼭짓점. 닫힌 경로는 첫 점을 다시 붙인다."""
    import ctypes
    import pypdfium2.raw as raw
    straight: list[list[tuple[float, float]]] = []
    curves: list[list[tuple[float, float]]] = []
    points: list[tuple[float, float]] = []
    curved = False
    x, y = ctypes.c_float(), ctypes.c_float()
    for index in range(raw.FPDFPath_CountSegments(obj.raw)):
        segment = raw.FPDFPath_GetPathSegment(obj.raw, index)
        kind = raw.FPDFPathSegment_GetType(segment)
        if kind == raw.FPDF_SEGMENT_MOVETO:
            if len(points) > 1:
                (curves if curved else straight).append(points)
            points, curved = [], False
        elif kind == raw.FPDF_SEGMENT_BEZIERTO:
            curved = True
        raw.FPDFPathSegment_GetPoint(segment, x, y)
        points.append(place(x.value, y.value))
        if raw.FPDFPathSegment_GetClose(segment) and points:
            points.append(points[0])
    if len(points) > 1:
        (curves if curved else straight).append(points)
    return straight, curves


def _bounds(points) -> Box:
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return min(xs), min(ys), max(xs), max(ys)


@dataclass
class Rulings:
    across: list[Line]                 # 가로 괘선
    down: list[Line]                   # 세로 괘선
    boxes: list[Box]                   # 글이 들어갈 만한 크기의 도형(둥근 상자 포함). 칸 안에 도형이 여럿이면 표가 아니라 그림이다
    shades: tuple[list[Line], list[Line]]  # 배경을 칠한 사각형의 (가로, 세로) 가장자리: 괘선 격자 안에서 칸을 나누는 근거로만 쓴다
    outlines: list[tuple[Box, bool]] = field(default_factory=list)       # 글이 들어갈 만한 닫힌 도형과 테두리를 그렸는지
    strokes: list[list[tuple[float, float]]] = field(default_factory=list)  # 끝이 열린 선(연결선 후보)의 꼭짓점
    heads: list[list[tuple[float, float]]] = field(default_factory=list)    # 작은 채운 다각형과 꺾쇠(화살촉 후보)
    dots: list[Box] = field(default_factory=list)                           # 짧은 가로획을 쌓아 그린 점(한글 프로그램의 가운뎃점)
    fills: list[Box] = field(default_factory=list)                          # 흰색이 아닌 색으로 칠한 사각형
    slants: list[Box] = field(default_factory=list)                         # 도형의 변과 선 가운데 비스듬한 것의 상자

    @property
    def shaded(self) -> set[Box]:
        """테두리 없이 칠만 한 상자."""
        drawn = {tuple(round(value) for value in box) for box, stroked in self.outlines if stroked}
        return {box for box, stroked in self.outlines if not stroked and tuple(round(value) for value in box) not in drawn}


def collect(page, turn) -> Rulings:
    """쪽의 괘선. turn: 쪽 좌표 → 글이 놓인 방향의 좌표."""
    import ctypes
    import pypdfium2.raw as raw
    across: list[Line] = []
    down: list[Line] = []
    shades: tuple[list[Line], list[Line]] = ([], [])
    boxes: list[Box] = []
    outlines: list[tuple[Box, bool]] = []
    strokes: list[list[tuple[float, float]]] = []
    heads: list[list[tuple[float, float]]] = []
    slants: list[Box] = []
    fills: list[Box] = []
    stacks: list[list[float]] = []       # 잇달아 그린 짧은 가로획 묶음: 왼쪽, 위, 오른쪽, 아래, 획 수

    def stack(points) -> None:
        (ax, ay), (bx, by) = points
        left, right = min(ax, bx), max(ax, bx)
        last = stacks[-1] if stacks else None
        if last and last[1] - 0.3 <= ay <= last[3] + 0.3 and left <= last[2] and right >= last[0]:
            last[:] = [min(last[0], left), min(last[1], ay), max(last[2], right), max(last[3], ay), last[4] + 1]
        else:
            stacks.append([left, ay, right, ay, 1])

    def thin(box: Box) -> None:
        left, top, right, bottom = box
        width, height = right - left, bottom - top
        if height <= THIN and (width > height or width <= THIN):
            across.append(Line((top + bottom) / 2, left, right))
        if width <= THIN and (height > width or height <= THIN):
            down.append(Line((left + right) / 2, top, bottom))

    def edges(points) -> None:
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            wide, high = abs(ax - bx), abs(ay - by)     # 점선은 0.5pt보다 짧은 토막마다 따로 그리기도 한다
            if high <= 0.5 and wide > high:
                across.append(Line((ay + by) / 2, min(ax, bx), max(ax, bx)))
            elif wide <= 0.5 and high > wide:
                down.append(Line((ax + bx) / 2, min(ay, by), max(ay, by)))

    fill, stroke = ctypes.c_int(), ctypes.c_int()
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_IMAGE], max_depth=8):
        chain = _chain(obj)
        place = lambda x, y, chain=chain: turn(*chain(x, y))  # noqa: E731
        if obj.type == raw.FPDF_PAGEOBJ_IMAGE:  # 1픽셀 그림으로 그린 선(인쇄 드라이버)
            box = _bounds([place(0, 0), place(1, 0), place(0, 1), place(1, 1)])
            if min(box[2] - box[0], box[3] - box[1]) <= THIN:
                thin(box)
            continue
        if not raw.FPDFPath_GetDrawMode(obj.raw, fill, stroke):
            continue
        filled = fill.value != raw.FPDF_FILLMODE_NONE and _visible(obj, raw.FPDFPageObj_GetFillColor)
        stroked = bool(stroke.value) and _visible(obj, raw.FPDFPageObj_GetStrokeColor)
        if not filled and not stroked:
            continue
        shapes, curves = _subpaths(obj, place)
        for points in shapes + curves:
            box = _bounds(points)
            slants += [_bounds(pair) for pair in zip(points, points[1:]) if min(abs(pair[0][0] - pair[1][0]), abs(pair[0][1] - pair[1][1])) > 3]
            open_line = stroked and not filled and max(abs(points[0][0] - points[-1][0]), abs(points[0][1] - points[-1][1])) > 0.5
            if box[2] - box[0] > 25 and box[3] - box[1] > 12 and len(points) > 3:
                boxes.append(box)
                if not open_line:
                    outlines.append((box, stroked))
            if open_line:
                strokes.append(points)
                if len(points) == 2 and abs(points[0][1] - points[1][1]) <= 0.02 and 0.3 <= abs(points[0][0] - points[1][0]) <= THIN:
                    stack(points)
            if max(box[2] - box[0], box[3] - box[1]) <= 20 and (len(points) == 3 if open_line else 3 <= len(set(points)) <= 5):
                heads.append(points)
        if stroked:
            for points in shapes:
                edges(points)
        if filled:
            painted = [_bounds(points) for points in shapes]
            if _tinted(obj):
                fills += [box for box in painted if min(box[2] - box[0], box[3] - box[1]) > THIN]
            for box in painted:
                if min(box[2] - box[0], box[3] - box[1]) <= THIN:
                    thin(box)
                else:
                    left, top, right, bottom = box
                    shades[0].extend((Line(top, left, right), Line(bottom, left, right)))
                    shades[1].extend((Line(left, top, bottom), Line(right, top, bottom)))
            for outer, inner in zip(painted, painted[1:]):  # 바깥·안쪽 사각형 사이만 채워 그린 테두리
                if all(0 <= gap <= THIN for gap in (inner[0] - outer[0], inner[1] - outer[1], outer[2] - inner[2], outer[3] - inner[3])):
                    left, top, right, bottom = outer
                    edges([(left, top), (right, top), (right, bottom), (left, bottom), (left, top)])
    dots = [(left, top, right, bottom) for left, top, right, bottom, count in stacks if count >= 6 and 0.5 <= bottom - top <= THIN]
    paper = _bounds([turn(*point) for point in (page.get_mediabox()[:2], page.get_mediabox()[2:])])
    slants = [box for box in slants if box[0] >= paper[0] - 1 and box[1] >= paper[1] - 1 and box[2] <= paper[2] + 1 and box[3] <= paper[3] + 1]      # 쪽 밖까지 그린 것은 배경 무늬다
    return Rulings(_joined(across), _joined(down), boxes, shades, outlines, strokes, heads, dots, fills, slants)


def _joined(lines: list[Line]) -> list[Line]:
    """같은 줄에 놓인 토막(칸마다 그린 선·점선)을 이어 긴 선으로 만든다."""
    out: list[Line] = []
    group: list[Line] = []

    def close() -> None:
        group.sort(key=lambda line: line.start)
        current = None
        for line in group:
            if current is not None and line.start <= current.end + TOUCH:
                current.end = max(current.end, line.end)
                continue
            if current is not None:
                out.append(current)
            current = Line(line.at, line.start, line.end)
        if current is not None:
            out.append(current)

    for line in sorted(lines, key=lambda item: item.at):
        if group and line.at - group[0].at > 1.0:
            close()
            group = []
        group.append(line)
    close()
    return [line for line in out if line.end - line.start >= SHORT]


# ---------------------------------------------------------------- 격자

def _find(parent: list[int], i: int) -> int:
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def drawing(grid: Grid, boxes: list[Box], shaded: set[Box] = frozenset()) -> bool:
    """칸 하나에 따로 그린 도형이 둘 이상 들어 있으면 표가 아니라 상자를 배치한 그림이다.
    테두리 없이 위아래로 맞붙은 상자(shaded)는 글줄마다 칠한 배경이라 하나로 센다."""
    inside: dict[int, set[tuple[int, ...]]] = {}
    background: dict[int, list[Box]] = {}
    for left, top, right, bottom in boxes:
        number = grid.region_at((left + right) / 2, (top + bottom) / 2)
        if number is None or grid.regions[number].columns == len(grid.xs) - 1:
            continue
        x0, y0, x1, y1 = grid.region_box(grid.regions[number])
        if left > x0 + TOUCH and top > y0 + TOUCH and right < x1 - TOUCH and bottom < y1 - TOUCH:
            if (left, top, right, bottom) in shaded:
                background.setdefault(number, []).append((left, top, right, bottom))
            else:
                inside.setdefault(number, set()).add((round(left), round(top), round(right), round(bottom)))
    for number, found in background.items():
        reached: Box | None = None
        for box in sorted(found, key=lambda box: box[1]):
            if reached is None or abs(box[0] - reached[0]) > 1 or abs(box[2] - reached[2]) > 1 or box[1] > reached[3] + 1:
                inside.setdefault(number, set()).add(tuple(round(value) for value in box))
            reached = box
    return any(len(found) > 1 for found in inside.values())


def plotted(grid: Grid, slants: list[Box]) -> bool:
    """칸의 절반 이상에 비스듬한 선이 그려져 있으면 그래프를 붙여 놓은 그림이다. 칸 모서리를 잇는 빗금(빈칸 표시)은 세지 않는다."""
    held = set()
    for left, top, right, bottom in slants:
        number = grid.region_at((left + right) / 2, (top + bottom) / 2)
        if number is not None:
            x0, y0, x1, y1 = grid.region_box(grid.regions[number])
            inside = left > x0 - 1 and top > y0 - 1 and right < x1 + 1 and bottom < y1 + 1
            if inside and min((right - left) / (x1 - x0), (bottom - top) / (y1 - y0)) < 0.85 and right - left > 0.2 * (x1 - x0):
                held.add(number)
    return len(held) > 1 and len(held) >= 0.5 * len(grid.regions)


def _marks(values: list[float], tolerance: float) -> list[float]:
    """가까운 자리를 하나로 모은 눈금(모은 자리의 가운데)."""
    groups: list[list[float]] = []
    for value in sorted(values):
        if groups and value - groups[-1][0] <= tolerance:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [(group[0] + group[-1]) / 2 for group in groups]


def _covered(lines: list[Line], start: float, end: float) -> float:
    """[start, end] 가운데 선이 덮은 비율."""
    spans = sorted((max(line.start, start), min(line.end, end)) for line in lines if line.end > start and line.start < end)
    total, reached = 0.0, start
    for a, b in spans:
        a = max(a, reached)
        if b > a:
            total += b - a
            reached = b
    return total / max(end - start, 1e-6)


def _elbow(cells: set[tuple[int, int]], whole: Region, xs: list[float], ys: list[float]) -> list[Region]:
    """오른쪽 아래가 빠진 ㄱ자 칸(합계 이름이 내역 열·행 위까지 이어진 머리글)을 이름이 놓인 칸과 얇은 띠로 나눈다. 다른 모양이면 빈 목록."""
    top, left = whole.row, whole.column
    tall = next(k for k in range(whole.columns + 1) if k == whole.columns or (top + whole.rows - 1, left + k) not in cells)    # 아래까지 내려온 열 수
    wide = next(k for k in range(whole.rows + 1) if k == whole.rows or (top + k, left + whole.columns - 1) not in cells)      # 오른쪽 끝까지 간 행 수
    if not tall or not wide or len(cells) != whole.rows * tall + wide * (whole.columns - tall) \
            or any((i, j) not in cells for i in range(top, top + whole.rows) for j in range(left, left + whole.columns) if i < top + wide or j < left + tall):
        return []
    if ys[top + wide] - ys[top] <= xs[left + tall] - xs[left]:
        return [Region(top, left, whole.rows, tall), Region(top, left + tall, wide, whole.columns - tall)]
    return [Region(top, left, wide, whole.columns), Region(top + wide, left, whole.rows - wide, tall)]


def _grid(across: list[Line], down: list[Line], shades: tuple[list[Line], list[Line]]) -> Grid | None:
    xs = _marks([line.at for line in down], SNAP_X)
    ys = _marks([line.at for line in across], SNAP_Y)
    # 옆이 열린 표: 가로선이 바깥 세로선보다 길게 나가면 그 끝을 표의 가장자리로 본다.
    for marks, ends, tolerance in ((xs, across, SNAP_X), (ys, down, SNAP_Y)):
        if not ends:
            continue
        low, high = min(line.start for line in ends), max(line.end for line in ends)
        walls_of, height = (down, sum(ys[-1:]) - sum(ys[:1])) if marks is xs else (across, 0.0)

        def reach(edge: float) -> float:
            """옆이 열린 표 안에 든 표의 옆선은 바깥 표의 가장자리가 아니다: 표 높이의 일부에만 있는 선이면 가로선의 끝을 더 가까이서도 가장자리로 본다."""
            return TOUCH if height and sum(line.end - line.start for line in walls_of if abs(line.at - edge) <= 1) < 0.9 * height else tolerance
        if not marks or low < marks[0] - reach(marks[0]):
            marks.insert(0, low)
        if high > marks[-1] + reach(marks[-1]):
            marks.append(high)
    rows, columns = len(ys) - 1, len(xs) - 1
    if rows < 1 or columns < 1 or rows * columns > 20_000:
        return None

    def walls(lines: list[Line], painted: list[Line], marks: list[float], spans: list[float], tolerance: float) -> list[list[bool]]:
        near: list[list[Line]] = [[] for _ in marks]
        for group, reach in ((lines, tolerance), (painted, 1.5)):
            for line in group:
                best = min(range(len(marks)), key=lambda i: abs(marks[i] - line.at))
                if abs(marks[best] - line.at) <= reach:
                    near[best].append(line)
        return [[_covered(near[k], a, b) >= WALL for a, b in zip(spans, spans[1:])] for k in range(len(marks))]

    def within(lines: list[Line], marks: list[float], spans: list[float]) -> list[Line]:
        return [line for line in lines if marks[0] - 2 <= line.at <= marks[-1] + 2 and line.end > spans[0] and line.start < spans[-1]]

    upright = walls(down, within(shades[1], xs, ys), xs, ys, SNAP_X)   # [세로 눈금][행]
    level = walls(across, within(shades[0], ys, xs), ys, xs, SNAP_Y)   # [가로 눈금][열]
    parent = list(range(rows * columns))
    for i in range(rows):
        for j in range(columns):
            if j + 1 < columns and not upright[j + 1][i]:
                parent[_find(parent, i * columns + j + 1)] = _find(parent, i * columns + j)
            if i + 1 < rows and not level[i + 1][j]:
                parent[_find(parent, (i + 1) * columns + j)] = _find(parent, i * columns + j)
    members: dict[int, list[tuple[int, int]]] = {}
    for i in range(rows):
        for j in range(columns):
            members.setdefault(_find(parent, i * columns + j), []).append((i, j))
    holding: list[Box] = []
    for cells in sorted(members.values(), key=len, reverse=True):
        top, left, bottom, right = min(i for i, _ in cells), min(j for _, j in cells), max(i for i, _ in cells), max(j for _, j in cells)
        whole = Region(top, left, bottom - top + 1, right - left + 1)
        inside = {_find(parent, i * columns + j) for i in range(top, bottom + 1) for j in range(left, right + 1)}
        if whole.rows * whole.columns == len(cells) or whole.columns == columns and whole.rows == rows or _elbow(set(cells), whole, xs, ys) \
                or sum(len(members[number]) for number in inside) != whole.rows * whole.columns:
            continue
        framed = all(top < i < bottom and left < j < right for number in inside if members[number] is not cells for i, j in members[number])   # 칸 안에 띄워 그린 글상자
        if len(inside) < 5 and not framed:
            continue
        for number in inside:                   # 칸 안의 표: 테두리가 바깥 선에 붙어 그 칸이 ㄷ자로 남았다
            if members[number] is not cells:
                cells += members.pop(number)
                parent[number] = _find(parent, cells[0][0] * columns + cells[0][1])
        if len(inside) >= 5:
            holding.append((xs[left], ys[top], xs[right + 1], ys[bottom + 1]))
    regions: list[Region] = []
    arms: dict[int, int] = {}
    owner = [[0] * columns for _ in range(rows)]
    for cells in members.values():
        top, left = min(i for i, _ in cells), min(j for _, j in cells)
        height, width = max(i for i, _ in cells) - top + 1, max(j for _, j in cells) - left + 1
        parts = [Region(top, left, height, width)]
        if height * width != len(cells):
            parts = _elbow(set(cells), parts[0], xs, ys)
            if not parts:
                return None  # 직사각형도 ㄱ자도 아닌 칸: 도형·차트의 선이다
            arms[len(regions) + 1] = len(regions)
        for part in parts:
            for i in range(part.row, part.row + part.rows):
                owner[i][part.column:part.column + part.columns] = [len(regions)] * part.columns
            regions.append(part)
    if arms and (rows < 3 or columns < 3 or len(arms) > 0.2 * len(members)):
        return None
    leaking: set[int] = set()
    drawn = [any(abs(line.at - marks[end]) <= tolerance and line.end - line.start > SHORT for line in lines)
             for lines, marks, tolerance in ((across, ys, SNAP_Y), (down, xs, SNAP_X)) for end in (0, -1)]
    for solid, closed, touching in zip(drawn, (level[0], level[-1], upright[0], upright[-1]),
                                       (owner[0], owner[-1], [row[0] for row in owner], [row[-1] for row in owner])):
        if solid and any(closed):  # 선이 없는 변(옆선 없는 표, 배경만 칠한 머리행, 쪽이 바뀌어 이어지는 표)은 그 변을 테두리로 본다
            leaking.update(number for wall, number in zip(closed, touching) if not wall)
    return Grid(xs, ys, regions, owner, leaking, arms, holding=holding)


def grids(rulings: Rulings) -> list[Grid]:
    """서로 닿는 선 묶음마다 만든 격자. 큰 것부터(표 안의 표는 바깥 표 뒤에 온다)."""
    across, down = rulings.across, rulings.down
    if not across or not down or len(across) * len(down) > MAX_PAIRS:
        return []
    parent = list(range(len(across) + len(down)))
    for i, h in enumerate(across):
        for j, v in enumerate(down, start=len(across)):
            if v.start - TOUCH <= h.at <= v.end + TOUCH and h.start - TOUCH <= v.at <= h.end + TOUCH:
                a, b = _find(parent, i), _find(parent, j)
                if a != b:
                    parent[b] = a
    groups: dict[int, tuple[list[Line], list[Line]]] = {}
    for i, line in enumerate(across):
        groups.setdefault(_find(parent, i), ([], []))[0].append(line)
    for j, line in enumerate(down, start=len(across)):
        groups.setdefault(_find(parent, j), ([], []))[1].append(line)
    found = [grid for h, v in groups.values() if h and v and len(h) + len(v) >= 3 and (grid := _grid(h, v, rulings.shades)) is not None]
    held = [box for grid in found for box in grid.holding]
    for left, top, right, bottom in held:       # 표 안의 표가 또 표를 담고 있으면 이어서 본다
        h = [line for line in across if left - TOUCH <= line.start and line.end <= right + TOUCH and top + 1 < line.at < bottom - 1]
        v = [line for line in down if top - TOUCH <= line.start and line.end <= bottom + TOUCH and line.end - line.start < 0.98 * (bottom - top) and left + 1 < line.at < right + TOUCH]
        if len(h) > 1 and len(v) > 1 and (inner := _grid(h, v, rulings.shades)) is not None:
            found.append(inner)
            held += [box for box in inner.holding if box[2] - box[0] < right - left - TOUCH or box[3] - box[1] < bottom - top - TOUCH]
    return sorted(found, key=lambda grid: -(grid.xs[-1] - grid.xs[0]) * (grid.ys[-1] - grid.ys[0]))


def bands(rulings: Rulings) -> list[tuple[float, float, list[float]]]:
    """세로선 없이 가로선만 나란한 표(논문·성적서의 세 줄 표) 후보: (왼쪽, 오른쪽, 가로선 자리들).
    왼쪽·오른쪽 끝이 같은 가로선 세 줄 이상이 세로선과 닿지 않고 이어질 때만 고른다. 폭이 같은 머리행 배경의 가장자리도 가로선으로 본다."""
    free = [line for line in rulings.across if line.end - line.start >= 60
            and not any(v.start - TOUCH <= line.at <= v.end + TOUCH and line.start - TOUCH <= v.at <= line.end + TOUCH for v in rulings.down)]
    groups: list[list[Line]] = []
    for line in sorted(free, key=lambda item: item.at):
        for group in groups:
            if abs(group[0].start - line.start) <= 4 and abs(group[0].end - line.end) <= 4:
                group.append(line)
                break
        else:
            groups.append([line])
    out = []
    for group in groups:
        edges = [line.at for line in rulings.shades[0] if abs(group[0].start - line.start) <= 4 and abs(group[0].end - line.end) <= 4]
        ys = _marks([line.at for line in group] + edges, SNAP_Y) if len(group) > 1 else []
        if len(ys) >= 3:
            out.append((min(line.start for line in group), max(line.end for line in group), ys))
    return out
