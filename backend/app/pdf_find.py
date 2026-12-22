"""PDF 원본 한 쪽의 그림과, 그 쪽에서 찾은 글자의 상자: 원문 대조의 텍스트 찾기와 결과 칸·의심점의 자리가 원본 쪽 안을 칠하는 데 쓴다. 대조 규칙이 아니다.

찾기는 원본 글자 찾기(source_find)와 같은 기준이다: 글자 층에서 화면에 보이는 글자만, 한 줄 안에서, 같은 접기(공백 무시 선택).
상자는 그린 그림에 대한 비율(왼쪽 위 원점)이라 CropBox·/Rotate를 따로 계산하지 않는다(pdfium이 그리는 변환을 그대로 쓴다).
"""
from __future__ import annotations

import ctypes
import io
import re

from app.source_find import _key

RENDER_LONG_EDGE = 2200     # 쪽 그림의 긴 변(px): 두 배로 키워 봐도 글자가 또렷하고 PNG가 너무 크지 않은 값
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
        pdf.init_forms()        # 쪽을 열기 전에 불러야 양식 입력값·체크 상태가 그림에 그려진다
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
    """글자 범위를 줄마다 한 사각형으로: [왼쪽, 위, 오른쪽, 아래] 그림 비율. pdfium은 글자마다 따로 그린 글을 글자마다 나눠 준다."""
    boxes: list[list[float]] = []
    for index in range(textpage.count_rects(first, last - first + 1)):
        left, bottom, right, top = textpage.get_rect(index)
        corners = [_to_fraction(page, x, y) for x, y in ((left, bottom), (right, top))]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        box = [max(0.0, min(xs)), max(0.0, min(ys)), min(1.0, max(xs)), min(1.0, max(ys))]
        if box[2] <= box[0] or box[3] <= box[1]:
            continue
        box, last_box = [round(value, 5) for value in box], boxes[-1] if boxes else None
        height = box[3] - box[1]
        if last_box and min(last_box[3], box[3]) - max(last_box[1], box[1]) > 0.5 * min(height, last_box[3] - last_box[1]) and -height < box[0] - last_box[2] < 2 * height:
            last_box[:] = [min(last_box[0], box[0]), min(last_box[1], box[1]), max(last_box[2], box[2]), max(last_box[3], box[3])]
        else:
            boxes.append(box)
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


def _drop(text: str) -> str:
    """결과 글에서 원본에 없는 표시(취소선·굵게·이스케이프)를 뺀 찾기 열쇠."""
    return _key(re.sub(r"~~|\*\*|\\(?=[|_*])", "", text), True)


def _places(stream: str, key: str, limit: int = 60) -> list[tuple[int, int]]:
    out, start = [], stream.find(key) if key else -1
    while start >= 0 and len(out) < limit:
        out.append((start, start + len(key) - 1))
        start = stream.find(key, start + len(key))
    return out


def locate_on_page(path, page: int, text: str = "", near: list[str] | None = None, nth: int = 0, box: tuple[float, float, float, float] | None = None) -> dict:
    """결과의 글 하나가 그 쪽 어디에 있는지: find_on_page와 같은 모양에 hits는 0~1곳. 칸 안에서 줄이 바뀐 글도 찾는다.
    near: 같은 행의 다른 칸 글. 같은 글이 여러 곳이면 그 칸들과 높이가 가장 가까운 자리를 고르고, 그 행에도 여럿이면 왼쪽부터 nth번째다.
    box: 자동 대조가 남긴 쪽 좌표(글이 놓인 방향의 왼쪽, 위, 오른쪽, 아래). 있으면 글 대신 그 상자를 비율로 바꾼다."""
    import pypdfium2 as pdfium
    from app.pdf_glyphs import Chars
    from app.pdf_layers import PDFIUM, hidden_chars, observe
    with PDFIUM, pdfium.PdfDocument(str(path)) as pdf:
        handle, total = _open_page(pdf, page)
        textpage = handle.get_textpage()
        try:
            hits: list[list[list[float]]] = []
            if box is not None:
                turn = Chars(textpage).turn
                (a, b), (c, d) = turn(1, 0), turn(0, 1)     # 직각으로만 돌리므로 전치가 역변환이다
                corners = [_to_fraction(handle, a * u + b * v, c * u + d * v) for u, v in ((box[0], box[1]), (box[2], box[3]))]
                xs, ys = zip(*corners)
                hits = [[[round(value, 5) for value in (max(0.0, min(xs)), max(0.0, min(ys)), min(1.0, max(xs)), min(1.0, max(ys)))]]]
            else:
                cut = hidden_chars(handle, textpage, observe(handle, textpage)) or {}
                skip = {index for indexes in cut.values() for index in indexes}
                owners = [(piece, index) for line in _lines(textpage, skip) for char, index in line for piece in _key(char, True)]
                stream = "".join(piece for piece, _ in owners)

                def boxes(span: tuple[int, int]) -> list[list[float]]:
                    return _boxes(handle, textpage, owners[span[0]][1], owners[span[1]][1])

                def spot(span: tuple[int, int]) -> tuple[float, float, float]:
                    found = boxes(span)
                    return ((found[0][1] + found[0][3]) / 2, found[0][0], found[0][3] - found[0][1]) if found else (9.0, 9.0, 0.0)

                key = _drop(text)
                tries = [key, *([key[:16], max(map(_drop, text.split()), key=len)] if len(key) > 16 else [])]
                spans = next((found for part in tries if (found := _places(stream, part))), [])
                if len(spans) > 1:
                    placed = [(span, spot(span)) for span in spans]
                    anchors = [[spot(span)[0] for span in found] for value in (near or [])[:8] if (found := _places(stream, _drop(value)))]
                    away = [sum(min(abs(place[0] - height) for height in heights) for heights in anchors) for _, place in placed]
                    level = placed[away.index(min(away))][1]
                    row = sorted((place[1], span) for span, place in placed if abs(place[0] - level[0]) <= 0.6 * level[2]) if anchors else [(0, spans[0])]
                    spans = [row[min(max(nth, 0), len(row) - 1)][1]]
                hits = [found for span in spans[:1] if (found := boxes(span))]
        finally:
            textpage.close()
            handle.close()
    return {"page": page, "pages": total, "hits": hits, "more": False}
