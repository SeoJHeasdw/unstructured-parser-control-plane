"""통합문서의 체크박스·옵션 단추(양식 컨트롤), 칸 안 체크박스, 셀 위 글상자를 칸 글자로 읽는다.

양식 컨트롤은 셀 값이 아니라 셀 위에 떠 있는 개체라 셀만 읽는 파서(Docling·openpyxl)에서는 통째로 빠진다.
Excel은 컨트롤마다 VML 도형(xl/drawings/vmlDrawingN.vml)에 이름표(<v:textbox>), 위치(<x:Anchor>: 열, 열 안 px, 행, 행 안 px,
끝 열, px, 끝 행, px, 0부터), 상태(<x:Checked>: 1 선택, 2 혼합, 없으면 선택 안 함)를 남긴다.
ActiveX 컨트롤의 상태는 이진 파일(activeX*.bin)에 있어 읽지 않고 개수만 센다.
"""
from dataclasses import dataclass
import html
import re
import zipfile

from app.format_readers.drawing_text import DIAGRAM_JOIN, body_lines, diagram_id, diagram_texts
from app.format_readers.ooxml import anchor_cell, q, read_part, read_rels
from app.xlsx_layout import SheetLayout, read_layouts

MARKS = {("checkbox", "checked"): "☑", ("checkbox", "unchecked"): "☐", ("checkbox", "mixed"): "▣",
         ("radio", "checked"): "◉", ("radio", "unchecked"): "○", ("radio", "mixed"): "○"}
_KINDS = {"checkbox": "checkbox", "radio": "radio"}
# Forms.CheckBox.1·Forms.OptionButton.1의 클래스 ID(ActiveX)
_ACTIVEX = re.compile(rb'classid="\{(8BD21D40|8BD21D50)-EC42-11CE-9E0D-00AA006002F3\}"', re.I)
_SHAPE = re.compile(r"<v:shape\b.*?</v:shape>", re.S)
_OBJECT = re.compile(r'<x:ClientData\s+ObjectType="(\w+)"')
_ANCHOR = re.compile(r"<x:Anchor>\s*([\d\s,]+?)\s*</x:Anchor>")
_CHECKED = re.compile(r"<x:Checked>\s*(\d)\s*</x:Checked>")
_TEXTBOX = re.compile(r"<v:textbox\b[^>]*>(.*?)</v:textbox>", re.S)
_CTRL_PROP = re.compile(rb'objectType="(CheckBox|Radio)"', re.I)
_MAX_VML = 16 * 1024 * 1024
_MAX_CELLS = 16_384


@dataclass(frozen=True)
class Control:
    row: int        # 1부터(병합 범위면 범위의 첫 행)
    column: int     # 1부터(병합 범위면 범위의 첫 열)
    label: str
    kind: str       # checkbox · radio
    state: str      # checked · unchecked · mixed
    order: tuple

    @property
    def text(self) -> str:
        mark = MARKS[(self.kind, self.state)]
        return f"{mark} {self.label}" if self.label else mark


def _label(block: str) -> str:
    found = _TEXTBOX.search(block)
    if not found:
        return ""
    text = re.sub(r"<br\s*/?>", " ", found.group(1), flags=re.I)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", text)).split())


def _edges(sizes, count: int) -> list[int]:
    """0부터 센 열(행) 번호의 왼쪽(위) 경계 px. 숨긴 열·행은 폭 0이다."""
    edges = [0]
    for index in range(1, min(count, _MAX_CELLS) + 1):
        edges.append(edges[-1] + sizes(index))
    return edges


def _cell_at(edges: list[int], position: float) -> int:
    """경계 목록에서 position이 든 칸(1부터). 폭 0인 숨긴 칸은 건너뛴다."""
    for index in range(1, len(edges)):
        if edges[index - 1] <= position < edges[index]:
            return index
    return len(edges)


def _place(anchor: list[int], layout: SheetLayout) -> tuple[int, int, tuple]:
    """VML 위치(열, 열 안 px, 행, 행 안 px, 끝 열, px, 끝 행, px; 0부터)의 가운데가 든 칸. 실제 열 너비·행 높이로 잰다."""
    left_col, left_px, top_row, top_px, right_col, right_px, bottom_row, bottom_px = anchor
    cols = _edges(layout.col_px, max(left_col, right_col) + 2)
    rows = _edges(layout.row_px, max(top_row, bottom_row) + 2)
    x = (cols[min(left_col, len(cols) - 1)] + left_px + cols[min(right_col, len(cols) - 1)] + right_px) / 2
    y = (rows[min(top_row, len(rows) - 1)] + top_px + rows[min(bottom_row, len(rows) - 1)] + bottom_px) / 2
    # 같은 칸 안에서는 위→아래, 왼쪽→오른쪽(같은 줄로 보는 높이 차 8px)
    return _cell_at(rows, y), _cell_at(cols, x), (top_row, (top_px + 4) // 8, left_col, left_px)


def _merged_origin(layout: SheetLayout, row: int, column: int) -> tuple[int, int]:
    for top, left, bottom, right in layout.merges:
        if top <= row <= bottom and left <= column <= right:
            return top, left
    return row, column


def read_controls(path, layouts: dict[str, SheetLayout] | None = None) -> tuple[dict[str, list[Control]], int]:
    """({시트 이름: 컨트롤}, 읽지 못한 체크박스·옵션 단추 수). 통합문서가 아니거나 컨트롤이 없으면 ({}, 0).
    칸 안 체크박스(값이 TRUE/FALSE인 '확인란' 칸)는 cell_checkboxes가 따로 다룬다."""
    found: dict[str, list[Control]] = {}
    unread = 0
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        return {}, 0
    with archive:
        names = set(archive.namelist())
        unread += sum(1 for name in names if name.startswith("xl/activeX/") and name.endswith(".xml")
                      and _ACTIVEX.search(archive.read(name)))
        props = sum(1 for name in names if name.startswith("xl/ctrlProps/") and _CTRL_PROP.search(archive.read(name)))
        workbook = read_part(archive, "xl/workbook.xml")
        if workbook is None:
            return {}, unread
        book_rels = read_rels(archive, "xl/workbook.xml")
        read = 0
        for sheet in workbook.iter(q("x", "sheet")):
            part = book_rels.get(sheet.get(q("r", "id")) or "")
            if not part or part not in names:
                continue
            drawings = [target for target in read_rels(archive, part).values()
                        if target.lower().endswith(".vml") and target in names and archive.getinfo(target).file_size <= _MAX_VML]
            if not drawings:
                continue
            title = sheet.get("name") or ""
            for target in drawings:
                vml = archive.read(target).decode("utf-8", "replace")
                for block in _SHAPE.findall(vml):
                    kind = _KINDS.get((_OBJECT.search(block) or [None, ""])[1].lower())
                    anchor = _ANCHOR.search(block)
                    if kind is None or not anchor:
                        continue
                    numbers = [int(value) for value in anchor.group(1).replace(",", " ").split()]
                    if len(numbers) != 8:
                        continue
                    if layouts is None:
                        layouts = read_layouts(path)
                    layout = layouts.get(title) or SheetLayout()
                    row, column, order = _place(numbers, layout)
                    row, column = _merged_origin(layout, row, column)
                    checked = _CHECKED.search(block)
                    state = {"1": "checked", "2": "mixed"}.get(checked.group(1) if checked else "", "unchecked")
                    found.setdefault(title, []).append(Control(row, column, _label(block), kind, state, order))
                    read += 1
        unread += max(0, props - read)
    for controls in found.values():
        controls.sort(key=lambda control: (control.row, control.column, control.order))
    return found, unread


def control_texts(controls: list[Control]) -> dict[tuple[int, int], str]:
    """{(행, 열): '☑ Yes ☐ No'}: 한 칸(또는 병합 범위)에 놓인 컨트롤을 위→아래, 왼쪽→오른쪽 순서로 잇는다."""
    cells: dict[tuple[int, int], list[str]] = {}
    for control in controls:
        cells.setdefault((control.row, control.column), []).append(control.text)
    return {cell: " ".join(texts) for cell, texts in cells.items()}


def cell_checkboxes(layouts: dict[str, SheetLayout]) -> dict[str, dict[tuple[int, int], str]]:
    """{시트: {(행, 열): '☑' | '☐'}}: 칸 안 체크박스의 TRUE/FALSE 값을 표시 글자로."""
    return {title: {cell: MARKS[("checkbox", "checked" if value else "unchecked")] for cell, value in layout.checkbox_cells.items()}
            for title, layout in layouts.items() if layout.checkbox_cells}


PICTURE_MARK = "[그림 {cell}]"
PICTURE_MARKS = re.compile(r"\[그림 [A-Z]{1,3}\d+\]")


def cell_picture_marks(layouts: dict[str, SheetLayout]) -> dict[str, dict[tuple[int, int], str]]:
    """{시트: {(행, 열): '[그림 B2]'}}: 칸 안 그림이 든 칸의 자리 표시."""
    return {title: {(row, column): PICTURE_MARK.format(cell=f"{column_letters(column)}{row}") for row, column in layout.pictures}
            for title, layout in layouts.items() if layout.pictures}


def read_text_boxes(path, layouts: dict[str, SheetLayout] | None = None, pictures: bool = False) -> dict[str, dict[tuple[int, int], str]]:
    """{시트: {(행, 열): 글}}: 셀 위에 떠 있는 도형·글상자(DrawingML)의 글을 도형 왼쪽 위가 놓인 칸(병합이면 범위 첫 칸)에 모은다.
    한 칸(병합 범위)에 놓인 것은 위→아래, 왼쪽→오른쪽 순서다. pictures면 그림 자리에 '[그림 A1]'(그림이 놓인 칸)을 같은 순서로 넣는다.
    그룹 도형과 호환 묶음(mc:AlternateContent) 안 도형도 읽는다. 글 읽기는 원본 점검(probe)과 같은 규칙이다."""
    found: dict[str, dict[tuple[int, int], list[tuple[tuple[int, int, int], str]]]] = {}
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        return {}
    with archive:
        names = set(archive.namelist())
        workbook = read_part(archive, "xl/workbook.xml")
        if workbook is None:
            return {}
        book_rels = read_rels(archive, "xl/workbook.xml")
        for sheet in workbook.iter(q("x", "sheet")):
            title = sheet.get("name") or ""
            part = book_rels.get(sheet.get(q("r", "id")) or "")
            if not part or part not in names:
                continue
            for target in read_rels(archive, part).values():
                if not re.fullmatch(r"xl/drawings/[^/]+\.xml", target) or target not in names:
                    continue
                root, diagram = read_part(archive, target), diagram_texts(archive, target)
                for order, anchor in enumerate(root if root is not None else []):
                    start = anchor_cell(anchor, "from")
                    if not start:
                        continue
                    mark = PICTURE_MARK.format(cell=f"{column_letters(start[0] + 1)}{start[1] + 1}") if pictures else None
                    texts = [text for text in _shape_texts(anchor, diagram, mark) if text]
                    if not texts:
                        continue
                    if layouts is None:
                        layouts = read_layouts(path)
                    row, column = _merged_origin(layouts.get(title) or SheetLayout(), start[1] + 1, start[0] + 1)
                    found.setdefault(title, {}).setdefault((row, column), []).extend(((start[1], start[0], order), text) for text in texts)
    return {title: {cell: " ".join(text for _, text in sorted(items, key=lambda item: item[0])) for cell, items in cells.items()}
            for title, cells in found.items()}


def _shape_texts(element, diagram, picture: str | None = None):
    for child in element:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "sp":
            body = child.find(q("xdr", "txBody"))
            lines = body_lines(body)
            yield " ".join(" ".join(line.split()) for line in lines if line.strip())
        elif tag == "pic" and picture and child.find(f".//{q('a', 'blip')}") is not None:
            yield picture
        elif tag == "grpSp":
            yield from _shape_texts(child, diagram, picture)
        elif tag == "graphicFrame" and (rid := diagram_id(child)):
            yield DIAGRAM_JOIN.join(text for _, text in diagram(rid))
        elif tag == "AlternateContent":
            # 첫 선택지(Choice)만 읽는다. Fallback은 같은 도형의 대체 표현이다.
            choice = next(iter(child), None)
            if choice is not None:
                yield from _shape_texts(choice, diagram, picture)


def column_letters(column: int) -> str:
    letters = ""
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return letters
