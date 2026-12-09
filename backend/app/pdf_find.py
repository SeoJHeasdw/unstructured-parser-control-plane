"""PDF 원본 한 쪽의 그림과, 그 쪽에서 찾은 글자의 상자: 원문 대조의 텍스트 찾기가 원본 쪽 안을 칠하는 데 쓴다. 대조 규칙이 아니다.

찾기는 원본 글자 찾기(source_find)와 같은 기준이다: 글자 층에서 화면에 보이는 글자만, 한 줄 안에서, 같은 접기(공백 무시 선택).
상자는 그린 그림에 대한 비율(왼쪽 위 원점)이라 CropBox·/Rotate를 따로 계산하지 않는다(pdfium이 그리는 변환을 그대로 쓴다).
"""
from __future__ import annotations

import ctypes
import io

from app.source_find import _key

RENDER_LONG_EDGE = 1600     # 쪽 그림의 긴 변(px): 화면 칸보다 넉넉하고 PNG가 너무 크지 않은 값
RENDER_MAX_SCALE = 3.0      # 작은 쪽을 지나치게 키우지 않는다
MAX_HITS = 500              # 한 쪽에서 칠하는 찾은 자리 상한
_GRID = 100_000             # FPDF_PageToDevice는 정수 좌표를 주므로 이 크기의 가상 화면에서 비율을 얻는다


class PageOutOfRange(ValueError):
    pass


def _open_page(pdf, page: int):
    total = len(pdf)
    if not 1 <= page <= total:
        raise PageOutOfRange(f"쪽은 1~{total}입니다.")
    return pdf[page - 1], total


def render_page(path, page: int) -> tuple[bytes, int]:
    """그 쪽을 PNG로 (그림, 전체 쪽 수)."""
    import pypdfium2 as pdfium
    from app.pdf_layers import PDFIUM
    with PDFIUM, pdfium.PdfDocument(str(path)) as pdf:
        handle, total = _open_page(pdf, page)
        try:
            width, height = handle.get_size()
            scale = min(RENDER_MAX_SCALE, RENDER_LONG_EDGE / max(width, height, 1.0))
            bitmap = handle.render(scale=scale)
            try:
                image = bitmap.to_pil()
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
            finally:
                bitmap.close()
        finally:
            handle.close()
    return buffer.getvalue(), total


def _lines(textpage, skip: set[int]) -> list[list[tuple[str, int]]]:
    """글자 층을 pdfium이 나눈 줄로: [(글자, 글자 번호)]. 화면에 보이지 않는 글자(skip)는 뺀다."""
    import pypdfium2.raw as raw
    lines: list[list[tuple[str, int]]] = []
    current: list[tuple[str, int]] = []
    for index in range(textpage.count_chars()):
        if index in skip:
            continue
        code = raw.FPDFText_GetUnicode(textpage.raw, index)
        char = chr(code) if 0 < code < 0x110000 else ""
        if char in ("\r", "\n"):
            if current:
                lines.append(current)
            current = []
            continue
        if char:
            current.append((char, index))
    if current:
        lines.append(current)
    return lines


def _spans(lines: list[list[tuple[str, int]]], key: str, ignore_spaces: bool) -> list[tuple[int, int]]:
    """찾은 자리마다 (첫 글자 번호, 끝 글자 번호). 줄마다 str.count처럼 겹치지 않게 왼쪽부터 센다."""
    spans: list[tuple[int, int]] = []
    for line in lines:
        folded, owners = [], []
        for char, index in line:
            for piece in _key(char, ignore_spaces):
                folded.append(piece)
                owners.append(index)
        text = "".join(folded)
        start = text.find(key)
        while start >= 0:
            spans.append((owners[start], owners[start + len(key) - 1]))
            if len(spans) >= MAX_HITS:
                return spans
            start = text.find(key, start + len(key))
    return spans


def _to_fraction(page, x: float, y: float) -> tuple[float, float]:
    import pypdfium2.raw as raw
    dx, dy = ctypes.c_int(), ctypes.c_int()
    raw.FPDF_PageToDevice(page.raw, 0, 0, _GRID, _GRID, 0, x, y, ctypes.byref(dx), ctypes.byref(dy))
    return dx.value / _GRID, dy.value / _GRID


def _boxes(page, textpage, first: int, last: int) -> list[list[float]]:
    """글자 범위를 pdfium이 줄마다 묶은 사각형으로: [왼쪽, 위, 오른쪽, 아래] 그림 비율."""
    boxes = []
    for index in range(textpage.count_rects(first, last - first + 1)):
        left, bottom, right, top = textpage.get_rect(index)
        corners = [_to_fraction(page, x, y) for x, y in ((left, bottom), (right, top))]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        box = [max(0.0, min(xs)), max(0.0, min(ys)), min(1.0, max(xs)), min(1.0, max(ys))]
        if box[2] > box[0] and box[3] > box[1]:
            boxes.append([round(value, 5) for value in box])
    return boxes


def find_on_page(path, page: int, needle: str, ignore_spaces: bool = False) -> dict:
    """그 쪽에서 찾은 자리: {'page', 'pages', 'hits': [[상자, …], …], 'more'}. 상자는 render_page 그림에 대한 비율."""
    import pypdfium2 as pdfium
    from app.pdf_layers import PDFIUM, hidden_chars, observe
    key = _key(needle, ignore_spaces)
    with PDFIUM, pdfium.PdfDocument(str(path)) as pdf:
        handle, total = _open_page(pdf, page)
        textpage = handle.get_textpage()
        try:
            if not key.strip():
                return {"page": page, "pages": total, "hits": [], "more": False}
            cut = hidden_chars(handle, textpage, observe(handle, textpage)) or {}
            skip = {index for indexes in cut.values() for index in indexes}
            spans = _spans(_lines(textpage, skip), key, ignore_spaces)
            hits = [boxes for first, last in spans if (boxes := _boxes(handle, textpage, first, last))]
        finally:
            textpage.close()
            handle.close()
    return {"page": page, "pages": total, "hits": hits, "more": len(spans) >= MAX_HITS}
