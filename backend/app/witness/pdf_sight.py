"""PDF 쪽을 그린 그림으로 결과를 확인한다. 글자의 자리(글자 상자)와 화소만 쓰고, 표·줄을 나누는 파서 함수(pdf_page·pdf_aligned)는 부르지 않는다.

- 표: 그림에서 괘선 격자를 찾아 칸마다 든 글자를 모으고, 결과의 표 행과 견준다. 병합 칸은 선이 없는 이웃 칸을 이어 안다.
- 자국: 글자 자리에 아무것도 그려져 있지 않은 낱말이 결과에 있는지, 그려져 있는 낱말이 결과에 없는지, 결과의 수가 화면에 있는지 본다.
- 자리: 선이 없거나 선과 다르게 나눈 표는 칸의 글이 그려진 자리로 본다(pdf_place). 줄을 맞춘 표를 글줄로 적은 곳도 찾는다(pdf_flat).
- 순서: 바로 아랫줄로 이어지는 두 줄이 결과에서도 그 차례인지, 사이에 옆 단의 글이 끼었는지, 단이나 문단 전체의 앞뒤가 바뀌었는지 본다(pdf_order).
- 숫자·글자 모양: 글자 층이 '9'라고 하는 자리의 그림이 다른 숫자를 닮았는지, 한 글꼴의 한글·영문이 통째로 다른 글자를 닮았는지 본다(글꼴의 문자 대응이 틀린 PDF).
- 스캔 쪽은 글줄의 양, 숫자의 모양, 선으로 나뉜 표의 빈칸 자리를 본다.
글자가 무엇인지는 표·자국·순서에서 PDF 글자 층을 따른다. 모양과 스캔 쪽은 글자 층에 기대지 않는다.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import cached_property
import re
import unicodedata

from app.witness import Report, Tally
from app.witness.digits import DigitShapes
from app.witness.letters import LetterShapes
from app.witness.rows import APART, CONFLICTS, Row, judge_rows, key, line_key, resettle, result_rows, scrambled, tables, wrong_cells

SCALE = 4.0                  # 10pt 숫자가 28화소쯤 된다. 숫자의 모양과, 낮은 배율에서 비어 보인 자리를 볼 때만 쓴다
GLANCE = 2.0                 # 자국과 괘선을 보는 배율
MAX_PIXELS = 14_000_000      # 큰 도면은 배율을 낮춘다
MAX_PAGES = 400              # 쪽을 그리는 시간의 상한. 넘은 쪽은 '확인 못 함'으로 센다
FLAT = 12                    # 자리 안의 밝기 차이가 이 이하면 아무것도 그려지지 않은 것이다
_HANGUL = "\u1100"           # 여기부터의 글자(한글·한자·가나)는 기본 글꼴에 없다


@dataclass
class Word:
    text: str
    box: tuple[float, float, float, float]      # 그림 화소(왼쪽, 위, 오른쪽, 아래)
    inked: int                                  # 자국이 있는 글자 수
    size: int
    fonts: set[int]
    first: int = 0                              # 첫 글자와 끝 글자의 번호
    last: int = 0


@dataclass(slots=True)
class Mark:
    """글자 하나: 글, 그림에서의 상자, 자국이 있는지, 글꼴."""
    text: str
    box: tuple[float, float, float, float]
    inked: bool
    index: int
    font: int | None = None                     # 파일에 심지 않은 글꼴이면 그 번호. 이 PC에 글꼴이 없으면 글자가 그려지지 않는다
    named: str = ""                             # 글꼴 이름


@dataclass
class Sheet:
    """쪽 하나를 본 것."""
    image: object
    marks: list[Mark]
    scale: float
    sideways: bool = False
    blended: list[tuple[int, set[int], str]] = field(default_factory=list)      # 겹쳐 쓴 자리에서 뺀 낱말 수, 그 자리를 설명하는 결과 줄, 글자

    @cached_property
    def words(self) -> list[Word]:
        return _words(self.marks)

    @cached_property
    def inked_words(self) -> list[Word]:
        return self.words if all(mark.inked for mark in self.marks) else _words([mark for mark in self.marks if mark.inked])


def inspect(path, source, view, evidence: dict) -> Report:
    import pypdfium2 as pdfium
    from app.pdf_layers import PDFIUM
    from app.witness.pdf_flat import check_flat
    from app.witness.pdf_order import check_order
    from app.witness.pdf_place import Page
    from app.witness.scan_cells import check_cells
    from app.witness.scan_digits import ScanDigits
    from app.witness.scan_volume import check_volume
    policies = (evidence or {}).get("policies") or {}
    removed = (evidence or {}).get("removed") or {}
    read_pictures = {str(page) for page in (evidence or {}).get("picture_ocr") or {}}
    read_garbled = set((evidence or {}).get("garbled_read") or ())
    grid = Tally("table_grid", "표의 행·열", "rendered_pixels", "pdf_text_layer", "칸")
    place = Tally("table_place", "선으로 견주지 못한 표의 자리", "rendered_pixels", "pdf_text_layer", "칸")
    ink = Tally("drawn_text", "화면에 그려진 글자", "rendered_pixels", "pdf_text_layer", "낱말")
    values = Tally("result_values", "결과에 적힌 수", "rendered_pixels", "pdf_text_layer", "개")
    order = Tally("reading_order", "본문의 읽는 순서", "rendered_pixels", "pdf_text_layer", "줄")
    shape = Tally("digit_shape", "숫자의 모양", "rendered_pixels", "", "자")
    glyph = Tally("glyph_shape", "한글·영문의 모양", "rendered_pixels", "", "자")
    volume = Tally("scan_volume", "스캔 쪽의 글 분량", "rendered_pixels", "", "쪽")
    read = Tally("scan_digits", "스캔에서 모델이 읽은 수", "rendered_pixels", "", "개")
    occupied = Tally("scan_cells", "스캔 표의 빈칸 위치", "rendered_pixels", "", "칸")
    report = Report(tallies=[grid, place, ink, values, order, shape, glyph, volume, read, occupied])
    digits, letters, written = DigitShapes(), LetterShapes(), ScanDigits()
    units = {unit.page: unit for unit in source.units if unit.page}
    with PDFIUM:
        pdf = pdfium.PdfDocument(str(path))
    try:
        for number, unit in sorted(units.items()):
            lines = view.regions.get(unit.key) if view.located else None
            rows = result_rows(view, lines or [])
            cells = sum(len(row.cells) for row in rows)
            if unit.kind in ("scan", "hidden_text", "garbled"):
                if cells:
                    place.skip("글자 층으로 볼 수 없는 쪽", cells)
                if words := sum(len(line.text.split()) for line in unit.lines):
                    ink.skip("그림 위의 숨은 글자 층" if unit.kind == "hidden_text" else "글자 층이 깨진 쪽", words)
                if number > MAX_PAGES or unit.kind == "garbled" and number not in read_garbled:
                    why = f"{MAX_PAGES}쪽을 넘은 쪽" if number > MAX_PAGES else "모델로 읽지 않은 깨진 쪽"
                    volume.skip(why)
                    if rows:
                        occupied.skip(why, sum(len(row.columns) for row in rows))
                    continue
                with PDFIUM:
                    if number > len(pdf):
                        break
                    page = pdf[number - 1]
                    try:
                        glance = drawn(page, GLANCE)[0]
                        report.findings += check_volume(glance, unit, view, lines or [], volume)
                        written.collect(drawn(page, SCALE)[0], glance, unit, view, lines or [], read)
                    finally:
                        page.close()
                report.findings += check_cells(glance, unit, view, rows, occupied)
                continue
            if lines is None or number > MAX_PAGES:
                words = sum(len(line.text.split()) for line in unit.lines)
                if words:
                    ink.skip("결과의 쪽 위치 없음" if lines is None else f"{MAX_PAGES}쪽을 넘은 쪽", words)
                if cells:
                    place.skip(f"{MAX_PAGES}쪽을 넘은 쪽", cells)
                continue
            with PDFIUM:                # 쪽마다 놓아 준다. 다른 문서의 파싱과 원본 보기가 끝까지 기다리지 않는다
                if number > len(pdf):
                    break
                page = pdf[number - 1]
                textpage = page.get_textpage()
                try:
                    if not textpage.count_chars():
                        continue
                    sheet = _see(page, textpage, GLANCE)
                    if not all(mark.inked for mark in sheet.marks):        # 옅거나 가는 글자는 낮은 배율에서 비어 보일 수 있다
                        sheet = _see(page, textpage, SCALE)
                    gone = removed.get(str(number)) or removed.get(number) or {}
                    set_aside(sheet, view, lines, gone)
                    report.findings += check_ink(sheet, unit, view, lines, ink, policies, gone)
                    seen = Page(sheet)
                    if not sheet.sideways:
                        report.findings += check_order(seen, sheet, unit, view, lines, order)
                        report.findings += check_flat(seen, sheet, unit, view, lines, rows, place)
                    if str(number) not in read_pictures and not sheet.sideways:
                        report.findings += check_values(sheet, unit, view, lines, values)
                    close = Close(page, sheet)
                    digits.collect(sheet, close, unit)
                    letters.collect(sheet, close, unit)
                    found = grids(bare, letters_on(bare, sheet)) if (bare := _without_text(page)) is not None else []
                    report.findings += check_tables(found, bare, sheet, unit, view, lines, grid, place, seen)
                finally:
                    textpage.close()
                    page.close()
        report.findings += digits.findings(view, shape)
        report.findings += letters.findings(glyph)
        report.findings += written.findings(read)
        with PDFIUM:
            _on_page(pdf, report.findings)
    finally:
        with PDFIUM:
            pdf.close()
    return report


def _on_page(pdf, findings: list[dict]) -> None:
    """그림에서 잰 상자(쪽 그림에 대한 비율)를 의심점의 좌표로 바꾼다."""
    import ctypes
    import pypdfium2.raw as raw
    from app.pdf_glyphs import Chars, turned_box
    grid = 100_000
    pages: dict[int, list[dict]] = defaultdict(list)
    for entry in findings:
        if "bbox" in entry:
            pages[entry["page"]].append(entry)
    for number, entries in pages.items():
        page = pdf[number - 1]
        textpage = page.get_textpage()
        try:
            turn = Chars(textpage).turn
            for entry in entries:
                points = []
                for x, y in (entry["bbox"][:2], entry["bbox"][2:]):
                    left, top = ctypes.c_double(), ctypes.c_double()
                    raw.FPDF_DeviceToPage(page.raw, 0, 0, grid, grid, 0, round(x * grid), round(y * grid), ctypes.byref(left), ctypes.byref(top))
                    points += [left.value, top.value]
                entry["bbox"] = turned_box(turn, tuple(points))
        finally:
            textpage.close()
            page.close()


def _without_text(page):
    """글자를 투명하게 하고 다시 그린 쪽(배율 2까지). 글자의 획이 괘선으로 잡히지 않는다. 그 뒤로는 이 쪽을 글자 확인에 쓰지 않는다. 글자 말고 그린 것이 없으면 None."""
    import pypdfium2.raw as raw
    shapes = 0

    def hide(count, get, holder, depth: int) -> None:
        nonlocal shapes
        for at in range(count(holder)):
            item = get(holder, at)
            kind = raw.FPDFPageObj_GetType(item)
            if kind == raw.FPDF_PAGEOBJ_TEXT:
                raw.FPDFTextObj_SetTextRenderMode(item, raw.FPDF_TEXTRENDERMODE_INVISIBLE)
            elif kind == raw.FPDF_PAGEOBJ_FORM and depth < 8:
                hide(raw.FPDFFormObj_CountObjects, raw.FPDFFormObj_GetObject, item, depth + 1)
            else:
                shapes += 1

    hide(raw.FPDFPage_CountObjects, raw.FPDFPage_GetObject, page.raw, 0)
    if not shapes:
        return None
    width, height = page.get_size()
    bitmap = page.render(scale=min(GLANCE, (MAX_PIXELS / 4 / max(1.0, width * height)) ** 0.5), grayscale=True)
    try:
        return bitmap.to_pil().convert("L")
    finally:
        bitmap.close()


def drawn(page, scale: float):
    """쪽을 그린 회색 그림과 실제 배율."""
    width, height = page.get_size()
    scale = min(scale, (MAX_PIXELS / max(1.0, width * height)) ** 0.5)
    bitmap = page.render(scale=scale, grayscale=True)
    try:
        return bitmap.to_pil().convert("L"), scale
    finally:
        bitmap.close()


class Close:
    """크게 그린 쪽. 글자의 모양을 볼 때 처음 한 번만 그린다."""

    def __init__(self, page, sheet: Sheet):
        self.page, self.sheet = page, sheet
        width, height = page.get_size()
        self.zoom = min(SCALE, (MAX_PIXELS / max(1.0, width * height)) ** 0.5) / sheet.scale
        self.image = sheet.image if self.zoom <= 1.01 else None

    @property
    def ready(self) -> bool:
        return self.image is not None

    def crop(self, box):
        if self.image is None:
            self.image = drawn(self.page, SCALE)[0]
        left, top, right, bottom = (int(value * self.zoom) for value in box)
        return self.image.crop((max(0, left - 1), max(0, top - 1), right + 2, bottom + 2))


def letters_on(bare, sheet: Sheet) -> list[tuple[float, ...]]:
    """글자를 지운 그림의 화소로 옮긴 글자 상자."""
    ratio = bare.width / sheet.image.width
    return [tuple(value * ratio for value in mark.box) for mark in sheet.marks if mark.inked and not mark.text.isspace()]


def _see(page, textpage, scale: float) -> Sheet:
    import ctypes
    import pypdfium2.raw as raw
    from app.pdf_glyphs import font_name
    from app.pdf_layers import _handle
    from app.textnorm import pdf_font_key
    image, scale = drawn(page, scale)
    around = 1 if scale > GLANCE else 0             # 상자 밖의 이웃 글자가 들어오지 않을 만큼만 넓힌다
    reach = 100_000

    def device(x: float, y: float) -> tuple[float, float]:
        dx, dy = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(page.raw, 0, 0, reach, reach, 0, x, y, ctypes.byref(dx), ctypes.byref(dy))
        return dx.value / reach * image.width, dy.value / reach * image.height

    span = 1000.0
    (ox, oy), (ax, ay), (bx, by) = device(0, 0), device(span, 0), device(0, span)
    ax, ay, bx, by = (ax - ox) / span, (ay - oy) / span, (bx - ox) / span, (by - oy) / span
    marks, moves = [], Counter()
    named: dict[int, str] = {}          # 글자 객체 → 글꼴 이름
    signs: dict[int, bool] = {}         # 글자 객체 → 기호 글꼴인지. 기호 글꼴의 'm'은 글자가 아니라 ❍ 같은 모양이다
    loose: dict[int, int | None] = {}
    before = None
    handle, pixels, wide, tall = textpage.raw, image.im, image.width, image.height
    edges = [ctypes.c_double() for _ in range(4)]
    refs = [ctypes.byref(edge) for edge in edges]
    for index in range(textpage.count_chars()):
        code = raw.FPDFText_GetUnicode(handle, index)
        if code <= 32 or code in (0xA0, 0xFFFE, 0xFFFF, 0xAD) or 0xD800 <= code <= 0xDFFF:
            before = None
            continue
        if not raw.FPDFText_GetCharBox(handle, index, *refs):
            continue
        left, right, bottom, top = (edge.value for edge in edges)
        if right <= left or top <= bottom:
            continue
        x, across = ox + ax * left + bx * bottom, ox + ax * right + bx * top
        y, down = oy + ay * left + by * bottom, oy + ay * right + by * top
        box = (x, y, across, down) if x <= across and y <= down else (min(x, across), min(y, down), max(x, across), max(y, down))
        if before is not None:
            across, down = abs(box[0] + box[2] - before[0] - before[2]), abs(box[1] + box[3] - before[1] - before[3])
            moves["down" if across < down else "back" if box[0] < before[0] else "across"] += 1
        before = box
        part = (max(0, int(box[0]) - around), max(0, int(box[1]) - around), min(wide, int(box[2]) + 1 + around), min(tall, int(box[3]) + 1 + around))
        inked = part[2] > part[0] and part[3] > part[1]     # 쪽의 보이는 범위 밖의 글자는 그려지지 않는다
        if inked:
            low, high = pixels.crop(part).getextrema()
            inked = high - low > FLAT
        item = raw.FPDFText_GetTextObject(handle, index)
        holder = _handle(item)
        if holder not in signs:
            font = raw.FPDFTextObj_GetFont(item) if holder else None
            loose[holder] = _handle(font) if font and raw.FPDFFont_GetIsEmbedded(font) == 0 else None
            named[holder] = font_name(handle, index)
            signs[holder] = pdf_font_key(named[holder]) is not None
        marks.append(Mark("" if signs[holder] else chr(code), box, inked, index, loose[holder], named[holder]))
    return Sheet(image, marks, scale, moves["down"] + moves["back"] > moves["across"])


# ---------------------------------------------------------------- 자국

def _words(marks: list[Mark]) -> list[Word]:
    """이어진 글자 번호와 자리로 만든 낱말."""
    words: list[list[Mark]] = []
    for mark in marks:
        last = words[-1][-1] if words else None
        height = mark.box[3] - mark.box[1]
        if last is not None and mark.index == last.index + 1 and abs(mark.box[3] - last.box[3]) < 0.8 * max(height, last.box[3] - last.box[1]) \
                and -height < mark.box[0] - last.box[2] < 0.5 * max(height, last.box[3] - last.box[1]):
            words[-1].append(mark)
        else:
            words.append([mark])
    out = []
    for word in words:
        lefts, tops, rights, bottoms = zip(*(mark.box for mark in word))
        out.append(Word("".join(mark.text for mark in word), (min(lefts), min(tops), max(rights), max(bottoms)), sum(mark.inked for mark in word), len(word),
                        {mark.font for mark in word if mark.font and mark.text >= _HANGUL}, word[0].index, word[-1].index))
    return out


def _blends(marks: list[Mark]) -> list[list[Mark]]:
    """거의 같은 자리에 겹쳐 쓴 줄의 글자들. PDFium은 그런 줄의 글자를 가로 자리대로 섞어 주어 낱말로 나눌 수 없다."""
    lines: list[list[Mark]] = []
    top = bottom = 0.0                  # 지금 줄의 높이. 마침표처럼 낮은 글자끼리는 서로 겹치지 않는다
    for mark in marks:
        last, slack = lines[-1][-1] if lines else None, 0.3 * (bottom - top)
        if last is not None and mark.index - last.index <= 3 and mark.box[3] > top - slack and mark.box[1] < bottom + slack and mark.box[0] >= last.box[0] - slack:
            lines[-1].append(mark)
            top, bottom = min(top, mark.box[1]), max(bottom, mark.box[3])
        else:
            lines.append([mark])
            _, top, _, bottom = mark.box
    out = []
    for line in lines:
        pairs = [at for at, (a, b) in enumerate(zip(line, line[1:])) if min(a.box[2], b.box[2]) - max(a.box[0], b.box[0]) > 0.5 * min(a.box[2] - a.box[0], b.box[2] - b.box[0])]
        if not pairs:
            continue
        first, last = pairs[0], pairs[-1] + 1
        height = max(mark.box[3] for mark in line) - min(mark.box[1] for mark in line)
        while first and line[first].box[0] - line[first - 1].box[2] < 0.5 * height:
            first -= 1
        while last + 1 < len(line) and line[last + 1].box[0] - line[last].box[2] < 0.5 * height:
            last += 1
        out.append(line[first:last + 1])
    return out


def set_aside(sheet: Sheet, view, lines: list[int], removed: dict) -> None:
    """겹쳐 쓴 자리의 글자가 결과의 한 줄과 뺀 글로 모두 설명되면 그 자리를 확인에서 뺀다. 자국이 어느 글의 것인지 알 수 없다. 설명되지 않는 글자가 남으면 두어 알린다."""
    gone = Counter(key(" ".join(removed.values()))) if removed else Counter()
    blends = _blends(sheet.marks)
    for marks in blends:                # 그림자로 두 번 그린 글은 화면에서 한 번 읽힌다
        if len(marks) >= 6 and all(a.text == b.text for a, b in zip(marks[::2], marks[1::2])):
            twins = {mark.index for mark in marks[1::2]}
            sheet.marks = [mark for mark in sheet.marks if mark.index not in twins]
            for at, mark in enumerate(marks[::2]):
                mark.index = marks[0].index + at
    if not gone:
        return
    texts = {n: Counter(line_key(view, n)) for n in lines}
    aside: set[int] = set()
    for marks in blends:
        name = key("".join(mark.text for mark in marks))
        left = Counter(name) - gone
        if name and (told := {n for n, text in texts.items() if text and not left - text}):
            sheet.blended.append((len(_words(marks)), told, name))
            aside.update(mark.index for mark in marks)
    if aside:
        sheet.marks = [mark for mark in sheet.marks if mark.index not in aside]


def check_ink(sheet: Sheet, unit, view, lines: list[int], tally: Tally, policies: dict, removed: dict) -> list[dict]:
    from app.verify_rules import finding
    if sheet.blended:
        tally.skip("다른 글과 겹친 자리", sum(count for count, _, _ in sheet.blended))
    words, spots = [], set()
    for word in sheet.words:
        name = key(word.text)
        spot = name, *(round(value / sheet.scale / 2) for value in word.box[:2])
        if name and spot not in spots:                      # 같은 자리에 겹쳐 그린 글은 화면에 한 번 보인다
            spots.add(spot)
            words.append((word, name))
    able = {mark.font for mark in sheet.marks if mark.font and mark.inked and mark.text >= _HANGUL}
    if lost := [word for word, _ in words if not word.inked and word.fonts - able]:
        tally.skip("이 PC에 없는 글꼴", len(lost))
        words = [(word, name) for word, name in words if word.inked or not word.fonts - able]
    if private := [word for word, _ in words if any("\ue000" <= char <= "\uf8ff" for char in word.text)]:
        tally.skip("글꼴이 따로 정한 글자", len(private))
        words = [(word, name) for word, name in words if word not in private]
    if sum(not word.inked for word, _ in words) > max(10, 0.3 * len(words)):    # 글꼴이 없거나 그리지 못한 쪽
        tally.skip("쪽의 글자를 그리지 못함", len(words))
        return []
    drawn, blank = Counter(name for word, name in words if word.inked == word.size), Counter(name for word, name in words if not word.inked)
    result = {n: line_key(view, n) for n in lines}
    whole, shown = "\n".join(result.values()), "\n".join("\n".join([name] * count) for name, count in drawn.items())
    out = []
    kept = any(policies.get(name) == "include" for name in ("pdf_unseen", "pdf_covered", "pdf_cropped"))
    for name, count in blank.items():
        extra = whole.count(name) - shown.count(name)
        if extra <= 0 or len(name) < 2:
            tally.agreed += count
            continue
        if kept:
            tally.excluded += count
            continue
        tally.conflict += count
        word = next(word for word, other in words if other == name and not word.inked)
        line = next((n for n, text in result.items() if name in text), None)
        entry = finding(unit, "high" if any(map(str.isdigit, name)) else "medium", "not_drawn",
                        f"결과의 '{word.text}'은(는) 원본 화면의 그 자리에 그려져 있지 않습니다(가렸거나 보이지 않게 저장한 글). 원본에서 확인하세요.",
                        ref=f"{unit.label} 화면", line=line, result=view.text_at(line) if line else "", result_hit=word.text)
        entry["bbox"] = share_of(word.box, sheet)
        out.append(entry)
    gone = key(" ".join(removed.values())) if removed else ""
    # 뺀 글과 같은 글이 쪽의 다른 곳에도 있으면, 겹친 자리의 자국은 세지 않고 다른 곳의 것이 결과에 있는지만 본다.
    clear = "\n".join(name for word, name in words if word.inked == word.size and not (name in gone and any(word is not over and over.inked and _over(over.box, word.box) for over, _ in words))) if gone else ""
    short: set[str] = set()             # 빠진 긴 낱말에 든 짧은 글은 다시 세지 않는다
    for name, count in sorted(drawn.items(), key=lambda item: -len(item[0])):
        numeric = any(map(str.isdigit, name))
        held = whole.count(name)
        if held >= shown.count(name) or name in short:
            tally.agreed += count
            continue
        if name in gone and held >= clear.count(name):
            tally.skip("다른 글과 겹친 자리", count)
            continue
        if name[0] == "-" and re.search(r"\d" + re.escape(name[1:]), whole):       # 10⁻⁵처럼 첨자로 쓴 부호
            tally.agreed += count
            continue
        if not numeric and name not in gone:
            if any(scrambled(name, text) for text in result.values()):
                tally.skip("글자의 차례가 다름", count)
                continue
        word = next((word for word, other in words if other == name and word.inked == word.size and not any(word is not over and over.inked and _over(over.box, word.box) for over, _ in words)), None)
        if word is None:
            tally.skip("다른 글과 겹친 자리", count)
            continue
        lost = min(count, shown.count(name) - held)
        tally.conflict += lost
        tally.agreed += count - lost
        short.update(other for other in drawn if len(other) < len(name) and other in name and shown.count(other) - whole.count(other) <= (shown.count(name) - held) * name.count(other))
        message = (f"보이지 않는 글자로 보고 뺀 '{word.text}'의 자리에 무엇인가 그려져 있습니다. 보이는 글이 빠졌는지 원본에서 확인하세요." if name in gone else
                   f"원본 화면에 그려진 '{word.text}'이(가) 결과의 이 쪽에 없습니다. 빠졌거나 다르게 적었는지 원본에서 확인하세요." if not held else
                   f"원본 화면에는 '{word.text}'이(가) {shown.count(name)}번 그려져 있는데 결과의 이 쪽에는 {held}번 있습니다.")
        entry = finding(unit, "high" if numeric else "medium", "drawn_missing", message, ref=f"{unit.label} 화면", source=word.text, source_hit=word.text)
        entry["bbox"] = share_of(word.box, sheet)
        out.append(entry)
    return out


_VALUE = re.compile(r"\d[\d.,]*\d")


def check_values(sheet: Sheet, unit, view, lines: list[int], tally: Tally) -> list[dict]:
    """결과에 적힌 두 자리 이상의 수가 화면 어딘가에 그려져 있는지. 그림을 OCR로 읽은 줄은 글자가 아니므로 뺀다."""
    from app.verify_rules import finding
    from app.verify_rules.normalize import PICTURE_LABEL, SUPPLEMENT_OCR
    from app.pdf_forms import FORM_LABEL
    from app.witness.pdf_place import bare
    words = sheet.words
    ink = "".join(key(word.text) for word in words)
    drawn = bare(ink)
    split, glued = _digit_groups(words)
    minus, plain = _signs(words)
    body = Counter()
    out = []

    def wrong(n: int, message: str, hit: str) -> None:
        tally.conflict += 1
        out.append(finding(unit, "high", "not_drawn", message + " 원본에서 확인하세요.", ref=f"{unit.label} 화면", line=n, result=view.text_at(n), result_hit=hit))

    for n in lines:
        raw = view.raw[n - 1]
        if raw.strip() == FORM_LABEL:                     # 여기부터는 입력 칸에 저장된 값이다. 쪽의 글자가 아니다
            break
        if PICTURE_LABEL in raw or SUPPLEMENT_OCR in raw:
            continue
        text = unicodedata.normalize("NFKC", view.plain[n])
        for value in _VALUE.findall(text):
            if bare(value) not in drawn and any(n in told and not Counter(bare(value)) - Counter(name) for _, told, name in sheet.blended):
                tally.skip("다른 글과 겹친 자리")
            elif bare(value) not in drawn:
                wrong(n, f"결과의 수 '{value}'이(가) 원본 화면의 이 쪽 어디에도 그려져 있지 않습니다. 다르게 읽었는지", value)
            elif value in glued and value not in split:
                wrong(n, f"결과의 수 '{value}'은(는) 원본 화면에서 '{glued[value]}'(으)로 떨어져 있습니다. 두 수를 붙였는지", value)
            else:
                tally.agreed += 1
        for sign, value in _SIGNED.findall(text):
            if not sign and value in minus and value not in plain:
                wrong(n, f"원본 화면의 이 쪽에는 '-{value}'만 그려져 있는데 결과에는 부호 없이 '{value}'(으)로 적었습니다.", value)
            elif sign and value in plain and value not in minus:
                wrong(n, f"원본 화면의 이 쪽에는 부호 없는 '{value}'만 그려져 있는데 결과에는 '-{value}'(으)로 적었습니다.", value)
        for apart in APART.findall(text):
            whole = "".join(apart.split())
            if whole in split and not all(part in split for part in apart.split()):
                wrong(n, f"원본 화면에는 '{whole}'이(가) 한 수로 그려져 있는데 결과에는 '{apart}'(으)로 나뉘어 있습니다.", apart)
        if not raw.lstrip().startswith("|") and len(name := key(text)) >= 8:
            body[name] += 1
            if body[name] > 1 and 0 < ink.count(name) < body[name]:
                wrong(n, f"원본 화면에 {ink.count(name)}번 그려진 줄이 결과에는 {body[name]}번 있습니다.", view.text_at(n)[:60])
    return out


_SIGNED = re.compile(r"(?:(?<=^)|(?<=[\s|(]))(?<![-\u2212\u2013] )([-\u2212\u2013]?)(\d[\d.,]*\d|\d)(?=$|[\s|)%])")      # 앞뒤가 떨어진 수. '- 14'처럼 띄운 것은 목록 기호일 수 있다
_MINUS = re.compile(r"\(?[-\u2212\u2013](\d[\d.,]*\d|\d)[)%]?")
_NUMBER = re.compile(r"\(?(\d[\d.,]*\d|\d)[)%]?")


def _signs(words: list[Word]) -> tuple[set[str], set[str]]:
    """(음수로만 읽히는 낱말의 수, 부호 없이 그린 수). 바로 앞에 다른 글이나 그림 글자가 붙어 있으면 부호일 수 있어 어느 쪽에도 넣지 않고 둘 다에 넣는다."""
    minus: set[str] = set()
    plain: set[str] = set()
    before = None
    for word in words:
        text = unicodedata.normalize("NFKC", word.text)
        if found := _MINUS.fullmatch(text):
            minus.add(found[1])
        else:
            plain.update(re.findall(r"\d[\d.,]*\d|\d", text))
            near = before is not None and abs(before.box[3] - word.box[3]) < word.box[3] - word.box[1] and -1 < word.box[0] - before.box[2] < 0.8 * (word.box[3] - word.box[1])
            if not _NUMBER.fullmatch(text) or near and not before.text[-1:].isalnum():
                minus.update(re.findall(r"\d[\d.,]*\d|\d", text))
        before = word
    return minus, plain


def _digit_groups(words: list[Word]) -> tuple[set[str], dict[str, str]]:
    """(한 낱말 안에 이어 그린 숫자 묶음, 띄어 그린 이웃한 두 묶음을 붙인 글 → 떨어진 글). '1 019'처럼 천 단위를 띄운 것은 붙여도 같은 수다."""
    whole: set[str] = set()
    glued: dict[str, str] = {}
    last, before = "", None
    for word in words:
        text = unicodedata.normalize("NFKC", word.text)
        whole.update(re.findall(r"[0-9]+", text))
        whole.update(_VALUE.findall(text))
        first, end = re.match(r"[0-9][0-9.,]*(?<![.,])", text), re.search(r"[0-9][0-9.,]*$", text)
        if last and first and not (len(first[0]) == 3 and first[0].isdigit() and last.isdigit()) and word.first > before.last + 1:           # 사이에 빈칸 글자가 있다. 자간을 넓힌 한 수에는 없다
            height = min(word.box[3] - word.box[1], before.box[3] - before.box[1])
            if abs(word.box[3] - before.box[3]) < 0.15 * height and word.box[0] - before.box[2] > (0.2 if "." in last and "." in first[0] else 0.8) * height:      # 폭이 좁은 '1'은 한 수 안에서도 떨어져 보인다. 첨자는 높이가 다르다. 소수점이 둘이면 한 수일 수 없다
                glued[last + first[0]] = f"{last} {first[0]}"
        last, before = end[0] if end else "", word
    return whole, glued


def _over(a, b) -> bool:
    return min(a[2], b[2]) - max(a[0], b[0]) > 0.2 * (b[2] - b[0]) and min(a[3], b[3]) - max(a[1], b[1]) > 0.2 * (b[3] - b[1])


def share_of(box, sheet: Sheet) -> list[float]:
    """그림 화소의 상자를 쪽 그림에 대한 비율로."""
    width, height = sheet.image.size
    return [box[0] / width, box[1] / height, box[2] / width, box[3] / height]


# ---------------------------------------------------------------- 괘선 격자

@dataclass
class Grid:
    xs: list[float]
    ys: list[float]
    cells: list[list[int]] = field(default_factory=list)        # 줄·칸 → 이어진 칸(병합)의 번호


_RUN = 10                    # 이 화소만큼 이어 어두운 조각으로 선을 찾는다(배율 2에서 5pt)
_FAINT = 8                   # 옅은 회색 선과 배경은 양옆의 종이보다 이만큼만 어둡다(0~255)


def _marked(image):
    """가로선이 지나는 화소(255)와 나머지(0): 어두운 화소, 위아래보다 어두운 옅은 선, 옅게 칠한 배경의 가장자리."""
    from PIL import Image, ImageChops
    width, height = image.size

    def moved(by: int):
        out = Image.new("L", (width, height), 255)
        out.paste(image, (0, by))
        return out

    ridge = ImageChops.subtract(ImageChops.darker(moved(5), moved(-5)), image)
    step = ImageChops.difference(moved(1), image)
    faint = ImageChops.lighter(ridge, step).point([255 if value >= _FAINT else 0 for value in range(256)])
    return ImageChops.lighter(faint, image.point([255 if value < 205 else 0 for value in range(256)]))


def _runs(image, least: int) -> list[tuple[int, int, int]]:
    """가로로 이어진 선분 (y, 왼쪽, 오른쪽). 세로선은 그림을 돌려 부른다."""
    from PIL import Image
    width, height = image.size
    count = width // _RUN
    if not count:
        return []
    small = _marked(image).crop((0, 0, count * _RUN, height)).resize((count, height), Image.Resampling.BOX)
    data = small.tobytes()
    need = max(2, least // _RUN)
    out = []
    for match in re.finditer(b"[\xf0-\xff]{%d,}" % need, data):
        start, stop = match.span()
        while start < stop:                         # 그림의 오른쪽 끝에서 다음 화소 줄로 이어진 조각은 줄마다 나눈다
            y, end = start // count, min(stop, (start // count + 1) * count)
            if end - start >= need:
                out.append((y, (start - y * count) * _RUN, (end - y * count) * _RUN))
            start = end
    return out


def _segments(runs: list[tuple[int, int, int]]) -> list[tuple[float, int, int]]:
    """붙어 있는 화소 줄을 한 선분 (자리, 시작, 끝)으로. 네 화소보다 두꺼운 것은 색을 칠한 칸이라 선이 아니다."""
    open_: list[list] = []
    done = []
    for y, start, end in runs:
        for item in open_:
            if item[1] in (y, y - 1) and start < item[3] and end > item[2]:
                item[1], item[2], item[3] = y, min(item[2], start), max(item[3], end)
                break
        else:
            open_.append([y, y, start, end])
        if len(open_) > 60:
            done += [item for item in open_ if item[1] < y - 1]
            open_ = [item for item in open_ if item[1] >= y - 1]
    return [((first + last) / 2, start, end) for first, last, start, end in done + open_ if last - first < 5]


def _levels(values: list[float], gap: float = 4.0) -> list[float]:
    out: list[list[float]] = []
    for value in sorted(values):
        if out and value - out[-1][-1] <= gap:
            out[-1].append(value)
        else:
            out.append([value])
    return [sum(group) / len(group) for group in out]


def _under_text(line: tuple[float, int, int], down: list, boxes: list) -> bool:
    """글의 양 끝에 맞춰 바로 아래에 그은 밑줄인지. boxes: 같은 그림에서의 글자 상자. 두 끝이 모두 세로선에 닿으면 표의 선이다."""
    y, start, end = line
    if all(any(abs(x - edge) <= 3 and top - _RUN <= y <= bottom + _RUN for x, top, bottom in down) for edge in (start, end)):
        return False
    above = [box for box in boxes if start - _RUN <= (box[0] + box[2]) / 2 <= end + _RUN and box[1] < y and -0.2 * (box[3] - box[1]) <= y - box[3] + 0.2 * (box[3] - box[1]) <= 0.4 * (box[3] - box[1])]
    if len(above) < 2:
        return False
    slack = _RUN + 0.3 * (above[0][3] - above[0][1])
    return abs(min(box[0] for box in above) - start) <= slack and abs(max(box[2] for box in above) - end) <= slack


def grids(image, boxes: list | None = None) -> list[Grid]:
    """그림에서 찾은 괘선 격자(배율 2로 줄인 그림의 화소). boxes: 같은 그림에서의 글자 상자. 글자의 밑줄을 뺄 때 쓴다."""
    from PIL import Image
    across = _segments(_runs(image, 30))
    down = _segments(_runs(image.transpose(Image.Transpose.TRANSPOSE), 16))
    if boxes and across and down:
        across = [line for line in across if not _under_text(line, down, boxes)]
    slack = _RUN + 3
    # 표의 세로선은 두 끝이 가로선에 닿는다. 닿지 않는 것은 큰 글자의 획이다.
    down = [(x, top, bottom) for x, top, bottom in down
            if all(any(abs(y - end) <= slack and left - slack <= x <= right + slack for y, left, right in across) for end in (top, bottom))]
    parent = list(range(len(across) + len(down)))

    def root(at: int) -> int:
        while parent[at] != at:
            parent[at] = parent[parent[at]]
            at = parent[at]
        return at

    for i, (y, left, right) in enumerate(across):
        for j, (x, top, bottom) in enumerate(down):
            if left - slack <= x <= right + slack and top - slack <= y <= bottom + slack:
                parent[root(i)] = root(len(across) + j)
    groups: dict[int, tuple[list, list]] = defaultdict(lambda: ([], []))
    for i, line in enumerate(across):
        groups[root(i)][0].append(line)
    for j, line in enumerate(down):
        groups[root(len(across) + j)][1].append(line)
    out = []
    for rows, columns in groups.values():
        ys = _levels([y for y, _, _ in rows])
        xs = _open_sides(ys, rows, _levels([x for x, _, _ in columns]))
        if len(ys) < 3 or len(xs) < 3 or len(ys) * len(xs) > 40_000:
            continue
        out.append(_joined(Grid(xs, ys), rows, columns, slack))
    return sorted(out, key=lambda grid: (grid.ys[0], grid.xs[0]))


def _open_sides(ys: list[float], rows: list, xs: list[float]) -> list[float]:
    """양옆 세로선을 긋지 않은 표: 가로선들이 바깥 세로선보다 멀리, 같은 자리까지 뻗어 있으면 그 끝을 표의 옆으로 본다."""
    if not xs or len(ys) < 3:
        return xs
    ends = [([left for at, left, _ in rows if abs(at - y) <= 4], [right for at, _, right in rows if abs(at - y) <= 4]) for y in ys]
    for side, pick, sign in ((0, min, 1), (1, max, -1)):
        reach = [pick(end[side]) for end in ends if end[side]]
        far = pick(reach)
        edge = xs[0] if side == 0 else xs[-1]
        even = [abs(value - far) <= 12 for value in reach]
        if (edge - far) * sign > 24 and (sum(even) >= max(3, 0.6 * len(reach)) or len(reach) == len(ys) and even[0] and even[-1]):      # 옆 열을 세로로 병합하면 사이의 선은 그 열까지 오지 않는다
            xs = [far, *xs] if side == 0 else [*xs, far]
    return xs


def _joined(grid: Grid, rows: list, columns: list, slack: int) -> Grid:
    """선이 없는 이웃 칸을 한 칸으로 잇는다."""
    wide, high = len(grid.xs) - 1, len(grid.ys) - 1
    parent = list(range(wide * high))

    def root(at: int) -> int:
        while parent[at] != at:
            at = parent[at]
        return at

    def drawn(lines, place: float, start: float, end: float) -> bool:
        covered = sum(max(0, min(end, stop) - max(start, begin)) for at, begin, stop in lines if abs(at - place) <= 4)
        return covered >= 0.8 * (end - start) or covered >= max(0.5 * (end - start), end - start - 2 * slack)

    for r in range(high):
        for c in range(wide):
            if c + 1 < wide and not drawn(columns, grid.xs[c + 1], grid.ys[r], grid.ys[r + 1]):
                parent[root(r * wide + c + 1)] = root(r * wide + c)
            if r + 1 < high and not drawn(rows, grid.ys[r + 1], grid.xs[c], grid.xs[c + 1]):
                parent[root((r + 1) * wide + c)] = root(r * wide + c)
    grid.cells = [[root(r * wide + c) for c in range(wide)] for r in range(high)]
    return grid


def _cell_texts(grid: Grid, marks: list[Mark], ratio: float) -> dict[int, str]:
    from bisect import bisect_right
    held: dict[int, list[str]] = defaultdict(list)
    for mark in marks:
        x, y = (mark.box[0] + mark.box[2]) / 2 * ratio, (mark.box[1] + mark.box[3]) / 2 * ratio
        c, r = bisect_right(grid.xs, x) - 1, bisect_right(grid.ys, y) - 1
        if 0 <= c < len(grid.xs) - 1 and 0 <= r < len(grid.ys) - 1:
            held[grid.cells[r][c]].append(mark.text)
    return {cell: name for cell, chars in held.items() if (name := key("".join(chars)))}


def _grid_rows(grid: Grid, texts: dict[int, str]) -> list[Row]:
    held: dict[int, set[int]] = defaultdict(set)
    for r, line in enumerate(grid.cells):
        for cell in line:
            held[cell].add(r)
    rows = []
    for r, line in enumerate(grid.cells):
        order = list(dict.fromkeys(line))
        rows.append(Row([texts[cell] for cell in order if cell in texts and len(held[cell]) == 1],
                        [texts[cell] for cell in order if cell in texts and len(held[cell]) > 1], grid.ys[r], grid.ys[r + 1],
                        [(line.index(cell), texts[cell]) for cell in order if cell in texts], starts=[line.index(cell) for cell in order]))
    return rows


def check_tables(found: list[Grid], half, sheet: Sheet, unit, view, lines: list[int], tally: Tally, place: Tally, page) -> list[dict]:
    """선으로 나눈 칸과 결과의 표를 견주고, 선으로 견주지 못한 결과의 칸은 글이 그려진 자리로 본다."""
    from app.verify_rules import finding
    from app.witness.pdf_place import confirms, place_rows, report_rows
    result = result_rows(view, lines)
    if not found and not result:
        return []
    ratio = half.width / sheet.image.width if half is not None else 1.0
    placed = {} if sheet.sideways or not result else place_rows(page, view, result, [tuple(value / ratio for value in (grid.xs[0], grid.ys[0], grid.xs[-1], grid.ys[-1])) for grid in found])
    done: set[int] = set()                      # 선으로 견준 결과 줄
    told: set[int] = set()                      # 그 가운데 어긋났다고 이미 알린 줄
    out: list[dict] = []
    used: set[int] = set()
    shown_tables = tables(view.raw, result)
    for grid in found:
        every = _grid_rows(grid, _cell_texts(grid, [mark for mark in sheet.marks if mark.inked], ratio))
        rows = [row for row in every if row.cells]
        count = sum(len(row.cells) for row in rows)
        if len(rows) < 2 or max((len(row.cells) + len(row.spans) for row in rows), default=0) < 2:
            continue
        if sheet.sideways:
            tally.skip("옆으로 쓴 글", count)
            continue
        if not result:
            tally.skip("결과에 표 없음", count)
            continue
        judged = judge_rows(rows, result, used)
        for slip in resettle(every, judged, shown_tables):
            tally.conflict += 1
            told.add(slip.line)
            row = [row for row in every if row.slots][slip.row]
            entry = finding(unit, "high" if any(map(str.isdigit, "".join(slip.shown))) else "medium", "grid_conflict", CONFLICTS[slip.verdict].format(hit=slip.hit) + " 화면에 그려진 선으로 칸을 다시 나눠 견준 것입니다.",
                            ref=f"{unit.label} 표", line=slip.line, source=" | ".join(slip.shown)[:300], source_hit=next(filter(None, slip.shown))[:60], result=view.text_at(slip.line))
            entry["bbox"] = share_of([value / ratio for value in (grid.xs[0], row.top, grid.xs[-1], row.bottom)], sheet)
            out.append(entry)
        for row, verdict, at, hit in judged:
            if verdict == "same":
                tally.agreed += len(row.cells)
                done.add(at)
            elif verdict == "unsure":
                if held := confirms(placed, row.cells, *(value / ratio for value in (grid.xs[0], row.top, grid.xs[-1], row.bottom))):
                    tally.agreed += len(row.cells)
                    done.update(held)
                else:
                    tally.skip(hit, len(row.cells))
            else:
                done.add(at)
                told.add(at)
                wrong = wrong_cells(row, verdict, at, result)
                tally.conflict += wrong
                tally.agreed += len(row.cells) - wrong
                shown = " | ".join(row.cells)
                entry = finding(unit, "high" if any(map(str.isdigit, hit or shown)) else "medium", "grid_conflict", CONFLICTS[verdict].format(hit=hit) + " 화면에 그려진 선으로 칸을 다시 나눠 견준 것입니다.",
                                ref=f"{unit.label} 표", line=at, source=shown[:300], source_hit=(hit or row.cells[0])[:60], result=view.text_at(at) if at else "")
                entry["bbox"] = share_of([value / ratio for value in (grid.xs[0], row.top, grid.xs[-1], row.bottom)], sheet)
                out.append(entry)
    if sheet.sideways:
        place.skip("옆으로 쓴 글", sum(len(row.cells) for row in result))
        return out
    return out + report_rows(placed, done, told, sheet, unit, view, place)
