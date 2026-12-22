"""RTF([MS-RTF] 1.9.1) → 같은 뜻의 DOCX 사본. 업무 시스템이 확장자만 .doc로 내려 준 RTF와 Outlook의 압축 RTF 본문을 읽는다.

표(병합·중첩), 위·아래첨자, 기호 글꼴, 변경 추적, 숨김 글자, 필드, 양식 칸, 각주, 메모, 머리말, 글상자, 그림을 옮긴다. 자동 번호는
RTF가 함께 저장한 번호 글(listtext)을 쓴다."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import re
import struct
from xml.sax.saxutils import escape, quoteattr

from app.format_readers.doc_binary import LegacyError
from app.format_readers.docx_writer import ILLEGAL, Package, Row, part_xml, picture_xml, relations, table_xml, textbox, xml_text
from app.format_readers.ooxml import read_xml
from app.format_readers.word_flow import cell_merge, open_flow, row_cells, table_rows, w
from app.textnorm import SYMBOL_PLACEHOLDER, is_symbol_font, map_symbol_font_text, symbol_font_char

_TOKEN = re.compile(rb"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\(.)|([{}])|[\r\n]+|([^\\{}\r\n]+)", re.S)
_CHARSETS = {77: "mac_roman", 78: "cp932", 79: "cp949", 128: "cp932", 129: "cp949", 130: "johab", 134: "cp936", 136: "cp950", 161: "cp1253", 162: "cp1254",
             163: "cp1258", 177: "cp1255", 178: "cp1256", 186: "cp1257", 204: "cp1251", 222: "cp874", 238: "cp1250"}
_KOREAN = re.compile(rb"(?:[\x00-\x7f]|[\xa1-\xfe][\xa1-\xfe])+")  # 두 바이트 완성형 글자로만 된 글
_WIDE = frozenset({"cp949", "cp932", "cp936", "cp950", "johab"})
_WORDS = {"tab": "\t", "line": "\n", "emdash": "—", "endash": "–", "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”", "bullet": "•",
          "emspace": "\u2003", "enspace": "\u2002", "qmspace": "\u2005"}
# 글이 아니거나 다른 자리에 이미 있는 묶음: 통째로 건너뛴다.
_SKIP = frozenset("info colortbl nonshppict pntxta pntxtb pnseclvl shprslt bkmkstart bkmkend themedata colorschememapping datastore latentstyles listtable "
                  "listoverridetable listpicture rsidtbl generator xmlnstbl mmathPr mmathPict objdata objclass objname filetbl revtbl passwordhash atnref atntime "
                  "atndate atnparent atnid atrfstart atrfend ftnsep ftnsepc ftncn aftnsep aftnsepc aftncn panose falt fontemb fontfile fname template private xe "
                  "tc tcn rxe txe userprops docvar wgrffmtfilter blipuid picprop sp defchp defpap nonesttables".split())
# '\*'(모르면 건너뛰라는 표시)가 붙어도 읽는 묶음.
_KNOWN = frozenset("shppict shpinst shptxt fldinst formfield ffname ffl nesttableprops annotation atnauthor moMath moMathPara ud htmltag "
                   "footnote header headerl headerr headerf footer footerl footerr footerf".split())
_HEADERS = {"header": ("header", "default"), "headerr": ("header", "default"), "headerl": ("header", "even"), "headerf": ("header", "first"),
            "footer": ("footer", "default"), "footerr": ("footer", "default"), "footerl": ("footer", "even"), "footerf": ("footer", "first")}
_STORIES = frozenset({"footnote", "annotation", "shptxt", *_HEADERS})
_PICTURES = {"pngblip": "png", "jpegblip": "jpg", "emfblip": "emf", "wmetafile": "wmf", "dibitmap": "bmp"}


@dataclass
class _State:
    """글자 서식."""
    font: int = -1
    drawn: int = -1         # \loch·\hich 뒤의 \af: 기호 글자를 그리는 글꼴
    slot: str = ""          # 마지막 글꼴 구분(loch·hich·dbch·rtlch·ltrch)
    script: str = ""        # superscript·subscript
    raised: int = 0         # \up·\dn(반 포인트)
    size: int = 24
    bold: bool = False
    italic: bool = False
    hidden: bool = False
    struck: bool = False
    inserted: bool = False
    deleted: bool = False
    skip: int = 1           # \uc: \u 뒤에 붙은 대체 글자 수
    markup: bool = False    # \htmlrtf: HTML을 담은 RTF에서 RTF용으로만 적은 글


@dataclass
class _Group:
    """중괄호 묶음. kind가 빈 글이면 문단 흐름이고, 아니면 글을 texts에 모아 묶음이 끝날 때 쓴다."""
    state: _State
    kind: str = ""
    owner: bool = False     # 이 묶음에서 kind가 시작됐다
    texts: list[str] = field(default_factory=list)
    data: dict = field(default_factory=dict)


class _Story:
    """본문·각주·머리말·글상자처럼 문단이 쌓이는 곳."""

    def __init__(self, links: list[tuple[str, str]]):
        self.links = links                            # 이 부분의 관계(그림·링크)
        self.blocks: list[str] = []
        self.runs: list[str] = []
        self.heading, self.level = "", 0              # 제목 스타일, 표 깊이(0이면 표 밖)
        self.label = ""                               # 자동 번호 글
        self.open: dict[int, list[str]] = {}          # 표 깊이 → 쓰는 중인 칸의 문단
        self.cells: dict[int, list[list[str]]] = {}   # 표 깊이 → 이 행의 끝난 칸
        self.rows: dict[int, list[Row]] = {}

    def paragraph(self) -> str:
        properties = f'<w:pPr><w:pStyle w:val="{self.heading}"/></w:pPr>' if self.heading else ""
        label = f'<w:r><w:t xml:space="preserve">{xml_text(self.label)}</w:t></w:r>' if self.label else ""
        out, self.runs, self.label = f"<w:p>{properties}{label}{''.join(self.runs)}</w:p>", [], ""
        return out

    def settle(self, level: int) -> None:
        """level보다 깊은 표를 끝내 그 바깥 칸(없으면 본문)에 넣는다."""
        for depth in sorted((key for key in {*self.rows, *self.cells, *self.open} if key > level), reverse=True):
            rows, cells, rest = self.rows.pop(depth, []), self.cells.pop(depth, []), self.open.pop(depth, [])
            cells += [rest] if rest else []
            rows += [Row(cells, [], [], {})] if cells else []
            if rows:
                self.place(depth - 1).append(table_xml(rows))

    def place(self, level: int) -> list[str]:
        return self.open.setdefault(level, []) if level else self.blocks

    def end_paragraph(self) -> None:
        self.settle(self.level)
        self.place(self.level).append(self.paragraph())

    def end_cell(self, level: int) -> None:
        self.settle(level)
        if self.runs or self.label or not self.open.get(level):
            self.place(level).append(self.paragraph())
        self.cells.setdefault(level, []).append(self.open.pop(level))

    def end_row(self, level: int, look: dict) -> None:
        self.settle(level)
        cells = self.cells.pop(level, [])
        if self.open.pop(level, None) or cells:
            self.rows.setdefault(level, []).append(Row(cells, look.get("edges", []), look.get("flags", []), look.get("vertical", {}), [], look.get("header", False)))

    def finish(self) -> str:
        if self.runs or self.label:
            self.end_paragraph()
        self.settle(0)
        return "".join(self.blocks) or "<w:p/>"


class _Tokens:
    """RTF 글을 제어어·글자로 나눠 _word·_write에 넘기는 공통 판독."""

    def __init__(self, data: bytes):
        if not data.lstrip().startswith(b"{\\rtf"):
            raise LegacyError("RTF 문서가 아닙니다.")
        self.data = data
        self.codec, self.default_font = "cp1252", 0
        self.fonts: dict[int, tuple[str, str]] = {}    # 번호 → (이름, 인코딩)
        self.pending = bytearray()                     # 아직 글자로 풀지 않은 바이트
        self.half = ""                                 # 유니코드 보충 글자의 앞 절반
        self.groups = [_Group(_State())]

    @property
    def group(self) -> _Group:
        return self.groups[-1]

    @property
    def state(self) -> _State:
        return self.groups[-1].state

    def _font(self) -> tuple[str, str]:
        return self.fonts.get(self.state.font if self.state.font >= 0 else self.default_font, ("", self.codec))

    def _drawing_font(self, text: str) -> str:
        """글자를 그리는 글꼴 이름. 사설 영역의 기호 코드(F0xx)는 따로 적은 기호 글꼴로 그린다."""
        name, drawn = self._font()[0], self.fonts.get(self.state.drawn, ("", ""))[0]
        return drawn if not is_symbol_font(name) and is_symbol_font(drawn) and any(0xF000 <= ord(char) <= 0xF0FF for char in text) else name

    def _flush(self) -> None:
        if not self.pending:
            return
        raw, (name, codec) = bytes(self.pending), self._font()
        self.pending.clear()
        if is_symbol_font(name):
            self._write(raw.decode("latin-1"))
            return
        if codec not in _WIDE and self.codec in _WIDE and not raw.isascii() and _KOREAN.fullmatch(raw):  # 글꼴 표시가 서유럽인 한글
            codec = self.codec
        try:
            self._write(raw.decode(codec))
        except UnicodeDecodeError:
            self._write(raw.decode("cp1252" if codec in _WIDE else codec, "replace"))

    def _start(self, kind: str) -> None:
        """이 묶음에서 새 자리(kind)를 시작한다."""
        group = self.group
        group.kind, group.owner, group.texts, group.data = kind, True, [], {}

    def read(self) -> None:
        at, left, star, fresh, data = 0, 0, False, False, self.data
        while (token := _TOKEN.match(data, at)) is not None:
            at = token.end()
            word, value, code, symbol, brace, plain = token.groups()
            if brace == b"{":
                self._flush()
                outer = self.group
                self.groups.append(_Group(replace(outer.state), outer.kind, False, outer.texts, outer.data))
                left, fresh, star = 0, True, False
                continue
            if brace == b"}":
                self._flush()
                left = 0
                if len(self.groups) > 1:
                    self._close()
                    self.groups.pop()
                if len(self.groups) == 1:
                    break
                continue
            if left and (code or plain or symbol):  # \u 뒤에 붙은 옛 프로그램용 대체 글자
                used = min(left, len(plain)) if plain else 1
                at, left = token.start() + used if plain else at, left - used
                continue
            if code:
                self.pending.append(int(code, 16))
            elif plain:
                self.pending += plain
            elif symbol == b"*":
                star = True
                continue
            elif symbol in (b"\\", b"{", b"}"):
                self.pending += symbol
            elif symbol:
                self._flush()
                self._word("par", None) if symbol in b"\r\n" else self._write({b"~": "\u00a0", b"_": "-"}.get(symbol, ""))
            elif word:
                name, number = word.decode("ascii"), int(value) if value is not None else None
                self._flush()
                if name == "bin":
                    self.group.texts.append(data[at:at + max(number or 0, 0)].hex())
                    at += max(number or 0, 0)
                elif name == "u" and number is not None:
                    self._unicode(number & 0xFFFF)
                    left = self.state.skip
                elif name in _SKIP or (star and fresh and name not in _KNOWN):
                    self._start("skip")
                elif self.group.kind != "skip":
                    self._common(name, number)
            star = fresh = False
        self._flush()
        while len(self.groups) > 1:
            self._close()
            self.groups.pop()

    def _unicode(self, unit: int) -> None:
        if 0xD800 <= unit < 0xDC00:
            self.half = chr(unit)
            return
        pair, self.half = self.half + chr(unit), ""
        self._write(pair.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace"))

    def _common(self, name: str, number: int | None) -> None:
        group = self.group
        if name == "fonttbl":
            self._start("font")
        elif group.kind == "font":
            if name == "f":
                group.data["entry"] = number or 0
                self.fonts.setdefault(number or 0, ("", self.codec))
            elif name == "fcharset" and "entry" in group.data:
                entry = group.data["entry"]
                western = "cp1252" if self.codec in _WIDE and not number else self.codec
                self.fonts[entry] = (self.fonts[entry][0], _CHARSETS.get(number or 0, western))
        elif name == "ansicpg":
            try:
                self.codec = b"".decode(f"cp{number}") or f"cp{number}"
            except LookupError:
                pass
        elif name in ("mac", "pc", "pca"):
            self.codec = {"mac": "mac_roman", "pc": "cp437", "pca": "cp850"}[name]
        elif name == "deff":
            self.default_font = number or 0
        elif name == "uc":
            group.state.skip = max(number or 0, 0)
        elif name == "f":
            group.state.font = number or 0
        elif name in ("loch", "hich", "dbch", "rtlch", "ltrch"):
            group.state.slot = name
        elif name == "af":
            if group.state.slot in ("loch", "hich"):
                group.state.drawn = number or 0
        elif name == "plain":
            group.state = _State(skip=group.state.skip, markup=group.state.markup)
        else:
            self._word(name, number)

    def _font_names(self, text: str) -> None:
        """글꼴 표의 이름은 ';'로 끝난다."""
        data = self.group.data
        for index, piece in enumerate(text.split(";")):
            if index and "entry" in data and data["entry"] in self.fonts:
                self.fonts[data["entry"]] = (data.get("name", "").strip(), self.fonts[data["entry"]][1])
                data["name"] = ""
            data["name"] = data.get("name", "") + piece

    def _write(self, text: str) -> None:
        raise NotImplementedError

    def _word(self, name: str, number: int | None) -> None:
        raise NotImplementedError

    def _close(self) -> None:
        """가장 안쪽 묶음이 끝날 때."""


class _Html(_Tokens):
    """HTML을 담은 RTF([MS-OXRTFEX] \\fromhtml1)에서 원래 HTML을 꺼낸다."""

    def __init__(self, data: bytes):
        super().__init__(data)
        self.out: list[str] = []
        self.read()

    def _write(self, text: str) -> None:
        if self.group.kind == "font":
            self._font_names(text)
        elif self.group.kind != "skip" and not self.state.markup:
            self.out.append(text)

    def _word(self, name: str, number: int | None) -> None:
        if name == "htmlrtf":
            self.state.markup = number != 0
        elif name == "stylesheet":
            self._start("skip")
        elif name in ("par", "line"):
            self._write("\r\n")
        elif name in _WORDS:
            self._write(_WORDS[name])


class Reader(_Tokens):
    def __init__(self, data: bytes):
        super().__init__(data)
        self.headings: dict[int, str] = {}             # 스타일 번호 → 제목 스타일(Title·Heading1~9)
        self.package = Package()
        self.stories = [_Story([])]
        self.notes: dict[str, list[str]] = {"footnote": [], "endnote": []}
        self.note_links: dict[str, list[tuple[str, str]]] = {"footnote": [], "endnote": [], "annotation": []}
        self.comments: list[str] = []
        self.author = ""
        self.headers: dict[tuple[str, str], tuple[list[str], list[tuple[str, str]]]] = {}
        self.missing_pictures = 0
        self.row: dict = {}
        self.read()

    # ------------------------------------------------------------ 글자

    def _write(self, text: str) -> None:
        group, state = self.group, self.state
        if group.kind in ("font", "style"):
            (self._font_names if group.kind == "font" else self._style_names)(text)
            return
        name = self._drawing_font(text)
        if group.kind:
            group.texts.append(map_symbol_font_text(name, text)[0] if group.kind == "label" else text)
            return
        symbols, tag, out = is_symbol_font(name), "w:delText" if state.deleted else "w:t", []
        for piece in re.split(r"([\t\n])", ILLEGAL.sub("", text)):
            if piece in ("\t", "\n"):
                out.append("<w:tab/>" if piece == "\t" else "<w:br/>")
            elif symbols and any(ord(char) < 0x100 or 0xF000 <= ord(char) <= 0xF0FF for char in piece):
                out += [f'<w:sym w:font={quoteattr(name)} w:char="{0xF000 | ord(char) & 0xFF:04X}"/>' if char != " " and (ord(char) < 0x100 or 0xF000 <= ord(char) <= 0xF0FF)
                        else f'<{tag} xml:space="preserve">{xml_text(char)}</{tag}>' for char in piece]
            elif piece:
                out.append(f'<{tag} xml:space="preserve">{xml_text(piece)}</{tag}>')
        if out:
            self._run("".join(out))

    def _style_names(self, text: str) -> None:
        """스타일 표의 이름도 ';'로 끝난다. 제목 스타일의 번호만 기억한다."""
        data = self.group.data
        for index, piece in enumerate(text.split(";")):
            if index:
                found = re.fullmatch(r"\s*(?:(?:heading|제목)\s*([1-9])|title|제목)\s*", data.pop("name", ""), re.I)
                entry = data.pop("entry", None)
                if found and entry is not None:
                    self.headings[entry] = f"Heading{found.group(1)}" if found.group(1) else "Title"
            data["name"] = data.get("name", "") + piece

    def _run(self, body: str) -> None:
        state = self.state
        look = f'<w:vertAlign w:val="{state.script}"/>' if state.script else f'<w:position w:val="{state.raised}"/>' if state.raised else ""
        look += ("<w:b/>" if state.bold else "") + ("<w:i/>" if state.italic else "") + ("<w:vanish/>" if state.hidden else "") + ("<w:strike/>" if state.struck else "") + f'<w:sz w:val="{state.size}"/>'
        run = f"<w:r><w:rPr>{look}</w:rPr>{body}</w:r>"
        tag = "del" if state.deleted else "ins" if state.inserted else ""
        self.stories[-1].runs.append(f'<w:{tag} w:id="0" w:author="">{run}</w:{tag}>' if tag else run)

    # ------------------------------------------------------------ 제어어

    def _word(self, name: str, number: int | None) -> None:
        group, state = self.group, self.state
        kind = group.kind
        if name in _STORIES and kind in ("", "shape"):
            outer = self.stories[-1]
            links = outer.links if name == "shptxt" else self.note_links.get(name, [])
            self._start("")
            group.data = {"story": name}
            group.state = _State(skip=state.skip)
            self.stories.append(_Story([] if name in _HEADERS else links))
        elif name == "stylesheet":
            self._start("style")
        elif kind == "style":
            if name == "s":
                group.data["entry"] = number or 0
        elif name == "pict":
            self._start("picture")
        elif kind == "picture":
            group.data["kind"] = _PICTURES.get(name, group.data.get("kind", ""))
        elif name == "formfield":
            holder = next((item for item in reversed(self.groups) if item.kind == "field" and item.owner), None)
            self._start("form")
            group.data = holder.data.setdefault("form", {"items": []}) if holder else {"items": []}
        elif kind == "form":
            if name in ("ffname", "ffl"):
                data = group.data
                self._start("form")
                group.data = data
                group.texts = data.setdefault("name", []) if name == "ffname" else data["items"]
                if name == "ffl":
                    group.texts = item = []
                    data["items"].append(item)
            elif name.startswith("ff"):
                group.data[name] = number or 0
        elif name == "field":
            self._start("field")
        elif name == "fldinst":
            self._start("instr")
        elif name == "fldrslt":
            self._field_result()
        elif name in ("listtext", "pntext"):
            self._start("label")
        elif name == "atnauthor":
            self._start("author")
        elif name in ("shp", "shpinst"):
            self._start("shape")
        elif name == "upr":
            self._start("upr")
        elif name == "ud":
            holder = next((index for index in reversed(range(len(self.groups))) if self.groups[index].kind == "upr" and self.groups[index].owner), None)
            outer = self.groups[holder - 1] if holder else _Group(state)
            group.kind, group.texts, group.data = outer.kind, outer.texts, outer.data
        elif name in _WORDS:
            self._write(_WORDS[name])
        elif not kind:
            self._flow(name, number, state, self.stories[-1])

    def _flow(self, name: str, number: int | None, state: _State, story: _Story) -> None:
        if name in ("super", "sub", "nosupersub"):
            state.script = {"super": "superscript", "sub": "subscript"}.get(name, "")
        elif name in ("msup", "msub"):                 # 수식 안 첨자
            state.script = "superscript" if name == "msup" else "subscript"
        elif name == "mden":                           # 분수의 분모
            self._write("/")
        elif name in ("up", "dn"):
            state.raised = (6 if number is None else number) * (1 if name == "up" else -1)
        elif name == "fs":
            state.size = number or 24
        elif name in ("b", "i", "v", "strike", "striked", "deleted", "revised"):
            setattr(state, {"b": "bold", "i": "italic", "v": "hidden", "deleted": "deleted", "revised": "inserted"}.get(name, "struck"), number != 0)
        elif name == "pard":
            story.heading, story.level = "", 0
        elif name == "s":
            story.heading = self.headings.get(number or 0, "")
        elif name == "outlinelevel" and number is not None and 0 <= number < 9:
            story.heading = story.heading or f"Heading{number + 1}"
        elif name in ("intbl", "itap"):
            story.level = max(story.level, 1) if name == "intbl" else number or 0
        elif name in ("par", "sect"):
            story.end_paragraph()
        elif name in ("cell", "nestcell"):
            story.end_cell(1 if name == "cell" else max(story.level, 2))
        elif name == "nesttableprops":
            self.group.owner, self.group.data = True, {"row": self.row}
        elif name in ("row", "nestrow"):
            story.end_row(1 if name == "row" else max((*story.cells, 2)), self.row)
        elif name == "trowd":
            self.row = {"edges": [0], "flags": [], "vertical": {}, "cell": set(), "header": False}
        elif self.row:
            self._row_word(name, number)
        elif name == "ftnalt":
            self._note_owner()["story"] = "endnote"

    def _note_owner(self) -> dict:
        return next((item.data for item in reversed(self.groups) if "story" in item.data), {})

    def _row_word(self, name: str, number: int | None) -> None:
        row = self.row
        if name == "trleft":
            row["edges"][0] = number or 0
        elif name == "trhdr":
            row["header"] = True
        elif name in ("clmgf", "clmrg", "clvmgf", "clvmrg"):
            row["cell"].add(name)
        elif name == "cellx":
            look, row["cell"] = row["cell"], set()
            if look & {"clvmgf", "clvmrg"}:
                row["vertical"][len(row["flags"])] = 2 if "clvmgf" in look else 1
            row["flags"].append(1 if "clmrg" in look else 2 if "clmgf" in look else 0)
            row["edges"].append(number or 0)
        elif name == "ftnalt":
            self._note_owner()["story"] = "endnote"

    # ------------------------------------------------------------ 필드·양식 칸

    def _field_result(self) -> None:
        at = next((index for index in reversed(range(len(self.groups))) if self.groups[index].kind == "field" and self.groups[index].owner), None)
        group = self.group
        if at is None:
            return
        outer, holder = self.groups[at - 1], self.groups[at]
        group.kind, group.texts, group.data = outer.kind, outer.texts, outer.data
        if not outer.kind:
            holder.data["start"] = (self.stories[-1], len(self.stories[-1].blocks), len(self.stories[-1].runs))

    def _field_end(self, data: dict) -> None:
        """필드를 DOCX의 필드 구조로 적는다. 링크는 결과 글을 링크로 감싼다."""
        code, story = " ".join("".join(data.get("instr", [])).split()), self.stories[-1]
        begun, blocks, start = data.get("start", (story, len(story.blocks), len(story.runs)))
        if begun is not story or blocks != len(story.blocks) or start > len(story.runs):
            return  # 결과가 여러 문단에 걸친 필드: 글은 이미 흐름에 있다
        result = story.runs[start:]
        link = re.match(r'HYPERLINK\s+"([^"]+)"', code, re.I)
        if link and result:
            story.links.append(("hyperlink", link.group(1)))
            story.runs[start:] = [f'<w:hyperlink r:id="rId{len(story.links)}">{"".join(result)}</w:hyperlink>']
        elif code:
            mark = '<w:r><w:fldChar w:fldCharType="{}"/></w:r>'.format
            form = data.get("form") or ({"fftype": 1, "items": []} if code == "FORMCHECKBOX" else None)
            story.runs[start:] = [f'<w:r><w:fldChar w:fldCharType="begin">{_form_xml(form) if form else ""}</w:fldChar></w:r>',
                                  f'<w:r><w:instrText xml:space="preserve"> {xml_text(code)} </w:instrText></w:r>',
                                  *([mark("separate"), *result] if result else []), mark("end")]

    # ------------------------------------------------------------ 묶음 끝

    def _close(self) -> None:
        group = self.group
        if not group.owner:
            return
        text = "".join(group.texts) if group.kind and group.kind != "form" else ""
        if group.data.get("story") and not group.kind:
            self._story_end(group.data["story"], self.stories.pop())
        elif "row" in group.data and not group.kind:
            self.row = group.data["row"]
        elif group.kind == "instr":
            holder = next((item for item in reversed(self.groups[:-1]) if item.kind == "field" and item.owner), None)
            if holder:
                holder.data.setdefault("instr", []).append(text)
        elif group.kind == "field" and not self.groups[-2].kind:
            self._field_end(group.data)
        elif group.kind == "label":
            mark = " ".join(text.split())
            self.stories[-1].label = f"{mark if any(char.isalnum() for char in mark) else '-'} " if mark else ""
        elif group.kind == "author":
            self.author = " ".join(text.split())
        elif group.kind == "picture" and not self.groups[-2].kind:
            self._picture(group.data.get("kind", ""), text)

    def _picture(self, kind: str, text: str) -> None:
        try:
            data = bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", text))
        except ValueError:
            data = b""
        if kind == "bmp" and len(data) > 40 and data[:2] != b"BM":   # 파일 머리말이 없는 비트맵
            header, _, _, _, bits, *_, used = struct.unpack_from("<IiiHHIIiiI", data)
            colors = used or (1 << bits if bits <= 8 else 0)
            data = b"BM" + struct.pack("<IHHI", 14 + len(data), 0, 0, 14 + header + 4 * colors) + data
        if not kind or len(data) < 16:
            self.missing_pictures += 1
            return
        name, links = self.package.picture(kind, data), self.stories[-1].links
        links.append(("image", f"media/{name}"))
        self._run(picture_xml(name, f"rId{len(links)}", len(links)))

    def _story_end(self, name: str, story: _Story) -> None:
        body, outer = story.finish(), self.stories[-1]
        if name == "shptxt":
            outer.runs.append(f"<w:r>{textbox(body)}</w:r>")
        elif name in ("footnote", "endnote"):
            self.notes[name].append(body)
            outer.runs.append(f'<w:r><w:{name}Reference w:id="{len(self.notes[name])}"/></w:r>')
        elif name == "annotation":
            number = len(self.comments)
            self.comments.append(f'<w:comment w:id="{number}" w:author={quoteattr(ILLEGAL.sub("", self.author))}>{body}</w:comment>')
            outer.runs.append(f'<w:r><w:commentReference w:id="{number}"/></w:r>')
            self.author = ""
        else:
            bodies, links = self.headers.setdefault(_HEADERS[name], ([], story.links))
            if body not in bodies and "<w:t" in body or not bodies:  # 구역마다 되풀이해 적은 같은 머리말은 한 번만
                bodies.append(body)

    # ------------------------------------------------------------ 묶어 쓰기

    def docx(self) -> bytes:
        body, files, parts = self.stories[0].finish(), self.package.files, []

        def part(name: str, root: str, content: str, links: list[tuple[str, str]]) -> str:
            files[f"word/{name}.xml"] = part_xml(root, content)
            if links:
                files[f"word/_rels/{name}.xml.rels"] = relations(links)
            return name

        references = ""
        for number, ((kind, use), (bodies, links)) in enumerate(self.headers.items(), start=1):
            parts.append((part(f"{kind}{number}", "hdr" if kind == "header" else "ftr", "".join(bodies), links), kind))
            references += f'<w:{kind}Reference w:type="{use}" r:id="rIdPart{len(parts)}"/>'
        for tag, bodies in self.notes.items():
            if bodies:
                separators = f'<w:{tag} w:type="separator" w:id="-1"><w:p/></w:{tag}><w:{tag} w:type="continuationSeparator" w:id="0"><w:p/></w:{tag}>'
                content = separators + "".join(f'<w:{tag} w:id="{i}">{text}</w:{tag}>' for i, text in enumerate(bodies, start=1))
                parts.append((part(f"{tag}s", f"{tag}s", content, self.note_links["footnote"]), f"{tag}s"))
        if self.comments:
            parts.append((part("comments", "comments", "".join(self.comments), self.note_links["annotation"]), "comments"))
        styles = "".join(f'<w:style w:type="paragraph" w:styleId="Heading{n}"><w:name w:val="heading {n}"/></w:style>' for n in range(1, 10))
        styles += '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style>'
        parts.append((part("styles", "styles", f'<w:style w:type="paragraph" w:default="1" w:styleId="s0"><w:name w:val="Normal"/></w:style>{styles}', []), "styles"))
        part("document", "document", f"<w:body>{body}<w:sectPr>{references}{'<w:titlePg/>' if 'first' in references else ''}</w:sectPr></w:body>", [])
        extra = "".join(f'<Relationship Id="rIdPart{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{kind}" Target="{name}.xml"/>'
                        for i, (name, kind) in enumerate(parts, start=1))
        files["word/_rels/document.xml.rels"] = relations(self.stories[0].links).replace(b"</Relationships>", extra.encode() + b"</Relationships>")
        return self.package.zip(parts)


def _form_xml(form: dict) -> str:
    chosen = form.get("ffres", form.get("ffdefres", 0))
    chosen = form.get("ffdefres", 0) if chosen == 25 else chosen
    if form.get("fftype") == 1:
        return f'<w:ffData><w:checkBox><w:default w:val="{int(bool(chosen))}"/><w:checked w:val="{int(bool(chosen))}"/></w:checkBox></w:ffData>'
    if form.get("fftype") == 2:
        listed = "".join(f"<w:listEntry w:val={quoteattr(ILLEGAL.sub('', ''.join(item).strip()))}/>" for item in form["items"])
        return f'<w:ffData><w:ddList><w:result w:val="{chosen}"/>{listed}</w:ddList></w:ffData>'
    return "<w:ffData><w:textInput/></w:ffData>"


def convert(data: bytes) -> tuple[bytes, Reader]:
    reader = Reader(data)
    return reader.docx(), reader


# ---------------------------------------------------------------- Outlook 본문

_PRESET = (b"{\\rtf1\\ansi\\mac\\deff0\\deftab720{\\fonttbl;}{\\f0\\fnil \\froman \\fswiss \\fmodern \\fscript \\fdecor MS Sans SerifSymbolArialTimes New Roman"
           b"Courier{\\colortbl\\red0\\green0\\blue0\r\n\\par \\pard\\plain\\f0\\fs20\\b\\i\\u\\tab\\tx")


def decompress(data: bytes) -> bytes:
    """압축 RTF([MS-OXRTFCP]) → RTF."""
    if len(data) < 16:
        raise LegacyError("압축 RTF 본문이 손상되었습니다.")
    size, raw, kind, _ = struct.unpack_from("<IIII", data)
    body = data[16:size + 4]
    if kind == 0x414C454D:
        return body[:raw]
    if kind != 0x75465A4C:
        raise LegacyError("압축 RTF 본문의 형식을 알 수 없습니다.")
    window, write, out, at = bytearray(_PRESET.ljust(4096, b"\0")), len(_PRESET), bytearray(), 0
    while at < len(body):
        control = body[at]
        at += 1
        for bit in range(8):
            if at >= len(body):
                return bytes(out[:raw])
            if control >> bit & 1:
                if at + 2 > len(body):
                    return bytes(out[:raw])
                token = body[at] << 8 | body[at + 1]
                at += 2
                offset, length = token >> 4, (token & 15) + 2
                if offset == write:
                    return bytes(out[:raw])
                chunk = [offset + i & 4095 for i in range(length)]
            else:
                chunk = [-1]
            for place in chunk:
                byte = body[at] if place < 0 else window[place]
                at += place < 0
                out.append(byte)
                window[write] = byte
                write = write + 1 & 4095
    return bytes(out[:raw])


def message_html(data: bytes) -> str:
    """압축 RTF 본문의 HTML: HTML을 담은 RTF면 원래 HTML, 아니면 RTF의 문단·표를 HTML로 적은 것."""
    rtf = decompress(data)
    if b"\\fromhtml" in rtf[:4096]:
        return "".join(_Html(rtf).out)
    return _as_html("".join(Reader(rtf).stories[0].finish()))


def _as_html(body: str) -> str:
    """DOCX 본문 XML → 간단한 HTML(문단·표·첨자). 변경 추적은 받아들인 글, 숨김 글자는 뺀다."""
    root = read_xml(part_xml("document", f"<w:body>{body}</w:body>"))
    open_flow(root)
    return _blocks_html(root.find(w("body")))


def _blocks_html(parent) -> str:
    out = []
    for child in parent:
        if child.tag == w("p"):
            line, boxes = _inline_html(child)
            out.append(f"<p>{line}</p>{boxes}")
        elif child.tag == w("tbl"):
            rows, spans = [], {}   # spans: 열 → [시작 칸, 이어진 행 수]
            for tr in table_rows(child):
                cells = []
                for column, width, tc in row_cells(tr):
                    if cell_merge(tc) == "continue" and column in spans:
                        spans[column][1] += 1
                        continue
                    spans[column] = [width, 1, _blocks_html(tc)]
                    cells.append(spans[column])
                rows.append(cells)
            out.append("<table>" + "".join("<tr>" + "".join(f'<td colspan="{width}" rowspan="{height}">{text}</td>' for width, height, text in cells) + "</tr>"
                                           for cells in rows) + "</table>")
    return "".join(out)


def _inline_html(p) -> tuple[str, str]:
    """(문단 글, 문단에 달린 글상자)."""
    line, boxes = [], []
    for run in p.iter(w("r")):
        look = run.find(w("rPr"))
        if look is not None and look.find(w("vanish")) is not None:
            continue
        align = look.find(w("vertAlign")) if look is not None else None
        script = {"superscript": "sup", "subscript": "sub"}.get(align.get(w("val")) if align is not None else "", "")
        text = "".join(escape(el.text or "") if el.tag == w("t") else " " if el.tag == w("tab") else "<br>" if el.tag == w("br")
                       else escape(symbol_font_char(el.get(w("font")), int(el.get(w("char")), 16)) or SYMBOL_PLACEHOLDER) if el.tag == w("sym") else "" for el in run)
        line.append(f"<{script}>{text}</{script}>" if script and text else text)
        boxes += [_blocks_html(box) for box in run.iter(w("txbxContent"))]
    return "".join(line), "".join(boxes)
