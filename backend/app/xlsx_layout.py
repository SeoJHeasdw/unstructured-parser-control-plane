"""워크시트의 화면 배치: 열 너비·행 높이(px), 숨긴 열·행, 필터·그룹 접기로 가려진 행, 병합 범위, 칸 안 체크박스·그림.

셀 값만 읽는 파서(Docling·openpyxl 읽기 전용)는 이 정보를 버린다. 체크박스 위치 계산, 숨긴 행·열 처리, 원본 보기가 같은 값을 쓴다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import io
import re
import xml.etree.ElementTree as ET
import zipfile

from app.format_readers.ooxml import q, read_part, read_rels, typed_target

HIDDEN_POLICIES = ("exclude", "include")
DEFAULT_HIDDEN_POLICY = "exclude"
# 기본 글꼴(Calibri 11)의 숫자 폭. Excel 열 너비(문자 수, 여백 포함) → px = trunc(7 × 너비 + 0.49).
_DIGIT_PX = 7
_DEFAULT_WIDTH = 64 / 7   # 표준 열 너비(화면 표시 8.43자 = 저장 단위 64px/7, 여백 포함)
_DEFAULT_HEIGHT = 15.0    # 표준 행 높이(pt, 20px)
_REF = re.compile(r"\$?([A-Z]{1,3})\$?(\d{1,7})")
_RICH = "{http://schemas.microsoft.com/office/spreadsheetml/2017/richdata}"
_WEB = "{http://schemas.microsoft.com/office/spreadsheetml/2020/richdatawebimage}"


def col_index(letters: str) -> int:
    number = 0
    for char in letters:
        number = number * 26 + ord(char) - 64
    return number


def cell_ref(ref: str) -> tuple[int, int] | None:
    """'B8' → (행 8, 열 2)."""
    found = _REF.fullmatch(ref.strip())
    return (int(found.group(2)), col_index(found.group(1))) if found else None


def range_ref(ref: str) -> tuple[int, int, int, int] | None:
    """'A1:G20' → (위 행, 왼 열, 아래 행, 오른 열)."""
    first, _, last = ref.partition(":")
    start, end = cell_ref(first), cell_ref(last or first)
    if not start or not end:
        return None
    return min(start[0], end[0]), min(start[1], end[1]), max(start[0], end[0]), max(start[1], end[1])


@dataclass
class SheetLayout:
    widths: dict[int, float] = field(default_factory=dict)     # 열(1부터) → 너비(문자 수)
    default_width: float = _DEFAULT_WIDTH
    heights: dict[int, float] = field(default_factory=dict)    # 행(1부터) → 높이(pt)
    default_height: float = _DEFAULT_HEIGHT
    custom_rows: set[int] = field(default_factory=set)        # 높이를 고정한 행(customHeight): Excel이 열 때 내용에 맞추지 않는다
    default_custom: bool = False                               # 높이를 적지 않은 행도 기본 높이로 고정(sheetFormatPr customHeight)
    hidden_cols: set[int] = field(default_factory=set)        # 직접 숨긴 열
    hidden_rows: set[int] = field(default_factory=set)        # 직접 숨긴 행
    folded_cols: set[int] = field(default_factory=set)        # 그룹 접기로 가려진 열
    folded_rows: set[int] = field(default_factory=set)        # 그룹 접기로 가려진 행
    filtered_rows: set[int] = field(default_factory=set)      # 필터 범위 안에서 가려진 행
    merges: list[tuple[int, int, int, int]] = field(default_factory=list)  # (위, 왼, 아래, 오른), 1부터
    checkbox_cells: dict[tuple[int, int], bool] = field(default_factory=dict)  # 칸 안 체크박스(TRUE/FALSE 값)
    pictures: dict[tuple[int, int], str] = field(default_factory=dict)        # 칸 안 그림 → 그림 부분 경로(파일에 그림이 없고 웹 주소만 있으면 빈 글)

    def fixed_height(self, row: int) -> bool:
        """Excel이 파일을 열 때 내용에 맞춰 다시 재지 않는 행(넘치는 글은 잘린다)."""
        return row in self.custom_rows or (self.default_custom and row not in self.heights)

    def col_px(self, column: int) -> int:
        width = self.widths.get(column, self.default_width)
        return 0 if column in self.hidden_cols or column in self.folded_cols else int(_DIGIT_PX * width + 0.49)

    def row_px(self, row: int) -> int:
        if row in self.hidden_rows or row in self.folded_rows or row in self.filtered_rows:
            return 0
        return round(self.heights.get(row, self.default_height) * 96 / 72)

    def shown_col_px(self, column: int) -> int:
        """숨김과 상관없이 열을 펼쳤을 때의 폭."""
        return int(_DIGIT_PX * self.widths.get(column, self.default_width) + 0.49)

    def excluded(self, policy: str, screened: str = "include") -> tuple[set[int], set[int]]:
        """파싱 설정에 따라 결과에서 뺄 (행, 열). policy: 숨긴 행·열(xlsx_hidden), screened: 필터·그룹 접기로 가려진 행·열(xlsx_screened)."""
        rows, cols = (set(self.hidden_rows), set(self.hidden_cols)) if policy == "exclude" else (set(), set())
        if screened == "exclude":
            rows |= self.filtered_rows | self.folded_rows
            cols |= self.folded_cols
        return rows, cols


def _checkbox_styles(archive: zipfile.ZipFile, names: set[str]) -> set[int]:
    """칸 안 체크박스(Excel 365 '삽입 > 확인란') 서식 번호. 기능 속성 묶음에 Checkbox가 있을 때만 본다."""
    bag = next((name for name in names if name.lower().startswith("xl/featurepropertybag/") and name.lower().endswith(".xml")), None)
    if not bag or b'type="Checkbox"' not in archive.read(bag):
        return set()
    root = read_part(archive, "xl/styles.xml")
    xfs = root.find(q("x", "cellXfs")) if root is not None else None
    found = set()
    for index, xf in enumerate(xfs if xfs is not None else []):
        if any(child.tag.endswith("}xfComplement") for child in xf.iter()):
            found.add(index)
    return found


def _index(text: str | None, size: int) -> int | None:
    try:
        number = int(text or "")
    except ValueError:
        return None
    return number if 0 <= number < size else None


def _picture_links(archive: zipfile.ZipFile, part: str | None, nodes) -> list[str | None]:
    """관계 번호(r:id)를 적은 부분에서 순서대로 읽은 그림 부분 경로."""
    root = read_part(archive, part) if part else None
    if root is None:
        return []
    targets = read_rels(archive, part)
    return [targets.get(node.get(q("r", "id")) or "") if node is not None else None for node in nodes(root)]


def cell_pictures(archive: zipfile.ZipFile) -> dict[int, str]:
    """칸 안 그림: {칸의 vm 번호(1부터): 그림 부분 경로}. 칸 값은 옛 프로그램용 #VALUE!로 저장되고, 이 기능이 없는 Excel은 #UNKNOWN!으로 보여 준다.
    칸 vm → valueMetadata → futureMetadata XLRICHVALUE → rdrichvalue rv → 구조 → 그림. 구조는 두 가지다.
    '셀에 배치'한 그림(_localImage)은 richValueRel이, IMAGE 함수 그림(_webimage)은 rdRichValueWebImage의 blip이 그림을 가리킨다.
    IMAGE 함수는 그림을 저장하지 않고 웹 주소만 남기기도 한다(빈 글로 돌려준다. 주소는 열지 않는다)."""
    book = "xl/workbook.xml"
    parts = [typed_target(archive, book, kind) for kind in ("sheetMetadata", "rdRichValue", "rdRichValueStructure")]
    if not all(parts):
        return {}
    metadata, values, structures = (read_part(archive, part) for part in parts)
    if metadata is None or values is None or structures is None:
        return {}
    kinds = [node.get("name") for node in metadata.iter(q("x", "metadataType"))]
    if "XLRICHVALUE" not in kinds:
        return {}
    rich_type = str(kinds.index("XLRICHVALUE") + 1)
    future = next((node for node in metadata.iter(q("x", "futureMetadata")) if node.get("name") == "XLRICHVALUE"), None)
    blocks = [next((node.get("i") for node in block.iter(_RICH + "rvb")), None) for block in future.findall(q("x", "bk"))] \
        if future is not None else []
    shapes = [(node.get("t"), [key.get("n") for key in node.findall(_RICH + "k")]) for node in structures.findall(_RICH + "s")]
    placed = _picture_links(archive, typed_target(archive, book, "richValueRel"), lambda root: list(root))
    fetched = _picture_links(archive, typed_target(archive, book, "rdRichValueWebImage"),
                             lambda root: [node.find(_WEB + "blip") for node in root.findall(_WEB + "webImageSrd")])
    sources = {"_localImage": ("_rvRel:LocalImageIdentifier", placed), "_webimage": ("WebImageIdentifier", fetched)}
    images: dict[int, str] = {}
    rich_values = values.findall(_RICH + "rv")
    for number, node in enumerate(rich_values):
        shape = _index(node.get("s"), len(shapes))
        if shape is None or shapes[shape][0] not in sources:
            continue
        key, linked = sources[shapes[shape][0]]
        fields = dict(zip(shapes[shape][1], (value.text for value in node.findall(_RICH + "v"))))
        link = _index(fields.get(key), len(linked))
        if link is not None and (linked[link] or shapes[shape][0] == "_webimage"):
            images[number] = linked[link] or ""
    pictures: dict[int, str] = {}
    held = metadata.find(q("x", "valueMetadata"))
    for vm, block in enumerate(held.findall(q("x", "bk")) if held is not None else [], start=1):
        record = block.find(q("x", "rc"))
        if record is None or record.get("t") != rich_type:
            continue
        future_index = _index(record.get("v"), len(blocks))
        value = _index(blocks[future_index], len(rich_values)) if future_index is not None else None
        if value is not None and value in images:
            pictures[vm] = images[value]
    return pictures


def sheet_parts(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    workbook = read_part(archive, "xl/workbook.xml")
    if workbook is None:
        return []
    rels = read_rels(archive, "xl/workbook.xml")
    return [(sheet.get("name") or "", rels.get(sheet.get(q("r", "id")) or "", "")) for sheet in workbook.iter(q("x", "sheet"))]


CONCEALED_STATES = frozenset({"hidden", "veryHidden"})


def concealed_sheets(path) -> set[str]:
    """시트 탭에 나오지 않는 시트(숨김·매우 숨김)의 이름. 통합문서가 아니거나 읽을 수 없으면 빈 집합."""
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        return set()
    with archive:
        workbook = read_part(archive, "xl/workbook.xml")
        if workbook is None:
            return set()
        return {sheet.get("name") or "" for sheet in workbook.iter(q("x", "sheet")) if sheet.get("state") in CONCEALED_STATES}


def _table_filters(archive: zipfile.ZipFile, part: str, names: set[str]) -> list[tuple[int, int, int, int]]:
    ranges = []
    for target in read_rels(archive, part).values():
        if not re.fullmatch(r"xl/tables/[^/]+\.xml", target) or target not in names:
            continue
        root = read_part(archive, target)
        if root is not None and root.find(q("x", "autoFilter")) is not None:
            found = range_ref(root.get("ref", ""))
            if found:
                ranges.append(found)
    return ranges


def _read_sheet(data: bytes, checkbox_styles: set[int], filters: list[tuple[int, int, int, int]],
                pictures: dict[int, str] | None = None) -> SheetLayout:
    layout = SheetLayout()
    base_width = None
    hidden_candidates: dict[int, int] = {}  # 숨긴 행 → 그룹 수준
    for _, element in ET.iterparse(io.BytesIO(data), events=("end",)):
        tag = element.tag.rsplit("}", 1)[-1]
        if tag == "sheetFormatPr":
            try:
                if element.get("defaultColWidth"):
                    layout.default_width = float(element.get("defaultColWidth"))
                elif element.get("baseColWidth"):
                    base_width = float(element.get("baseColWidth"))
                if element.get("defaultRowHeight"):
                    layout.default_height = float(element.get("defaultRowHeight"))
                layout.default_custom = element.get("customHeight") in ("1", "true")
            except ValueError:
                pass
        elif tag == "col":
            try:
                low, high = int(element.get("min", "0")), int(element.get("max", "0"))
                width = float(element.get("width")) if element.get("width") else None
            except ValueError:
                continue
            hidden = element.get("hidden") in ("1", "true")
            folded = hidden and int(element.get("outlineLevel", "0") or 0) > 0
            for column in range(max(1, low), min(high, 16_384) + 1):
                if width is not None:
                    layout.widths[column] = width
                if folded:
                    layout.folded_cols.add(column)
                elif hidden:
                    layout.hidden_cols.add(column)
        elif tag == "row":
            try:
                number = int(element.get("r", "0"))
            except ValueError:
                number = 0
            if number:
                if element.get("ht"):
                    try:
                        layout.heights[number] = float(element.get("ht"))
                    except ValueError:
                        pass
                    else:
                        if element.get("customHeight") in ("1", "true"):
                            layout.custom_rows.add(number)
                if element.get("hidden") in ("1", "true"):
                    hidden_candidates[number] = int(element.get("outlineLevel", "0") or 0)
            element.clear()
        elif tag == "c":
            if pictures and element.get("vm"):
                ref = cell_ref(element.get("r", ""))
                vm = _index(element.get("vm"), 1 << 31)
                if ref and vm in pictures:
                    layout.pictures[ref] = pictures[vm]
            if checkbox_styles and element.get("t") == "b":
                try:
                    style = int(element.get("s", "0") or 0)
                except ValueError:
                    style = 0
                ref = cell_ref(element.get("r", ""))
                value = next((child.text for child in element if child.tag.endswith("}v")), None)
                if style in checkbox_styles and ref and value in ("0", "1"):
                    layout.checkbox_cells[ref] = value == "1"
        elif tag == "autoFilter":
            found = range_ref(element.get("ref", ""))
            if found:
                filters = [*filters, found]
        elif tag == "mergeCell":
            found = range_ref(element.get("ref", ""))
            if found and found[:2] != found[2:]:
                layout.merges.append(found)
    if base_width is not None and layout.default_width == _DEFAULT_WIDTH:
        # 기본 열 폭: 글자 폭 × baseColWidth + 여백 5px을 8px 단위로 올린다(baseColWidth 8 → 64px).
        layout.default_width = (-(-(_DIGIT_PX * base_width + 5) // 8) * 8) / _DIGIT_PX
    for number, level in hidden_candidates.items():
        if level > 0:
            layout.folded_rows.add(number)
        elif any(top < number <= bottom for top, _, bottom, _ in filters):  # 머리 행(top) 아래만 필터 대상
            layout.filtered_rows.add(number)
        else:
            layout.hidden_rows.add(number)
    return layout


def read_layouts(path, sheets: set[str] | None = None) -> dict[str, SheetLayout]:
    """{시트 이름: 배치}. 통합문서가 아니거나 읽을 수 없는 시트는 빠진다."""
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        return {}
    layouts: dict[str, SheetLayout] = {}
    with archive:
        names = set(archive.namelist())
        styles = _checkbox_styles(archive, names)
        pictures = cell_pictures(archive)
        for title, part in sheet_parts(archive):
            if (sheets is not None and title not in sheets) or part not in names:
                continue
            info = archive.getinfo(part)
            data = archive.read(info)
            if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data:
                continue
            try:
                layouts[title] = _read_sheet(data, styles, _table_filters(archive, part, names), pictures)
            except ET.ParseError:
                continue
    return layouts


def col_letters(column: int) -> str:
    letters = ""
    while column:
        column, rest = divmod(column - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def describe_ranges(numbers: set[int], letters: bool = False) -> str:
    """{4,5,6,9} → '4~6, 9' (letters면 'D~F, I')."""
    if not numbers:
        return ""
    ordered = sorted(numbers)
    spans, start, last = [], ordered[0], ordered[0]
    for number in ordered[1:]:
        if number == last + 1:
            last = number
            continue
        spans.append((start, last))
        start = last = number
    spans.append((start, last))
    name = col_letters if letters else str
    return ", ".join(name(a) if a == b else f"{name(a)}~{name(b)}" for a, b in spans[:12]) + (" …" if len(spans) > 12 else "")


# ---------------------------------------------------------------- 인쇄용 머리글·바닥글

_PRINT_CODE = re.compile(r'&(?:"[^"]*"|K(?:[0-9A-Fa-f]{6}|\d{2}[+-]\d{3})|\d{1,3}|[A-Za-z]|&)')


def print_texts(root) -> list[str]:
    """시트의 인쇄용 머리글·바닥글 글(왼쪽·가운데·오른쪽마다 한 줄). 쪽 번호·날짜 같은 자동 값과 글꼴 코드는 뺀다."""
    holder, out = root.find(q("x", "headerFooter")) if root is not None else None, []
    for item in holder if holder is not None else ():
        for section in re.split(r"&[LCR]", item.text or ""):
            lines = _PRINT_CODE.sub(lambda code: "&" if code.group(0) == "&&" else " ", section).splitlines()
            out += [line for line in (" ".join(line.split()) for line in lines) if any(ch.isalnum() for ch in line) and line not in out]
    return out
