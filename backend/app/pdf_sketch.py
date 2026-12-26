"""PDF 쪽에 선으로 그린 도식·그래프의 자리. 상자·축·화살표 옆의 짧은 글은 줄과 열이 맞아 보여도 표가 아니다.

표는 가로·세로 선으로만 그린다. 비스듬한 선(마름모·꺾은선·화살표)이 이어진 그림 안에 글이 놓였거나, 글 사이에 화살표가 지나면 도식으로 본다.
"""
from __future__ import annotations

from app.pdf_rulings import Box, Line, Rulings

REACH = 4.0         # 이만큼 가까운 선과 도형은 한 그림이다
SHAFT = 12.0        # 화살표 몸통의 최소 길이
MAX_PIECES = 3000   # 지도·도면처럼 선이 많은 쪽은 비스듬한 선만 모은다


def _bounds(points) -> Box:
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return min(xs), min(ys), max(xs), max(ys)


def arrows(rulings: Rulings) -> list[Box]:
    """몸통이 붙은 화살촉들."""
    ends = [point for line in rulings.across if line.end - line.start >= SHAFT for point in ((line.start, line.at), (line.end, line.at))]
    ends += [point for line in rulings.down if line.end - line.start >= SHAFT for point in ((line.at, line.start), (line.at, line.end))]
    ends += [point for stroke in rulings.strokes for point in (stroke[0], stroke[-1]) if abs(stroke[0][0] - stroke[-1][0]) + abs(stroke[0][1] - stroke[-1][1]) >= SHAFT]
    out = []
    for head in rulings.heads:
        left, top, right, bottom = _bounds(head)
        if len(set(head)) <= 4 and min(right - left, bottom - top) >= 2 and any(left - 2 <= x <= right + 2 and top - 2 <= y <= bottom + 2 for x, y in ends):
            out.append((left, top, right, bottom))
    return out


def _flat(line: Line, across: bool) -> Box:
    return (line.start, line.at, line.end, line.at) if across else (line.at, line.start, line.at, line.end)


class Sketches:
    def __init__(self, rulings: Rulings):
        self.arrows = arrows(rulings) if rulings.heads else []
        self.areas = self._joined(rulings) if len(rulings.slants) > 1 else []

    @staticmethod
    def _joined(rulings: Rulings) -> list[Box]:
        """비스듬한 선이 둘 이상 든, 서로 이어진 선·도형의 묶음."""
        pieces = [(box, 1) for box in dict.fromkeys(rulings.slants)]
        plain = [*(_flat(line, True) for line in rulings.across), *(_flat(line, False) for line in rulings.down), *(box for box, _ in rulings.outlines)]
        if len(pieces) + len(plain) <= MAX_PIECES:
            pieces += [(box, 0) for box in plain]
        groups: list[list] = []             # 왼쪽, 위, 오른쪽, 아래, 비스듬한 선의 수
        for (left, top, right, bottom), slant in sorted(pieces, key=lambda piece: piece[0][1]):
            merged = [left, top, right, bottom, slant]
            while meet := [group for group in groups if group[0] - REACH <= merged[2] and merged[0] - REACH <= group[2] and group[1] - REACH <= merged[3] and merged[1] - REACH <= group[3]]:
                for group in meet:
                    groups.remove(group)
                    merged = [min(merged[0], group[0]), min(merged[1], group[1]), max(merged[2], group[2]), max(merged[3], group[3]), merged[4] + group[4]]
            groups.append(merged)
        return [tuple(group[:4]) for group in groups if group[4] > 1]

    def hold(self, box: Box, edges: list[float]) -> bool:
        """box에 놓인 글이 도식 안의 글인지. edges: 표로 볼 때의 열 경계(그림이 한 열에만 있으면 칸에 그림을 넣은 표다)."""
        left, top, right, bottom = box
        size = max((right - left) * (bottom - top), 1.0)
        if any(max(0.0, min(right, area[2]) - max(left, area[0])) * max(0.0, min(bottom, area[3]) - max(top, area[1])) >= 0.6 * size for area in self.areas):
            return True
        inside = [(arrow[0] + arrow[2]) / 2 for arrow in self.arrows if left - 6 <= arrow[0] and arrow[2] <= right + 6 and top - 6 <= arrow[1] and arrow[3] <= bottom + 6]
        return len(inside) > 1 and (not edges or len({sum(x > edge for edge in edges) for x in inside}) > 1)
