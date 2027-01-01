"""Word 문서와 발표 파일의 저장된 XML로 결과를 확인한다. 숨은 글자·기호·번호·병합을 푸는 읽기 함수와 '보이지 않는 글을 지운 사본'을 거치지 않는다.

- 있는 글: XML에 저장된 낱말이 결과에 그만큼 있는지 본다. 숨김·흰 글자·변경 추적처럼 보일지 정할 수 없는 글은 '제외'나 '확인 못 함'으로 센다.
- 표: 저장된 행·열(가로·세로 병합 포함)을 결과의 표 행과 견준다.
- 결과의 수: 결과에 적힌 수가 파일 어딘가에 저장되어 있는지 본다.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import re
import unicodedata
import zipfile

from app.format_readers.ooxml import main_part, q, read_part, read_rels, typed_target
from app.witness import Report, Tally
from app.witness.rows import APART, CONFLICTS, judge_rows, key, line_key, resettle, result_rows, Row, tables, wrong_cells

MATH = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_SYMBOL_FONT = re.compile(r"wingdings|webdings|symbol|marlett|zapf ?dingbats", re.I)
_VALUE = re.compile(r"\d[\d.,]*\d")
_WHITE = re.compile(r"^(?:FFFFFF|[Ff]{6})$")
_PLACES = 20                 # 한 문서에서 알리는 빠진 글의 수


@dataclass
class Text:
    """이어진 글 하나(문단·칸). 기호 글꼴이나 수식처럼 글자로 견줄 수 없는 것이 끼면 조각을 나눈다."""
    pieces: list[str] = field(default_factory=lambda: [""])
    unsure: bool = False                     # 보일지 정할 수 없는 글이 섞였다(숨김 서식·흰 글자·변경 추적)
    tinted: bool = False                     # 글자색을 따로 정한 글이 있다. 칠한 바탕 위에서는 보일지 정할 수 없다

    def add(self, text: str) -> None:
        self.pieces[-1] += text

    def cut(self) -> None:
        self.pieces.append("")

    @property
    def whole(self) -> str:
        return " ".join(self.pieces)


@dataclass
class Styles:
    """Word 스타일 가운데 글이 보일지·어떻게 보일지에 영향을 주는 것의 이름."""
    hidden: set[str] = field(default_factory=set)
    raised: set[str] = field(default_factory=set)        # 첨자
    listed: set[str] = field(default_factory=set)        # 자동 번호
    faint: set[str] = field(default_factory=set)         # 흰 글자


@dataclass
class Part:
    """본문이나 슬라이드 하나에서 읽은 글과 표."""
    styles: Styles = field(default_factory=Styles)
    texts: list[Text] = field(default_factory=list)
    paragraphs: list[Text] = field(default_factory=list)
    tables: list[list[Row]] = field(default_factory=list)
    ground: str = ""                                     # 슬라이드 바탕에 칠한 색


def _on(node) -> bool:
    return node is not None and node.get(q("w", "val"), "1") not in ("0", "false", "off", "none")


# ---------------------------------------------------------------- Word

def _word_styles(archive, name: str) -> Styles:
    root = read_part(archive, typed_target(archive, name, "styles") or "word/styles.xml")
    nodes = {node.get(q("w", "styleId"), ""): node for node in (root.iter(q("w", "style")) if root is not None else ())}
    out = Styles()
    for style, node in nodes.items():
        seen = set()
        while node is not None and node.get(q("w", "styleId")) not in seen:         # 물려받은 서식까지
            seen.add(node.get(q("w", "styleId")))
            if _on(node.find(f"{q('w', 'rPr')}/{q('w', 'vanish')}")):
                out.hidden.add(style)
            if any(node.find(f"{q('w', 'rPr')}/{q('w', tag)}") is not None for tag in ("vertAlign", "position")):
                out.raised.add(style)
            if node.find(f"{q('w', 'pPr')}/{q('w', 'numPr')}") is not None:
                out.listed.add(style)
            if (color := node.find(f"{q('w', 'rPr')}/{q('w', 'color')}")) is not None and _pale(color):
                out.faint.add(style)
            parent = node.find(q("w", "basedOn"))
            node = nodes.get(parent.get(q("w", "val"), "")) if parent is not None else None
    return out


def _pale(color) -> bool:
    return bool(_WHITE.match(color.get(q("w", "val"), ""))) or color.get(q("w", "themeColor"), "").startswith(("background", "light"))


def _filled(props) -> bool:
    """바탕을 칠했는지."""
    shade = props.find(q("w", "shd")) if props is not None else None
    return shade is not None and (shade.get(q("w", "fill"), "auto").upper() not in ("AUTO", "FFFFFF") or shade.get(q("w", "val"), "clear") not in ("clear", "nil")
                                  or any(name.endswith("themeFill") for name in shade.attrib))


def _word_run(run, out: Text, styles: Styles) -> None:
    props = run.find(q("w", "rPr"))
    if props is not None:
        color, fonts, style = props.find(q("w", "color")), props.find(q("w", "rFonts")), props.find(q("w", "rStyle"))
        named = style.get(q("w", "val"), "") if style is not None else ""
        if _on(props.find(q("w", "vanish"))) or named in styles.hidden or _on(props.find(q("w", "webHidden"))) and props.find(q("w", "webHidden")) is not None:
            out.unsure = True
            return
        if named in styles.raised or props.find(q("w", "vertAlign")) is not None or props.find(q("w", "position")) is not None:
            out.cut()                        # 첨자는 결과에서 다른 글자(°·⁶)가 된다
            return
        out.tinted = out.tinted or color is not None and color.get(q("w", "val"), "auto") != "auto"
        if color is not None and (_filled(props) or props.find(q("w", "highlight")) is not None):
            out.unsure = True
        if color is not None and _pale(color) or color is None and named in styles.faint:
            out.unsure = True
        if fonts is not None and any(_SYMBOL_FONT.search(value) for value in fonts.attrib.values()):
            out.cut()
            return
    for child in run:
        if child.tag == q("w", "t"):
            out.add(child.text or "")
        elif child.tag in (q("w", "tab"), q("w", "br"), q("w", "cr")):
            out.add(" ")
        elif child.tag == q("w", "noBreakHyphen"):
            out.add("-")
        elif child.tag in (q("w", "sym"), q("w", "footnoteReference"), q("w", "endnoteReference")):
            out.cut()


def _word_text(node, out: Text, part: Part) -> None:
    """문단 안의 글. 글상자와 그 안의 표는 따로 읽는다."""
    for child in node:
        if child.tag == q("w", "r"):
            _word_run(child, out, part.styles)
            for box in _boxes(child):
                _word_blocks(box, part)
        elif child.tag in (q("w", "del"), q("w", "moveFrom")):
            out.unsure = True
        elif child.tag in (q("w", "ins"), q("w", "moveTo")):
            out.unsure = True
            _word_text(child, out, part)
        elif child.tag.startswith(MATH):
            out.cut()
        elif child.tag not in (q("w", "pPr"), q("w", "rPr")):
            _word_text(child, out, part)


def _boxes(node):
    """이 런에 든 글상자의 내용. 같은 글상자를 두 가지로 저장한 것은 앞의 것만 본다."""
    for child in node:
        if child.tag == q("mc", "Fallback"):
            continue
        if child.tag == q("w", "txbxContent"):
            yield child
        else:
            yield from _boxes(child)


def _word_blocks(holder, part: Part) -> None:
    for child in holder:
        if child.tag == q("w", "p"):
            text = Text()
            _word_text(child, text, part)
            props = child.find(q("w", "pPr"))
            style = props.find(q("w", "pStyle")) if props is not None else None
            if props is not None and (any(props.find(f"{q('w', 'rPr')}/{q('w', tag)}") is not None for tag in ("ins", "del")) or _filled(props) and text.tinted) \
                    or style is not None and style.get(q("w", "val")) in part.styles.hidden | part.styles.faint:
                text.unsure = True
            part.texts.append(text)
            part.paragraphs.append(text)
        elif child.tag == q("w", "tbl"):
            _word_table(child, part)
        elif child.tag == q("mc", "AlternateContent"):
            choice = child.find(q("mc", "Choice"))
            _word_blocks(choice if choice is not None else child, part)
        elif child.tag not in (q("w", "sectPr"), q("w", "tblPr"), q("w", "tcPr"), q("w", "sdtPr")):
            _word_blocks(child, part)


def _direct(node, tag: str):
    """바로 아래의 요소. 내용 컨트롤로 감싼 것까지 본다."""
    for child in node:
        if child.tag == tag:
            yield child
        elif child.tag in (q("w", "sdt"), q("w", "sdtContent"), q("w", "customXml")):
            yield from _direct(child, tag)


def _word_table(table, part: Part) -> None:
    held: list[list[tuple[int, str, str, bool]]] = []         # 행마다 (시작 열, 글, 세로 병합: '' · restart · continue, 글자로 견줄 수 없는지)
    for tr in _direct(table, q("w", "tr")):
        props = tr.find(q("w", "trPr"))
        tracked = props is not None and any(props.find(q("w", name)) is not None for name in ("ins", "del", "hidden"))
        before = props.find(q("w", "gridBefore")) if props is not None else None
        at = int(before.get(q("w", "val")) or 0) if before is not None else 0
        row = []
        for tc in _direct(tr, q("w", "tc")):
            props = tc.find(q("w", "tcPr"))
            merge = props.find(q("w", "vMerge")) if props is not None else None
            span = props.find(q("w", "gridSpan")) if props is not None else None
            inner = Part(part.styles)
            _word_blocks(tc, inner)
            for text in inner.texts:
                text.unsure = text.unsure or tracked or text.tinted and _filled(props)
            doubt = tracked or bool(inner.tables) or any(text.unsure or len(text.pieces) > 1 for text in inner.texts) or _numbered(tc, part.styles)
            part.tables += inner.tables
            part.texts += inner.texts
            row.append((at, key("".join(text.whole for text in inner.texts)), "" if merge is None else merge.get(q("w", "val")) or "continue", doubt))
            at += int(span.get(q("w", "val")) or 1) if span is not None else 1
        held.append(row)
    part.tables.append(_rows(held))


def _numbered(cell, styles: Styles) -> bool:
    """자동 번호가 붙는 문단이 든 칸인지. 결과에는 저장된 글 앞에 번호가 온다."""
    return any(props.find(q("w", "numPr")) is not None or (style := props.find(q("w", "pStyle"))) is not None and style.get(q("w", "val")) in styles.listed for props in cell.iter(q("w", "pPr")))


def _rows(held: list[list[tuple[int, str, str, bool]]]) -> list[Row]:
    """세로로 병합한 칸은 이어지는 행마다 그 글이 있는 것으로 본다(결과가 행마다 되풀이해 적는다). 바로 위에서 이어지지 않는 병합은 그 칸이 시작이다."""
    rows, above = [], {}
    for index, row in enumerate(held):
        slots, cells, spans, merged, unsure = [], [], [], {}, False
        for at, text, merge, doubt in row:
            if merge == "continue" and at in above:
                text, doubt = above[at]
            if merge:
                merged[at] = text, doubt
            unsure = unsure or doubt
            if text:
                slots.append((at, text))
                (spans if merge else cells).append(text)
        above = merged
        rows.append(Row(cells, spans, index, index + 1, slots, unsure, [at for at, *_ in row]))
    return rows


def _word(archive, evidence: dict):
    name = main_part(archive, set(archive.namelist())) or "word/document.xml"
    root = read_part(archive, name)
    body = root.find(q("w", "body")) if root is not None else None
    part = Part(_word_styles(archive, name))
    if body is not None:
        _word_blocks(body, part)
        rels = read_rels(archive, name)
        for kind in ("footnote", "endnote"):
            used = {ref.get(q("w", "id")) for ref in body.iter(q("w", f"{kind}Reference"))}
            holder = next((read_part(archive, target) for target in rels.values() if target.rsplit("/", 1)[-1] == f"{kind}s.xml"), None) if used else None
            for note in holder if holder is not None else ():
                if note.get(q("w", "id")) in used:
                    _word_blocks(note, part)
    yield None, part


# ---------------------------------------------------------------- 발표 파일

def _fill(props) -> str:
    """칠한 색. 정할 수 없으면 빈 글."""
    fill = props.find(q("a", "solidFill")) if props is not None else None
    return next((node.get("val", "").upper() for node in fill), "") if fill is not None else ""


def _slide_text(body, ground: str = "") -> list[Text]:
    """ground: 글 뒤에 칠한 색. 글자색이 이와 같으면 보일지 정할 수 없다."""
    out = []
    for paragraph in body.iter(q("a", "p")):
        text = Text()
        for run in paragraph:
            if run.tag == q("a", "br"):
                text.add(" ")
            elif run.tag in (q("a", "r"), q("a", "fld")):
                props = run.find(q("a", "rPr"))
                fonts = [node.get("typeface", "") for node in props if node.tag in (q("a", "latin"), q("a", "sym"), q("a", "ea"))] if props is not None else []
                if any(_SYMBOL_FONT.search(name) for name in fonts):
                    text.cut()
                    continue
                if props is not None and props.get("baseline", "0") != "0":
                    text.cut()               # 첨자는 결과에서 다른 글자(°·⁶)가 된다
                    continue
                if (ink := _fill(props)) and ink in ("FFFFFF", "BG1", "LT1", ground):
                    text.unsure = True
                text.add("".join(node.text or "" for node in run.findall(q("a", "t"))))
            elif run.tag not in (q("a", "pPr"), q("a", "endParaRPr")):
                text.cut()
        out.append(text)
    return out


def _place(node, props: str, move) -> tuple[float, float, float, float] | None:
    """도형의 자리(왼쪽, 위, 오른쪽, 아래). 슬라이드에 적혀 있지 않으면 None."""
    frame = node.find(f"{q('p', props)}/{q('a', 'xfrm')}")
    frame = node.find(q("p", "xfrm")) if frame is None else frame
    spot, size = (frame.find(q("a", "off")), frame.find(q("a", "ext"))) if frame is not None else (None, None)
    if spot is None or size is None:
        return None
    left, top, width, height = (float(value) for value in (spot.get("x", 0), spot.get("y", 0), size.get("cx", 0), size.get("cy", 0)))
    (x, y), (right, bottom) = move(left, top), move(left + width, top + height)
    return x, y, right, bottom


def _inner(node, move):
    """묶음 안의 자리를 슬라이드의 자리로."""
    frame = node.find(f"{q('p', 'grpSpPr')}/{q('a', 'xfrm')}")
    marks = [frame.find(q("a", name)) for name in ("off", "ext", "chOff", "chExt")] if frame is not None else [None]
    if any(mark is None for mark in marks):
        return move
    x, y, cx, cy = (float(marks[k].get(name, 0)) for k, name in ((0, "x"), (0, "y"), (2, "x"), (2, "y")))
    wide, high = (float(marks[1].get(name, 0)) / max(1.0, float(marks[3].get(name, 1))) for name in ("cx", "cy"))
    return lambda left, top: move(x + (left - cx) * wide, y + (top - cy) * high)


def _hide_covered(shapes: list[tuple]) -> None:
    """뒤에 그린 도형이나 그림이 거의 다 덮은 글은 보일지 정할 수 없다. 덮은 것이 비치는지는 가리지 않는다."""
    for at, (box, texts, _) in enumerate(shapes):
        area = (box[2] - box[0]) * (box[3] - box[1]) if box else 0
        if texts and area and any(cover and filled and max(0.0, min(box[2], cover[2]) - max(box[0], cover[0])) * max(0.0, min(box[3], cover[3]) - max(box[1], cover[1])) > 0.5 * area
                                  for cover, _, filled in shapes[at + 1:]):
            for text in texts:
                text.unsure = True


def _slide_shapes(tree, part: Part, shapes: list[tuple], move=lambda left, top: (left, top)) -> None:
    """shapes에는 그린 차례대로 (자리, 글, 칠했는지)를 모은다."""
    for node in tree:
        name = node.tag.rsplit("}", 1)[-1]
        if node.tag == q("mc", "AlternateContent"):
            choice = node.find(q("mc", "Choice"))
            _slide_shapes(choice if choice is not None else node, part, shapes, move)
            continue
        props = next((child for holder in node if holder.tag.endswith("Pr") for child in holder if child.tag == q("p", "cNvPr")), None)
        if props is not None and props.get("hidden") in ("1", "true"):
            continue
        if name == "grpSp":
            _slide_shapes(node, part, shapes, _inner(node, move))
        elif name == "pic":
            shapes.append((_place(node, "spPr", move), [], True))
        elif name == "sp":
            body = node.find(q("p", "txBody"))
            texts = _slide_text(body, _fill(node.find(q("p", "spPr"))) or part.ground) if body is not None else []
            shapes.append((_place(node, "spPr", move), texts, node.find(f"{q('p', 'spPr')}/{q('a', 'noFill')}") is None))
            kind = node.find(f"{q('p', 'nvSpPr')}/{q('p', 'nvPr')}/{q('p', 'ph')}")
            if kind is None or kind.get("type") not in ("ftr", "dt", "sldNum"):
                part.texts += texts
                part.paragraphs += texts
        elif name == "graphicFrame" and (table := node.find(f".//{q('a', 'tbl')}")) is not None:
            held = []
            for tr in table.findall(q("a", "tr")):
                row = []
                for at, tc in enumerate(tr.findall(q("a", "tc"))):
                    if tc.get("hMerge") in ("1", "true"):
                        continue
                    body = tc.find(q("a", "txBody"))
                    texts = _slide_text(body, _fill(tc.find(q("a", "tcPr")))) if body is not None else []
                    doubt = any(text.unsure or len(text.pieces) > 1 for text in texts)
                    part.texts += texts
                    merge = "continue" if tc.get("vMerge") in ("1", "true") else "restart" if tc.get("rowSpan", "1") != "1" else ""
                    row.append((at, key("".join(text.whole for text in texts)), merge, doubt))
                held.append(row)
            part.tables.append(_rows(held))


def _slides(archive, evidence: dict):
    name = main_part(archive, set(archive.namelist())) or "ppt/presentation.xml"
    root, rels = read_part(archive, name), read_rels(archive, name)
    order = root.find(q("p", "sldIdLst")) if root is not None else None
    for number, entry in enumerate(order if order is not None else (), 1):
        slide = read_part(archive, rels.get(entry.get(q("r", "id"))) or "")
        part = Part()
        if slide is not None and slide.get("show") not in ("0", "false"):
            part.ground = _fill(slide.find(f"{q('p', 'cSld')}/{q('p', 'bg')}/{q('p', 'bgPr')}"))
            tree = slide.find(f"{q('p', 'cSld')}/{q('p', 'spTree')}")
            shapes: list[tuple] = []
            _slide_shapes(tree if tree is not None else (), part, shapes)
            _hide_covered(shapes)
        yield f"p{number}", part


# ---------------------------------------------------------------- 견주기

def inspect(path, source, view, evidence: dict) -> Report:
    texts = Tally("raw_words", "저장된 글", "raw_xml", "", "낱말")
    tables = Tally("raw_tables", "저장된 표의 행·열", "raw_xml", "", "칸")
    values = Tally("result_values", "결과에 적힌 수", "raw_xml", "", "개")
    paired = Tally("paragraph_values", "문단별 항목과 수", "raw_xml", "", "문단")
    report = Report(tallies=[tables, texts, values, paired])
    with zipfile.ZipFile(path) as archive:
        everything = _everything(archive)
        for unit_key, part in (_word if source.format in ("DOCX", "DOCM") else _slides)(archive, evidence or {}):
            unit = source.unit(unit_key or "body")
            if unit is None or unit.kind in ("hidden", "empty"):
                continue
            lines = view.regions.get(unit.key) if unit_key and view.located else sorted(view.plain)
            report.findings += _check_pairs(part, unit, view, lines if not unit_key or view.located else None, paired)
            if lines is None:
                texts.skip("결과의 위치 없음", sum(len(text.whole.split()) for text in part.texts))
                continue
            report.findings += _check_words(part, unit, view, lines, texts)
            report.findings += _check_tables(part, unit, view, lines, tables)
            report.findings += _check_copies(part, unit, view, lines, values)
    report.findings += _check_values(everything, source, view, values)
    return report


def _measurement(text: str) -> tuple[tuple[str, str], str] | None:
    match = re.fullmatch(r"(\D+?)([+-]?\d+(?:\.\d+)?)(\D*)", unicodedata.normalize("NFKC", text).replace("−", "-"))
    if match and sum(map(str.isalpha, match[1])) >= 2:
        return ("".join(match[1].split()), "".join(match[3].split())), match[2]
    return None


def _check_pairs(part: Part, unit, view, lines: list[int] | None, tally: Tally) -> list[dict]:
    """숫자를 뺀 글이 같은 두 문단을 짝지어, 서로 다른 항목의 수가 바뀌었는지 본다."""
    from app.verify_rules import finding
    stored, shown = defaultdict(list), defaultdict(list)
    for text in part.paragraphs:
        if pair := _measurement(text.whole):
            stored[pair[0]].append((pair[1], text))
    if not stored:
        return []
    for n in lines or ():
        if n in view.supplement or view.raw[n - 1].lstrip().startswith(("|", "> ")):
            continue
        if (pair := _measurement(view.plain[n])) and pair[0] in stored:
            shown[pair[0]].append((pair[1], n))
    changed = []
    for label, entries in stored.items():
        if len(entries) != 1 or len(shown[label]) != 1:
            tally.skip("같은 항목이 여러 번 나옴" if len(entries) > 1 or shown[label] else "결과에서 문단을 찾지 못함", len(entries))
            continue
        (original, text), (actual, n) = entries[0], shown[label][0]
        if text.unsure or len(text.pieces) > 1:
            tally.skip("보일지 정할 수 없는 글이나 기호가 있는 문단")
        elif original == actual:
            tally.agreed += 1
        else:
            changed.append((original, actual, n, text.whole))
    out = []
    exchanges = Counter((original, actual) for original, actual, _, _ in changed)
    for original, actual, n, sentence in changed:
        if exchanges[original, actual] != 1 or exchanges[actual, original] != 1:
            tally.skip("다른 항목과 수가 바뀌었는지 확인 못 함")
            continue
        tally.conflict += 1
        out.append(finding(unit, "high", "value_swapped", f"이 항목에 저장된 수는 ‘{original}’인데 결과에는 ‘{actual}’이 있습니다. 다른 항목과 값이 바뀌었는지 확인하세요.",
                           ref=f"{unit.label} 문단", line=n, source=sentence[:300], source_hit=original, result=view.text_at(n), result_hit=actual))
    return out


def _everything(archive) -> str:
    """파일 안의 모든 글(차트·메모·머리말·숨은 글 포함). 결과의 수가 이 가운데 없으면 만들어진 수다."""
    out, kept = [], []                  # 저장된 차례의 모든 글, 그 가운데 변경 추적으로 지운 글을 뺀 것
    for name in archive.namelist():
        if name.endswith((".xml", ".rels", ".vml")) and (root := read_part(archive, name)) is not None:
            for node in root.iter():
                if node.text and node.text.strip():
                    out.append(node.text)
                    if node.tag != q("w", "delText"):
                        kept.append(node.text)
                out += [value for value in node.attrib.values() if any(map(str.isdigit, value))] if name.endswith(".rels") else []
    return unicodedata.normalize("NFKC", "".join(out) + "\n" + "".join(kept)).replace(",", "").replace(".", "")


def _words(part: Part) -> tuple[Counter, Counter]:
    """(견줄 낱말, 보일지 정할 수 없는 글의 낱말)."""
    sure, unsure = Counter(), Counter()
    for text in part.texts:
        for piece in text.pieces:
            (unsure if text.unsure else sure).update(name for word in piece.split() if (name := key(word)))
    return sure, unsure


def _check_words(part: Part, unit, view, lines: list[int], tally: Tally) -> list[dict]:
    from app.verify_rules import finding
    sure, unsure = _words(part)
    whole = "\n".join(line_key(view, n) for n in lines)
    stored, doubtful = ("\n".join("\n".join([name] * count) for name, count in words.items()) for words in (sure + unsure, unsure))
    out, short = [], set()
    for name, count in sorted((sure + unsure).items(), key=lambda item: -len(item[0])):
        need, held = stored.count(name), whole.count(name)
        if held >= need or name in short:
            tally.agreed += count
            continue
        maybe = min(count, need - held, doubtful.count(name))       # 빠진 만큼은 보이지 않는 글이었을 수 있다
        if maybe:
            tally.skip("보일지 정할 수 없는 글", maybe)
        lost = min(count - maybe, need - held - maybe)
        if not lost:
            tally.agreed += count - maybe
            continue
        tally.conflict += lost
        tally.agreed += count - maybe - lost
        short.update(other for other in sure if len(other) < len(name) and other in name and stored.count(other) - whole.count(other) <= (need - held) * name.count(other))
        if len(out) < _PLACES:
            text = next((text.whole.strip() for text in part.texts if not text.unsure and any(key(word) == name for word in text.whole.split())), name)
            out.append(finding(unit, "high" if any(map(str.isdigit, name)) else "medium", "part_missing",
                               f"파일에 저장된 '{name}'이(가) 결과에 {'없습니다' if not held else f'{held}번 있는데 파일에는 {need}번 있습니다'}. 화면에 보이는 글이면 결과에서 빠진 것입니다.",
                               ref=f"{unit.label} 글", source=text[:300], source_hit=name))
    return out


def _check_tables(part: Part, unit, view, lines: list[int], tally: Tally) -> list[dict]:
    from app.verify_rules import finding
    result, used, out = result_rows(view, lines), set(), []
    shown_tables = tables(view.raw, result)
    for table in part.tables:
        rows = [row for row in table if row.cells]
        count = sum(len(row.cells) for row in rows)
        if len(rows) < 2 or max(len(row.slots) for row in rows) < 2:
            continue
        if not result:
            tally.skip("결과에 표 없음", count)
            continue
        judged = judge_rows(rows, result, used)
        for slip in resettle(table, judged, shown_tables):
            tally.conflict += 1
            out.append(finding(unit, "high" if any(map(str.isdigit, "".join(slip.shown))) else "medium", "grid_conflict", CONFLICTS[slip.verdict].format(hit=slip.hit) + " 파일에 저장된 행과 열로 견준 것입니다.",
                               ref=f"{unit.label} 표", line=slip.line, source=" | ".join(slip.shown)[:300], source_hit=next(filter(None, slip.shown))[:60], result=view.text_at(slip.line)))
        for row, verdict, at, hit in judged:
            if verdict == "same":
                tally.agreed += len(row.cells)
                continue
            if verdict == "unsure" or row.unsure:
                tally.skip("견줄 수 없는 글이 든 행" if row.unsure else hit, len(row.cells))
                continue
            wrong = wrong_cells(row, verdict, at, result)
            tally.conflict += wrong
            tally.agreed += len(row.cells) - wrong
            shown = " | ".join(text for _, text in row.slots)
            out.append(finding(unit, "high" if any(map(str.isdigit, hit or shown)) else "medium", "grid_conflict", CONFLICTS[verdict].format(hit=hit) + " 파일에 저장된 행과 열로 견준 것입니다.",
                               ref=f"{unit.label} 표", line=at, source=shown[:300], source_hit=(hit or row.cells[0])[:60], result=view.text_at(at) if at else ""))
    return out


def _check_copies(part: Part, unit, view, lines: list[int], tally: Tally) -> list[dict]:
    """파일에 저장된 횟수보다 여러 번 적은 줄·행과, 한 수를 둘로 나눠 적은 곳."""
    from app.verify_rules import finding
    texts = "\n".join(key(text.whole) for text in part.texts)
    rows = Counter(tuple(text for _, text in row.slots) for table in part.tables for row in table)
    doubtful = any(row.unsure for table in part.tables for row in table)        # 글자로 견줄 수 없는 칸이 있으면 같은 행의 수를 믿지 않는다
    groups = {group for text in part.texts for group in re.findall(r"\d+", unicodedata.normalize("NFKC", text.whole))}
    shown_rows, shown_lines = Counter(), Counter()
    columns = {row.line: tuple(row.cells) for row in result_rows(view, lines)}
    out = []

    def wrong(n: int, message: str, hit: str) -> None:
        tally.conflict += 1
        out.append(finding(unit, "high", "not_drawn", message + " 원본에서 확인하세요.", ref=f"{unit.label} 글", line=n, result=view.text_at(n), result_hit=hit[:60]))

    for n in lines:
        if n in view.supplement:
            continue
        if n in columns:
            cells = columns[n]
            shown_rows[cells] += 1
            if len(cells) >= 2 and 0 < rows[cells] < shown_rows[cells] and not doubtful:
                wrong(n, f"파일에 {rows[cells]}번 저장된 표의 행이 결과에는 {shown_rows[cells]}번 있습니다.", view.text_at(n))
        elif len(name := key(view.plain[n])) >= 8:
            shown_lines[name] += 1
            if 0 < texts.count(name) < shown_lines[name]:
                wrong(n, f"파일에 {texts.count(name)}번 저장된 줄이 결과에는 {shown_lines[name]}번 있습니다.", view.text_at(n))
        for apart in APART.findall(unicodedata.normalize("NFKC", view.plain[n])):
            if "".join(apart.split()) in groups and not all(piece in groups for piece in apart.split()):
                wrong(n, f"파일에는 '{''.join(apart.split())}'이(가) 한 수로 저장되어 있는데 결과에는 '{apart}'(으)로 나뉘어 있습니다.", apart)
    return out


def _check_values(everything: str, source, view, tally: Tally) -> list[dict]:
    from app.verify_rules import finding
    from app.verify_rules.normalize import PICTURE_LABEL, SUPPLEMENT_OCR
    out = []
    for n, plain in view.plain.items():
        raw = view.raw[n - 1]
        if PICTURE_LABEL in raw or SUPPLEMENT_OCR in raw or "[도형 그림 글자" in raw or raw.lstrip().startswith(("<!--", "> ")):
            continue
        for value in _VALUE.findall(re.sub(r"^\s*(?:[#>\-*+]+\s*)*\(?(?:제\s*)?[\d.\-]+[.)조장절항]?\s", "", unicodedata.normalize("NFKC", plain))):
            if value.replace(",", "").replace(".", "") in everything:
                tally.agreed += 1
                continue
            tally.conflict += 1
            if len(out) < _PLACES:
                out.append(finding(view.unit_of_line(n), "high", "not_drawn", f"결과의 수 '{value}'이(가) 원본 파일 어디에도 저장되어 있지 않습니다. 다르게 읽었는지 원본에서 확인하세요.",
                                   ref="결과의 수", line=n, result=view.text_at(n), result_hit=value))
    return out
