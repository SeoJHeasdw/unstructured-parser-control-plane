"""화면에서는 줄과 열을 맞춰 놓은 표인데 결과에는 표로 적지 않은 자리를 찾는다. 파서가 표로 보았는지를 묻지 않는다.

세 줄 넘게 이어지고, 줄마다 넓게 떨어진 토막이 셋 이상이고, 토막들이 위아래로 같은 열에 놓인 곳만 표로 본다.
"""
from __future__ import annotations

from app.witness import Tally
from app.witness.pdf_order import Piece, pieces
from app.witness.pdf_place import Page, aligned, bare, joined, level

LEAST_ROWS = 3
LEAST_COLUMNS = 3


def _lines(page: Page) -> list[list[Piece]]:
    """화면의 줄마다 왼쪽부터 놓인 토막."""
    out: list[list[Piece]] = []
    for piece in sorted(pieces(page), key=lambda piece: (piece.box[1] + piece.box[3]) / 2):
        if out and all(level(piece.box, other.box) for other in out[-1]):
            out[-1].append(piece)
        else:
            out.append([piece])
    return [sorted(line, key=lambda piece: piece.box[0]) for line in out]


def _runs(lines: list[list[Piece]]) -> list[list[list[Piece]]]:
    """같은 수의 토막이 같은 열에 놓인 이어진 줄들."""
    out: list[list[list[Piece]]] = []
    for line in lines:
        above = out[-1][-1] if out else None
        near = above is not None and len(line) == len(above) and line[0].box[1] - above[0].box[3] < 2.5 * above[0].height
        if len(line) >= LEAST_COLUMNS and near and all(aligned(a.box, b.box) for a, b in zip(above, line)):
            out[-1].append(line)
        else:
            out.append([line])
    return [run for run in out if len(run) >= LEAST_ROWS and len(run[0]) >= LEAST_COLUMNS]


def _contents(run: list[list[Piece]]) -> bool:
    """목차: 마지막 토막이 줄어들지 않는 쪽 번호이고 가운데는 제목이다."""
    ends = [line[-1].text for line in run]
    titles = sum(sum(map(str.isalpha, line[-2].text)) >= 4 for line in run)
    pages = [int(text) for text in ends if text.isdigit() and len(text) <= 4]
    return len(pages) >= 0.8 * len(run) and titles >= 0.8 * len(run) and pages == sorted(pages)


def check_flat(page: Page, sheet, unit, view, lines: list[int], result: list, tally: Tally) -> list[dict]:
    from app.verify_rules import finding
    from app.witness.pdf_sight import share_of
    out = []
    cells = {bare(text) for row in result for text in row.columns if text}
    inside = "\n".join(cells)
    body = {n: bare(page.key(view.plain[n])) for n in lines if not view.raw[n - 1].lstrip().startswith("|")}
    for run in _runs(_lines(page)):
        if _contents(run):
            continue
        flat = []                                           # (줄, 그 줄의 토막을 이어 적은 결과 줄)
        for line in run:
            if sum(piece.text in inside for piece in line) >= 2:
                continue                                    # 결과의 표에 있는 행
            whole = "".join(piece.text for piece in line)
            if (at := next((n for n, text in body.items() if whole in text), None)) is not None:
                flat.append((line, at))
        if len(flat) < LEAST_ROWS:
            continue
        count = sum(len(line) for line, _ in flat)
        values = [piece.text for line, _ in flat for piece in line[1:]]
        if 2 * sum(any(map(str.isdigit, text)) for text in values) <= len(values):       # 이름을 줄 맞춰 놓은 목록일 수 있다
            tally.skip("표로 적지 않은 줄 맞춘 글", count)
            continue
        tally.conflict += count
        first, last = flat[0], flat[-1]
        entry = finding(unit, "medium", "table_layout", f"원본 화면에서는 {len(flat)}줄 {len(run[0])}열로 맞춰 놓은 표인데 결과에는 글줄로 이어 적었습니다('{first[0][0].text[:24]}'). 어느 값이 어느 열의 것인지 원본에서 확인하세요.",
                        ref=f"{unit.label} 표", line=first[1], line_end=last[1], source=" | ".join(piece.text for piece in first[0])[:300], source_hit=first[0][0].text[:60], result=view.text_at(first[1]))
        entry["bbox"] = share_of(joined(piece.box for line, _ in flat for piece in line), sheet)
        out.append(entry)
    return out
