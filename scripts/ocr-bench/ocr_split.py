"""실험: 레이아웃 모델 없이 쪽 그림을 OCR 호출 단위(띠·단·표)로 나눈다. 글자는 읽지 않는다(글자 인식은 OCR 모델이 한다).
측정 결과 PaddleOCR-VL-1.8에서는 쪽 전체 한 번 호출보다 글자 점수가 낮아 콘솔에는 넣지 않았다(docs/reports/ocr-bench/README.md).

영역 단위로 학습된 문서 OCR 모델(PaddleOCR-VL 등)에 빽빽한 쪽 전체를 한 번에 넣으면 같은 문장을 되풀이하고 표가 무너진다.
레이아웃 모델을 설치할 수 없는 PC에서는 그림의 빈 가로줄로 쪽을 띠로 자르고, 띠 가운데의 빈 세로 띠로 2단을 나누고,
괘선이 많은 띠는 표로 보아 표 지시문으로 부른다. Pillow만 쓴다.
"""
from __future__ import annotations

from dataclasses import dataclass

ANALYSIS_SIDE = 1000      # 판정은 긴 변을 이 크기로 줄인 그림에서 한다
INK = 160                 # 이보다 어두우면 잉크(0~255)
BLANK_SHARE = 0.004       # 줄의 잉크 칸이 폭의 이 비율 이하면 빈 줄
MIN_GAP_SHARE = 0.006     # 이보다 얇은 빈 줄 묶음은 글줄 사이로 보고 자르지 않는다
BAND_SHARE = 0.22         # 띠 하나의 최대 높이(쪽 높이 비율). 블록 하나가 더 크면 그 블록만으로 띠
RULE_SHARE = 0.55         # 이 비율 이상 잉크인 줄은 가로 괘선
GUTTER_SHARE = 0.025      # 2단 사이의 빈 세로 띠 최소 폭(쪽 폭 비율)
PAD = 8                   # 자른 영역 둘레 여백(원본 px)


@dataclass(frozen=True)
class Region:
    kind: str                         # 'text' | 'table'
    box: tuple[int, int, int, int]    # 원본 px (왼, 위, 오른, 아래)


def _profile(data: bytes, width: int, rows: range, cols: range) -> list[int]:
    return [sum(1 for x in cols if data[y * width + x] == 0) for y in rows]


def _runs(flags: list[bool]) -> list[tuple[int, int]]:
    """참인 칸의 연속 구간 [(시작, 끝 다음)]."""
    runs, start = [], None
    for index, flag in enumerate([*flags, False]):
        if flag and start is None:
            start = index
        elif not flag and start is not None:
            runs.append((start, index))
            start = None
    return runs


def _blocks(ink_rows: list[int], width: int, height: int) -> list[tuple[int, int]]:
    """잉크가 있는 줄 묶음. 얇은 빈 줄(글줄 사이)은 이어 붙인다."""
    blank = max(1, int(width * BLANK_SHARE))
    runs = _runs([count > blank for count in ink_rows])
    gap = max(2, int(height * MIN_GAP_SHARE))
    merged: list[list[int]] = []
    for start, end in runs:
        if merged and start - merged[-1][1] < gap:
            merged[-1][1] = end
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _bands(blocks: list[tuple[int, int]], height: int) -> list[tuple[int, int]]:
    """블록을 자르지 않고 최대 높이까지 묶는다. 띠 경계는 블록 사이 빈 줄의 가운데."""
    limit = max(1, int(height * BAND_SHARE))
    bands: list[list[int]] = []
    for start, end in blocks:
        if bands and end - bands[-1][0] <= limit:
            bands[-1][1] = end
        else:
            bands.append([start, end])
    return [(start, end) for start, end in bands]


def _is_table(data: bytes, width: int, top: int, bottom: int) -> bool:
    """가로 괘선이 3줄 이상이고 세로 괘선이 2줄 이상이면 표."""
    rows = range(top, bottom)
    if bottom - top < 6:
        return False
    full = int(width * RULE_SHARE)
    rules = _runs([count >= full for count in _profile(data, width, rows, range(width))])
    if len(rules) < 3:
        return False
    tall = int((bottom - top) * 0.6)
    columns = [sum(1 for y in rows if data[y * width + x] == 0) for x in range(width)]
    return len(_runs([count >= tall for count in columns])) >= 2


def _gutter(data: bytes, width: int, top: int, bottom: int) -> int | None:
    """띠 가운데(35~65%)의 빈 세로 띠 가운데 x. 양쪽에 글자가 있어야 2단으로 본다."""
    rows = range(top, bottom)
    columns = [sum(1 for y in rows if data[y * width + x] == 0) for x in range(width)]
    blank = max(1, int((bottom - top) * 0.01))
    lo, hi = int(width * 0.35), int(width * 0.65)
    best = None
    for start, end in _runs([count <= blank for count in columns]):
        start, end = max(start, lo), min(end, hi)
        if end - start >= max(2, int(width * GUTTER_SHARE)) and (best is None or end - start > best[1] - best[0]):
            best = (start, end)
    if best is None:
        return None
    left_ink = sum(columns[: best[0]])
    right_ink = sum(columns[best[1]:])
    return (best[0] + best[1]) // 2 if left_ink and right_ink else None


def split_page(image) -> list[Region]:
    """쪽 그림 → 읽는 순서의 OCR 영역. 나눌 근거가 없으면 쪽 전체 한 영역."""
    gray = image.convert("L")
    scale = min(1.0, ANALYSIS_SIDE / max(gray.size))
    small = gray.resize((max(1, round(gray.width * scale)), max(1, round(gray.height * scale)))) if scale < 1 else gray
    data = small.point(lambda value: 0 if value < INK else 255).tobytes()
    width, height = small.size
    ink_rows = [data[y * width:(y + 1) * width].count(0) for y in range(height)]
    blocks = _blocks(ink_rows, width, height)
    if not blocks:
        return [Region("text", (0, 0, image.width, image.height))]
    regions: list[Region] = []

    def to_box(left: int, top: int, right: int, bottom: int) -> tuple[int, int, int, int]:
        return (max(0, int(left / scale) - PAD), max(0, int(top / scale) - PAD),
                min(image.width, int(right / scale) + PAD), min(image.height, int(bottom / scale) + PAD))

    for top, bottom in _bands(blocks, height):
        if _is_table(data, width, top, bottom):
            regions.append(Region("table", to_box(0, top, width, bottom)))
            continue
        middle = _gutter(data, width, top, bottom)
        if middle is not None:
            regions.append(Region("text", to_box(0, top, middle, bottom)))
            regions.append(Region("text", to_box(middle, top, width, bottom)))
        else:
            regions.append(Region("text", to_box(0, top, width, bottom)))
    return regions
