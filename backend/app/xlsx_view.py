"""원본 보기가 Excel 화면처럼 그리는 워크시트 겉모양: 칸 서식(글꼴·채우기·테두리·줄 바꿈), 칸 안 서식 조각,
셀 위 도형·글상자·그림·선·차트 자리, 양식 컨트롤, 메모. 파싱·자동 대조 규칙에는 쓰지 않는다(보기 전용).

도형 위치는 칸 기준(행, 열, 칸 안 px)으로 준다: 화면이 실제로 그린 열 너비·행 높이에 맞춰 놓도록.
"""
from __future__ import annotations

import colorsys
from dataclasses import dataclass, field
import io
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile

from app.format_readers.ooxml import MAX_PART, q, read_part, read_rels, typed_target
from app.textnorm import map_drawing_run, map_symbol_font_text
from app.xlsx_controls import _ANCHOR, _CHECKED, _KINDS, _MAX_VML, _OBJECT, _SHAPE, MARKS, _label, _merged_origin
from app.xlsx_layout import SheetLayout, cell_ref, col_letters

EMU_PX = 9525                  # 914400 EMU = 1인치 = 96px
# 원본 보기가 그리는 그림 형식(TIFF는 PNG로 바꿔 보낸다). EMF·WMF는 브라우저가 그리지 못해 자리만 표시한다.
MEDIA_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "jfif": "image/jpeg", "gif": "image/gif",
               "bmp": "image/bmp", "webp": "image/webp", "tif": "image/tiff", "tiff": "image/tiff"}
DRAWABLE = frozenset(MEDIA_TYPES)
MAX_MEDIA_BYTES = 32 * 1024 * 1024
MAX_DRAWINGS = 400
MAX_NOTE = 1_000
_HEX = re.compile(r"[0-9A-Fa-f]{6}")
# 테마 색 이름(clrScheme 순서)과 칸 서식의 테마 번호(0=lt1, 1=dk1, 2=lt2, 3=dk2 …: 앞 두 쌍이 바뀌어 있다)
_CELL_THEME = ("lt1", "dk1", "lt2", "dk2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6", "hlink", "folHlink")
_ALIAS = {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2"}
_OFFICE = {"dk1": "000000", "lt1": "FFFFFF", "dk2": "44546A", "lt2": "E7E6E6", "accent1": "4472C4", "accent2": "ED7D31",
           "accent3": "A5A5A5", "accent4": "FFC000", "accent5": "5B9BD5", "accent6": "70AD47", "hlink": "0563C1", "folHlink": "954F72"}
_PRESET = {"black": "000000", "white": "FFFFFF", "red": "FF0000", "green": "008000", "blue": "0000FF", "yellow": "FFFF00",
           "gray": "808080", "grey": "808080", "darkGray": "A9A9A9", "lightGray": "D3D3D3", "orange": "FFA500", "navy": "000080"}
_UNDERLINE = {"single": "single", "double": "double", "singleAccounting": "single", "doubleAccounting": "double"}
_BORDER = {"thin": (1, "solid"), "medium": (2, "solid"), "thick": (3, "solid"), "hair": (1, "dotted"), "dotted": (1, "dotted"),
           "dashed": (1, "dashed"), "dashDot": (1, "dashed"), "dashDotDot": (1, "dashed"), "double": (3, "double"),
           "mediumDashed": (2, "dashed"), "mediumDashDot": (2, "dashed"), "mediumDashDotDot": (2, "dashed"), "slantDashDot": (2, "dashed")}
# 무늬 채우기: 전경색이 차지하는 비율로 섞어 한 색으로 그린다.
_PATTERN = {"solid": 1.0, "darkGray": .75, "mediumGray": .5, "lightGray": .25, "gray125": .125, "gray0625": .0625}
_ALIGN = {"l": "left", "ctr": "center", "r": "right", "just": "justify", "dist": "justify"}
_TEXT_ANCHOR = {"t": "top", "ctr": "middle", "b": "bottom"}
_DASH = {"solid": "solid", "dot": "dotted", "sysDot": "dotted", "sysDash": "dashed", "dash": "dashed", "lgDash": "dashed",
         "dashDot": "dashed", "lgDashDot": "dashed", "lgDashDotDot": "dashed", "sysDashDot": "dashed", "sysDashDotDot": "dashed"}
_CHARTS = {"barChart": "막대", "bar3DChart": "막대", "lineChart": "꺾은선", "line3DChart": "꺾은선", "pieChart": "원형",
           "pie3DChart": "원형", "doughnutChart": "도넛형", "ofPieChart": "원형", "areaChart": "영역", "area3DChart": "영역",
           "scatterChart": "분산형", "radarChart": "방사형", "bubbleChart": "거품형", "stockChart": "주식형", "surfaceChart": "표면형",
           "surface3DChart": "표면형"}
_C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
_OBJECTS = {"sp", "pic", "grpSp", "cxnSp", "graphicFrame", "AlternateContent"}


@dataclass
class Palette:
    """테마 색·글꼴과 통합문서의 색 번호표."""
    colors: dict[str, str] = field(default_factory=lambda: dict(_OFFICE))
    fonts: dict[str, str] = field(default_factory=dict)      # '+mn-lt' · '+mn-ea' · '+mj-lt' · '+mj-ea' → 글꼴 이름
    indexed: list[str] = field(default_factory=list)

    def scheme(self, name: str | None) -> str | None:
        return self.colors.get(_ALIAS.get(name or "", name or ""))

    def typeface(self, name: str | None) -> str | None:
        if not name:
            return None
        return self.fonts.get(name) or None if name.startswith("+") else name

    def cell(self, color) -> str | None:
        """openpyxl 색(칸 서식) → '#RRGGBB'. 자동·시스템 색이면 None."""
        if color is None:
            return None
        kind = getattr(color, "type", None)
        if kind == "rgb":
            value = color.rgb if isinstance(color.rgb, str) else ""
            base = value[-6:] if len(value) >= 6 else None
        elif kind == "theme":
            index = color.theme
            base = self.colors.get(_CELL_THEME[index]) if isinstance(index, int) and 0 <= index < len(_CELL_THEME) else None
        elif kind == "indexed":
            index = color.indexed
            table = self.indexed or []
            base = table[index][-6:] if isinstance(index, int) and 0 <= index < min(len(table), 64) else None
        else:
            return None
        return _tinted(base, float(getattr(color, "tint", 0) or 0))

    def attrs(self, node: ET.Element | None) -> str | None:
        """서식 조각의 <color rgb|theme|indexed tint>."""
        if node is None or node.get("auto") in ("1", "true"):
            return None
        tint = _float(node.get("tint"))
        if node.get("rgb"):
            return _tinted(node.get("rgb", "")[-6:], tint)
        if node.get("theme") is not None:
            index = _int(node.get("theme"))
            return _tinted(self.colors.get(_CELL_THEME[index]) if index is not None and 0 <= index < len(_CELL_THEME) else None, tint)
        if node.get("indexed") is not None:
            index = _int(node.get("indexed"))
            return _tinted(self.indexed[index][-6:] if index is not None and 0 <= index < min(len(self.indexed), 64) else None, tint)
        return None


def _int(text) -> int | None:
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _float(text, default: float = 0.0) -> float:
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def _rgb(base: str) -> tuple[float, float, float]:
    return tuple(int(base[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, round(value * 255))):02X}" for value in rgb)


def _tinted(base: str | None, tint: float) -> str | None:
    """칸 서식의 tint: HLS 밝기를 어둡게(음수)·밝게(양수)."""
    if not base or not _HEX.fullmatch(base):
        return None
    if not tint:
        return "#" + base.upper()
    hue, light, sat = colorsys.rgb_to_hls(*_rgb(base))
    light = light * (1 + tint) if tint < 0 else light * (1 - tint) + tint
    return _hex(colorsys.hls_to_rgb(hue, light, sat))


def _blend(front: str, back: str, share: float) -> str:
    a, b = _rgb(front[1:]), _rgb(back[1:])
    return _hex(tuple(x * share + y * (1 - share) for x, y in zip(a, b)))


def read_palette(archive: zipfile.ZipFile, indexed: list[str] | None = None) -> Palette:
    palette = Palette(indexed=list(indexed or []))
    theme = typed_target(archive, "xl/workbook.xml", "theme") or "xl/theme/theme1.xml"
    root = read_part(archive, theme)
    if root is None:
        return palette
    scheme = root.find(f".//{q('a', 'clrScheme')}")
    for node in scheme if scheme is not None else []:
        found = _base(node)
        if found:
            palette.colors[node.tag.rsplit("}", 1)[-1]] = found
    for key, tag in (("mj", "majorFont"), ("mn", "minorFont")):
        node = root.find(f".//{q('a', tag)}")
        if node is None:
            continue
        latin, east = node.find(q("a", "latin")), node.find(q("a", "ea"))
        hangul = next((font.get("typeface") for font in node.findall(q("a", "font")) if font.get("script") == "Hang"), None)
        palette.fonts[f"+{key}-lt"] = latin.get("typeface", "") if latin is not None else ""
        palette.fonts[f"+{key}-ea"] = (east.get("typeface", "") if east is not None else "") or hangul or ""
    return palette


def _base(node: ET.Element) -> str | None:
    """테마 색 항목(<a:dk1> 등) 안의 기준 색."""
    for child in node:
        tag = child.tag.rsplit("}", 1)[-1]
        value = child.get("lastClr") if tag == "sysClr" else child.get("val") if tag == "srgbClr" else None
        if value and _HEX.fullmatch(value):
            return value.upper()
    return None


# ---------------------------------------------------------------- 칸 서식

def default_font(book) -> dict:
    try:
        font = book._fonts[0]
        return {"name": font.name or "Calibri", "size": float(font.sz or 11)}
    except Exception:  # noqa: BLE001 — 서식표가 없는 통합문서
        return {"name": "Calibri", "size": 11.0}


def cell_style(item, palette: Palette, base: dict) -> dict:
    """칸 한 개의 화면 서식(기본 글꼴과 같은 값은 뺀다). 맞춤은 source_preview.cell_alignment가 따로 준다."""
    style: dict = {}
    font = getattr(item, "font", None)
    if font is not None:
        if font.b:
            style["bold"] = True
        if font.i:
            style["italic"] = True
        if font.u and font.u != "none":
            style["underline"] = _UNDERLINE.get(font.u, "single")
        if font.strike:
            style["strike"] = True
        size = _float(font.sz, base["size"])
        if size and abs(size - base["size"]) > 0.01:
            style["size"] = size
        if font.name and font.name != base["name"]:
            style["font"] = font.name
        color = palette.cell(font.color)
        if color and color != "#000000":
            style["color"] = color
    raw_fill = getattr(item, "fill", None)
    fill = _fill(raw_fill, palette)
    if fill:
        style["fill"] = fill
    gradient = _gradient(raw_fill, palette)
    if gradient:
        style["gradient"] = gradient
    border = getattr(item, "border", None)
    for side in ("top", "right", "bottom", "left"):
        edge = getattr(border, side, None) if border is not None else None
        kind = getattr(edge, "style", None)
        if kind and kind != "none":
            width, line = _BORDER.get(kind, (1, "solid"))
            style.setdefault("border", {})[side] = [width, line, palette.cell(edge.color) or "#000000"]
    diagonal = getattr(border, "diagonal", None) if border is not None else None
    if diagonal is not None and getattr(diagonal, "style", None) not in (None, "none") and (border.diagonalUp or border.diagonalDown):
        width, line = _BORDER.get(diagonal.style, (1, "solid"))
        style["diagonal"] = [width, line, palette.cell(diagonal.color) or "#000000", bool(border.diagonalUp), bool(border.diagonalDown)]
    alignment = getattr(item, "alignment", None)
    if alignment is not None:
        if alignment.wrap_text:
            style["wrap"] = True
        if alignment.shrink_to_fit:
            style["shrink"] = True
        indent = _int(alignment.indent) or 0
        if indent > 0:
            style["indent"] = min(indent, 250)
        rotation = _int(alignment.text_rotation) or 0
        if rotation:
            style["rotate"] = rotation  # 1~90 위로, 91~180 아래로(90 넘는 값 − 90), 255 세로 쓰기
    return style


def _gradient(fill, palette: Palette) -> dict | None:
    """그라데이션 채우기: 선형(각도, 0 = 왼쪽→오른쪽, 시계 방향)이나 경로형(가운데에서 퍼짐)과 색 멈춤점."""
    if fill is None or getattr(fill, "tagname", "") != "gradientFill":
        return None
    stops = [[round(_float(getattr(stop, "position", 0)), 4), palette.cell(stop.color) or "#FFFFFF"] for stop in (getattr(fill, "stop", None) or [])]
    if len(stops) < 2:
        return None
    if getattr(fill, "type", "linear") == "path":
        return {"type": "path", "stops": stops, "center": [round(_float(fill.left), 3), round(_float(fill.top), 3)]}
    return {"type": "linear", "degree": round(_float(getattr(fill, "degree", 0)), 2), "stops": stops}


def read_dxfs(archive: zipfile.ZipFile, palette: Palette) -> list[dict]:
    """차등 서식(styles.xml의 dxfs): 조건부 서식·표 스타일이 칸 서식 위에 덧씌우는 글꼴·채우기·테두리·표시 형식."""
    root = read_part(archive, typed_target(archive, "xl/workbook.xml", "styles") or "xl/styles.xml")
    block = root.find(q("x", "dxfs")) if root is not None else None
    return [dxf_look(node, palette) for node in (block if block is not None else [])]


def dxf_look(node: ET.Element, palette: Palette) -> dict:
    look: dict = {}
    font = node.find(q("x", "font"))
    if font is not None:
        for key, tag in (("bold", "b"), ("italic", "i"), ("strike", "strike")):
            flag = font.find(q("x", tag))
            if flag is not None:
                look[key] = flag.get("val", "1") not in ("0", "false")
        underline = font.find(q("x", "u"))
        if underline is not None:
            look["underline"] = None if underline.get("val") == "none" else _UNDERLINE.get(underline.get("val", "single"), "single")
        color = palette.attrs(font.find(q("x", "color")))
        if color:
            look["color"] = color
    pattern = node.find(f"{q('x', 'fill')}/{q('x', 'patternFill')}")
    if pattern is not None:
        kind = pattern.get("patternType")
        front, back = palette.attrs(pattern.find(q("x", "fgColor"))), palette.attrs(pattern.find(q("x", "bgColor")))
        if kind == "none":
            look["fill"] = None
        elif kind in (None, "solid"):
            # 차등 서식의 단색 채우기는 bgColor가 칸 색이다(Excel).
            if back or front:
                look["fill"] = back or front
        elif front:
            look["fill"] = _blend(front, back or "#FFFFFF", _PATTERN.get(kind, .5))
    border = node.find(q("x", "border"))
    for edge in border if border is not None else []:
        side, kind = edge.tag.rsplit("}", 1)[-1], edge.get("style")
        if side in ("top", "right", "bottom", "left", "horizontal", "vertical") and kind and kind != "none":
            width, line = _BORDER.get(kind, (1, "solid"))
            look.setdefault("border", {})[side] = [width, line, palette.attrs(edge.find(q("x", "color"))) or "#000000"]
    number = node.find(q("x", "numFmt"))
    if number is not None and number.get("formatCode"):
        look["format"] = number.get("formatCode")
    return look


def _fill(fill, palette: Palette) -> str | None:
    if fill is None:
        return None
    if getattr(fill, "tagname", "") == "gradientFill":
        stops = list(getattr(fill, "stop", None) or [])
        return palette.cell(stops[0].color) if stops else None
    kind = getattr(fill, "patternType", None)
    if not kind or kind == "none":
        return None
    front = palette.cell(fill.fgColor)
    if kind == "solid":
        return front
    back = palette.cell(fill.bgColor) or "#FFFFFF"
    return _blend(front or "#000000", back, _PATTERN.get(kind, .5))


def rich_cells(archive: zipfile.ZipFile, part: str, window: tuple[int, int, int, int], palette: Palette) -> dict[tuple[int, int], list[dict]]:
    """{(행, 열): 서식 조각}: 한 칸 안에서 글자마다 서식이 다른 칸(일부만 굵게·빨갛게 등). 조각 서식이 없으면 빠진다."""
    top, left, bottom, right = window
    wanted: dict[int, list[tuple[int, int]]] = {}
    found: dict[tuple[int, int], list[dict]] = {}
    try:
        info = archive.getinfo(part)
    except KeyError:
        return {}
    if info.file_size > MAX_PART:
        return {}
    data = archive.read(info)
    if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data:
        return {}
    try:
        for _, element in ET.iterparse(io.BytesIO(data), events=("end",)):
            tag = element.tag.rsplit("}", 1)[-1]
            if tag == "c":
                ref = cell_ref(element.get("r", ""))
                if ref and top <= ref[0] <= bottom and left <= ref[1] <= right:
                    kind = element.get("t")
                    if kind == "s":
                        index = _int(element.findtext(q("x", "v")))
                        if index is not None:
                            wanted.setdefault(index, []).append(ref)
                    elif kind == "inlineStr":
                        node = element.find(q("x", "is"))
                        runs = _runs(node, palette) if node is not None else None
                        if runs:
                            found[ref] = runs
                element.clear()
            elif tag == "row":
                if (_int(element.get("r")) or 0) > bottom:
                    break
                element.clear()
    except ET.ParseError:
        return found
    shared = typed_target(archive, "xl/workbook.xml", "sharedStrings")
    if not wanted or not shared:
        return found
    try:
        info = archive.getinfo(shared)
    except KeyError:
        return found
    if info.file_size > MAX_PART:
        return found
    data = archive.read(info)
    if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data:
        return found
    last, index = max(wanted), -1
    try:
        for _, element in ET.iterparse(io.BytesIO(data), events=("end",)):
            if element.tag != q("x", "si"):
                continue
            index += 1
            if index in wanted:
                runs = _runs(element, palette)
                if runs:
                    for ref in wanted[index]:
                        found[ref] = runs
            element.clear()
            if index >= last:
                break
    except ET.ParseError:
        pass
    return found


def _flag(node: ET.Element | None) -> bool:
    return node is not None and node.get("val", "1") not in ("0", "false")


def _runs(node: ET.Element, palette: Palette) -> list[dict] | None:
    runs = node.findall(q("x", "r"))
    if not runs or all(run.find(q("x", "rPr")) is None for run in runs):
        return None
    out = []
    for run in runs:
        text = "".join(part.text or "" for part in run.findall(q("x", "t")))
        piece: dict = {}
        props = run.find(q("x", "rPr"))
        font = None
        if props is not None:
            if _flag(props.find(q("x", "b"))):
                piece["bold"] = True
            if _flag(props.find(q("x", "i"))):
                piece["italic"] = True
            if _flag(props.find(q("x", "strike"))):
                piece["strike"] = True
            underline = props.find(q("x", "u"))
            if underline is not None and underline.get("val", "single") != "none":
                piece["underline"] = _UNDERLINE.get(underline.get("val", "single"), "single")
            size = props.find(q("x", "sz"))
            if size is not None and _float(size.get("val")):
                piece["size"] = _float(size.get("val"))
            name = props.find(q("x", "rFont"))
            font = name.get("val") if name is not None else None
            if font:
                piece["font"] = font
            color = palette.attrs(props.find(q("x", "color")))
            if color:
                piece["color"] = color
            script = props.find(q("x", "vertAlign"))
            if script is not None and script.get("val") in ("superscript", "subscript"):
                piece["script"] = "sup" if script.get("val") == "superscript" else "sub"
        piece["text"] = map_symbol_font_text(font, text)[0]
        out.append(piece)
    return out


def note_cells(archive: zipfile.ZipFile, part: str) -> dict[tuple[int, int], str]:
    """{(행, 열): 메모 글}: 칸에 단 메모(스레드 메모는 호환용 메모로 함께 저장된다)."""
    target = typed_target(archive, part, "comments")
    root = read_part(archive, target) if target else None
    notes: dict[tuple[int, int], str] = {}
    for comment in root.iter(q("x", "comment")) if root is not None else ():
        ref = cell_ref(comment.get("ref", ""))
        if ref:
            text = "".join(node.text or "" for node in comment.iter(q("x", "t")))
            notes[ref] = text.strip()[:MAX_NOTE]
    return notes


@dataclass
class SheetScan:
    """시트 XML을 한 번 훑어 얻는 보기 정보: 내용이 끝나는 칸, 보기 설정, 조건부 서식·확장(스파크라인 등), 배경 그림."""
    last_value: tuple[int, int] = (0, 0)     # 값·수식이 있는 마지막 (행, 열)의 각 최댓값
    last_styled: tuple[int, int] = (0, 0)    # 서식만 있는 칸까지 포함한 최댓값
    gridlines: bool = True
    zeros: bool = True                       # sheetView showZeros
    zoom: int = 100
    right_to_left: bool = False
    conditional: list[ET.Element] = field(default_factory=list)
    ext: ET.Element | None = None            # 워크시트 바로 아래 extLst(x14 조건부 서식·스파크라인)
    background: str | None = None            # 시트 배경 그림 관계 id
    auto_filter: ET.Element | None = None    # 시트 자동 필터(표가 아닌 범위)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def scan_sheet(archive: zipfile.ZipFile, part: str) -> SheetScan:
    scan = SheetScan()
    try:
        info = archive.getinfo(part)
    except KeyError:
        return scan
    if info.file_size > MAX_PART:
        return scan
    data = archive.read(info)
    if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data:
        return scan
    depth, row, col = 0, 0, 0
    value_row = value_col = styled_row = styled_col = 0
    try:
        for event, element in ET.iterparse(io.BytesIO(data), events=("start", "end")):
            tag = _local(element.tag)
            if event == "start":
                depth += 1
                if tag == "row":
                    row = _int(element.get("r")) or row + 1
                    col = 0
                continue
            depth -= 1
            if tag == "c":
                ref = cell_ref(element.get("r", "")) if element.get("r") else None
                r, c = ref if ref else (row, col + 1)
                col = c
                if any(_local(child.tag) in ("v", "is", "f") for child in element):
                    value_row, value_col = max(value_row, r), max(value_col, c)
                elif element.get("s", "0") not in ("0", ""):
                    styled_row, styled_col = max(styled_row, r), max(styled_col, c)
                element.clear()
            elif tag == "row":
                element.clear()
            elif tag == "sheetView" and depth == 2:
                scan.gridlines = element.get("showGridLines") not in ("0", "false")
                scan.zeros = element.get("showZeros") not in ("0", "false")
                scan.zoom = max(10, min(400, _int(element.get("zoomScale")) or 100))
                scan.right_to_left = element.get("rightToLeft") in ("1", "true")
            elif tag == "conditionalFormatting" and depth == 1:
                scan.conditional.append(element)
            elif tag == "extLst" and depth == 1:
                scan.ext = element
            elif tag == "picture" and depth == 1:
                scan.background = element.get(q("r", "id"))
            elif tag == "autoFilter" and depth == 1:
                scan.auto_filter = element
    except ET.ParseError:
        pass
    scan.last_value = (value_row, value_col)
    scan.last_styled = (max(value_row, styled_row), max(value_col, styled_col))
    return scan


# ---------------------------------------------------------------- 셀 위 도형

def _color(node: ET.Element | None, palette: Palette, holder: str | None = None) -> tuple[str | None, float]:
    """DrawingML 색 묶음(solidFill 등) → ('#RRGGBB', 불투명도). holder는 도형 서식(style)의 자리 색(phClr)."""
    if node is None:
        return None, 1.0
    for child in node:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "srgbClr":
            base = child.get("val")
        elif tag == "schemeClr":
            base = holder[1:] if child.get("val") == "phClr" and holder else palette.scheme(child.get("val"))
        elif tag == "sysClr":
            base = child.get("lastClr") or ("000000" if child.get("val") == "windowText" else "FFFFFF")
        elif tag == "prstClr":
            base = _PRESET.get(child.get("val") or "")
        elif tag == "scrgbClr":
            base = "".join(f"{round(_float(child.get(key)) / 100000 * 255):02X}" for key in ("r", "g", "b"))
        else:
            continue
        if not base or not _HEX.fullmatch(base):
            return None, 1.0
        return _modified(base.upper(), child)
    return None, 1.0


def _modified(base: str, node: ET.Element) -> tuple[str, float]:
    red, green, blue = _rgb(base)
    alpha = 1.0
    for mod in node:
        tag, value = mod.tag.rsplit("}", 1)[-1], _float(mod.get("val")) / 100000
        if tag == "lumMod" or tag == "lumOff":
            hue, light, sat = colorsys.rgb_to_hls(red, green, blue)
            light = light * value if tag == "lumMod" else light + value
            red, green, blue = colorsys.hls_to_rgb(hue, max(0.0, min(1.0, light)), sat)
        elif tag == "tint":    # 10% 틴트 = 입력 색 10% + 흰색 90%
            red, green, blue = (1 - (1 - c) * value for c in (red, green, blue))
        elif tag == "shade":   # 10% 셰이드 = 입력 색 10% + 검정 90%
            red, green, blue = (c * value for c in (red, green, blue))
        elif tag == "satMod":
            hue, light, sat = colorsys.rgb_to_hls(red, green, blue)
            red, green, blue = colorsys.hls_to_rgb(hue, light, max(0.0, min(1.0, sat * value)))
        elif tag == "alpha":
            alpha = max(0.0, min(1.0, value))
    return _hex((red, green, blue)), round(alpha, 3)


def _style_color(style: ET.Element | None, tag: str, palette: Palette) -> tuple[ET.Element | None, str | None]:
    """도형 서식 참조(<xdr:style><a:fillRef idx> 등): (참조 노드, 그 색). idx 0은 '없음'."""
    ref = style.find(q("a", tag)) if style is not None else None
    if ref is None:
        return None, None
    return ref, _color(ref, palette)[0]


def _shape_fill(props: ET.Element | None, style: ET.Element | None, palette: Palette) -> tuple[str | None, float]:
    ref, holder = _style_color(style, "fillRef", palette)
    for child in props if props is not None else []:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "noFill":
            return None, 1.0
        if tag == "solidFill":
            return _color(child, palette, holder)
        if tag == "gradFill":
            stop = child.find(f".//{q('a', 'gs')}")
            return _color(stop, palette, holder)
        if tag == "pattFill":
            return _color(child.find(q("a", "fgClr")), palette, holder)
        if tag in ("blipFill", "grpFill"):
            return None, 1.0
    if ref is not None and ref.get("idx", "0") != "0":
        return holder, 1.0
    return None, 1.0


def _shape_line(props: ET.Element | None, style: ET.Element | None, palette: Palette) -> dict | None:
    ref, holder = _style_color(style, "lnRef", palette)
    line = props.find(q("a", "ln")) if props is not None else None
    color = None
    width = _float(line.get("w"), 0) / EMU_PX if line is not None and line.get("w") else None
    if line is not None:
        if line.find(q("a", "noFill")) is not None:
            return None
        for tag in ("solidFill", "gradFill"):
            node = line.find(q("a", tag))
            if node is not None:
                color = _color(node.find(f".//{q('a', 'gs')}") if tag == "gradFill" else node, palette, holder)[0]
    if color is None:
        if ref is None or ref.get("idx", "0") == "0":
            return None
        color = holder
        width = width or {"1": 0.75, "2": 1.5, "3": 2.0}.get(ref.get("idx", "1"), 1.0)
    if color is None:
        return None
    dash = line.find(q("a", "prstDash")) if line is not None else None
    result = {"color": color, "width": round(max(0.5, width or 1.0), 2), "dash": _DASH.get(dash.get("val", "solid") if dash is not None else "solid", "solid")}
    if line is not None:
        for end in ("headEnd", "tailEnd"):
            node = line.find(q("a", end))
            if node is not None and node.get("type", "none") != "none":
                result["head" if end == "headEnd" else "tail"] = node.get("type")
    return result


def _text(body: ET.Element | None, style: ET.Element | None, palette: Palette) -> dict | None:
    if body is None:
        return None
    font_ref = style.find(q("a", "fontRef")) if style is not None else None
    base_color = _color(font_ref, palette)[0] if font_ref is not None else None
    base_font = {"major": "+mj", "minor": "+mn"}.get(font_ref.get("idx", "minor") if font_ref is not None else "minor", "+mn")
    level = body.find(f"{q('a', 'lstStyle')}/{q('a', 'lvl1pPr')}/{q('a', 'defRPr')}")
    defaults = _run_style(level, palette, {"size": 11.0, "color": base_color or "#000000",
                                            "font": palette.typeface(base_font + "-lt"), "font_ea": palette.typeface(base_font + "-ea")})
    paragraphs, has_text = [], False
    for paragraph in body.findall(q("a", "p")):
        props = paragraph.find(q("a", "pPr"))
        para_defaults = _run_style(props.find(q("a", "defRPr")) if props is not None else None, palette, defaults)
        runs = []
        for child in paragraph:
            tag = child.tag.rsplit("}", 1)[-1]
            if tag in ("r", "fld"):
                run_props = child.find(q("a", "rPr"))
                look = _run_style(run_props, palette, para_defaults)
                latin = run_props.find(q("a", "latin")) if run_props is not None else None
                sym = run_props.find(q("a", "sym")) if run_props is not None else None
                text = map_drawing_run(latin.get("typeface") if latin is not None else None,
                                       sym.get("typeface") if sym is not None else None, child.findtext(q("a", "t")) or "")[0]
                has_text = has_text or bool(text.strip())
                runs.append({**look, "text": text})
            elif tag == "br":
                runs.append({**para_defaults, "text": "\n"})
        end = paragraph.find(q("a", "endParaRPr"))
        paragraphs.append({"align": _ALIGN.get(props.get("algn", "l") if props is not None else "l", "left"), "runs": runs,
                           "size": _run_style(end, palette, para_defaults)["size"]})
    if not has_text:
        return None
    body_props = body.find(q("a", "bodyPr"))
    get = body_props.get if body_props is not None else (lambda key, default=None: default)
    inset = [round(_float(get(key), default) / EMU_PX, 1) for key, default in
             (("lIns", 91440), ("tIns", 45720), ("rIns", 91440), ("bIns", 45720))]
    vertical = get("vert", "horz")
    return {"anchor": _TEXT_ANCHOR.get(get("anchor", "t"), "top"), "inset": inset, "wrap": get("wrap", "square") != "none",
            "vertical": vertical if vertical in ("vert", "vert270", "eaVert", "wordArtVert", "wordArtVertRtl", "mongolianVert") else None,
            "paragraphs": paragraphs}


def _run_style(props: ET.Element | None, palette: Palette, inherited: dict) -> dict:
    look = dict(inherited)
    if props is None:
        return look
    for key, attr in (("bold", "b"), ("italic", "i")):
        if props.get(attr) is not None:
            look[key] = props.get(attr) in ("1", "true")
    if props.get("u") is not None:
        look["underline"] = None if props.get("u") == "none" else ("double" if props.get("u", "").startswith("dbl") else "single")
    if props.get("strike") is not None:
        look["strike"] = props.get("strike") != "noStrike"
    if props.get("sz"):
        look["size"] = _float(props.get("sz"), 1100) / 100
    baseline = _int(props.get("baseline")) or 0
    if baseline:
        look["script"] = "sup" if baseline > 0 else "sub"
    fill = props.find(q("a", "solidFill"))
    if fill is not None:
        look["color"] = _color(fill, palette)[0] or look.get("color")
    for key, tag in (("font", "latin"), ("font_ea", "ea")):
        node = props.find(q("a", tag))
        if node is not None and node.get("typeface"):
            look[key] = palette.typeface(node.get("typeface"))
    return {key: value for key, value in look.items() if value not in (None, False)}


def _xfrm(node: ET.Element | None) -> dict:
    if node is None:
        return {}
    off, ext = node.find(q("a", "off")), node.find(q("a", "ext"))
    found = {"rotate": round(_float(node.get("rot")) / 60000, 2), "flip_h": node.get("flipH") in ("1", "true"),
             "flip_v": node.get("flipV") in ("1", "true")}
    if off is not None and ext is not None:
        found["box"] = (_float(off.get("x")), _float(off.get("y")), _float(ext.get("cx")), _float(ext.get("cy")))
    child_off, child_ext = node.find(q("a", "chOff")), node.find(q("a", "chExt"))
    if child_off is not None and child_ext is not None:
        found["child"] = (_float(child_off.get("x")), _float(child_off.get("y")), _float(child_ext.get("cx")), _float(child_ext.get("cy")))
    return found


def _common(item: dict, transform: dict) -> dict:
    if transform.get("box"):
        item["box"] = transform["box"]
    if transform.get("rotate"):
        item["rotate"] = transform["rotate"]
    if transform.get("flip_h"):
        item["flip_h"] = True
    if transform.get("flip_v"):
        item["flip_v"] = True
    return item


def _adjust(geometry: ET.Element | None) -> dict[str, float] | None:
    """기본 도형에 저장된 조정값(a:avLst의 'val N'): 둥근 모서리 반지름·화살촉 크기 등."""
    found = {}
    for gd in geometry.iter(q("a", "gd")) if geometry is not None else []:
        match = re.fullmatch(r"val\s+(-?\d+(?:\.\d+)?)", gd.get("fmla", "").strip())
        if match and gd.get("name"):
            found[gd.get("name")] = float(match.group(1))
    return found or None


_PATH_COMMANDS = {"moveTo": "M", "lnTo": "L", "quadBezTo": "Q", "cubicBezTo": "C", "arcTo": "A", "close": "Z"}


def custom_geometry(node: ET.Element) -> dict:
    """사용자 정의 도형(a:custGeom) → 화면의 도형 해석기(compare/shapeGeometry.ts)가 기본 도형과 같이 그리는 정의."""
    def formulas(tag):
        holder = node.find(q("a", tag))
        return [[gd.get("name", ""), gd.get("fmla", "val 0")] for gd in holder.iter(q("a", "gd"))] if holder is not None else []
    paths = []
    holder = node.find(q("a", "pathLst"))
    for path in holder if holder is not None else []:
        commands = []
        for command in path:
            kind = _PATH_COMMANDS.get(command.tag.rsplit("}", 1)[-1])
            if kind == "A":
                commands.append(["A", *(command.get(key, "0") for key in ("wR", "hR", "stAng", "swAng"))])
            elif kind == "Z":
                commands.append(["Z"])
            elif kind:
                commands.append([kind, *(value for pt in command.iter(q("a", "pt")) for value in (pt.get("x", "0"), pt.get("y", "0")))])
        item: dict = {"c": commands}
        for key in ("w", "h"):
            if _int(path.get(key)):
                item[key] = _int(path.get(key))
        if path.get("fill") not in (None, "norm"):
            item["fill"] = path.get("fill")
        if path.get("stroke") in ("0", "false"):
            item["stroke"] = False
        paths.append(item)
    out: dict = {"av": formulas("avLst"), "gd": formulas("gdLst"), "path": paths}
    rect = node.find(q("a", "rect"))
    if rect is not None:
        out["rect"] = [rect.get(key, "0") for key in ("l", "t", "r", "b")]
    return out


class _Drawing:
    def __init__(self, archive: zipfile.ZipFile, part: str, palette: Palette, names: set[str], read=None):
        self.archive, self.part, self.palette, self.names, self.values = archive, part, palette, names, read
        self.rels = read_rels(archive, part)

    def read(self, node: ET.Element) -> dict | None:
        """도형 한 개(그룹이면 안의 도형까지). 숨긴 도형·읽을 수 없는 개체는 None."""
        tag = node.tag.rsplit("}", 1)[-1]
        if tag == "AlternateContent":
            choice = next(iter(node), None)
            for child in choice if choice is not None else []:
                found = self.read(child)
                if found:
                    return found
            return None
        names = node.find(f".//{q('xdr', 'cNvPr')}")
        if names is not None and names.get("hidden") in ("1", "true"):
            return None
        label = {"name": names.get("name", "") if names is not None else "", "alt": (names.get("descr") or "")[:300] if names is not None else ""}
        if tag in ("sp", "cxnSp"):
            props = node.find(q("xdr", "spPr"))
            style = node.find(q("xdr", "style"))
            transform = _xfrm(props.find(q("a", "xfrm")) if props is not None else None)
            geometry = props.find(q("a", "prstGeom")) if props is not None else None
            custom = props.find(q("a", "custGeom")) if props is not None else None
            shape = geometry.get("prst", "rect") if geometry is not None else ("custom" if custom is not None else "rect")
            line = _shape_line(props, style, self.palette)
            if tag == "cxnSp" or shape == "line" or "Connector" in shape:
                return _common({"kind": "line", "geom": shape, "line": line or {"color": "#000000", "width": 1, "dash": "solid"}, **label}, transform) if line is not None or tag == "cxnSp" else None
            fill, opacity = _shape_fill(props, style, self.palette)
            item = {"kind": "shape", "geom": shape, "fill": fill, "line": line, "text": _text(node.find(q("xdr", "txBody")), style, self.palette), **label}
            adjust = _adjust(geometry)
            if adjust:
                item["adjust"] = adjust
            if custom is not None:
                item["custom"] = custom_geometry(custom)
            if opacity < 1:
                item["opacity"] = opacity
            if not fill and not line and not item["text"]:
                return None
            return _common(item, transform)
        if tag == "pic":
            blip = node.find(f".//{q('a', 'blip')}")
            target = self.rels.get(blip.get(q("r", "embed")) or "") if blip is not None else None
            props = node.find(q("xdr", "spPr"))
            transform = _xfrm(props.find(q("a", "xfrm")) if props is not None else None)
            extension = posixpath.splitext(target or "")[1].lstrip(".").lower()
            item = {"kind": "picture", "src": target if target in self.names else None, "format": extension.upper() or None,
                    "drawable": bool(target in self.names and extension in DRAWABLE), "line": _shape_line(props, node.find(q("xdr", "style")), self.palette), **label}
            crop = node.find(f".//{q('a', 'srcRect')}")
            if crop is not None:
                cut = [max(-1.0, min(1.0, _float(crop.get(key)) / 100000)) for key in ("l", "t", "r", "b")]
                if any(cut):
                    item["crop"] = cut
            return _common(item, transform)
        if tag == "grpSp":
            props = node.find(q("xdr", "grpSpPr"))
            transform = _xfrm(props.find(q("a", "xfrm")) if props is not None else None)
            child_box = transform.get("child")
            children = []
            for child in node:
                if child.tag.rsplit("}", 1)[-1] not in _OBJECTS:
                    continue
                found = self.read(child)
                if not found:
                    continue
                box = found.pop("box", None)
                if child_box and box and child_box[2] > 0 and child_box[3] > 0:
                    found["rel"] = [round((box[0] - child_box[0]) / child_box[2], 5), round((box[1] - child_box[1]) / child_box[3], 5),
                                    round(box[2] / child_box[2], 5), round(box[3] / child_box[3], 5)]
                else:
                    found["rel"] = [0, 0, 1, 1]
                children.append(found)
            return _common({"kind": "group", "children": children, **label}, transform) if children else None
        if tag == "graphicFrame":
            transform = _xfrm(node.find(q("xdr", "xfrm")))
            data = node.find(f".//{q('a', 'graphicData')}")
            uri = data.get("uri", "") if data is not None else ""
            item = {"kind": "frame", "label": "개체", "title": None, **label}
            if uri.endswith("/chart"):
                chart = data.find(_C + "chart") if data is not None else None
                item.update(self._chart(self.rels.get(chart.get(q("r", "id")) or "") if chart is not None else None))
            elif uri.endswith("/diagram"):
                item["label"] = "SmartArt"
            return _common(item, transform)
        return None

    def _chart(self, target: str | None) -> dict:
        root = read_part(self.archive, target) if target and target in self.names else None
        if root is None:
            return {"label": "차트"}
        plot = root.find(f".//{_C}plotArea")
        kinds = [_CHARTS[child.tag.rsplit("}", 1)[-1]] for child in (plot if plot is not None else []) if child.tag.rsplit("}", 1)[-1] in _CHARTS]
        title = root.find(f"{_C}chart/{_C}title")
        text = " ".join("".join(node.text or "" for node in title.iter(q("a", "t"))).split()) if title is not None else ""
        if not text and title is not None:
            text = " ".join(" ".join(node.text or "" for node in title.iter(_C + "v")).split())
        series = [" ".join("".join(node.text or "" for node in name.iter(_C + "v")).split())
                  for name in root.iter(_C + "tx") if name.find(f"{_C}strRef") is not None or name.find(f"{_C}v") is not None]
        found = {"label": f"{kinds[0]} 차트" if kinds else "차트", "title": text or None, "series": [name for name in series if name][:8]}
        try:
            from app.xlsx_chart_view import read_chart
            chart = read_chart(root, self.palette, self.values)
        except Exception:  # noqa: BLE001 — 모양을 못 읽으면 자리·제목만 보인다
            chart = None
        if chart:
            found["chart"] = chart
        return found


def _anchor_marker(anchor: ET.Element, tag: str) -> tuple[int, int, float, float] | None:
    """(행, 열: 1부터, 행 안 px, 열 안 px)"""
    node = anchor.find(q("xdr", tag))
    if node is None:
        return None
    col, row = _int(node.findtext(q("xdr", "col"))), _int(node.findtext(q("xdr", "row")))
    if col is None or row is None or not (0 <= col < 16_384 and 0 <= row < 1_048_576):
        return None
    return row + 1, col + 1, _float(node.findtext(q("xdr", "rowOff"))) / EMU_PX, _float(node.findtext(q("xdr", "colOff"))) / EMU_PX


def _locate(sizes, position: float, limit: int) -> tuple[int, float]:
    """시트 왼쪽(위)에서 position px인 자리 → (칸 번호 1부터, 칸 안 px)."""
    index, edge = 1, 0.0
    while index < limit:
        size = sizes(index)
        if edge + size > position:
            break
        edge += size
        index += 1
    return index, position - edge


def read_drawings(archive: zipfile.ZipFile, part: str, layout: SheetLayout, palette: Palette, read=None) -> list[dict]:
    """시트 위 도형·그림·선·차트(문서 순서 = 쌓인 순서). 위치는 절대 칸: from (행, 열, 행 안 px, 열 안 px), to 또는 ext(px).
    read: (시트, 칸) → 저장된 값. 차트에 저장된 표시값이 없을 때 참조 칸을 읽는다."""
    names = set(archive.namelist())
    found: list[dict] = []
    for target in read_rels(archive, part).values():
        if not re.fullmatch(r"xl/drawings/[^/]+\.xml", target) or target not in names:
            continue
        root = read_part(archive, target)
        reader = _Drawing(archive, target, palette, names, read)
        for anchor in root if root is not None else []:
            kind = anchor.tag.rsplit("}", 1)[-1]
            node = next((child for child in anchor if child.tag.rsplit("}", 1)[-1] in _OBJECTS), None)
            item = reader.read(node) if node is not None else None
            if not item:
                continue
            item.pop("box", None)
            ext = anchor.find(q("xdr", "ext"))
            size = (_float(ext.get("cx")) / EMU_PX, _float(ext.get("cy")) / EMU_PX) if ext is not None else None
            if kind == "twoCellAnchor":
                start, end = _anchor_marker(anchor, "from"), _anchor_marker(anchor, "to")
                if not start or not end:
                    continue
                item["from"], item["to"] = start, end
            elif kind == "oneCellAnchor":
                start = _anchor_marker(anchor, "from")
                if not start or not size:
                    continue
                item["from"], item["ext"] = start, size
            elif kind == "absoluteAnchor":
                pos = anchor.find(q("xdr", "pos"))
                if pos is None or not size:
                    continue
                row, top = _locate(layout.row_px, _float(pos.get("y")) / EMU_PX, 1_048_576)
                col, left = _locate(layout.col_px, _float(pos.get("x")) / EMU_PX, 16_384)
                item["from"], item["ext"] = (row, col, top, left), size
            else:
                continue
            row, col = _merged_origin(layout, item["from"][0], item["from"][1])
            item["at"] = f"{col_letters(col)}{row}"
            found.append(item)
            if len(found) >= MAX_DRAWINGS:
                return found
    return found


def read_form_controls(archive: zipfile.ZipFile, part: str) -> list[dict]:
    """양식 컨트롤(체크박스·옵션 단추)의 자리와 표시 글. VML 위치는 (열, 열 안 px, 행, 행 안 px, 끝 열, px, 끝 행, px; 0부터)."""
    names = set(archive.namelist())
    found = []
    for target in read_rels(archive, part).values():
        if not target.lower().endswith(".vml") or target not in names or archive.getinfo(target).file_size > _MAX_VML:
            continue
        vml = archive.read(target).decode("utf-8", "replace")
        for block in _SHAPE.findall(vml):
            kind = _KINDS.get((_OBJECT.search(block) or [None, ""])[1].lower())
            anchor = _ANCHOR.search(block)
            if kind is None or not anchor:
                continue
            numbers = [int(value) for value in anchor.group(1).replace(",", " ").split()]
            if len(numbers) != 8:
                continue
            checked = _CHECKED.search(block)
            state = {"1": "checked", "2": "mixed"}.get(checked.group(1) if checked else "", "unchecked")
            label = _label(block)
            mark = MARKS[(kind, state)]
            found.append({"kind": "control", "control": kind, "state": state, "text": f"{mark} {label}" if label else mark,
                          "from": (numbers[2] + 1, numbers[0] + 1, numbers[3], numbers[1]),
                          "to": (numbers[6] + 1, numbers[4] + 1, numbers[7], numbers[5]),
                          "at": f"{col_letters(numbers[0] + 1)}{numbers[2] + 1}"})
            if len(found) >= MAX_DRAWINGS:
                return found
    return found


def span_px(sizes, start: int, end: int) -> float:
    """칸 start부터 end 앞까지의 px 합(1부터)."""
    if end <= start:
        return 0.0
    if end - start > 50_000:
        return (end - start) * sizes(start)
    return float(sum(sizes(index) for index in range(start, end)))


def end_cell(sizes, index: int, offset: float, length: float, limit: int) -> tuple[int, float]:
    """칸 index(1부터) 안 offset px에서 length px 떨어진 자리 → (칸, 칸 안 px)."""
    position = offset + length
    steps = 0
    while index < limit and steps < 20_000:
        size = sizes(index)
        if position < size or size == 0 and position <= 0:
            break
        position -= size
        index += 1
        steps += 1
    return index, position


def to_window(point: tuple[int, int, float, float], window: tuple[int, int, int, int], layout: SheetLayout) -> list[float]:
    """절대 자리 (행, 열, 행 안 px, 열 안 px) → 창 안 [행, 열, 그 행 위에서 px, 그 열 왼쪽에서 px](Excel px, 숨긴 칸 0).
    창 밖이면 가장 가까운 창 끝 칸에서 잰다(음수이거나 그 칸 폭보다 크다)."""
    top, left, bottom, right = window
    row, col, dy, dx = point

    def axis(index, offset, first, last, sizes):
        if index < first:
            return 0, offset - span_px(sizes, index, first)
        if index > last:
            return last - first, offset + span_px(sizes, last, index)
        return index - first, offset

    r, y = axis(row, dy, top, bottom, layout.row_px)
    c, x = axis(col, dx, left, right, layout.col_px)
    return [r, c, round(y, 1), round(x, 1)]


def place(item: dict, window: tuple[int, int, int, int], layout: SheetLayout) -> dict | None:
    """창과 겹치는 도형만 창 안 자리로 바꿔 돌려준다."""
    top, left, bottom, right = window
    start = item["from"]
    if "to" in item:
        end = item["to"]
    else:
        width, height = item["ext"]
        end_row, end_dy = end_cell(layout.row_px, start[0], start[2], height, 1_048_576)
        end_col, end_dx = end_cell(layout.col_px, start[1], start[3], width, 16_384)
        end = (end_row, end_col, end_dy, end_dx)
    if end[0] < top or start[0] > bottom or end[1] < left or start[1] > right:
        return None
    first, last = to_window(start, window, layout), to_window(end, window, layout)

    def position(point):
        return (span_px(layout.col_px, left, left + int(point[1])) + point[3], span_px(layout.row_px, top, top + int(point[0])) + point[2])

    (x0, y0), (x1, y1) = position(first), position(last)
    if x1 < 0 or y1 < 0 or x0 > span_px(layout.col_px, left, right + 1) or y0 > span_px(layout.row_px, top, bottom + 1):
        return None
    placed = {key: value for key, value in item.items() if key not in ("from", "to", "ext")}
    placed["from"] = first
    if "ext" in item:
        placed["ext"] = [round(item["ext"][0], 1), round(item["ext"][1], 1)]
    else:
        placed["to"] = last
    return placed


def extent(item: dict, layout: SheetLayout) -> tuple[int, int]:
    """도형이 닿는 마지막 (행, 열)."""
    if "to" in item:
        return item["to"][0], item["to"][1]
    start, (width, height) = item["from"], item["ext"]
    return (end_cell(layout.row_px, start[0], start[2], height, 1_048_576)[0], end_cell(layout.col_px, start[1], start[3], width, 16_384)[0])
