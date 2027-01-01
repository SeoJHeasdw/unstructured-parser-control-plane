"""스캔 PDF 표의 빈칸과 글자 자국이 있는 칸을 결과 표와 견준다."""
from __future__ import annotations

from app.verify_rules import finding
from app.verify_rules.normalize import cell_texts
from app.witness import Tally
from app.witness.rows import Shown, tables


def _filled(image, box) -> bool | None:
    left, top, right, bottom = map(round, box)
    if right - left < 24 or bottom - top < 20:
        return None
    # 선과 압축 자국이 남는 가장자리 5화소(보통 배율에서 2.5pt)는 빼고 본다.
    inner = image.crop((left + 5, top + 5, right - 5, bottom - 5))
    if inner.getextrema()[0] >= 215:
        return False
    ink = inner.point([255 if p < 155 else 0 for p in range(256)])
    area = ink.getbbox()
    if not area:
        return None
    x, y, end, base = area
    if x == 0 or y == 0 or end == ink.width or base == ink.height:
        return None
    width, height = end - x, base - y
    if 8 <= height <= 70 and width >= 0.8 * height and 0.08 <= ink.histogram()[255] / (width * height) <= 0.65:
        return True
    return None


def check_cells(image, unit, view, rows: list[Shown], tally: Tally) -> list[dict]:
    from app.witness.pdf_sight import grids
    if not rows:
        return []
    count = sum(len(row.columns) for row in rows)
    if len(rows) < 3 or len(tables(view.raw, rows)) != 1 or count > 4000:
        tally.skip("결과 표를 하나로 맞추기 어려움", count)
        return []
    found = grids(image.point([0 if p < 170 else 255 for p in range(256)]))
    if len(found) != 1:
        tally.skip("그림에서 선으로 나뉜 표를 하나로 정하지 못함", count)
        return []
    grid = found[0]
    if len(grid.cells) != len(rows) or any(len(row.columns) != len(grid.xs) - 1 for row in rows):
        tally.skip("그림과 결과의 행·열 수가 다름", count)
        return []
    if len({slot for line in grid.cells for slot in line}) != count:
        tally.skip("병합한 칸이 있는 표", count)
        return []
    out = []
    for r, row in enumerate(rows):
        for c, value in enumerate(cell_texts(view.raw[row.line - 1])):
            box = grid.xs[c], grid.ys[r], grid.xs[c + 1], grid.ys[r + 1]
            filled = _filled(image, box)
            if filled is None or value and not any(map(str.isalnum, value)):
                tally.skip("글자 자국과 기호·배경을 구분하기 어려움")
            elif filled == bool(value):
                tally.agreed += 1
            else:
                tally.conflict += 1
                where = f"{r + 1}행 {c + 1}열"
                detail = "그림에 글자 자국이 있지만 결과는 빈칸입니다." if filled else f"그림은 빈칸인데 결과에 ‘{value[:60]}’이 있습니다."
                entry = finding(unit, "high" if any(map(str.isdigit, value)) else "medium", "scan_cell",
                                f"스캔 표 {where}은 {detail} 원본에서 옆 칸으로 값이 밀렸는지 확인하세요.",
                                ref=f"{unit.label} 표 {where}", line=row.line, result=view.text_at(row.line), result_hit=value[:60])
                entry["bbox"] = [v / size for v, size in zip(box, image.size * 2)]
                out.append(entry)
    return out
