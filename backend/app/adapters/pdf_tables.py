"""PDF 표의 줄과 칸을 OCR 모델에 묻는다. 글자는 늘 글자 층의 것을 쓴다(app/pdf_model_grid.py가 모델의 답을 글자 층과 맞춰 본다).

- ask: 글자가 놓인 자리로 칸을 정하지 못한 표.
- look_again: 칸으로 나누었지만 쪽 그림으로 확인하지 못했거나 어긋난 표(파싱 설정 pdf_model_tables). 모델대로 나눈 표가 화면과 더 잘 맞을 때만 바꾼다.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from app.adapters.docling import _render
from app.adapters.ocr import ModelOcr, ordered_map
from app.pdf_glyphs import TURNS, Glyph, box_fraction
from app.pdf_model_grid import MAX_LINES, fit, read_table
from app.pdf_model_rows import INNER, compare
from app.pdf_page import PageText
from app.pdf_rulings import Box, Grid
from app.witness.pdf_tables import PageTables, Standing

MARGIN = 5.0    # 자를 때 두는 여백(PDF 포인트)
MOST_CELLS = 450    # 이보다 큰 표는 답이 출력 한도(8,192토큰)에서 끊긴다


@dataclass
class Unsure:
    """모델에 물을 표 하나."""
    crop: list[float]       # 쪽 그림에 대한 비율(왼쪽, 위, 오른쪽, 아래)
    turned: int             # 글이 바로 서게 시계 방향으로 돌릴 횟수(90도씩)
    glyphs: list[Glyph]


def _meet(a: Box, b: Box, slack: float = 0.0) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] - slack < b[3] and b[1] - slack < a[3]


def _union(a: Box, b: Box) -> Box:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def unsure(page, shown: PageText) -> list[Unsure]:
    """쪽에서 칸을 정하지 못한 자리마다, 걸친 표까지 넓힌 상자와 그 안의 글자."""
    boxes: list[Box] = []
    for doubt in shown.doubts:
        if doubt.ready or doubt.kind in ("formula", "drawing", "tinted"):
            continue
        box = doubt.box
        for table in shown.tables:
            if _meet(table.box, box, 1.5 * (box[3] - box[1]) if doubt.kind == "edge" else 0.0):
                box = _union(box, table.box)
        for other in [other for other in boxes if _meet(other, box)]:
            boxes.remove(other)
            box = _union(box, other)
        boxes.append(box)
    return [item for box in boxes if (item := _cut(page, shown, box)) is not None]


def _cut(page, shown: PageText, box: Box) -> Unsure | None:
    """그 상자를 모델에 보일 자리와 글자. 줄이 너무 많으면 None."""
    left, top, right, bottom = box
    glyphs = [glyph for glyph in shown.glyphs if left - 1 <= glyph.middle[0] <= right + 1 and top - 1 <= glyph.middle[1] <= bottom + 1 and not glyph.text.isspace()]
    if len({round(glyph.base) for glyph in glyphs}) > 2 * MAX_LINES:
        return None
    turned = (shown.direction - int(page.get_rotation() or 0) // 90) % 4
    return Unsure(box_fraction(page, TURNS[shown.direction], (left - MARGIN, top - MARGIN, right + MARGIN, bottom + MARGIN)), turned, glyphs)


def _answers(ocr: ModelOcr, path: Path, asked: dict[int, list[Unsure]]) -> Iterator[tuple[int, Unsure, str]]:
    """(쪽, 물은 표, 모델의 답). 답을 받지 못했으면 빈 글."""
    def crops():
        for number, image in _render(path, sorted(asked)):
            for item in asked[number]:
                left, top, right, bottom = item.crop
                crop = image.crop((int(left * image.width), int(top * image.height), int(right * image.width) + 1, int(bottom * image.height) + 1))
                yield number, item, crop.rotate(-90 * item.turned, expand=True) if item.turned else crop

    def job(entry):
        number, item, crop = entry
        return number, item, ocr.table(crop, page=number)

    return ordered_map(job, crops(), ocr.width)


def ask(ocr: ModelOcr, path: Path, asked: dict[int, list[Unsure]]) -> dict[int, list[Grid]]:
    """쪽 → 모델이 나눈 줄과 칸이 글자 층과 맞은 표의 경계."""
    out: dict[int, list[Grid]] = {}
    for number, item, answer in _answers(ocr, path, asked):
        if answer and (grid := fit(answer, item.glyphs)) is not None:
            out.setdefault(number, []).append(grid)
    return out


# ---------------------------------------------------------------- 확인하지 못한 표를 다시 보기

@dataclass
class Weak(Unsure):
    """쪽 그림으로 확인하지 못했거나 어긋난 표."""
    rows: list[list[str]] = field(default_factory=list)
    standing: Standing | None = None


@dataclass
class Looked:
    """다시 본 결과. grids: 쪽 → 새로 따른 경계. checks: 쪽 → 물은 표의 수와 모델과 달라 사람이 볼 표(실행의 판정 근거에 남긴다)."""
    grids: dict[int, list[Grid]] = field(default_factory=dict)
    checks: dict[int, dict] = field(default_factory=dict)

    def count(self, number: int, state: str) -> None:
        held = self.checks.setdefault(number, {})
        held[state] = held.get(state, 0) + 1


def _repeats(table, head) -> bool:
    """앞에서 본 표와 같은 자리, 같은 모양이고 글도 절반 넘게 같은지."""
    if len(table.rows) != len(head.rows) or len(table.rows[0]) != len(head.rows[0]) or any(abs(a - b) > 2 for a, b in zip(table.box, head.box)):
        return False
    pairs = [(a, b) for row, other in zip(table.rows, head.rows) for a, b in zip(row, other) if a or b]
    return 2 * sum(a == b for a, b in pairs) > len(pairs)


def look_again(ocr: ModelOcr, path: Path, pages: list[int], read: Callable, write: Callable, known: dict[int, list[Grid]]) -> Looked:
    """pages: 표가 있는 쪽. read(쪽 객체, 글자 층, 경계들) → PageText. write(표) → Markdown. known: 이미 모델을 따른 경계."""
    import pypdfium2 as pdfium
    out = Looked()

    def opened(pdf, number: int, grids: list[Grid]) -> tuple[PageText, Callable]:
        """그 경계로 읽은 쪽과, 표가 화면과 얼마나 맞는지 재는 함수."""
        page = pdf[number - 1]
        textpage = page.get_textpage()
        try:
            shown = read(page, textpage, grids)
            sight = PageTables(page, textpage) if shown.tables else None
            shares = {table.box: box_fraction(page, TURNS[shown.direction], table.box) for table in shown.tables}
        finally:
            textpage.close()
            page.close()
        return shown, lambda table: sight.standing(write(table), shares[table.box])

    asked: dict[int, list[Unsure]] = {}
    heads: list = []                        # 이미 물을 표. 쪽마다 되풀이하는 머리글 표는 한 번만 묻는다
    with pdfium.PdfDocument(path) as pdf:
        for number in pages:
            grids = known.get(number, [])
            shown, standing = opened(pdf, number, grids)
            for table in shown.tables:
                if any(table.box == grid.box for grid in grids) or any(INNER in cell for row in table.rows for cell in row):
                    continue
                seen = standing(table)
                if seen is None or not seen.weak or any(_repeats(table, head) for head in heads):
                    continue
                if len(table.rows) * len(table.rows[0]) > MOST_CELLS:
                    out.count(number, "large")
                    continue
                heads.append(table)
                page = pdf[number - 1]
                try:
                    item = _cut(page, shown, table.box)
                finally:
                    page.close()
                if item is not None:
                    asked.setdefault(number, []).append(Weak(item.crop, item.turned, item.glyphs, table.rows, seen))
        for number, item, answer in _answers(ocr, path, asked) if asked else ():
            reads = read_table(answer) if answer else None
            compared = compare(reads[0], item.rows) if reads else None
            if compared is None or compared.state != "differs":
                out.count(number, compared.state if compared else "unread")
                continue
            if (grid := fit(answer, item.glyphs)) is not None:
                shown, standing = opened(pdf, number, [*known.get(number, []), *out.grids.get(number, []), grid])
                table = next((table for table in shown.tables if table.box == grid.box), None)
                if table is not None and (seen := standing(table)) is not None and seen.better_than(item.standing):
                    out.grids.setdefault(number, []).append(grid)
                    out.count(number, "used")
                    continue
            row = item.rows[compared.at[0]] if compared.at else next(row for row in item.rows if any(row))
            out.count(number, "differs")
            out.checks[number].setdefault("tables", []).append({"bbox": [round(value, 4) for value in item.crop], "row": row, "seen": compared.seen[:60],
                                                                "cell": item.rows[compared.at[0]][compared.at[1]][:60] if compared.at else ""})
    return out
