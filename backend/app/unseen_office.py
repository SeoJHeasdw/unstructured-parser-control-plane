"""Office 문서에서 바탕과 같은 색이라 화면에 보이지 않는 글(흰 바탕의 흰 글자 등)을 지운 사본.

파서와 원본 글자가 같은 사본을 읽는다. 글자색과 바탕색이 모두 파일에 분명히 적혀 있을 때만 지운다: 그림·도형 위, 표 스타일이 칠한 칸,
조건부 서식이 걸린 칸처럼 바탕을 정할 수 없는 글은 남긴다.
"""
from __future__ import annotations

from copy import copy
import html
from pathlib import Path
import re
import shutil
import zipfile

from app.format_readers.ooxml import main_part, q, read_part, read_rels, transitional
from app.format_readers.word_flow import RunStyles, _painted, read_styles
from app.notices import notice

FAINT = 8               # 두 색의 채널 차이(0~255)가 모두 이 이하면 구별되지 않는다
WHITE = "FFFFFF"
EXAMPLES = 50
_HEX = re.compile(r"#?([0-9A-Fa-f]{6})")
_HIGHLIGHT = {"black": "000000", "white": WHITE, "yellow": "FFFF00", "green": "00FF00", "cyan": "00FFFF", "magenta": "FF00FF", "blue": "0000FF", "red": "FF0000",
              "darkBlue": "000080", "darkCyan": "008080", "darkGreen": "008000", "darkMagenta": "800080", "darkRed": "800000", "darkYellow": "808000",
              "darkGray": "808080", "lightGray": "C0C0C0"}
# 칠하지 않는 표 스타일: '스타일 없음, 눈금 없음'과 '스타일 없음, 표 눈금'
_PLAIN_TABLES = {"{2D5ABB26-0587-4C30-8999-92F81FD0307C}", "{5940675A-B579-460E-94D1-54222C63F5DA}"}


def _same(a: str | None, b: str | None) -> bool:
    left, right = (_HEX.fullmatch(value or "") for value in (a, b))
    return bool(left and right) and all(abs(int(left[1][i:i + 2], 16) - int(right[1][i:i + 2], 16)) <= FAINT for i in (0, 2, 4))


def unseen_copy(source: Path, target: Path, extension: str) -> list[dict]:
    """보이지 않는 글을 지운 사본을 target에 쓰고 [{'where', 'text'}]를 돌려준다. 지울 것이 없으면 []이고 사본을 만들지 않는다."""
    reader = {"DOCX": _word, "DOCM": _word, "PPTX": _slides, "PPTM": _slides, "XLSX": _workbook, "XLSM": _workbook}.get(extension.upper())
    if reader is None:
        return []
    with zipfile.ZipFile(source) as archive:
        found: list[dict] = []
        changed = reader(archive, found)
        if not found:
            return []
        with zipfile.ZipFile(target, "w") as out:
            for info in archive.infolist():
                if info.filename in changed:
                    out.writestr(copy(info), changed[info.filename])
                else:
                    with archive.open(info) as part, out.open(copy(info), "w") as destination:
                        shutil.copyfileobj(part, destination, length=256 * 1024)
    return found


def unseen_warning(found: list[dict]) -> str:
    listed = "; ".join((f"{item['where']} " if item["where"] else "") + f"'{item['text'][:60]}'" for item in found[:5]) + (f" 외 {len(found) - 5}곳" if len(found) > 5 else "")
    return notice("other", f"글자색이 바탕과 같아 화면에 보이지 않는 글 {len(found)}곳을 결과에서 뺐습니다: {listed}. 넣어야 하면 파싱 옵션 "
                  "'Office 흰 글자(바탕과 같은 색)'를 '넣기'로 바꿔 다시 파싱하세요.")


def _tree(data: bytes):
    """이름공간 접두사를 지켜 다시 쓸 수 있는 XML. 읽을 수 없거나 lxml이 없으면 None."""
    if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data:
        return None
    try:
        from lxml import etree
    except ImportError:
        return None
    try:
        return etree.fromstring(transitional(data), etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
    except etree.XMLSyntaxError:
        return None


def _written(root) -> bytes:
    from lxml import etree
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)


# ---------------------------------------------------------------- Word

def _shade(node) -> str | None:
    return _painted(node) if node is not None else None


def _painted_styles(archive: zipfile.ZipFile) -> set[str]:
    """칸을 칠하는 표 스타일(물려받은 것 포함)."""
    root = read_part(archive, "word/styles.xml")
    own, based = set(), {}
    for style in root.iter(q("w", "style")) if root is not None else ():
        if style.get(q("w", "type")) == "table":
            key, base = style.get(q("w", "styleId")) or "", style.find(q("w", "basedOn"))
            based[key] = base.get(q("w", "val")) if base is not None else None
            if any(_shade(node) for node in style.iter(q("w", "shd"))):
                own.add(key)
    painted = set()
    for key in based:
        name, seen = key, set()
        while name and name not in seen:
            seen.add(name)
            if name in own:
                painted.add(key)
                break
            name = based.get(name)
    return painted


def _word_ground(run, props, look: str | None, paragraph_style: str | None, styles: RunStyles, painted: set[str]) -> str:
    """글자 뒤에 칠한 색. 아무것도 칠하지 않았으면 흰 종이, 정할 수 없으면 '?'."""
    mark = props.find(q("w", "highlight")) if props is not None else None
    if mark is not None and mark.get(q("w", "val")) not in (None, "none"):
        return _HIGHLIGHT.get(mark.get(q("w", "val")), "?")
    shade = _shade(props.find(q("w", "shd")) if props is not None else None) or styles.value("shade", look, paragraph_style)
    if shade:
        return shade
    for node in run.iterancestors():
        if node.tag == q("w", "p"):
            shade = _shade(node.find(f"{q('w', 'pPr')}/{q('w', 'shd')}")) or styles.value("ground", None, paragraph_style)
        elif node.tag == q("w", "tc"):
            shade = _shade(node.find(f"{q('w', 'tcPr')}/{q('w', 'shd')}"))
        elif node.tag == q("w", "tbl"):
            style = node.find(f"{q('w', 'tblPr')}/{q('w', 'tblStyle')}")
            shade = _shade(node.find(f"{q('w', 'tblPr')}/{q('w', 'shd')}")) or ("?" if style is not None and style.get(q("w", "val")) in painted else None)
        elif node.tag == q("w", "txbxContent"):
            return "?"
        if shade:
            return shade
    return WHITE


def _word(archive: zipfile.ZipFile, found: list[dict]) -> dict[str, bytes]:
    parts = {name: archive.read(name) for name in archive.namelist() if re.fullmatch(r"word/(?:document|header\d*|footer\d*|footnotes|endnotes|comments)\.xml", name)}
    if main := main_part(archive, set(archive.namelist())):
        parts.setdefault(main, archive.read(main))
    styles, painted = read_styles(archive), _painted_styles(archive)
    page = re.search(rb'<w:background\b[^>]*\bw:color="([0-9A-Fa-f]{6})"', parts.get(main or "", b""))
    unknown = page is not None and page[1].upper() != b"FFFFFF" or any(re.search(rb'\bbehindDoc="(?:1|true)"', data) for data in parts.values())
    changed = {}
    for name, data in parts.items():
        root = _tree(data) if b"w:color" in data or styles.colored else None
        if root is None:
            continue
        hits = []
        for run in root.iter(q("w", "r")):
            texts = [node for node in run if node.tag in (q("w", "t"), q("w", "sym"), q("w", "noBreakHyphen"))]
            shown = "".join(node.text or "" if node.tag == q("w", "t") else "-" for node in texts)
            if not shown.strip():
                continue
            props = run.find(q("w", "rPr"))
            color = props.find(q("w", "color")) if props is not None else None
            look = props.find(q("w", "rStyle")) if props is not None else None
            look = look.get(q("w", "val")) if look is not None else None
            paragraph = next(run.iterancestors(q("w", "p")), None)
            style = paragraph.find(f"{q('w', 'pPr')}/{q('w', 'pStyle')}") if paragraph is not None else None
            style = style.get(q("w", "val")) if style is not None else None
            ink = color.get(q("w", "val")) if color is not None else styles.value("color", look, style)
            if not ink or ink == "auto":
                continue
            ground = _word_ground(run, props, look, style, styles, painted)
            if not _same(ink, ground) or ground == WHITE and unknown:
                continue
            for node in texts:
                run.remove(node)
            if hits and hits[-1][0] is paragraph:
                hits[-1][1] += shown
            else:
                hits.append([paragraph, shown])
        if hits:
            found += [{"where": "", "text": " ".join(text.split())} for _, text in hits]
            changed[name] = _written(root)
    return changed


# ---------------------------------------------------------------- Excel

_CELL = re.compile(rb'<((?:\w+:)?)c\b((?:[^>]*[^/>])?)>(.*?)</\1c>', re.S)


def _workbook(archive: zipfile.ZipFile, found: list[dict]) -> dict[str, bytes]:
    from app.xlsx_layout import cell_ref, sheet_parts
    from app.office_colors import read_palette
    try:
        from openpyxl.styles.colors import COLOR_INDEX
    except ImportError:
        return {}
    from app.format_readers.ooxml import typed_target
    root = read_part(archive, typed_target(archive, "xl/workbook.xml", "styles") or "xl/styles.xml")
    if root is None:
        return {}
    palette = read_palette(archive, [node.get("rgb", "") for node in root.iterfind(f".//{q('x', 'indexedColors')}/{q('x', 'rgbColor')}")] or list(COLOR_INDEX))

    def part(name: str) -> list:
        block = root.find(q("x", name))
        return list(block) if block is not None else []

    def ground(fill) -> str:
        pattern = fill.find(q("x", "patternFill"))
        if pattern is None:
            return "?"
        kind = pattern.get("patternType") or "none"
        return WHITE if kind == "none" else palette.attrs(pattern.find(q("x", "fgColor"))) or "?" if kind == "solid" else "?"

    inks = [palette.attrs(font.find(q("x", "color"))) for font in part("fonts")]
    grounds = [ground(fill) for fill in part("fills")]
    from app.xlsx_numfmt import BRACKET_COLOR, render
    from openpyxl.styles.numbers import BUILTIN_FORMATS
    codes = BUILTIN_FORMATS | {int(node.get("numFmtId", "0") or 0): node.get("formatCode") or "" for node in part("numFmts")}
    back, blank = {}, set()     # 칸 서식 번호 → 바탕색, 글자가 보이지 않는 칸 서식
    tinted: dict[int, str] = {}  # 칸 서식 번호 → 글자색을 정하는 표시 형식([Red]0). 글꼴 색보다 이 색이 앞선다
    for number, form in enumerate(part("cellXfs")):
        font, fill = int(form.get("fontId", "0") or 0), int(form.get("fillId", "0") or 0)
        back[number] = grounds[fill] if fill < len(grounds) else "?"
        if font < len(inks) and _same(inks[font], back[number]):
            blank.add(number)
        if BRACKET_COLOR.search(code := codes.get(int(form.get("numFmtId", "0") or 0), "")):
            tinted[number] = code
    indexed = [node.get("rgb", "") for node in root.iterfind(f".//{q('x', 'indexedColors')}/{q('x', 'rgbColor')}")] or None

    def unseen(style: int, kind: str | None, value: str) -> bool:
        """이 칸의 값이 바탕과 같은 색으로 그려지는지. 표시 형식이 값에 따라 색을 정하면 그 색으로 본다."""
        code = tinted.get(style)
        if code is None or kind in ("b", "e"):
            return style in blank
        try:
            shown = render(value if kind in ("s", "str", "inlineStr") else float(value), code, indexed=indexed)
        except ValueError:
            return False
        return _same(shown.color, back.get(style)) if shown and shown.color else style in blank
    strings, texts = _shared(archive, palette)
    changed = {}
    for title, name in sheet_parts(archive):
        if name not in archive.namelist():
            continue
        data = transitional(archive.read(name))
        if not blank and not tinted and not strings and b"<is><r>" not in data or re.search(rb"<(?:\w+:)?picture\b", data):        # 바꿀 칸이 없거나 시트 배경에 그림이 있다
            continue
        boxes = _repainted(archive, name, data)

        def cell(match: re.Match) -> bytes:
            attrs = dict(re.findall(r'([\w:]+)="([^"]*)"', match[2].decode("utf-8", "replace")))
            style, place = int(attrs.get("s", "0") or 0), cell_ref(attrs.get("r", ""))
            value = re.search(rb"<(?:\w+:)?v\b[^>]*>(.*?)</(?:\w+:)?v>", match[3], re.S)
            shared = int(value[1]) if attrs.get("t") == "s" and value and value[1].strip().isdigit() else None
            pieces = strings.get(shared) if shared is not None else _runs(match[3], palette) if attrs.get("t") == "inlineStr" and not match[1] else None
            raw = texts.get(shared, "") if shared is not None else html.unescape(re.sub(r"<[^>]+>", "", (value[1] if value else match[3]).decode("utf-8", "replace")))
            lost = unseen(style, attrs.get("t"), raw) if raw.strip() else style in blank
            if place is None or not lost and pieces is None or any(top <= place[0] <= bottom and left <= place[1] <= right for left, top, right, bottom in boxes):
                return match[0]
            ground = back.get(style, "?")
            if pieces:
                kept = [text for text, ink in pieces if not (_same(ink, ground) if ink else lost)]
                gone = [text for text, ink in pieces if (_same(ink, ground) if ink else lost) and text.strip()]
            elif lost:
                kept = []
                gone = [raw] if raw.strip() else []
            else:
                return match[0]
            if not gone:
                return match[0]
            found.append({"where": f"{title}!{attrs['r']}", "text": " ".join("".join(gone).split())})
            prefix, head = match[1], re.sub(rb'\s+t="[^"]*"', b"", match[2])
            if not "".join(kept).strip():
                return b"<" + prefix + b"c" + head + b"/>"
            text = html.escape("".join(kept), quote=False).encode("utf-8")
            return (b"<" + prefix + b"c" + head + b' t="inlineStr"><' + prefix + b'is><' + prefix + b't xml:space="preserve">' + text
                    + b"</" + prefix + b"t></" + prefix + b"is></" + prefix + b"c>")

        before = len(found)
        written = _CELL.sub(cell, data)
        if len(found) > before:
            changed[name] = written
    return changed


def _pieces(item, palette) -> list[tuple[str, str | None]]:
    return [("".join(node.text or "" for node in run.findall(q("x", "t"))), palette.attrs(run.find(f"{q('x', 'rPr')}/{q('x', 'color')}")))
            for run in item.findall(q("x", "r"))]


def _runs(data: bytes, palette) -> list[tuple[str, str | None]] | None:
    """칸 안에 바로 적은 글의 묶음마다 (글, 색). 색을 따로 적은 묶음이 없으면 None."""
    from app.format_readers.ooxml import NS, read_xml
    root = read_xml(b'<c xmlns="' + NS["x"].encode("ascii") + b'">' + data + b"</c>")
    item = root.find(q("x", "is")) if root is not None else None
    pieces = _pieces(item, palette) if item is not None else []
    return pieces if any(ink for _, ink in pieces) else None


def _shared(archive: zipfile.ZipFile, palette) -> tuple[dict[int, list[tuple[str, str | None]]], dict[int, str]]:
    """(글자색을 따로 적은 묶음이 든 공유 문자열 → [(글, 색)], 공유 문자열 번호 → 글)."""
    from app.format_readers.ooxml import typed_target
    root = read_part(archive, typed_target(archive, "xl/workbook.xml", "sharedStrings") or "xl/sharedStrings.xml")
    colored, texts = {}, {}
    for number, item in enumerate(root.findall(q("x", "si")) if root is not None else ()):
        pieces = _pieces(item, palette)
        texts[number] = "".join(text for text, _ in pieces) or item.findtext(q("x", "t")) or ""
        if any(ink for _, ink in pieces):
            colored[number] = pieces
    return colored, texts


def _repainted(archive: zipfile.ZipFile, name: str, data: bytes) -> list[tuple[int, int, int, int]]:
    """조건부 서식이나 표 스타일이 색을 다시 칠할 수 있는 칸 범위(왼쪽, 위, 오른쪽, 아래)."""
    from openpyxl.utils import range_boundaries
    refs = [ref.decode("ascii", "ignore") for ref in re.findall(rb'<(?:\w+:)?conditionalFormatting\b[^>]*\bsqref="([^"]*)"', data)]
    refs += [ref.decode("ascii", "ignore") for ref in re.findall(rb"<xm:sqref>([^<]*)</xm:sqref>", data)]
    for target in read_rels(archive, name).values():
        table = read_part(archive, target) if "/tables/" in target else None
        if table is not None and (look := table.find(q("x", "tableStyleInfo"))) is not None and look.get("name"):
            refs.append(table.get("ref", ""))
    boxes = []
    for ref in " ".join(refs).split():
        try:
            left, top, right, bottom = range_boundaries(ref)
        except (ValueError, TypeError):
            continue
        boxes.append((left or 1, top or 1, right or 16384, bottom or 1048576))
    return boxes


# ---------------------------------------------------------------- PowerPoint

def _fill_of(props) -> str | None:
    """도형·칸 서식에 직접 적은 채우기 종류: 요소 이름. 적지 않았으면 None."""
    return next((child.tag.rsplit("}", 1)[-1] for child in props if isinstance(child.tag, str)
                 and child.tag.rsplit("}", 1)[-1] in ("noFill", "solidFill", "gradFill", "pattFill", "blipFill", "grpFill")), None) if props is not None else None


def _solid(props, palette) -> str:
    from app.office_colors import _color
    color, alpha = _color(props.find(q("a", "solidFill")), palette)
    return color if color and alpha >= 0.97 else "?"


def _placed(tree, mapper, out: list) -> list:
    """그리는 차례대로 (요소, 슬라이드 좌표 상자)."""
    from app.pptx_layers import _box, _mapper, not_drawn
    for el in tree:
        if not isinstance(el.tag, str) or not_drawn(el):
            continue
        if el.tag == q("mc", "AlternateContent"):
            if (branch := el.find(q("mc", "Choice"))) is not None:
                _placed(branch, mapper, out)
        elif el.tag == q("p", "grpSp"):
            _placed(el, _mapper(el.find(f"{q('p', 'grpSpPr')}/{q('a', 'xfrm')}"), mapper), out)
        elif el.tag in (q("p", "sp"), q("p", "pic"), q("p", "graphicFrame")):
            frame = el.find(q("p", "xfrm")) if el.tag == q("p", "graphicFrame") else el.find(f"{q('p', 'spPr')}/{q('a', 'xfrm')}")
            box = _box(frame)
            out.append((el, mapper(box) if box else None))
    return out


def _paints(el) -> bool:
    """제 자리에 무엇인가 칠하는 요소인지(그림·표·차트·채운 도형)."""
    if el.tag != q("p", "sp"):
        return True
    kind = _fill_of(el.find(q("p", "spPr")))
    ref = el.find(f"{q('p', 'style')}/{q('a', 'fillRef')}")
    return kind not in (None, "noFill") or kind is None and ref is not None and ref.get("idx", "0") != "0"


def _slide_ground(roots: list, palette) -> str:
    """슬라이드 바탕색(슬라이드 → 레이아웃 → 마스터에서 먼저 정한 것)."""
    from app.office_colors import _color
    for root in roots:
        back = root.find(f"{q('p', 'cSld')}/{q('p', 'bg')}") if root is not None else None
        if back is None:
            continue
        props, ref = back.find(q("p", "bgPr")), back.find(q("p", "bgRef"))
        if props is not None:
            return _solid(props, palette) if _fill_of(props) == "solidFill" else "?"
        return _color(ref, palette)[0] or "?" if ref is not None and ref.get("idx") == "1001" else "?"
    return WHITE


def _slides(archive: zipfile.ZipFile, found: list[dict]) -> dict[str, bytes]:
    from app.pptx_layers import _area, _inside, slide_parts
    from app.office_colors import Palette, _base, _color
    changed, themes = {}, {}

    def linked(part: str, folder: str) -> str | None:
        return next((target for target in read_rels(archive, part).values() if f"/{folder}/" in target), None) if part else None

    for number, part, _ in slide_parts(archive):
        data = archive.read(part) if part and part in archive.namelist() else b""
        root = _tree(data) if b"solidFill" in data or b"noFill" in data else None
        tree = root.find(f"{q('p', 'cSld')}/{q('p', 'spTree')}") if root is not None else None
        if tree is None:
            continue
        layout = linked(part, "slideLayouts")
        master = linked(layout or "", "slideMasters")
        if master not in themes:
            palette, base = Palette(), read_part(archive, master) if master else None
            theme = read_part(archive, linked(master or "", "theme") or "")
            for node in theme.find(f".//{q('a', 'clrScheme')}") if theme is not None and theme.find(f".//{q('a', 'clrScheme')}") is not None else ():
                if value := _base(node):
                    palette.colors[node.tag.rsplit("}", 1)[-1]] = value
            swap = base.find(q("p", "clrMap")) if base is not None else None
            if swap is not None:
                named = dict(palette.colors)
                for alias, slot in (("bg1", "lt1"), ("tx1", "dk1"), ("bg2", "lt2"), ("tx2", "dk2")):
                    palette.colors[slot] = named.get(swap.get(alias, slot), named[slot])
            themes[master] = palette, base
        palette, base = themes[master]
        below = read_part(archive, layout) if layout else None
        ground = _slide_ground([root, below, base], palette)
        behind = []         # 레이아웃·마스터가 칠한 자리
        for shared in (below, base):
            holder = shared.find(f"{q('p', 'cSld')}/{q('p', 'spTree')}") if shared is not None else None
            behind += [box for el, box in _placed(holder, lambda box: box, []) if _paints(el)] if holder is not None else []
        items = _placed(tree, lambda box: box, [])
        hits = []
        for at, (el, box) in enumerate(items):
            under = behind + [place for other, place in items[:at] if _paints(other)]
            clear = not under if box is None else not any(place is None or _area(_inside(box, place)) > 0 for place in under)
            open_ = ground if clear else "?"
            if el.tag == q("p", "sp"):
                props = el.find(q("p", "spPr"))
                bodies = [(el.find(q("p", "txBody")), _solid(props, palette) if _fill_of(props) == "solidFill" else "?" if _paints(el) else open_)]
            elif el.tag == q("p", "graphicFrame") and (table := el.find(f".//{q('a', 'tbl')}")) is not None:
                style = (table.findtext(f"{q('a', 'tblPr')}/{q('a', 'tableStyleId')}") or "").strip()
                bodies = []
                for cell in table.iter(q("a", "tc")):
                    kind = _fill_of(cell.find(q("a", "tcPr")))
                    bodies.append((cell.find(q("a", "txBody")), _solid(cell.find(q("a", "tcPr")), palette) if kind == "solidFill" else open_ if kind == "noFill" or
                                   kind is None and (not style or style in _PLAIN_TABLES) else "?"))
            else:
                continue
            for body, back in bodies:
                for run in body.iter(q("a", "r"), q("a", "fld")) if body is not None else ():
                    look, text = run.find(q("a", "rPr")), run.find(q("a", "t"))
                    if look is None or text is None or not (text.text or "").strip() or _fill_of(look.find(q("a", "ln"))) not in (None, "noFill"):
                        continue
                    kind = _fill_of(look)
                    ink, alpha = _color(look.find(q("a", "solidFill")), palette) if kind == "solidFill" else (None, 1.0)
                    marked = look.find(q("a", "highlight"))
                    if kind == "noFill" or alpha <= 0.03 or _same(ink, _color(marked, palette)[0] if marked is not None else back):
                        hits.append(" ".join(text.text.split()))
                        text.text = ""
        if hits:
            found += [{"where": f"슬라이드 {number}", "text": text} for text in hits]
            changed[part] = _written(root)
    return changed
