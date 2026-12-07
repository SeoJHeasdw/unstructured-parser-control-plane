"""Read a bounded window of an original worksheet for parsing review."""
import re
from pathlib import Path

from app.adapters.base import ParserError

_CELL = re.compile(r"[A-Z]{1,3}[1-9][0-9]{0,6}")
# Excel이 한 칸에 담을 수 있는 최대 글자 수. 이보다 긴 값은 다른 프로그램이 만든 파일에서만 나온다.
CELL_LIMIT = 32_767


def worksheet_preview(path: Path, sheet: str | None, cell: str) -> dict:
    from openpyxl import load_workbook
    from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter
    from openpyxl.worksheet._read_only import ReadOnlyWorksheet

    if not _CELL.fullmatch(cell):
        raise ParserError("셀 주소를 확인해 주세요.")
    row, column = coordinate_to_tuple(cell)
    if row > 1_048_576 or column > 16_384:
        raise ParserError("셀 주소가 워크시트 범위를 벗어납니다.")
    try:
        # Excel 화면처럼 저장된 계산값(data_only)을 보이고, 수식은 칸 설명(formulas)으로 따로 준다.
        book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            sheets = [entry.title for entry in book.worksheets if isinstance(entry, ReadOnlyWorksheet)]
            hidden_sheets = {entry.title: entry.sheet_state for entry in book.worksheets
                             if isinstance(entry, ReadOnlyWorksheet) and getattr(entry, "sheet_state", "visible") != "visible"}
            if not sheets or (sheet is not None and sheet not in sheets):
                raise ParserError("워크시트를 찾을 수 없습니다.")
            title = sheet or sheets[0]
            first_row, first_col = max(1, row - 3), max(1, column - 2)
            last_row, last_col = min(1_048_576, row + 8), min(16_384, column + 4)
            from app.fidelity.prepare import symbol_view, workbook_run_cells
            from app.xlsx_format import display
            from app.xlsx_layout import SheetLayout, read_layouts
            try:
                known = read_layouts(path, {title}).get(title)
            except Exception:  # noqa: BLE001 — 열 너비·숨김을 못 읽어도 칸 값은 보인다
                known = None
            layout = known or SheetLayout()
            try:
                run_texts = workbook_run_cells(path, {title}).get(title, {})
            except Exception:  # noqa: BLE001 — 기호 글꼴·첨자 표기는 보조다
                run_texts = {}
            values = book[title].iter_rows(min_row=first_row, max_row=last_row, min_col=first_col, max_col=last_col)
            rows, cut = [], []
            for r, cells in enumerate(values):
                texts = []
                for c, item in enumerate(cells):
                    value = getattr(item, "value", None)
                    if isinstance(value, bool) and (first_row + r, first_col + c) in layout.checkbox_cells:
                        text = "☑" if value else "☐"  # 칸 안 체크박스
                    elif isinstance(value, str):
                        try:
                            font = item.font.name
                        except Exception:  # noqa: BLE001 — 서식이 없는 칸
                            font = None
                        text = symbol_view(value, font, run_texts.get((first_row + r, first_col + c)))
                    elif value is not None:
                        text = display(value, getattr(item, "number_format", None)) or str(value)
                    else:
                        text = ""
                    if len(text) > CELL_LIMIT:
                        cut.append([r, c, len(text)])
                        text = text[:CELL_LIMIT]
                    texts.append(text)
                rows.append(texts)
            rows.extend([[""] * (last_col - first_col + 1) for _ in range(last_row - first_row + 1 - len(rows))])
            formulas = _formulas(path, title, first_row, last_row, first_col, last_col)
        finally:
            book.close()
        from app.xlsx_controls import control_texts, read_controls, read_text_boxes
        try:
            controls, _ = read_controls(path, {title: layout})
            boxes = read_text_boxes(path, {title: layout}).get(title, {})
        except Exception:  # noqa: BLE001 — 체크박스·글상자는 보조 글자다
            controls, boxes = {}, {}
        marks = control_texts(controls.get(title, []))
        for place, text in boxes.items():
            marks[place] = f"{marks[place]} {text}" if place in marks else text
        for (row_number, column_number), mark in marks.items():
            if first_row <= row_number <= last_row and first_col <= column_number <= last_col:
                old = rows[row_number - first_row][column_number - first_col]
                rows[row_number - first_row][column_number - first_col] = f"{old} {mark}" if old.strip() else mark
        span = range(first_col, last_col + 1)
        widths = [layout.shown_col_px(column) for column in span] if known else None
        merges = []
        for top, left, bottom, right in layout.merges:
            if bottom < first_row or top > last_row or right < first_col or left > last_col:
                continue
            top, left = max(top, first_row), max(left, first_col)
            bottom, right = min(bottom, last_row), min(right, last_col)
            if (bottom - top) or (right - left):
                merges.append([top - first_row, left - first_col, bottom - top + 1, right - left + 1])
        return {"kind": "sheet", "sheets": sheets, "hidden_sheets": hidden_sheets, "sheet": title, "first_row": first_row, "cell": cell,
                "columns": [get_column_letter(index) for index in range(first_col, last_col + 1)], "rows": rows,
                "widths": widths, "hidden": [column in layout.hidden_cols or column in layout.folded_cols for column in span] if known else None,
                "hidden_rows": [row in layout.hidden_rows or row in layout.folded_rows or row in layout.filtered_rows
                                for row in range(first_row, last_row + 1)] if known else None,
                "merges": merges, "cut": cut,
                "formulas": [[r, c, formula, rows[r][c] == ""] for r, c, formula in formulas]}
    except ParserError:
        raise
    except Exception as exc:
        raise ParserError("원본 워크시트를 읽을 수 없습니다.") from exc


def _formulas(path: Path, title: str, first_row: int, last_row: int, first_col: int, last_col: int) -> list[tuple[int, int, str]]:
    """창 안 수식 칸 [(창 안 행, 창 안 열, '=수식')]. 읽지 못하면 빈 목록(값은 그대로 보인다)."""
    from openpyxl import load_workbook
    try:
        book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    except Exception:  # noqa: BLE001 — 수식은 보조 설명이다
        return []
    try:
        found = []
        for r, cells in enumerate(book[title].iter_rows(min_row=first_row, max_row=last_row, min_col=first_col,
                                                        max_col=last_col, values_only=True)):
            for c, value in enumerate(cells):
                if isinstance(value, str) and value.startswith("=") and len(value) > 1:
                    found.append((r, c, value[:500]))
        return found
    except Exception:  # noqa: BLE001
        return []
    finally:
        book.close()

