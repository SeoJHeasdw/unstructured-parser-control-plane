"""그려진 한글·영문의 모양이 글자 층이 말하는 글자와 맞는지 글꼴 단위로 본다. 문자 대응이 틀린 글꼴은 화면과 다른 글자를 말하는데, 숫자가 없으면 숫자 모양으로는 드러나지 않는다.

글자 하나의 모양은 글꼴마다 달라 한 글자로는 정하지 않는다. 한 글꼴에서 모은 글자들이 기준 글꼴로 그린 '말하는 글자'보다 그 문서의 다른 글자를 닮았으면 대응이 틀린 글꼴이다.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import functools
import math

from app.witness import Tally
from app.witness.digits import _FACES, _dot

SIDE = 20                    # 견주는 그림의 한 변
LEAST = 12                   # 글꼴마다 이만큼의 다른 글자가 있어야 판정한다
MOST = 24
PAGES = 3                    # 한 글꼴의 글자를 모으려고 크게 다시 그리는 쪽 수
WRONG = 0.1                  # 말하는 글자를 가장 닮은 글자의 비율. 공개 문서의 한글 글꼴은 가장 낮은 것이 0.33, 대응을 어긋나게 하면 가장 높은 것이 0.06이다
RIGHT = 0.3
CLEAR = 0.8                  # 틀렸다고 하려면 다른 글자를 이만큼은 닮아야 한다
_HANGUL_FONTS = ("C:/Windows/Fonts/malgun.ttf", "C:/Windows/Fonts/batang.ttc", "/System/Library/Fonts/AppleSDGothicNeo.ttc", "/System/Library/Fonts/Supplemental/AppleMyungjo.ttf",
                 "/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "/usr/share/fonts/truetype/nanum/NanumMyeongjo.ttf", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")


def script(char: str) -> str:
    return "한글" if "가" <= char <= "힣" else "영문" if char.isascii() and char.isalpha() else ""


def _feature(image) -> tuple[float, ...] | None:
    """글자 하나의 그림 → 크기와 밝기에 매이지 않는 값. 가로세로 비는 남긴다."""
    from PIL import Image
    ground = image.getpixel((0, 0))
    ink = image.point([min(255, abs(value - ground)) for value in range(256)])
    strongest = ink.getextrema()[1]
    if strongest < 60:
        return None
    box = ink.point([255 if value > strongest * 0.4 else 0 for value in range(256)]).getbbox()
    if box is None or max(box[2] - box[0], box[3] - box[1]) < 10:
        return None
    ink = ink.crop(box)
    ratio = SIDE / max(ink.size)
    size = max(2, round(ink.width * ratio)), max(2, round(ink.height * ratio))
    shown = Image.new("L", (SIDE, SIDE), 0)
    shown.paste(ink.resize(size, Image.Resampling.BOX), ((SIDE - size[0]) // 2, (SIDE - size[1]) // 2))
    values = [float(value) for value in shown.tobytes()]
    middle = sum(values) / len(values)
    values = [value - middle for value in values]
    norm = math.sqrt(_dot(values, values))
    return tuple(value / norm for value in values) if norm else None


@functools.lru_cache(maxsize=1)
def _hangul_fonts() -> tuple:
    from pathlib import Path
    from PIL import ImageFont
    out = []
    for name in _HANGUL_FONTS:
        try:
            if Path(name).is_file():
                out.append(ImageFont.truetype(name, 40))
        except (OSError, ImportError):          # 읽을 수 없는 글꼴이나 글꼴 기능이 없는 Pillow
            continue
    return tuple(out)


@functools.lru_cache(maxsize=4096)
def _models(char: str) -> tuple[tuple[float, ...], ...]:
    """기준 글꼴로 그린 그 글자: 한글은 이 PC의 글꼴, 영문은 PDF에 늘 있는 기본 글꼴."""
    if script(char) == "영문":
        return _latin().get(char, ())
    from PIL import Image, ImageDraw
    out = []
    for font in _hangul_fonts():
        image = Image.new("L", (72, 72), 255)
        ImageDraw.Draw(image).text((12, 8), char, font=font, fill=0)
        if (found := _feature(image)) is not None:
            out.append(found)
    return tuple(out)


@functools.lru_cache(maxsize=1)
def _latin() -> dict[str, tuple]:
    from app.witness.digits import drawn_faces
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    out: dict[str, list] = defaultdict(list)
    for char, image in drawn_faces(letters):
        if (found := _feature(image)) is not None:
            out[char].append(found)
    return {char: tuple(found) for char, found in out.items()}


@dataclass
class _Font:
    total: int = 0
    pages: int = 0
    shapes: dict[str, tuple[float, ...]] = field(default_factory=dict)
    unit: object = None
    box: list[float] | None = None
    words: list[str] = field(default_factory=list)


class LetterShapes:
    def __init__(self):
        self.fonts: dict[tuple[str, str], _Font] = defaultdict(_Font)
        self.aside = 0

    def collect(self, sheet, close, unit) -> None:
        """close: 크게 그린 그림을 주는 것."""
        from app.witness.pdf_sight import share_of
        wanted: dict[tuple[str, str], dict[str, object]] = defaultdict(dict)
        count: Counter = Counter()
        for mark in sheet.marks:
            kind = script(mark.text) if mark.inked else ""
            if not kind:
                continue
            font = mark.named
            if sheet.sideways or not font:
                self.aside += 1
                continue
            group = font, kind
            count[group] += 1
            entry = self.fonts[group]
            if len(entry.shapes) + len(wanted[group]) < MOST and mark.text not in entry.shapes and mark.text not in wanted[group] and (mark.box[3] - mark.box[1]) * close.zoom >= 12:
                wanted[group][mark.text] = mark
        for group, total in count.items():
            entry = self.fonts[group]
            entry.total += total
            if not wanted[group] or not close.ready and (len(entry.shapes) >= LEAST or entry.pages >= PAGES):
                continue
            entry.pages += 1
            for char, mark in wanted[group].items():
                if (found := _feature(close.crop(mark.box))) is not None:
                    entry.shapes[char] = found
                    if entry.box is None:
                        entry.unit, entry.box = unit, share_of(mark.box, sheet)
            entry.words = entry.words or ["".join(list(wanted[group])[:12])]

    def findings(self, tally: Tally) -> list[dict]:
        from app.verify_rules import finding
        out = []
        if self.aside:
            tally.skip("옆으로 썼거나 이름 없는 글꼴", self.aside)
        for (font, kind), entry in sorted(self.fonts.items()):
            if kind == "한글" and not _hangul_fonts():
                tally.skip("이 PC에 견줄 한글 글꼴이 없음", entry.total)
                continue
            if len(entry.shapes) < LEAST:
                tally.skip("글자 종류가 적은 글꼴", entry.total)
                continue
            rate, clear = _agreement(entry.shapes)
            if rate <= WRONG and clear >= CLEAR:
                tally.conflict += entry.total
                spot = finding(entry.unit, "high", "glyph_shape", f"글꼴 '{font}'의 {kind} {len(entry.shapes)}자를 화면의 모양과 견주니 글자 층이 말하는 글자와 맞는 것이 거의 없습니다"
                               f"('{entry.words[0]}'). 글꼴의 문자 대응이 틀린 PDF일 수 있으니 이 글꼴로 쓴 글을 원본 화면과 비교하세요.", ref=f"{entry.unit.label} 글자 모양", source=entry.words[0])
                spot["bbox"] = entry.box
                out.append(spot)
            elif rate >= RIGHT:
                tally.agreed += entry.total
            else:
                tally.skip("모양을 가리지 못한 글꼴", entry.total)
        return out


def _agreement(shapes: dict[str, tuple[float, ...]]) -> tuple[float, float]:
    """(말하는 글자를 가장 닮은 글자의 비율, 가장 닮은 글자와의 닮은 정도의 가운뎃값)."""
    right, best = 0, []
    for char, shape in shapes.items():
        like = {other: max((_dot(shape, model) for model in _models(other)), default=0.0) for other in shapes}
        top = max(like.values())
        best.append(top)
        right += all(like[char] >= value for other, value in like.items() if other.lower() != char.lower())
    return right / len(shapes), sorted(best)[len(best) // 2]
