"""PDF 쪽에 선으로 그린 도식(상자·화살표)의 연결. 모델을 쓰지 않는다.

Office에서 PDF로 저장하면 연결 정보는 사라지고 상자의 윤곽, 선, 화살촉이 따로 남는다. 화살촉이 붙은 선의 두 끝이 글이 든 상자
가장자리에 닿을 때만 잇는다. 좌표는 글이 놓인 방향으로 돌린 쪽 좌표(pt)다.
"""
from __future__ import annotations

import math

from app.format_readers.shape_links import LETTERS_NEAR, Box, Link, Node, Point, _edge, connect
from app.pdf_glyphs import scripts
from app.pdf_sketch import arrows

INCH = 72.0
SAME = 2.0            # 겹쳐 그린 윤곽(그러데이션 띠·그림자)으로 보는 어긋남
HEAD = (2.0, 20.0)    # 화살촉 크기
HEAD_GAP = 3.0        # 선 끝과 화살촉 사이
MIN_LINE = 8.0
JOINED = 6.0          # 얇은 사각형으로 그린 화살표의 몸통이 상자에 닿았다고 보는 거리
BESIDE = 7.0          # 그런 화살표와 그 위의 글('예'·'아니요') 사이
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
    cutting: set[int | None] = set()        # 낱말 가운데를 지나는 상자: 글을 담은 상자가 아니라 배경 그림의 조각이다
    loose: list[Node] = []
    for line in lines:
        owner, text, area, right = None, "", None, 0.0

        def close(owner=None, text="", area=None) -> None:
            if text.strip() and owner is not None:
                inside.setdefault(owner, []).append(text.strip())
            elif text.strip():
                loose.append(Node(area, text.strip(), plain=True))

        raised = scripts([glyph for _, _, glyph in line if glyph is not None])
        for index, char, glyph in line:
            char = raised.get(index, char)
            if glyph is None or char.isspace():
                text += " "
                continue
            x, y = glyph.middle
            at = next((number for number, box in enumerate(ordered) if box[0] <= x <= box[2] and box[1] <= y <= box[3]), None)
            if area is not None and at != owner and text[-1:].strip() and -0.5 * glyph.size < glyph.left - right < 0.12 * glyph.size and char.isalnum() and text[-1].isalnum():
                cutting |= {at, owner}
            if area is not None and (at != owner or (at is None and glyph.left - right > 1.2 * glyph.size)):
                close(owner, text, area)
                text, area = "", None
            box = (glyph.left, glyph.top, glyph.right, glyph.base)
            area = box if area is None else (min(area[0], box[0]), min(area[1], box[1]), max(area[2], box[2]), max(area[3], box[3]))
            owner, right, text = at, glyph.right, text + char
        close(owner, text, area)
    spelled = {number for number, parts in inside.items() if len(parts) > 2 and sum(len(part) == 1 for part in parts) > 0.5 * len(parts)}       # 글자마다 줄을 바꾼 세로글
    texts = {number: ("" if number in spelled else " ").join(parts) for number, parts in inside.items()}
    torn = {number for number, text in texts.items() if len(text.split()) > 4 and sum(len(word) == 1 for word in text.split()) > 0.6 * len(text.split())}       # 상자 밖의 세로글이 한 글자씩 걸친 것
    return [Node(box, texts[number]) for number, box in enumerate(ordered) if number in texts and number not in cutting | torn] + loose


def _tip(end: Point, before: Point, heads: list[list[Point]]) -> Point | None:
    """선 끝에 붙은 화살촉의 뾰족한 끝. 없으면 None."""
    for head in heads:
        left, top, right, bottom = _bounds(head)
        if left - HEAD_GAP <= end[0] <= right + HEAD_GAP and top - HEAD_GAP <= end[1] <= bottom + HEAD_GAP:
            return max(head, key=lambda point: math.hypot(point[0] - before[0], point[1] - before[1]))
    return None


Segment = tuple[Point, Point]


def _touch(point: Point, segment: Segment) -> bool:
    """점이 가로·세로 선분에 닿는지."""
    (ax, ay), (bx, by) = segment
    return min(ax, bx) - HEAD_GAP <= point[0] <= max(ax, bx) + HEAD_GAP and min(ay, by) - HEAD_GAP <= point[1] <= max(ay, by) + HEAD_GAP


def _edge_of(segment: Segment, boxes: list[Box]) -> bool:
    """상자의 변을 이루는 선인지."""
    (ax, ay), (bx, by) = segment
    return any((ay == by and min(abs(ay - top), abs(ay - bottom)) <= SAME or ax == bx and min(abs(ax - left), abs(ax - right)) <= SAME)
               and left - SAME <= ax and bx <= right + SAME and top - SAME <= ay and by <= bottom + SAME for left, top, right, bottom in boxes)


def _rings(rulings) -> list[Box]:
    """점선처럼 토막으로 그려 닫힌 도형으로 남지 않은 네모: 여러 상자를 묶은 테두리다."""
    out = []
    for at, top in enumerate(rulings.across):
        for bottom in rulings.across[at + 1:]:
            if bottom.at - top.at > 8 and abs(top.start - bottom.start) <= HEAD_GAP and abs(top.end - bottom.end) <= HEAD_GAP and all(
                    any(abs(line.at - side) <= HEAD_GAP and abs(line.start - top.at) <= HEAD_GAP and abs(line.end - bottom.at) <= HEAD_GAP for line in rulings.down) for side in (top.start, top.end)):
                out.append((top.start, top.at, top.end, bottom.at))
    return out


def _leaves(boxes: list[Box]) -> list[Box]:
    """다른 상자를 담지 않은 상자들."""
    return [box for box in boxes if not any(other is not box and box[0] <= other[0] and other[2] <= box[2] and box[1] <= other[1] and other[3] <= box[3] for other in boxes)]


def _within(box: Box, leaves: list[Box]) -> bool:
    """상자 하나 안에 다 들었는지. 채운 상자 뒤에 가려 화면에 보이지 않는 화살표다."""
    return any(left - 1 <= box[0] and box[2] <= right + 1 and top - 1 <= box[1] and box[3] <= bottom + 1 for left, top, right, bottom in leaves)


def _level(segment: Segment, head: list[Point]) -> bool:
    """화살촉의 가운데가 선의 연장에 있는지. 표의 선 가까이에 그린 체크 표시는 아니다."""
    (ax, ay), (bx, by) = segment
    left, top, right, bottom = _bounds(head)
    return abs((top + bottom) / 2 - ay) <= 1.0 if ay == by else abs((left + right) / 2 - ax) <= 1.0


def _traced(rulings, boxes: list[Box], tables: list[Box], heads: list[list[Point]], done: list[Point]) -> list[Link]:
    """얇게 채운 사각형으로 그린 화살표: 화살촉에서 몸통을 거슬러 올라가 처음 닿는 상자까지의 길. 몸통이 다른 화살표나 갈래에 이어지면 그것을 따라간다.
    닿는 상자가 둘 이상이면 어디서 온 것인지 정할 수 없어 적지 않는다."""
    if len(rulings.across) + len(rulings.down) > MAX_BOXES:
        return []
    closed, leaves = [*boxes, *_rings(rulings)], _leaves(boxes)
    segments = [segment for segment in [*(((line.start, line.at), (line.end, line.at)) for line in rulings.across),
                                        *(((line.at, line.start), (line.at, line.end)) for line in rulings.down)] 
                if not _edge_of(segment, closed) and not _within((*segment[0], *segment[1]), leaves) and not any(left - 1 <= segment[0][0] and segment[1][0] <= right + 1 and top - 1 <= segment[0][1] and segment[1][1] <= bottom + 1
                                                            for left, top, right, bottom in tables)]
    if not segments:
        return []
    tipped: dict[int, list[tuple[int, Point, Point]]] = {}      # 선분 → (화살촉이 붙은 끝, 그 끝, 뾰족한 끝)
    for at, segment in enumerate(segments):
        for end in (0, 1):
            tip = _tip(segment[end], segment[1 - end], [head for head in heads if _level(segment, head)])
            if tip is not None and math.dist(*segment) >= MIN_LINE:
                tipped.setdefault(at, []).append((end, segment[end], tip))
    links = []
    for first, ends in tipped.items():
        for end, _, tip in ends:
            if any(math.dist(tip, other) <= HEAD_GAP for other in done) or all(_edge(tip, box) > JOINED for box in boxes):
                continue
            found: dict[int, list[Point]] = {}
            waiting, seen = [(first, end, [tip])], {first}
            while waiting:
                at, entered, path = waiting.pop()
                segment = segments[at]
                heading = {k for k, _, _ in tipped.get(at, ())}
                for k in (0, 1):
                    if k == entered or k in heading:
                        continue
                    gap, holder = min((_edge(segment[k], box), n) for n, box in enumerate(closed))
                    if gap <= JOINED:
                        found.setdefault(holder, [*path, segment[k]])
                if found and at == first:
                    break
                for other, body in enumerate(segments):
                    if other in seen:
                        continue
                    into = next(((k, point) for k, _, point in tipped.get(other, ()) if _touch(point, segment)), None)     # 다른 화살표가 이 선에 와 닿는다
                    joint = into or next(((None, point) for point in body if _touch(point, segment)), None) or next(((None, point) for point in segment if _touch(point, body)), None)
                    if joint is not None:
                        seen.add(other)
                        waiting.append((other, joint[0], [*path, joint[1]]))
            if len(found) == 1 and next(iter(found)) < len(boxes):      # 묶은 테두리에서 나온 화살표는 어느 상자의 것인지 정하지 않는다
                links.append(Link(next(iter(found.values()))[::-1], (False, True), near=(JOINED + 1.0) / INCH, label=BESIDE / INCH))
    return links


def _read(shown) -> tuple[list[str], list[Link]]:
    """(읽은 연결, 그 근거가 된 화살표)."""
    if shown.drawing is None:
        return [], []
    rulings, lines = shown.drawing
    if len(rulings.outlines) < 2:
        return [], []
    heads = [points for points in rulings.heads if all(HEAD[0] <= size <= HEAD[1] for size in (
        _bounds(points)[2] - _bounds(points)[0], _bounds(points)[3] - _bounds(points)[1]))]
    if not heads:
        return [], []
    links = []
    for points in rulings.strokes:
        if sum(math.dist(a, b) for a, b in zip(points, points[1:])) < MIN_LINE:
            continue
        start, end = _tip(points[0], points[1], heads), _tip(points[-1], points[-2], heads)
        if start or end:
            links.append(Link([start or points[0], *points[1:-1], end or points[-1]], (start is not None, end is not None)))
    boxes = _boxes(rulings.outlines, shown.page_box)
    if not 2 <= len(boxes) <= MAX_BOXES:
        return [], []
    links += _traced(rulings, boxes, [table.box for table in shown.tables], heads, [point for link in links for point in (link.path[0], link.path[-1])])
    return (connect(_nodes(boxes, lines), links, INCH, text_ends=False, label_near=LETTERS_NEAR) if links else []), links


def page_links(shown) -> list[str]:
    """shown: pdf_page.read_page가 읽은 쪽."""
    return _read(shown)[0]


def all_linked(shown) -> bool:
    """쪽에 그린 화살표를 모두 어느 상자에서 어느 상자로 가는지 읽었는지."""
    found, links = _read(shown)
    if len(found) < 2:
        return False
    passed = [point for link in links for point in link.path]
    leaves = _leaves(_boxes(shown.drawing[0].outlines, shown.page_box))
    return len(found) == len(links) and all(
        any(left - HEAD_GAP <= x <= right + HEAD_GAP and top - HEAD_GAP <= y <= bottom + HEAD_GAP for x, y in passed) for left, top, right, bottom in arrows(shown.drawing[0]) if not _within((left, top, right, bottom), leaves))
