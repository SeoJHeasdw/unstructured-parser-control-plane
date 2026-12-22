"""파서에 넣기 전 OOXML 사본 보정.

Docling 2.150.0(python-docx·openpyxl·python-pptx)은 Word 기호 삽입(w:sym) 글자를 빠뜨리고 위·아래첨자를 일반 글자로 붙인다(합성 문서 실측).
"""
from copy import copy
from dataclasses import dataclass, field
import html
from pathlib import Path
import re
import shutil
import zipfile

from app.format_readers.ooxml import transitional
from app.format_readers.drawing_text import diagram_reader, diagram_texts
from app.format_readers.slide_flow import open_slide
from app.format_readers.word_flow import FlowStats, RunStyles, open_flow, read_styles
from app.textnorm import (PUA_SLOT, SYMBOL_PLACEHOLDER, is_degree, is_symbol_font, map_drawing_run, map_symbol_font_text, map_word_text, symbol_field,
                          symbol_field_text, symbol_font_char, to_script)

_FLAGS = re.DOTALL


@dataclass
class PrepareStats:
    symbol_font_converted: int = 0
    symbol_font_unmapped: int = 0
    scripts_converted: int = 0
    scripts_kept: int = 0
    moves_accepted: int = 0
    flow: dict[str, int] = field(default_factory=dict)  # Word·슬라이드의 글 흐름을 편 수(FlowStats·DrawnStats, 0은 뺀다)
    parts_changed: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"symbol_font_converted": self.symbol_font_converted, "symbol_font_unmapped": self.symbol_font_unmapped,
                "scripts_converted": self.scripts_converted, "scripts_kept": self.scripts_kept,
                "moves_accepted": self.moves_accepted, "flow": self.flow, "parts_changed": self.parts_changed}

    def add_flow(self, counts: dict[str, int]) -> None:
        for key, value in counts.items():
            if value:
                self.flow[key] = self.flow.get(key, 0) + value

    @property
    def changed(self) -> bool:
        return bool(self.parts_changed)


def _attr(fragment: str, name: str) -> str | None:
    match = re.search(rf'\b{re.escape(name)}\s*=\s*"([^"]*)"', fragment) or re.search(rf"\b{re.escape(name)}\s*=\s*'([^']*)'", fragment)
    return html.unescape(match.group(1)) if match else None


def _convert_texts(body: str, text_tag: str, convert) -> tuple[str, bool]:
    """run 안의 모든 텍스트 요소에 convert를 적용한다."""
    pattern = re.compile(rf"(<{text_tag}(?:\s[^>]*)?>)(.*?)(</{text_tag}>)", _FLAGS)
    pieces = pattern.findall(body)
    if not pieces or not "".join(html.unescape(p[1]) for p in pieces).strip():
        return body, False
    converted = [convert(html.unescape(p[1])) for p in pieces]
    if any(value is None for value in converted):
        return body, False
    values = iter(converted)
    return pattern.sub(lambda m: m.group(1) + html.escape(next(values), quote=False) + m.group(3), body), True


# ---------------------------------------------------------------- WordprocessingML

_W_RUN = re.compile(r"(<w:r(?:\s[^>]*)?>)((?:(?!<w:r[\s>]).)*?)(</w:r>)", _FLAGS)
_W_SYM = re.compile(r"<w:sym\b([^>]*)/>")
_W_SCRIPT = re.compile(r'<w:vertAlign\b[^>]*w:val\s*=\s*["\'](superscript|subscript)["\']')
_W_RFONTS = re.compile(r"<w:rFonts\b([^>]*?)/?>")
_W_RSTYLE = re.compile(r"<w:rStyle\b([^>]*?)/?>")
_W_STYLE = re.compile(r"<w:style\b([^>]*)>(.*?)</w:style>", _FLAGS)
_W_DEFAULTS = re.compile(r"<w:rPrDefault\b[^>]*>(.*?)</w:rPrDefault>", _FLAGS)
_W_FONT = re.compile(r"<w:font\b([^>]*?)/?>")
_W_PARAGRAPH_TOKEN = re.compile(r"<w:p(?=[\s>/])[^>]*?(/?)>|</w:p>|<w:pStyle\b[^>]*?/?>|<w:r(?=[\s>])")
_TAG_ATTR = re.compile(r'(?:[\w.-]+:)?([\w.-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')
_FONT_SLOTS = ("ascii", "hAnsi", "eastAsia", "cs")
THEME_FONT = "@theme"  # 테마 글꼴(본문·제목 글꼴): 기호 글꼴이 아니다


def tag_attrs(fragment: str) -> dict[str, str]:
    """태그 속성 조각 → {로컬 이름: 값}."""
    return {m.group(1): html.unescape(m.group(2) if m.group(2) is not None else m.group(3)) for m in _TAG_ATTR.finditer(fragment)}


def font_slots(attrs: dict[str, str]) -> dict[str, str]:
    """w:rFonts 속성(로컬 이름) → 글꼴 칸. 테마 글꼴 속성은 같은 칸의 글꼴 이름보다 앞선다."""
    slots = {}
    for slot in _FONT_SLOTS:
        if attrs.get(slot + "Theme"):
            slots[slot] = THEME_FONT
        elif attrs.get(slot) is not None:
            slots[slot] = attrs[slot]
    if attrs.get("hint"):
        slots["hint"] = attrs["hint"]
    return slots


class WordFonts:
    """Word 실행의 글꼴 칸. 직접 서식 → 문자 스타일 → 문단 스타일(없으면 기본 문단 스타일) → 문서 기본값 순으로 칸마다 물려받는다."""

    def __init__(self, styles_xml: str | None = None, font_table_xml: str | None = None):
        self._styles: dict[str, tuple[str | None, dict]] = {}
        self._default_paragraph: str | None = None
        self._defaults: dict = {}
        self._chains: dict[str | None, dict] = {}
        # 글꼴을 풀지 못한 사설 영역 기호 코드(F000~F0FF)를 읽을 기호 글꼴: 스타일(표 스타일·조건부 서식 포함)이 쓰는 기호 글꼴,
        # 없으면 문서의 글꼴 표·글머리 기호 글꼴. 실행 서식에 기호 글꼴이 없는데 Word 화면에는 기호로 보이는 경우다.
        def symbols(xml: str | None) -> str:
            names = {tag_attrs(found.group(1)).get("name") for found in _W_FONT.finditer(xml or "")}
            names |= {value for found in _W_RFONTS.finditer(xml or "") for value in font_slots(tag_attrs(found.group(1))).values()}
            return "|".join(sorted({name for name in names if name and is_symbol_font(name)}, key=str.casefold))
        self.document_symbols = symbols(styles_xml) or symbols(font_table_xml)
        if not styles_xml:
            return
        for found in _W_STYLE.finditer(styles_xml):
            attrs, body = tag_attrs(found.group(1)), found.group(2)
            style = attrs.get("styleId")
            if not style or attrs.get("type") == "table":
                continue
            based = re.search(r"<w:basedOn\b([^>]*?)/?>", body)
            props = re.search(r"<w:rPr\b[^>]*>(.*?)</w:rPr>", body, _FLAGS)
            fonts = _W_RFONTS.search(props.group(1)) if props else None
            self._styles[style] = (tag_attrs(based.group(1)).get("val") if based else None, font_slots(tag_attrs(fonts.group(1))) if fonts else {})
            if attrs.get("type") == "paragraph" and attrs.get("default") in ("1", "true", "on"):
                self._default_paragraph = style
        defaults = _W_DEFAULTS.search(styles_xml)
        fonts = _W_RFONTS.search(defaults.group(1)) if defaults else None
        self._defaults = font_slots(tag_attrs(fonts.group(1))) if fonts else {}

    @classmethod
    def of(cls, archive: zipfile.ZipFile) -> "WordFonts":
        # 글꼴 표가 없는 문서(다른 도구가 만든 파일)도 있어 번호 매기기의 글머리 기호 글꼴도 본다.
        fonts = "".join(_read_part(archive, name, lambda text: text) or "" for name in ("word/fontTable.xml", "word/numbering.xml"))
        return cls(_read_part(archive, "word/styles.xml", lambda text: text), fonts)

    def _chain(self, style: str | None) -> dict:
        if style not in self._chains:
            merged, seen = {}, set()
            name = style
            while name and name not in seen and len(seen) < 32:
                seen.add(name)
                based, fonts = self._styles.get(name, (None, {}))
                for slot, value in fonts.items():
                    merged.setdefault(slot, value)
                name = based
            self._chains[style] = merged
        return self._chains[style]

    def resolve(self, direct: dict, run_style: str | None = None, paragraph_style: str | None = None) -> dict:
        fonts = dict(direct)
        named = paragraph_style if paragraph_style != self._default_paragraph else None
        for layer in (self._chain(run_style), self._chain(named)):
            for slot, value in layer.items():
                fonts.setdefault(slot, value)
        # 실행·문자 스타일·(기본이 아닌) 문단 스타일이 글꼴을 정하지 않은 글자만: 그 사이의 표 스타일(조건부 서식 포함)은 풀지 않는다.
        unset = not any(fonts.get(slot) for slot in ("ascii", "hAnsi", "eastAsia"))
        for layer in (self._chain(paragraph_style or self._default_paragraph), self._defaults):
            for slot, value in layer.items():
                fonts.setdefault(slot, value)
        if unset and self.document_symbols and not any(is_symbol_font(fonts.get(slot)) for slot in _FONT_SLOTS):
            fonts[PUA_SLOT] = self.document_symbols
        return fonts


_W_LEVEL = re.compile(r"<w:lvl\b[^>]*>.*?</w:lvl>", _FLAGS)
_W_LEVEL_TEXT = re.compile(r'(<w:lvlText\b[^>]*?\bw:val\s*=\s*")([^"]*)(")')
_W_BULLET_LEVEL = re.compile(r'<w:numFmt\b[^>]*\bw:val\s*=\s*"bullet"')


def level_texts(text: str, fonts: WordFonts, stats: PrepareStats) -> str:
    """번호 매기기(numbering.xml) 수준 글(lvlText)의 기호 글꼴 글자. 글머리 기호 수준은 글 전체(Wingdings 'l' = ●),
    번호 수준은 사설 영역 글자만 바꾼다('%1.'의 자리 표시는 그대로). Docling은 번호 목록 표시에 이 글을 쓴다."""
    def level(match: re.Match) -> str:
        block = match.group(0)
        direct = _W_RFONTS.search(block)
        slots = fonts.resolve(font_slots(tag_attrs(direct.group(1))) if direct else {})
        bullet = _W_BULLET_LEVEL.search(block) is not None

        def value(found: re.Match) -> str:
            mapped, count, unmapped = map_word_text(slots, html.unescape(found.group(2)), private_only=not bullet)
            if unmapped and bullet:
                return found.group(0)  # 글머리 기호 글은 결과에 나오지 않는다: 표에 없는 기호는 자리 표시로 바꾸지 않는다
            stats.symbol_font_converted += count
            stats.symbol_font_unmapped += unmapped
            return found.group(1) + html.escape(mapped) + found.group(3)
        return _W_LEVEL_TEXT.sub(value, block)
    return _W_LEVEL.sub(level, text)


_W_FIELD_TOKEN = re.compile(r"<w:fldChar\b([^>]*)>|<w:instrText\b(?:[^>]*[^/])?>(.*?)</w:instrText>|<w:fldSimple\b([^>]*?)(/?)>|</w:fldSimple>"
                            r"|</w:p>|<w:r(?=[\s>])", _FLAGS)
_W_EMPTY_SIMPLE_FIELD = re.compile(r"<w:fldSimple\b([^>]*?)/>")
_W_SIMPLE_FIELD = re.compile(r"<w:fldSimple\b([^>]*?[^/])>((?:(?!<w:fldSimple[\s>]).)*?)</w:fldSimple>", _FLAGS)


def _symbol_fields(text: str) -> dict[int, dict]:
    """Word SYMBOL 필드의 결과 실행(<w:r> 시작 위치) → 필드 {symbol}. 파서는 필드 코드를 읽지 않고 저장된 결과 글자만 읽는데,
    그 글자는 글꼴 서식 없는 기호 글꼴 코드일 수 있다. 중첩 필드는 가장 안쪽 필드를 따른다."""
    if "SYMBOL" not in text.upper():
        return {}
    stack: list[dict] = []
    runs: dict[int, dict] = {}
    for token in _W_FIELD_TOKEN.finditer(text):
        whole = token.group(0)
        if whole.startswith("<w:fldChar"):
            kind = tag_attrs(token.group(1)).get("fldCharType")
            if kind == "begin":
                stack.append({"instr": [], "result": False})
            elif kind == "separate" and stack:
                stack[-1]["result"] = True
                stack[-1]["symbol"] = symbol_field("".join(stack[-1]["instr"]))
            elif kind == "end" and stack:
                stack.pop()
        elif whole.startswith("<w:instrText"):
            if stack and not stack[-1]["result"]:
                stack[-1]["instr"].append(html.unescape(token.group(2)))
        elif whole.startswith("<w:fldSimple"):
            if not token.group(4):
                stack.append({"result": True, "simple": True, "symbol": symbol_field(tag_attrs(token.group(3)).get("instr", ""))})
        elif whole == "</w:fldSimple>":
            while stack and not stack.pop().get("simple"):
                pass
        elif whole == "</w:p>":
            stack = [entry for entry in stack if not entry.get("symbol")]  # 기호 필드는 문단을 넘지 않는다: 닫히지 않은 필드가 뒤 글을 덮지 않게
        elif stack and stack[-1]["result"] and stack[-1].get("symbol"):
            runs[token.start()] = stack[-1]
    return runs


def empty_symbol_fields(text: str, stats: PrepareStats) -> str:
    """결과가 없는 단순 SYMBOL 필드(<w:fldSimple w:instr="SYMBOL …"/>): Word가 그리는 기호를 실행으로 넣는다."""
    def replace(match: re.Match) -> str:
        field = symbol_field(tag_attrs(match.group(1)).get("instr", ""))
        if field is None:
            return match.group(0)
        glyph = _count_symbol(stats, symbol_field_text(field))
        return f'<w:r><w:t xml:space="preserve">{html.escape(glyph, quote=False)}</w:t></w:r>'
    return _W_EMPTY_SIMPLE_FIELD.sub(replace, text) if "<w:fldSimple" in text else text


def unwrap_symbol_fields(text: str) -> str:
    """SYMBOL 단순 필드는 감싼 태그를 푼다: Docling은 표 칸 안 단순 필드의 결과 실행을 읽지 않는다(합성 문서 실측)."""
    if "<w:fldSimple" not in text:
        return text
    return _W_SIMPLE_FIELD.sub(lambda m: m.group(2) if symbol_field(tag_attrs(m.group(1)).get("instr", "")) else m.group(0), text)


def _paragraph_styles(text: str) -> dict[int, str | None]:
    """실행(<w:r>) 시작 위치 → 그 실행이 든 문단의 스타일. 글상자 안 문단처럼 문단 안의 문단도 따로 센다."""
    stack: list[str | None] = []
    styles: dict[int, str | None] = {}
    for token in _W_PARAGRAPH_TOKEN.finditer(text):
        tag = token.group(0)
        if tag == "</w:p>":
            if stack:
                stack.pop()
        elif tag.startswith("<w:pStyle"):
            if stack:
                stack[-1] = tag_attrs(tag[len("<w:pStyle"):]).get("val")
        elif tag.startswith("<w:r"):
            styles[token.start()] = stack[-1] if stack else None
        elif not token.group(1):
            stack.append(None)
    return styles


# 변경 추적 '이동': python-docx(Docling)는 w:moveTo 안의 실행을 읽지 않아 옮겨 온 글이 통째로 빠진다.
_W_MOVE_MARK = re.compile(r"<w:move(?:From|To)\b[^>]*/>")  # 문단 기호의 이동 표시(w:rPr 안)
_W_MOVE_FROM = re.compile(r"<w:moveFrom\b(?:[^>]*[^/])?>.*?</w:moveFrom>", _FLAGS)
_W_MOVE_TO = re.compile(r"<w:moveTo\b(?:[^>]*[^/])?>(.*?)</w:moveTo>", _FLAGS)


def accept_moves(text: str, stats: PrepareStats) -> str:
    """Word 최종본처럼 이동을 받아들인다: 옮겨 간 옛 자리(moveFrom)는 지우고 새 자리(moveTo)는 감싼 태그만 푼다."""
    if "<w:move" not in text:
        return text
    text, removed = _W_MOVE_FROM.subn("", text)
    text, kept = _W_MOVE_TO.subn(r"\1", text)
    stats.moves_accepted += kept + removed
    return _W_MOVE_MARK.sub("", text)


_W_FLOW_PART = re.compile(r"<(?:\w+:)?(?:document|hdr|ftr|footnotes|endnotes|comments)[\s>]")


def flow_text(text: str, styles: RunStyles, *, tracked: str = "final", view: bool = False, diagram=None) -> tuple[str, FlowStats]:
    """Word 부분 XML의 글 흐름을 편 글과 편 수. 바뀐 것이 없거나 읽을 수 없으면 받은 글 그대로."""
    if not _W_FLOW_PART.search(text[:20000]) or "<!DOCTYPE" in text[:4096] or "<!ENTITY" in text:
        return text, FlowStats()
    from lxml import etree  # 이름공간 접두사를 지켜 다시 쓴다(mc:Ignorable이 접두사를 가리킨다)
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    try:
        root = etree.fromstring(transitional(text.encode("utf-8")), parser)
    except etree.XMLSyntaxError:
        return text, FlowStats()
    stats = open_flow(root, styles, tracked=tracked, view=view, diagram=diagram)
    if not stats.changed:
        return text, stats
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True).decode("utf-8"), stats


def _count_symbol(stats: PrepareStats, mapped: str | None) -> str:
    if mapped is None:
        stats.symbol_font_unmapped += 1
        return SYMBOL_PLACEHOLDER  # 파서는 w:sym을 버린다: 자리를 남겨야 'A → B'가 'A  B'가 되지 않는다
    stats.symbol_font_converted += 1
    return mapped


def _w_run(match: re.Match, stats: PrepareStats, fonts: WordFonts | None = None, paragraph_style: str | None = None,
           scripts: bool = True, field: dict | None = None) -> str:
    """field: 이 실행이 결과인 SYMBOL 필드(_symbol_fields). 기호 삽입(w:sym)·필드 글자는 글꼴 변환 뒤에 넣는다(다시 바꾸지 않게)."""
    start, body, end = match.groups()
    direct = _W_RFONTS.search(body)
    style = _W_RSTYLE.search(body)
    slots = font_slots(tag_attrs(direct.group(1))) if direct else {}
    slots = (fonts or WordFonts()).resolve(slots, tag_attrs(style.group(1)).get("val") if style else None, paragraph_style)

    if field is None and (any(is_symbol_font(slots.get(slot)) for slot in _FONT_SLOTS) or PUA_SLOT in slots):
        def pua(text: str) -> str:
            mapped, count, unmapped = map_word_text(slots, text)
            stats.symbol_font_converted += count
            stats.symbol_font_unmapped += unmapped
            return mapped
        body, _ = _convert_texts(body, "w:t", pua)

    def sym(m: re.Match) -> str:
        font, code = _attr(m.group(1), "w:font"), _attr(m.group(1), "w:char")
        try:
            mapped = symbol_font_char(font, int(code or "", 16))
        except ValueError:
            mapped = None
        return f'<w:t xml:space="preserve">{html.escape(_count_symbol(stats, mapped), quote=False)}</w:t>'

    body = _W_SYM.sub(sym, body)
    if field is not None:
        run_font = next((slots[slot] for slot in ("hAnsi", "ascii", "eastAsia") if is_symbol_font(slots.get(slot))), None)

        def result(text: str) -> str:
            # Word는 필드 결과를 필드 코드로 다시 그린다: 저장된 결과 글자 대신 필드의 기호 하나만 남긴다.
            if field.get("done") or not text.strip():
                return ""
            field["done"] = True
            return _count_symbol(stats, symbol_field_text(field["symbol"], run_font))
        body, _ = _convert_texts(body, "w:t", result)
    script = _W_SCRIPT.search(body) if scripts else None
    if script:
        kind = "sup" if script.group(1) == "superscript" else "sub"
        body, ok = _convert_texts(body, "w:t", lambda text: to_script(text, kind))
        if ok:
            stats.scripts_converted += 1
        elif re.search(r"<w:t(?:\s[^>]*)?>[^<]*\S", body):
            stats.scripts_kept += 1
    return start + body + end


# ---------------------------------------------------------------- SpreadsheetML (공유 문자열·셀 안 서식 문자열)

# 이름공간 접두사(x:)가 붙은 통합문서(OpenXML SDK 등으로 만든 파일)도 같은 요소다.
_X_RUN = re.compile(r"(<(?:\w+:)?r(?:\s[^>]*)?>)((?:(?!<(?:\w+:)?r[\s>]).)*?)(</(?:\w+:)?r>)", _FLAGS)
_X_SCRIPT = re.compile(r'<(?:\w+:)?vertAlign\b[^>]*val\s*=\s*["\'](superscript|subscript)["\']')
_X_FONT = re.compile(r"<(?:\w+:)?rFont\b([^>]*)/>")
_X_T = r"(?:\w+:)?t"
_X_CELL = re.compile(r"<(?P<p>(?:\w+:)?)c\b(?P<attrs>[^>]*?)(?:/>|>(?P<body>.*?)</(?P=p)c>)", _FLAGS)
_X_SI = re.compile(r"<(?:\w+:)?si\b[^>]*?(?:/>|>.*?</(?:\w+:)?si>)", _FLAGS)


def _x_run(match: re.Match, stats: PrepareStats) -> str:
    start, body, end = match.groups()
    font = _X_FONT.search(body)
    if font and is_symbol_font(_attr(font.group(1), "val")):
        def pua(text: str) -> str:
            mapped, count, unmapped = map_symbol_font_text(_attr(font.group(1), "val"), text)
            stats.symbol_font_converted += count
            stats.symbol_font_unmapped += unmapped
            return mapped
        body, _ = _convert_texts(body, _X_T, pua)
    script = _X_SCRIPT.search(body)
    if script:
        kind = "sup" if script.group(1) == "superscript" else "sub"
        body, ok = _convert_texts(body, _X_T, lambda text: to_script(text, kind))
        if ok:
            stats.scripts_converted += 1
        elif re.search(r"<(?:\w+:)?t(?:\s[^>]*)?>[^<]*\S", body):
            stats.scripts_kept += 1
    return start + body + end


_X_STRING = re.compile(r"<((?:\w+:)?(?:si|is|text))\b[^>]*>.*?</\1>", _FLAGS)


def workbook_degrees(text: str) -> str:
    """위첨자 o로 쓴 도(25<위첨자 o>C)를 °로 적는다: 앞뒤 글자 조각을 함께 봐야 알 수 있어 조각 변환보다 먼저 한다."""
    def string(match: re.Match) -> str:
        fragment = match.group(0)
        if "superscript" not in fragment:
            return fragment
        runs = list(_X_RUN.finditer(fragment))
        shown = [_texts(run.group(2)) for run in runs]
        for index in reversed(range(1, len(runs) - 1)):
            script = _X_SCRIPT.search(runs[index].group(2))
            if script and script.group(1) == "superscript" and is_degree(shown[index - 1], shown[index], shown[index + 1]):
                body, _ = _convert_texts(runs[index].group(2).replace(script.group(0), script.group(0).replace("superscript", "baseline")), _X_T, lambda _: "°")
                fragment = fragment[:runs[index].start(2)] + body + fragment[runs[index].end(2):]
        return fragment
    return _X_STRING.sub(string, text) if "superscript" in text else text


def _texts(fragment: str) -> str:
    return "".join(html.unescape(t) for t in re.findall(r"<(?:\w+:)?t(?:\s[^>]*)?>(.*?)</(?:\w+:)?t>", fragment, _FLAGS))


def symbol_cell_text(fragment: str, cell_font: str) -> tuple[str, int, int]:
    """기호 글꼴 칸의 문자열(<si>·<is>). 글자 단위 글꼴(rFont)이 있으면 그 글꼴, 없으면 칸 글꼴로 바꾼다."""
    runs = _X_RUN.findall(fragment)
    pieces = []
    if not runs:
        pieces.append((cell_font, _texts(fragment)))
    for _, body, _ in runs:
        font = _X_FONT.search(body)
        pieces.append((_attr(font.group(1), "val") if font else cell_font, _texts(body)))
    out, converted, unmapped = [], 0, 0
    for font, text in pieces:
        mapped, count, missing = map_symbol_font_text(font, text)
        out.append(mapped)
        converted, unmapped = converted + count, unmapped + missing
    return "".join(out), converted, unmapped


def workbook_symbol_styles(styles_xml: str) -> dict[int, str]:
    """{칸 서식 번호: 기호 글꼴 이름}: 칸 글꼴(셀 서식)이 Wingdings·Symbol인 서식."""
    fonts_block = re.search(r"<(?:\w+:)?fonts\b.*?</(?:\w+:)?fonts>", styles_xml, _FLAGS)
    fonts = [(_attr(name.group(1), "val") if name else None)
             for name in (re.search(r"<(?:\w+:)?name\b([^>]*)/>", font) for font in
                          re.findall(r"<(?:\w+:)?font\b.*?</(?:\w+:)?font>|<(?:\w+:)?font\b[^>]*/>", fonts_block.group(0) if fonts_block else "", _FLAGS))]
    xfs_block = re.search(r"<(?:\w+:)?cellXfs\b.*?</(?:\w+:)?cellXfs>", styles_xml, _FLAGS)
    found = {}
    for index, xf in enumerate(re.findall(r"<(?:\w+:)?xf\b[^>]*>", xfs_block.group(0) if xfs_block else "")):
        try:
            font_id = int(_attr(xf, "fontId") or 0)
        except ValueError:
            continue
        if font_id < len(fonts) and is_symbol_font(fonts[font_id]):
            found[index] = fonts[font_id]
    return found


def _symbol_cells(text: str, styles: dict[int, str], shared: list[str], stats: PrepareStats) -> str:
    """칸 글꼴이 기호 글꼴인 글자 칸을 바꾼 글자의 인라인 문자열로 바꾼다(공유 문자열은 다른 글꼴 칸과 같이 쓰일 수 있다)."""
    def cell(match: re.Match) -> str:
        prefix, attrs, body = match.group("p"), match.group("attrs"), match.group("body")
        try:
            font = styles.get(int(_attr(attrs, "s") or -1))
        except ValueError:
            font = None
        kind = _attr(attrs, "t")
        if font is None or body is None or kind not in ("s", "str", "inlineStr"):
            return match.group(0)
        if kind == "s":
            index = re.search(r"<(?:\w+:)?v>\s*(\d+)\s*</(?:\w+:)?v>", body)
            if not index or int(index.group(1)) >= len(shared):
                return match.group(0)
            text, count, missing = symbol_cell_text(shared[int(index.group(1))], font)
        elif kind == "str":
            value = re.search(r"<(?:\w+:)?v>(.*?)</(?:\w+:)?v>", body, _FLAGS)
            text, count, missing = map_symbol_font_text(font, html.unescape(value.group(1)) if value else "")
        else:
            text, count, missing = symbol_cell_text(body, font)
        if not count and not missing:
            return match.group(0)
        stats.symbol_font_converted += count
        stats.symbol_font_unmapped += missing
        formula = re.search(r"<(?:\w+:)?f\b.*?(?:/>|</(?:\w+:)?f>)", body, _FLAGS)
        attrs = re.sub(r'\st\s*=\s*"[^"]*"', "", attrs)
        return (f'<{prefix}c{attrs} t="inlineStr">{formula.group(0) if formula else ""}<{prefix}is><{prefix}t xml:space="preserve">'
                f'{html.escape(text, quote=False)}</{prefix}t></{prefix}is></{prefix}c>')
    return _X_CELL.sub(cell, text)


# ---------------------------------------------------------------- DrawingML (PowerPoint 글상자)

_A_RUN = re.compile(r"(<a:r(?:\s[^>]*)?>)((?:(?!<a:r[\s>]).)*?)(</a:r>)", _FLAGS)


_A_FLOW = re.compile(r"AlternateContent|relIds|oMath|<a:fld\b|<a:br\b|buAutoNum|baseline=")


def slide_text(text: str, diagram) -> tuple[str, dict[str, int]]:
    """슬라이드·메모 부분 XML의 글 흐름을 편 글과 편 수. 바뀐 것이 없거나 읽을 수 없으면 받은 글 그대로."""
    if not _A_FLOW.search(text) or "<!DOCTYPE" in text[:4096] or "<!ENTITY" in text:
        return text, {}
    from lxml import etree
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    try:
        root = etree.fromstring(transitional(text.encode("utf-8")), parser)
    except etree.XMLSyntaxError:
        return text, {}
    stats = open_slide(root, diagram)
    if not stats.changed:
        return text, vars(stats)
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True).decode("utf-8"), vars(stats)


def _a_run(match: re.Match, stats: PrepareStats) -> str:
    start, body, end = match.groups()
    props = re.search(r"<a:rPr\b([^>]*)>", body)
    latin = re.search(r'<a:latin\b[^>]*typeface\s*=\s*"([^"]*)"', body)
    sym = re.search(r'<a:sym\b[^>]*typeface\s*=\s*"([^"]*)"', body)
    latin, sym = (html.unescape(latin.group(1)) if latin else None), (html.unescape(sym.group(1)) if sym else None)
    if is_symbol_font(latin) or is_symbol_font(sym):
        def pua(text: str) -> str:
            mapped, count, unmapped = map_drawing_run(latin, sym, text)
            stats.symbol_font_converted += count
            stats.symbol_font_unmapped += unmapped
            return mapped
        body, _ = _convert_texts(body, "a:t", pua)
    baseline = _attr(props.group(1), "baseline") if props else None
    if baseline and baseline.lstrip("-").isdigit() and int(baseline) != 0:
        kind = "sup" if int(baseline) > 0 else "sub"
        body, ok = _convert_texts(body, "a:t", lambda text: to_script(text, kind))
        if ok:
            stats.scripts_converted += 1
        elif re.search(r"<a:t(?:\s[^>]*)?>[^<]*\S", body):
            stats.scripts_kept += 1
    return start + body + end


def _targets(extension: str, names: list[str]) -> dict[str, tuple[re.Pattern, object]]:
    result = {}
    for name in names:
        # word/ 아래 XML 전부가 대상: 서식·설정 부분에는 w:r 실행이 없어 바뀌지 않는다.
        if extension in ("DOCX", "DOCM") and re.fullmatch(r"word/[^/]+\.xml", name):
            result[name] = (_W_RUN, _w_run)
        elif extension in ("XLSX", "XLSM") and re.fullmatch(r"xl/(sharedStrings[^/]*|worksheets/[^/]+)\.xml", name, re.I):
            result[name] = (_X_RUN, _x_run)
        elif extension in ("PPTX", "PPTM") and re.fullmatch(r"ppt/(slides|notesSlides)/[^/]+\.xml", name):
            result[name] = (_A_RUN, _a_run)
    return result


def _read_part(archive: zipfile.ZipFile, name: str | None, read):
    try:
        info = archive.getinfo(name or "")
    except KeyError:
        return None
    try:
        return read(archive.read(info).decode("utf-8"))
    except UnicodeDecodeError:
        return None


def prepare_copy(source: Path, target: Path, extension: str, *, only_if_changed: bool = False, symbols_only: bool = False) -> PrepareStats:
    """Write corrected XML first. The service needs a complete copy only when a correction was made.
    symbols_only: 원문 보기용. Word 기호 글꼴 글자를 바꾸고 감싼 글·행을 푼다(첨자 서식·변경 추적은 그대로 둔다)."""
    stats = PrepareStats()
    with zipfile.ZipFile(source) as archive, zipfile.ZipFile(target, "w") as out:
        infos = archive.infolist()
        targets = _targets(extension, archive.namelist())
        styles, shared, fonts, run_styles = {}, [], None, None
        if extension in ("XLSX", "XLSM"):
            styles = _read_part(archive, "xl/styles.xml", workbook_symbol_styles) or {}
            if styles:
                shared_part = next((name for name in archive.namelist() if re.fullmatch(r"xl/sharedStrings[^/]*\.xml", name, re.I)), None)
                shared = (_read_part(archive, shared_part, lambda text: _X_SI.findall(text)) or []) if shared_part else []
        for info in infos:
            if info.filename not in targets:
                continue
            try:
                text = archive.read(info).decode("utf-8")
            except UnicodeDecodeError:
                continue
            pattern, handler = targets[info.filename]
            before = (stats.symbol_font_converted, stats.symbol_font_unmapped, stats.scripts_converted, stats.moves_accepted)
            opened = False
            if handler is _w_run:
                if fonts is None:
                    fonts, run_styles = WordFonts.of(archive), read_styles(archive)
                if not symbols_only:
                    text = accept_moves(text, stats)
                text, flow = flow_text(text, run_styles, tracked="keep" if symbols_only else "final", view=symbols_only,
                                       diagram=diagram_texts(archive, info.filename))
                opened = flow.changed
                stats.add_flow(vars(flow))
                text = empty_symbol_fields(text, stats)
                paragraphs, fields = _paragraph_styles(text), _symbol_fields(text)
                updated = pattern.sub(lambda m: _w_run(m, stats, fonts, paragraphs.get(m.start()), not symbols_only, fields.get(m.start())), text)
                updated = unwrap_symbol_fields(updated)
                if info.filename == "word/numbering.xml":
                    updated = level_texts(updated, fonts, stats)
            else:
                if handler is _a_run:
                    source_text = text
                    text, flow = slide_text(text, diagram_reader(archive, info.filename))
                    opened = text is not source_text
                    stats.add_flow(flow)
                elif handler is _x_run:
                    source_text = text
                    text = workbook_degrees(text)
                    opened = text != source_text
                updated = pattern.sub(lambda m: handler(m, stats), text)
            if styles and info.filename.lower().startswith("xl/worksheets/"):
                updated = _symbol_cells(updated, styles, shared, stats)
            if opened or before != (stats.symbol_font_converted, stats.symbol_font_unmapped, stats.scripts_converted, stats.moves_accepted):
                stats.parts_changed.append(info.filename)
                out.writestr(copy(info), updated.encode("utf-8"))
        if stats.changed or not only_if_changed:
            written = set(stats.parts_changed)
            for info in infos:
                if info.filename not in written:
                    with archive.open(info) as original, out.open(copy(info), "w") as destination:
                        shutil.copyfileobj(original, destination, length=256 * 1024)
    return stats


_X_PHONETIC = re.compile(r"<(?:\w+:)?rPh\b.*?</(?:\w+:)?rPh>", _FLAGS)  # 읽는 법 표기: openpyxl 칸 값에 들지 않는다
_RUN_MARKS = ("rFont", "vertAlign")


def _run_text(fragment: str) -> str | None:
    """문자열(<si>·<is>)을 사본 보정(_x_run)과 같이 바꾼 글. 바뀐 글자가 없으면 None."""
    body = _X_PHONETIC.sub("", fragment)
    text = _texts(_X_RUN.sub(lambda m: _x_run(m, PrepareStats()), workbook_degrees(body)))
    return text if text != _texts(body) else None


def workbook_run_cells(path, sheets: set[str] | None = None) -> dict[str, dict[tuple[int, int], str]]:
    """{시트: {(행, 열): 글}}: 글자 단위 서식(기호 글꼴·위/아래첨자)을 사본 보정과 같이 바꾼 칸.
    openpyxl은 서식 조각을 이어 붙여(10⁶ → '106') 준다. 같은 평문의 다른 칸까지 바꾸지 않게 칸 위치로 짝짓는다."""
    from app.xlsx_layout import cell_ref, sheet_parts
    found: dict[str, dict[tuple[int, int], str]] = {}
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        shared_part = next((name for name in names if re.fullmatch(r"xl/sharedStrings[^/]*\.xml", name, re.I)), None)
        shared = (_read_part(archive, shared_part, lambda text: text) or "") if shared_part else ""
        changed: dict[int, str] = {}
        if any(mark in shared for mark in _RUN_MARKS):
            for index, fragment in enumerate(_X_SI.findall(shared)):
                if any(mark in fragment for mark in _RUN_MARKS) and (text := _run_text(fragment)) is not None:
                    changed[index] = text
        for title, part in sheet_parts(archive):
            if sheets is not None and title not in sheets:
                continue
            data = _read_part(archive, part, lambda text: text)
            if not data or (not changed and not any(mark in data for mark in _RUN_MARKS)):
                continue
            cells: dict[tuple[int, int], str] = {}
            for match in _X_CELL.finditer(data):
                body, attrs = match.group("body"), match.group("attrs")
                ref = cell_ref(_attr(attrs, "r") or "")
                if not body or not ref:
                    continue
                kind, text = _attr(attrs, "t"), None
                if kind == "s" and changed:
                    index = re.search(r"<(?:\w+:)?v>\s*(\d+)\s*</(?:\w+:)?v>", body)
                    text = changed.get(int(index.group(1))) if index else None
                elif kind == "inlineStr" and any(mark in body for mark in _RUN_MARKS):
                    text = _run_text(body)
                if text is not None:
                    cells[ref] = text
            if cells:
                found[title] = cells
    return found


def symbol_view(value: str, cell_font: str | None, run_text: str | None = None) -> str:
    """칸에 보이는 글: 칸 글꼴이 기호 글꼴이면 그 글꼴로, 글자 단위 서식을 바꾼 칸(workbook_run_cells)이면 그 글로."""
    if is_symbol_font(cell_font):
        return map_symbol_font_text(cell_font, value)[0]
    return run_text if run_text is not None else value

