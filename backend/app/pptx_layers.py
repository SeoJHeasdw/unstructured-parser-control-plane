"""PPTX 슬라이드의 표시 순서, 차트에 저장된 값, 가려진 도형.

- 슬라이드 번호는 파일 이름(slide3.xml)이 아니라 presentation.xml의 sldIdLst 순서다(순서를 바꾼 발표 파일은 둘이 다르다).
- 차트 숫자는 차트 부분(ppt/charts/chartN.xml)의 캐시에 있고 슬라이드 글자에는 없다.
- 도형은 spTree의 앞에서 뒤로 그린다. 뒤에 그린 불투명 도형·그림이 글자 상자를 덮으면 화면에 보이지 않는다.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile

from app.format_readers.ooxml import main_part, q, read_part, read_rels

COVERED = 0.8  # 글자 상자의 이 비율 이상이 뒤에 그린 불투명 도형·그림에 덮이면 가린 글자
_C = "http://schemas.openxmlformats.org/drawingml/2006/chart"


def slide_parts(archive: zipfile.ZipFile) -> list[tuple[int, str, bool]]:
    """[(표시 번호, 슬라이드 부분, 숨김)]: sldIdLst 순서. 목록이 없으면 파일 번호 순서."""
    names = set(archive.namelist())
    main = main_part(archive, names) or "ppt/presentation.xml"
    presentation = read_part(archive, main)
    rels = read_rels(archive, main)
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


def chart_lines(archive: zipfile.ZipFile, slide: str) -> list[tuple[str, list[str] | None]]:
    """슬라이드의 차트마다 (줄, 칸): 제목, 계열 이름 한 줄과 점마다 '범주 값' 한 줄(파서의 차트 표 행과 같은 단위, 칸은 [범주, 값])."""
    from app.xlsx_charts import _title
    lines = []
    rels = read_rels(archive, slide)
    root = read_part(archive, slide)
    if root is None:
        return lines
    for chart_ref in root.iter(f"{{{_C}}}chart"):
        target = rels.get(chart_ref.get(q("r", "id")) or "")
        chart = read_part(archive, target) if target else None
        if chart is None:
            continue
        title = _title(chart)
        if title:
            lines.append((title, None))
        for series in chart.iter(f"{{{_C}}}ser"):
            name = " ".join(_points(series.find(f"{{{_C}}}tx"))) or "계열"
            categories = _points(series.find(f"{{{_C}}}cat"))
            values = _points(series.find(f"{{{_C}}}val")) or _points(series.find(f"{{{_C}}}yVal"))
            if not values:
                continue
            lines.append((name, None))
            lines.extend((f"{categories[i]} {value}", [categories[i], value]) if i < len(categories) else (value, None)
                         for i, value in enumerate(values))
    return lines


# ---------------------------------------------------------------- 가려진 도형

def _box(xfrm, turn: bool = True) -> tuple[float, float, float, float] | None:
    """xfrm 상자(EMU). turn이면 90°·270° 회전을 반영한 화면 상자, 아니면 회전 전 상자(파서가 남기는 도형 위치)."""
    if xfrm is None:
        return None
    off, ext = xfrm.find(q("a", "off")), xfrm.find(q("a", "ext"))
    try:
        x, y = float(off.get("x")), float(off.get("y"))
        w, h = float(ext.get("cx")), float(ext.get("cy"))
    except (AttributeError, TypeError, ValueError):
        return None
    if turn and int(xfrm.get("rot", "0") or 0) // 60000 % 180 == 90:  # 90°·270° 회전은 가운데를 축으로 가로세로가 바뀐다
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


def _inside(a, b) -> tuple[float, float, float, float]:
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _full(region) -> float:
    return 1.0


OPAQUE_ALPHA = 250  # 이 알파 이상인 그림 화소는 아래 글자를 가린다


def _alpha_channel(data: bytes):
    """그림의 알파 채널(L) 또는 None(투명한 화소가 없거나 읽지 못함 → 불투명으로 본다)."""
    import io
    from PIL import Image
    try:
        image = Image.open(io.BytesIO(data))
        if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
            return None
        alpha = image.convert("RGBA").getchannel("A")
    except Exception:  # noqa: BLE001 — EMF·WMF 등 PIL이 못 여는 그림
        return None
    low, _ = alpha.getextrema()
    return None if low >= OPAQUE_ALPHA else alpha


def _picture_opacity(el, box, picture):
    """그림이 덮는 정도: 영역(슬라이드 좌표) → 그 안의 불투명한 화소 비율. 그림 전체를 투명하게 둔 그림(alphaModFix)은 None."""
    blip = el.find(f".//{q('a', 'blip')}")
    if blip is None:
        return _full
    mod = blip.find(q("a", "alphaModFix"))
    if mod is not None and int(mod.get("amt", "100000") or 100000) < 100000:
        return None
    alpha = picture(blip.get(q("r", "embed"))) if picture else None
    if alpha is None:
        return _full
    crop = el.find(f".//{q('a', 'srcRect')}")
    cut = [int(crop.get(side, "0") or 0) / 100000 if crop is not None else 0.0 for side in ("l", "t", "r", "b")]
    width, height = alpha.size
    left, top = cut[0] * width, cut[1] * height
    shown_w, shown_h = max(1.0, (1 - cut[0] - cut[2]) * width), max(1.0, (1 - cut[1] - cut[3]) * height)

    def opacity(region) -> float:
        span_w, span_h = max(box[2] - box[0], 1.0), max(box[3] - box[1], 1.0)
        x0 = int(left + (region[0] - box[0]) / span_w * shown_w)
        y0 = int(top + (region[1] - box[1]) / span_h * shown_h)
        x1 = max(x0 + 1, int(left + (region[2] - box[0]) / span_w * shown_w + 0.999))
        y1 = max(y0 + 1, int(top + (region[3] - box[1]) / span_h * shown_h + 0.999))
        counts = alpha.crop((max(0, x0), max(0, y0), min(width, x1), min(height, y1))).histogram()
        return sum(counts[OPAQUE_ALPHA:]) / max(1, sum(counts))
    return opacity


def not_drawn(el) -> bool:
    """선택 창에서 숨긴 도형·묶음(cNvPr hidden)."""
    info = next((part.find(q("p", "cNvPr")) for part in el if isinstance(part.tag, str) and part.tag.startswith(f"{q('p', 'nv')}")), None)
    return info is not None and info.get("hidden") in ("1", "true")


def hidden_texts(root) -> list[str]:
    """숨긴 도형에 든 글(도형마다 한 줄)."""
    found = []

    def visit(parent, inside: bool) -> None:
        for el in parent:
            here = inside or not_drawn(el)
            if el.tag in (q("p", "grpSp"), q("mc", "AlternateContent"), q("mc", "Choice")):
                visit(el, here)
            elif here:
                text = " ".join(" ".join(t.text or "" for t in p.iter(q("a", "t"))) for p in el.iter(q("a", "p"))).split()
                if text:
                    found.append(" ".join(text))
    tree = root.find(f"{q('p', 'cSld')}/{q('p', 'spTree')}") if root is not None else None
    if tree is not None:
        visit(tree, False)
    return found


def _walk(tree, mapper, items: list, picture=None) -> None:
    for el in tree:
        tag = el.tag
        if not_drawn(el):  # 숨긴 도형은 그리지 않으므로 다른 글을 가리지도 않는다
            continue
        if tag == q("mc", "AlternateContent"):
            branch = el.find(q("mc", "Choice"))
            if branch is not None:
                _walk(branch, mapper, items, picture)
        elif tag == q("p", "grpSp"):
            _walk(el, _mapper(el.find(f"{q('p', 'grpSpPr')}/{q('a', 'xfrm')}"), mapper), items, picture)
        elif tag in (q("p", "sp"), q("p", "pic")):
            props = el.find(q("p", "spPr"))
            xfrm = props.find(q("a", "xfrm")) if props is not None else None
            box = _box(xfrm)
            if box is None:
                continue
            info = el.find(f".//{q('p', 'cNvPr')}")
            body = el.find(q("p", "txBody"))
            text = []
            for paragraph in body.findall(q("a", "p")) if body is not None else ():
                line = "".join(t.text or "" for t in paragraph.iter(q("a", "t")))
                if line.strip():
                    text.append(line)
            shown = mapper(box)
            cover = (_opaque(el) and _full) if tag == q("p", "sp") else _picture_opacity(el, shown, picture)
            items.append({"id": info.get("id") if info is not None else None, "box": shown, "frame": mapper(_box(xfrm, turn=False)),
                          "text": text, "cover": cover or None})


def _pictures(archive: zipfile.ZipFile | None, part: str | None):
    """슬라이드 관계 번호 → 그림의 알파 채널(없으면 None)."""
    if archive is None or not part:
        return None
    rels = read_rels(archive, part)
    cache: dict = {}

    def load(rid):
        target = rels.get(rid or "")
        if target not in cache:
            try:
                info = archive.getinfo(target or "")
                cache[target] = _alpha_channel(archive.read(info))
            except KeyError:
                cache[target] = None
        return cache[target]
    return load


def covered_shapes(root: ET.Element, archive: zipfile.ZipFile | None = None, part: str | None = None) -> list[dict]:
    """뒤에 그린 불투명 도형·그림에 가려진 글자 도형: [{'id', 'text': [문단], 'frame': 회전 전 상자(EMU)}].
    그림은 겹친 부분의 불투명한 화소만 덮개로 센다(archive·part가 있으면 그림을 읽는다)."""
    tree = root.find(f"{q('p', 'cSld')}/{q('p', 'spTree')}") if root is not None else None
    if tree is None:
        return []
    items: list[dict] = []
    _walk(tree, lambda box: box, items, _pictures(archive, part))
    covered = []
    for index, item in enumerate(items):
        if not item["text"]:
            continue
        area = _area(item["box"])
        for later in items[index + 1:]:
            region = _inside(item["box"], later["box"])
            if area and later["cover"] and _area(region) and _area(region) * later["cover"](region) >= COVERED * area:
                covered.append({"id": item["id"], "text": item["text"], "frame": item["frame"]})
                break
    return covered


def hidden_by_slide(path) -> dict[int, list[str]]:
    """{표시 번호: 숨긴 도형의 글}. 숨긴 슬라이드는 세지 않는다."""
    found = {}
    with zipfile.ZipFile(path) as archive:
        for number, part, hidden in slide_parts(archive):
            texts = hidden_texts(read_part(archive, part)) if part and not hidden else []
            if texts:
                found[number] = texts
    return found


def covered_by_slide(path) -> dict[int, list[dict]]:
    """{표시 번호: 가려진 글자 도형}. 숨긴 슬라이드도 센다."""
    found = {}
    with zipfile.ZipFile(path) as archive:
        for number, part, _ in slide_parts(archive):
            root = read_part(archive, part) if part else None
            shapes = covered_shapes(root, archive, part)
            if shapes:
                found[number] = shapes
    return found

