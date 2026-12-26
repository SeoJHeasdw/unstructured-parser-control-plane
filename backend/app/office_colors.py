"""Office 문서의 색: 테마 색·번호 색·DrawingML 색 묶음을 '#RRGGBB'로."""
from __future__ import annotations

import colorsys
from dataclasses import dataclass, field
import re
import xml.etree.ElementTree as ET
import zipfile

from app.format_readers.ooxml import q, read_part, typed_target

_HEX = re.compile(r"[0-9A-Fa-f]{6}")
# 테마 색 이름(clrScheme 순서)과 칸 서식의 테마 번호(0=lt1, 1=dk1, 2=lt2, 3=dk2 …: 앞 두 쌍이 바뀌어 있다)
_CELL_THEME = ("lt1", "dk1", "lt2", "dk2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6", "hlink", "folHlink")
_ALIAS = {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2"}
_OFFICE = {"dk1": "000000", "lt1": "FFFFFF", "dk2": "44546A", "lt2": "E7E6E6", "accent1": "4472C4", "accent2": "ED7D31",
           "accent3": "A5A5A5", "accent4": "FFC000", "accent5": "5B9BD5", "accent6": "70AD47", "hlink": "0563C1", "folHlink": "954F72"}
_PRESET = {"black": "000000", "white": "FFFFFF", "red": "FF0000", "green": "008000", "blue": "0000FF", "yellow": "FFFF00",
           "gray": "808080", "grey": "808080", "darkGray": "A9A9A9", "lightGray": "D3D3D3", "orange": "FFA500", "navy": "000080"}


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
