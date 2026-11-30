"""Docling 표 칸 손질: 가로 병합 칸은 값을 맨 왼쪽 칸에만 남기고, 시트 칸 주소로 받은 글자(체크박스 등)를 그 칸에 붙인다.

Markdown 표는 병합을 나타내지 못해 Docling은 병합 범위의 칸마다 같은 값을 쓴다. 가로 병합(B:C)이면 원본에 한 번 있는 값이
옆 칸에 한 번 더 생겨 다른 값처럼 보이고 숫자는 두 번 세어진다. 세로 병합은 행마다 반복해 둔다(각 행이 어느 구간인지 남도록).
"""


def _leading_full_width_rows(data) -> int:
    """표 맨 위에서 한 칸이 표 전체 너비를 덮는 행 수. 이 행은 lift_title_rows가 칸마다 같은 글자로 알아보고 문단으로 옮긴다."""
    rows = 0
    while True:
        cell = next((c for c in data.table_cells if c.start_row_offset_idx == rows and c.start_col_offset_idx == 0
                     and c.end_col_offset_idx >= data.num_cols and data.num_cols > 1), None)
        if cell is None or cell.end_row_offset_idx <= rows:
            return rows
        rows = cell.end_row_offset_idx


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
