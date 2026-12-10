"""원본 보기가 그리는 차트 모양(보기 전용): 종류·계열·값·색·축·범례·제목·데이터 레이블을 차트 XML에서 읽는다.

값은 차트에 저장된 표시값(numCache·strCache)을 쓰고, 없으면(계산하지 않고 만든 파일) 참조한 칸의 저장된 값을 읽는다.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Callable

from app.format_readers.ooxml import q
from app.xlsx_charts import resolve
from app.xlsx_view import EMU_PX, Palette, _color, _float, _int, _shape_line, _text

C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
MAX_POINTS = 4_000
_GROUPS = {"barChart": "bar", "bar3DChart": "bar", "lineChart": "line", "line3DChart": "line", "areaChart": "area", "area3DChart": "area",
           "pieChart": "pie", "pie3DChart": "pie", "ofPieChart": "pie", "doughnutChart": "doughnut", "scatterChart": "scatter",
           "radarChart": "radar", "bubbleChart": "bubble", "stockChart": "line", "surfaceChart": "area", "surface3DChart": "area"}
_ACCENTS = ("accent1", "accent2", "accent3", "accent4", "accent5", "accent6")

Reader = Callable[[str, str], object]  # (시트, 칸) → 저장된 값


def _val(node: ET.Element | None, tag: str, default=None):
    child = node.find(C + tag) if node is not None else None
    return child.get("val", default) if child is not None else default


def _flag(node: ET.Element | None, tag: str, default: bool) -> bool:
    value = _val(node, tag)
    return default if value is None else value in ("1", "true")


def _points(source: ET.Element | None, read: Reader | None) -> tuple[list, str | None]:
    """(값 목록, 표시 형식). 저장된 캐시가 없으면 참조 칸을 읽는다."""
    if source is None:
        return [], None
    for cache_tag in ("numCache", "strCache", "numLit", "strLit"):
        cache = source.find(f".//{C}{cache_tag}")
        if cache is None:
            continue
        count = _int(_val(cache, "ptCount")) or 0
        values: list = [None] * min(count, MAX_POINTS)
        for point in cache.findall(C + "pt"):
            index = _int(point.get("idx"))
            if index is not None and 0 <= index < len(values):
                text = point.findtext(C + "v")
                values[index] = _number(text) if cache_tag.startswith("num") else text
        return values, cache.findtext(C + "formatCode")
    levels = source.find(f".//{C}multiLvlStrCache")
    if levels is not None:
        count = _int(_val(levels, "ptCount")) or 0
        labels: list = [None] * min(count, MAX_POINTS)
        first = levels.find(C + "lvl")
        for point in first.findall(C + "pt") if first is not None else []:
            index = _int(point.get("idx"))
            if index is not None and 0 <= index < len(labels):
                labels[index] = point.findtext(C + "v")
        return labels, None
    formula = source.findtext(f".//{C}f")
    found = resolve(formula) if read is not None else None
    if not found:
        return [], None
    sheet, cells = found
    out = []
    for cell in cells[:MAX_POINTS]:
        try:
            out.append(read(sheet, cell))
        except Exception:  # noqa: BLE001
            out.append(None)
    return out, None


def _number(text: str | None) -> float | None:
    try:
        return float(text) if text not in (None, "") else None
    except ValueError:
        return None


def _rich(node: ET.Element | None, palette: Palette) -> dict | None:
    """제목·축 제목: 글과 글자 크기(pt)·굵기·색. 글이 없으면 None."""
    if node is None:
        return None
    tx = node.find(C + "tx")
    rich = tx.find(C + "rich") if tx is not None else None
    text, size, bold, color = "", None, None, None
    if rich is not None:
        body = _text(rich, None, palette)
        paragraphs = body["paragraphs"] if body else []
        text = "\n".join("".join(run["text"] for run in paragraph["runs"]) for paragraph in paragraphs)
        runs = [run for paragraph in paragraphs for run in paragraph["runs"] if run["text"].strip()]
        if runs:
            bold, color = runs[0].get("bold"), runs[0].get("color")
        # 글자 크기·굵기는 파일에 적힌 것만(없으면 화면이 Excel 기본값을 쓴다)
        sized = next((item for tag in ("rPr", "defRPr") for item in rich.iter(q("a", tag)) if item.get("sz")), None)
        size = _float(sized.get("sz")) / 100 if sized is not None else None
        weighted = next((item for tag in ("rPr", "defRPr") for item in rich.iter(q("a", tag)) if item.get("b") is not None), None)
        bold = weighted.get("b") in ("1", "true") if weighted is not None else None
    elif tx is not None:
        text = " ".join(item.text or "" for item in tx.iter(C + "v")).strip()
    return {"text": text, "size": size, "bold": bold, "color": color if color != "#000000" else None,
            "overlay": _flag(node, "overlay", False)}


def _text_size(node: ET.Element | None) -> float | None:
    props = node.find(f"{C}txPr/{q('a', 'p')}/{q('a', 'pPr')}/{q('a', 'defRPr')}") if node is not None else None
    return _float(props.get("sz")) / 100 if props is not None and props.get("sz") else None


def _paint(props: ET.Element | None, palette: Palette) -> tuple[str | None, dict | None, bool]:
    """(채우기 색, 선, 채우기 없음 여부)"""
    if props is None:
        return None, None, False
    fill, none = None, props.find(q("a", "noFill")) is not None
    solid = props.find(q("a", "solidFill"))
    if solid is not None:
        fill = _color(solid, palette)[0]
    gradient = props.find(q("a", "gradFill"))
    if gradient is not None and fill is None:
        fill = _color(gradient.find(f".//{q('a', 'gs')}"), palette)[0]
    line = _shape_line(props, None, palette)
    ln = props.find(q("a", "ln"))
    if ln is not None and ln.find(q("a", "noFill")) is not None:
        line = {"none": True}
    return fill, line, none


def _labels(node: ET.Element | None) -> dict | None:
    if node is None or _flag(node, "delete", False):
        return None
    shown = {key: _flag(node, tag, False) for key, tag in (("value", "showVal"), ("percent", "showPercent"), ("category", "showCatName"),
                                                           ("series", "showSerName"))}
    if not any(shown.values()):
        return None
    number = node.find(C + "numFmt")
    return {**shown, "position": _val(node, "dLblPos"), "format": number.get("formatCode") if number is not None else None,
            "size": _text_size(node)}


def _series(node: ET.Element, index: int, palette: Palette, read: Reader | None, group: str) -> dict:
    order = _int(_val(node, "order")) if _val(node, "order") is not None else index
    tx = node.find(C + "tx")
    name = None
    if tx is not None:
        cached = [item.text or "" for item in tx.iter(C + "v")]
        name = " ".join(cached).strip() if cached else None
        if name is None and read is not None:
            values, _ = _points(tx, read)
            name = str(values[0]) if values and values[0] is not None else None
    fill, line, no_fill = _paint(node.find(C + "spPr"), palette)
    cats, _ = _points(node.find(C + "cat") if node.find(C + "cat") is not None else node.find(C + "xVal"), read)
    values, number_format = _points(node.find(C + "val") if node.find(C + "val") is not None else node.find(C + "yVal"), read)
    sizes, _ = _points(node.find(C + "bubbleSize"), read)
    marker = node.find(C + "marker")
    entry: dict = {"name": name or f"계열{order + 1}", "order": order, "categories": [None if item is None else str(item) for item in cats],
                   "values": [item if isinstance(item, (int, float)) and not isinstance(item, bool) else _number(item) if isinstance(item, str) else None for item in values],
                   "format": number_format, "fill": fill, "line": line, "no_fill": no_fill,
                   "smooth": _flag(node, "smooth", False), "labels": _labels(node.find(C + "dLbls")),
                   "invert": _flag(node, "invertIfNegative", False)}
    if group == "scatter":
        entry["x"] = [_number(item) if isinstance(item, str) else item if isinstance(item, (int, float)) else None for item in cats]
    if sizes:
        entry["sizes"] = [item if isinstance(item, (int, float)) else _number(item) if isinstance(item, str) else None for item in sizes]
    if marker is not None:
        symbol = _val(marker, "symbol")
        marker_fill, marker_line, _ = _paint(marker.find(C + "spPr"), palette)
        entry["marker"] = {"symbol": symbol, "size": _int(_val(marker, "size")) or 5, "fill": marker_fill,
                           "line": marker_line.get("color") if marker_line and not marker_line.get("none") else None}
    points = {}
    for point in node.findall(C + "dPt"):
        point_index = _int(_val(point, "idx"))
        point_fill, point_line, _ = _paint(point.find(C + "spPr"), palette)
        if point_index is not None and (point_fill or point_line):
            points[point_index] = {"fill": point_fill, "line": point_line}
    if points:
        entry["points"] = {str(key): value for key, value in points.items()}
    return entry


def _axis(node: ET.Element, palette: Palette) -> dict:
    kind = node.tag.rsplit("}", 1)[-1]
    scaling = node.find(C + "scaling")
    number = node.find(C + "numFmt")
    _, line, _ = _paint(node.find(C + "spPr"), palette)
    grid = node.find(C + "majorGridlines")
    _, grid_line, _ = _paint(grid.find(C + "spPr") if grid is not None else None, palette)
    return {"id": _val(node, "axId"), "kind": {"catAx": "category", "valAx": "value", "dateAx": "date", "serAx": "series"}.get(kind, "value"),
            "position": _val(node, "axPos", "b"), "deleted": _flag(node, "delete", False),
            "reverse": _val(scaling, "orientation", "minMax") == "maxMin",
            "min": _number(_val(scaling, "min")), "max": _number(_val(scaling, "max")), "major": _number(_val(node, "majorUnit")),
            "log": _number(_val(scaling, "logBase")),
            "format": number.get("formatCode") if number is not None else None,
            "linked": number.get("sourceLinked") in ("1", "true") if number is not None else True,
            "gridlines": grid is not None, "grid_color": grid_line.get("color") if grid_line and not grid_line.get("none") else None,
            "minor_gridlines": node.find(C + "minorGridlines") is not None,
            "title": _rich(node.find(C + "title"), palette), "labels": _val(node, "tickLblPos", "nextTo"),
            "line": None if line and line.get("none") else (line.get("color") if line else None), "size": _text_size(node),
            "crosses": _val(node, "crosses", "autoZero"), "cross_at": _number(_val(node, "crossesAt")),
            "between": _val(node, "crossBetween")}


def read_chart(root: ET.Element, palette: Palette, read: Reader | None = None) -> dict | None:
    """차트 XML 한 개의 그릴 모양. 그릴 계열이 없으면 None."""
    chart = root.find(C + "chart")
    plot = chart.find(C + "plotArea") if chart is not None else None
    if plot is None:
        return None
    groups, index = [], 0
    for node in plot:
        kind = _GROUPS.get(node.tag.rsplit("}", 1)[-1])
        if kind is None:
            continue
        series = []
        for item in node.findall(C + "ser"):
            series.append(_series(item, index, palette, read, kind))
            index += 1
        if not series:
            continue
        group = {"type": kind, "series": series, "axes": [item.get("val") for item in node.findall(C + "axId")],
                 "direction": _val(node, "barDir", "col"), "grouping": _val(node, "grouping", "clustered" if kind == "bar" else "standard"),
                 "gap": _int(_val(node, "gapWidth")) if _val(node, "gapWidth") is not None else 150,
                 "overlap": _int(_val(node, "overlap")) or 0, "vary": _flag(node, "varyColors", False),
                 "hole": _int(_val(node, "holeSize")) if _val(node, "holeSize") is not None else 50,
                 "first_angle": _int(_val(node, "firstSliceAng")) or 0, "scatter_style": _val(node, "scatterStyle"),
                 "radar_style": _val(node, "radarStyle"), "markers": _flag(node, "marker", True),
                 "labels": _labels(node.find(C + "dLbls")), "drop_lines": node.find(C + "dropLines") is not None,
                 "hi_low": node.find(C + "hiLowLines") is not None, "three_d": node.tag.rsplit("}", 1)[-1].endswith("3DChart")}
        groups.append(group)
    if not groups:
        return None
    for group in groups:  # 계열 색이 없으면 테마 강조색을 차례로
        for series in group["series"]:
            accent = palette.scheme(_ACCENTS[series["order"] % 6]) or "4472C4"
            series["auto"] = "#" + accent
    title = chart.find(C + "title")
    deleted = _flag(chart, "autoTitleDeleted", False)
    title_spec = _rich(title, palette) if title is not None else None
    if title is not None and title_spec is not None and not title_spec["text"]:
        single = [series for group in groups for series in group["series"]]
        title_spec["text"] = single[0]["name"] if len(single) == 1 else "차트 제목"
    legend = chart.find(C + "legend")
    deleted_entries = [_int(_val(entry, "idx")) for entry in legend.findall(C + "legendEntry") if _flag(entry, "delete", False)] if legend is not None else []
    chart_fill, chart_line, chart_none = _paint(root.find(C + "spPr"), palette)
    plot_fill, plot_line, _ = _paint(plot.find(C + "spPr"), palette)
    return {
        "title": title_spec if title is not None and not deleted else None,
        "legend": {"position": _val(legend, "legendPos", "r"), "overlay": _flag(legend, "overlay", False), "size": _text_size(legend),
                   "deleted": deleted_entries} if legend is not None else None,
        "groups": groups, "axes": [_axis(node, palette) for node in plot if node.tag.rsplit("}", 1)[-1] in ("catAx", "valAx", "dateAx", "serAx")],
        "rounded": _flag(root, "roundedCorners", True), "fill": None if chart_none else (chart_fill or "#FFFFFF"),
        "border": None if chart_line and chart_line.get("none") else (chart_line.get("color") if chart_line else "#868686"),
        "plot_fill": plot_fill, "plot_border": plot_line.get("color") if plot_line and not plot_line.get("none") else None,
        "size": _text_size(root), "blanks": _val(chart, "dispBlanksAs", "gap"), "style": _int(_val(root, "style")) or 2,
        "accents": ["#" + (palette.scheme(name) or "4472C4") for name in _ACCENTS],
        "modern": root.find(f"{C}chart/{C}title/{C}txPr") is not None or root.find(C + "txPr") is not None,
    }


def chart_size(anchor_ext: tuple[float, float] | None) -> tuple[float, float]:
    """차트 시트의 그림 크기(px). 없으면 Excel 기본(약 9.0 × 6.3인치)."""
    if anchor_ext:
        return round(anchor_ext[0] / EMU_PX, 1), round(anchor_ext[1] / EMU_PX, 1)
    return 864.0, 605.0
