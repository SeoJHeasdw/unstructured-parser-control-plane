"""PPTX 슬라이드의 표시 순서, 차트에 저장된 값, 가려진 도형.

- 슬라이드 번호는 파일 이름(slide3.xml)이 아니라 presentation.xml의 sldIdLst 순서다(순서를 바꾼 발표 파일은 둘이 다르다).
- 차트 숫자는 차트 부분(ppt/charts/chartN.xml)의 캐시에 있고 슬라이드 글자에는 없다.
- 도형은 spTree의 앞에서 뒤로 그린다. 뒤에 그린 불투명 도형·그림이 글자 상자를 덮으면 화면에 보이지 않는다.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile

from app.fidelity.probe import _part, _rels, q
from app.format_gate import main_part

COVERED = 0.8  # 글자 상자의 이 비율 이상이 뒤에 그린 불투명 도형·그림에 덮이면 가린 글자
_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"


def slide_parts(archive: zipfile.ZipFile) -> list[tuple[int, str, bool]]:
    """[(표시 번호, 슬라이드 부분, 숨김)]: sldIdLst 순서. 목록이 없으면 파일 번호 순서."""
    names = set(archive.namelist())
    main = main_part(archive, names) or "ppt/presentation.xml"
    presentation = _part(archive, main)
    rels = _rels(archive, main)
    ordered = presentation.find(q("p", "sldIdLst")) if presentation is not None else None
    if ordered is not None:
        parts = [rels.get(slide.get(q("r", "id")) or "") for slide in ordered.findall(q("p", "sldId"))]
    else:
        parts = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
    result = []
    for number, part in enumerate(parts, start=1):
        hidden = False
        if part and part in names:
            head = archive.open(part).read(4096)
            hidden = bool(re.search(rb"<p:sld\b[^>]*\sshow=\"(?:0|false)\"", head))
        result.append((number, part or "", hidden))
    return result


def slide_numbers(archive: zipfile.ZipFile) -> dict[str, int]:
    """{슬라이드 부분: 표시 번호}."""
    return {part: number for number, part, _ in slide_parts(archive) if part}


# ---------------------------------------------------------------- 차트

def _points(element) -> list[str]:
    if element is None:
        return []
    cache = element.find(f".//{{{_C}}}numCache")
    if cache is None:
        cache = element.find(f".//{{{_C}}}strCache")
    if cache is None:
        return []
    points = {}
    for pt in cache.findall(f"{{{_C}}}pt"):
        try:
            points[int(pt.get("idx", ""))] = pt.findtext(f"{{{_C}}}v") or ""
        except ValueError:
            continue
    return [points[index] for index in sorted(points)]


def chart_lines(archive: zipfile.ZipFile, slide: str) -> list[str]:
    """슬라이드의 차트마다 계열 이름 한 줄과 점마다 '범주 값' 한 줄(파서의 차트 표 행과 같은 단위)."""
    lines = []
    rels = _rels(archive, slide)
    root = _part(archive, slide)
    if root is None:
        return lines
    for chart_ref in root.iter(f"{{{_C}}}chart"):
        target = rels.get(chart_ref.get(q("r", "id")) or "")
        chart = _part(archive, target) if target else None
        if chart is None:
            continue
        for series in chart.iter(f"{{{_C}}}ser"):
            name = " ".join(_points(series.find(f"{{{_C}}}tx"))) or "계열"
            categories = _points(series.find(f"{{{_C}}}cat"))
            values = _points(series.find(f"{{{_C}}}val")) or _points(series.find(f"{{{_C}}}yVal"))
            if not values:
                continue
            lines.append(name)
            lines.extend(f"{categories[i]} {value}" if i < len(categories) else value for i, value in enumerate(values))
    return lines


# ---------------------------------------------------------------- 가려진 도형

def _box(xfrm) -> tuple[float, float, float, float] | None:
    if xfrm is None:
        return None
    off, ext = xfrm.find(q("a", "off")), xfrm.find(q("a", "ext"))
    try:
        x, y = float(off.get("x")), float(off.get("y"))
        w, h = float(ext.get("cx")), float(ext.get("cy"))
    except (AttributeError, TypeError, ValueError):
        return None
    if int(xfrm.get("rot", "0") or 0) // 60000 % 180 == 90:  # 90°·270° 회전은 가운데를 축으로 가로세로가 바뀐다
        cx, cy = x + w / 2, y + h / 2
        x, y, w, h = cx - h / 2, cy - w / 2, h, w
    return x, y, x + w, y + h


def _mapper(xfrm, outer):
    """그룹 좌표(chOff·chExt) → 슬라이드 좌표."""
    try:
        off, ext = xfrm.find(q("a", "off")), xfrm.find(q("a", "ext"))
        ch_off, ch_ext = xfrm.find(q("a", "chOff")), xfrm.find(q("a", "chExt"))
        sx = float(ext.get("cx")) / float(ch_ext.get("cx"))
        sy = float(ext.get("cy")) / float(ch_ext.get("cy"))
        ox, oy, cx, cy = float(off.get("x")), float(off.get("y")), float(ch_off.get("x")), float(ch_off.get("y"))
    except (AttributeError, TypeError, ValueError, ZeroDivisionError):
        return outer

    def apply(box):
        left, top, right, bottom = box
        return outer((ox + (left - cx) * sx, oy + (top - cy) * sy, ox + (right - cx) * sx, oy + (bottom - cy) * sy))
    return apply


def _opaque(shape) -> bool:
    props = shape.find(q("p", "spPr"))
    if props is None:
        return False
    if props.find(q("a", "noFill")) is not None:
        return False
    for fill in (props.find(q("a", "solidFill")), props.find(q("a", "gradFill")), props.find(q("a", "blipFill"))):
        if fill is not None:
            alpha = fill.find(f".//{q('a', 'alpha')}")
            return alpha is None or int(alpha.get("val", "100000") or 100000) >= 100000
    style = shape.find(f"{q('p', 'style')}/{q('a', 'fillRef')}")
    return style is not None and style.get("idx", "0") not in ("0", "1000")


def _area(box) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _overlap(a, b) -> float:
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def _walk(tree, mapper, items: list) -> None:
    for el in tree:
        tag = el.tag
        if tag == q("mc", "AlternateContent"):
            branch = el.find(q("mc", "Choice"))
            if branch is not None:
                _walk(branch, mapper, items)
        elif tag == q("p", "grpSp"):
            _walk(el, _mapper(el.find(f"{q('p', 'grpSpPr')}/{q('a', 'xfrm')}"), mapper), items)
        elif tag in (q("p", "sp"), q("p", "pic")):
            props = el.find(q("p", "spPr"))
            box = _box(props.find(q("a", "xfrm")) if props is not None else None)
            if box is None:
                continue
            info = el.find(f".//{q('p', 'cNvPr')}")
            body = el.find(q("p", "txBody"))
            text = []
            for paragraph in body.findall(q("a", "p")) if body is not None else ():
                line = "".join(t.text or "" for t in paragraph.iter(q("a", "t")))
                if line.strip():
                    text.append(line)
            items.append({"id": info.get("id") if info is not None else None, "box": mapper(box), "text": text,
                          "cover": tag == q("p", "pic") or _opaque(el)})


def covered_shapes(root: ET.Element) -> list[dict]:
    """뒤에 그린 불투명 도형·그림에 가려진 글자 도형: [{'id', 'text': [문단]}]."""
    tree = root.find(f"{q('p', 'cSld')}/{q('p', 'spTree')}") if root is not None else None
    if tree is None:
        return []
    items: list[dict] = []
    _walk(tree, lambda box: box, items)
    covered = []
    for index, item in enumerate(items):
        if not item["text"]:
            continue
        area = _area(item["box"])
        if area and any(later["cover"] and _overlap(item["box"], later["box"]) >= COVERED * area for later in items[index + 1:]):
            covered.append({"id": item["id"], "text": item["text"]})
    return covered


def covered_by_slide(path) -> dict[int, list[dict]]:
    """{표시 번호: 가려진 글자 도형}. 숨긴 슬라이드도 센다."""
    found = {}
    with zipfile.ZipFile(path) as archive:
        for number, part, _ in slide_parts(archive):
            root = _part(archive, part) if part else None
            shapes = covered_shapes(root)
            if shapes:
                found[number] = shapes
    return found

