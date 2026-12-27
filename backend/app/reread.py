"""의심점 한 자리를 OCR 모델로 다시 읽는다. 사람이 누를 때만 부르고, 결과를 고치지 않는다.

모델에는 원본에서 오린 그림만 보내고 파서의 값이나 의심한 까닭은 알리지 않는다(알리면 그 값을 따라 읽는다). 모델도 틀리므로 무엇이 맞는지 정하지 않고,
원본 글자와 결과의 값 가운데 모델의 답에 있는 것과 없는 것만 나눠 보인다.
"""
from __future__ import annotations

import re

from app.quantity import contains, folded

MARGIN = 2.0                 # 오린 그림 둘레의 여백(pt). 옆 행이 반쯤 걸리면 모델이 그 행을 지어내 읽는다
LONG_EDGE = 2000             # 오린 그림의 긴 변(화소)
_TOKEN = re.compile(r"[<>≤≥±+\-−]?\s?\d[\d.,:]*(?:\s?(?:%|°[CF]|℃|[A-Za-zμµΩ]{1,4}(?:/[A-Za-z]{1,3})?)(?![A-Za-z]))?|[A-Za-z가-힣_][\w가-힣./-]*")


def values(text: str) -> list[str]:
    """견줄 값: 수(부호·단위까지)와 낱말."""
    found = (" ".join(match.split()).strip(".,:") for match in _TOKEN.findall(re.sub(r"[|*`~]+", " | ", text or "")))
    return list(dict.fromkeys(value for value in found if value))[:60]


def compare(reading: str, source: str, result: str) -> dict:
    """모델의 답에 없는 값. 원본 글자와 결과에 모두 있는 값은 shared로 센다."""
    held = folded(reading)
    ours, theirs = values(source), values(result)
    return {"source_absent": [value for value in ours if not contains(value, held)], "result_absent": [value for value in theirs if not contains(value, held)],
            "source_values": len(ours), "result_values": len(theirs)}


def picture(path, page: int, box: list[float]):
    """의심점의 자리(쪽 그림에 대한 비율의 상자)를 오린 그림."""
    import pypdfium2 as pdfium
    from app.pdf_layers import PDFIUM
    with PDFIUM, pdfium.PdfDocument(str(path)) as pdf:
        pdf.init_forms()
        handle = pdf[page - 1]
        try:
            width, height = handle.get_size()
            left, top = max(0.0, box[0] * width - MARGIN), max(0.0, box[1] * height - MARGIN)
            right, bottom = min(width, box[2] * width + MARGIN), min(height, box[3] * height + MARGIN)
            scale = min(6.0, LONG_EDGE / max(right - left, bottom - top, 1.0))
            bitmap = handle.render(scale=scale, crop=(left, height - bottom, width - right, top))
            try:
                return bitmap.to_pil().convert("RGB")
            finally:
                bitmap.close()
        finally:
            handle.close()
