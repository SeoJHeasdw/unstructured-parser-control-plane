"""통합문서의 저장된 XML로 원본 글자와 결과를 확인한다. openpyxl과 '보이지 않는 글을 지운 사본'을 거치지 않는다.

- 있는 칸: 값이 저장된 칸이 대조 기준에서 사라졌는지, 바탕과 같은 색이라 뺀 칸이 정말 보이지 않는 칸인지 본다.
- 글자 칸: 저장된 글과 결과의 글이 같은지 본다(띄어쓰기·기호의 모양 차이는 빼고 견준다).
- 표시값: 결과에 적은 수가 저장된 수를 표시 형식대로 줄인 것인지(부호·소수점·백분율) 계산해 본다.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
import html
import re
import xml.etree.ElementTree as ET
import zipfile

from app.format_readers.ooxml import q, read_part, transitional, typed_target
from app.office_colors import read_palette
from app.witness import Report, Tally
from app.witness.rows import key
from app.xlsx_layout import cell_ref, range_ref, sheet_parts

MAX_CELLS = 600_000
_COLORS = {"black": "000000", "blue": "0000FF", "cyan": "00FFFF", "green": "00FF00", "magenta": "FF00FF", "red": "FF0000", "white": "FFFFFF", "yellow": "FFFF00"}
_TINT = re.compile(r"\[(" + "|".join(_COLORS) + r")\]", re.I)
_BUILTIN = {0: "General", 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 9: "0%", 10: "0.00%", 38: "#,##0;[Red]-#,##0", 40: "#,##0.00;[Red]-#,##0.00"}
_FIXED = re.compile(r'(?P<whole>#,##0|0{1,32})(?:\.(?P<digits>0{1,12}))?(?P<pct>%)?(?P<unit> *"[a-zA-Z가-힣°µμ/ ]{1,24}")?')
_QUOTED = re.compile(r'"[^"]*"|\\.|_.|\*.|\[[^\]]*\]')
_SHOWN = re.compile(r"(?P<minus>[-−△▲▵]\s?)?(?P<open>\()?(?:[₩$€£¥]\s?)?(?P<number>\d[\d,]*(?:\.\d+)?|\.\d+)\s?(?P<percent>%)?\)?")


class _Styles:
    """칸 서식 번호 → (글자색, 바탕색, 표시 형식)."""

    def __init__(self, archive):
        root = read_part(archive, typed_target(archive, "xl/workbook.xml", "styles") or "xl/styles.xml")
        self.forms: list[tuple[str | None, str | None, str | None]] = []
        self.marks: list[bool] = []          # 기호 글꼴을 쓰는 서식인지
        if root is None:
            return
        try:
            from openpyxl.styles.colors import COLOR_INDEX as indexed
        except ImportError:
            indexed = ()
        custom = [node.get("rgb", "") for node in root.iterfind(f".//{q('x', 'indexedColors')}/{q('x', 'rgbColor')}")]
        palette = read_palette(archive, custom or list(indexed))

        def block(name):
            node = root.find(q("x", name))
            return list(node) if node is not None else []

        inks = [palette.attrs(font.find(q("x", "color"))) or "#000000" for font in block("fonts")]
        signs = [any(re.search(r"wingdings|webdings|symbol|marlett", node.get("val", ""), re.I) for node in font.iter(q("x", "name"))) for font in block("fonts")]
        grounds = []
        for fill in block("fills"):
            pattern = fill.find(q("x", "patternFill"))
            kind = pattern.get("patternType") if pattern is not None else "gradient"
            grounds.append("#FFFFFF" if kind in (None, "none") else palette.attrs(pattern.find(q("x", "fgColor"))) if kind == "solid" else None)
        codes = _BUILTIN | {int(node.get("numFmtId", "0")): node.get("formatCode") or "" for node in block("numFmts")}
        for form in block("cellXfs"):
            font, fill = int(form.get("fontId") or 0), int(form.get("fillId") or 0)
            self.marks.append(font < len(signs) and signs[font])
            self.forms.append((inks[font] if font < len(inks) else "#000000", grounds[fill] if fill < len(grounds) else None, codes.get(int(form.get("numFmtId") or 0))))

    def symbols(self, style: int) -> bool:
        return style < len(self.marks) and self.marks[style]

    def look(self, style: int, number: float | None) -> tuple[bool | None, str | None]:
        """(바탕과 구별되는지, 표시 형식). 바탕을 모르면 None."""
        if style >= len(self.forms):
            return True, ""
        ink, ground, code = self.forms[style]
        sections = _sections(code or "")
        if number is None and len(sections) == 4 and not sections[3].strip():
            return False, code
        if number is not None and code and (len(sections) > 1 or "[" in code):
            if any(re.search(r"\[[<>=]", section) for section in sections):
                return None, code
            part = sections[0] if len(sections) == 1 or number > 0 else sections[1] if number < 0 else sections[2] if len(sections) > 2 else sections[0]
            if len(sections) > 1 and not _TINT.sub("", part).strip():       # 비워 둔 구역의 값은 화면에 나오지 않는다
                return False, code
            if tint := _TINT.search(part):
                ink = "#" + _COLORS[tint[1].lower()]
            elif re.search(r"\[color\s*\d+\]", part, re.I):
                return None, code
        if ink is None or ground is None:
            return None, code
        return any(abs(int(ink[i:i + 2], 16) - int(ground[i:i + 2], 16)) > 8 for i in (1, 3, 5)), code


def _sections(code: str) -> list[str]:
    out, quoted, start = [], False, 0
    for at, char in enumerate(code):
        if char == '"':
            quoted = not quoted
        elif char == ";" and not quoted and code[at - 1:at] != "\\":
            out.append(code[start:at])
            start = at + 1
    return [*out, code[start:]]


def _raised(archive) -> set[int]:
    """첨자가 든 글의 번호. 결과에서 다른 글자(°·⁶)가 된다."""
    root = read_part(archive, typed_target(archive, "xl/workbook.xml", "sharedStrings") or "xl/sharedStrings.xml")
    return {at for at, item in enumerate(root.findall(q("x", "si"))) if next(item.iter(q("x", "vertAlign")), None) is not None} if root is not None else set()


def _shared(archive) -> list[str]:
    root = read_part(archive, typed_target(archive, "xl/workbook.xml", "sharedStrings") or "xl/sharedStrings.xml")
    if root is None:
        return []
    return ["".join(node.text or "" for node in item.iter(q("x", "t")) if node is not None) for item in root.findall(q("x", "si"))]


def _cells(data: bytes):
    """(행, 열, 서식 번호, 종류, 값, 숨김) — 저장된 차례대로. 병합·숨긴 열은 부르는 쪽이 본다."""
    import io
    name = lambda tag: tag.rsplit("}", 1)[-1]  # noqa: E731
    row, hidden, column = 0, False, 0
    for event, node in ET.iterparse(io.BytesIO(data), events=("start", "end")):
        tag = name(node.tag)
        if event == "start":
            if tag == "row":
                row = int(node.get("r") or row + 1)
                hidden, column = node.get("hidden") in ("1", "true"), 0
            continue
        if tag == "c":
            place = cell_ref(node.get("r") or "") or (row, column + 1)
            column = place[1]
            kind = node.get("t") or "n"
            value = "".join(t.text or "" for t in node.iter() if name(t.tag) == ("t" if kind == "inlineStr" else "v"))
            if kind == "inlineStr" and any(name(t.tag) == "vertAlign" for t in node.iter()):
                kind = "script"                         # 첨자가 든 글은 결과에서 다른 글자(°·⁶)가 된다
            if value.strip():
                yield (*place, int(node.get("s") or 0), kind, value, hidden)
        elif tag == "row":
            node.clear()


def _areas(archive, name: str, data: bytes) -> tuple[list, list, set[int]]:
    """(병합 범위, 다른 색이 덧입혀질 수 있는 범위, 숨긴 열)."""
    from app.format_readers.ooxml import read_rels
    text = data.decode("utf-8", "replace")
    merges = [box for ref in re.findall(r'<(?:\w+:)?mergeCell\b[^>]*\bref="([^"]+)"', text) if (box := range_ref(ref))]
    painted = [box for refs in re.findall(r'<(?:\w+:)?conditionalFormatting\b[^>]*\bsqref="([^"]*)"', text) + re.findall(r"<xm:sqref>([^<]*)</xm:sqref>", text)
               for ref in refs.split() if (box := range_ref(ref))]
    for target in read_rels(archive, name).values():
        table = read_part(archive, target) if "/tables/" in target else None
        if table is not None and (box := range_ref(table.get("ref", "") or "A1")):
            painted.append(box)
    hidden = set()
    for attrs in re.findall(r"<(?:\w+:)?col\b([^>]*)>", text):
        found = dict(re.findall(r'(\w+)="([^"]*)"', attrs))
        if found.get("hidden") in ("1", "true"):
            hidden.update(range(int(found.get("min", 0)), min(int(found.get("max", 0)), 16384) + 1))
    return merges, painted, hidden


def _inside(row: int, column: int, boxes) -> bool:
    return any(top <= row <= bottom and left <= column <= right for top, left, bottom, right in boxes)


def shown_number(text: str) -> tuple[float, float] | None:
    """화면 표기 → (수, 반올림으로 달라질 수 있는 폭). 수로만 된 표기가 아니면 None."""
    match = _SHOWN.fullmatch(text.strip())
    if not match or bool(match["open"]) != text.strip().endswith(")"):
        return None
    digits = match["number"].replace(",", "")
    places = len(digits.partition(".")[2])
    scale = 0.01 if match["percent"] else 1.0
    return float(digits) * scale * (-1 if match["minus"] or match["open"] else 1), 0.5000001 * 10 ** -places * scale


def _number_fits(raw: float, text: str, code: str) -> str | None:
    """'' 맞음, 'sign' 크기는 같고 음수 표시가 없음, 'value' 다른 수, None 수로만 된 표기가 아님."""
    found = shown_number(text)
    if found is None:
        return None
    shown, slack = found
    if raw > 0 and shown < 0 and re.search(r"[(\-]", code.split(";")[0]):       # 양수에도 괄호나 줄표를 붙이는 표시 형식
        shown = -shown
    bare = _QUOTED.sub("", code.split(";")[0])
    for scale in (1.0, 1e3, 1e6, 1e9) if re.search(r"[0#?],+(?:$|[^0-9#?,])", bare) else (1.0,):
        room = slack * scale + abs(raw) * 1e-9
        if abs(shown * scale - raw) <= room:
            return ""
        if raw < 0 <= shown and abs(shown * scale + raw) <= room:
            return "sign" if shown else ""
    return "value" if not re.search(r"[?E/@ymdhs]", _QUOTED.sub("", code), re.I) else None


def _fixed_display(number: float, code: str) -> str | None:
    """필수 자릿수만 쓰는 단일 서식의 표시값. Excel의 유효 숫자 범위를 넘는 값은 보류한다."""
    match = _FIXED.fullmatch(code.strip())
    if not match:
        return None
    places = len(match["digits"] or "")
    value = Decimal(str(abs(number))) * (100 if match["pct"] else 1)
    if not value.is_finite() or value.adjusted() + places >= 15:
        return None
    rounded = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    if match["whole"] == "#,##0":
        digits = f"{rounded:,.{places}f}"
    else:
        digits = f"{rounded:.{places}f}".zfill(len(match["whole"]) + (places + 1 if places else 0))
    sign = "-" if number < 0 and rounded else ""
    return sign + digits + (match["pct"] or "") + (match["unit"] or "").replace('"', "")


def inspect(path, source, view, evidence: dict) -> Report:
    from app.verify_rules import finding
    from app.verify_rules.normalize import cell_texts, compact

    @lru_cache(maxsize=8)
    def columns(n):
        return cell_texts(view.raw[n - 1]) if view.raw[n - 1].lstrip().startswith("|") else []

    def result_cell(unit, row, column):
        candidates = []
        for n, start, width in view.rows.get((unit.sheet, row), ()):
            if not start <= column < start + width or column in unit.skipped_cols:
                continue
            values = columns(n)
            skipped = [c for c in unit.skipped_cols if start <= c < start + width]
            if len(values) == width - len(skipped):
                candidates.append((n, values[column - start - sum(c < column for c in skipped)]))
        return candidates[0] if len(candidates) == 1 else (None, None)

    policies = (evidence or {}).get("policies") or {}
    kept_unseen = policies.get("office_unseen") == "include" or "office_unseen" not in policies
    present_tally = Tally("raw_cells", "저장된 칸의 값", "raw_xml", "", "칸")
    number_tally = Tally("shown_numbers", "수의 표시값", "raw_xml", "", "칸")
    text_tally = Tally("cell_texts", "글자 칸의 글", "raw_xml", "", "칸")
    report = Report(tallies=[present_tally, number_tally, text_tally])
    units = {unit.sheet: unit for unit in source.units if unit.sheet and unit.kind != "chart"}
    seen_cells = 0
    with zipfile.ZipFile(path) as archive:
        styles, strings, raised, names = _Styles(archive), _shared(archive), _raised(archive), set(archive.namelist())
        for title, name in sheet_parts(archive):
            unit = units.get(title)
            if unit is None or name not in names or unit.kind == "empty":
                continue
            data = transitional(archive.read(name))
            merges, painted, hidden_columns = _areas(archive, name, data)
            held: dict[tuple[int, int], dict] = {}
            for line in unit.lines:
                for cell in line.cells or []:
                    if place := cell_ref(cell["cell"]):
                        held.setdefault(place, cell)            # 칸의 글이 먼저다. 그 칸에 놓인 글상자가 뒤에 온다
            under = defaultdict(list)
            for box in merges:
                if box[2] - box[0] < 5000:
                    for row in range(box[0], box[2] + 1):
                        under[row].append(box)
            pictures = set(unit.cell_pictures)
            for row, column, style, kind, value, hidden_row in _cells(data):
                seen_cells += 1
                if seen_cells > MAX_CELLS:
                    present_tally.skip("칸이 너무 많음")
                    break
                cell = held.get((row, column))
                script = kind == "s" and value.isdigit() and int(value) in raised
                if kind == "s":
                    value = strings[int(value)] if value.isdigit() and int(value) < len(strings) else ""
                    if not value.strip():
                        continue
                if cell is None and (unit.kind == "hidden" or hidden_row or column in hidden_columns or column in unit.skipped_cols
                                     or any(left <= column <= right and (row, column) != (top, left) for top, left, _, right in under.get(row, ()))):
                    present_tally.excluded += 1
                    continue
                ref = f"{_letters(column)}{row}"
                if ref in pictures or source.truncated and cell is None:
                    present_tally.skip("그림이 든 칸" if ref in pictures else "앞부분만 읽은 원본")
                    continue
                number = None
                if kind == "n":
                    try:
                        number = float(value)
                    except ValueError:
                        pass
                visible, code = styles.look(style, number)
                plain = html.unescape(value).strip()
                line = next((n for n, _, _ in view.rows.get((title, row), [])), None)
                if cell is None:
                    if visible is False and not _inside(row, column, painted):
                        present_tally.excluded += 1
                        continue
                    present_tally.conflict += 1
                    report.findings.append(finding(unit, "high" if any(map(str.isdigit, plain)) else "medium", "cell_missing",
                                                   f"{ref} 칸에 저장된 값 '{plain[:60]}'이(가) 결과와 대조 기준에 모두 없습니다. 화면에 보이는 칸이면 결과에서 빠진 값입니다.",
                                                   ref=f"{row}행", line=line, source=plain[:300], source_hit=plain[:60], cell=ref))
                    continue
                if visible is False and not kept_unseen and not _inside(row, column, painted):
                    present_tally.conflict += 1
                    report.findings.append(finding(unit, "medium", "cell_unseen", f"{ref} 칸의 '{plain[:60]}'은(는) 바탕과 같은 색이라 화면에 보이지 않는데 결과에 있습니다.",
                                                   ref=f"{row}행", line=line, source=plain[:300], source_hit=plain[:60], cell=ref))
                    continue
                present_tally.agreed += 1
                if number is None:
                    if kind in ("s", "str", "inlineStr"):
                        stored, shown = key(value), key(cell["value"])
                        if stored == shown:
                            text_tally.agreed += 1
                        elif script or styles.symbols(style) or not stored or not shown:
                            text_tally.skip("첨자·기호 글꼴의 글")
                        elif stored in shown:                       # 칸 위에 놓인 그림·체크박스의 글을 함께 적은 칸
                            text_tally.skip("다른 글을 함께 적은 칸")
                        else:
                            text_tally.conflict += 1
                            report.findings.append(finding(unit, "high" if any(map(str.isdigit, stored + shown)) else "medium", "cell_value",
                                                           f"{ref} 칸에 저장된 글은 '{plain[:60]}'인데 '{cell['value'][:60]}'(으)로 적었습니다.", ref=f"{row}행", line=line, source=plain[:300],
                                                           source_hit=compact(plain)[:60], result=view.text_at(line) if line else "", result_hit=cell["value"][:60], cell=ref))
                    continue
                if code is None:
                    number_tally.skip("날짜 등 번호만 있는 표시 형식")
                    continue
                expected = _fixed_display(number, code)
                if expected is not None:
                    line, actual = result_cell(unit, row, column)
                    if not actual or re.search(r"[\[☐☑]", actual):
                        number_tally.skip("결과의 표시값을 하나로 정하지 못함")
                    elif compact(actual.strip("~")) == compact(expected):
                        number_tally.agreed += 1
                    else:
                        number_tally.conflict += 1
                        report.findings.append(finding(unit, "high", "cell_value",
                                                       f"{ref} 칸의 저장값 {plain[:60]}에 표시 형식 ‘{code[:60]}’을 적용하면 ‘{expected}’인데 결과는 ‘{actual[:60]}’입니다. 원본의 자릿수와 단위를 확인하세요.",
                                                       ref=f"{row}행", line=line, source=expected, source_hit=expected, result=view.text_at(line), result_hit=actual[:60], cell=ref))
                    continue
                fits = _number_fits(number, cell["value"], code)
                if fits is None and code.strip().lower() in ("", "general") and not re.fullmatch(r"-?[\d.]+E[+-]?\d+", cell["value"].strip(), re.I) and not re.search(r"[~`\[☐☑\n]", cell["value"]):
                    fits = "value"                      # 표시 형식이 없는 수는 수로만 보인다
                if fits is None:
                    number_tally.skip("날짜·글이 섞인 표시")
                elif not fits:
                    number_tally.agreed += 1
                else:
                    number_tally.conflict += 1
                    report.findings.append(finding(unit, "high" if fits == "value" else "medium", "cell_value",
                                                   f"{ref} 칸에 저장된 수는 {plain}인데 '{cell['value']}'(으)로 적었습니다." + (
                                                       " 표시 형식이 음수를 색으로만 나타내 부호가 결과에 남지 않습니다." if fits == "sign" else " 표시 형식을 잘못 적용했는지 원본에서 확인하세요."),
                                                   ref=f"{row}행", line=line, source=plain[:300], source_hit=compact(plain)[:60], result=view.text_at(line) if line else "",
                                                   result_hit=cell["value"][:60], cell=ref))
    return report


def _letters(column: int) -> str:
    out = ""
    while column:
        column, rest = divmod(column - 1, 26)
        out = chr(65 + rest) + out
    return out
