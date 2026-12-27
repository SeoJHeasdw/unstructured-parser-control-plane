"""표의 행과 글을 견주는 셈. 화면의 선(pdf_sight)과 저장된 XML(office_parts)에서 읽은 행을 결과의 표 행과 맞춰 본다. 파서의 표 함수는 부르지 않는다."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
import re
import unicodedata

LONG = 40                    # 이보다 긴 칸은 글줄·안쪽 표를 다르게 이었을 수 있어 값이 다르다고 하지 않는다
_KEEP = re.compile(r"[^0-9A-Za-z가-힣一-鿿_%<>≤≥±]")
_INSIDE = re.compile(r"\[안쪽 표 \d+\]")
_BLANKS = re.compile(r"_{2,}")            # 채워 넣는 빈칸으로 그은 밑줄
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3})")
APART = re.compile(r"(?<![\d.,])\d+ +\d+(?![\d.,])")            # 띄어 적은 두 수
_DASH = re.compile("[\u2010-\u2015\u2212\ufe63\uff0d]")


@lru_cache(maxsize=1 << 15)
def key(text: str) -> str:
    """칸의 글을 견줄 때의 열쇠: 표시 기호와 띄어쓰기, 천 단위 쉼표를 빼고 글자·숫자·부호·소수점만 남긴다."""
    if text.isascii() and text.isalnum():
        return text
    text = _BLANKS.sub("", "".join(_THOUSANDS.sub("", _DASH.sub("-", unicodedata.normalize("NFKC", text)).replace("\\", "")).split()))
    out = []
    for at, char in enumerate(text):
        if char in "-.,":
            after = text[at + 1:at + 2]
            before = text[at - 1:at]
            if after.isdigit() and (char == "-" and not before.isdigit() or char != "-" and before.isdigit()):
                out.append(char)
        elif not _KEEP.match(char):
            out.append(char)
    return "".join(out)


@dataclass
class Row:
    cells: list[str]            # 이 줄에서 시작하고 끝나는 칸의 글(왼쪽부터)
    spans: list[str]            # 위아래 줄과 병합한 칸의 글
    top: float
    bottom: float
    slots: list[tuple[int, str]] = field(default_factory=list)      # (칸이 시작하는 세로선 번호, 글). 병합한 칸까지 왼쪽부터
    unsure: bool = False                                            # 보일지 정할 수 없거나 글자로 견줄 수 없는 글이 든 행
    starts: list[int] = field(default_factory=list)                 # 빈 칸까지 모든 칸이 시작하는 세로선 번호


@dataclass
class Shown:
    """결과의 표 행: 줄 번호와 칸마다의 글(빈 칸 포함)."""
    line: int
    columns: list[str]
    inside: str = ""            # 칸 안에 든 표면 그 이름. 바깥 표의 뒤에 적으므로 화면의 차례와 다르다

    @property
    def cells(self) -> list[str]:
        return [cell for cell in self.columns if cell]


def result_rows(view, lines: list[int]) -> list[Shown]:
    from app.verify_rules.normalize import cell_texts
    out, name = [], ""
    for n in lines:
        raw = view.raw[n - 1]
        if not raw.lstrip().startswith("|"):
            name = raw.strip() if _INSIDE.fullmatch(raw.strip()) else name if not raw.strip() else ""
        elif not re.fullmatch(r"[\s|:-]+", raw):
            out.append(Shown(n, [key(text) for text in cell_texts(raw)], name))
    return out


def _without(cells: list[str], spans: list[str]) -> list[str]:
    left = Counter(spans)
    out = []
    for cell in cells:
        if left[cell] > 0:
            left[cell] -= 1
        else:
            out.append(cell)
    return out


def _straddles(cells: list[str], wanted: list[str]) -> bool:
    """이어 붙인 글은 같은데, 결과의 한 칸이 원본의 칸 경계를 넘는지."""
    edges, at = set(), 0
    for cell in wanted:
        at += len(cell)
        edges.add(at)
    at = 0
    for cell in cells:
        if any(at < edge < at + len(cell) for edge in edges):
            return True
        at += len(cell)
    return False


CONFLICTS = {"moved": "표의 행 순서가 원본 화면과 다릅니다.",
             "again": "원본에 한 번 있는 행을 여러 번 적었습니다.",
             "joined": "원본에서 나뉜 두 칸이 결과의 한 칸에 합쳐져 있습니다.",
             "column": "원본에서 '{hit}'이(가) 든 칸은 결과에서 다른 열에 놓여 있습니다. 옆 칸으로 밀렸는지 확인하세요.",
             "order": "같은 행의 값이 원본과 다른 열 순서로 놓여 있습니다.",
             "value": "원본의 이 행에는 '{hit}'이(가) 있는데 결과의 같은 행에는 없습니다. 다른 행의 값과 바뀌었거나 다르게 읽었는지 확인하세요."}


def judge_rows(rows: list[Row], result: list[Shown], used: set[int]) -> list[list]:
    """원본의 표 하나를 결과의 행들과 견준다: [행, 판정, 결과 줄, 어긋난 글]의 목록. 짝지은 결과 줄은 used에 더한다."""
    last, judged = 0, []
    for row in rows:
        verdict, at, hit = compare(row, result, used, last)
        if verdict == "same":
            used.add(at)
            last = max(last, at)
        judged.append([row, verdict, at, hit])
    firm = [item for item in judged if item[1] == "same" and len(item[0].cells) >= 2 and sum(entry.cells == shown_cells(result, item[2]) for entry in result) == 1]
    inside = {entry.line: entry.inside for entry in result}
    for name in set(inside.values()):
        for item in out_of_step([item for item in firm if inside[item[2]] == name]):
            item[1] = "moved"
    for item, wrong in misplaced([item for item in judged if item[1] == "same"], result):
        item[1], item[3] = wrong
    return judged


def wrong_cells(row: Row, verdict: str, at: int | None, result: list[Shown]) -> int:
    """어긋난 칸 수: 값이 다른 행은 다른 칸만, 순서가 틀린 행은 행 전체를 센다."""
    if verdict == "column":
        return 1
    held = Counter(shown_cells(result, at)) if verdict == "value" and at else Counter()
    return max(1, sum((Counter(row.cells) - held).values())) if held else len(row.cells)


def shown_cells(result: list[Shown], line: int) -> list[str]:
    return next(item.cells for item in result if item.line == line)


def out_of_step(items: list) -> list:
    """결과 줄 번호가 커지는 가장 긴 흐름에서 벗어난 행: 차례가 바뀐 것은 적은 쪽이다."""
    best: list[tuple[int, int]] = []
    for at, item in enumerate(items):
        length, before = max(((best[k][0], k) for k in range(at) if items[k][2] < item[2]), default=(0, -1))
        best.append((length + 1, before))
    kept, at = set(), max(range(len(best)), key=lambda k: best[k][0], default=-1)
    while at >= 0:
        kept.add(at)
        at = best[at][1]
    return [item for at, item in enumerate(items) if at not in kept]


def misplaced(items: list, result: list[Shown]) -> list[tuple[list, tuple[str, str]]]:
    """칸의 글은 맞지만 놓인 열이 틀린 행. 원본의 세로선 번호가 결과의 어느 열인지는 표 안의 행마다 같아야 한다."""
    pairs = []
    votes: dict[tuple[int, int], Counter] = defaultdict(Counter)       # (원본의 세로선, 결과 표의 열 수) → 결과의 열
    out = []
    for item in items:
        columns = next(entry.columns for entry in result if entry.line == item[2])
        once = {text for text in columns if text and columns.count(text) == 1}
        slots = Counter(text for _, text in item[0].slots)
        matched = [(slot, columns.index(text), text) for slot, text in item[0].slots if text in once and slots[text] == 1]
        if turned := next((text for (_, before, _), (_, after, text) in zip(matched, matched[1:]) if after < before), None):
            out.append((item, ("order", turned)))
            continue
        pairs.append((item, matched, len(columns)))
        for slot, column, _ in matched:
            votes[slot, len(columns)][column] += 1
    for item, matched, wide in pairs:
        for slot, column, text in matched:
            held = votes[slot, wide]
            usual, count = held.most_common(1)[0]
            if usual != column and count >= 2 and held[column] == 1 and count == sum(held.values()) - 1:
                out.append((item, ("column", text)))
                break
    return out


def _regrouped(cell: str, result: list[Shown], line: int) -> bool:
    """원본에서 한 칸으로 본 글을 결과가 여러 칸으로 나눠 적었는지: 결과 한 행의 칸 여럿이 그 안에 들어 있거나, 이웃 행까지의 글자를 모으면 그 칸이 된다."""
    if any(sum(len(text) >= 2 and text in cell for text in item.cells) >= 2 for item in result):
        return True
    inside = {text for item in result for text in item.cells if len(text) >= 5 and text in cell}
    if len(inside) >= 2 and sum(map(len, inside)) >= 0.6 * len(cell):
        return True
    at = next(at for at, item in enumerate(result) if item.line == line)
    around = Counter("".join(text for item in result[at:at + 5] for text in item.cells))
    return len(cell) > 12 and any("가" <= char <= "힣" for char in cell) and not Counter(cell) - around


def _stacked(cell: str, result: list[Shown], line: int) -> bool:
    """원본의 한 칸을 결과가 글줄마다 여러 행으로 나눠 적었는지: 같은 열을 아래로 이으면 그 칸의 글이 된다."""
    start = next(at for at, item in enumerate(result) if item.line == line)
    for column, text in enumerate(result[start].columns):
        for item in result[start + 1:start + 41]:
            if not text or not cell.startswith(text) or column >= len(item.columns):
                break
            text += item.columns[column]
            if text == cell:
                return True
    return False


def _shuffled(cell: str, other: str) -> bool:
    """글자는 같고 차례만 다른 한글 글인지. 숫자·영문만 있는 칸은 차례가 다르면 다른 값이다."""
    return sorted(cell) == sorted(other) and any("가" <= char <= "힣" for char in cell)


def _part(cell: str, others: list[str]) -> bool:
    """칸의 글 일부만 모였거나 글자 차례만 다른지."""
    if any(map(str.isdigit, cell)):
        return any(_shuffled(cell, other) for other in others)
    return len(cell) >= 3 and any(not Counter(cell) - Counter(other) for other in others)


def _two_cells(cell: str, others: list[str], result: list[Shown], line: int) -> bool:
    """원본에서 선 없이 위아래로 놓인 두 글을 결과가 두 행의 칸으로 나눠 적었는지."""
    at = next(at for at, item in enumerate(result) if item.line == line)
    around = {text for item in result[max(0, at - 2):at + 3] if item.line != line for text in item.cells}
    rest = {cell[len(other):] if cell.startswith(other) else cell[:-len(other)] for other in others if cell.startswith(other) or cell.endswith(other)}
    return any(len(text) >= 2 and not any(map(str.isdigit, text)) and text in around for text in rest)


def compare(row: Row, result: list[Shown], used: set[int], last: int) -> tuple[str, int | None, str]:
    """원본 화면의 한 행을 결과의 행과 견준다: (판정, 결과 줄, 어긋난 글)."""
    wanted, joined = row.cells, "".join(row.cells)

    def fits(cells: list[str]) -> bool:
        return cells == wanted or _without(cells, row.spans) == wanted

    same = [item.line for item in result if item.line not in used and fits(item.cells)]
    if same:
        return "same", next((n for n in same if n > last), same[0]), ""
    if any(fits(item.cells) for item in result):
        return "unsure", None, "같은 행이 여럿"
    # 글자 층에 적힌 순서가 화면과 다르면 같은 칸의 글자 차례만 다르다
    if turned := [item.line for item in result if item.line not in used and len(cells := _without(item.cells, row.spans)) == len(wanted)
                  and all(cell == other or _shuffled(cell, other) for cell, other in zip(cells, wanted))]:
        return "same", next((n for n in turned if n > last), turned[0]), ""
    near = [(item.line, _without(item.cells, row.spans)) for item in result if item.line not in used]
    for n, cells in near:
        if "".join(cells) == joined:
            return ("joined", n, "") if _straddles(cells, wanted) else ("same", n, "")
    for start in range(len(result)):                # 원본의 한 행을 글줄마다 여러 행으로 나눠 적은 결과
        columns = list(result[start].columns)
        for item in result[start + 1:start + 12]:
            if len(item.columns) != len(columns):
                break
            columns = [above + below for above, below in zip(columns, item.columns)]
            if sum(map(len, columns)) > len(joined) + sum(map(len, row.spans)):
                break
            if fits([cell for cell in columns if cell]):
                return "same", item.line, ""
    if len(wanted) < 2:
        return "unsure", None, "글이 한 칸뿐인 행"
    best, shared = None, 0
    for n, cells in near:
        both = sum((Counter(cells) & Counter(wanted)).values())
        if both > shared or both == shared and both and best is not None and abs(n - last - 1) < abs(best - last - 1):
            best, shared = n, both
    if best is None:
        return "unsure", None, "맞는 결과 행 없음"
    cells = next(cells for n, cells in near if n == best)
    if Counter(cells) == Counter(wanted):
        return "order", best, ""
    whole = "".join(shown_cells(result, best))
    odd = _without(cells, wanted)
    lost = [cell for cell in wanted if cell not in whole and not _stacked(cell, result, best) and not _part(cell, odd) and not _two_cells(cell, odd, result, best) and not _regrouped(cell, result, best)]
    if any(len(cell) > LONG for cell in lost):
        return "unsure", None, "긴 글이 든 칸"
    if shared * 2 >= len(wanted) and lost and len(cells) >= shared:
        return "value", best, lost[0]
    return "unsure", None, "칸을 다르게 나눔"


def line_key(view, n: int) -> str:
    """결과 한 줄의 견줄 글. 표는 칸마다 나눠 옆 칸의 글과 이어지지 않게 한다."""
    from app.verify_rules.normalize import cell_texts
    raw = view.raw[n - 1]
    return "\n".join(key(cell) for cell in cell_texts(raw)) if raw.lstrip().startswith("|") else key(view.plain[n])


def scrambled(name: str, text: str) -> bool:
    """겹치거나 분수로 그려 글자의 차례만 섞인 글이 결과에 있는지."""
    size = len(name)
    if size < 6 or name in text or size > len(text):
        return False
    need, held = Counter(name), Counter(text[:size])
    for at in range(size, len(text) + 1):
        if held == need:
            return True
        if at < len(text):
            held[text[at]] += 1
            held[text[at - size]] -= 1
    return False


# ---------------------------------------------------------------- 표 전체를 칸 대 칸으로

_FAR = 400                   # 이보다 긴 표는 맞춰 보는 데 오래 걸려 행끼리만 견준다


@dataclass
class Slip:
    """칸의 자리가 어긋난 결과 행."""
    line: int
    verdict: str                # CONFLICTS의 이름
    hit: str                    # 어긋난 글(부호를 뺀 것)
    shown: list[str]            # 원본의 그 행
    row: int                    # 원본 행의 번호. 되풀이한 행은 되풀이된 원본 행이다


_LETTERS = re.compile(r"[^0-9A-Za-z가-힣]")


def _loose(text: str) -> str:
    """칸의 자리를 맞출 때의 글. 기호 글꼴로 쓴 부호는 한쪽에만 있을 수 있고 ㊞은 한자로 바뀌어, 한글·영문·숫자만 본다. 부호뿐인 칸은 그대로 둔다."""
    return _LETTERS.sub("", text) or text


def matrix(rows: list[Row], blank: bool, clean=_loose) -> list[list[str]]:
    """원본의 행을 칸이 시작하는 자리마다 한 열인 표로. blank: 빈 칸만 시작하는 자리도 열로 둔다."""
    starts = sorted({slot for row in rows for slot in (row.starts if blank else (at for at, _ in row.slots))})
    place = {slot: at for at, slot in enumerate(starts)}
    out = []
    for row in rows:
        line = [""] * len(starts)
        for slot, text in row.slots:
            line[place[slot]] = clean(text)
        out.append(line)
    return out


def _pairs(grid: list[list[str]], shown: list[list[str]]) -> list[tuple[int, int]]:
    """차례를 지키며 같은 자리의 같은 글이 가장 많게 맞춘 (원본 행, 결과 행)."""
    score = [[0] * (len(shown) + 1) for _ in range(len(grid) + 1)]
    alike = [[0] * len(shown) for _ in grid]
    bags, strings = [Counter(filter(None, line)) for line in shown], ["".join(line) for line in shown]
    for i, line in enumerate(grid):
        own, string = Counter(filter(None, line)), "".join(line)
        for j, other in enumerate(shown):
            same = sum(a == b for a, b in zip(line, other) if a)
            alike[i][j] = 3 * same + sum((own & bags[j]).values()) + (2 if line == other else 1 if string and string == strings[j] else 0)
    for i in range(len(grid) - 1, -1, -1):
        for j in range(len(shown) - 1, -1, -1):
            score[i][j] = max(score[i + 1][j], score[i][j + 1], score[i + 1][j + 1] + alike[i][j] if alike[i][j] else 0)
    out, i, j = [], 0, 0
    while i < len(grid) and j < len(shown):
        if alike[i][j] and score[i][j] == score[i + 1][j + 1] + alike[i][j]:
            out.append((i, j))
            i, j = i + 1, j + 1
        elif score[i][j] == score[i + 1][j]:
            i += 1
        else:
            j += 1
    return out


def settle(rows: list[Row], table: list[Shown]) -> list[Slip] | None:
    """원본 표와 결과 표 하나를 칸의 자리까지 맞춰 어긋난 결과 행을 찾는다. 두 표의 열이 하나씩 짝지어지고 대부분의 칸이 제자리에 있을 때만 믿는다. 아니면 None."""
    grid, whole = matrix(rows, True), matrix(rows, True, str)
    wide = max((len(row.columns) for row in table), default=0)
    if not grid or not table or len(grid) > _FAR or len(table) > _FAR:
        return None
    written = [row.columns + [""] * (wide - len(row.columns)) for row in table]
    shown = [[_loose(text) for text in line] for line in written]
    if wide != len(grid[0]):
        grid, whole = matrix(rows, False), matrix(rows, False, str)
        kept = [column for column in range(wide) if any(line[column] for line in shown)]
        if len(kept) != len(grid[0]):
            return None
        shown, written = ([[line[column] for column in kept] for line in lines] for lines in (shown, written))
    pairs = _pairs(grid, shown)
    cells = sum(bool(text) for i, _ in pairs for text in grid[i])
    right = sum(a == b for i, j in pairs for a, b in zip(grid[i], shown[j]) if a)
    exact = [(i, j) for i, j in pairs if grid[i] == shown[j]]
    if len(exact) < 2 and not (len(grid) == len(shown) and right >= 4) or right < 0.6 * cells or len(pairs) < 0.7 * min(len(grid), len(shown)):
        return None
    out = []
    for i, j in pairs:
        if rows[i].unsure or any("안쪽표" in text for text in written[j]):       # 칸 안에 든 표는 이름만 적고 따로 적는다
            continue
        if grid[i] != shown[j] and (found := _slipped(grid, i, shown, j)) or (found := _misread(whole[i], written[j])):
            out.append(Slip(table[j].line, *found, whole[i], i))
    paired = {j: i for i, j in pairs}
    spare = [k for k in range(len(grid)) if k not in paired.values()]
    for j, line in enumerate(shown):
        if j in paired or sum(map(bool, line)) < 2:
            continue
        if (lone := next((k for k in spare if grid[k] == line), None)) is not None:
            out.append(Slip(table[j].line, "moved", "", grid[lone], lone))
            spare.remove(lone)
        elif (twin := next((i for k, i in paired.items() if shown[k] == line), None)) is not None and not spare:
            out.append(Slip(table[j].line, "again", "", grid[twin], twin))
    return out


_AMOUNT = re.compile(r"\d[\d.,]*%?")


def _misread(line: list[str], other: list[str]) -> tuple[str, str] | None:
    """제자리에 있는 짧은 칸 하나만 글이나 수의 모양이 다른 행: 다르게 읽은 값이다."""
    apart = [(text, there) for text, there in zip(line, other) if _loose(text) != _loose(there) or _AMOUNT.findall(text) != _AMOUNT.findall(there)]
    if len(apart) != 1 or sum(bool(text) and text == there for text, there in zip(line, other)) < 1:
        return None
    text, there = apart[0]
    if sorted(_loose(text)) == sorted(_loose(there)) and len(text) > 12:        # 긴 글은 저장된 차례에 따라 이어지는 순서가 다르다
        return None
    return ("value", text) if text and there and max(len(text), len(there)) <= LONG else None


def _slipped(grid: list[list[str]], i: int, shown: list[list[str]], j: int) -> tuple[str, str] | None:
    """한 행의 칸이 어떻게 어긋났는지. 글을 다르게 읽었을 뿐인 것은 자리의 문제가 아니라 None."""
    line, other = grid[i], shown[j]
    ours, theirs = [text for text in line if text], [text for text in other if text]
    if ours == theirs:
        return "column", next(text for text, there in zip(line, other) if text and text != there)
    if Counter(ours) == Counter(theirs):
        return "order", next(text for text, there in zip(line, other) if text and text != there)
    if "".join(ours) == "".join(theirs) and len(theirs) < len(ours):
        return "joined", next(text for text, there in zip(line, other) if text and text != there)
    for column, (text, there) in enumerate(zip(line, other)):
        if not text or not there or text == there or text in there or there in text:
            continue
        around = [k for k in range(max(0, i - 6), min(len(grid), i + 7)) if k != i and grid[k][column] == there]
        if around and sum(a == b for a, b in zip(line, other) if a) >= 1:
            return "value", text
    return None


def tables(raw: list[str], rows: list) -> list[list]:
    """결과의 표 행을 표마다 묶는다."""
    out: list[list] = []
    for row in rows:
        if out and all(line.lstrip().startswith("|") for line in raw[out[-1][-1].line:row.line - 1]):
            out[-1].append(row)
        else:
            out.append([row])
    return out


def resettle(rows: list[Row], judged: list[list], shown: list[list[Shown]]) -> list[Slip]:
    """judge_rows의 판정에 칸의 자리까지 맞춘 결과를 더한다. 원본에 짝이 없이 되풀이한 행과, 판정한 행에 없는(모든 칸을 세로로 병합한) 행의 것은 돌려준다."""
    words = Counter(text for row in rows for text in (*row.cells, *row.spans))
    best = max(shown, key=lambda table: sum((words & Counter(text for row in table for text in row.cells)).values()), default=None)
    slips = settle([row for row in rows if row.slots], best) if best else None
    if not slips:
        return []
    placed = [row for row in rows if row.slots]
    told = {item[2] for item in judged if item[1] not in ("same", "unsure")}
    for slip in slips:
        if slip.verdict == "again" or slip.line in told:
            continue
        held = next((item for item in judged if item[0] is placed[slip.row]), None)
        if held is not None:
            held[1:] = [slip.verdict, slip.line, slip.hit]
            told.add(slip.line)
    return [slip for slip in slips if slip.line not in told]
