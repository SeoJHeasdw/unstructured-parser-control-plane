"""Docling 표 칸 손질: 가로 병합 칸은 값을 맨 왼쪽 칸에만 남기고, 시트 칸 주소로 받은 글자(체크박스 등)를 그 칸에 붙이고,
취소선을 표시하고, 정책에 따라 숨긴 행·열을 뺀다.

Markdown 표는 병합을 나타내지 못해 Docling은 병합 범위의 칸마다 같은 값을 쓴다. 가로 병합(B:C)이면 원본에 한 번 있는 값이
옆 칸에 한 번 더 생겨 다른 값처럼 보이고 숫자는 두 번 세어진다. 세로 병합은 행마다 반복해 둔다(각 행이 어느 구간인지 남도록).
"""
import re


def _leading_full_width_rows(data) -> int:
    """표 맨 위에서 한 칸이 표 전체 너비를 덮는 행 수. 이 행은 lift_title_rows가 칸마다 같은 글자로 알아보고 문단으로 옮긴다."""
    rows = 0
    while True:
        cell = next((c for c in data.table_cells if c.start_row_offset_idx == rows and c.start_col_offset_idx == 0
                     and c.end_col_offset_idx >= data.num_cols and data.num_cols > 1), None)
        if cell is None or cell.end_row_offset_idx <= rows:
            return rows
        rows = cell.end_row_offset_idx


_TITLES = 8          # 표 위 제목·안내로 볼 행 수
_LETTER = re.compile(r"[^\W\d_]")


def _lone_titles(data, start: int) -> list[str]:
    """start 행부터 한 칸에만 글이 있는 행들의 글. 바로 아래가 머리글로 보이는 행(칸 대부분이 찼고 모두 글)일 때만 준다.
    병합하지 않고 A1에만 적은 제목을 그대로 두면 제목이 표의 머리글이 되고 진짜 머리글은 데이터 행이 된다."""
    grid = [[" ".join((cell.text or "").split()) for cell in row] for row in data.grid[start:start + _TITLES + 1]]
    titles = []
    for row in grid:
        filled = [text for text in row if text]
        if len(filled) != 1:
            break
        titles.append(filled[0])
    if not titles or len(titles) >= len(grid) or start + len(titles) + 1 >= data.num_rows or data.num_cols < 3:
        return []
    head = [text for text in grid[len(titles)] if text]
    used = sum(1 for column in range(data.num_cols) if any((row[column].text or "").strip() for row in data.grid[start + len(titles):]))
    return titles if len(head) >= max(3, 0.6 * used) and all(_LETTER.search(text) for text in head) else []


def leading_titles(document, sheets: bool = False) -> list[list[str | None]]:
    """Markdown에 나오는 표 순서대로, 표가 아니라 문단인 맨 위 행의 글: 전체 너비 병합 칸(여러 행에 걸치면 둘째 행부터 None)과 한 칸뿐인 표의 글.
    sheets: 통합문서면 병합하지 않은 제목 행도 본다. 그런 행이 없는 표는 빈 목록."""
    from docling_core.types.doc.document import TableItem

    found = []
    for item, _ in document.iterate_items():
        data = getattr(item, "data", None) if isinstance(item, TableItem) else None
        if data is None or not data.table_cells:
            continue
        if data.num_rows == data.num_cols == 1:
            found.append([data.table_cells[0].text] if data.table_cells[0].text.strip() else [])
            continue
        found.append([])
        for row in range(_leading_full_width_rows(data)):
            cell = next(c for c in data.table_cells if c.start_col_offset_idx == 0 and c.start_row_offset_idx <= row < c.end_row_offset_idx)
            found[-1].append(cell.text if cell.start_row_offset_idx == row else None)
        if sheets:
            found[-1] += _lone_titles(data, len(found[-1]))
    return found


def blank_column_spans(document) -> int:
    """가로로 병합된 칸을 맨 왼쪽 칸(값)과 빈 칸으로 나눈다. 나눈 병합 칸 수를 돌려준다."""
    from docling_core.types.doc.document import TableCell

    changed = 0
    for table in getattr(document, "tables", None) or []:
        data = getattr(table, "data", None)
        if data is None or not data.table_cells:
            continue
        leading = _leading_full_width_rows(data)
        cells, split = [], 0
        for cell in data.table_cells:
            first = cell.start_col_offset_idx
            if cell.end_col_offset_idx - first <= 1 or cell.start_row_offset_idx < leading:
                cells.append(cell)
                continue
            cells.append(cell.model_copy(update={"end_col_offset_idx": first + 1, "col_span": 1}))
            for column in range(first + 1, cell.end_col_offset_idx):
                cells.append(TableCell(text="", row_span=cell.row_span, col_span=1,
                                       start_row_offset_idx=cell.start_row_offset_idx, end_row_offset_idx=cell.end_row_offset_idx,
                                       start_col_offset_idx=column, end_col_offset_idx=column + 1,
                                       column_header=cell.column_header, row_header=cell.row_header, row_section=cell.row_section))
            split += 1
        if split:
            data.table_cells = cells
            changed += split
    return changed


def _sheet_origin(document, table) -> tuple[str, int, int] | None:
    """XLSX 표가 놓인 (시트 이름, 첫 행, 첫 열)(0부터). Docling은 표 위치를 시트 칸 좌표로 남긴다."""
    if len(table.prov) != 1 or table.parent is None:
        return None
    sheet = table.parent.resolve(document)
    box = table.prov[0].bbox
    if getattr(sheet, "label", None) != "sheet" or not sheet.name or box.coord_origin != "TOPLEFT":
        return None
    if not all(float(value).is_integer() for value in (box.l, box.t)):
        return None
    return sheet.name, int(box.t), int(box.l)


def place_cell_texts(document, texts: dict[str, dict[tuple[int, int], str]]) -> dict[str, dict[tuple[int, int], str]]:
    """{시트: {(행, 열)(1부터): 글자}}를 그 칸이 든 Docling 표 칸 끝에 붙인다. 어느 표에도 들지 않은 것을 돌려준다."""
    from docling_core.types.doc.document import TableCell

    left = {sheet: dict(cells) for sheet, cells in texts.items() if cells}
    for table in getattr(document, "tables", None) or []:
        origin = _sheet_origin(document, table)
        if origin is None or not left.get(origin[0]):
            continue
        sheet, top, first = origin
        data = table.data
        for (row, column), text in list(left[sheet].items()):
            r, c = row - 1 - top, column - 1 - first
            if not (0 <= r < data.num_rows and 0 <= c < data.num_cols):
                continue
            cell = next((cell for cell in data.table_cells if cell.start_row_offset_idx <= r < cell.end_row_offset_idx
                         and cell.start_col_offset_idx <= c < cell.end_col_offset_idx), None)
            if cell is None:
                data.table_cells.append(TableCell(text=text, row_span=1, col_span=1, start_row_offset_idx=r, end_row_offset_idx=r + 1,
                                                  start_col_offset_idx=c, end_col_offset_idx=c + 1))
            else:
                cell.text = f"{cell.text} {text}" if cell.text.strip() else text
            del left[sheet][(row, column)]
    return {sheet: cells for sheet, cells in left.items() if cells}


def _cell_of(data, r: int, c: int):
    return next((cell for cell in data.table_cells if cell.start_row_offset_idx <= r < cell.end_row_offset_idx
                 and cell.start_col_offset_idx <= c < cell.end_col_offset_idx), None)


def replace_cell_texts(document, texts: dict[str, dict[tuple[int, int], str]]) -> int:
    """{시트: {(행, 열): 글자}}로 그 칸 글자를 바꾼다(칸 안 체크박스의 True/False → ☑/☐, 칸 안 그림 → '[그림 B2]'). 바꾼 칸 수."""
    from docling_core.types.doc.document import TableCell

    changed, doomed = 0, []
    for table in getattr(document, "tables", None) or []:
        origin = _sheet_origin(document, table)
        if origin is None or not texts.get(origin[0]):
            continue
        sheet, top, first = origin
        for (row, column), text in texts[sheet].items():
            cell = _cell_of(table.data, row - 1 - top, column - 1 - first)
            if cell is None or type(cell) is TableCell and cell.text == text:
                continue
            if type(cell) is TableCell:
                cell.text = text
            else:  # 그림을 담은 칸은 글자 대신 담은 항목을 내보낸다
                plain = TableCell(**{**{name: getattr(cell, name) for name in TableCell.model_fields}, "text": text})
                table.data.table_cells[next(i for i, item in enumerate(table.data.table_cells) if item is cell)] = plain
                doomed.append(cell.ref.resolve(document))
            changed += 1
    if doomed:  # 칸에서 떼어 낸 항목이 표 밖의 그림으로 다시 나오지 않게
        document.delete_items(node_items=doomed)
    return changed


def strike(value: str) -> str:
    """앞뒤 공백을 뺀 글에 취소선 표시(~~)."""
    core = value.strip()
    start = value.index(core) if core else 0
    return f"{value[:start]}~~{core}~~{value[start + len(core):]}" if core else value


def struck_text(text: str, pieces: list[tuple[str, bool]] | None) -> str | None:
    """취소선 그은 글을 '~~글~~'로 적은 칸 글. 칸 글과 묶음의 글이 다르면(파서가 다르게 적은 칸) None."""
    if pieces is None:
        return strike(text) if text.strip() else None
    if " ".join("".join(piece for piece, _ in pieces).split()) != " ".join(text.split()):
        return None
    joined: list[tuple[str, bool]] = []
    for value, struck in pieces:
        if joined and joined[-1][1] == struck:
            joined[-1] = (joined[-1][0] + value, struck)
        else:
            joined.append((value, struck))
    return "".join(strike(value) if struck else value for value, struck in joined)


def mark_struck_cells(document, struck) -> int:
    """{시트: {(행, 열): 글 묶음}}(xlsx_strikes.struck_cells)의 칸 글에 취소선 표시를 넣는다. 표시한 칸 수."""
    marked = 0
    for table in getattr(document, "tables", None) or []:
        origin = _sheet_origin(document, table)
        if origin is None or not struck.get(origin[0]):
            continue
        sheet, top, first = origin
        for cell in table.data.table_cells:
            place = (top + cell.start_row_offset_idx + 1, first + cell.start_col_offset_idx + 1)
            if place in struck[sheet] and (text := struck_text(cell.text, struck[sheet][place])) is not None:
                cell.text = text
                marked += 1
    for item in getattr(document, "texts", None) or []:
        sheet = item.parent.resolve(document) if item.parent is not None else None
        if getattr(sheet, "label", None) != "sheet" or len(getattr(item, "prov", None) or []) != 1 or not struck.get(sheet.name):
            continue
        place = (int(item.prov[0].bbox.t) + 1, int(item.prov[0].bbox.l) + 1)
        if place in struck[sheet.name] and (text := struck_text(item.text, struck[sheet.name][place])) is not None:
            item.text = text
            marked += 1
    return marked


def _kept_span(start: int, end: int, index: dict[int, int]) -> tuple[int, int] | None:
    kept = [index[i] for i in range(start, end) if i in index]
    return (min(kept), max(kept) + 1) if kept else None


def drop_hidden(document, excluded: dict[str, tuple[set[int], set[int]]]):
    """{시트: (숨긴 행, 숨긴 열)}(1부터)의 칸을 표와 표 밖 글에서 뺀다.
    (표마다 남은 시트 행·열 {표 참조: (행 목록, 열 목록)}, 뺀 값 있는 칸 수, 지운 항목 수)."""
    maps: dict[str, tuple[list[int], list[int]]] = {}
    dropped_values = 0
    doomed = []
    for table in getattr(document, "tables", None) or []:
        origin = _sheet_origin(document, table)
        if origin is None or origin[0] not in excluded:
            continue
        sheet, top, first = origin
        rows_hidden, cols_hidden = excluded[sheet]
        data = table.data
        rows = [top + i + 1 for i in range(data.num_rows)]
        cols = [first + j + 1 for j in range(data.num_cols)]
        keep_rows = [i for i, row in enumerate(rows) if row not in rows_hidden]
        keep_cols = [j for j, col in enumerate(cols) if col not in cols_hidden]
        if len(keep_rows) == data.num_rows and len(keep_cols) == data.num_cols:
            continue
        row_index = {old: new for new, old in enumerate(keep_rows)}
        col_index = {old: new for new, old in enumerate(keep_cols)}
        cells = []
        for cell in data.table_cells:
            row_span = _kept_span(cell.start_row_offset_idx, cell.end_row_offset_idx, row_index)
            col_span = _kept_span(cell.start_col_offset_idx, cell.end_col_offset_idx, col_index)
            if row_span is None or col_span is None:
                dropped_values += bool(cell.text.strip())
                continue
            cells.append(cell.model_copy(update={
                "start_row_offset_idx": row_span[0], "end_row_offset_idx": row_span[1], "row_span": row_span[1] - row_span[0],
                "start_col_offset_idx": col_span[0], "end_col_offset_idx": col_span[1], "col_span": col_span[1] - col_span[0]}))
        if not keep_rows or not keep_cols:
            doomed.append(table)
            continue
        data.table_cells = cells
        data.num_rows, data.num_cols = len(keep_rows), len(keep_cols)
        maps[table.self_ref] = ([rows[i] for i in keep_rows], [cols[j] for j in keep_cols])
    for item in getattr(document, "texts", None) or []:
        if len(getattr(item, "prov", None) or []) != 1 or item.parent is None:
            continue
        sheet = item.parent.resolve(document)
        if getattr(sheet, "label", None) != "sheet" or sheet.name not in excluded:
            continue
        box = item.prov[0].bbox
        if box.coord_origin != "TOPLEFT" or not float(box.t).is_integer() or not float(box.l).is_integer():
            continue
        rows_hidden, cols_hidden = excluded[sheet.name]
        if int(box.t) + 1 in rows_hidden or int(box.l) + 1 in cols_hidden:
            dropped_values += bool((item.text or "").strip())
            doomed.append(item)
    if doomed:
        document.delete_items(node_items=doomed)
    return maps, dropped_values, len(doomed)

