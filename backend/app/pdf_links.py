"""PDF 쪽에 선으로 그린 도식(상자·화살표)의 연결. 모델을 쓰지 않는다.

Office에서 PDF로 저장하면 연결 정보는 사라지고 상자의 윤곽, 선, 화살촉이 따로 남는다. 화살촉이 붙은 선의 두 끝이 글이 든 상자
가장자리에 닿을 때만 잇는다. 좌표는 글이 놓인 방향으로 돌린 쪽 좌표(pt)다.
"""
from __future__ import annotations

import math

from app.format_readers.shape_links import LETTERS_NEAR, Box, Link, Node, Point, connect

INCH = 72.0
SAME = 2.0            # 겹쳐 그린 윤곽(그러데이션 띠·그림자)으로 보는 어긋남
HEAD = (2.0, 20.0)    # 화살촉 크기
HEAD_GAP = 3.0        # 선 끝과 화살촉 사이
MIN_LINE = 8.0
MAX_BOXES = 400       # 도면처럼 도형이 많은 쪽은 읽지 않는다


def _bounds(points: list[Point]) -> Box:
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return min(xs), min(ys), max(xs), max(ys)


def _boxes(outlines: list[tuple[Box, bool]], page: Box) -> list[Box]:
    """글이 든 상자 후보. 윤곽을 그린 것을 먼저 두고, 그 안에 겹쳐 칠한 띠는 뺀다."""
    limit = 0.6 * (page[2] - page[0]) * (page[3] - page[1])
    kept: list[Box] = []
    for box, _ in sorted(set(outlines), key=lambda item: (not item[1], -(item[0][2] - item[0][0]) * (item[0][3] - item[0][1]))):
        if (box[2] - box[0]) * (box[3] - box[1]) > limit:
            continue
        if not any(sum(abs(a - b) <= SAME for a, b in zip(box, other)) >= 3
                   and all(gap >= -SAME for gap in (box[0] - other[0], box[1] - other[1], other[2] - box[2], other[3] - box[3])) for other in kept):
            kept.append(box)
    return kept


def _nodes(boxes: list[Box], lines) -> list[Node]:
    """상자마다 안의 글, 상자 밖의 글은 붙어 있는 조각마다."""
    ordered = sorted(boxes, key=lambda box: (box[2] - box[0]) * (box[3] - box[1]))
    inside: dict[int, list[str]] = {}
    loose: list[Node] = []
    for line in lines:
        owner, text, area, right = None, "", None, 0.0

        def close(owner=None, text="", area=None) -> None:
            if text.strip() and owner is not None:
                inside.setdefault(owner, []).append(text.strip())
            elif text.strip():
                loose.append(Node(area, text.strip(), plain=True))

        for _, char, glyph in line:
            if glyph is None or char.isspace():
                text += " "
                continue
            x, y = glyph.middle
            at = next((number for number, box in enumerate(ordered) if box[0] <= x <= box[2] and box[1] <= y <= box[3]), None)
            if area is not None and (at != owner or (at is None and glyph.left - right > 1.2 * glyph.size)):
                close(owner, text, area)
                text, area = "", None
            box = (glyph.left, glyph.top, glyph.right, glyph.base)
            area = box if area is None else (min(area[0], box[0]), min(area[1], box[1]), max(area[2], box[2]), max(area[3], box[3]))
            owner, right, text = at, glyph.right, text + char
        close(owner, text, area)
    return [Node(box, " ".join(inside[number])) for number, box in enumerate(ordered) if number in inside] + loose


def _tip(end: Point, before: Point, heads: list[list[Point]]) -> Point | None:
    """선 끝에 붙은 화살촉의 뾰족한 끝. 없으면 None."""
    for head in heads:
        left, top, right, bottom = _bounds(head)
        if left - HEAD_GAP <= end[0] <= right + HEAD_GAP and top - HEAD_GAP <= end[1] <= bottom + HEAD_GAP:
            return max(head, key=lambda point: math.hypot(point[0] - before[0], point[1] - before[1]))
    return None


def page_links(shown) -> list[str]:
    """shown: pdf_page.read_page가 읽은 쪽."""
    if shown.drawing is None:
        return []
    rulings, lines = shown.drawing
    if not rulings.strokes or len(rulings.outlines) < 2:
        return []
    heads = [points for points in rulings.heads if all(HEAD[0] <= size <= HEAD[1] for size in (
        _bounds(points)[2] - _bounds(points)[0], _bounds(points)[3] - _bounds(points)[1]))]
    links = []
    for points in rulings.strokes if heads else ():
        if sum(math.dist(a, b) for a, b in zip(points, points[1:])) < MIN_LINE:
            continue
        start, end = _tip(points[0], points[1], heads), _tip(points[-1], points[-2], heads)
        if start or end:
            links.append(Link([start or points[0], *points[1:-1], end or points[-1]], (start is not None, end is not None)))
    boxes = _boxes(rulings.outlines, shown.page_box) if links else []
    return connect(_nodes(boxes, lines), links, INCH, text_ends=False, label_near=LETTERS_NEAR) if 2 <= len(boxes) <= MAX_BOXES else []
