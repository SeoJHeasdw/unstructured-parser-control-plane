"""Word 97~2003 문서(.doc) → 같은 뜻의 DOCX 사본. 이 사본을 Word 문서와 같은 경로(사본 보정·파서·원본 대조)로 읽는다.

병합 칸, 자동 번호, 위·아래첨자, 기호 글꼴, 변경 추적, 숨김 글자, 필드, 양식 칸, 각주·미주, 메모, 머리말·꼬리말, 글상자,
그림을 옮긴다. 쪽 모양(여백·줄 간격·테두리 굵기)은 옮기지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import struct
from xml.sax.saxutils import quoteattr, unescape

from app.format_readers import doc_binary as doc
from app.format_readers.doc_binary import DocFile, LegacyError, Level, number, sprms
from app.format_readers.docx_writer import ILLEGAL, NS, Package, Row, part_xml, picture_xml, relations, table_xml, textbox, xml_text
from app.format_readers.office_art import find_blip, options, records, store_entry

_FORMATS = ("decimal", "upperRoman", "lowerRoman", "upperLetter", "lowerLetter", "ordinal", "cardinalText", "ordinalText", "hex", "chicago",
            "ideographDigital", "japaneseCounting", "aiueo", "iroha", "decimalFullWidth", "decimalHalfWidth", "japaneseLegal",
            "japaneseDigitalTenThousand", "decimalEnclosedCircle", "decimalFullWidth2", "aiueoFullWidth", "irohaFullWidth", "decimalZero", "bullet",
            "ganada", "chosung", "decimalEnclosedFullstop", "decimalEnclosedParen", "decimalEnclosedCircleChinese", "ideographEnclosedCircle",
            "ideographTraditional", "ideographZodiac", "ideographZodiacTraditional", "taiwaneseCounting", "ideographLegalTraditional",
            "taiwaneseCountingThousand", "taiwaneseDigital", "chineseCounting", "chineseLegalSimplified", "chineseCountingThousand", "decimal",
            "koreanDigital", "koreanCounting", "koreanLegal", "koreanDigital2")
@dataclass
class _Paragraph:
    start: int
    end: int           # 끝 표시 글자의 자리
    mark: str
    style: int
    sprms: dict[int, bytes]
    depth: int
    row_end: bool
    cell_end: bool
    section: int | None = None


@dataclass
class _Notes:
    """본문의 글자 자리 → 딸린 글 번호."""
    footnotes: dict[int, int] = field(default_factory=dict)
    endnotes: dict[int, int] = field(default_factory=dict)
    comments: dict[int, int] = field(default_factory=dict)
    boxes: dict[int, list[tuple[int, int]]] = field(default_factory=dict)   # 자리 → 글상자 글 구간들
    pictures: dict[int, list[int]] = field(default_factory=dict)            # 자리 → 그림 창고 번호들


class Converter:
    def __init__(self, data: bytes):
        self.file = DocFile(data)
        self.package = Package()
        self.missing_pictures = 0
        self.objects = 0
        self.old_numbers = 0
        self.notes = _Notes()
        self.closed: set[int] = set()                # 문단에 구역 정보를 적은 구역
        self.relations: list[tuple[str, str]] = []   # 지금 쓰는 부분의 (종류, 대상)
        self._sections()
        self._collect()

    # -------------------------------------------------------- 자리 모으기

    def _sections(self) -> None:
        places, items = self.file.plc(doc.SED, 12)
        self.section_ends = {cp: index for index, cp in enumerate(places[1:])}
        self.first_pages = []
        for item in items:
            at = struct.unpack_from("<i", item, 2)[0]
            size = struct.unpack_from("<H", self.file.main, at)[0] if 0 <= at < len(self.file.main) - 2 else 0
            values = dict(sprms(self.file.main[at + 2:at + 2 + size])) if size else {}
            self.first_pages.append(bool(number(values.get(0x300A, b"\0"))))
        properties = self.file.blob(31)
        self.facing = bool(properties and properties[0] & 1)

    def _collect(self) -> None:
        file, notes = self.file, self.notes
        notes.footnotes = {cp: i for i, cp in enumerate(file.references(doc.FND_REF, 2))}
        notes.endnotes = {cp: i for i, cp in enumerate(file.references(doc.END_REF, 2))}
        notes.comments = {cp: i for i, cp in enumerate(file.references(doc.AND_REF, 30))}
        groups = file.shape_groups()
        self.store = self._store()
        pictures = self._shape_pictures()
        self.loose: dict[str, list[tuple[int, int]]] = {"body": [], "headers": []}
        for index, stories, part in ((doc.SPA_MOM, doc.TXBX_TXT, "body"), (doc.SPA_HDR, doc.HDR_TXBX_TXT, "headers")):
            base = file.parts[part][0]
            anchors = {anchor.shape: anchor.cp for anchor in file.anchors(index, base)}
            for start, end, item in file.stories(stories, "textboxes" if part == "body" else "header_textboxes", 22):
                if not file.text[start:end].strip("\r\x07 \0"):
                    continue
                shape = number(item[14:18], signed=True) if len(item) >= 18 else 0
                cp = anchors.get(shape, anchors.get(groups.get(shape, 0)))
                if cp is None:
                    self.loose[part].append((start, end))
                else:
                    notes.boxes.setdefault(cp, []).append((start, end))
            for shape, picture in pictures.items():
                cp = anchors.get(shape, anchors.get(groups.get(shape, 0)))
                if cp is not None:
                    notes.pictures.setdefault(cp, []).append(picture)

    def _store(self) -> list[tuple[int, int]]:
        """그림 창고 항목의 자리(DggInfo 안)."""
        blob, out = self.file.blob(doc.DGG), []
        for kind, _, start, stop in records(blob):
            if kind != 0xF000:
                break
            for inner, _, begin, end in records(blob, start, stop):
                if inner == 0xF001:
                    out = [(a, b) for entry, _, a, b in records(blob, begin, end) if entry == 0xF007]
            break
        return out

    def _shape_pictures(self) -> dict[int, int]:
        blob, out = self.file.blob(doc.DGG), {}

        def walk(start: int, stop: int, depth: int) -> None:
            for kind, head, a, b in records(blob, start, stop):
                if kind == 0xF004:
                    shape = next((struct.unpack_from("<i", blob, x)[0] for k, _, x, _ in records(blob, a, b) if k == 0xF00A), None)
                    picture = options(blob, a, b).get(0x0104)
                    if shape is not None and picture:
                        out[shape] = picture
                elif head & 0xF == 0xF and depth < 24:
                    walk(a, b, depth + 1)

        at = 0
        while at + 8 <= len(blob):
            head, kind, size = struct.unpack_from("<HHI", blob, at)
            if kind == 0xF000 and head & 0xF == 0xF:
                at += 8 + size
            elif kind == 0xF002 and head & 0xF == 0xF:
                walk(at + 8, min(at + 8 + size, len(blob)), 0)
                at += 8 + size
            else:
                at += 1
        return out

    # -------------------------------------------------------- 문단·표

    def paragraphs(self, start: int, end: int) -> list[_Paragraph]:
        text, out, begin = self.file.text, [], start
        for match in re.compile("[\r\x07\x0c]").finditer(text, start, end):
            cp = match.start()
            if match[0] == "\x0c" and cp + 1 not in self.section_ends:
                continue  # 쪽 나누기는 문단 안의 글자다
            out.append(self._paragraph(begin, cp))
            begin = cp + 1
        if text[begin:end].strip("\0"):
            out.append(self._paragraph(begin, end))
        return out

    def _paragraph(self, start: int, end: int) -> _Paragraph:
        mark = self.file.text[end:end + 1]
        style, grpprl = self.file.paragraph(min(end, len(self.file.text) - 1))
        values = dict(sprms(grpprl))
        flag = lambda code: bool(number(values.get(code, b"\0")))  # noqa: E731
        depth = number(values[doc.P_ITAP], signed=True) if doc.P_ITAP in values else int(flag(doc.P_IN_TABLE))
        if not flag(doc.P_IN_TABLE):
            depth = 0
        nested = depth > 1
        paragraph = _Paragraph(start, end, mark, style, values, max(depth, 0),
                               flag(doc.P_INNER_TTP) if nested else flag(doc.P_TTP) and mark == "\x07",
                               flag(doc.P_INNER_CELL) if nested else mark == "\x07",
                               self.section_ends.get(end + 1) if mark == "\x0c" else None)
        paragraph.vertical = {number(value[:1]): number(value[1:2]) for code, value in sprms(grpprl)  # type: ignore[attr-defined]
                              if code == doc.T_VERT_MERGE and len(value) >= 2}
        return paragraph

    def story(self, start: int, end: int) -> list[str]:
        items, out, at = self.paragraphs(start, end), [], 0
        while at < len(items):
            if items[at].depth:
                table, at = self._table(items, at, 1)
                out.append(table)
            else:
                out.append(self._paragraph_xml(items[at]))
                at += 1
        return out

    def _table(self, items: list[_Paragraph], at: int, level: int) -> tuple[str, int]:
        rows: list[Row] = []
        cells: list[list[str]] = []
        content: list[str] = []
        while at < len(items) and items[at].depth >= level:
            item = items[at]
            if item.depth > level:
                nested, at = self._table(items, at, level + 1)
                content.append(nested)
                continue
            at += 1
            if item.row_end:
                if content:
                    cells.append(content)
                rows.append(self._row(cells, item))
                cells, content = [], []
                continue
            content.append(self._paragraph_xml(item))
            if item.cell_end:
                cells.append(content)
                content = []
        if content:
            cells.append(content)
        if cells:
            rows.append(Row(cells, [], [], {}))
        return table_xml(rows), at

    @staticmethod
    def _row(cells: list[list[str]], item: _Paragraph) -> Row:
        value = item.sprms.get(doc.T_DEF, b"")
        edges: list[int] = []
        flags: list[int] = []
        if value:
            count = value[0]
            if len(value) >= 1 + 2 * (count + 1):
                edges = list(struct.unpack_from(f"<{count + 1}h", value, 1))
                body = value[1 + 2 * (count + 1):]
                flags = [struct.unpack_from("<H", body, 20 * i)[0] if 20 * i + 2 <= len(body) else 0 for i in range(count)]
        merge = item.sprms.get(doc.T_MERGE)
        if merge and len(merge) == 2:
            for i in range(merge[0], min(merge[1], len(flags))):
                flags[i] = flags[i] & ~3 | (2 if i == merge[0] else 1)
        fills: list[str] = []
        for code in (0xD612, 0xD616, 0xD60C):  # 칸 배경색(1~22·23~44·45~63번째 칸)
            shades = item.sprms.get(code, b"")
            fills += [_fill(shades[at:at + 10]) for at in range(0, len(shades) - 9, 10)]
        return Row(cells, edges, flags, item.vertical, fills, bool(number(item.sprms.get(doc.T_HEADER, b"\0"))))  # type: ignore[attr-defined]

    # -------------------------------------------------------- 문단 안

    def _numbering(self, values: dict[int, bytes]) -> str:
        if doc.P_ILFO not in values and doc.P_ILVL not in values:
            return ""
        out = f'<w:ilvl w:val="{number(values[doc.P_ILVL])}"/>' if doc.P_ILVL in values else ""
        if doc.P_ILFO in values:
            use = number(values[doc.P_ILFO], signed=True)
            if use == 2047:
                self.old_numbers += 1
            out += f'<w:numId w:val="{use if 0 < use <= len(self.file.uses) else 0}"/>'
        return f"<w:numPr>{out}</w:numPr>"

    def _paragraph_properties(self, values: dict[int, bytes]) -> str:
        outline = f'<w:outlineLvl w:val="{number(values[doc.P_OUTLINE])}"/>' if doc.P_OUTLINE in values else ""
        return self._numbering(values) + outline

    def _paragraph_xml(self, item: _Paragraph) -> str:
        file = self.file
        style = file.styles.get(item.style)
        properties = f'<w:pStyle w:val="{_style_id(style)}"/>' if style is not None and style.kind == 1 and item.style else ""
        properties += self._numbering(item.sprms)
        fill = _fill(item.sprms.get(0xC64D, b""))
        if fill:
            properties += f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>'
        mark = next((grpprl for _, _, grpprl in file.runs(item.end, item.end + 1)), b"") if item.end < len(file.text) else b""
        tracked = dict(sprms(mark))
        change = ("<w:ins/>" if number(tracked.get(doc.C_RMARK, b"\0")) else "") + ("<w:del/>" if number(tracked.get(doc.C_RMARK_DEL, b"\0")) else "")
        hidden = self._run_properties(tracked, item.style) if tracked.get(doc.C_VANISH) else ""
        if change or hidden:
            properties += f"<w:rPr>{change}{hidden}</w:rPr>"
        if doc.P_OUTLINE in item.sprms:
            properties += f'<w:outlineLvl w:val="{number(item.sprms[doc.P_OUTLINE])}"/>'
        if item.section is not None:
            self.closed.add(item.section)
            properties += self._section_xml(item.section)
        body = self._runs_xml(item.start, item.end, item.style)
        return "<w:p>" + (f"<w:pPr>{properties}</w:pPr>" if properties else "") + body + "</w:p>"

    def _toggle(self, values: dict[int, bytes], code: int, style: int) -> bool | None:
        """켜고 끄는 서식: 0·1은 그 값, 0x80은 스타일 그대로, 0x81은 스타일의 반대."""
        value = values.get(code)
        if value is None:
            return None
        raw = number(value)
        if raw == 0x80:
            return None
        if raw == 0x81:
            character = number(values[doc.C_ISTD]) if doc.C_ISTD in values else None
            base = self.file.style_value(character, code) if character is not None else None
            base = base if base is not None else self.file.style_value(style, code)
            return not (base and number(base) == 1)
        return bool(raw)

    def _run_properties(self, values: dict[int, bytes], style: int) -> str:
        out = ""
        character = self.file.styles.get(number(values[doc.C_ISTD])) if doc.C_ISTD in values else None
        if character is not None and character.kind == 2:
            out += f'<w:rStyle w:val="{_style_id(character)}"/>'
        fonts = [(name, self.file.font(number(values[code]))) for name, code in (("ascii", doc.C_FTC0), ("eastAsia", doc.C_FTC1), ("hAnsi", doc.C_FTC2)) if code in values]
        attributes = "".join(f" w:{name}={quoteattr(ILLEGAL.sub('', font))}" for name, font in fonts if font)
        if attributes:
            out += f"<w:rFonts{attributes}/>"
        for code, tag in ((doc.C_BOLD, "b"), (0x0836, "i"), (doc.C_STRIKE, "strike"), (doc.C_DSTRIKE, "dstrike"), (doc.C_VANISH, "vanish")):
            on = self._toggle(values, code, style)
            if on is not None:
                out += f"<w:{tag}/>" if on else f'<w:{tag} w:val="0"/>'
        if 0x6870 in values:
            red, green, blue, automatic = values[0x6870]
            out += f'<w:color w:val="{"auto" if automatic == 255 else f"{red:02X}{green:02X}{blue:02X}"}"/>'
        if doc.C_POS in values:
            out += f'<w:position w:val="{number(values[doc.C_POS], signed=True)}"/>'
        if doc.C_HPS in values:
            out += f'<w:sz w:val="{number(values[doc.C_HPS])}"/>'
        fill = _fill(values.get(0xCA71, b""))
        if fill:
            out += f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>'
        if doc.C_ISS in values:
            kind = {1: "superscript", 2: "subscript"}.get(number(values[doc.C_ISS]), "baseline")
            out += f'<w:vertAlign w:val="{kind}"/>'
        return out

    def _runs_xml(self, start: int, end: int, style: int) -> str:
        out: list[str] = []
        fields: list[str] = []      # 열린 필드: 'code'(명령) 또는 'result'(보이는 값)
        opened: list[list[int]] = []  # 열린 필드의 [시작 조각, 값 시작 조각]
        for cp, text, grpprl in self.file.runs(start, end):
            values = dict(sprms(grpprl))
            properties = self._run_properties(values, style)
            deleted, inserted = (bool(number(values.get(code, b"\0"))) for code in (doc.C_RMARK_DEL, doc.C_RMARK))
            open_ = f"<w:r>{f'<w:rPr>{properties}</w:rPr>' if properties else ''}"
            for body in self._pieces(cp, text, values, fields, deleted, end):
                if body.startswith('<w:fldChar w:fldCharType="begin"'):
                    opened.append([len(out), len(out)])
                elif body.startswith('<w:fldChar w:fldCharType="separate"') and opened:
                    opened[-1][1] = len(out) + 1
                elif body.startswith('<w:fldChar w:fldCharType="end"') and opened:
                    first, value = opened.pop()
                    link = self._link("".join(out[first:value])) if value > first else ""
                    if link:
                        out[first:] = [f"<w:hyperlink {link}>{''.join(out[value:])}</w:hyperlink>"]
                        continue
                run = f"{open_}{body}</w:r>" if not body.startswith("<w:commentReference") else f"<w:r>{body}</w:r>"
                if deleted:
                    run = f'<w:del w:id="0" w:author="">{run}</w:del>'
                elif inserted:
                    run = f'<w:ins w:id="0" w:author="">{run}</w:ins>'
                out.append(run)
        for _ in fields:  # 끝 표시가 다음 문단에 있는 필드는 문단마다 닫는다
            out.append('<w:r><w:fldChar w:fldCharType="end"/></w:r>')
        return "".join(out)

    def _link(self, code: str) -> str:
        """HYPERLINK 필드의 명령 → 링크 속성. 주소가 없으면(문서 안 이동) 책갈피 이름."""
        command = unescape("".join(re.findall(r"<w:instrText[^>]*>([^<]*)</w:instrText>", code)))
        match = re.match(r'\s*HYPERLINK\s+(?:(\\l)\s+)?"([^"]*)"', command)
        if not match or not match[2]:
            return ""
        if match[1]:
            return f"w:anchor={quoteattr(match[2])}"
        self.relations.append(("hyperlink", match[2].replace("\\\\", "\\")))
        return f'r:id="rId{len(self.relations)}"'

    def _pieces(self, cp: int, text: str, values: dict[int, bytes], fields: list[str], deleted: bool, end: int):
        """글 토막 → 실행 안에 둘 XML 조각들."""
        special = bool(number(values.get(doc.C_SPEC, b"\0")))
        if doc.C_SYMBOL in values and special:
            font, code = struct.unpack("<HH", values[doc.C_SYMBOL])
            for _ in text:
                yield f'<w:sym w:font={quoteattr(self.file.font(font) or "Symbol")} w:char="{code:04X}"/>'
            return
        plain: list[str] = []

        def flush():
            if plain:
                body = xml_text("".join(plain))
                plain.clear()
                if body:
                    tag = "instrText" if fields and fields[-1] == "code" else "delText" if deleted else "t"
                    yield f'<w:{tag} xml:space="preserve">{body}</w:{tag}>'

        for offset, char in enumerate(text):
            at = cp + offset
            if at in self.notes.footnotes or at in self.notes.endnotes:
                yield from flush()
                kind, index = ("footnote", self.notes.footnotes[at]) if at in self.notes.footnotes else ("endnote", self.notes.endnotes[at])
                custom = ' w:customMarkFollows="1"' if ord(char) >= 0x20 else ""
                yield f'<w:{kind}Reference{custom} w:id="{index + 1}"/>'
                if custom:
                    plain.append(char)
            elif ord(char) >= 0x20 or char == "\t":
                if char == "\t":
                    yield from flush()
                    yield "<w:tab/>"
                else:
                    plain.append(char)
            else:
                yield from flush()
                yield from self._control(at, char, values, fields, special, end)
        yield from flush()

    def _control(self, cp: int, char: str, values: dict[int, bytes], fields: list[str], special: bool, end: int):
        if char == "\x13":
            fields.append("code")
            yield f'<w:fldChar w:fldCharType="begin">{self._form_field(cp, end)}</w:fldChar>'
        elif char == "\x14":
            if fields:
                fields[-1] = "result"
                yield '<w:fldChar w:fldCharType="separate"/>'
        elif char == "\x15":
            if fields:
                fields.pop()
                yield '<w:fldChar w:fldCharType="end"/>'
        elif char == "\x0b":
            yield "<w:br/>"
        elif char == "\x0c":
            yield '<w:br w:type="page"/>'
        elif char == "\x0e":
            yield '<w:br w:type="column"/>'
        elif char == "\x1e":
            yield "<w:noBreakHyphen/>"
        elif char == "\x1f":
            yield "<w:softHyphen/>"
        elif char == "\x05" and cp in self.notes.comments:
            yield f'<w:commentReference w:id="{self.notes.comments[cp]}"/>'
        elif char == "\x01" and special and doc.C_PIC in values and not number(values.get(doc.C_FDATA, b"\0")):
            if number(values.get(doc.C_OLE2, b"\0")):
                return
            yield from self._inline_picture(number(values[doc.C_PIC]))
        elif char == "\x08":
            for picture in self.notes.pictures.get(cp, ()):
                yield from self._stored_picture(picture)
            for start, stop in self.notes.boxes.get(cp, ()):
                yield textbox("".join(self.story(start, stop)))

    # -------------------------------------------------------- 그림·양식

    def _drawing(self, found: tuple[str, bytes] | None):
        if found is None:
            self.missing_pictures += 1
            return
        name = self.package.picture(*found)
        self.relations.append(("image", f"media/{name}"))
        relation = f"rId{len(self.relations)}"
        yield picture_xml(name, relation, len(self.relations))

    def _inline_picture(self, at: int):
        data = self.file.data
        if at + 6 > len(data):
            self.missing_pictures += 1
            return
        size, header = struct.unpack_from("<iH", data, at)
        start, end = at + header, min(at + size, len(data))
        kind = struct.unpack_from("<H", data, at + 6)[0]
        if kind == 0x66 and start < end:  # 연결한 그림의 파일 이름
            start += 1 + data[start]
        yield from self._drawing(find_blip(data, start, end))

    def _stored_picture(self, index: int):
        blob = self.file.blob(doc.DGG)
        found = store_entry(blob, *self.store[index - 1], self.file.main) if 0 < index <= len(self.store) else None
        yield from self._drawing(found)

    def _form_field(self, cp: int, end: int) -> str:
        """양식 칸(체크 상자·목록·글 상자)의 값."""
        for at, text, grpprl in self.file.runs(cp + 1, end):
            for offset, char in enumerate(text):
                if char in "\x14\x15\x13":
                    return ""
                if char == "\x01":
                    values = dict(sprms(grpprl))
                    if number(values.get(doc.C_FDATA, b"\0")) and doc.C_PIC in values:
                        return _form_data(self.file.data, number(values[doc.C_PIC]))
        return ""

    # -------------------------------------------------------- 부분·묶음

    def _section_xml(self, index: int) -> str:
        return f"<w:sectPr>{''.join(self.header_references.get(index, []))}{'<w:titlePg/>' if index < len(self.first_pages) and self.first_pages[index] else ''}</w:sectPr>"

    def _part(self, name: str, root: str, body: str, attributes: str = "") -> None:
        self.package.files[f"word/{name}.xml"] = part_xml(root, body, attributes)
        if self.relations:
            self.package.files[f"word/_rels/{name}.xml.rels"] = relations(self.relations)

    def convert(self) -> bytes:
        file = self.file
        self.header_references: dict[int, list[str]] = {}
        parts: list[tuple[str, str]] = []   # (부분 이름, 관계 종류)
        shared: dict[tuple[str, str], int] = {}
        for index, (start, stop, _) in enumerate(file.stories(doc.HDD, "headers", 0)):
            section, slot = (index - 6) // 6, (index - 6) % 6
            if index < 6 or stop - start < 2 or slot in (0, 2) and not self.facing or slot in (4, 5) and not (section < len(self.first_pages) and self.first_pages[section]):
                continue
            kind = "header" if slot in (0, 1, 4) else "footer"
            self.relations = []
            boxes = [f"<w:p><w:r>{textbox(''.join(self.story(*box)))}</w:r></w:p>" for box in self.loose["headers"]]
            self.loose["headers"] = []
            content = "".join(self.story(start, stop) + boxes)
            if (kind, content) not in shared:  # 구역마다 복사해 둔 같은 머리말은 한 번만 적는다
                shared[kind, content] = len(parts) + 1
                name = f"{kind}{1 + sum(1 for _, each in parts if each == kind)}"
                self._part(name, "hdr" if kind == "header" else "ftr", content)
                parts.append((name, kind))
            use = {0: "even", 2: "even", 1: "default", 3: "default", 4: "first", 5: "first"}[slot]
            self.header_references.setdefault(section, []).append(f'<w:{kind}Reference w:type="{use}" r:id="rIdPart{shared[kind, content]}"/>')
        for name, root, tag, index, part in (("footnotes", "footnotes", "footnote", doc.FND_TXT, "footnotes"), ("endnotes", "endnotes", "endnote", doc.END_TXT, "endnotes")):
            references = self.notes.footnotes if tag == "footnote" else self.notes.endnotes
            if not references:
                continue
            self.relations = []
            stories = file.stories(index, part, 0)[:len(references)]
            body = "".join(f'<w:{tag} w:id="{i + 1}">{"".join(self.story(a, b)) or "<w:p/>"}</w:{tag}>' for i, (a, b, _) in enumerate(stories))
            separators = f'<w:{tag} w:type="separator" w:id="-1"><w:p/></w:{tag}><w:{tag} w:type="continuationSeparator" w:id="0"><w:p/></w:{tag}>'
            self._part(name, root, separators + body)
            parts.append((name, name))
        if self.notes.comments:
            self.relations = []
            self._part("comments", "comments", self._comments())
            parts.append(("comments", "comments"))
        self.relations = []
        body = self.story(*file.parts["body"])
        body += [f"<w:p><w:r>{textbox(''.join(self.story(*box)))}</w:r></w:p>" for box in self.loose["body"]]
        last = max(self.section_ends.values(), default=0)
        document = "".join(body) + (self._section_xml(last) if last not in self.closed else "")
        self._part("document", "document", f"<w:body>{document}</w:body>")
        inside = self.relations
        self.package.files["word/styles.xml"] = self._styles()
        self.package.files["word/numbering.xml"] = self._numbers()
        self.package.files["word/settings.xml"] = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:settings {NS}>'
                                                   f'{"<w:evenAndOddHeaders/>" if self.facing else ""}</w:settings>').encode()
        parts += [("styles", "styles"), ("numbering", "numbering"), ("settings", "settings")]
        linked = relations(inside).decode()
        extra = "".join(f'<Relationship Id="rIdPart{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{kind}" Target="{name}.xml"/>'
                        for i, (name, kind) in enumerate(parts, start=1))
        self.package.files["word/_rels/document.xml.rels"] = linked.replace("</Relationships>", extra + "</Relationships>").encode()
        return self.package.zip(parts)

    def _comments(self) -> str:
        owners, blob, at = [], self.file.blob(doc.ATN_OWNERS), 0
        while at + 2 <= len(blob):
            size = struct.unpack_from("<H", blob, at)[0]
            owners.append(blob[at + 2:at + 2 + 2 * size].decode("utf-16-le", "replace"))
            at += 2 + 2 * size
        _, items = self.file.plc(doc.AND_REF, 30)
        out = []
        for i, (start, stop, _) in enumerate(self.file.stories(doc.AND_TXT, "comments", 0)[:len(items)]):
            owner = struct.unpack_from("<h", items[i], 20)[0]
            author = owners[owner] if 0 <= owner < len(owners) else ""
            out.append(f'<w:comment w:id="{i}" w:author={quoteattr(ILLEGAL.sub("", author))}>{"".join(self.story(start, stop)) or "<w:p/>"}</w:comment>')
        return "".join(out)

    def _styles(self) -> bytes:
        out = []
        for index, style in sorted(self.file.styles.items()):
            if style.kind not in (1, 2):
                continue
            kind = "paragraph" if style.kind == 1 else "character"
            base = self.file.styles.get(style.base)
            values = dict(sprms(style.para))
            paragraph = self._paragraph_properties(values) if style.kind == 1 else ""
            run = self._run_properties(dict(sprms(style.char)), index)
            out.append(f'<w:style w:type="{kind}"{" w:default=" + quoteattr("1") if index == 0 else ""} w:styleId="{_style_id(style)}"><w:name w:val={quoteattr(_style_name(style))}/>'
                       + (f'<w:basedOn w:val="{_style_id(base)}"/>' if base is not None and base is not style else "")
                       + (f"<w:pPr>{paragraph}</w:pPr>" if paragraph else "") + (f"<w:rPr>{run}</w:rPr>" if run else "") + "</w:style>")
        return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:styles {NS}>{"".join(out)}</w:styles>'.encode("utf-8")

    def _level_xml(self, index: int, level: Level) -> str:
        kind = "none" if level.format == 255 else "numberInDash" if level.format == 57 else _FORMATS[level.format] if level.format < len(_FORMATS) else "decimal"
        run = self._run_properties(dict(sprms(level.char)), 0)
        return (f'<w:lvl w:ilvl="{index}"><w:start w:val="{level.start}"/><w:numFmt w:val="{kind}"/><w:lvlText w:val={quoteattr(ILLEGAL.sub("", level.text))}/>'
                f'{f"<w:rPr>{run}</w:rPr>" if run else ""}</w:lvl>')

    def _numbers(self) -> bytes:
        known = {item.lsid: i for i, item in enumerate(self.file.lists)}
        out = [f'<w:abstractNum w:abstractNumId="{i}">{"".join(self._level_xml(n, level) for n, level in enumerate(item.levels))}</w:abstractNum>'
               for i, item in enumerate(self.file.lists)]
        for i, use in enumerate(self.file.uses, start=1):
            if use.lsid not in known:
                continue
            override = "".join(f'<w:lvlOverride w:ilvl="{n}"><w:startOverride w:val="{start}"/></w:lvlOverride>' for n, start in use.starts.items())
            override += "".join(f'<w:lvlOverride w:ilvl="{n}">{self._level_xml(n, level)}</w:lvlOverride>' for n, level in use.levels.items())
            out.append(f'<w:num w:numId="{i}"><w:abstractNumId w:val="{known[use.lsid]}"/>{override}</w:num>')
        return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:numbering {NS}>{"".join(out)}</w:numbering>'.encode("utf-8")

def _fill(shade: bytes) -> str:
    """배경 서식(SHD) → 칠한 색. 무늬 1은 앞 색으로 가득 칠한 것이다. 색이 없으면 빈 글."""
    if len(shade) < 10:
        return ""
    color = shade[:4] if number(shade[8:10]) == 1 else shade[4:8]
    return "" if color[3] == 255 else f"{color[0]:02X}{color[1]:02X}{color[2]:02X}"


def _style_id(style) -> str:
    if style is None:
        return "s0"
    if style.kind == 1 and 1 <= style.builtin <= 9:
        return f"Heading{style.builtin}"
    if style.kind == 1 and style.builtin == 62:
        return "Title"
    return f"s{style.index}"


def _style_name(style) -> str:
    """기본 제공 스타일은 언어별 이름('제목 1') 대신 표준 이름으로 적어 제목 수준을 알 수 있게 한다."""
    if style.kind == 1:
        if style.builtin == 0:
            return "Normal"
        if 1 <= style.builtin <= 9:
            return f"heading {style.builtin}"
        if 19 <= style.builtin <= 27:
            return f"toc {style.builtin - 18}"
        if style.builtin == 62:
            return "Title"
    return ILLEGAL.sub("", style.name.split(",")[0]) or f"style {style.index}"


def _form_data(data: bytes, at: int) -> str:
    """양식 칸 자료(FFData) → DOCX의 ffData."""
    try:
        size, header = struct.unpack_from("<iH", data, at)
        cursor, end = at + header, at + size
        _, bits = struct.unpack_from("<IH", data, cursor)
        cursor += 10
        kind, result = bits & 3, bits >> 2 & 31

        def string(place: int) -> tuple[str, int]:
            length = struct.unpack_from("<H", data, place)[0]
            return data[place + 2:place + 2 + 2 * length].decode("utf-16-le", "replace"), place + 2 + 2 * length + 2

        name, cursor = string(cursor)
        label = f"<w:name w:val={quoteattr(ILLEGAL.sub('', name))}/>"
        if kind == 0:
            return f"<w:ffData>{label}<w:textInput/></w:ffData>"
        default = struct.unpack_from("<H", data, cursor)[0]
        cursor += 2
        chosen = default if result == 25 else result
        if kind == 1:
            return f'<w:ffData>{label}<w:checkBox><w:default w:val="{int(bool(default))}"/><w:checked w:val="{int(bool(chosen))}"/></w:checkBox></w:ffData>'
        for _ in range(5):
            _, cursor = string(cursor)
        extended, count = struct.unpack_from("<HH", data, cursor)
        cursor += 6 if extended == 0xFFFF else 4
        entries = []
        for _ in range(min(count, 200)):
            if cursor + 2 > end:
                break
            length = struct.unpack_from("<H", data, cursor)[0]
            entries.append(data[cursor + 2:cursor + 2 + 2 * length].decode("utf-16-le", "replace"))
            cursor += 2 + 2 * length
        listed = "".join(f"<w:listEntry w:val={quoteattr(ILLEGAL.sub('', entry))}/>" for entry in entries)
        return f'<w:ffData>{label}<w:ddList><w:result w:val="{chosen}"/>{listed}</w:ddList></w:ffData>'
    except struct.error:
        return ""


def convert(data: bytes) -> tuple[bytes, Converter]:
    try:
        converter = Converter(data)
        return converter.convert(), converter
    except (struct.error, IndexError, RecursionError) as exc:
        raise LegacyError("Word 97~2003 문서의 구조가 손상되어 끝까지 읽을 수 없습니다.") from exc
