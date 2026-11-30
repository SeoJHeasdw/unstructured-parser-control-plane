"""통합문서의 체크박스·옵션 단추(양식 컨트롤)를 칸 글자로 읽는다.

양식 컨트롤은 셀 값이 아니라 셀 위에 떠 있는 개체라 셀만 읽는 파서(Docling·openpyxl)에서는 통째로 빠진다.
Excel은 컨트롤마다 VML 도형(xl/drawings/vmlDrawingN.vml)에 이름표(<v:textbox>), 위치(<x:Anchor>: 열, 열 안 px, 행, 행 안 px,
끝 열, px, 끝 행, px, 0부터), 상태(<x:Checked>: 1 선택, 2 혼합, 없으면 선택 안 함)를 남긴다.
ActiveX 컨트롤의 상태는 이진 파일(activeX*.bin)에 있어 읽지 않고 개수만 센다.
"""
from dataclasses import dataclass
import html
import re
import zipfile

from app.fidelity.probe import _part, _rels, q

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
_MERGE = re.compile(rb'<(?:\w+:)?mergeCell\s+ref="([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?"')
_CTRL_PROP = re.compile(rb'objectType="(CheckBox|Radio)"', re.I)
_MAX_VML = 16 * 1024 * 1024
# VML 위치는 px 단위다. 열 너비를 몰라도 칸을 고를 수 있게 Excel 기본 크기(열 64px, 행 20px)로 가운데를 잡는다.
_COL_PX, _ROW_PX = 64, 20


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


def _letters(value: bytes) -> int:
    number = 0
    for char in value.decode():
        number = number * 26 + ord(char) - 64
    return number


def _merged(sheet_xml: bytes) -> list[tuple[int, int, int, int]]:
    ranges = []
    for first_col, first_row, last_col, last_row in _MERGE.findall(sheet_xml):
        if last_col:
            ranges.append((int(first_row), _letters(first_col), int(last_row), _letters(last_col)))
    return ranges


def _label(block: str) -> str:
    found = _TEXTBOX.search(block)
    if not found:
        return ""
    text = re.sub(r"<br\s*/?>", " ", found.group(1), flags=re.I)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", text)).split())


def _place(anchor: list[int]) -> tuple[int, int, tuple]:
    left_col, left_px, top_row, top_px, right_col, right_px, bottom_row, bottom_px = anchor
    x = (left_col * _COL_PX + left_px + right_col * _COL_PX + right_px) / 2
    y = (top_row * _ROW_PX + top_px + bottom_row * _ROW_PX + bottom_px) / 2
    # 같은 칸 안에서는 위→아래, 왼쪽→오른쪽(같은 줄로 보는 높이 차 8px)
    return int(y // _ROW_PX) + 1, int(x // _COL_PX) + 1, (top_row, (top_px + 4) // 8, left_col, left_px)


def read_controls(path) -> tuple[dict[str, list[Control]], int]:
    """({시트 이름: 컨트롤}, 읽지 못한 체크박스·옵션 단추 수). 통합문서가 아니거나 컨트롤이 없으면 ({}, 0)."""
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
        workbook = _part(archive, "xl/workbook.xml")
        if workbook is None:
            return {}, unread
        book_rels = _rels(archive, "xl/workbook.xml")
        read = 0
        for sheet in workbook.iter(q("x", "sheet")):
            part = book_rels.get(sheet.get(q("r", "id")) or "")
            if not part or part not in names:
                continue
            drawings = [target for target in _rels(archive, part).values()
                        if target.lower().endswith(".vml") and target in names and archive.getinfo(target).file_size <= _MAX_VML]
            if not drawings:
                continue
            merged = None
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
                    if merged is None:
                        merged = _merged(archive.read(part))
                    row, column, order = _place(numbers)
                    for top, left, bottom, right in merged:
                        if top <= row <= bottom and left <= column <= right:
                            row, column = top, left
                            break
                    checked = _CHECKED.search(block)
                    state = {"1": "checked", "2": "mixed"}.get(checked.group(1) if checked else "", "unchecked")
                    found.setdefault(sheet.get("name") or "", []).append(Control(row, column, _label(block), kind, state, order))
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


def column_letters(column: int) -> str:
    letters = ""
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return letters
