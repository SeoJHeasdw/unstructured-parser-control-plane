"""PDF 쪽을 그린 그림으로 결과를 확인한다. 글자의 자리(글자 상자)와 화소만 쓰고, 표·줄을 나누는 파서 함수(pdf_page·pdf_aligned)는 부르지 않는다.

- 표: 그림에서 괘선 격자를 찾아 칸마다 든 글자를 모으고, 결과의 표 행과 견준다. 병합 칸은 선이 없는 이웃 칸을 이어 안다.
- 자국: 글자 자리에 아무것도 그려져 있지 않은 낱말이 결과에 있는지, 그려져 있는데 '보이지 않는 글자'로 빠졌는지 본다.
- 숫자 모양: 글자 층이 '9'라고 하는 자리의 그림이 다른 숫자를 닮았는지 본다(글꼴의 문자 대응이 틀린 PDF).
글자가 무엇인지는 앞의 둘에서 PDF 글자 층을 따른다. 모양 비교만 글자 층에 기대지 않는다.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import re
import unicodedata

from app.witness import Report, Tally
from app.witness.digits import DigitShapes

SCALE = 4.0                  # 10pt 숫자가 28화소쯤 된다
MAX_PIXELS = 14_000_000      # 큰 도면은 배율을 낮춘다
MAX_PAGES = 400              # 쪽을 그리는 시간의 상한. 넘은 쪽은 '확인 못 함'으로 센다
FLAT = 12                    # 자리 안의 밝기 차이가 이 이하면 아무것도 그려지지 않은 것이다
_KEEP = re.compile(r"[^0-9A-Za-z가-힣一-鿿_%<>]")
_HANGUL = "\u1100"           # 여기부터의 글자(한글·한자·가나)는 기본 글꼴에 없다
_DASH = re.compile("[\u2010-\u2015\u2212\ufe63\uff0d]")


def key(text: str) -> str:
    """칸의 글을 견줄 때의 열쇠: 표시 기호와 띄어쓰기를 빼고 글자·숫자·부호·소수점만 남긴다."""
    text = "".join(_DASH.sub("-", unicodedata.normalize("NFKC", text)).replace("\\", "").split())
    out = []
    for at, char in enumerate(text):
        if char in "-.,":
            after = text[at + 1:at + 2]
            before = text[at - 1:at]
            if after.isdigit() and (char == "-" and not before.isdigit() or char != "-" and before.isdigit()):
                out.append(char)
        elif not _KEEP.match(char):
            out.append(char)
    return "".join(out)


@dataclass
class Word:
    text: str
    box: tuple[float, float, float, float]      # 그림 화소(왼쪽, 위, 오른쪽, 아래)
    inked: int                                  # 자국이 있는 글자 수
    size: int
    fonts: set[int]


@dataclass
class Mark:
    """글자 하나: 글, 그림에서의 상자, 자국이 있는지, 글꼴."""
    text: str
    box: tuple[float, float, float, float]
    inked: bool
    index: int
    font: int | None = None                     # 파일에 심지 않은 글꼴이면 그 번호. 이 PC에 글꼴이 없으면 글자가 그려지지 않는다


@dataclass
class Sheet:
    """쪽 하나를 본 것."""
    image: object
    marks: list[Mark]
    scale: float
    sideways: bool = False


def inspect(path, source, view, evidence: dict) -> Report:
    import pypdfium2 as pdfium
    from app.pdf_layers import PDFIUM
    policies = (evidence or {}).get("policies") or {}
    removed = (evidence or {}).get("removed") or {}
    grid = Tally("table_grid", "표의 행·열", "rendered_pixels", "pdf_text_layer", "칸")
    ink = Tally("drawn_text", "화면에 그려진 글자", "rendered_pixels", "pdf_text_layer", "낱말")
    shape = Tally("digit_shape", "숫자의 모양", "rendered_pixels", "", "자")
    report = Report(tallies=[grid, ink, shape])
    digits = DigitShapes()
    units = {unit.page: unit for unit in source.units if unit.page}
    with PDFIUM:
        pdf = pdfium.PdfDocument(str(path))
    try:
        for number, unit in sorted(units.items()):
            if unit.kind in ("scan", "hidden_text", "garbled"):
                continue
            lines = view.regions.get(unit.key) if view.located else None
            if lines is None or number > MAX_PAGES:
                words = sum(len(line.text.split()) for line in unit.lines)
                if words:
                    ink.skip("결과의 쪽 위치 없음" if lines is None else f"{MAX_PAGES}쪽을 넘은 쪽", words)
                continue
            with PDFIUM:                # 쪽마다 놓아 준다. 다른 문서의 파싱과 원본 보기가 끝까지 기다리지 않는다
                if number > len(pdf):
                    break
                page = pdf[number - 1]
                textpage = page.get_textpage()
                try:
                    if not textpage.count_chars():
                        continue
                    sheet = _see(page, textpage)
                    report.findings += check_ink(sheet, unit, view, lines, ink, policies, removed.get(str(number)) or removed.get(number) or {})
                    digits.collect(textpage, sheet, unit)
                    report.findings += check_tables(_without_text(page), sheet, unit, view, lines, grid)
                finally:
                    textpage.close()
                    page.close()
        report.findings += digits.findings(view, shape)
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
    """글자를 투명하게 하고 다시 그린 쪽(배율 2까지). 글자의 획이 괘선으로 잡히지 않는다. 그 뒤로는 이 쪽을 글자 확인에 쓰지 않는다."""
    import pypdfium2.raw as raw

    def hide(count, get, holder, depth: int) -> None:
        for at in range(count(holder)):
            item = get(holder, at)
            kind = raw.FPDFPageObj_GetType(item)
            if kind == raw.FPDF_PAGEOBJ_TEXT:
                raw.FPDFTextObj_SetTextRenderMode(item, raw.FPDF_TEXTRENDERMODE_INVISIBLE)
            elif kind == raw.FPDF_PAGEOBJ_FORM and depth < 8:
                hide(raw.FPDFFormObj_CountObjects, raw.FPDFFormObj_GetObject, item, depth + 1)

    hide(raw.FPDFPage_CountObjects, raw.FPDFPage_GetObject, page.raw, 0)
    width, height = page.get_size()
    bitmap = page.render(scale=min(2.0, (MAX_PIXELS / 4 / max(1.0, width * height)) ** 0.5), grayscale=True)
    try:
        return bitmap.to_pil().convert("L")
    finally:
        bitmap.close()


def _see(page, textpage) -> Sheet:
    import ctypes
    import pypdfium2.raw as raw
    from app.pdf_glyphs import font_name
    from app.pdf_layers import _handle
    from app.textnorm import pdf_font_key
    width, height = page.get_size()
    scale = min(SCALE, (MAX_PIXELS / max(1.0, width * height)) ** 0.5)
    bitmap = page.render(scale=scale, grayscale=True)
    try:
        image = bitmap.to_pil().convert("L")
    finally:
        bitmap.close()
    reach = 100_000

    def device(x: float, y: float) -> tuple[float, float]:
        dx, dy = ctypes.c_int(), ctypes.c_int()
        raw.FPDF_PageToDevice(page.raw, 0, 0, reach, reach, 0, x, y, ctypes.byref(dx), ctypes.byref(dy))
        return dx.value / reach * image.width, dy.value / reach * image.height

    span = 1000.0
    (ox, oy), (ax, ay), (bx, by) = device(0, 0), device(span, 0), device(0, span)
    ax, ay, bx, by = (ax - ox) / span, (ay - oy) / span, (bx - ox) / span, (by - oy) / span
    marks, moves = [], Counter()
    signs: dict[int, bool] = {}         # 글자 객체 → 기호 글꼴인지. 기호 글꼴의 'm'은 글자가 아니라 ❍ 같은 모양이다
    loose: dict[int, int | None] = {}
    before = None
    for index in range(textpage.count_chars()):
        code = raw.FPDFText_GetUnicode(textpage.raw, index)
        if code <= 32 or code in (0xA0, 0xFFFE, 0xFFFF, 0xAD) or 0xD800 <= code <= 0xDFFF:
            before = None
            continue
        left, bottom, right, top = textpage.get_charbox(index)
        if right <= left or top <= bottom:
            continue
        xs = sorted((ox + ax * left + bx * bottom, ox + ax * right + bx * top))
        ys = sorted((oy + ay * left + by * bottom, oy + ay * right + by * top))
        box = xs[0], ys[0], xs[1], ys[1]
        if before is not None:
            across, down = abs(box[0] + box[2] - before[0] - before[2]), abs(box[1] + box[3] - before[1] - before[3])
            moves["down" if across < down else "back" if box[0] < before[0] else "across"] += 1
        before = box
        part = (max(0, int(box[0]) - 1), max(0, int(box[1]) - 1), min(image.width, int(box[2]) + 2), min(image.height, int(box[3]) + 2))
        inked = part[2] > part[0] and part[3] > part[1]     # 쪽의 보이는 범위 밖의 글자는 그려지지 않는다
        if inked:
            low, high = image.crop(part).getextrema()
            inked = high - low > FLAT
        holder = _handle(raw.FPDFText_GetTextObject(textpage.raw, index))
        if holder not in signs:
            font = raw.FPDFTextObj_GetFont(raw.FPDFText_GetTextObject(textpage.raw, index)) if holder else None
            loose[holder] = _handle(font) if font and raw.FPDFFont_GetIsEmbedded(font) == 0 else None
            signs[holder] = pdf_font_key(font_name(textpage.raw, index)) is not None
        marks.append(Mark("" if signs[holder] else chr(code), box, inked, index, loose[holder]))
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
                        {mark.font for mark in word if mark.font and mark.text >= _HANGUL}))
    return out


def check_ink(sheet: Sheet, unit, view, lines: list[int], tally: Tally, policies: dict, removed: dict) -> list[dict]:
    from app.verify_rules import finding
    words, spots = [], set()
    for word in _words(sheet.marks):
        name = key(word.text)
        spot = name, *(round(value / sheet.scale / 2) for value in word.box[:2])
        if len(name) >= 2 and spot not in spots:            # 같은 자리에 겹쳐 그린 글은 화면에 한 번 보인다
            spots.add(spot)
            words.append((word, name))
    able = {mark.font for mark in sheet.marks if mark.font and mark.inked and mark.text >= _HANGUL}
    if lost := [word for word, _ in words if not word.inked and word.fonts - able]:
        tally.skip("이 PC에 없는 글꼴", len(lost))
        words = [(word, name) for word, name in words if word.inked or not word.fonts - able]
    if sum(not word.inked for word, _ in words) > max(10, 0.3 * len(words)):    # 글꼴이 없거나 그리지 못한 쪽
        tally.skip("쪽의 글자를 그리지 못함", len(words))
        return []
    drawn, blank = Counter(name for word, name in words if word.inked == word.size), Counter(name for word, name in words if not word.inked)
    result = {n: key(view.plain[n]) for n in lines}
    whole = "\n".join(result.values())
    out = []
    kept = any(policies.get(name) == "include" for name in ("pdf_unseen", "pdf_covered", "pdf_cropped"))
    for name, count in blank.items():
        extra = whole.count(name) - sum(n * other.count(name) for other, n in drawn.items() if name in other)
        if extra <= 0:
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
    for name, count in drawn.items():
        missing = len(name) >= 3 and name in gone and whole.count(name) < sum(n * other.count(name) for other, n in drawn.items() if name in other)
        if not missing:
            tally.agreed += count
            continue
        word = next((word for word, other in words if other == name and word.inked == word.size and not any(word is not over and over.inked and _over(over.box, word.box) for over, _ in words)), None)
        if word is None:
            tally.skip("다른 글과 겹친 자리", count)
            continue
        tally.conflict += count
        entry = finding(unit, "high" if any(map(str.isdigit, name)) else "medium", "drawn_missing",
                        f"보이지 않는 글자로 보고 뺀 '{word.text}'의 자리에 무엇인가 그려져 있습니다. 보이는 글이 빠졌는지 원본에서 확인하세요.",
                        ref=f"{unit.label} 화면", source=word.text, source_hit=word.text)
        entry["bbox"] = share_of(word.box, sheet)
        out.append(entry)
    return out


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


LONG = 40                    # 이보다 긴 칸은 글줄·안쪽 표를 다르게 이었을 수 있어 값이 다르다고 하지 않는다
_RUN = 10                    # 이 화소만큼 이어 어두운 조각으로 선을 찾는다(배율 2에서 5pt)
_DARK = bytes(1 if value < 205 else 0 for value in range(256))


def _runs(image, least: int) -> list[tuple[int, int, int]]:
    """가로로 이어진 어두운 선분 (y, 왼쪽, 오른쪽). 세로선은 그림을 돌려 부른다."""
    from PIL import Image
    width, height = image.size
    count = width // _RUN
    if not count:
        return []
    small = image.crop((0, 0, count * _RUN, height)).point([255 if value < 205 else 0 for value in range(256)]).resize((count, height), Image.Resampling.BOX)
    data = small.tobytes()
    need = max(2, least // _RUN)
    pattern = re.compile(b"[\xf0-\xff]{%d,}" % need)
    out = []
    for y in range(height):
        row = data[y * count:(y + 1) * count]
        if b"\xff" in row or max(row) >= 0xf0:
            out += [(y, match.start() * _RUN, match.end() * _RUN) for match in pattern.finditer(row)]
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


def grids(image) -> list[Grid]:
    """그림에서 찾은 괘선 격자(배율 2로 줄인 그림의 화소)."""
    from PIL import Image
    across = _segments(_runs(image, 30))
    down = _segments(_runs(image.transpose(Image.Transpose.TRANSPOSE), 16))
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
        ys, xs = _levels([y for y, _, _ in rows]), _levels([x for x, _, _ in columns])
        if len(ys) < 3 or len(xs) < 3 or len(ys) * len(xs) > 40_000:
            continue
        out.append(_joined(Grid(xs, ys), rows, columns, slack))
    return sorted(out, key=lambda grid: (grid.ys[0], grid.xs[0]))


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


@dataclass
class Row:
    cells: list[str]            # 이 줄에서 시작하고 끝나는 칸의 글(왼쪽부터)
    spans: list[str]            # 위아래 줄과 병합한 칸의 글
    top: float
    bottom: float


def _grid_rows(grid: Grid, texts: dict[int, str]) -> list[Row]:
    held: dict[int, set[int]] = defaultdict(set)
    for r, line in enumerate(grid.cells):
        for cell in line:
            held[cell].add(r)
    rows = []
    for r, line in enumerate(grid.cells):
        order = list(dict.fromkeys(line))
        rows.append(Row([texts[cell] for cell in order if cell in texts and len(held[cell]) == 1],
                        [texts[cell] for cell in order if cell in texts and len(held[cell]) > 1], grid.ys[r], grid.ys[r + 1]))
    return rows


@dataclass
class Shown:
    """결과의 표 행: 줄 번호와 칸마다의 글(빈 칸 포함)."""
    line: int
    columns: list[str]

    @property
    def cells(self) -> list[str]:
        return [cell for cell in self.columns if cell]


def _result_rows(view, lines: list[int]) -> list[Shown]:
    from app.verify_rules.normalize import cell_texts
    out = []
    for n in lines:
        raw = view.raw[n - 1]
        if not raw.lstrip().startswith("|") or re.fullmatch(r"[\s|:-]+", raw):
            continue
        out.append(Shown(n, [key(text) for text in cell_texts(raw)]))
    return out


def _without(cells: list[str], spans: list[str]) -> list[str]:
    left = Counter(spans)
    out = []
    for cell in cells:
        if left[cell] > 0:
            left[cell] -= 1
        else:
            out.append(cell)
    return out


def _straddles(cells: list[str], wanted: list[str]) -> bool:
    """이어 붙인 글은 같은데, 결과의 한 칸이 원본의 칸 경계를 넘는지."""
    edges, at = set(), 0
    for cell in wanted:
        at += len(cell)
        edges.add(at)
    at = 0
    for cell in cells:
        if any(at < edge < at + len(cell) for edge in edges):
            return True
        at += len(cell)
    return False


def check_tables(half, sheet: Sheet, unit, view, lines: list[int], tally: Tally) -> list[dict]:
    from app.verify_rules import finding
    found = grids(half)
    if not found:
        return []
    ratio = half.width / sheet.image.width
    result = _result_rows(view, lines)
    out: list[dict] = []
    used: set[int] = set()
    for grid in found:
        rows = [row for row in _grid_rows(grid, _cell_texts(grid, [mark for mark in sheet.marks if mark.inked], ratio)) if row.cells]
        count = sum(len(row.cells) for row in rows)
        if len(rows) < 2 or max((len(row.cells) + len(row.spans) for row in rows), default=0) < 2:
            continue
        if sheet.sideways:
            tally.skip("옆으로 쓴 글", count)
            continue
        if not result:
            tally.skip("결과에 표 없음", count)
            continue
        last, judged = 0, []
        for row in rows:
            verdict, at, hit = _compare(row, result, used, last)
            if verdict == "same":
                used.add(at)
                last = max(last, at)
            judged.append([row, verdict, at, hit])
        firm = [item for item in judged if item[1] == "same" and len(item[0].cells) >= 2 and sum(entry.cells == _shown(result, item[2]) for entry in result) == 1]
        for item in _out_of_step(firm):
            item[1] = "moved"
        for row, verdict, at, hit in judged:
            if verdict == "same":
                tally.agreed += len(row.cells)
            elif verdict == "unsure":
                tally.skip(hit, len(row.cells))
            else:
                held = Counter(_shown(result, at)) if verdict == "value" and at else Counter()
                wrong = max(1, sum((Counter(row.cells) - held).values())) if held else len(row.cells)   # 값이 다른 행은 다른 칸만, 자리가 틀린 행은 행 전체를 센다
                tally.conflict += wrong
                tally.agreed += len(row.cells) - wrong
                shown = " | ".join(row.cells)
                message = {"moved": "표의 행 순서가 원본 화면과 다릅니다.",
                           "joined": "원본에서 선으로 나뉜 두 칸이 결과의 한 칸에 합쳐져 있습니다.",
                           "order": "같은 행의 값이 원본 화면과 다른 열 순서로 놓여 있습니다.",
                           "value": f"원본 화면의 이 행에는 '{hit}'이(가) 있는데 결과의 같은 행에는 없습니다. 다른 행의 값과 바뀌었거나 다르게 읽었는지 확인하세요.",
                           "missing": "원본 화면에서 찾은 표의 행이 결과의 표에 없습니다."}[verdict]
                entry = finding(unit, "high" if any(map(str.isdigit, hit or shown)) else "medium", "grid_conflict", message + " 화면에 그려진 선으로 칸을 다시 나눠 견준 것입니다.",
                                ref=f"{unit.label} 표", line=at, source=shown[:300], source_hit=(hit or row.cells[0])[:60], result=view.text_at(at) if at else "")
                entry["bbox"] = share_of([value / ratio for value in (grid.xs[0], row.top, grid.xs[-1], row.bottom)], sheet)
                out.append(entry)
    return out


def _shown(result: list[Shown], line: int) -> list[str]:
    return next(item.cells for item in result if item.line == line)


def _out_of_step(items: list) -> list:
    """결과 줄 번호가 커지는 가장 긴 흐름에서 벗어난 행: 차례가 바뀐 것은 적은 쪽이다."""
    best: list[tuple[int, int]] = []
    for at, item in enumerate(items):
        length, before = max(((best[k][0], k) for k in range(at) if items[k][2] < item[2]), default=(0, -1))
        best.append((length + 1, before))
    kept, at = set(), max(range(len(best)), key=lambda k: best[k][0], default=-1)
    while at >= 0:
        kept.add(at)
        at = best[at][1]
    return [item for at, item in enumerate(items) if at not in kept]


def _regrouped(cell: str, result: list[Shown], line: int) -> bool:
    """원본에서 한 칸으로 본 글을 결과가 여러 칸으로 나눠 적었는지: 결과 한 행의 칸 여럿이 그 안에 들어 있거나, 이웃 행까지의 글자를 모으면 그 칸이 된다."""
    if any(sum(len(text) >= 2 and text in cell for text in item.cells) >= 2 for item in result):
        return True
    inside = {text for item in result for text in item.cells if len(text) >= 5 and text in cell}
    if len(inside) >= 2 and sum(map(len, inside)) >= 0.6 * len(cell):
        return True
    at = next(at for at, item in enumerate(result) if item.line == line)
    around = Counter("".join(text for item in result[at:at + 5] for text in item.cells))
    return len(cell) > 12 and any("가" <= char <= "힣" for char in cell) and not Counter(cell) - around


def _stacked(cell: str, result: list[Shown], line: int) -> bool:
    """원본의 한 칸을 결과가 글줄마다 여러 행으로 나눠 적었는지: 같은 열을 아래로 이으면 그 칸의 글이 된다."""
    start = next(at for at, item in enumerate(result) if item.line == line)
    for column, text in enumerate(result[start].columns):
        for item in result[start + 1:start + 41]:
            if not text or not cell.startswith(text) or column >= len(item.columns):
                break
            text += item.columns[column]
            if text == cell:
                return True
    return False


def _shuffled(cell: str, other: str) -> bool:
    """글자는 같고 차례만 다른 한글 글인지. 숫자·영문만 있는 칸은 차례가 다르면 다른 값이다."""
    return sorted(cell) == sorted(other) and any("가" <= char <= "힣" for char in cell)


def _part(cell: str, others: list[str]) -> bool:
    """칸의 글 일부만 모였거나 글자 차례만 다른지."""
    if any(map(str.isdigit, cell)):
        return any(_shuffled(cell, other) for other in others)
    return len(cell) >= 3 and any(not Counter(cell) - Counter(other) for other in others)


def _two_cells(cell: str, others: list[str], result: list[Shown], line: int) -> bool:
    """원본에서 선 없이 위아래로 놓인 두 글을 결과가 두 행의 칸으로 나눠 적었는지."""
    at = next(at for at, item in enumerate(result) if item.line == line)
    around = {text for item in result[max(0, at - 2):at + 3] if item.line != line for text in item.cells}
    rest = {cell[len(other):] if cell.startswith(other) else cell[:-len(other)] for other in others if cell.startswith(other) or cell.endswith(other)}
    return any(len(text) >= 2 and not any(map(str.isdigit, text)) and text in around for text in rest)


def _compare(row: Row, result: list[Shown], used: set[int], last: int) -> tuple[str, int | None, str]:
    """원본 화면의 한 행을 결과의 행과 견준다: (판정, 결과 줄, 어긋난 글)."""
    wanted, joined = row.cells, "".join(row.cells)

    def fits(cells: list[str]) -> bool:
        return cells == wanted or _without(cells, row.spans) == wanted

    same = [item.line for item in result if item.line not in used and fits(item.cells)]
    if same:
        return "same", next((n for n in same if n > last), same[0]), ""
    if any(fits(item.cells) for item in result):
        return "unsure", None, "같은 행이 여럿"
    # 글자 층에 적힌 순서가 화면과 다르면 같은 칸의 글자 차례만 다르다
    if turned := [item.line for item in result if item.line not in used and len(cells := _without(item.cells, row.spans)) == len(wanted)
                  and all(cell == other or _shuffled(cell, other) for cell, other in zip(cells, wanted))]:
        return "same", next((n for n in turned if n > last), turned[0]), ""
    near = [(item.line, _without(item.cells, row.spans)) for item in result if item.line not in used]
    for n, cells in near:
        if "".join(cells) == joined:
            return ("joined", n, "") if _straddles(cells, wanted) else ("same", n, "")
    for start in range(len(result)):                # 원본의 한 행을 글줄마다 여러 행으로 나눠 적은 결과
        columns = list(result[start].columns)
        for item in result[start + 1:start + 12]:
            if len(item.columns) != len(columns):
                break
            columns = [above + below for above, below in zip(columns, item.columns)]
            if sum(map(len, columns)) > len(joined) + sum(map(len, row.spans)):
                break
            if fits([cell for cell in columns if cell]):
                return "same", item.line, ""
    if len(wanted) < 2:
        return "unsure", None, "글이 한 칸뿐인 행"
    best, shared = None, 0
    for n, cells in near:
        both = sum((Counter(cells) & Counter(wanted)).values())
        if both > shared or both == shared and both and best is not None and abs(n - last - 1) < abs(best - last - 1):
            best, shared = n, both
    if best is None:
        return "unsure", None, "맞는 결과 행 없음"
    cells = next(cells for n, cells in near if n == best)
    if Counter(cells) == Counter(wanted):
        return "order", best, ""
    whole = "".join(_shown(result, best))
    odd = _without(cells, wanted)
    lost = [cell for cell in wanted if cell not in whole and not _stacked(cell, result, best) and not _part(cell, odd) and not _two_cells(cell, odd, result, best) and not _regrouped(cell, result, best)]
    if any(len(cell) > LONG for cell in lost):
        return "unsure", None, "긴 글이 든 칸"
    if shared * 2 >= len(wanted) and lost and len(cells) >= shared:
        return "value", best, lost[0]
    return "unsure", None, "칸을 다르게 나눔"
