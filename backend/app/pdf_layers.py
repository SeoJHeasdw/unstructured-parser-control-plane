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
COVERED = 0.8         # 글자 상자의 이 비율 이상을 뒤에 그린 불투명 도형·그림이 덮으면 '가린 글자'
_CROP_SLACK = 1.0     # CropBox와 MediaBox 차이를 무시하는 폭(pt)


@dataclass
class HiddenRegion:
    """그림 하나 위에 얹힌 보이지 않는 글자 묶음."""
    bbox: tuple[float, float, float, float]          # 그림 상자 (왼쪽, 아래, 오른쪽, 위), PDF 포인트
    text: str
    numbers: list[str]
    chars: int

    def as_dict(self) -> dict:
        return {"bbox": [round(v, 1) for v in self.bbox], "text": self.text[:400], "numbers": self.numbers[:40], "chars": self.chars}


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
    measured: bool = True

    @property
    def hidden_page(self) -> bool:
        """스캔 + OCR 숨은 층 쪽."""
        return self.measured and self.invisible_over_image >= 4 and self.invisible_over_image >= PAGE_SHARE * max(self.chars, 1)


def _area(box) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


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
    boxes = [tuple(obj.get_bounds()) for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=4)]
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
            box = tuple(obj.get_bounds())
            best, share = None, 0.0
            for index, image in enumerate(images):
                covered = _overlap(box, image) / max(_area(box), 1e-6)
                if covered > share:
                    best, share = index, covered
            if best is not None and share >= OVER_IMAGE:
                layers.invisible_over_image += count
                grouped.setdefault(best, []).append(text)
        _find_covered(page, textpage, layers)
        for index, texts in grouped.items():
            joined = " ".join(" ".join(texts).split())
            layers.regions.append(HiddenRegion(bbox=images[index], text=joined, numbers=_NUMBER.findall(joined),
                                               chars=sum(1 for ch in joined if not ch.isspace())))
    except Exception:
        layers.measured = False
    return layers


def _opaque_fill(obj) -> bool:
    import ctypes
    import pypdfium2.raw as raw
    mode, stroke = ctypes.c_int(0), ctypes.c_int(0)
    if not raw.FPDFPath_GetDrawMode(obj.raw, ctypes.byref(mode), ctypes.byref(stroke)) or mode.value == raw.FPDF_FILLMODE_NONE:
        return False
    r, g, b, a = (ctypes.c_uint(0) for _ in range(4))
    if not raw.FPDFPageObj_GetFillColor(obj.raw, ctypes.byref(r), ctypes.byref(g), ctypes.byref(b), ctypes.byref(a)):
        return False
    return a.value == 255


def _handle(pointer) -> int | None:
    import ctypes
    return ctypes.cast(pointer, ctypes.c_void_p).value


def _find_covered(page, textpage, layers: PageLayers) -> None:
    """보이는 글자 객체 뒤(그리는 순서상 나중)에 그린 불투명 도형·그림이 글자 상자를 덮는지. 덮개보다 나중에 그린 글자는 그 위에 보인다."""
    import pypdfium2.raw as raw
    texts, covers = [], []
    for order, obj in enumerate(page.get_objects(max_depth=4, textpage=textpage)):
        kind = obj.type
        if kind == raw.FPDF_PAGEOBJ_TEXT:
            if raw.FPDFTextObj_GetTextRenderMode(obj.raw) == raw.FPDF_TEXTRENDERMODE_INVISIBLE:
                continue
            texts.append((order, tuple(obj.get_bounds()), obj))
        elif kind == raw.FPDF_PAGEOBJ_IMAGE or (kind == raw.FPDF_PAGEOBJ_PATH and _opaque_fill(obj)):
            covers.append((order, tuple(obj.get_bounds())))
    if not covers:
        return
    for order, box, obj in texts:
        if any(after > order and _overlap(box, cover) >= COVERED * max(_area(box), 1e-6) for after, cover in covers):
            layers.covered.append(box)
            layers.covered_objects.add(_handle(obj.raw))
            try:
                layers.covered_text.append(" ".join(obj.extract().split()))
            except Exception:  # noqa: BLE001 — 글을 못 읽어도 위치로 뺀다
                layers.covered_text.append("")


def covered_runs(path) -> dict[int, list[tuple[tuple[float, float, float, float], str]]]:
    """쪽 번호 → 가린 글자 객체 [(상자, 글)]. 글자 층을 읽지 않는 파서(Docling)의 결과에서 같은 글을 빼는 데 쓴다."""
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
                    runs = [(box, text) for box, text in zip(layers.covered, layers.covered_text) if text]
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
    if cut.get("outside"):
        parts.append(f"쪽의 보이는 범위(CropBox) 밖 글자 '{cut['outside'][:80]}'")
    return notice("other", f"PDF {number}쪽: 화면에 보이지 않는 " + " · ".join(parts) + "을(를) 결과에서 뺐습니다(초안·가림 처리일 수 있음). 원본에서 확인하세요.")


def hidden_chars(page, textpage, layers: PageLayers | None, *, keep_covered: bool = False,
                 keep_outside: bool = False) -> dict[str, list[int]] | None:
    """화면에 보이지 않는 글자 번호 {'outside': CropBox 밖, 'covered': 가린 글자 객체}. 뺄 글자가 있을 수 없는 쪽이면 None."""
    import pypdfium2.raw as raw
    crop, media = page.get_cropbox(), page.get_mediabox()
    cropped = not keep_outside and any(abs(a - b) > _CROP_SLACK for a, b in zip(crop, media))
    covered = set(layers.covered_objects) if layers and layers.measured and not keep_covered else set()
    if not cropped and not covered:
        return None
    cut: dict[str, list[int]] = {"outside": [], "covered": []}
    for index in range(textpage.count_chars()):
        left, bottom, right, top = textpage.get_charbox(index)
        if right <= left and top <= bottom:
            continue  # 줄바꿈처럼 만들어진 글자
        x, y = (left + right) / 2, (bottom + top) / 2
        if cropped and not (crop[0] <= x <= crop[2] and crop[1] <= y <= crop[3]):
            cut["outside"].append(index)
        elif covered and _handle(raw.FPDFText_GetTextObject(textpage.raw, index)) in covered:
            cut["covered"].append(index)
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
    import ctypes
    import pypdfium2.raw as raw
    from app.textnorm import SYMBOL_PLACEHOLDER, pdf_font_key, symbol_font_char

    if not any(pdf_font_key(_name(raw.FPDFFont_GetBaseFontName, raw.FPDFTextObj_GetFont(obj.raw)))
               for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT], max_depth=4)):
        return {}
    flags = ctypes.c_int()
    fonts: dict[str, str | None] = {}
    out: dict[int, str] = {}
    for index in range(textpage.count_chars()):
        code = raw.FPDFText_GetUnicode(textpage.raw, index)
        if code <= 0x20 or not (code <= 0xFF or 0xF000 <= code <= 0xF0FF):
            continue
        size = raw.FPDFText_GetFontInfo(textpage.raw, index, None, 0, ctypes.byref(flags))
        buffer = ctypes.create_string_buffer(max(size, 1))
        raw.FPDFText_GetFontInfo(textpage.raw, index, buffer, size, ctypes.byref(flags))
        name = buffer.value.decode("utf-8", "replace")
        key = fonts[name] if name in fonts else fonts.setdefault(name, pdf_font_key(name))
        if key is None:
            continue
        mapped = symbol_font_char(key, code)
        if mapped is None and 0xF000 <= code <= 0xF0FF:
            mapped = SYMBOL_PLACEHOLDER  # 표에 없는 기호: 빼면 'A → B'가 'A  B'가 된다
        if mapped is not None and mapped != chr(code):
            out[index] = mapped
    return out
