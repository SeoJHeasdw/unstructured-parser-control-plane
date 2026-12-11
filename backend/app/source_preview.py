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
# Excel 가로 맞춤 → 화면 맞춤. 선택 영역의 가운데·균등 분할·채우기는 화면이 따로 그린다.
_HORIZONTAL = {"left": "left", "center": "center", "centerContinuous": "centerContinuous", "right": "right", "justify": "justify",
               "distributed": "distributed", "fill": "fill"}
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


# 시트 전체를 그린다. 칸 수(행 × 열)가 CELL_BUDGET을 넘는 시트만 고른 칸 둘레를 그만큼 그리고, 나머지가 있음을 extent로 알린다.
CELL_BUDGET = 40_000
WINDOW_ROWS = 100        # 나눠 그릴 때 적어도 이만큼의 행
WIDE_COLS = 256          # 열이 이보다 많으면 고른 칸 둘레 열만
MIN_ROWS, MIN_COLS = 12, 6


_KOREAN_FONTS = ("맑은 고딕", "malgun", "굴림", "gulim", "돋움", "dotum", "바탕", "batang", "궁서", "gungsuh", "나눔", "nanum")


def _line_ratio(layout, font: dict | None) -> float:
    """줄 바꿈 글의 줄 간격(글꼴 크기 배수). Excel은 한 줄을 기본 글꼴의 기본 행 높이 간격으로 쌓는다(11pt 맑은 고딕 16.5pt, Calibri 15pt)."""
    size = (font or {}).get("size") or 11
    if size <= 0:
        return 1.2
    if not layout.default_custom and 1.1 <= layout.default_height / size <= 1.8:
        return round(layout.default_height / size, 3)
    name = ((font or {}).get("name") or "").lower()
    return 1.5 if any(korean in name for korean in _KOREAN_FONTS) else 1.364


def _text_px(text: str, size_pt: float) -> float:
    """줄 바꿈 없는 글의 대략 폭(px): 전각 글자는 글꼴 크기, 그 밖은 그 0.55배."""
    import unicodedata
    em = size_pt * 96 / 72
    return max((sum(em if unicodedata.east_asian_width(ch) in "WF" else em * 0.55 for ch in line) for line in text.split("\n")), default=0)


def _spill_reach(rows, first_col: int, last_col: int, layout, looks, aligned, kinds, base_size: float) -> int:
    """행 끝 글이 빈 이웃 칸 위로 넘쳐 보이는 데까지 열을 늘린다(Excel 화면에 보이는 글이 그린 범위 끝에서 잘리지 않게)."""
    reach = last_col
    for r, texts in enumerate(rows):
        index = next((c for c in range(min(len(texts), last_col - first_col + 1) - 1, -1, -1) if texts[c]), None)
        if index is None or (r, index) in kinds or looks.get((r, index), {}).get("wrap"):
            continue
        horizontal = aligned.get((r, index), (None, None))[0]
        if horizontal not in (None, "left", "center", "general"):
            continue
        need = _text_px(texts[index], looks.get((r, index), {}).get("size") or base_size) + 7
        if horizontal == "center":
            need = need / 2 + layout.shown_col_px(first_col + index) / 2
        room, column = 0, first_col + index
        while column <= min(16_384, last_col + 40):
            room += layout.shown_col_px(column)
            if room >= need:
                break
            column += 1
        reach = max(reach, min(column, 16_384, last_col + 40))
    return reach


def _window(row: int, column: int, extent: tuple[int, int]) -> tuple[int, int, int, int]:
    """(첫 행, 첫 열, 마지막 행, 마지막 열): 시트 전체, 크면 고른 칸이 위쪽 1/3에 오는 창."""
    last_row, last_col = max(extent[0], row), max(extent[1], column)
    if last_col > WIDE_COLS:
        first_col = max(1, min(column - WIDE_COLS // 4, last_col - WIDE_COLS + 1))
        last_col = first_col + WIDE_COLS - 1
    else:
        first_col = 1
    rows = max(WINDOW_ROWS, CELL_BUDGET // (last_col - first_col + 1))
    if last_row <= rows:
        return 1, first_col, last_row, last_col
    first_row = 1 if row <= rows * 2 // 3 else min(row - rows // 3, last_row - rows + 1)
    return first_row, first_col, first_row + rows - 1, last_col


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
            chart_sheets = [name for name in book.sheetnames if name not in sheets]
            hidden_sheets.update({entry.title: entry.sheet_state for entry in book.chartsheets
                                  if getattr(entry, "sheet_state", "visible") != "visible"})
            if sheet is not None and sheet in chart_sheets:
                return _chart_sheet(path, sheet, book, hidden_sheets, cell)
            if not sheets or (sheet is not None and sheet not in sheets):
                raise ParserError("워크시트를 찾을 수 없습니다.")
            title = sheet or sheets[0]
            from app.fidelity.prepare import symbol_view, workbook_run_cells
            from app.xlsx_layout import SheetLayout, read_layouts
            from app.xlsx_numfmt import KOREAN_BUILTIN, render as render_value
            try:
                known = read_layouts(path, {title}).get(title)
            except Exception:  # noqa: BLE001 — 열 너비·숨김을 못 읽어도 칸 값은 보인다
                known = None
            layout = known or SheetLayout()
            try:
                run_texts = workbook_run_cells(path, {title}).get(title, {})
            except Exception:  # noqa: BLE001 — 기호 글꼴·첨자 표기는 보조다
                run_texts = {}
            indexed = getattr(book, "_colors", None)
            look = _Look(path, title, layout, indexed, book)
            epoch = getattr(book, "epoch", None)
            epoch_1904 = bool(epoch and epoch.year == 1904)
            whole = (1, 1, 1_048_576, 16_384)
            extent = list(look.scan.last_styled)
            for top, left, bottom, right in layout.merges:
                extent = [max(extent[0], bottom), max(extent[1], right)]
            for found_row, found_col in look.extents(whole):
                extent = [max(extent[0], found_row), max(extent[1], found_col)]
            extent = [max(extent[0], 1), max(extent[1], 1)]
            first_row, first_col, cap_row, cap_col = _window(row, column, (extent[0], extent[1]))
            at_bottom, at_right = cap_row >= extent[0], cap_col >= extent[1]
            read_row = min(1_048_576, max(cap_row + (2 if at_bottom else 0), first_row + MIN_ROWS - 1 if at_bottom else 0))
            read_col = min(16_384, max(cap_col + (1 if at_right else 0), first_col + MIN_COLS - 1 if at_right else 0))

            def shown(item, row_number: int, column_number: int):
                """(칸 글, 표시 형식 해석 결과 또는 None)"""
                if (row_number, column_number) in layout.pictures:
                    return CELL_PICTURE, None
                value = getattr(item, "value", None)
                if value is None:
                    return "", None
                if isinstance(value, bool) and (row_number, column_number) in layout.checkbox_cells:
                    return ("☑" if value else "☐"), None  # 칸 안 체크박스
                fmt = getattr(item, "number_format", None)
                if fmt == "General":
                    try:
                        fmt = KOREAN_BUILTIN.get(item.style_array.numFmtId, fmt)  # 파일에 정의가 없는 동아시아 기본 서식
                    except AttributeError:
                        pass
                if isinstance(value, str):
                    try:
                        font = item.font.name
                    except Exception:  # noqa: BLE001 — 서식이 없는 칸
                        font = None
                    value = symbol_view(value, font, run_texts.get((row_number, column_number)))
                    if getattr(item, "data_type", None) == "e" or not fmt or fmt == "General":
                        return value, None
                try:
                    found = render_value(value, fmt, indexed=indexed, epoch_1904=epoch_1904)
                except Exception:  # noqa: BLE001 — 표시 형식을 못 읽으면 값 그대로
                    found = None
                if found is None:
                    return str(value), None
                if found.number and not look.scan.zeros and isinstance(value, (int, float)) and value == 0:
                    return "", None  # 시트 보기 설정 '0 값 표시' 끔
                return found.text, found

            values = book[title].iter_rows(min_row=first_row, max_row=read_row, min_col=first_col, max_col=read_col)
            from app.xlsx_tables import layer
            rows, blank_results, aligned, looks, kinds, fills, raw = [], set(), {}, {}, {}, [], {}
            content_row, content_col = row, column
            for r, cells in enumerate(values):
                texts = []
                for c, item in enumerate(cells):
                    text, found = shown(item, first_row + r, first_col + c)
                    texts.append(text)
                    if any(placed := cell_alignment(item)):
                        aligned[(r, c)] = placed
                    if getattr(item, "data_type", None) == "str":  # 빈 글을 낸 수식의 저장된 계산값(t="str", 빈 <v>)
                        blank_results.add((r, c))
                    style = layer(look.areas.get((first_row + r, first_col + c)), look.style(item))
                    raw[(first_row + r, first_col + c)] = _raw(item, epoch_1904)
                    if found is not None:
                        if found.color:
                            style = {**style, "color": found.color}  # 표시 형식의 색이 글꼴 색보다 앞선다
                        if found.number and text:
                            kinds[(r, c)] = "g" if found.general is not None else "n"
                        if found.fill and text:
                            fills.append([r, c, *found.fill])
                    if style:
                        looks[(r, c)] = style
                    if text or "fill" in style or "border" in style:
                        content_row, content_col = max(content_row, first_row + r), max(content_col, first_col + c)
                rows.append(texts)
            for top, left, bottom, right in layout.merges:
                if top <= read_row and bottom >= first_row and left <= read_col and right >= first_col:
                    content_row, content_col = max(content_row, min(bottom, read_row)), max(content_col, min(right, read_col))
            for found_row, found_col in look.extents((first_row, first_col, read_row, read_col)):
                content_row, content_col = max(content_row, found_row), max(content_col, found_col)
            last_row = min(read_row, max(row + 2, content_row + 2, first_row + MIN_ROWS - 1)) if at_bottom else cap_row
            last_col = min(read_col, max(column + 1, content_col + 1, first_col + MIN_COLS - 1)) if at_right else cap_col
            if at_right:
                last_col = _spill_reach(rows, first_col, last_col, layout, looks, aligned, kinds, (look.font or {}).get("size") or 11)
            width = last_col - first_col + 1
            rows = [texts[:width] + [""] * (width - len(texts[:width])) for texts in rows[:last_row - first_row + 1]]
            rows.extend([[""] * width for _ in range(last_row - first_row + 1 - len(rows))])
            kinds = {place: kind for place, kind in kinds.items() if place[0] < len(rows) and place[1] < width}
            fills = [entry for entry in fills if entry[0] < len(rows) and entry[1] < width]
            bars, icons = [], []
            if look.rules:
                bars, icons = _conditional(look, book, title, raw, rows, looks, kinds, fills, (first_row, first_col), extent,
                                           indexed, epoch_1904)
            buttons = sorted([r - first_row, c - first_col] for r, c in look.buttons
                             if first_row <= r < first_row + len(rows) and first_col <= c < first_col + width)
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
                    rows[place[0]][place[1]] = shown(origin[0], top, left)[0] if origin else ""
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
        return {"kind": "sheet", "sheets": list(book.sheetnames), "chart_sheets": chart_sheets, "hidden_sheets": hidden_sheets, "sheet": title,
                "first_row": first_row, "cell": cell,
                "columns": [get_column_letter(index) for index in range(first_col, last_col + 1)], "rows": rows,
                "widths": widths, "hidden": [column in layout.hidden_cols or column in layout.folded_cols for column in span] if known else None,
                "hidden_rows": [row in layout.hidden_rows or row in layout.folded_rows or row in layout.filtered_rows
                                for row in range(first_row, last_row + 1)] if known else None,
                "heights": [round(layout.heights.get(number, layout.default_height) * 96 / 72, 1) for number in range(first_row, last_row + 1)]
                if known else None,
                "fixed_rows": [index for index, number in enumerate(range(first_row, last_row + 1)) if layout.fixed_height(number)] if known else [],
                "line": _line_ratio(layout, look.font),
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
                "drawings": drawings, "extent": extent, "first_col": first_col,
                "kinds": ["".join(kinds.get((r, c), " ") for c in range(width)).rstrip() for r in range(len(rows))] if kinds else [],
                "fills": fills, "bars": bars, "icons": icons, "buttons": buttons}
    except ParserError:
        raise
    except Exception as exc:
        raise ParserError("원본 워크시트를 읽을 수 없습니다.") from exc


def _chart_sheet(path: Path, title: str, book, hidden_sheets: dict, cell: str) -> dict:
    """차트 시트: 시트 전체가 차트 하나다."""
    import zipfile
    from app.xlsx_layout import SheetLayout, sheet_parts
    from app.xlsx_view import read_drawings, read_palette
    chart, size = None, None
    with zipfile.ZipFile(path) as archive:
        part = dict(sheet_parts(archive)).get(title)
        if part:
            palette = read_palette(archive, list(getattr(book, "_colors", None) or []))
            for item in read_drawings(archive, part, SheetLayout(), palette, _reader(book)):
                if item.get("chart"):
                    chart, size = item["chart"], item.get("ext")
                    break
    sheets = [entry.title for entry in book.worksheets]
    return {"kind": "sheet", "sheets": list(book.sheetnames), "chart_sheets": [name for name in book.sheetnames if name not in sheets],
            "hidden_sheets": hidden_sheets, "sheet": title, "first_row": 1, "cell": cell, "columns": [], "rows": [],
            "chartsheet": {"chart": chart, **_chart_sheet_size(size)}}


def _chart_sheet_size(size) -> dict:
    """차트 시트는 창 크기에 맞춰 그려지고 크기를 저장하지 않는 파일도 있다: 그때는 Excel 기본 차트 시트 크기."""
    if size and size[0] >= 50 and size[1] >= 50:
        return {"width": round(size[0], 1), "height": round(size[1], 1)}
    return {"width": 864.0, "height": 605.0}


def _raw(item, epoch_1904: bool):
    """조건부 서식 계산에 쓰는 칸 값: 날짜는 일련번호, 오류는 XlError, 빈 칸은 BLANK."""
    from app.xlsx_formula import BLANK, ERRORS, XlError
    from app.xlsx_numfmt import serial
    value = getattr(item, "value", None)
    if value is None:
        return BLANK
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        return XlError(value) if getattr(item, "data_type", None) == "e" or value in ERRORS else value
    number = serial(value, epoch_1904)
    return number if number is not None else str(value)


def _reader(book):
    """차트가 참조한 칸의 저장된 값(차트에 표시값이 없을 때)."""
    from app.xlsx_formula import BLANK
    from app.xlsx_layout import cell_ref
    epoch = getattr(book, "epoch", None)
    values = _Values(book, "", {}, [0, 0], bool(epoch and epoch.year == 1904))

    def read(sheet: str, cell: str):
        ref = cell_ref(cell)
        value = values.read(sheet, ref[0], ref[1]) if ref else BLANK
        return None if value is BLANK else value
    return read


class _Values:
    """조건부 서식이 읽는 칸 값: 그린 창은 이미 읽은 값, 그 밖은 필요한 행 묶음만 읽는다."""
    BLOCK = 2_000

    def __init__(self, book, title: str, known: dict, extent: list[int], epoch_1904: bool):
        self.book, self.title, self.epoch_1904 = book, title, epoch_1904
        self.cache: dict[tuple[str, int, int], object] = {(title, r, c): value for (r, c), value in known.items()}
        self.loaded: set[tuple[str, int]] = set()
        self.extents = {title: (extent[0], extent[1])}

    def extent(self, sheet: str) -> tuple[int, int]:
        if sheet not in self.extents:
            try:
                ws = self.book[sheet]
                self.extents[sheet] = (int(ws.max_row or 1_000), min(int(ws.max_column or 50), 1_024))
            except Exception:  # noqa: BLE001 — 없는 시트
                self.extents[sheet] = (0, 0)
        return self.extents[sheet]

    def read(self, sheet: str, row: int, col: int):
        from app.xlsx_formula import BLANK
        key = (sheet, row, col)
        if key in self.cache:
            return self.cache[key]
        block = (row - 1) // self.BLOCK
        if (sheet, block) not in self.loaded:
            self.loaded.add((sheet, block))
            rows, cols = self.extent(sheet)
            try:
                ws = self.book[sheet]
                top = block * self.BLOCK + 1
                for r, cells in enumerate(ws.iter_rows(min_row=top, max_row=top + self.BLOCK - 1, min_col=1, max_col=max(cols, col)), start=top):
                    for c, item in enumerate(cells, start=1):
                        self.cache.setdefault((sheet, r, c), _raw(item, self.epoch_1904))
            except Exception:  # noqa: BLE001
                pass
        return self.cache.get(key, BLANK)


def _conditional(look, book, title, raw, rows, looks, kinds, fills, origin, extent, indexed, epoch_1904):
    """조건부 서식을 칸 서식 위에 덧씌운다. ([막대], [아이콘])"""
    from datetime import date
    from app.xlsx_conditional import apply
    from app.xlsx_numfmt import render
    first_row, first_col = origin
    width = len(rows[0]) if rows else 0
    values = _Values(book, title, raw, extent, epoch_1904)
    cells = [(first_row + r, first_col + c) for r in range(len(rows)) for c in range(width)]
    try:
        found = apply(look.rules, cells, values.read, title, values.extent, date.today())
    except Exception:  # noqa: BLE001 — 조건부 서식은 보조다
        return [], []
    bars, icons = [], []
    for (row, col), entry in found.items():
        place = (row - first_row, col - first_col)
        layer = entry.get("look") or {}
        if layer:
            style = dict(looks.get(place, {}))
            for key, value in layer.items():
                if key == "border":
                    style["border"] = {**style.get("border", {}), **{side: edge for side, edge in value.items() if side in ("top", "right", "bottom", "left")}}
                elif key == "format":
                    shown = render(raw.get((row, col)), value, indexed=indexed, epoch_1904=epoch_1904) if (row, col) in raw else None
                    if shown is not None:
                        rows[place[0]][place[1]] = shown.text
                        if shown.color:
                            style["color"] = shown.color
                elif value is None:
                    style.pop(key, None)
                else:
                    style[key] = value
            looks[place] = style
        hide = False
        if entry.get("bar"):
            bar = entry["bar"]
            bars.append([place[0], place[1], {key: value for key, value in bar.items() if key != "show_value"}])
            hide = hide or not bar["show_value"]
        if entry.get("icon"):
            icon = entry["icon"]
            if icon.get("set"):
                icons.append([place[0], place[1], icon["set"], icon["index"]])
            hide = hide or not icon["show_value"]
        if hide:
            rows[place[0]][place[1]] = ""
            kinds.pop(place, None)
    del fills
    return bars, icons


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
        from app.xlsx_view import SheetScan
        self.layout, self.font, self.gridlines, self.notes = layout, default_font(book), True, {}
        self.scan = SheetScan()
        self.dxfs: list[dict] = []
        self.areas: dict = {}
        self.buttons: set = set()
        self.rules: list = []
        self._drawings: list[dict] = []
        self._archive = None
        self._part = None
        self.palette = None
        try:
            import zipfile
            from app.xlsx_layout import sheet_parts
            from app.xlsx_view import note_cells, read_drawings, read_form_controls, scan_sheet
            self._archive = zipfile.ZipFile(path)
            self.palette = read_palette(self._archive, list(indexed or []))
            self._part = dict(sheet_parts(self._archive)).get(title)
            if self._part and self._part in set(self._archive.namelist()):
                self.scan = scan_sheet(self._archive, self._part)
                self.gridlines = self.scan.gridlines
                self._read_layers()
                self.notes = note_cells(self._archive, self._part)
                self._drawings = read_drawings(self._archive, self._part, layout, self.palette, _reader(book)) + read_form_controls(self._archive, self._part)
        except Exception:  # noqa: BLE001 — 겉모양은 보조다
            self._drawings, self.notes = [], {}

    def _read_layers(self) -> None:
        """표·피벗 스타일, 자동 필터 단추, 조건부 서식 규칙. 하나를 못 읽어도 나머지는 보인다."""
        from app.xlsx_conditional import read_rules
        from app.xlsx_tables import read_styled_areas, sheet_filter_buttons
        from app.xlsx_view import read_dxfs
        try:
            self.dxfs = read_dxfs(self._archive, self.palette)
        except Exception:  # noqa: BLE001
            self.dxfs = []
        try:
            self.areas, buttons = read_styled_areas(self._archive, self._part, self.palette, self.dxfs)
            self.buttons = buttons | sheet_filter_buttons(self.scan.auto_filter)
        except Exception:  # noqa: BLE001
            self.areas, self.buttons = {}, set()
        try:
            self.rules = read_rules(self.scan.conditional, self.scan.ext, self.dxfs, self.palette)
        except Exception:  # noqa: BLE001
            self.rules = []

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

