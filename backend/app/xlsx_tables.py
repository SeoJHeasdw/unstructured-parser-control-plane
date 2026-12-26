"""원본 보기의 Excel 표('표 서식')와 피벗 표 겉모양(보기 전용).

표 스타일은 칸 서식이 아니라 표 정의(xl/tables)·피벗 정의(xl/pivotTables)와 스타일 이름에서 온다. 영역(머리글·줄무늬·합계 행 등)마다
차등 서식을 정한 순서대로 깔고, 칸에 직접 준 서식이 그 위에 온다(Excel과 같다). 자동 필터 단추 자리도 준다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import xml.etree.ElementTree as ET
import zipfile

from app.format_readers.ooxml import q, read_part, read_rels
from app.xlsx_layout import range_ref
from app.xlsx_table_styles import PRESETS
from app.office_colors import _CELL_THEME, Palette, _tinted
from app.xlsx_view import _BORDER

Box = tuple[int, int, int, int]  # (위, 왼, 아래, 오른), 1부터

# 낮은 것부터: 뒤에 오는 영역이 앞 영역의 같은 속성을 덮는다(ECMA-376 18.8.40).
TABLE_ORDER = ("wholeTable", "firstColumnStripe", "secondColumnStripe", "firstRowStripe", "secondRowStripe", "lastColumn", "firstColumn",
               "headerRow", "totalRow", "firstHeaderCell", "lastHeaderCell", "firstTotalCell", "lastTotalCell")
PIVOT_ORDER = ("wholeTable", "firstColumnStripe", "secondColumnStripe", "firstRowStripe", "secondRowStripe", "firstColumn", "headerRow",
               "firstHeaderCell", "firstSubtotalColumn", "secondSubtotalColumn", "thirdSubtotalColumn", "firstColumnSubheading",
               "secondColumnSubheading", "thirdColumnSubheading", "firstRowSubheading", "secondRowSubheading", "thirdRowSubheading",
               "blankRow", "firstSubtotalRow", "secondSubtotalRow", "thirdSubtotalRow", "lastColumn", "totalRow", "pageFieldLabels",
               "pageFieldValues")
_SUBHEADING = ("firstRowSubheading", "secondRowSubheading", "thirdRowSubheading")
_SUBTOTAL = ("firstSubtotalRow", "secondSubtotalRow", "thirdSubtotalRow")


@dataclass
class StyledArea:
    regions: list[tuple[str, Box]] = field(default_factory=list)
    buttons: list[tuple[int, int]] = field(default_factory=list)  # 자동 필터 단추가 있는 칸


def _flag(value: str | None, default: bool) -> bool:
    return default if value is None else value in ("1", "true")


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _stripes(name_first: str, name_second: str, start: int, end: int, sizes: tuple[int, int], make) -> list[tuple[str, Box]]:
    out, index, first = [], start, True
    while index <= end:
        size = max(1, sizes[0] if first else sizes[1])
        out.append((name_first if first else name_second, make(index, min(end, index + size - 1))))
        index += size
        first = not first
    return out


def _table_area(root: ET.Element, style_sizes: dict[str, int]) -> StyledArea | None:
    box = range_ref(root.get("ref", ""))
    if box is None:
        return None
    top, left, bottom, right = box
    header = _int(root.get("headerRowCount"), 1)
    total = _int(root.get("totalsRowCount"), 0)
    info = root.find(q("x", "tableStyleInfo"))
    get = info.get if info is not None else (lambda key, default=None: default)
    area = StyledArea()
    body_top, body_bottom = top + header, bottom - total
    regions = area.regions
    regions.append(("wholeTable", box))
    if _flag(get("showColumnStripes"), False) and body_top <= body_bottom:
        regions += _stripes("firstColumnStripe", "secondColumnStripe", left, right,
                            (style_sizes.get("firstColumnStripe", 1), style_sizes.get("secondColumnStripe", 1)),
                            lambda a, b: (body_top, a, body_bottom, b))
    if _flag(get("showRowStripes"), True) and body_top <= body_bottom:
        regions += _stripes("firstRowStripe", "secondRowStripe", body_top, body_bottom,
                            (style_sizes.get("firstRowStripe", 1), style_sizes.get("secondRowStripe", 1)),
                            lambda a, b: (a, left, b, right))
    if _flag(get("showLastColumn"), False):
        regions.append(("lastColumn", (top, right, bottom, right)))
    if _flag(get("showFirstColumn"), False):
        regions.append(("firstColumn", (top, left, bottom, left)))
    if header:
        regions.append(("headerRow", (top, left, top + header - 1, right)))
        if _flag(get("showFirstColumn"), False):
            regions.append(("firstHeaderCell", (top, left, top, left)))
        if _flag(get("showLastColumn"), False):
            regions.append(("lastHeaderCell", (top, right, top, right)))
    if total:
        regions.append(("totalRow", (bottom - total + 1, left, bottom, right)))
        if _flag(get("showFirstColumn"), False):
            regions.append(("firstTotalCell", (bottom, left, bottom, left)))
        if _flag(get("showLastColumn"), False):
            regions.append(("lastTotalCell", (bottom, right, bottom, right)))
    if header and root.find(q("x", "autoFilter")) is not None:
        hidden = {_int(column.get("colId"), -1) for column in root.iter(q("x", "filterColumn"))
                  if column.get("hiddenButton") in ("1", "true") or column.get("showButton") in ("0", "false")}
        area.buttons = [(top + header - 1, column) for column in range(left, right + 1) if column - left not in hidden]
    regions.sort(key=lambda item: TABLE_ORDER.index(item[0]))
    return area


def _pivot_area(root: ET.Element) -> StyledArea | None:
    location = root.find(q("x", "location"))
    box = range_ref(location.get("ref", "")) if location is not None else None
    if box is None:
        return None
    top, left, bottom, right = box
    header_row, data_row, data_col = (_int(location.get(key)) for key in ("firstHeaderRow", "firstDataRow", "firstDataCol"))
    info = root.find(q("x", "pivotTableStyleInfo"))
    get = info.get if info is not None else (lambda key, default=None: default)
    area = StyledArea()
    regions = area.regions
    regions.append(("wholeTable", box))
    body_top = top + data_row
    items = list(root.find(q("x", "rowItems")) or []) if root.find(q("x", "rowItems")) is not None else []
    if _flag(get("showRowStripes"), False) and body_top <= bottom:
        regions += _stripes("firstRowStripe", "secondRowStripe", body_top, bottom, (1, 1), lambda a, b: (a, left, b, right))
    if _flag(get("showColStripes"), False) and left + data_col <= right:
        regions += _stripes("firstColumnStripe", "secondColumnStripe", left + data_col, right, (1, 1), lambda a, b: (body_top, a, bottom, b))
    if _flag(get("showRowHeaders"), True) and data_col:
        regions.append(("firstColumn", (body_top, left, bottom, left + data_col - 1)))
    if _flag(get("showColHeaders"), True) and data_row:
        regions.append(("headerRow", (top, left, body_top - 1, right)))
        regions.append(("firstHeaderCell", (top, left, top, left)))
    row_fields = len(list(root.find(q("x", "rowFields")) or [])) if root.find(q("x", "rowFields")) is not None else 0
    for offset, item in enumerate(items):
        row = body_top + offset
        if row > bottom:
            break
        kind = item.get("t", "data")
        depth = _int(item.get("r"), 0)
        if kind == "grand":
            regions.append(("totalRow", (row, left, row, right)))
        elif kind == "blank":
            regions.append(("blankRow", (row, left, row, right)))
        elif kind != "data":
            regions.append((_SUBTOTAL[min(depth, 2)], (row, left, row, right)))
        elif row_fields > 1 and depth + len(item.findall(q("x", "x"))) < row_fields:
            regions.append((_SUBHEADING[min(depth, 2)], (row, left, row, right)))
    columns = root.find(q("x", "colItems"))
    if columns is not None and len(columns) and columns[-1].get("t") == "grand" and _flag(get("showLastColumn"), True):
        regions.append(("lastColumn", (top + header_row, right, bottom, right)))
    pages = len(list(root.find(q("x", "pageFields")) or [])) if root.find(q("x", "pageFields")) is not None else 0
    if pages:
        first = top - pages - 1
        for index in range(pages):
            regions.append(("pageFieldLabels", (first + index, left, first + index, left)))
            regions.append(("pageFieldValues", (first + index, left + 1, first + index, left + 1)))
    if data_col and data_row:
        area.buttons = [(top, left)] if root.get("showDropDowns", "1") not in ("0", "false") else []
    regions.sort(key=lambda item: PIVOT_ORDER.index(item[0]))
    return area


def _preset(name: str, palette: Palette) -> dict[str, dict]:
    def color(value) -> str | None:
        if isinstance(value, str):
            return "#" + value
        if isinstance(value, tuple) and value and isinstance(value[0], int):
            base = palette.colors.get(_CELL_THEME[value[0]]) if 0 <= value[0] < len(_CELL_THEME) else None
            return _tinted(base, value[1] if len(value) > 1 else 0)
        return None

    out = {}
    for element, spec in PRESETS.get(name, {}).items():
        look: dict = {}
        if spec.get("b"):
            look["bold"] = True
        if "c" in spec and color(spec["c"]):
            look["color"] = color(spec["c"])
        if "f" in spec and color(spec["f"]):
            look["fill"] = color(spec["f"])
        for side, (kind, value) in spec.get("e", {}).items():
            width, line = _BORDER.get(kind, (1, "solid"))
            look.setdefault("border", {})[side] = [width, line, color(value) or "#000000"]
        out[element] = look
    return out


def _custom_styles(archive: zipfile.ZipFile, dxfs: list[dict]) -> tuple[dict[str, dict[str, dict]], dict[str, dict[str, int]], str | None, str | None]:
    """통합문서에 저장된 사용자 표 스타일: ({이름: {요소: 서식}}, {이름: {요소: 줄무늬 크기}}, 기본 표 스타일, 기본 피벗 스타일)."""
    root = read_part(archive, "xl/styles.xml")
    block = root.find(q("x", "tableStyles")) if root is not None else None
    styles: dict[str, dict[str, dict]] = {}
    sizes: dict[str, dict[str, int]] = {}
    if block is None:
        return styles, sizes, None, None
    for style in block.findall(q("x", "tableStyle")):
        elements, stripe = {}, {}
        for element in style.findall(q("x", "tableStyleElement")):
            index = _int(element.get("dxfId"), -1)
            if 0 <= index < len(dxfs):
                elements[element.get("type", "")] = dxfs[index]
            if element.get("size"):
                stripe[element.get("type", "")] = _int(element.get("size"), 1)
        styles[style.get("name", "")] = elements
        sizes[style.get("name", "")] = stripe
    return styles, sizes, block.get("defaultTableStyle"), block.get("defaultPivotStyle")


def _merge(target: dict, look: dict, box: Box, row: int, col: int) -> None:
    """영역 서식 하나를 칸에 덮는다. 테두리: 영역 바깥 변은 left·right·top·bottom, 안쪽 변은 vertical·horizontal."""
    for key, value in look.items():
        if key in ("border", "format"):
            continue
        target[key] = value
    edges = look.get("border")
    if not edges:
        return
    top, left, bottom, right = box
    border = dict(target.get("border", {}))
    for side, outer, inner in (("top", row == top, "horizontal"), ("bottom", row == bottom, "horizontal"),
                               ("left", col == left, "vertical"), ("right", col == right, "vertical")):
        edge = edges.get(side) if outer else edges.get(inner)
        if edge:
            border[side] = edge
    target["border"] = border


def read_styled_areas(archive: zipfile.ZipFile, part: str, palette: Palette, dxfs: list[dict]) -> tuple[dict[tuple[int, int], dict], set[tuple[int, int]]]:
    """({(행, 열): 표·피벗 스타일 서식}, 자동 필터 단추가 있는 칸). 칸 서식보다 아래에 깔린다."""
    names = set(archive.namelist())
    custom, sizes, default_table, default_pivot = _custom_styles(archive, dxfs)
    looks: dict[tuple[int, int], dict] = {}
    buttons: set[tuple[int, int]] = set()
    for target in read_rels(archive, part).values():
        pivot = bool(re.fullmatch(r"xl/pivotTables/[^/]+\.xml", target))
        if not (pivot or re.fullmatch(r"xl/tables/[^/]+\.xml", target)) or target not in names:
            continue
        root = read_part(archive, target)
        if root is None:
            continue
        info = root.find(q("x", "pivotTableStyleInfo" if pivot else "tableStyleInfo"))
        name = info.get("name") if info is not None else None
        if info is not None and name is None:
            name = default_pivot if pivot else default_table
        style = custom.get(name or "") or (_preset(name, palette) if name else {})
        area = _pivot_area(root) if pivot else _table_area(root, sizes.get(name or "", {}))
        if area is None:
            continue
        buttons.update(area.buttons)
        for element, box in area.regions:
            look = style.get(element)
            if not look:
                continue
            top, left, bottom, right = box
            if (bottom - top + 1) * (right - left + 1) > 400_000:
                continue
            for row in range(top, bottom + 1):
                for col in range(left, right + 1):
                    _merge(looks.setdefault((row, col), {}), look, box, row, col)
    return looks, buttons


def sheet_filter_buttons(node: ET.Element | None) -> set[tuple[int, int]]:
    """시트 자동 필터(표가 아닌 범위)의 머리 칸."""
    box = range_ref(node.get("ref", "")) if node is not None else None
    if box is None:
        return set()
    hidden = {_int(column.get("colId"), -1) for column in node.iter(q("x", "filterColumn"))
              if column.get("hiddenButton") in ("1", "true") or column.get("showButton") in ("0", "false")}
    return {(box[0], column) for column in range(box[1], box[3] + 1) if column - box[1] not in hidden}


def layer(base: dict | None, cell: dict) -> dict:
    """표 스타일(아래) 위에 칸 서식(위). 테두리는 변마다."""
    if not base:
        return cell
    merged = {key: value for key, value in base.items() if key != "border"}
    merged.update({key: value for key, value in cell.items() if key != "border"})
    border = {side: edge for side, edge in base.get("border", {}).items() if side in ("top", "right", "bottom", "left")}
    border.update(cell.get("border", {}))
    if border:
        merged["border"] = border
    return {key: value for key, value in merged.items() if value is not None}
