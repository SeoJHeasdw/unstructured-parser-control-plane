"""글자가 놓인 자리로 칸을 정하지 못한 PDF 표를 OCR 모델에 물어 줄과 칸을 나눈다(app/pdf_model_grid.py가 글자 층과 맞춰 본다)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.adapters.docling import _render
from app.adapters.ocr import ModelOcr, ordered_map
from app.pdf_glyphs import TURNS, Glyph, box_fraction
from app.pdf_model_grid import MAX_LINES, fit
from app.pdf_page import PageText
from app.pdf_rulings import Box, Grid

MARGIN = 5.0    # 자를 때 두는 여백(PDF 포인트)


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
    out = []
    turned = (shown.direction - int(page.get_rotation() or 0) // 90) % 4
    for left, top, right, bottom in boxes:
        glyphs = [glyph for glyph in shown.glyphs if left - 1 <= glyph.middle[0] <= right + 1 and top - 1 <= glyph.middle[1] <= bottom + 1 and not glyph.text.isspace()]
        if len({round(glyph.base) for glyph in glyphs}) <= 2 * MAX_LINES:
            out.append(Unsure(box_fraction(page, TURNS[shown.direction], (left - MARGIN, top - MARGIN, right + MARGIN, bottom + MARGIN)), turned, glyphs))
    return out


def ask(ocr: ModelOcr, path: Path, asked: dict[int, list[Unsure]]) -> dict[int, list[Grid]]:
    """쪽 → 모델이 나눈 줄과 칸이 글자 층과 맞은 표의 경계."""
    def crops():
        for number, image in _render(path, sorted(asked)):
            for item in asked[number]:
                left, top, right, bottom = item.crop
                crop = image.crop((int(left * image.width), int(top * image.height), int(right * image.width) + 1, int(bottom * image.height) + 1))
                yield number, item, crop.rotate(-90 * item.turned, expand=True) if item.turned else crop

    def job(entry):
        number, item, crop = entry
        answer = ocr.table(crop, page=number)
        return number, fit(answer, item.glyphs) if answer else None

    out: dict[int, list[Grid]] = {}
    for number, grid in ordered_map(job, crops(), ocr.width):
        if grid is not None:
            out.setdefault(number, []).append(grid)
    return out
