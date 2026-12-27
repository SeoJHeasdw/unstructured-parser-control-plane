"""그려진 숫자의 모양이 글자 층이 말하는 숫자와 맞는지. 글꼴의 문자 대응(ToUnicode)이 틀리면 화면의 7이 글자로는 9로 읽히고,
글자 층만 읽는 파서와 대조는 모두 9라고 한다. 기본 글꼴로 그린 0~9와 견주어 다른 숫자를 또렷이 닮은 것만 알린다. 무엇이 맞는지 정하지 않는다."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import functools
import math
import operator

from app.witness import Tally

SIZE = (12, 18)
SAMPLES = 24                 # 글꼴과 숫자마다 보는 글자 수. 문서 앞에서부터 쪽을 바꿔 가며 고른다
PER_PAGE = 4
TALL = 16                    # 이보다 낮게 그려진 숫자는 모양으로 가리지 못한다(화소)
ALIKE = 0.86                 # 이만큼 닮아야 그 숫자로 본다
APART = 0.14                 # 글자 층의 숫자보다 이만큼 더 닮은 숫자가 있어야 어긋난 것으로 본다
_FACES = ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Times-Roman", "Times-Bold", "Times-Italic", "Courier-Bold")
_dot = getattr(math, "sumprod", None) or (lambda a, b: sum(map(operator.mul, a, b)))


def _feature(image) -> tuple[float, ...] | None:
    """숫자 하나의 그림 → 크기와 밝기에 매이지 않는 값. 아무것도 없으면 None."""
    from PIL import Image
    ground = image.getpixel((0, 0))
    ink = image.point([min(255, abs(value - ground)) for value in range(256)])
    strongest = ink.getextrema()[1]
    if strongest < 60:
        return None
    box = ink.point([255 if value > strongest * 0.4 else 0 for value in range(256)]).getbbox()
    if box is None or box[3] - box[1] < TALL * 0.8:
        return None
    ink = ink.crop(box)
    slim = min(1.0, ink.width / ink.height / 0.45)          # '1'처럼 좁은 글자는 늘리지 않고 가운데에 둔다
    width = max(2, round(SIZE[0] * slim))
    shown = Image.new("L", SIZE, 0)
    shown.paste(ink.resize((width, SIZE[1]), Image.Resampling.BOX), ((SIZE[0] - width) // 2, 0))
    values = [float(value) for value in shown.tobytes()]
    middle = sum(values) / len(values)
    values = [value - middle for value in values]
    norm = math.sqrt(_dot(values, values))
    return tuple(value / norm for value in values) if norm else None


@functools.lru_cache(maxsize=1)
def _models() -> dict[str, list[tuple[float, ...]]]:
    """PDF에 늘 있는 기본 글꼴로 그린 0~9."""
    import pypdfium2 as pdfium
    fonts = b" ".join(b"/F%d << /Type /Font /Subtype /Type1 /BaseFont /%s >>" % (n, name.encode()) for n, name in enumerate(_FACES))
    text = "\n".join(f"BT /F{n} 30 Tf {20 + 40 * digit} {40 + 50 * n} Td ({digit}) Tj ET" for n in range(len(_FACES)) for digit in range(10)).encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 440 420] /Resources << /Font << " + fonts + b" >> >> /Contents 4 0 R >>",
               b"<< /Length %d >>\nstream\n" % len(text) + text + b"\nendstream"]
    data, places = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        places.append(len(data))
        data += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % place for place in places)
    data += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, start)
    out: dict[str, list] = defaultdict(list)
    with pdfium.PdfDocument(bytes(data)) as pdf:
        page = pdf[0]
        bitmap = page.render(scale=2, grayscale=True)
        image = bitmap.to_pil().convert("L")
        bitmap.close()
        page.close()
    for n in range(len(_FACES)):
        for digit in range(10):
            left, base = (16 + 40 * digit) * 2, (420 - 40 - 50 * n) * 2
            if (found := _feature(image.crop((left, base - 60, left + 60, base + 8)))) is not None:
                out[str(digit)].append(found)
    return dict(out)


def _likeness(found: tuple[float, ...]) -> dict[str, float]:
    return {digit: max(_dot(found, model) for model in models) for digit, models in _models().items()}


@dataclass
class _Sample:
    unit: object
    word: str
    box: list[float]
    seen: str | None         # 또렷이 닮은 다른 숫자. 글자 층과 맞으면 빈 글, 가리지 못하면 None


class DigitShapes:
    def __init__(self):
        self.samples: dict[tuple[str, str], list[_Sample]] = defaultdict(list)
        self.total: Counter = Counter()

    def collect(self, textpage, sheet, unit) -> None:
        from app.pdf_glyphs import font_name
        from app.witness.pdf_sight import share_of
        names: dict[int, str] = {}
        here: Counter = Counter()
        import pypdfium2.raw as raw
        import ctypes
        for at, mark in enumerate(sheet.marks):
            if not (mark.text and "0" <= mark.text <= "9") or not mark.inked:
                continue
            holder = ctypes.cast(raw.FPDFText_GetTextObject(textpage.raw, mark.index), ctypes.c_void_p).value or 0
            if holder not in names:
                names[holder] = font_name(textpage.raw, mark.index)
            group = names[holder], mark.text
            self.total[group] += 1
            if sheet.sideways or here[group] >= PER_PAGE or len(self.samples[group]) >= SAMPLES or mark.box[3] - mark.box[1] < TALL:
                continue
            here[group] += 1
            box = (max(0, int(mark.box[0]) - 1), max(0, int(mark.box[1]) - 1), int(mark.box[2]) + 2, int(mark.box[3]) + 2)
            found = _feature(sheet.image.crop(box))
            word = "".join(other.text for other in sheet.marks[max(0, at - 12):at + 12] if abs(other.index - mark.index) < 12 and self._beside(other, mark, sheet.marks))
            seen = None
            if found is not None:
                like = _likeness(found)
                best = max(like, key=like.__getitem__)
                if like[mark.text] >= like[best] - 0.03 and like[mark.text] >= 0.7:
                    seen = ""
                elif like[best] >= ALIKE and like[best] - like[mark.text] >= APART:
                    seen = best
            self.samples[group].append(_Sample(unit, word or mark.text, share_of(mark.box, sheet), seen))

    @staticmethod
    def _beside(other, mark, marks) -> bool:
        """같은 낱말인지: 줄이 같고 사이에 빈 글자 번호가 없다."""
        if abs(other.box[3] - mark.box[3]) > 0.8 * (mark.box[3] - mark.box[1]):
            return False
        low, high = sorted((other.index, mark.index))
        return high - low < sum(1 for item in marks if low <= item.index <= high)

    def findings(self, view, tally: Tally) -> list[dict]:
        from app.verify_rules import finding
        fonts: dict[str, Counter] = defaultdict(Counter)
        for (font, _), samples in self.samples.items():
            fonts[font].update("" if s.seen == "" else "other" if s.seen else "none" for s in samples)
        out = []
        for group, samples in sorted(self.samples.items()):
            font, digit = group
            total, tellable = self.total[group], fonts[font]
            against = Counter(s.seen for s in samples if s.seen)
            seen, count = against.most_common(1)[0] if against else ("", 0)
            clear = sum(1 for s in samples if s.seen is not None)
            # 숫자를 알아볼 수 있는 글꼴이어야 하고, 한두 자의 우연이 아니라 같은 숫자로 거듭 보여야 한다.
            if count and tellable[""] >= tellable["other"] and (count >= 3 or count == clear):
                bad = round(total * count / max(1, len(samples)))
                tally.conflict += bad
                tally.agreed += total - bad
                pages = list(dict.fromkeys(s.unit.key for s in samples if s.seen == seen))
                for key in pages[:20]:
                    sample = next(s for s in samples if s.seen == seen and s.unit.key == key)
                    line = next((n for n in view.regions.get(key, []) if sample.word in view.plain[n]), None) if view.located else None
                    entry = finding(sample.unit, "high", "digit_shape",
                                    f"글자 층은 '{digit}'이라고 하는데 화면에 그려진 모양은 '{seen}'에 가깝습니다('{sample.word}'). 글꼴의 문자 대응이 틀린 PDF일 수 있으니 "
                                    "이 문서의 숫자를 원본 화면과 비교하세요.", ref=f"{sample.unit.label} 숫자 모양", line=line, source=sample.word, source_hit=digit,
                                    result=view.text_at(line) if line else "", result_hit=digit if line else "")
                    entry["bbox"] = sample.box
                    out.append(entry)
            elif clear and sum(1 for s in samples if s.seen == "") >= 0.5 * len(samples):
                tally.agreed += total
            else:
                tally.skip("모양을 가리지 못함", total)
        for group, total in self.total.items():
            if group not in self.samples:
                tally.skip("너무 작거나 옆으로 쓴 숫자", total)
        return out
