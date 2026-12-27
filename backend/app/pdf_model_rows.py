"""규칙으로 읽은 PDF 표와 모델이 읽은 같은 표를 칸 대 칸으로 견준다. 글자를 얼마나 잘 읽었는지가 아니라 글이 같은 행과 열에 있는지만 본다."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.pdf_model_grid import Read, key

ALIKE = 0.6             # 모델이 글자를 조금 다르게 읽어도 같은 칸으로 보는 비율
WHOLE = 0.75            # 표 전체의 글이 이만큼은 같아야 같은 표를 읽은 답이다
INNER = "[안쪽 표"      # 칸 안에 든 표의 이름. 모델은 두 표의 칸을 한 표로 섞어 적어 견줄 수 없다


@dataclass
class Compared:
    """state: same · differs · unread(다른 글을 읽었거나 답을 쓸 수 없음). at: 처음 어긋난 결과의 (행, 열)."""
    state: str
    at: tuple[int, int] | None = None
    seen: str = ""          # 그 칸의 자리에서 모델이 읽은 글


def _alike(a: str, b: str) -> bool:
    return a == b or bool(a) and bool(b) and SequenceMatcher(None, a, b, autojunk=False).ratio() >= ALIKE


def _spread(reads: list[Read]) -> tuple[list[list[str]], list[list[bool]]]:
    """병합한 칸을 펼친 글과, 그 칸이 시작하는 자리인지."""
    height, width = max(read.row + read.rows for read in reads), max(read.column + read.columns for read in reads)
    texts, starts = [[""] * width for _ in range(height)], [[True] * width for _ in range(height)]
    for read in reads:
        for row in range(read.row, read.row + read.rows):
            for column in range(read.column, read.column + read.columns):
                texts[row][column] = key(read.text)
                starts[row][column] = (row, column) == (read.row, read.column)
    return texts, starts


def _same_merged(ours: list[list[str]], texts: list[list[str]]) -> bool:
    """행의 수가 달라도 같은 표인지: 칸의 선이 엇갈린 병합은 행을 더 잘게 나눠 적을 수 있다. 열마다 이어지는 글이 같고, 모델의 행마다 짝이 되는 결과 행이 차례대로 있어야 한다."""
    for column in range(len(texts[0])):
        a, b = ([cell for at, cell in enumerate(cells) if cell and (not at or cells[at - 1] != cell)] for cells in ([row[column] for row in ours], [row[column] for row in texts]))
        if len(a) != len(b) or not all(map(_alike, a, b)):
            return False
    at = 0
    for line in texts:
        while at < len(ours) and not all(a == b or _alike(a, b) for a, b in zip(ours[at], line)):
            at += 1
        if at == len(ours):
            return False
    return True


def _lines_as_rows(ours: list[list[str]], reads: list[Read]) -> bool:
    """모델이 한 칸에 여러 줄로 적은 값들을 결과가 줄마다 한 행으로 나눴는지. 그 행의 모든 칸이 줄마다 하나씩 짝을 이뤄야 한다. 한 칸이라도 줄의 수가 다르면 행을 잘못 쪼갠 것이다."""
    at = 0
    for row in range(max(read.row for read in reads) + 1):
        cells = {read.column: [text for line in read.text.split("\n") if (text := key(line))] for read in reads if read.row == row}
        if any(read.rows > 1 for read in reads if read.row <= row < read.row + read.rows):
            return False
        count = max((len(lines) for lines in cells.values()), default=1)
        group = ours[at:at + count]
        whole = [_alike(cell, "".join(cells.get(column, []))) or not cell and not cells.get(column) for column, cell in enumerate(ours[at])] if at < len(ours) else []
        if whole and all(whole):
            at += 1
            continue
        if len(group) < count or count < 2:
            return False
        for column in range(len(ours[0])):
            lines, held = cells.get(column, []), [line[column] for line in group]
            if not (len(lines) == count and all(map(_alike, held, lines)) or len(set(held)) == 1 and (_alike(held[0], "".join(lines)) or not held[0] and not lines)):
                return False
        at += count
    return at == len(ours)


def compare(reads: list[Read], rows: list[list[str]]) -> Compared:
    """reads: 모델이 읽은 칸(pdf_model_grid.read_table). rows: 결과의 표. 결과는 세로로 병합한 글을 행마다 되풀이하고, 가로로 병합한 칸은 첫 열에만 적는다."""
    if not reads or not rows:
        return Compared("unread")
    ours = [[key(cell) for cell in row] for row in rows]
    kept = [column for column in range(len(ours[0])) if any(row[column] for row in ours)]
    lines = [at for at, row in enumerate(ours) if any(row)]
    ours = [[ours[at][column] for column in kept] for at in lines]
    texts, starts = _spread(reads)
    once = Counter("".join(cell for at, row in enumerate(ours) for column, cell in enumerate(row) if not at or ours[at - 1][column] != cell))
    read = Counter("".join(key(read.text) for read in reads))
    if 2 * (once & read).total() < WHOLE * (once.total() + read.total()):
        return Compared("unread")
    if not ours or len(ours[0]) != len(texts[0]):
        return Compared("differs")
    if len(ours) != len(texts):
        return Compared("same" if _same_merged(ours, texts) or _lines_as_rows(ours, reads) else "differs")
    for r, (row, line) in enumerate(zip(ours, texts)):
        for c, (cell, seen) in enumerate(zip(row, line)):
            at = lines[r], kept[c]
            if cell == seen:
                continue
            if not cell and (not starts[r][c] or r == 0 and c and line[c - 1] == seen) or not seen and r and ours[r - 1][c] == cell:      # 병합을 적는 방식만 다르다
                continue
            if not _alike(cell, seen):
                return Compared("differs", at, seen)
            around = [*(line[k] for k in range(len(line)) if k != c), *(texts[k][c] for k in range(len(texts)) if k != r)]
            if len(cell) > 1 and cell in around and seen in [*(row[k] for k in range(len(row)) if k != c), *(ours[k][c] for k in range(len(ours)) if k != r)]:
                return Compared("differs", at, seen)            # 닮은 두 값이 서로의 자리에 있다
    return Compared("same")
