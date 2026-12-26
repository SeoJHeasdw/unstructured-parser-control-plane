"""머리글 아래에만 선이 있는 Word 표: 열의 왼쪽 끝이 쪽 내내 같고, 첫 열의 항목과 같은 높이에서 다른 칸의 글이 시작한다.

칸마다 줄 수가 달라 줄 간격으로는 행이 나뉘지 않는다. 행 사이가 크게 벌어져 토막마다 따로 보면 표로 보이지 않으므로, 열 자리가 맞는 줄을 끝까지 모아 한 번에 읽는다.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

ITEM = re.compile(r"(?:\(?\d{1,2}[.)]|[a-zA-Z가-하][.)]|[•·▪○\-–])\s*\S")
SAME = 2.5          # 같은 열로 보는 왼쪽 끝의 어긋남(pt)
LEVEL = 0.8         # 같은 행에서 시작했다고 보는 높이 차(글자 크기의 배수)
TIGHT = 1.2         # 한 줄 간격(글자 크기의 배수). 줄이 몇 개 없는 열은 항목 사이의 간격만 있어 줄 간격을 알 수 없다
APART = 1.35        # 한 덩어리 안의 줄 간격보다 이만큼 벌어지면 새 덩어리다


@dataclass
class Block:
    """한 열에서 이어진 줄들."""
    column: int
    lines: list[tuple[int, list]]       # (줄 번호, 낱말들)
    base: float


def lanes(lines, middle: int) -> list[float]:
    """middle번째 줄 둘레에서 여러 줄이 함께 쓰는 왼쪽 끝들."""
    near = lines[max(0, middle - 12):middle + 13]
    starts = sorted(chunk[0].left for line in near for chunk in line.chunks())
    groups: list[list[float]] = []
    for value in starts:
        if groups and value - groups[-1][0] <= SAME:
            groups[-1].append(value)
        else:
            groups.append([value])
    size = max(line.size for line in near)
    found: list[float] = []
    for group in groups:
        if len(group) >= (3 if len(near) > 15 else 2) and (not found or group[0] - found[-1] > 4.0 * size):       # 덜 떨어진 것은 들여 쓴 글이다
            found.append(group[0])
    return found


def fits(line, starts: list[float]) -> bool:
    """줄의 묶음마다 한 열 안에서 시작해 다음 열 앞에서 끝나는지."""
    for chunk in line.chunks():
        column = sum(1 for start in starts if start - SAME <= chunk[0].left) - 1
        if column < 0 or chunk[0].left - starts[column] > 3.0 * line.size and column == len(starts) - 1 or column + 1 < len(starts) and chunk[-1].right > starts[column + 1] - 1:
            return False
    return True


def region(lines, middle: int, starts: list[float]) -> tuple[int, int]:
    """middle번째 줄에서 위아래로 열 자리가 맞는 줄이 이어지는 구간. 본문 한 단은 첫 열 너비를 넘어 끝난다."""
    first, last = middle, middle + 1
    while first > 0 and fits(lines[first - 1], starts) and lines[first].top - lines[first - 1].base < 6 * lines[first].size:
        first -= 1
    while last < len(lines) and fits(lines[last], starts) and lines[last].top - lines[last - 1].base < 6 * lines[last].size:
        last += 1
    while first < middle and len(lines[first].chunks()) == 1:                                                       # 위에 놓인 표 제목
        first += 1
    while last - 1 > middle and len(lines[last - 1].chunks()) == 1 and lines[last - 1].top - lines[last - 2].base > 3 * lines[last - 1].size:     # 아래에 놓인 쪽 번호
        last -= 1
    head = lines[first - 1].chunks() if first else []
    if len(head) == len(starts) and lines[first].top - lines[first - 1].base < 3 * lines[first].size \
            and all(start - SAME <= chunk[0].left and (following is None or chunk[-1].right < following) for chunk, start, following in zip(head, starts, [*starts[1:], None])):
        first -= 1                                                                                                  # 열 가운데에 맞춘 머리글
    return first, last


def blocks(lines, starts: list[float]) -> list[Block]:
    columns: list[list[tuple[int, list]]] = [[] for _ in starts]
    for number, line in enumerate(lines):
        held: dict[int, list] = {}
        for word in line.words:
            held.setdefault(max(sum(1 for start in starts if start - SAME <= word.left) - 1, 0), []).append(word)
        for column, words in held.items():
            columns[column].append((number, words))
    out = []
    for column, members in enumerate(columns):
        gaps = sorted(lines[b[0]].base - lines[a[0]].base for a, b in zip(members, members[1:]))
        pitch = min(gaps[len(gaps) // 5], TIGHT * lines[0].size) if gaps else 0.0
        before = None
        for number, words in members:
            text = " ".join(word.text for word in words)
            if before is None or lines[number].base - lines[before].base > APART * pitch or ITEM.match(text):
                out.append(Block(column, [], lines[number].base))
            out[-1].lines.append((number, words))
            before = number
    return out


def rows(lines, starts: list[float]) -> list[list[list[tuple[int, list]]]] | None:
    """첫 열의 덩어리마다 한 행. 다른 열의 덩어리가 거의 모두 어느 행의 높이에서 시작할 때만."""
    found = blocks(lines, starts)
    heads = sorted((block for block in found if block.column == 0), key=lambda block: block.base)
    others = [block for block in found if block.column]
    if len(heads) < 3 or len(others) < len(heads):
        return None
    size = lines[0].size
    out: list[list[list[tuple[int, list]]]] = [[list(head.lines), *([] for _ in starts[1:])] for head in heads]
    level = within = 0          # 행의 첫 줄에서 시작한 덩어리, 첫 열 글의 높이 안에서 시작한 덩어리(여러 항목을 한 칸에 쓴 행)
    for block in others:
        at = max((k for k, head in enumerate(heads) if head.base <= block.base + LEVEL * size), default=None)
        if at is None:
            return None
        starts_level = abs(heads[at].base - block.base) <= LEVEL * size
        level += starts_level
        within += not starts_level and block.base < lines[heads[at].lines[-1][0]].base
        out[at][block.column] += block.lines
    shared = sum(1 for row in out if sum(1 for cell in row if cell) > 1)
    if level < 0.7 * len(others) or level + within < 0.85 * len(others) or shared < 0.4 * len(out) or any(sum(1 for row in out if row[column]) < 2 for column in range(len(starts))):
        return None
    return out


def spaced(lines, found: list[list[list[tuple[int, list]]]]) -> bool:
    """행과 행 사이가 행 안의 줄 간격보다 눈에 띄게 벌어져 있는지. 칸마다 같은 줄에 글이 다 있는 행은 여러 행이 붙어 있는 것일 수 있어 아니다."""
    within, between = 0.0, float("inf")
    before = None
    for row in found:
        held = [[number for number, _ in cell] for cell in row if cell]
        used = sorted({number for cell in held for number in cell})
        if len(used) > 1 and len(held) > 1 and all(cell == held[0] for cell in held):
            return False
        if before is not None and not ITEM.match(" ".join(word.text for word in row[0][0][1])):
            between = min(between, lines[used[0]].base - lines[before].base)
        within = max([within, *(lines[b].base - lines[a].base for cell in held for a, b in zip(cell, cell[1:]))])
        before = used[-1]
    return within > 0 and between >= 1.4 * within
