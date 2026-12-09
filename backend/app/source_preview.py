"""Read a bounded window of an original worksheet for parsing review."""
import json
import posixpath
import re
from pathlib import Path

from app.adapters.base import ParserError
from app.xlsx_view import DRAWABLE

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


# 창: 앞쪽 칸이면 A1부터(Excel을 연 화면처럼), 아니면 고른 칸 위·왼쪽을 조금 둔다. 내용·도형이 끝나는 곳에서 자른다.
TOP_ROWS, LEAD_ROWS, MAX_ROWS, MIN_ROWS = 30, 10, 60, 12
TOP_COLS, LEAD_COLS, MAX_COLS, MIN_COLS = 12, 4, 24, 6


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
        look = None
        try:
            sheets = [entry.title for entry in book.worksheets if isinstance(entry, ReadOnlyWorksheet)]
            hidden_sheets = {entry.title: entry.sheet_state for entry in book.worksheets
                             if isinstance(entry, ReadOnlyWorksheet) and getattr(entry, "sheet_state", "visible") != "visible"}
            if not sheets or (sheet is not None and sheet not in sheets):
                raise ParserError("워크시트를 찾을 수 없습니다.")
            title = sheet or sheets[0]
            first_row = 1 if row <= TOP_ROWS else row - LEAD_ROWS
            first_col = 1 if column <= TOP_COLS else column - LEAD_COLS
            cap_row, cap_col = min(1_048_576, first_row + MAX_ROWS - 1), min(16_384, first_col + MAX_COLS - 1)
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
            look = _Look(path, title, layout, getattr(book, "_colors", None), book)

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

            values = book[title].iter_rows(min_row=first_row, max_row=cap_row, min_col=first_col, max_col=cap_col)
            rows, blank_results, aligned, looks = [], set(), {}, {}
            content_row, content_col = row, column
            for r, cells in enumerate(values):
                texts = []
                for c, item in enumerate(cells):
                    text = shown(item, first_row + r, first_col + c)
                    texts.append(text)
                    if any(found := cell_alignment(item)):
                        aligned[(r, c)] = found
                    if getattr(item, "data_type", None) == "str":  # 빈 글을 낸 수식의 저장된 계산값(t="str", 빈 <v>)
                        blank_results.add((r, c))
                    style = look.style(item)
                    if style:
                        looks[(r, c)] = style
                    if text or "fill" in style or "border" in style:
                        content_row, content_col = max(content_row, first_row + r), max(content_col, first_col + c)
                rows.append(texts)
            for top, left, bottom, right in layout.merges:
                if top <= cap_row and bottom >= first_row and left <= cap_col and right >= first_col:
                    content_row, content_col = max(content_row, min(bottom, cap_row)), max(content_col, min(right, cap_col))
            for found_row, found_col in look.extents((first_row, first_col, cap_row, cap_col)):
                content_row, content_col = max(content_row, found_row), max(content_col, found_col)
            last_row = min(cap_row, max(row + 2, content_row + 2, first_row + MIN_ROWS - 1))
            last_col = min(cap_col, max(column + 1, content_col + 1, first_col + MIN_COLS - 1))
            width = last_col - first_col + 1
            rows = [texts[:width] + [""] * (width - len(texts[:width])) for texts in rows[:last_row - first_row + 1]]
            rows.extend([[""] * width for _ in range(last_row - first_row + 1 - len(rows))])
            aligned = {place: found for place, found in aligned.items() if place[0] < len(rows) and place[1] < width}
            looks = {place: style for place, style in looks.items() if place[0] < len(rows) and place[1] < width}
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
                    style = look.style(origin[0]) if origin else {}
                    looks[place] = {**style, "border": looks.get(place, {}).get("border", {})} if style else looks.get(place, {})
                horizontal, vertical = aligned.get(place, (None, None))
                aligned[place] = (horizontal, vertical or "bottom")  # Excel 세로 맞춤 기본값은 아래(병합으로 높아진 칸에서 보인다)
                _merge_edges(looks, place, (inner_bottom - first_row, inner_right - first_col))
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
            window = (first_row, first_col, last_row, last_col)
            rich, drawings = look.rich(window), look.placed(window)
        finally:
            book.close()
            if look is not None:
                look.close()
        span = range(first_col, last_col + 1)
        widths = [layout.shown_col_px(column) for column in span] if known else None
        styles, cell_styles = _dedupe(looks)
        skip = {(r, c) for r, c, _ in cut} | {(r - first_row, c - first_col) for r, c in layout.pictures}
        return {"kind": "sheet", "sheets": sheets, "hidden_sheets": hidden_sheets, "sheet": title, "first_row": first_row, "cell": cell,
                "columns": [get_column_letter(index) for index in range(first_col, last_col + 1)], "rows": rows,
                "widths": widths, "hidden": [column in layout.hidden_cols or column in layout.folded_cols for column in span] if known else None,
                "hidden_rows": [row in layout.hidden_rows or row in layout.folded_rows or row in layout.filtered_rows
                                for row in range(first_row, last_row + 1)] if known else None,
                "heights": [round(layout.heights.get(number, layout.default_height) * 96 / 72, 1) for number in range(first_row, last_row + 1)]
                if known else None,
                "merges": merges, "cut": cut,
                "align": [[r, c, horizontal, vertical] for (r, c), (horizontal, vertical) in sorted(aligned.items()) if horizontal or vertical],
                "formulas": [[r, c, formula, rows[r][c] == "" and (r, c) not in blank_results] for r, c, formula in formulas],
                "font": look.font, "gridlines": look.gridlines, "styles": styles, "cell_styles": cell_styles,
                "rich": [[r - first_row, c - first_col, runs] for (r, c), runs in sorted(rich.items())
                         if (r - first_row, c - first_col) not in skip],
                "pictures": [[r - first_row, c - first_col, part, posixpath.splitext(part)[1].lstrip(".").lower() in DRAWABLE]
                             for (r, c), part in sorted(layout.pictures.items()) if first_row <= r <= last_row and first_col <= c <= last_col],
                "notes": [[r - first_row, c - first_col, text] for (r, c), text in sorted(look.notes.items())
                          if first_row <= r <= last_row and first_col <= c <= last_col],
                "drawings": drawings}
    except ParserError:
        raise
    except Exception as exc:
        raise ParserError("원본 워크시트를 읽을 수 없습니다.") from exc


def _merge_edges(looks: dict, origin: tuple[int, int], corner: tuple[int, int]) -> None:
    """병합 칸의 오른쪽·아래 테두리는 범위 끝 칸에 저장된다(Excel은 병합 범위의 칸마다 테두리를 둔다)."""
    right = looks.get((origin[0], corner[1]), {}).get("border", {}).get("right")
    bottom = looks.get((corner[0], origin[1]), {}).get("border", {}).get("bottom")
    if not right and not bottom:
        return
    style = dict(looks.get(origin, {}))
    border = dict(style.get("border", {}))
    if right:
        border["right"] = right
    if bottom:
        border["bottom"] = bottom
    style["border"] = border
    looks[origin] = style


def _dedupe(looks: dict) -> tuple[list[dict], list[list[int]]]:
    """같은 서식은 한 번만: (서식 목록, [창 안 행, 창 안 열, 서식 번호])."""
    styles: list[dict] = []
    index: dict[str, int] = {}
    cells = []
    for (r, c), style in sorted(looks.items()):
        if not style:
            continue
        key = json.dumps(style, sort_keys=True, ensure_ascii=False)
        if key not in index:
            index[key] = len(styles)
            styles.append(style)
        cells.append([r, c, index[key]])
    return styles, cells


class _Look:
    """보기 전용 겉모양(서식·도형·메모). 읽지 못하면 칸 값만 보이도록 조용히 비운다."""

    def __init__(self, path: Path, title: str, layout, indexed, book):
        from app.xlsx_view import default_font, read_palette
        self.layout, self.font, self.gridlines, self.notes = layout, default_font(book), True, {}
        self._drawings: list[dict] = []
        self._archive = None
        self._part = None
        self.palette = None
        try:
            import zipfile
            from app.xlsx_layout import sheet_parts
            from app.xlsx_view import note_cells, read_drawings, read_form_controls, shows_gridlines
            self._archive = zipfile.ZipFile(path)
            self.palette = read_palette(self._archive, list(indexed or []))
            self._part = dict(sheet_parts(self._archive)).get(title)
            if self._part and self._part in set(self._archive.namelist()):
                self.gridlines = shows_gridlines(self._archive, self._part)
                self.notes = note_cells(self._archive, self._part)
                self._drawings = read_drawings(self._archive, self._part, layout, self.palette) + read_form_controls(self._archive, self._part)
        except Exception:  # noqa: BLE001 — 겉모양은 보조다
            self._drawings, self.notes = [], {}

    def style(self, item) -> dict:
        if self.palette is None:
            return {}
        from app.xlsx_view import cell_style
        try:
            return cell_style(item, self.palette, self.font)
        except Exception:  # noqa: BLE001
            return {}

    def extents(self, window) -> list[tuple[int, int]]:
        from app.xlsx_view import extent, place
        found = []
        for item in self._drawings:
            try:
                if place(item, window, self.layout) is not None:
                    bottom, right = extent(item, self.layout)
                    found.append((min(bottom, window[2]), min(right, window[3])))
            except Exception:  # noqa: BLE001
                continue
        found += [(r, c) for r, c in self.notes if window[0] <= r <= window[2] and window[1] <= c <= window[3]]
        return found

    def placed(self, window) -> list[dict]:
        from app.xlsx_view import place
        out = []
        for item in self._drawings:
            try:
                found = place(item, window, self.layout)
            except Exception:  # noqa: BLE001
                found = None
            if found is not None:
                out.append(found)
        return out

    def rich(self, window) -> dict:
        if self._archive is None or not self._part or self.palette is None:
            return {}
        from app.xlsx_view import rich_cells
        try:
            return rich_cells(self._archive, self._part, window, self.palette)
        except Exception:  # noqa: BLE001
            return {}

    def close(self) -> None:
        if self._archive is not None:
            self._archive.close()
            self._archive = None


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

