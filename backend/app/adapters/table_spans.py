"""Docling 표 칸 손질: 가로 병합 칸은 값을 맨 왼쪽 칸에만 남기고, 시트 칸 주소로 받은 글자(체크박스 등)를 그 칸에 붙이고,
취소선을 표시하고, 정책에 따라 숨긴 행·열을 뺀 뒤 그 자리에서 갈라진 표를 잇는다.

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
_RANGE = re.compile(r"\d[\d,.]*\s?[~∼～]\s?\d*[\d,.]*")       # '15∼19'
_UNIT_NOTE = re.compile(r"[(\[〔<]?\s*단위\s*[:：]")


def _named(text: str) -> bool:
    return bool(_LETTER.search(text) or _RANGE.fullmatch(text))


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
    if all(_UNIT_NOTE.match(text) for text in titles):
        return titles
    head = [text for text in grid[len(titles)] if text]
    used = sum(1 for column in range(data.num_cols) if any((row[column].text or "").strip() for row in data.grid[start + len(titles):]))
    return titles if len(head) >= max(3, 0.6 * used) and all(_named(text) for text in head) else []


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
        alone = [cell.text for cell in data.table_cells if (cell.text or "").strip()] if sheets and data.num_rows == 1 else []
        if len(alone) == 1:                     # 병합한 빈 칸과 나란해 표가 된 제목
            found.append([" ".join(alone[0].split())])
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


def _wordless_rows(data) -> set[int]:
    """제 글이 없는 행(0부터): 모든 칸이 위에서 내려온 병합뿐인 행(두 행을 병합한 머리글의 둘째 행)과 표 처음·끝의 공백뿐인 행."""
    held: dict[int, set[int]] = {}
    first, filled = data.num_rows, 0
    for cell in data.table_cells:
        if (cell.text or "").strip():
            first, filled = min(first, cell.start_row_offset_idx), max(filled, cell.end_row_offset_idx)
        for row in range(cell.start_row_offset_idx + 1, cell.end_row_offset_idx):
            held.setdefault(row, set()).update(range(cell.start_col_offset_idx, cell.end_col_offset_idx))
    return {row for row, columns in held.items() if len(columns) >= data.num_cols} | ({*range(first), *range(filled, data.num_rows)} if filled else set())


_NUMBER = re.compile(r"[-−–△▲(]?\s?\d[\d,. ]*\s?[%p]*\)?")
_YEAR = re.compile(r"(?:19|20)\d\d\s?년?")
_SPACERS = 4         # 한 표 안에서 묶음 사이나 머리글 아래를 띄운 빈 행 수로 볼 최대


def _value_columns(row: list[str], cols: list[int]) -> set[int]:
    """값이 든 행이면 숫자가 놓인 시트 열, 아니면 빈 집합. 연도만 나란한 행은 머리글일 수 있어 값으로 보지 않는다."""
    numbers = [(col, text) for col, text in zip(cols, row) if _NUMBER.fullmatch(text)]
    if len(numbers) < 2 or len(numbers) < 0.5 * sum(1 for text in row if text) or all(_YEAR.fullmatch(text) for _, text in numbers):
        return set()
    return {col for col, _ in numbers}


class _Part:
    """시트에 놓인 표와 결과에 남은 시트 행·열(1부터). wordless: 제 글이 없어 뺀 행. members: 한 표로 이을 표들(이은 것이 없으면 자신뿐)."""

    def __init__(self, order: int, table, rows: list[int], cols: list[int], wordless: set[int], members: list | None = None):
        self.order, self.table, self.rows, self.cols, self.wordless = order, table, rows, cols, wordless
        self.members = members or [self]
        self.first, self.last = rows[0], rows[-1]
        if members:
            return
        top = [[""] * len(cols) for _ in range(min(len(rows), _TITLES + 1))]
        for cell in table.data.table_cells:
            if text := " ".join((cell.text or "").split()):
                for row in range(cell.start_row_offset_idx, min(cell.end_row_offset_idx, len(top))):
                    for col in range(cell.start_col_offset_idx, cell.end_col_offset_idx):
                        top[row][col] = text
        found = [_value_columns(row, cols) for row in top]
        named = len(top) > 1 and len({text for text in top[0] if text}) == 1
        self.values = found[1] if named else found[0]          # 머리글 없이 값으로 시작하면 숫자가 놓인 열. 첫 행은 묶음 이름('서울')뿐일 수 있다
        start = next((at for at, numbers in enumerate(found) if numbers), len(top))
        self.heads = {col for row in top[:start] for col, text in zip(cols, row) if _named(text) or _YEAR.fullmatch(text)}     # 첫 값 행 위에 이름이 있는 열
        self.wordy = len(rows) <= _TITLES and start == len(top) and bool(self.heads)       # 값 행 없이 이름만 있는지

    def joined(self, others: list["_Part"]) -> "_Part":
        """others(위쪽 표들)와 한 표로 볼 자리. 칸은 merge에서 한 번만 옮긴다."""
        parts = [*others, self]
        members = [member for part in parts for member in part.members]
        out = _Part(min(part.order for part in parts), None, [min(part.first for part in parts), max(part.last for part in parts)],
                    sorted({col for part in parts for col in part.cols}), self.wordless, members)
        out.values, out.wordy = set(), False
        out.heads = set().union(*(part.heads for part in others))
        return out


def _covers(heads: set[int], values: set[int]) -> bool:
    return bool(values) and len(values & heads) >= 0.6 * len(values)


def _scattered_header(above: list[_Part], lower: _Part, values: set[int]) -> list[_Part]:
    """값만 있는 표 바로 위에 여러 조각으로 흩어진 머리글. 조각들의 행이 빈 행 없이 이어지고 값의 열마다 이름이 있을 때만."""
    left, right = lower.cols[0], lower.cols[-1] + 1            # 단위 글은 표의 오른쪽 끝 다음 열에도 놓인다
    pieces = [part for part in above if left <= part.cols[0] and part.cols[-1] <= right and part.last < lower.first]
    if not pieces or lower.first - max(part.last for part in pieces) - 1 > _SPACERS:
        return []
    low = max(part.last for part in pieces)
    found: list[_Part] = []
    while more := [part for part in pieces if part not in found and part.last >= low - 1]:
        found += more
        low = min(part.first for part in found)
    if not all(part.wordy for part in found) or not _covers(set().union(*(part.heads for part in found)), values):
        return []
    return found


def _merge_parts(parts: list[_Part]) -> tuple[_Part, list]:
    """시트 자리대로 한 표로 합친다. (합친 표, 지울 표)."""
    first = min(parts, key=lambda part: part.order)
    rows, cols = sorted({row for part in parts for row in part.rows}), sorted({col for part in parts for col in part.cols})
    row_at, col_at = {row: at for at, row in enumerate(rows)}, {col: at for at, col in enumerate(cols)}
    cells = []
    for part in parts:
        for cell in part.table.data.table_cells:
            if not (cell.text or "").strip():
                continue                                       # 다른 조각의 글이 놓인 칸을 빈 칸으로 덮지 않는다
            top, bottom = row_at[part.rows[cell.start_row_offset_idx]], row_at[part.rows[cell.end_row_offset_idx - 1]] + 1
            start, end = col_at[part.cols[cell.start_col_offset_idx]], col_at[part.cols[cell.end_col_offset_idx - 1]] + 1
            cells.append(cell.model_copy(update={"start_row_offset_idx": top, "end_row_offset_idx": bottom, "row_span": bottom - top,
                                                 "start_col_offset_idx": start, "end_col_offset_idx": end, "col_span": end - start,
                                                 "column_header": top == 0}))
    data = first.table.data
    data.table_cells, data.num_rows, data.num_cols = cells, len(rows), len(cols)
    first.rows, first.cols = rows, cols
    return first, [part.table for part in parts if part is not first]


def _join_tables(kept: dict[str, list[_Part]], hidden: dict[str, set[int]]) -> tuple[list[_Part], list]:
    """Docling이 빈 행·빈 칸에서 나눈 표를 한 표로 잇는다. (이은 표, 지울 표). 셋 중 하나일 때만 잇는다:
    사이에 숨긴 행뿐이라 화면에서는 붙어 있다 · 묶음 사이를 띄운 빈 행 아래에 머리글 없이 값만 이어진다 · 값만 있는 표 위에 머리글이 조각나 있다.
    그대로 두면 첫 값 행이 머리글이 되어 숫자의 뜻이 사라진다."""
    joined, gone = [], []
    for sheet, parts in kept.items():
        unseen = hidden.get(sheet, set())
        above: list[_Part] = []
        for part in sorted(parts, key=lambda part: (part.first, part.cols[0])):
            near = max((other for other in above if other.last < part.first and not set(other.cols).isdisjoint(part.cols)), key=lambda other: other.last, default=None)
            mates = _scattered_header(above, part, part.values) if part.values else []
            if not mates and near is not None and (set(near.cols) <= set(part.cols) or set(part.cols) <= set(near.cols)):
                gap = set(range(near.last + 1, part.first)) - near.wordless - part.wordless
                if gap & unseen and gap <= unseen or len(gap - unseen) <= _SPACERS and _covers(near.heads, part.values):
                    mates = [near]
            if mates:
                above = [other for other in above if other not in mates]
                part = part.joined(mates)
            above.append(part)
        for part in above:
            if len(part.members) > 1:
                merged, removed = _merge_parts(part.members)
                joined.append(merged)
                gone += removed
    return joined, gone


def drop_hidden(document, excluded: dict[str, tuple[set[int], set[int]]]):
    """{시트: (숨긴 행, 숨긴 열)}(1부터)의 칸을 표와 표 밖 글에서 빼고, 그 자리에서 갈라진 표를 잇는다. 제 글이 없는 행도 뺀다.
    (표마다 남은 시트 행·열 {표 참조: (행 목록, 열 목록)}, 뺀 값 있는 칸 수, 지운 항목 수)."""
    placed: list[tuple] = []
    dropped_values = 0
    doomed = []
    kept: dict[str, list[_Part]] = {}
    for order, table in enumerate(getattr(document, "tables", None) or []):
        origin = _sheet_origin(document, table)
        if origin is None or not table.data.table_cells:
            continue
        sheet, top, first = origin
        rows_hidden, cols_hidden = excluded.get(sheet, (set(), set()))
        data = table.data
        if not any((cell.text or "").strip() for cell in data.table_cells):
            doomed.append(table)                               # 공백만 적힌 칸
            continue
        wordless = _wordless_rows(data)
        rows = [top + i + 1 for i in range(data.num_rows)]
        cols = [first + j + 1 for j in range(data.num_cols)]
        keep_rows = [i for i, row in enumerate(rows) if row not in rows_hidden and i not in wordless]
        keep_cols = [j for j, col in enumerate(cols) if col not in cols_hidden]
        left = [rows[i] for i in keep_rows], [cols[j] for j in keep_cols]
        if len(keep_rows) == data.num_rows and len(keep_cols) == data.num_cols:
            kept.setdefault(sheet, []).append(_Part(order, table, *left, {rows[i] for i in wordless}))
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
        placed.append((table, *left))
        kept.setdefault(sheet, []).append(_Part(order, table, *left, {rows[i] for i in wordless}))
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
    joined, gone = _join_tables(kept, {sheet: set(rows) for sheet, (rows, _) in excluded.items()})
    doomed += gone
    if doomed:
        document.delete_items(node_items=doomed)       # 남은 표의 self_ref가 다시 매겨진다
    lost = {id(item) for item in doomed}
    maps = {table.self_ref: (rows, cols) for table, rows, cols in placed + [(part.table, part.rows, part.cols) for part in joined] if id(table) not in lost}
    return maps, dropped_values, len(doomed)

