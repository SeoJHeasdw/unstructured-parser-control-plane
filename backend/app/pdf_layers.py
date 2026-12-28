"""PDF 쪽별 글자 층 관찰: 보이지 않는 글자(렌더 모드 3)가 그림 위에 얹혀 있는지, 보이는 글자를 뒤에 그린 불투명 도형·그림이
덮었는지(가린 글자), 쪽의 보이는 범위(CropBox) 밖에 글자가 있는지.

스캔 PDF에 OCR 프로그램이 넣은 숨은 글자 층은 화면에 그려지지 않으므로, 파서와 원본 대조가 둘 다 이 층을 읽으면 화면 값을 확인한 것이 아니다.
좌표는 PDF 사용자 공간(회전 전, 왼쪽 아래 원점)이라 글자·그림 상자 겹침 계산에 /Rotate가 필요 없다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import threading

from app.notices import notice

# pypdfium2는 여러 스레드에서 동시에 부르면 안 된다(공식 안내). PDF 네이티브 호출은 이 잠금 안에서 한다.
PDFIUM = threading.RLock()
_NUMBER = re.compile(r"[-−+]?\d+(?:[.,]\d+)*")
OVER_IMAGE = 0.5      # 글자 상자의 이 비율 이상이 그림과 겹치면 '그림 위'
PAGE_SHARE = 0.5      # 쪽의 판정 가능한 글자 중 이 비율 이상이 그림 위 숨은 글자면 쪽 전체를 숨은 층 쪽으로 본다
FAINT = 8             # 바탕과의 밝기 차이(0~255)가 이 이하면 눈에 보이지 않는다
COVERED = 0.8         # 글자 상자의 이 비율 이상을 뒤에 그린 불투명 도형·그림이 덮으면 '가린 글자'
_CROP_SLACK = 1.0     # CropBox와 MediaBox 차이를 무시하는 폭(pt)


@dataclass
class HiddenRegion:
    """그림 하나 위에 얹힌 보이지 않는 글자 묶음."""
    bbox: tuple[float, float, float, float]          # 그림 상자 (왼쪽, 아래, 오른쪽, 위), PDF 포인트
    text: str
    numbers: list[str]
    chars: int
    place: list[float] | None = None                # bbox를 글이 놓인 방향의 쪽 좌표로 바꾼 것(원본 보기가 칠하는 자리)
    alone: bool = False                             # 그림 위가 아니라, 보이는 글자가 하나도 없는 쪽의 글자

    def as_dict(self) -> dict:
        return {"bbox": [round(v, 1) for v in self.bbox], "text": self.text[:400], "numbers": self.numbers[:40], "chars": self.chars, **({"place": self.place} if self.place else {}), **({"alone": True} if self.alone else {})}


@dataclass
class PageLayers:
    width: float = 0.0
    height: float = 0.0
    rotation: int = 0
    chars: int = 0               # 글자 객체의 글자 수(공백 제외)
    invisible_over_image: int = 0  # 그중 렌더 모드 3이고 그림 위에 있는 것
    images: int = 0
    regions: list[HiddenRegion] = field(default_factory=list)
    covered: list[tuple[float, float, float, float]] = field(default_factory=list)  # 뒤에 그린 불투명 도형·그림이 덮은 글자 상자
    covered_text: list[str] = field(default_factory=list)  # 그 글자 객체의 글(covered와 같은 순서)
    covered_objects: set[int] = field(default_factory=set)  # 그 글자 객체(pdfium 핸들 주소)
    covered_chars: set[int] = field(default_factory=set)    # 한 객체 가운데 일부 낱말만 가린 글자 번호
    unseen: list[tuple[float, float, float, float]] = field(default_factory=list)  # 투명하거나 바탕과 같은 색이라 그려도 보이지 않는 글자 상자
    unseen_text: list[str] = field(default_factory=list)  # 그 글자 객체의 글(unseen과 같은 순서)
    unseen_objects: set[int] = field(default_factory=set)
    drawn: int = 0               # 글자가 아니라 작은 그림·도형으로 그려 넣은 글(인쇄 드라이버가 숫자·영문만 그림으로 바꾼 PDF)
    measured: bool = True

    @property
    def all_unseen(self) -> bool:
        """글자가 있는데 화면에 보이는 것이 하나도 없는 쪽."""
        return self.measured and bool(self.unseen_objects) and sum(1 for text in self.unseen_text for ch in text if not ch.isspace()) >= self.chars

    def unseen_region(self) -> HiddenRegion:
        text = " ".join(self.unseen_text)
        lefts, bottoms, rights, tops = zip(*self.unseen)
        return HiddenRegion((min(lefts), min(bottoms), max(rights), max(tops)), text, _NUMBER.findall(text), self.chars, alone=True)

    @property
    def hidden_page(self) -> bool:
        """스캔 + OCR 숨은 층 쪽."""
        return self.measured and self.invisible_over_image >= 4 and self.invisible_over_image >= PAGE_SHARE * max(self.chars, 1)


def _area(box) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _bounds(obj) -> tuple[float, float, float, float]:
    """객체의 상자(쪽 좌표). pdfium은 양식 개체(Form XObject) 안의 객체를 그 개체의 안쪽 좌표로 알려 준다."""
    box = obj.get_bounds()
    if obj.container is None:
        return tuple(box)
    from app.pdf_rulings import _chain
    place = _chain(obj.container)
    xs, ys = zip(*(place(x, y) for x in (box[0], box[2]) for y in (box[1], box[3])))
    return min(xs), min(ys), max(xs), max(ys)


def _overlap(a, b) -> float:
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


PICTURE_SHARE = 0.10  # 쪽 넓이의 이 비율 이상인 그림만 읽는다(로고·아이콘 제외)
_SEAM = 1.5           # 띠·타일로 잘라 저장한 그림 조각 사이의 틈(pt)


def _clusters(values: list[float]) -> list[int]:
    """거의 같은 값(차이 _SEAM 이하로 이어지는 값)끼리 같은 번호."""
    out, group, before = [0] * len(values), 0, None
    for index in sorted(range(len(values)), key=values.__getitem__):
        group += before is not None and values[index] - before > _SEAM
        out[index], before = group, values[index]
    return out


def _joined(boxes: list[tuple], across: int) -> list[tuple]:
    """across(0 가로, 1 세로) 방향의 두 변이 같은 상자를 다른 방향으로 이어지는 것끼리 합친다."""
    along = 1 - across
    lows, highs = _clusters([box[across] for box in boxes]), _clusters([box[across + 2] for box in boxes])
    lanes: dict[tuple[int, int], list[tuple]] = {}
    for box, low, high in zip(boxes, lows, highs):
        lanes.setdefault((low, high), []).append(box)
    out = []
    for lane in lanes.values():
        lane.sort(key=lambda box: box[along])
        current = lane[0]
        for box in lane[1:]:
            if box[along] - current[along + 2] <= _SEAM:
                current = (min(current[0], box[0]), min(current[1], box[1]), max(current[2], box[2]), max(current[3], box[3]))
            else:
                out.append(current)
                current = box
        out.append(current)
    return out


def picture_boxes(page) -> list[tuple[float, float, float, float]]:
    """쪽에 놓인 그림의 상자(PDF 좌표). 띠나 타일로 나눠 저장한 한 그림은 한 상자다. 넓이가 없는 것은 뺀다."""
    import pypdfium2.raw as raw
    boxes = [_bounds(obj) for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=4)]
    boxes = [box for box in boxes if _area(box) > 0]
    while len(boxes) > 1:
        merged = _joined(_joined(boxes, 0), 1)
        if len(merged) == len(boxes):
            break
        boxes = merged
    return boxes


def blank_page(page) -> bool:
    """그려진 것이 하나도 없는 쪽인지(양면 인쇄의 빈 뒷면·구역 나누기). 그림이 하나라도 있으면 빈 쪽이 아니다: 스캔한 종이이거나,
    pdfium이 풀지 못해 하얗게 나온 그림이다."""
    import pypdfium2.raw as raw
    if any(True for _ in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=4)):
        return False
    bitmap = page.render(scale=1, grayscale=True)
    try:
        low, high = bitmap.to_pil().convert("L").getextrema()
    finally:
        bitmap.close()
    return low == high


def big_pictures(page) -> list[tuple[float, float, float, float]]:
    """글자를 읽을 큰 그림의 상자(위에서 아래로). 파서와 원본 글자 읽기가 함께 쓴다."""
    width, height = page.get_size()
    return sorted((box for box in picture_boxes(page) if _area(box) >= PICTURE_SHARE * width * height), key=lambda box: (-box[3], box[0]))


def observe(page, textpage) -> PageLayers:
    """한 쪽의 숨은 글자 층을 찾는다. PDFIUM 잠금 안에서 부른다."""
    import pypdfium2.raw as raw
    width, height = page.get_size()
    layers = PageLayers(width=width, height=height, rotation=int(page.get_rotation() or 0))
    try:
        images = picture_boxes(page)
        layers.images = len(images)
        grouped: dict[int, list[str]] = {}
        for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT], max_depth=4, textpage=textpage):
            try:
                text = obj.extract()
            except Exception:
                continue
            count = sum(1 for ch in text if not ch.isspace())
            if not count:
                continue
            layers.chars += count
            if raw.FPDFTextObj_GetTextRenderMode(obj.raw) != raw.FPDF_TEXTRENDERMODE_INVISIBLE:
                continue
            box = _bounds(obj)
            best, share = None, 0.0
            for index, image in enumerate(images):
                covered = _overlap(box, image) / max(_area(box), 1e-6)
                if covered > share:
                    best, share = index, covered
            if best is not None and share >= OVER_IMAGE:
                layers.invisible_over_image += count
                grouped.setdefault(best, []).append(text)
        layers.drawn = _drawn_words(page, textpage)
        _find_covered(page, textpage, layers)
        _find_unseen(page, textpage, layers, images)
        for index, texts in grouped.items():
            joined = " ".join(" ".join(texts).split())
            layers.regions.append(HiddenRegion(bbox=images[index], text=joined, numbers=_NUMBER.findall(joined),
                                               chars=sum(1 for ch in joined if not ch.isspace())))
        if layers.regions:
            from app.pdf_glyphs import Chars, turned_box
            turn = Chars(textpage).turn
            for region in layers.regions:
                region.place = turned_box(turn, region.bbox)
    except Exception:
        layers.measured = False
    return layers


def _drawn_words(page, textpage) -> int:
    """글줄 사이에 글자 높이로 그려 넣은 그림·도형의 수. 줄머리 기호나 아이콘으로 볼 수 있으면 0."""
    import pypdfium2.raw as raw
    images = [(obj, _bounds(obj)) for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=4)]
    pictures = [box for _, box in images]
    shapes = [_bounds(obj) for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH], max_depth=4) if raw.FPDFPath_CountSegments(obj.raw) >= 8]
    if not pictures and len(shapes) < 3:
        return 0
    letters = [textpage.get_charbox(at, loose=True) for at in range(textpage.count_chars()) if raw.FPDFText_GetUnicode(textpage.raw, at) > 32]
    if not letters:
        return 0
    size = sorted(top - bottom for _, bottom, _, top in letters)[len(letters) // 2]

    def marks(boxes) -> list[tuple[float, float, float, float]]:
        fit = sorted({tuple(round(value, 1) for value in box) for box in boxes if 0.3 * size < box[2] - box[0] <= 20 * size and 0.6 * size <= box[3] - box[1] <= 2.2 * size})
        fit = fit[::max(1, len(fit) // 400)]
        return [box for box in fit if not any(box[0] + 0.2 * size < (left + right) / 2 < box[2] - 0.2 * size and box[1] < (bottom + top) / 2 < box[3]
                                              for left, bottom, right, top in letters)]

    def widths(boxes) -> int:
        return len({round(box[2] - box[0]) for box in boxes})

    def between(boxes) -> list[tuple[float, float, float, float]]:
        return [box for box in boxes if any(box[1] < (bottom + top) / 2 < box[3] and -0.6 * size <= box[0] - right <= 1.2 * size for _, bottom, right, top in letters)]

    lines = [(obj, box) for obj, box in images if box[2] - box[0] > 5 * size and 0.6 * size <= box[3] - box[1] <= 2.2 * size
             and sum(right - left for left, bottom, right, top in letters if box[0] < (left + right) / 2 < box[2] and box[1] < (bottom + top) / 2 < box[3]) < 0.1 * (box[2] - box[0])
             and any(box[1] < (bottom + top) / 2 < box[3] and (-0.6 * size <= box[0] - right <= 1.5 * size or -0.6 * size <= left - box[2] <= 1.5 * size) for left, bottom, right, top in letters)]
    if (count := len({tuple(map(round, box)) for obj, box in lines if _reads_like_text(page, box) and ((mask := _mask(obj)) is None or mask.getextrema()[1] >= 200)})):
        return max(count, len(marks(pictures)))
    pictures = marks(pictures)
    if len(pictures) >= 12 and widths(pictures) >= 4:
        return len(pictures)
    return next((len(found) for found in (between(pictures), between(marks(shapes))) if len(found) >= 3 and widths(found) >= 3), 0)


def _reads_like_text(page, box) -> bool:
    """글줄에 붙은 긴 그림이 글을 그린 것인지: 세로로 훑으면 획과 빈틈이 글자 폭마다 되풀이된다. 밑줄·띠·로고 배경은 그렇지 않다."""
    width, height = page.get_size()
    if page.get_rotation():
        return False
    scale = 4
    bitmap = page.render(scale=scale, grayscale=True, crop=(max(0, box[0]), max(0, box[1]), max(0, width - box[2]), max(0, height - box[3])))
    try:
        image = bitmap.to_pil().convert("L")
    finally:
        bitmap.close()
    low, high = image.getextrema()
    if high - low < 60:
        return False
    ground = max(range(256), key=image.histogram().__getitem__)
    ink = image.point([255 if abs(value - ground) > 0.4 * (high - low) else 0 for value in range(256)])
    columns = [ink.crop((x, 0, x + 1, ink.height)).getbbox() is not None for x in range(ink.width)]
    strokes = sum(1 for a, b in zip([False, *columns], columns) if b and not a)
    share = sum(ink.histogram()[128:]) / (ink.width * ink.height)
    return strokes >= 0.4 * ink.width / ink.height and 0.03 <= share <= 0.6


def _fill_color(obj) -> tuple[int, int, int, int] | None:
    import ctypes
    import pypdfium2.raw as raw
    values = [ctypes.c_uint(0) for _ in range(4)]
    return tuple(value.value for value in values) if raw.FPDFPageObj_GetFillColor(obj.raw, *map(ctypes.byref, values)) else None


def _opaque_fill(obj) -> bool:
    import ctypes
    import pypdfium2.raw as raw
    mode, stroke = ctypes.c_int(0), ctypes.c_int(0)
    if not raw.FPDFPath_GetDrawMode(obj.raw, ctypes.byref(mode), ctypes.byref(stroke)) or mode.value == raw.FPDF_FILLMODE_NONE:
        return False
    color = _fill_color(obj)
    return color is not None and color[3] == 255


def _mask(image):
    """그림의 투명도(L). 투명한 데가 없는 그림이나 풀지 못한 그림은 None."""
    try:
        bitmap = image.get_bitmap(render=True)
        bitmap.warn_on_close = False  # 닫으면 pdfium의 그림 메모리가 풀린다. 투명도는 그 전에 복사해 둔다.
        try:
            shown = bitmap.to_pil()
            return shown.getchannel("A") if "A" in shown.getbands() else None
        finally:
            bitmap.close()
    except Exception:  # noqa: BLE001
        return None


def _solid(image, box, cover, masks: dict[int, object]) -> float:
    """글자 상자를 덮은 그림이 그 자리에서 불투명한 비율. 워터마크·로고는 그림의 투명도(SMask)로 비친다. masks: 그림마다 한 번 푼 투명도."""
    key = _handle(image.raw)
    if key not in masks:
        masks[key] = _mask(image)
    mask = masks[key]
    if mask is None or _area(cover) <= 0:
        return 1.0
    across, up = mask.width / (cover[2] - cover[0]), mask.height / (cover[3] - cover[1])
    left, right = (max(0, min(mask.width - 1, int((x - cover[0]) * across))) for x in (box[0], box[2]))
    top, bottom = (max(0, min(mask.height - 1, int((cover[3] - y) * up))) for y in (box[3], box[1]))
    histogram = mask.crop((left, top, right + 1, bottom + 1)).histogram()
    return sum(histogram[230:]) / max(1, sum(histogram))


def _painted(shape, order: int, box, shapes: dict[int, tuple]) -> float:
    """도형이 글자 상자 자리를 실제로 칠하는 비율. 표의 테두리를 모두 한 경로로 칠한 도형은 상자만 크고 안은 비어 있다. shapes: 그리는 순서 → 한 번 편 경로."""
    if order not in shapes:
        import ctypes
        import pypdfium2.raw as raw
        from app.pdf_rulings import _chain, _subpaths
        mode, stroke = ctypes.c_int(0), ctypes.c_int(0)
        raw.FPDFPath_GetDrawMode(shape.raw, mode, stroke)
        straight, curves = _subpaths(shape, _chain(shape))
        closed = [points if points[0] == points[-1] else [*points, points[0]] for points in straight + curves]
        shapes[order] = mode.value == raw.FPDF_FILLMODE_WINDING, [(points, (min(p[0] for p in points), min(p[1] for p in points), max(p[0] for p in points), max(p[1] for p in points)))
                                                                 for points in closed]
    winding, parts = shapes[order]
    if len(parts) == 1 and len(parts[0][0]) <= 5:
        return 1.0
    parts = [points for points, (left, bottom, right, top) in parts if left < box[2] and right > box[0] and bottom < box[3] and top > box[1]]
    if not parts:
        return 0.0
    hit = total = 0
    for row in (0.25, 0.5, 0.75):
        y = box[1] + row * (box[3] - box[1])
        for step in range(8):
            x, turns, crossed = box[0] + (step + 0.5) / 8 * (box[2] - box[0]), 0, 0
            for points in parts:
                for (ax, ay), (bx, by) in zip(points, points[1:]):
                    if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
                        turns, crossed = turns + (1 if by > ay else -1), crossed + 1
            hit += bool(turns if winding else crossed % 2)
            total += 1
    return hit / total


def _handle(pointer) -> int | None:
    import ctypes
    return ctypes.cast(pointer, ctypes.c_void_p).value


def _drawn_box(obj) -> tuple[float, float, float, float]:
    """객체 상자에서 클립 영역 안에 든 부분. 그라데이션 띠는 쪽보다 큰 도형을 띠 모양 클립으로 잘라 칠한다."""
    import ctypes
    import pypdfium2.raw as raw
    from app.pdf_rulings import _chain
    box = _bounds(obj)
    place = _chain(obj.container)
    clip = raw.FPDFPageObj_GetClipPath(obj.raw)
    x, y = ctypes.c_float(), ctypes.c_float()
    for path in range(max(0, raw.FPDFClipPath_CountPaths(clip)) if clip else 0):
        points = []
        for index in range(max(0, raw.FPDFClipPath_CountPathSegments(clip, path))):
            if raw.FPDFPathSegment_GetPoint(raw.FPDFClipPath_GetPathSegment(clip, path, index), ctypes.byref(x), ctypes.byref(y)):
                points.append(place(x.value, y.value))
        if points:
            xs, ys = zip(*points)
            box = max(box[0], min(xs)), max(box[1], min(ys)), min(box[2], max(xs)), min(box[3], max(ys))
    return box


def _find_covered(page, textpage, layers: PageLayers) -> None:
    """보이는 글자 객체 뒤(그리는 순서상 나중)에 그린 불투명 도형·그림이 글자 상자를 덮는지. 덮개보다 나중에 그린 글자는 그 위에 보인다."""
    import pypdfium2.raw as raw
    texts, covers = [], []
    for order, obj in enumerate(page.get_objects(max_depth=4, textpage=textpage)):
        kind = obj.type
        if kind == raw.FPDF_PAGEOBJ_TEXT:
            if raw.FPDFTextObj_GetTextRenderMode(obj.raw) == raw.FPDF_TEXTRENDERMODE_INVISIBLE:
                continue
            texts.append((order, _bounds(obj), obj))
        elif (kind == raw.FPDF_PAGEOBJ_IMAGE or kind == raw.FPDF_PAGEOBJ_PATH and _opaque_fill(obj)) and not raw.FPDFPageObj_HasTransparency(obj.raw):
            covers.append((order, _drawn_box(obj), obj))
    if not covers:
        return
    masks: dict[int, object] = {}
    shapes: dict[int, tuple] = {}

    def share(box, after, cover, thing) -> float:
        over = _overlap(box, cover) / max(_area(box), 1e-6)
        if over <= 0.01:
            return 0.0
        return min(over, _solid(thing, box, cover, masks) if thing.type == raw.FPDF_PAGEOBJ_IMAGE else _painted(thing, after, box, shapes))

    def redrawn(order, box) -> bool:
        """덮은 뒤 같은 자리에 같은 글을 다시 그렸는지. PDFium은 나중 것을 글자 층에 넣지 않아 그 글이 비어 있다."""
        return any(later > order and all(abs(a - b) < 0.5 for a, b in zip(box, place)) and not other.extract().strip()
                   and not any(cover[0] > later and share(place, *cover) >= COVERED for cover in covers) for later, place, other in texts)

    partly: dict[int, list[tuple]] = {}
    for order, box, obj in texts:
        found = [(share(box, *cover), cover) for cover in covers if cover[0] > order]
        most = max((value for value, _ in found), default=0.0)
        if most > 0 and redrawn(order, box):
            continue
        if 0 < most < COVERED:
            partly[_handle(obj.raw)] = [cover for value, cover in found if value > 0]
        if most >= COVERED:
            layers.covered.append(box)
            layers.covered_objects.add(_handle(obj.raw))
            try:
                layers.covered_text.append(" ".join(obj.extract().split()))
            except Exception:  # noqa: BLE001 — 글을 못 읽어도 위치로 뺀다
                layers.covered_text.append("")
    if partly:
        _find_covered_words(textpage, layers, partly, share)


def _find_covered_words(textpage, layers: PageLayers, partly: dict[int, list[tuple]], share) -> None:
    """한 글자 객체 가운데 일부만 덮은 자리를 낱말마다 본다. 다 가렸거나 숫자의 일부를 가린 낱말은 통째로 뺀다: 남은 자리를 이어 쓰면 다른 수가 된다."""
    import pypdfium2.raw as raw
    words: list[list[tuple[int, str, tuple]]] = []
    holder = None
    for index in range(textpage.count_chars()):
        key, code = _handle(raw.FPDFText_GetTextObject(textpage.raw, index)), raw.FPDFText_GetUnicode(textpage.raw, index)
        if key not in partly or code <= 32 or code == 0xA0:
            holder = None
            continue
        if key != holder:
            words.append([])
            holder = key
        words[-1].append((index, chr(code), (key, textpage.get_charbox(index))))
    for word in words:
        hidden = [any(share(box, *cover) >= COVERED for cover in partly[key]) for _, _, (key, box) in word]
        if not any(hidden):
            continue
        text = "".join(char for _, char, _ in word)
        lefts, bottoms, rights, tops = zip(*(box for _, _, (_, box) in word))
        place = min(lefts), min(bottoms), max(rights), max(tops)
        if all(hidden) or any(char.isdigit() for char in text) or sum(hidden) >= 0.5 * len(hidden):
            layers.covered.append(place)
            layers.covered_text.append(text)
            layers.covered_chars.update(index for index, _, _ in word)


def _find_unseen(page, textpage, layers: PageLayers, images: list[tuple]) -> None:
    """투명한 글자와 바탕과 같은 색의 글자. 색으로 후보를 고르고, 쪽을 그린 그림의 그 자리에 아무 자국도 없을 때만 보이지 않는 것으로 본다.
    보이는 글자와 같은 자리에 겹친 투명한 글자도 보이지 않는다(그 자국은 보이는 글자의 것이다). 그림 위의 투명한 글자는 스캔의 글자 층이라 남기고, 풀지 못해 하얗게 나온 그림 위의 흰 글자도 남긴다."""
    import pypdfium2.raw as raw
    clear, faint, fills, seen = set(), set(), [], []
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT, raw.FPDF_PAGEOBJ_PATH], max_depth=4, textpage=textpage):
        if obj.type == raw.FPDF_PAGEOBJ_PATH:
            if _opaque_fill(obj):
                fills.append((_fill_color(obj)[:3], _bounds(obj)))
            continue
        mode = raw.FPDFTextObj_GetTextRenderMode(obj.raw)
        if mode in (raw.FPDF_TEXTRENDERMODE_INVISIBLE, raw.FPDF_TEXTRENDERMODE_CLIP):
            clear.add(_handle(obj.raw))
            continue
        seen.append(obj)
        if mode == raw.FPDF_TEXTRENDERMODE_FILL and (color := _fill_color(obj)):
            if color[3] <= FAINT or min(color[:3]) >= 230:
                faint.add(_handle(obj.raw))
            elif fills:
                box = _bounds(obj)
                if any(max(abs(a - b) for a, b in zip(color, fill)) <= FAINT and _overlap(box, shape) >= COVERED * max(_area(box), 1e-6) for fill, shape in fills):
                    faint.add(_handle(obj.raw))
    if not clear and not faint:
        return
    boxes: dict[int, list[float]] = {}
    texts: dict[int, list[str]] = {}
    for index in range(textpage.count_chars()):
        key = _handle(raw.FPDFText_GetTextObject(textpage.raw, index))
        code = raw.FPDFText_GetUnicode(textpage.raw, index)
        if key not in clear and key not in faint or code < 32:
            continue
        texts.setdefault(key, []).append(chr(code))
        left, bottom, right, top = textpage.get_charbox(index)
        if code == 32 or right <= left or top <= bottom:
            continue
        box = boxes.setdefault(key, [left, bottom, right, top])
        box[:] = min(box[0], left), min(box[1], bottom), max(box[2], right), max(box[3], top)
    if not boxes:
        return
    bitmap = page.render(scale=2)
    try:
        shown = bitmap.to_pil().convert("RGB")
    finally:
        bitmap.close()
    lost = _undecoded(page) if images else []
    blank = {key for key, box in boxes.items() if not _marked(page, shown, box, sum(map(str.isalnum, "".join(texts[key]))) < 3) and all(_overlap(box, image) < OVER_IMAGE * _area(box) for image in (images if key in clear else lost))}
    printed = [_bounds(obj) for obj in seen if _handle(obj.raw) not in blank and _readable(obj)] if clear else []
    doubled = {key for key, box in boxes.items() if key in clear and key not in blank
               and all(_overlap(box, image) < OVER_IMAGE * _area(box) for image in images)
               and sum(_overlap(box, other) for other in printed) >= OVER_IMAGE * _area(box)}
    if any(key in clear and key not in blank and key not in doubled for key in boxes):   # 투명한 글자 아래에 무엇이 그려져 있으면 그림이 아닌 방법으로 그린 스캔의 글자 층이다
        blank -= clear
    blank |= doubled
    for key in blank:
        layers.unseen.append(tuple(boxes[key]))
        layers.unseen_text.append(" ".join("".join(texts[key]).split()))
        layers.unseen_objects.add(key)


def _readable(obj) -> bool:
    """글꼴의 유니코드 대응이 있어 글로 읽히는 글자 객체인지. 대응이 없는 글자를 그리고 그 위에 투명한 글을 얹는 PDF에서는 투명한 쪽만 읽을 수 있다."""
    try:
        text = "".join(obj.extract().split())
    except Exception:  # noqa: BLE001
        return False
    return bool(text) and sum(ch == "\ufffd" or "\ue000" <= ch <= "\uf8ff" or ord(ch) < 32 for ch in text) < 0.5 * len(text)


def _undecoded(page) -> list[tuple]:
    """pdfium이 풀지 못한 그림의 상자. 그 자리는 하얗게 그려져 글자가 보이는지 알 수 없다."""
    import pypdfium2.raw as raw
    boxes = []
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=4):
        try:
            obj.get_bitmap(render=False)
        except Exception:  # noqa: BLE001 — 지원하지 않는 압축·손상
            boxes.append(_bounds(obj))
    return boxes


def _marked(page, shown, box, solid: bool) -> bool:
    """쪽을 그린 그림에서 이 자리에 바탕과 다른 것이 그려져 있는지. solid: '■'·'-'·'.'처럼 제 상자를 꽉 채울 수 있는 글자라 둘레까지 본다."""
    import math
    from app.pdf_glyphs import to_fraction
    (x0, y0), (x1, y1) = to_fraction(page, box[0], box[1]), to_fraction(page, box[2], box[3])
    (left, right), (top, bottom) = sorted((x0 * shown.width, x1 * shown.width)), sorted((y0 * shown.height, y1 * shown.height))
    left, top = min(math.ceil(left), shown.width - 1), min(math.ceil(top), shown.height - 1)
    left, top = max(0, left), max(0, top)
    if solid:
        left, top, right, bottom = max(0, left - 3), max(0, top - 3), right + 3, bottom + 3
    part = shown.crop((left, top, max(left + 1, min(shown.width, int(right))), max(top + 1, min(shown.height, int(bottom)))))
    return any(high - low > FAINT for low, high in part.getextrema())


def covered_runs(path, *, unseen: bool = False) -> dict[int, list[tuple[tuple[float, float, float, float], str]]]:
    """쪽 번호 → 가린 글자 객체(unseen이면 그려도 보이지 않는 글자 객체) [(상자, 글)]. 글자 층을 읽지 않는 파서(Docling)의 결과에서 같은 글을 빼는 데 쓴다."""
    import pypdfium2 as pdfium
    found: dict[int, list] = {}
    with PDFIUM:
        try:
            pdf = pdfium.PdfDocument(str(path))
        except Exception:  # noqa: BLE001 — 열지 못하면 파서 오류가 따로 난다
            return found
        try:
            for index in range(len(pdf)):
                page = pdf[index]
                textpage = page.get_textpage()
                try:
                    layers = observe(page, textpage)
                    runs = [(box, text) for box, text in zip(*((layers.unseen, layers.unseen_text) if unseen else (layers.covered, layers.covered_text))) if text]
                    if runs and layers.measured:
                        found[index + 1] = runs
                finally:
                    textpage.close()
                    page.close()
        finally:
            pdf.close()
    return found


def removed_warning(number: int, cut: dict) -> str:
    parts = []
    if cut.get("covered"):
        parts.append(f"뒤에 그린 도형·그림에 가린 글자 '{cut['covered'][:80]}'")
    if cut.get("unseen"):
        parts.append(f"투명하거나 바탕과 같은 색의 글자 '{cut['unseen'][:80]}'")
    if cut.get("outside"):
        parts.append(f"쪽의 보이는 범위(CropBox) 밖 글자 '{cut['outside'][:80]}'")
    return notice("other", f"PDF {number}쪽: 화면에 보이지 않는 " + " · ".join(parts) + "을(를) 결과에서 뺐습니다(초안·가림 처리일 수 있음). 원본에서 확인하세요.")


def hidden_chars(page, textpage, layers: PageLayers | None, *, keep_covered: bool = False,
                 keep_outside: bool = False, keep_unseen: bool = False) -> dict[str, list[int]] | None:
    """화면에 보이지 않는 글자 번호 {'outside': CropBox 밖, 'covered': 가린 글자 객체, 'unseen': 투명하거나 바탕과 같은 색}. 뺄 글자가 있을 수 없는 쪽이면 None."""
    import pypdfium2.raw as raw
    crop, media = page.get_cropbox(), page.get_mediabox()
    cropped = not keep_outside and any(abs(a - b) > _CROP_SLACK for a, b in zip(crop, media))
    covered = set(layers.covered_objects) if layers and layers.measured and not keep_covered else set()
    unseen = set(layers.unseen_objects) if layers and layers.measured and not keep_unseen else set()
    words = layers.covered_chars if layers and layers.measured and not keep_covered else set()
    if not cropped and not covered and not unseen and not words:
        return None
    cut: dict[str, list[int]] = {"outside": [], "covered": [], "unseen": []}
    for index in range(textpage.count_chars()):
        left, bottom, right, top = textpage.get_charbox(index)
        if right <= left and top <= bottom:
            continue  # 줄바꿈처럼 만들어진 글자
        x, y = (left + right) / 2, (bottom + top) / 2
        if cropped and not (crop[0] <= x <= crop[2] and crop[1] <= y <= crop[3]):
            cut["outside"].append(index)
        elif index in words:
            cut["covered"].append(index)
        elif covered or unseen:
            key = _handle(raw.FPDFText_GetTextObject(textpage.raw, index))
            if key in covered:
                cut["covered"].append(index)
            elif key in unseen:
                cut["unseen"].append(index)
    return cut


def _name(getter, handle) -> str:
    import ctypes
    size = getter(handle, None, 0)
    if not size:
        return ""
    buffer = ctypes.create_string_buffer(size)
    getter(handle, buffer, size)
    return buffer.value.decode("utf-8", "replace")


def symbol_chars(page, textpage) -> dict[int, str]:
    """기호 글꼴(Symbol·Wingdings 1~3·Webdings)로 그린 글자 → 화면에 보이는 유니코드 {글자 번호: 글자}.
    글꼴에 유니코드 대응이 없거나 사설 영역(F0xx)으로 대응한 PDF는 글자 층에 'à'·U+F0E0이 남는다. Office와 같은 표로 바꾼다."""
    import pypdfium2.raw as raw
    from app.pdf_equation import equation_font
    from app.pdf_glyphs import font_name
    from app.textnorm import SYMBOL_PLACEHOLDER, pdf_font_key, symbol_font_char

    private = _PRIVATE.search(textpage.get_text_range()) is not None
    if not private and not any(pdf_font_key(_name(raw.FPDFFont_GetBaseFontName, raw.FPDFTextObj_GetFont(obj.raw)))
                               for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT], max_depth=4)):
        return {}
    fonts: dict[str, str | None] = {}
    out: dict[int, str] = {}
    unnamed: list[int] = []
    for index in range(textpage.count_chars()):
        code = raw.FPDFText_GetUnicode(textpage.raw, index)
        code = _WINDOWS.get(code, code)
        if code <= 0x20 or not (code <= 0xFF or 0xE000 <= code <= 0xF8FF):
            continue
        if 0xE000 <= code <= 0xF8FF and not 0xF000 <= code <= 0xF0FF:
            if equation_font(font_name(textpage.raw, index)):
                continue                        # 수식은 글자를 읽을 때 바꾼다(pdf_equation)
            unnamed.append(index)
            continue
        name = font_name(textpage.raw, index)
        key = fonts[name] if name in fonts else fonts.setdefault(name, pdf_font_key(name))
        if key is None:
            if code >= 0xF000:
                unnamed.append(index)
            continue
        mapped = symbol_font_char(key, code)
        if mapped is None and 0xF000 <= code <= 0xF0FF:
            mapped = SYMBOL_PLACEHOLDER  # 표에 없는 기호: 빼면 'A → B'가 'A  B'가 된다
        if mapped is not None and mapped != chr(raw.FPDFText_GetUnicode(textpage.raw, index)):
            out[index] = mapped
    if unnamed:
        shots = _shots(page, textpage, unnamed)
        first: dict[str, dict[int, object]] = {}
        for index, image in shots.items():
            first.setdefault(font_name(textpage.raw, index), {}).setdefault(raw.FPDFText_GetUnicode(textpage.raw, index), image)
        tables = {name: symbol_table(images) for name, images in first.items()}
        for index, image in shots.items():
            code, table = raw.FPDFText_GetUnicode(textpage.raw, index), tables[font_name(textpage.raw, index)]
            left, bottom, right, top = textpage.get_charbox(index, loose=True)
            if shape := table and symbol_font_char(table, code) or drawn_shape(image) or small_dot(image, _SHOT * (top - bottom)):
                out[index] = shape
    return out


_SIGNS = {"symbol": {0xF0B7: "●", 0xF03D: "=", 0xF0A8: "◆", 0xF0B1: "±"},
          "wingdings": {0xF06C: "●", 0xF06E: "■", 0xF06F: "□", 0xF075: "◆", 0xF077: "◆", 0xF0A7: "■", 0xF0A8: "□"}}


def symbol_table(images: dict[int, object]) -> str | None:
    """이름을 잃은 글꼴의 글자 그림 {U+F0xx: 그림} → 기호 글꼴 표 이름. 모양으로 알아볼 수 있는 글자가 한 표에만 맞을 때 정한다."""
    seen = {code: "±" if _plus_minus(image) else "=" if _two_bars(image) else drawn_shape(image) for code, image in images.items() if any(code in signs for signs in _SIGNS.values())}
    fits = [name for name, signs in _SIGNS.items() if any(shape and signs.get(code) == shape for code, shape in seen.items())
            and not any(shape and signs.get(code, shape) != shape for code, shape in seen.items())]
    return fits[0] if len(fits) == 1 else None


def _plus_minus(image) -> bool:
    """가로 막대 둘 가운데 위의 것에만 가운데를 지나는 세로획이 있는 그림(±)인지."""
    ink = [[image.getpixel((x, y)) < 128 for x in range(image.width)] for y in range(image.height)]
    while ink and not any(ink[0]):
        ink.pop(0)
    while ink and not any(ink[-1]):
        ink.pop()
    longest = max(map(sum, ink), default=0)
    if longest < 8:
        return False
    marks = "".join("-" if sum(row) >= 0.85 * longest else " " if not any(row) else "|" if sum(row) <= 0.35 * longest else "?" for row in ink)
    left = min(row.index(True) for row in ink if any(row))
    upright = [x - left for row, mark in zip(ink, marks) if mark == "|" for x, on in enumerate(row) if on]
    return re.fullmatch(r"\|+\??-+\??\|+ *-+", marks) is not None and all(0.3 * longest <= x <= 0.7 * longest for x in upright)


def _two_bars(image) -> bool:
    """가로 막대 둘만 있는 그림(=)인지."""
    ink = [[image.getpixel((x, y)) < 128 for x in range(image.width)] for y in range(image.height)]
    widths = [sum(row) for row in ink]
    longest = max(widths, default=0)
    if longest < 0.4 * image.width or longest < 8:
        return False
    runs = [value >= 0.85 * longest for value in widths if value >= 0.85 * longest or value <= 0.15 * longest]
    return len(runs) >= 0.85 * len(widths) and sum(1 for a, b in zip([False, *runs], [*runs, False]) if b and not a) == 2


# 기호 글꼴의 0x80~0x9F를 cp1252 글자로 적는 PDF가 있다(Wingdings의 •가 Ÿ).
_WINDOWS = {ord(bytes([code]).decode("cp1252", "replace")): code for code in range(0x80, 0xA0) if bytes([code]).decode("cp1252", "replace") != "\ufffd"}
_PRIVATE = re.compile("[\ue000-\uf8ff]")
_SHOT = 8            # 글자 모양을 볼 때의 확대 비율(10pt 글자가 80화소)


def _shots(page, textpage, indexes: list[int]) -> dict[int, object]:
    """사설 영역으로만 적힌 글자의 그림 {글자 번호: 그림}. 한글 문서에서 만든 PDF는 유니코드 대응이 없는 글자를 모두 U+F000으로 적어(□·『·㊞이 같은 값)
    값으로는 무슨 글자인지 알 수 없다."""
    from app.pdf_glyphs import to_fraction
    bitmap = page.render(scale=_SHOT, grayscale=True)
    try:
        image = bitmap.to_pil().convert("L")
    finally:
        bitmap.close()
    out = {}
    for index in indexes:
        left, bottom, right, top = textpage.get_charbox(index)
        (x0, y0), (x1, y1) = to_fraction(page, left, bottom), to_fraction(page, right, top)
        xs, ys = sorted((x0 * image.width, x1 * image.width)), sorted((y0 * image.height, y1 * image.height))
        out[index] = image.crop((max(0, int(xs[0]) - 2), max(0, int(ys[0]) - 2), min(image.width, int(xs[1]) + 3), min(image.height, int(ys[1]) + 3)))
    return out


def small_dot(image, size: float) -> str | None:
    """글자 크기(size, 화소)에 견주어 아주 작고 속이 찬 점이면 가운뎃점."""
    ground = image.getpixel((0, 0))
    ink = image.point([255 if abs(value - ground) > 100 else 0 for value in range(256)])
    box = ink.getbbox()
    if box is None:
        return None
    width, height = box[2] - box[0], box[3] - box[1]
    return "·" if max(width, height) <= 0.25 * size and 0.6 <= width / height <= 1.67 and sum(ink.histogram()[128:]) >= 0.6 * width * height else None


def drawn_shape(image) -> str | None:
    """글자 하나의 그림(L)이 이름을 정할 수 있는 단순한 모양이면 그 글자, 아니면 None."""
    from PIL import Image, ImageChops, ImageDraw
    if min(image.size) < 10:
        return None
    ground = Image.new("L", image.size, image.getpixel((0, 0)))
    drawn = ImageChops.difference(image, ground)
    strongest = drawn.getextrema()[1]
    if strongest < 60:
        return None
    ink = drawn.point([255 if value > strongest / 2 else 0 for value in range(256)])
    edges = [(x, y) for x in range(ink.width) for y in (0, ink.height - 1)] + [(x, y) for y in range(ink.height) for x in (0, ink.width - 1)]
    for spot in edges:                          # 옆 글자의 끝
        if ink.getpixel(spot):
            ImageDraw.floodfill(ink, spot, 0)
    if ink.getbbox() is None:
        return None
    ink = ink.crop(ink.getbbox())
    width, height = ink.size
    if min(width, height) < 8:
        return None
    area = lambda shape: sum(shape.histogram()[128:])  # noqa: E731
    padded = Image.new("L", (width + 2, height + 2), 0)
    padded.paste(ink, (1, 1))
    ImageDraw.floodfill(padded, (0, 0), 128)
    solid = padded.crop((1, 1, width + 1, height + 1)).point([0 if value == 128 else 255 for value in range(256)])    # 안쪽을 메운 모양
    hollow = area(ink) < 0.75 * area(solid)
    if not 0.75 <= width / height <= 1.33:
        return _corner_bracket(ink, solid, area) if 0.4 <= width / height < 0.75 else None

    def like(draw) -> float:
        model = Image.new("L", ink.size, 0)
        draw(ImageDraw.Draw(model))
        return area(ImageChops.darker(solid, model)) / area(ImageChops.lighter(solid, model))
    right, bottom, middle, half = width - 1, height - 1, (width - 1) / 2, (height - 1) / 2
    models = {"■□": lambda pen: pen.rectangle((0, 0, right, bottom), fill=255), "●○": lambda pen: pen.ellipse((0, 0, right, bottom), fill=255),
              "◆◇": lambda pen: pen.polygon([(middle, 0), (right, half), (middle, bottom), (0, half)], fill=255),
              "▶▷": lambda pen: pen.polygon([(0, 0), (right, half), (0, bottom)], fill=255), "◀◁": lambda pen: pen.polygon([(right, 0), (0, half), (right, bottom)], fill=255),
              "▲△": lambda pen: pen.polygon([(middle, 0), (right, bottom), (0, bottom)], fill=255), "▼▽": lambda pen: pen.polygon([(0, 0), (right, 0), (middle, bottom)], fill=255)}
    score, names = max((like(draw), names) for names, draw in models.items())
    if score < 0.9:
        return None
    if not hollow:
        return names[0] if area(ink) >= 0.97 * area(solid) else None
    edge = max(2, round(0.22 * min(width, height)))
    core = Image.new("L", ink.size, 0)              # 테두리를 뺀 안쪽
    core.paste(solid.resize((width - 2 * edge, height - 2 * edge)), (edge, edge))
    inside = ImageChops.darker(ink, core)
    if inside.getbbox() is None:
        return names[1]
    if names != "●○":
        return None
    ImageDraw.floodfill(ink, next((x, 0) for x in range(width) if ink.getpixel((x, 0))), 0)     # 원을 지우면 원 안의 글이 남는다
    return "㊞" if ink.getbbox() is not None and _stamp(ink.crop(ink.getbbox())) else None


def _corner_bracket(ink, solid, area) -> str | None:
    """낫표 「」『』. 두 겹 낫표는 가운데가 빈 ㄱ자 띠라 안쪽을 메우면 넓어진다."""
    from PIL import Image
    width, height = ink.size
    for turned, names in ((False, "「『"), (True, "」』")):
        shape = solid.transpose(Image.Transpose.ROTATE_180) if turned else solid
        top, side = shape.crop((0, 0, width, 1)), shape.crop((0, 0, 1, height))
        rest = shape.crop((round(0.55 * width), round(0.4 * height), width, height))
        if area(top) >= 0.85 * width and area(side) >= 0.9 * height and rest.getbbox() is None:
            return names[1] if area(ink) < 0.85 * area(solid) else names[0] if area(solid) < 0.45 * width * height else None
    return None


def _stamp(core) -> bool:
    """원 안의 글이 '인'인지: 왼쪽 위의 고리, 오른쪽의 세로획, 아래의 가로획."""
    width, height = core.size
    column = lambda x: sum(1 for y in range(height) if core.getpixel((x, y)) > 128) / height  # noqa: E731
    row = lambda y, left, right: sum(1 for x in range(left, right) if core.getpixel((x, y)) > 128) / width  # noqa: E731
    stem = max((column(x), x) for x in range(round(0.55 * width), width))
    base = max(row(y, 0, width) for y in range(round(0.65 * height), height))
    ring = core.crop((0, 0, round(0.6 * width), round(0.62 * height)))
    box = ring.getbbox()
    if stem[0] < 0.4 or base < 0.4 or box is None:
        return False
    middle = round((box[0] + box[2]) / 2), round((box[1] + box[3]) / 2)
    crossings = [any(ring.getpixel((x, middle[1])) > 128 for x in span) for span in (range(box[0], middle[0]), range(middle[0] + 1, box[2]))]
    return ring.getpixel(middle) <= 128 and all(crossings)
