"""스캔 쪽의 그림에서 글줄처럼 보이는 자리의 양을 재서 모델이 읽은 글의 양과 견준다. 글자가 무엇인지는 읽지 않는다.

모델은 긴 쪽의 뒷부분이나 옆 단을 통째로 빠뜨리고도 그럴듯한 글을 낸다. 양이 크게 모자란 쪽만 알린다.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

SCARCE = 0.5                 # 읽은 글이 추정량의 이만큼도 안 되면 알린다. 공개 문서의 글자 쪽에서는 90%가 0.83~1.46이었고, 0.5보다 낮은 것은 화면 갈무리의 글을 읽지 않은 쪽뿐이었다
LEAST = 60                   # 추정한 양이 이보다 적은 쪽(표지·사진)은 보지 않는다
CELL = 4                     # 글줄을 찾을 때 뭉뚱그리는 화소
_RUNS = re.compile(rb"\x01+")


@dataclass
class Band:
    """글줄 하나로 보이는 자리(그림 화소)."""
    left: int
    top: int
    right: int
    bottom: int

    @property
    def amount(self) -> float:
        """글자 높이를 1로 본 너비."""
        return (self.right - self.left) / max(1, self.bottom - self.top)


def bands(image) -> list[Band]:
    """배율 2 안팎으로 그린 회색 쪽 그림에서 글줄로 보이는 자리들."""
    from PIL import Image, ImageChops, ImageFilter
    width, height = image.size
    ground = image.resize((max(1, width // 16), max(1, height // 16)), Image.Resampling.BOX).filter(ImageFilter.MedianFilter(5)).resize((width, height))
    ink = ImageChops.difference(image, ground).point([255 if value > 60 else 0 for value in range(256)])
    # 표의 선은 글줄을 한 덩어리로 붙인다. 길게 이어진 가로·세로 선을 지운다
    for size in ((width, max(1, height // 36)), (max(1, width // 72), height)):
        solid = ink.resize(size, Image.Resampling.BOX).point([255 if value > 235 else 0 for value in range(256)]).filter(ImageFilter.MaxFilter(3))
        ink = ImageChops.subtract(ink, solid.resize((width, height), Image.Resampling.NEAREST))
    # 가로로 뭉개 낱말을 잇는다. 세로는 줄 사이가 붙지 않게 그대로 둔다
    small = ink.resize((width // CELL, height // 2), Image.Resampling.BOX).point([1 if value > 25 else 0 for value in range(256)])
    wide, high = small.size
    data = small.tobytes()
    open_: list[list[int]] = []        # [왼쪽, 위, 오른쪽, 마지막 줄, 칸 수]
    done: list[list[int]] = []
    for y in range(high):
        row = data[y * wide:(y + 1) * wide]
        runs: list[list[int]] = []
        for match in _RUNS.finditer(row):
            if runs and match.start() - runs[-1][1] <= 3:
                runs[-1][1] = match.end()
            else:
                runs.append([match.start(), match.end()])
        for start, end in runs:
            touching = [item for item in open_ if item[3] >= y - 1 and start < item[2] + 1 and end > item[0] - 1]
            if not touching:
                open_.append([start, y, end, y, end - start])
                continue
            first = touching[0]
            for other in touching[1:]:
                first[0], first[1], first[2], first[4] = min(first[0], other[0]), min(first[1], other[1]), max(first[2], other[2]), first[4] + other[4]
                open_.remove(other)
            first[0], first[2], first[3], first[4] = min(first[0], start), max(first[2], end), y, first[4] + end - start
        done += [item for item in open_ if item[3] < y - 1]
        open_ = [item for item in open_ if item[3] >= y - 1]
    out = []
    for left, top, right, bottom, filled in done + open_:
        tall, long = (bottom - top + 1) * 2, (right - left) * CELL
        if 9 <= tall <= 70 and long >= 0.8 * tall and 0.25 <= filled / ((right - left) * (bottom - top + 1)) <= 0.995:
            out.append(Band(left * CELL, top * 2, right * CELL, bottom * 2 + 2))
    return out


def amount(text: str) -> float:
    """글의 너비: 한글·한자는 글자 높이만큼, 나머지는 그 절반."""
    return sum(1.0 if char >= "\u1100" else 0.5 for char in text if not char.isspace())


def check_volume(glance, unit, view, lines: list[int], tally) -> list[dict]:
    from app.verify_rules import finding
    held = sum(amount(view.plain[n]) for n in lines if "모델 생성" not in view.raw[n - 1] and "도식 연결:" not in view.raw[n - 1])
    seen = sum(band.amount for band in bands(glance))
    if not held:
        tally.skip("읽은 글이 없는 쪽")
    elif seen < LEAST:
        tally.skip("글줄이 적은 쪽")
    elif held >= SCARCE * seen:
        tally.agreed += 1
    else:
        tally.conflict += 1
        return [finding(unit, "medium", "scan_volume", f"그림에 보이는 글줄의 양에 비해 읽은 글이 약 {100 * held / seen:.0f}%뿐입니다. 모델이 쪽의 일부를 빠뜨렸는지 원본 그림과 비교하세요.",
                        ref=f"{unit.label} 글의 양", line=lines[0], line_end=lines[-1], result=view.text_at(lines[0]))]
    return []
