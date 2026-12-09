"""Read a bounded window of an original worksheet for parsing review."""
import re
from pathlib import Path

from app.adapters.base import ParserError

_CELL = re.compile(r"[A-Z]{1,3}[1-9][0-9]{0,6}")
# Excel이 한 칸에 담을 수 있는 최대 글자 수. 이보다 긴 값은 다른 프로그램이 만든 파일에서만 나온다.
CELL_LIMIT = 32_767
CELL_PICTURE = "[그림]"  # 칸 안 그림(Excel 365 '셀에 배치')을 둔 칸
# Excel 가로 맞춤 → 화면 맞춤. 선택 영역의 가운데(centerContinuous)·균등 분할은 그 칸의 가운데로, 채우기는 왼쪽으로 그린다.
_HORIZONTAL = {"left": "left", "center": "center", "centerContinuous": "center", "right": "right", "justify": "justify",
               "distributed": "center", "fill": "left"}
_VERTICAL = {"top": "top", "center": "middle", "bottom": "bottom", "justify": "middle", "distributed": "middle"}


def cell_alignment(item) -> tuple[str | None, str | None]:
    """칸의 (가로, 세로) 화면 맞춤. 가로 '일반'은 Excel처럼 숫자·날짜는 오른쪽, 참·거짓·오류는 가운데, 글은 왼쪽(None)."""
    alignment = getattr(item, "alignment", None)
    horizontal = _HORIZONTAL.get(getattr(alignment, "horizontal", None) or "")
    if horizontal is None:
        kind = getattr(item, "data_type", None)
        if kind in ("b", "e"):
            horizontal = "center"
        elif kind in ("n", "d") and getattr(item, "value", None) is not None:
            horizontal = "right"
    return (None if horizontal == "left" else horizontal), _VERTICAL.get(getattr(alignment, "vertical", None) or "")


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
            def shown(item, row_number: int, column_number: int) -> str:
                if (row_number, column_number) in layout.pictures:
                    return CELL_PICTURE
                value = getattr(item, "value", None)
                if isinstance(value, bool) and (row_number, column_number) in layout.checkbox_cells:
                    return "☑" if value else "☐"  # 칸 안 체크박스
                if isinstance(value, str):
                    try:
                        font = item.font.name
                    except Exception:  # noqa: BLE001 — 서식이 없는 칸
                        font = None
                    return symbol_view(value, font, run_texts.get((row_number, column_number)))
                return (display(value, getattr(item, "number_format", None)) or str(value)) if value is not None else ""

            values = book[title].iter_rows(min_row=first_row, max_row=last_row, min_col=first_col, max_col=last_col)
            rows, blank_results, aligned = [], set(), {}
            for r, cells in enumerate(values):
                rows.append([shown(item, first_row + r, first_col + c) for c, item in enumerate(cells)])
                for c, item in enumerate(cells):
                    if any(found := cell_alignment(item)):
                        aligned[(r, c)] = found
                # 빈 글을 낸 수식의 저장된 계산값(t="str", 빈 <v>)
                blank_results.update((r, c) for c, item in enumerate(cells) if getattr(item, "data_type", None) == "str")
            rows.extend([[""] * (last_col - first_col + 1) for _ in range(last_row - first_row + 1 - len(rows))])
            merges = []
            for top, left, bottom, right in layout.merges:
                if bottom < first_row or top > last_row or right < first_col or left > last_col:
                    continue
                inner_top, inner_left = max(top, first_row), max(left, first_col)
                inner_bottom, inner_right = min(bottom, last_row), min(right, last_col)
                place = (inner_top - first_row, inner_left - first_col)
                if (top, left) != (inner_top, inner_left):  # 값이 있는 첫 칸이 창 밖: 창 안에 보이는 병합 부분에 그 값을 둔다
                    origin = next(book[title].iter_rows(min_row=top, max_row=top, min_col=left, max_col=left), ())
                    rows[place[0]][place[1]] = shown(origin[0], top, left) if origin else ""
                    aligned[place] = cell_alignment(origin[0]) if origin else (None, None)
                horizontal, vertical = aligned.get(place, (None, None))
                aligned[place] = (horizontal, vertical or "bottom")  # Excel 세로 맞춤 기본값은 아래(병합으로 높아진 칸에서 보인다)
                if (inner_bottom - inner_top) or (inner_right - inner_left) or (top, left) != (inner_top, inner_left):
                    merges.append([inner_top - first_row, inner_left - first_col, inner_bottom - inner_top + 1, inner_right - inner_left + 1,
                                   f"{get_column_letter(left)}{top}:{get_column_letter(right)}{bottom}"])
            cut = []
            for r, texts in enumerate(rows):
                for c, text in enumerate(texts):
                    if len(text) > CELL_LIMIT:
                        cut.append([r, c, len(text)])
                        texts[c] = text[:CELL_LIMIT]
            formulas = _formulas(path, title, first_row, last_row, first_col, last_col)
        finally:
            book.close()
        from app.xlsx_controls import control_texts, read_controls, read_text_boxes
        try:
            controls, _ = read_controls(path, {title: layout})
            boxes = read_text_boxes(path, {title: layout}, pictures=True).get(title, {})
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
        return {"kind": "sheet", "sheets": sheets, "hidden_sheets": hidden_sheets, "sheet": title, "first_row": first_row, "cell": cell,
                "columns": [get_column_letter(index) for index in range(first_col, last_col + 1)], "rows": rows,
                "widths": widths, "hidden": [column in layout.hidden_cols or column in layout.folded_cols for column in span] if known else None,
                "hidden_rows": [row in layout.hidden_rows or row in layout.folded_rows or row in layout.filtered_rows
                                for row in range(first_row, last_row + 1)] if known else None,
                "merges": merges, "cut": cut,
                "align": [[r, c, horizontal, vertical] for (r, c), (horizontal, vertical) in sorted(aligned.items()) if horizontal or vertical],
                "formulas": [[r, c, formula, rows[r][c] == "" and (r, c) not in blank_results] for r, c, formula in formulas]}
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

