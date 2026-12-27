"""결과의 표 칸을 화면에서 찾아 자리로 확인한다. 선이 없는 표와, 선으로 나눈 칸이 결과와 다르게 나뉜 표에 쓴다.

파서가 정한 행과 열을 묻지 않는다. 칸의 글이 그려진 자리를 찾아 한 행의 칸들이 같은 높이에 있고 왼쪽부터 열 순서대로 놓였는지,
같은 열의 다른 칸과 자리가 맞는지, 찾지 못한 칸의 자리에 다른 글이 그려져 있는지 본다. 두 칸이 한 칸으로 합쳐진 것은 선이 없으면 가릴 수 없다.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

Box = tuple[float, float, float, float]
MAX_PLACES = 80              # 같은 글이 이보다 많이 나오면 그 글로는 자리를 정하지 않는다
SHORT = 24                   # 이보다 긴 칸은 다른 값이라고 하지 않는다
_SIGNS = str.maketrans("", "", "-.,")


@dataclass
class Place:
    box: Box
    words: tuple[int, ...]


@dataclass
class Placed:
    """결과의 표 행 하나를 화면에서 찾은 것: 열 → 자리. 열마다의 판정은 state에 있다."""
    line: int
    columns: list[str]
    at: dict[int, Place] = field(default_factory=dict)
    repeated: set[int] = field(default_factory=set)             # 위나 아래 행과 글이 같은 열. 세로로 병합한 칸일 수 있어 높이를 정하는 데 쓰지 않는다
    ruled: bool = False                                         # 화면에 선으로 나눈 표 안의 행. 병합한 칸인지를 선으로 알 수 있어 자리만으로 짐작하지 않는다
    sole: bool = False                                          # 이만큼 맞는 자리가 화면에 하나뿐인지
    state: dict[int, str] = field(default_factory=dict)         # same · MESSAGES의 이름 · 그 밖은 확인하지 못한 까닭
    seen: dict[int, str] = field(default_factory=dict)          # 어긋난 칸의 자리에 그려진 글

    @property
    def filled(self) -> list[int]:
        return [column for column, text in enumerate(self.columns) if text]

    @property
    def core(self) -> list[Box]:
        """행의 높이를 정하는 칸들의 자리."""
        return [place.box for column, place in self.at.items() if column not in self.repeated] or [place.box for place in self.at.values()]

    @property
    def middle(self) -> float:
        middles = sorted((box[1] + box[3]) / 2 for box in self.core)
        return middles[len(middles) // 2]

    @property
    def box(self) -> Box:
        return joined(place.box for place in self.at.values())


def level(a: Box, b: Box) -> bool:
    """두 자리가 같은 높이에 있는지."""
    return min(a[3], b[3]) - max(a[1], b[1]) > 0.4 * min(a[3] - a[1], b[3] - b[1])


def aligned(a: Box, b: Box) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > 0


def joined(boxes) -> Box:
    lefts, tops, rights, bottoms = zip(*boxes)
    return min(lefts), min(tops), max(rights), max(bottoms)


def bare(name: str) -> str:
    """낱말이 나뉜 자리에 따라 달라지는 부호를 뺀 글."""
    return name.translate(_SIGNS)


class Page:
    """그려진 낱말과 그 자리."""

    def __init__(self, sheet):
        from app.witness.rows import key
        self.key = key
        self.words: list[tuple[str, Box]] = []
        self.texts: list[str] = []
        for word in sheet.inked_words:
            if name := bare(key(word.text)):
                self.words.append((name, word.box))
                self.texts.append(word.text)
        self.index: dict[str, list[int]] = defaultdict(list)
        for at, (name, _) in enumerate(self.words):
            self.index[name].append(at)
        self.longest = max(map(len, self.index), default=0)
        self.rows: dict[int, list[int]] = defaultdict(list)     # 높이 구간 → 낱말
        self.step = max(4.0, sorted(box[3] - box[1] for _, box in self.words)[len(self.words) // 2] if self.words else 4.0)
        for at, (_, box) in enumerate(self.words):
            for slot in range(int(box[1] / self.step), int(box[3] / self.step) + 1):
                self.rows[slot].append(at)
        self.found: dict[str, list[Place]] = {}

    def near(self, top: float, bottom: float) -> set[int]:
        return {at for slot in range(int(top / self.step), int(bottom / self.step) + 1) for at in self.rows.get(slot, ())}

    def places(self, text: str) -> list[Place]:
        """그 글이 그려진 자리. 여러 낱말이면 오른쪽이나 바로 아랫줄로 이어지는 것만 잇는다."""
        if text not in self.found:
            out, budget, name = [], [400], bare(text)
            for size in range(1, min(self.longest, len(name)) + 1):
                for start in self.index.get(name[:size], ()):
                    if (chain := self._chain(name[size:], [start], budget)) is not None and self.key("".join(self.texts[at] for at in chain)) == text:
                        out.append(Place(joined(self.words[at][1] for at in chain), tuple(chain)))
            self.found[text] = out
        return self.found[text]

    def _chain(self, rest: str, chain: list[int], budget: list[int]) -> list[int] | None:
        if not rest:
            return chain
        if budget[0] <= 0 or len(chain) > 60:
            return None
        budget[0] -= 1
        last = self.words[chain[-1]][1]
        whole = joined(self.words[at][1] for at in chain)
        height = last[3] - last[1]
        nexts = []
        for at in self.near(last[1], last[3] + 1.6 * height):
            name, box = self.words[at]
            if at in chain or not rest.startswith(name):
                continue
            if level(last, box) and -0.3 * height < box[0] - last[2] < 1.6 * height:
                nexts.append((0, box[0] - last[2], at))
            elif box[1] > last[1] + 0.5 * height and box[1] - last[3] < 1.2 * height and box[0] < whole[2] + height and box[2] > whole[0] - height:
                nexts.append((1, box[1] - last[1] + abs(box[0] - whole[0]) / 100, at))
        for _, _, at in sorted(nexts)[:4]:
            if (found := self._chain(rest[len(self.words[at][0]):], [*chain, at], budget)) is not None:
                return found
        return None

    def read(self, box: Box, skip: set[int]) -> tuple[str, list[int]]:
        """그 자리에 가운데가 든 낱말의 글(위에서 아래로, 왼쪽부터)과 낱말 번호."""
        held = [at for at in self.near(box[1], box[3]) if at not in skip and box[0] <= (self.words[at][1][0] + self.words[at][1][2]) / 2 <= box[2]
                and box[1] <= (self.words[at][1][1] + self.words[at][1][3]) / 2 <= box[3]]
        one = held and all(level(self.words[held[0]][1], self.words[at][1]) for at in held)
        held.sort(key=lambda at: (0 if one else round((self.words[at][1][1] + self.words[at][1][3]) / self.step), self.words[at][1][0]))
        return self.key("".join(self.texts[at] for at in held)), held


def locate(page: Page, table: list) -> list[Placed]:
    """결과의 표 하나(행의 목록)를 화면에서 찾는다."""
    out, taken = [], set()
    floor = 0.0
    for at, row in enumerate(table):
        placed = Placed(row.line, row.columns)
        beside = [table[k].columns for k in (at - 1, at + 1) if 0 <= k < len(table)]
        placed.repeated = {column for column in placed.filled if any(other[column:column + 1] == [row.columns[column]] for other in beside)}
        if len(placed.filled) - len(placed.repeated) < 2:
            placed.repeated = set()
        options = {column: spots for column in placed.filled if 0 < len(spots := page.places(row.columns[column])) <= MAX_PLACES}
        firm = {column: spots for column, spots in options.items() if column not in placed.repeated}
        best, best_rank, heights = None, None, defaultdict(list)
        for column in sorted(firm, key=lambda c: len(firm[c]))[:4]:
            for anchor in firm[column]:
                chosen = _gather(firm, column, anchor)
                middle = (anchor.box[1] + anchor.box[3]) / 2
                heights[len(chosen)].append(middle)
                fresh = not any(set(place.words) & taken for place in chosen.values())
                rank = (len(chosen), fresh, middle >= floor - 1, -abs(middle - floor))
                if best_rank is None or rank > best_rank:
                    best, best_rank = chosen, rank
        if best is not None and best_rank[1] and (len(best) >= 2 or len(placed.filled) == 1):      # 다른 행이 이미 쓴 자리면 이 행의 자리를 정하지 못한 것이다
            placed.at = best
            alike = [middle for count, middles in heights.items() if count >= 0.7 * len(best) for middle in middles]
            placed.sole = max(alike) - min(alike) < 0.5 * page.step and (len(best) > 2 or all(len(options[column]) == 1 for column in best)
                                                                                     or any(len(options[column]) == 1 and _numeric(row.columns[column]) for column in best))
            floor = placed.middle
            taken |= {word for place in best.values() for word in place.words}
        out.append(placed)
    return out


def _numeric(text: str) -> bool:
    return len(text) >= 3 and 2 * sum(map(str.isdigit, text)) >= len(text)


def _gather(options: dict[int, list[Place]], column: int, anchor: Place) -> dict[int, Place]:
    """기준 칸과 같은 높이에서 왼쪽부터 열 순서대로 놓인 가장 많은 칸."""
    beside = [(other, place) for other, spots in options.items() for place in spots if (place is anchor if other == column else level(place.box, anchor.box))]
    beside.sort(key=lambda item: (item[1].box[0], item[0]))
    best: list[tuple[int, int]] = []
    for at, (other, place) in enumerate(beside):
        length, before = max(((best[k][0], k) for k in range(at) if beside[k][0] < other and _precedes(beside[k][1], place)), default=(0, -1))
        best.append((length + 1, before))
    at = max(range(len(best)), key=lambda k: (best[k][0], beside[k][1] is anchor), default=-1)
    chosen = {}
    while at >= 0:
        chosen[beside[at][0]] = beside[at][1]
        at = best[at][1]
    return chosen


def _precedes(a: Place, b: Place) -> bool:
    return a.box[0] < b.box[0] and a.box[2] <= b.box[2] and not set(a.words) & set(b.words)


def judge(page: Page, rows: list[Placed], ruled: list[Box]) -> None:
    """찾은 자리로 칸마다 판정한다. ruled: 선으로 나눈 표들의 자리."""
    for row in rows:
        row.ruled = bool(row.at) and any(box[0] - 4 <= row.box[0] and row.box[2] <= box[2] + 4 and box[1] - 4 <= row.middle <= box[3] + 4 for box in ruled)
    for run in (rows, rows[::-1]):              # 자리를 찾지 못한 행은 옆 행과 같은 표에 있다
        for before, row in zip(run, run[1:]):
            row.ruled = row.ruled or not row.at and before.ruled
    bands: dict[int, list[tuple[int, Box]]] = defaultdict(list)
    for at, row in enumerate(rows):
        for column in row.filled:
            row.state[column] = "여러 행에 걸친 칸" if column in row.repeated else "행의 자리를 찾지 못함"
        if len(row.at) < 2:
            if len(row.filled) == 1 and row.at:
                row.state[row.filled[0]] = "same"
            continue
        used = {word for place in row.at.values() for word in place.words}
        core = joined(row.core)
        for column in sorted(row.repeated - set(row.at)):
            for place in page.places(row.columns[column]):
                if level(place.box, core) and not used & set(place.words) and all(_precedes(place, other) if column < beside else _precedes(other, place) for beside, other in row.at.items()):
                    row.at[column] = place
                    used |= set(place.words)
                    break
        for column, place in row.at.items():
            row.state[column] = "same"
            bands[column].append((at, place.box))
    shown_at: dict[tuple[int, int], tuple[str, list[int]]] = {}
    for at, row in enumerate(rows):
        if len(row.at) < 2:
            continue
        used = {word for place in row.at.values() for word in place.words}
        core = joined(row.core)
        for column in row.filled:
            if column in row.at:
                continue
            text = row.columns[column]
            if column in row.repeated:
                if _spans_rows(page, rows, at, column):
                    row.state[column] = "same"
                continue
            row.state[column] = "칸의 글을 찾지 못함"
            inside = any(bare(text) in bare(other) for index, other in enumerate(row.columns) if index != column)       # 옆 칸의 글에 든 같은 낱말일 수 있다
            if not inside and any(3 * sum(level(place.box, box) for box in row.core) >= 2 * len(row.core) and not used & set(place.words) for place in page.places(text)):
                row.state[column] = "order"
                continue
            others = [box for index, box in bands[column] if index != at]
            if len(others) < 2:
                continue
            left, right = _span(column, row, others)
            shown, held = page.read((left, core[1] - 0.1 * page.step, right, core[3] + 0.1 * page.step), used)
            if shown == text or sorted(shown) == sorted(text) and any("가" <= char <= "힣" for char in text):
                row.state[column] = "same"
                continue
            shown_at[at, column] = shown, held
            beside = bands.get(column + 1, ())
            if column + 1 < len(row.columns) and not row.columns[column + 1] and len(beside) >= 2 and shown and text.startswith(shown):
                right = _span(column + 1, row, [box for _, box in beside])
                rest, more = page.read((right[0], core[1] - 0.1 * page.step, right[1], core[3] + 0.1 * page.step), used | set(held))
                if min(len(bare(shown)), len(bare(rest))) >= 2 and page.key("".join(page.texts[word] for word in [*held, *more])) == text:
                    row.state[column], row.seen[column] = "joined", rest
                    continue
            if _another(page, text, shown, held, core):
                row.state[column], row.seen[column] = "value", shown
    for (at, column), (shown, _) in shown_at.items():       # 서로의 자리에 서로의 글이 있으면 수가 아니거나 긴 글이어도 바뀐 것이다
        text = rows[at].columns[column]
        if shown and shown != text and any(_part_of(there, text) and _part_of(shown, rows[other].columns[column]) and rows[other].columns[column] != text
                                           for (other, same), (there, _) in shown_at.items() if same == column and other != at):
            rows[at].state[column], rows[at].seen[column] = "value", shown
    _column_shift(page, rows, bands)
    _turned_rows(page, rows)
    _split_cells(page, rows, bands)
    _strayed(page, rows)
    _repeated_rows(page, rows)
    _row_order(page, rows)


def _part_of(shown: str, text: str) -> bool:
    """그 높이에서 읽은 글이 그 칸의 글인지. 여러 줄로 쓴 칸은 한 줄만 읽힌다."""
    return shown == text or len(shown) >= 8 and shown in text


def _spans_rows(page: Page, rows: list[Placed], at: int, column: int) -> bool:
    """세로로 병합한 칸: 그 글이 같은 글이 이어진 행들의 높이 안에 그려져 있는지."""
    text = rows[at].columns[column]
    first = last = at
    while first and rows[first - 1].columns[column:column + 1] == [text]:
        first -= 1
    while last + 1 < len(rows) and rows[last + 1].columns[column:column + 1] == [text]:
        last += 1
    boxes = [joined(row.core) for row in rows[first:last + 1] if len(row.at) >= 2]
    top, bottom = min(box[1] for box in boxes) - page.step, max(box[3] for box in boxes) + page.step
    left = min((place.box[0] for beside, place in rows[at].at.items() if beside > column), default=float("inf"))
    return any(top <= place.box[1] and place.box[3] <= bottom and place.box[0] < left for place in page.places(text))


def _another(page: Page, text: str, shown: str, held: list[int], anchor: Box) -> bool:
    """그 자리에 그려진 글이 결과의 칸과 다른 값인지. 여러 줄로 쓴 칸이나 일부만 모인 글은 다르다고 하지 않는다."""
    if not shown or shown in text or text in shown or max(len(text), len(shown)) > SHORT or anchor[3] - anchor[1] > 1.8 * page.step:
        return False
    if len(held) > 1 and sorted(bare(shown)) == sorted(bare(text)):
        return False
    if not any(map(str.isdigit, text)) or not any(map(str.isdigit, shown)):
        return False
    boxes = [page.words[at][1] for at in held]
    return all(level(box, anchor) for box in boxes) and joined(boxes)[3] - joined(boxes)[1] <= 1.8 * page.step


def _span(column: int, row: Placed, others: list[Box]) -> tuple[float, float]:
    """그 열의 왼쪽·오른쪽 끝. 같은 행의 옆 칸을 넘지 않는다."""
    left, right = min(box[0] for box in others), max(box[2] for box in others)
    for beside, place in row.at.items():
        if beside < column:
            left = max(left, place.box[2])
        elif beside > column:
            right = min(right, place.box[0])
    return left, right


def _column_shift(page: Page, rows: list[Placed], bands: dict[int, list[tuple[int, Box]]]) -> None:
    """칸의 글이 제 열의 다른 칸들과는 겹치지 않고, 이 행에서 비워 둔 옆 열의 칸들과 겹치는지."""
    reach = {column: (min(box[0] for _, box in held), max(box[2] for _, box in held)) for column, held in bands.items() if held}
    for at, row in enumerate(rows):
        for column, place in row.at.items():
            if row.state.get(column) != "same" or column in row.repeated:
                continue
            number = 2 * sum(map(str.isdigit, row.columns[column])) >= len(row.columns[column])
            own = [box for index, box in bands[column] if index != at]
            if row.ruled and not (number and len(row.at) >= 3 and len(own) >= 3) or len(own) < 2:
                continue
            if any(aligned(box, place.box) for box in own):
                if not row.ruled and _starts_left(page, row, column, place.box, own, bands, at):
                    row.state[column] = "column"
                continue
            if not number and not row.sole and not any(len(page.places(row.columns[beside])) == 1 for beside in row.at):
                continue
            for other in range(len(row.columns)):
                theirs = [box for index, box in bands.get(other, ()) if index != at]
                if other == column or row.columns[other] or len(theirs) < 2 or any(min(other, column) < between < max(other, column) for between in row.at):
                    continue
                if other > column and _centred(place.box, row, column, other, reach):
                    continue
                inside = reach[other][0] - 2 <= place.box[0] and place.box[2] <= reach[other][1] + 2
                if inside and 2 * sum(aligned(box, place.box) for box in theirs) > len(theirs):
                    row.state[column] = "column"
                    break


def _starts_left(page: Page, row: Placed, column: int, box: Box, own: list[Box], bands: dict[int, list[tuple[int, Box]]], at: int) -> bool:
    """긴 글이 제 열과 겹쳐도, 비워 둔 왼쪽 열의 칸들이 시작하는 바로 그 자리에서 시작하는지."""
    if not row.sole or box[0] > min(other[0] for other in own) - 2 * page.step:
        return False
    for beside in range(column - 1, -1, -1):
        if row.columns[beside]:
            return False
        lefts = [other[0] for index, other in bands.get(beside, ()) if index != at]
        if len(lefts) >= 3 and sum(abs(left - box[0]) <= 3 for left in lefts) >= 0.7 * len(lefts):
            return True
    return False


def _centred(box: Box, row: Placed, column: int, other: int, reach: dict[int, tuple[float, float]]) -> bool:
    """오른쪽 빈 칸들과 가로로 병합한 칸의 가운데에 쓴 글인지. 병합한 칸은 첫 열에 적고 나머지를 비운다."""
    middle, height = (box[0] + box[2]) / 2, box[3] - box[1]
    left = reach[column][0]
    for last in range(column + 1, len(row.columns)):
        if row.columns[last]:
            break
        if last >= other and last in reach and abs(middle - (left + reach[last][1]) / 2) < max(1.5 * height, 0.2 * (reach[last][1] - left)):
            return True
    return False


def _turned_rows(page: Page, rows: list[Placed]) -> None:
    """칸의 좌우가 바뀌어 왼쪽부터 이어지는 자리를 찾지 못한 행. 모든 칸이 한 높이에 다른 차례로 놓인 자리가 하나뿐인지 본다."""
    for row in rows:
        if row.ruled and row.at or len(row.filled) < 2 or len(row.at) >= 2 or row.repeated or len({row.columns[column] for column in row.filled}) < len(row.filled):
            continue
        spots = {column: page.places(row.columns[column]) for column in row.filled}
        if not all(0 < len(found) <= MAX_PLACES for found in spots.values()) or sum(len(row.columns[column]) for column in row.filled) < 6:
            continue
        anchor = min(row.filled, key=lambda column: len(spots[column]))
        found = []
        for place in spots[anchor]:
            chosen = {anchor: place}
            for column in row.filled:
                if column != anchor and (near := [other for other in spots[column] if level(other.box, place.box) and not any(set(other.words) & set(held.words) for held in chosen.values())]) and len(near) == 1:
                    chosen[column] = near[0]
            if len(chosen) == len(row.filled):
                found.append(chosen)
        if len(found) != 1:
            continue
        lefts = [found[0][column].box[0] for column in row.filled]
        if lefts != sorted(lefts):
            row.at = found[0]
            row.state = {column: "order" if at else "same" for at, column in enumerate(row.filled)}


def _strayed(page: Page, rows: list[Placed]) -> None:
    """이 행의 높이가 아니라 다른 행의 높이에 그려진 글: 긴 글이라 값으로 견주지 못한 칸이 다른 행의 것과 바뀐 것이다."""
    cores = [joined(row.core) if len(row.at) >= 2 or row.at and row.sole else None for row in rows]
    beside = [{(column, text) for other in (rows[at - 1:at] + rows[at + 1:at + 2]) for column, text in enumerate(other.columns)} for at in range(len(rows))]       # 세로로 병합한 칸은 이웃한 행에 같은 글이 있다
    alone = [{column: spots[0].box for column in row.filled if (column, row.columns[column]) not in near and len(spots := page.places(row.columns[column])) == 1} if core is None and not row.ruled else {}
             for row, core, near in zip(rows, cores, beside)]
    for at, own in enumerate(alone):                # 칸마다 자리는 하나씩인데 높이가 서로 다른 행: 다른 행의 이름과 나란한 칸이 바뀐 것이다
        for column, box in own.items():
            if sum(map(str.isalpha, rows[at].columns[column])) < 8 or not any(other != column and not level(box, there) for other, there in own.items()):
                continue
            if any(k != at and other != column and level(box, there) for k, beside in enumerate(alone) for other, there in beside.items()):
                row = rows[at]
                row.state[column], row.seen[column], row.at = "elsewhere", row.columns[column], {column: Place(box, ())}
    for at, row in enumerate(rows):
        core = cores[at]
        if core is None or row.ruled:
            continue
        for column in row.filled:
            if column in row.at or column in row.repeated or row.state.get(column) in MESSAGES or sum(map(str.isalpha, row.columns[column])) < 8:
                continue
            spots = page.places(row.columns[column])
            if len(spots) != 1 or spots[0].box[1] < core[3] and core[1] < spots[0].box[3]:
                continue
            box = spots[0].box
            if any(other is not None and k != at and box[1] < other[3] and other[1] < box[3] and rows[k].columns[column:column + 1] != [row.columns[column]] for k, other in enumerate(cores)):
                row.state[column], row.seen[column] = "elsewhere", row.columns[column]


def _split_cells(page: Page, rows: list[Placed], bands: dict[int, list[tuple[int, Box]]]) -> None:
    """옆 칸을 비워 둔 칸의 글이 화면에서는 넓게 떨어진 두 자리에 있고, 뒤의 것이 옆 열에 놓였는지."""
    for at, row in enumerate(rows):
        for column in row.filled if not row.ruled else ():
            if row.state.get(column) in MESSAGES or row.state.get(column) == "same" or column + 1 >= len(row.columns) or row.columns[column + 1]:
                continue
            theirs = [box for index, box in bands.get(column + 1, ()) if index != at]
            text = row.columns[column]
            if not theirs or len(text) > 60:
                continue
            near = [place.box for beside, place in row.at.items()]
            for cut in range(2, len(text) - 1):
                heads, tails = page.places(text[:cut]), page.places(text[cut:])
                if not heads or not tails or len(heads) > 12 or len(tails) > 12:
                    continue
                found = [(a, b) for a in heads for b in tails if level(a.box, b.box) and max(a.box[3] - a.box[1], b.box[3] - b.box[1]) < 1.7 * page.step and b.box[0] - a.box[2] > 1.6 * page.step and any(aligned(b.box, box) for box in theirs)
                         and not any(aligned(a.box, box) for box in theirs) and (not near or any(level(a.box, box) for box in near))]
                if found:
                    row.state[column], row.seen[column] = "joined", text[cut:]
                    row.at.setdefault(column, found[0][0])
                    break


def _repeated_rows(page: Page, rows: list[Placed]) -> None:
    """화면에 그려진 횟수보다 여러 번 적은 행. 모든 칸이 같은 행만 본다."""
    copies: dict[tuple[str, ...], list[Placed]] = defaultdict(list)
    for row in rows:
        if len(row.filled) >= 2:
            copies[tuple(row.columns)].append(row)
    for columns, same in copies.items():
        if len(same) < 2:
            continue
        spots = {text: len(page.places(text)) for text in columns if len(text) >= 2}
        numbers = [count for text, count in spots.items() if _numeric(text)]
        if any(row.ruled for row in same):              # 세로로 병합한 글은 한 번 그려도 행마다 적는다. 가장 여러 번 그린 글이 행의 수다
            drawn = max(spots.values()) if len(spots) >= 3 else 0
        else:
            drawn = min(numbers) if numbers else sorted(spots.values())[len(spots) // 2] if len(spots) >= 2 else 0
        if 0 < drawn < len(same) and all(spots.values()) and not _room_for(rows, same):
            for row in same[drawn:]:
                row.state = {column: "again" for column in row.state}
                row.at = row.at or same[0].at


def _room_for(rows: list[Placed], same: list[Placed]) -> bool:
    """같은 행들의 위아래 행 사이가 그 수만큼 벌어져 있는지. 벌어져 있으면 모든 칸을 세로로 병합한 행이다."""
    first, last = rows.index(same[0]), rows.index(same[-1])
    if last - first + 1 != len(same):
        return False
    before, after = next((row for row in reversed(rows[:first]) if row.at), None), next((row for row in rows[last + 1:] if row.at), None)
    middles = sorted(row.middle for row in rows if row.at)
    steps = sorted(b - a for a, b in zip(middles, middles[1:]) if b - a > 1)
    if before is None or after is None or not steps:
        return True
    return after.middle - before.middle > 0.8 * (len(same) + 1) * steps[len(steps) // 2]


def _row_order(page: Page, rows: list[Placed]) -> None:
    """화면의 위아래 순서와 다르게 적은 행. 순서대로인 가장 긴 흐름에서 벗어난 행만 짚는다."""
    firm = [(row, row.middle) for row in rows if row.sole and sum(state == "same" for state in row.state.values()) >= 2]
    best: list[tuple[int, int]] = []
    for at, (_, middle) in enumerate(firm):
        length, before = max(((best[k][0], k) for k in range(at) if firm[k][1] <= middle + 0.6 * page.step), default=(0, -1))
        best.append((length + 1, before))
    kept, at = set(), max(range(len(best)), key=lambda k: best[k][0], default=-1)
    while at >= 0:
        kept.add(at)
        at = best[at][1]
    for at, (row, _) in enumerate(firm):
        if at not in kept:
            row.state = {column: "moved" if state == "same" else state for column, state in row.state.items()}


def place_rows(page: Page, view, rows: list, ruled: list[Box]) -> dict[int, Placed]:
    """결과 줄 → 화면에서 찾은 행."""
    from app.witness.rows import tables
    out: dict[int, Placed] = {}
    for table in tables(view.raw, rows):
        found = locate(page, table)
        judge(page, found, ruled)
        out.update((row.line, row) for row in found)
    return out


MESSAGES = {"value": "결과에는 '{text}'인데 원본 화면의 그 자리에는 '{seen}'이(가) 그려져 있습니다.", "order": "'{text}'이(가) 원본 화면에서는 다른 열 순서에 그려져 있습니다.",
            "column": "'{text}'이(가) 원본 화면에서는 옆 열의 자리에 그려져 있습니다.", "joined": "결과의 '{text}'은(는) 원본 화면에서 두 열에 나뉘어 있습니다('{seen}'이 옆 열에 있음).", "again": "원본 화면보다 여러 번 적은 행입니다.",
            "elsewhere": "'{text}'이(가) 원본 화면에서는 다른 행에 그려져 있습니다.",
            "moved": "표의 행 순서가 원본 화면과 다릅니다."}


def report_rows(placed: dict[int, Placed], done: set[int], told: set[int], sheet, unit, view, tally) -> list[dict]:
    """선으로 견주지 않은 결과 행(done에 없는 줄)을 세고, 어긋난 행은 선으로 견준 것이라도 알린다(선으로 견줄 때는 빈 칸의 자리를 보지 않는다)."""
    from app.verify_rules import finding
    from app.witness.pdf_sight import share_of
    out = []
    for line, row in placed.items():
        if line in told:
            continue
        wrong = [column for column, state in row.state.items() if state in MESSAGES and not (state == "moved" and line in done)]
        for column, state in row.state.items():
            if column in wrong:
                tally.conflict += 1
            elif line in done:
                continue
            elif state == "same":
                tally.agreed += 1
            else:
                tally.skip(state)
        if wrong:
            state = row.state[wrong[0]]
            text = row.columns[wrong[0]]
            entry = finding(unit, "high" if any(any(map(str.isdigit, row.columns[column])) for column in wrong) else "medium", "grid_conflict",
                            MESSAGES[state].format(text=text[:60], seen=row.seen.get(wrong[0], "")[:60]) + " 표의 글이 그려진 자리로 견준 것입니다.",
                            ref=f"{unit.label} 표", line=line, source=" | ".join(row.seen.get(column, text) for column, text in enumerate(row.columns) if text)[:300],
                            source_hit=row.seen.get(wrong[0], text)[:60], result=view.text_at(line), result_hit=text[:60])
            if row.at:
                entry["bbox"] = share_of(row.box, sheet)
            out.append(entry)
    return out


def confirms(placed: dict[int, Placed], cells: list[str], left: float, top: float, right: float, bottom: float) -> list[int]:
    """원본에서 선으로 나눈 한 행의 글이 그 높이에 놓인 결과 행들에 빠짐없이 들어 있으면 그 결과 줄들."""
    from collections import Counter
    held = [row for row in placed.values() if row.at and top <= row.middle <= bottom and row.box[0] < right and row.box[2] > left]
    if not held or any(state not in ("same", "여러 행에 걸친 칸") for row in held for state in row.state.values()):
        return []
    lost = Counter(bare("".join(cells))) - Counter(bare("".join(text for row in held for text in row.columns)))
    return [] if lost else [row.line for row in held]
