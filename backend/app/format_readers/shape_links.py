"""도형과 연결선으로 그린 도식의 연결을 글로: 'A → B', 선 위의 글이 있으면 'A →(예) B', 화살촉이 없으면 'A – B'.

Office 파일에는 연결선이 붙은 도형의 번호가 적혀 있다(stCxn·endCxn). 붙이지 않고 그린 화살표와 블록 화살표는 끝점이 도형 가장자리에
닿을 만큼 가까울 때만 잇는다. 모델을 쓰지 않으며, 어느 도형인지 정할 수 없는 선은 적지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from app.format_readers.drawing_text import paragraph_text
from app.format_readers.ooxml import q

Point = tuple[float, float]
Box = tuple[float, float, float, float]  # 왼쪽, 위, 오른쪽, 아래

EMU = 914_400.0       # 1인치
LINKS_LABEL = "[도형 연결]"
NEAR = 0.15           # 연결선 끝과 도형 가장자리(인치)
NEAR_BLOCK = 0.35     # 블록 화살표는 도형과 사이를 두고 놓는다
LABEL_NEAR = 0.25     # 선과 선 위의 글상자
LETTERS_NEAR = 0.35   # 글상자 테두리가 남지 않아 글자부터 재는 PDF(글상자 안쪽 여백만큼 멀다)
LABEL_GAP = 0.05      # 두 선에 이보다 비슷하게 가까운 글은 어느 선의 것인지 정하지 않는다
LABEL_CHARS = 24
NAME_CHARS = 60
_BLOCK_ARROWS = {"rightArrow": (0, 1), "notchedRightArrow": (0, 1), "stripedRightArrow": (0, 1), "leftArrow": (1, 0), "leftRightArrow": (1, 1),
                 "downArrow": (0, 1), "upArrow": (1, 0), "upDownArrow": (1, 1)}
_UPRIGHT = {"downArrow", "upArrow", "upDownArrow"}
_LINES = {"line", "straightConnector1"}


@dataclass
class Node:
    box: Box | None
    text: str
    plain: bool = False  # 테두리도 배경도 없는 글상자: 도형의 이름이나 선 위의 글일 수 있다


@dataclass
class Link:
    path: list[Point]
    arrows: tuple[bool, bool]             # 시작·끝의 화살촉
    ends: tuple[Node | None, Node | None] = (None, None)  # 파일에 적힌 도형
    text: str = ""
    near: float = NEAR
    label: float | None = None            # 선 위의 글로 볼 거리(인치). 없으면 connect의 label_near


# ---------------------------------------------------------------- 잇기

def _outside(point: Point, box: Box) -> float:
    dx, dy = max(box[0] - point[0], 0, point[0] - box[2]), max(box[1] - point[1], 0, point[1] - box[3])
    return math.hypot(dx, dy)


def _edge(point: Point, box: Box) -> float:
    """상자 가장자리까지의 거리(안쪽이면 가장 가까운 변)."""
    away = _outside(point, box)
    return away or min(point[0] - box[0], box[2] - point[0], point[1] - box[1], box[3] - point[1])


def _area(box: Box) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _at_end(point: Point, other: Point, nodes: list[Node], limit: float) -> Node | None:
    """선 끝이 닿은 도형: 테두리가 가장 가까운 것, 비슷하면 작은 것. 배경·구획처럼 선 전체를 담은 상자는 뺀다."""
    near = [node for node in nodes if node.box and _edge(point, node.box) <= limit
            and not (_outside(point, node.box) == 0 and _outside(other, node.box) == 0)]
    return min(near, key=lambda node: (node.plain, round(_edge(point, node.box) / limit * 4), _area(node.box)), default=None)


def _to_path(box: Box, path: list[Point]) -> float:
    """글상자와 선 사이의 거리(선을 잘게 나눈 점으로 잰다)."""
    best = math.inf
    for (ax, ay), (bx, by) in zip(path, path[1:]):
        steps = 24
        best = min(best, *(_outside((ax + (bx - ax) * i / steps, ay + (by - ay) * i / steps), box) for i in range(steps + 1)))
    return best


def _named(nodes: list[Node], inch: float) -> set[int]:
    """글 없는 도형(그림·아이콘·빈 상자)에 위에 얹거나 바로 아래 둔 글상자, 큰 상자 맨 위의 제목 띠를 이름으로 준다. 이름으로 쓴 것들을 돌려준다."""
    used: set[int] = set()
    for node in nodes:
        if node.text or not node.box:
            continue
        left, top, right, bottom = node.box
        found = []
        for other in nodes:
            if not other.text or not other.box or id(other) in used or _area(other.box) >= _area(node.box) * 1.5:
                continue
            x, y = (other.box[0] + other.box[2]) / 2, (other.box[1] + other.box[3]) / 2
            if left <= x <= right and top <= y <= bottom:
                found.append((0.0, other))
            elif other.plain and left <= x <= right and -0.05 * inch <= other.box[1] - bottom <= 0.2 * inch:
                found.append((1.0, other))
        inside = [other for rank, other in found if not rank]
        if len(inside) > 1:
            inside = [other for other in inside if abs(other.box[1] - top) <= 0.1 * inch and other.box[2] - other.box[0] >= 0.8 * (right - left)]
        if len(inside) == 1 or (not inside and len(found) == 1):  # 글이 여럿이면 하나의 이름이 아니다
            other = inside[0] if inside else found[0][1]
            node.text = other.text
            used.add(id(other))
    return used


def _clip(text: str) -> str:
    text = " ".join(text.split()).replace(" / ", "/")
    return text if len(text) <= NAME_CHARS else text[:NAME_CHARS].rstrip() + "…"


def connect(nodes: list[Node], links: list[Link], inch: float, *, text_ends: bool = True, label_near: float = LABEL_NEAR) -> list[str]:
    """이을 수 있는 연결만 'A → B' 꼴로. 위에서 아래, 왼쪽에서 오른쪽 순서. text_ends: 테두리 없는 글상자도 선의 끝이 될 수 있는지."""
    names = _named(nodes, inch)
    boxes = [node for node in nodes if id(node) not in names and (not node.plain or (node.text and text_ends))]
    joined: list[tuple[Link, Node, Node]] = []
    for link in links:
        ends = [link.ends[at] or (_at_end(link.path[-at], link.path[at - 1], boxes, link.near * inch) if link.path else None) for at in (0, 1)]
        drawn = not all(link.ends)
        if None in ends or ends[0] is ends[1] or not ends[0].text or not ends[1].text or (drawn and not any(link.arrows)):
            continue
        joined.append((link, *ends))
    ends_used = {id(node) for _, *ends in joined for node in ends}
    labels: dict[int, str] = {}
    for node in nodes:
        if not node.plain or not node.box or id(node) in names or id(node) in ends_used or not 0 < len(node.text) <= LABEL_CHARS:
            continue
        gaps = sorted((_to_path(node.box, link.path), at) for at, (link, _, _) in enumerate(joined) if link.path)
        if gaps and gaps[0][0] <= (joined[gaps[0][1]][0].label or label_near) * inch and (len(gaps) == 1 or gaps[1][0] - gaps[0][0] >= LABEL_GAP * inch):
            labels[gaps[0][1]] = " ".join(filter(None, (labels.get(gaps[0][1]), node.text)))
    rows = []
    for at, (link, start, end) in enumerate(joined):
        if link.arrows == (True, False):
            start, end = end, start
        mark = "↔" if all(link.arrows) else "→" if any(link.arrows) else "–"
        label = _clip(link.text or labels.get(at, ""))
        place = (start.box[1], start.box[0]) if start.box else (math.inf, math.inf)
        rows.append((place, f"{_clip(start.text)} {mark}{f'({label})' if label else ''} {_clip(end.text)}"))
    return list(dict.fromkeys(text for _, text in sorted(rows, key=lambda row: row[0])))


# ---------------------------------------------------------------- DrawingML 도형

def _local(el) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


def _child(el, *names: str):
    for name in names:
        el = next((child for child in el if _local(child) == name), None) if el is not None else None
    return el


def _numbers(el, *names: str) -> tuple[float, ...] | None:
    try:
        return tuple(float(el.get(name)) for name in names) if el is not None else None
    except (TypeError, ValueError):
        return None


def _frame(shape) -> tuple[Box, float, bool, bool] | None:
    """(놓인 자리, 회전 각도, 좌우 뒤집기, 상하 뒤집기)."""
    holder = _child(shape, "spPr")
    xfrm = _child(holder if holder is not None else shape, "xfrm")
    off, ext = (_numbers(_child(xfrm, "off"), "x", "y"), _numbers(_child(xfrm, "ext"), "cx", "cy")) if xfrm is not None else (None, None)
    if off is None or ext is None:
        return None
    turn = (_numbers(xfrm, "rot") or (0.0,))[0] / 60_000
    return (off[0], off[1], off[0] + ext[0], off[1] + ext[1]), turn, xfrm.get("flipH") in ("1", "true"), xfrm.get("flipV") in ("1", "true")


def _drawn(shape) -> bool:
    """테두리나 배경이 보이는 도형인가."""
    props = _child(shape, "spPr")
    kinds = {_local(child) for child in props} if props is not None else set()
    line = _child(props, "ln") if props is not None else None
    if kinds & {"solidFill", "gradFill", "pattFill", "blipFill"} or (line is not None and _child(line, "noFill") is None and len(line)):
        return True
    return _child(shape, "style") is not None and not ("noFill" in kinds and line is not None)


def _text(shape) -> str:
    body = _child(shape, "txBody")
    if body is not None:
        return " ".join(" ".join(paragraph_text(p).split()) for p in body.findall(q("a", "p"))).strip()
    content = _child(shape, "txbx", "txbxContent")
    parts = {q("w", "t"): None, q("w", "tab"): " ", q("w", "br"): " ", q("w", "p"): " "}
    return " ".join("".join(parts[el.tag] or el.text or "" for el in content.iter() if el.tag in parts).split()) if content is not None else ""


def _route(kind: str, props, frame) -> list[Point]:
    """연결선이 지나는 점. 꺾인 연결선은 가운데(또는 조절값)에서 꺾인다."""
    if kind.endswith("Connector2"):
        points = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0)]
    elif kind.endswith("Connector3") and not kind.startswith("straight"):
        guide = _child(props, "prstGeom", "avLst", "gd")
        value = (guide.get("fmla") or "").rsplit(" ", 1)[-1] if guide is not None else ""
        at = int(value) / 100_000 if value.lstrip("-").isdigit() else 0.5
        points = [(0.0, 0.0), (at, 0.0), (at, 1.0), (1.0, 1.0)]
    else:
        points = [(0.0, 0.0), (1.0, 1.0)]
    return [_placed(point, frame) for point in points]


def _placed(point: Point, frame) -> Point:
    (left, top, right, bottom), turn, flip_h, flip_v = frame
    x, y = (point[0] - 0.5) * (right - left) * (-1 if flip_h else 1), (point[1] - 0.5) * (bottom - top) * (-1 if flip_v else 1)
    cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    return (left + right) / 2 + x * cos - y * sin, (top + bottom) / 2 + x * sin + y * cos


def _around(frame) -> Box:
    corners = [_placed(point, frame) for point in ((0, 0), (1, 0), (0, 1), (1, 1))]
    return min(x for x, _ in corners), min(y for _, y in corners), max(x for x, _ in corners), max(y for _, y in corners)


class _Drawing:
    def __init__(self):
        self.nodes: list[Node] = []
        self.links: list[Link] = []
        self.known: dict[str, Node] = {}
        self.glued: list[tuple[Link, str | None, str | None]] = []

    def walk(self, parent, move=lambda point: point) -> None:
        for el in parent:
            name = _local(el)
            if name == "AlternateContent":
                choice = _child(el, "Choice")
                if choice is not None:
                    self.walk(choice, move)
            elif name in ("grpSp", "wgp"):
                self.walk(el, self._inside(el, move))
            elif name in ("sp", "cxnSp", "wsp", "pic", "graphicFrame"):
                self.shape(el, name, move)
            elif name in ("wpc", "graphic", "graphicData", "inline", "anchor"):
                self.walk(el, move)

    @staticmethod
    def _inside(group, move):
        xfrm = _child(group, "grpSpPr", "xfrm")
        values = [_numbers(_child(xfrm, tag), *names) for tag, names in (("off", ("x", "y")), ("ext", ("cx", "cy")), ("chOff", ("x", "y")), ("chExt", ("cx", "cy")))
                  ] if xfrm is not None else [None]
        if None in values:
            return move
        off, ext, inner, size = values
        wide, high = (ext[0] / size[0] if size[0] else 1.0), (ext[1] / size[1] if size[1] else 1.0)
        return lambda point: move((off[0] + (point[0] - inner[0]) * wide, off[1] + (point[1] - inner[1]) * high))

    def shape(self, el, name: str, move) -> None:
        info = next((found for child in el if (found := child if _local(child) == "cNvPr" else _child(child, "cNvPr")) is not None), None)
        if info is not None and info.get("hidden") in ("1", "true"):
            return
        key, props = info.get("id") if info is not None else None, _child(el, "spPr")
        frame = _frame(el)
        kind = (shape.get("prst") or "") if (shape := _child(props, "prstGeom") if props is not None else None) is not None else ""
        joint = _child(el, "cNvCnPr") if name == "wsp" else _child(el, "nvCxnSpPr", "cNvCxnSpPr")
        if name == "cxnSp" or joint is not None or kind in _LINES:
            line = _child(props, "ln") if props is not None else None
            heads = tuple((head := _child(line, tag) if line is not None else None) is not None and head.get("type", "none") != "none"
                          for tag in ("headEnd", "tailEnd"))
            link = Link([move(point) for point in _route(kind, props, frame)] if frame else [], heads)
            ends = [_child(joint, tag) if joint is not None else None for tag in ("stCxn", "endCxn")]
            self.links.append(link)
            self.glued.append((link, *(end.get("id") if end is not None else None for end in ends)))
            return
        text = _text(el)
        if kind in _BLOCK_ARROWS and frame:
            back, ahead = _BLOCK_ARROWS[kind]
            route = [(0.5, 0.0), (0.5, 1.0)] if kind in _UPRIGHT else [(0.0, 0.5), (1.0, 0.5)]
            self.links.append(Link([move(_placed(point, frame)) for point in route], (bool(back), bool(ahead)), text=text, near=NEAR_BLOCK))
            return
        corners = _around(frame) if frame else None
        box = (*move(corners[:2]), *move(corners[2:])) if corners else None
        plain = name in ("sp", "wsp") and not _drawn(el)
        node = Node(box, text, plain)
        self.nodes.append(node)
        if key:
            self.known.setdefault(key, node)

    def lines(self) -> list[str]:
        for link, start, end in self.glued:
            link.ends = (self.known.get(start or ""), self.known.get(end or ""))
        return connect(self.nodes, self.links, EMU)


def shape_links(parents) -> list[str]:
    """한 화면(슬라이드의 spTree, 시트의 앵커들, Word의 그리기 하나)에 놓인 도형의 연결."""
    drawing = _Drawing()
    for parent in parents:
        drawing.walk(parent)
    return drawing.lines() if drawing.links else []
