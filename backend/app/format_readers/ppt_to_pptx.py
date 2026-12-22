"""PowerPoint 97~2003 발표 파일(.ppt) → 같은 뜻의 PPTX 사본. 이 사본을 PPTX와 같은 경로(사본 보정·파서·원본 대조)로 읽는다.

슬라이드 순서, 제목·본문·글상자 글, 위·아래첨자, 기호 글꼴, 글머리표·자동 번호, 표(병합 포함), 그림, 숨긴 슬라이드, 발표자 메모를 옮긴다([MS-PPT]).
마스터·전환·애니메이션은 옮기지 않는다. 매크로와 OLE 개체는 실행하지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import io
import re
import struct

from app.cfb import CfbError, CompoundFile
from app.format_readers.doc_binary import LegacyError
from app.format_readers.office_art import options, records, store_entry

_ILLEGAL = re.compile("[\x00-\x08\x0c\x0e-\x1f\ufffe\uffff]")
_TITLES = (0, 6)
_BODIES = (1, 5, 7, 8)
_NOTES = 2
_SCHEMES = ("alphaLcPeriod", "alphaUcPeriod", "arabicParenR", "arabicPeriod", "romanLcParenBoth", "romanLcParenR", "romanLcPeriod", "romanUcPeriod",
            "alphaLcParenBoth", "alphaLcParenR", "alphaUcParenBoth", "alphaUcParenR", "arabicParenBoth", "arabicPlain", "romanUcParenBoth", "romanUcParenR",
            "ea1ChsPlain", "ea1ChsPeriod", "circleNumDbPlain", "circleNumWdWhitePlain", "circleNumWdBlackPlain", "ea1ChtPlain", "ea1ChtPeriod",
            "arabic1Minus", "arabic2Minus", "hebrew2Minus", "ea1JpnKorPlain", "ea1JpnKorPeriod", "arabicDbPlain", "arabicDbPeriod")


@dataclass
class Run:
    text: str
    position: int = 0         # 위첨자 +, 아래첨자 -(%)
    font: str | None = None
    symbol: str | None = None
    bold: bool | None = None
    color: str | None = None


@dataclass
class Paragraph:
    runs: list[Run]
    level: int = 0
    bullet: bool | None = None
    char: str | None = None
    scheme: str | None = None
    start: int = 1


@dataclass
class TextBody:
    kind: int
    paragraphs: list[Paragraph] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join("".join(run.text for run in paragraph.runs) for paragraph in self.paragraphs)


@dataclass
class Shape:
    box: tuple[int, int, int, int]         # 왼쪽, 위, 오른쪽, 아래(1/576인치)
    body: TextBody | None = None
    picture: int = 0
    table: list[Shape] | None = None
    fill: str | None = None                # 불투명하게 칠한 색(뒤의 글을 가린다)


@dataclass
class Slide:
    shapes: list[Shape]
    hidden: bool = False
    notes: str = ""


@dataclass
class Atom:
    kind: int
    instance: int
    start: int
    stop: int
    container: bool


class _Inside:
    """묶음 파일 안의 저장소 하나를 뿌리처럼 읽는다."""

    def __init__(self, cfb: CompoundFile, storage: str):
        self.cfb, self.storage = cfb, storage

    def find(self, path: str):
        return self.cfb.find(f"{self.storage}/{path}")

    def read(self, path: str, limit: int = 100 * 1024 * 1024) -> bytes:
        return self.cfb.read(f"{self.storage}/{path}", limit)


class PptFile:
    def __init__(self, data: bytes):
        try:
            cfb = CompoundFile(data)
            if cfb.find("PP40") or cfb.find("Text_Content") and not cfb.find("PP97_DUALSTORAGE"):
                raise LegacyError("PowerPoint 95 이전 판으로 저장한 파일입니다. PowerPoint에서 열어 PPTX로 저장한 사본이 필요합니다.", "old_version")
            if cfb.find("PP97_DUALSTORAGE"):  # 95판과 97판을 함께 저장한 파일
                cfb = _Inside(cfb, "PP97_DUALSTORAGE")
            self.data = cfb.read("PowerPoint Document", limit=1 << 31)
            user = cfb.read("Current User")
            self.pictures = cfb.read("Pictures", limit=1 << 31) if cfb.find("Pictures") else b""
        except CfbError as exc:
            raise LegacyError("PowerPoint 97~2003 파일 구조를 읽을 수 없습니다.") from exc
        if len(user) >= 20 and struct.unpack_from("<I", user, 12)[0] == 0xF3D1C4DF:
            raise LegacyError("암호가 걸린 PowerPoint 파일입니다. 암호를 해제한 사본이 필요합니다.", "encrypted")
        self.missing_pictures = self.missing_slides = 0
        self.loose: list[Atom] | None = None
        self.places = self._places(struct.unpack_from("<I", user, 16)[0] if len(user) >= 20 else 0)
        self.document = self._document()
        head = self.find(self.document, 0x03E9)
        self.size = struct.unpack_from("<ii", self.data, head.start) if head and head.stop - head.start >= 8 else (5760, 4320)
        self.fonts = self._fonts()
        self.store = self._store()
        self.slides = self._slides()

    def atoms(self, start: int, stop: int) -> list[Atom]:
        return [Atom(kind, head >> 4, a, b, head & 0xF == 0xF) for kind, head, a, b in records(self.data, start, stop)]

    def inside(self, atom: Atom) -> list[Atom]:
        return self.atoms(atom.start, atom.stop)

    def find(self, atom: Atom, kind: int) -> Atom | None:
        return next((item for item in self.inside(atom) if item.kind == kind), None)

    def every(self, atom: Atom, kind: int):
        for item in self.inside(atom):
            if item.kind == kind:
                yield item
            elif item.container:
                yield from self.every(item, kind)

    # -------------------------------------------------------- 자리표

    def _places(self, edit: int) -> dict[int, int]:
        """저장할 때마다 덧붙은 자리표를 최신 것부터 읽는다: 개체 번호 → 자리."""
        out: dict[int, int] = {}
        self.root = 0
        for _ in range(1000):
            if not 0 < edit + 8 <= len(self.data):
                break
            _, kind, size = struct.unpack_from("<HHI", self.data, edit)
            if kind != 0x0FF5 or size < 28:
                break
            _, _, before, directory, document = struct.unpack_from("<IIIII", self.data, edit + 8)
            if not self.root:
                self.root = document
            _, kind, size = struct.unpack_from("<HHI", self.data, directory)
            at, stop = directory + 8, min(directory + 8 + size, len(self.data))
            while kind == 0x1772 and at + 4 <= stop:
                value = struct.unpack_from("<I", self.data, at)[0]
                first, count = value & 0xFFFFF, value >> 20
                at += 4
                for i in range(count):
                    if at + 4 > stop:
                        break
                    out.setdefault(first + i, struct.unpack_from("<I", self.data, at)[0])
                    at += 4
            if before == edit or not before:
                break
            edit = before
        return out

    def _atom(self, place: int | None, kind: int) -> Atom | None:
        if place is None or place + 8 > len(self.data):
            return None
        head, found, size = struct.unpack_from("<HHI", self.data, place)
        return Atom(found, head >> 4, place + 8, min(place + 8 + size, len(self.data)), True) if found == kind else None

    def _document(self) -> Atom:
        found = self._atom(self.places.get(self.root), 0x03E8)
        found = found or next((atom for atom in reversed(self.atoms(0, len(self.data))) if atom.kind == 0x03E8), None)
        if found is None:
            raise LegacyError("PowerPoint 파일에서 문서 정보를 찾을 수 없습니다.")
        return found

    def _fonts(self) -> list[str]:
        names: dict[int, str] = {}
        for atom in self.every(self.document, 0x0FB7):
            names[atom.instance] = self.data[atom.start:atom.start + 64].decode("utf-16-le", "replace").split("\0", 1)[0]
        return [names.get(i, "") for i in range(max(names, default=-1) + 1)]

    def _store(self) -> list[tuple[int, int]]:
        group = self.find(self.document, 0x040B)
        if group is None:
            return []
        return [(atom.start, atom.stop) for atom in self.every(group, 0xF007)]

    def picture(self, number: int) -> tuple[str, bytes] | None:
        return store_entry(self.data, *self.store[number - 1], self.pictures) if 0 < number <= len(self.store) else None

    # -------------------------------------------------------- 슬라이드

    def _slides(self) -> list[Slide]:
        notes: dict[int, str] = {}
        out: list[Slide] = []
        listing = [atom for atom in self.inside(self.document) if atom.kind == 0x0FF0]
        for atom in sorted(listing, key=lambda item: -item.instance):  # 메모(2)를 먼저 읽는다
            if atom.instance not in (0, 2):
                continue
            for persist, outline in self._entries(atom):
                place, _, _, number = struct.unpack_from("<IIiI", self.data, persist.start)
                if atom.instance == 2:
                    page = self._atom(self.places.get(place), 0x03F0)
                    head = self.find(page, 0x03F1) if page else None
                    if head is None:
                        continue
                    shapes = self._shapes(page, [])
                    notes[struct.unpack_from("<I", self.data, head.start)[0]] = "\n".join(
                        shape.body.text for shape in shapes if shape.body and shape.body.kind == _NOTES and shape.body.text.strip())
                    continue
                page = self._page(place)
                if page is None:
                    continue
                show = self.find(page, 0x03F9)
                hidden = bool(show and show.stop - show.start >= 12 and struct.unpack_from("<H", self.data, show.start + 10)[0] & 4)
                out.append(Slide(self._shapes(page, outline), hidden, notes.get(number, "")))
        return out

    def _page(self, place: int) -> Atom | None:
        """슬라이드 자리. 저장 기록이 손상되어 자리표에 없으면 자리표가 모르는 슬라이드를 파일에 놓인 순서로 쓴다."""
        page = self._atom(self.places.get(place), 0x03EE)
        if page is None:
            if self.loose is None:
                known = {at + 8 for at in self.places.values()}
                self.loose = [atom for atom in self.atoms(0, len(self.data)) if atom.kind == 0x03EE and atom.start not in known]
            page = self.loose.pop(0) if self.loose else None
            self.missing_slides += page is None
        return page

    def _entries(self, listing: Atom) -> list[tuple[Atom, list[TextBody]]]:
        """슬라이드 목록: (슬라이드 정보, 개요에 저장된 제목·본문 글)."""
        out: list[tuple[Atom, list[TextBody]]] = []
        block: list[Atom] = []

        def close():
            if out and block:
                out[-1][1].extend(self._bodies(block))
            block.clear()

        for atom in self.inside(listing):
            if atom.kind == 0x03F3:
                close()
                out.append((atom, []))
            else:
                block.append(atom)
        close()
        return out

    def _shapes(self, page: Atom, outline: list[TextBody]) -> list[Shape]:
        drawing = self.find(page, 0x040C)
        root = next(self.every(drawing, 0xF003), None) if drawing else None
        out: list[Shape] = []
        used: set[int] = set()
        if root is not None:
            self._group(root, outline, used, out, top=True)
        for index, body in enumerate(outline):  # 도형이 가리키지 않는 개요 글
            if index not in used and body.text.strip():
                out.append(Shape((0, 0, 0, 0), body))
        return out

    def _group(self, group: Atom, outline: list[TextBody], used: set[int], out: list[Shape], top: bool = False) -> None:
        members = self.inside(group)
        table = False
        if not top and members and members[0].kind == 0xF004:
            table = bool(options(self.data, members[0].start, members[0].stop).get(0x039F, 0) & 1)
        target: list[Shape] = [] if table else out
        for index, member in enumerate(members):
            if member.kind == 0xF003:
                self._group(member, outline, used, target)
            elif member.kind == 0xF004 and index:
                shape = self._shape(member, outline, used)
                if shape is not None:
                    target.append(shape)
                for inner in self.inside(member):  # 길이가 잘못 적혀 다음 도형을 품은 도형
                    if inner.kind == 0xF004 and (shape := self._shape(inner, outline, used)) is not None:
                        target.append(shape)
        if table and target:
            box = (min(s.box[0] for s in target), min(s.box[1] for s in target), max(s.box[2] for s in target), max(s.box[3] for s in target))
            out.append(Shape(box, table=target))

    def _shape(self, atom: Atom, outline: list[TextBody], used: set[int]) -> Shape | None:
        shape = Shape((0, 0, 0, 0))
        for item in self.inside(atom):
            if item.kind == 0xF010 and item.stop - item.start >= 8:
                if item.stop - item.start >= 16:
                    top, left, right, bottom = struct.unpack_from("<4i", self.data, item.start)
                else:
                    top, left, right, bottom = struct.unpack_from("<4h", self.data, item.start)
                shape.box = (left, top, right, bottom)
            elif item.kind == 0xF00F and item.stop - item.start >= 16:
                shape.box = struct.unpack_from("<4i", self.data, item.start)
            elif item.kind == 0xF00D:
                inner = self.inside(item)
                reference = next((each for each in inner if each.kind == 0x0F9E), None)
                if reference is not None:
                    index = struct.unpack_from("<i", self.data, reference.start)[0]
                    if 0 <= index < len(outline):
                        shape.body = outline[index]
                        used.add(index)
                else:
                    numbered = self._numbers(atom)
                    bodies = self._bodies(inner, numbered)
                    shape.body = bodies[0] if bodies else None
                if any(each.kind in (0x0FD8, 0x0FF7, 0x0FF8, 0x0FFA, 0x0FF9) for each in inner) and shape.body and shape.body.text.strip() in ("*", ""):
                    shape.body = None  # 쪽 번호·날짜·바닥글 자리
        left, top, right, bottom = shape.box
        shape.box = (min(left, right), min(top, bottom), max(left, right), max(top, bottom))
        settings = options(self.data, atom.start, atom.stop)
        shape.picture = settings.get(0x0104, 0)
        painted = settings.get(0x01BF, 0)
        if painted & 0x00100010 == 0x00100010 and not settings.get(0x0180, 0) and settings.get(0x0182, 0x10000) >= 0x10000:
            shape.fill = _color(settings.get(0x0181, 0x00FFFFFF))
        return shape if shape.picture or shape.body or shape.fill else None

    # -------------------------------------------------------- 글과 글 서식

    def _numbers(self, atom: Atom) -> list[tuple[str, int] | None]:
        """자동 번호(PowerPoint 2000 확장): 서식 토막 번호 → (번호 모양, 시작 값)."""
        found = next(self.every(atom, 0x0FAC), None)
        if found is None:
            return []
        out: list[tuple[str, int] | None] = []
        at, stop = found.start, found.stop
        try:
            while at + 4 <= stop:
                masks = struct.unpack_from("<I", self.data, at)[0]
                at += 4
                numbered, scheme = False, None
                if masks & 1 << 23:
                    at += 2
                if masks & 1 << 25:
                    numbered = struct.unpack_from("<h", self.data, at)[0] != 0
                    at += 2
                if masks & 1 << 24:
                    kind, start = struct.unpack_from("<HH", self.data, at)
                    scheme = (_SCHEMES[kind] if kind < len(_SCHEMES) else "arabicPeriod", max(start, 1))
                    at += 4
                extra = struct.unpack_from("<I", self.data, at)[0]
                at += 4 + (2 if extra & 1 << 21 else 0) + (2 if extra & 1 << 20 else 0) + (4 if extra & 1 << 24 else 0)
                special = struct.unpack_from("<I", self.data, at)[0]
                at += 4 + 2 * bin(special & 7).count("1") + (2 if special & 1 << 5 else 0) + (4 if special & 1 << 6 else 0)
                out.append((scheme or ("arabicPeriod", 1)) if numbered else None)
        except struct.error:
            pass
        return out

    def _bodies(self, atoms: list[Atom], numbered: list | None = None) -> list[TextBody]:
        out: list[TextBody] = []
        text, style = None, None

        def close():
            if out and text is not None:
                out[-1].paragraphs = self._paragraphs(text, style, numbered or [])

        for atom in atoms:
            if atom.kind == 0x0F9F:
                close()
                out.append(TextBody(struct.unpack_from("<I", self.data, atom.start)[0]))
                text, style = None, None
            elif atom.kind == 0x0FA0:
                text = self.data[atom.start:atom.stop].decode("utf-16-le", "surrogatepass")
            elif atom.kind == 0x0FA8:
                text = self.data[atom.start:atom.stop].decode("latin-1")
            elif atom.kind == 0x0FA1:
                style = atom
        close()
        return out

    def _paragraphs(self, text: str, style: Atom | None, numbered: list) -> list[Paragraph]:
        length = len(text.encode("utf-16-le", "surrogatepass")) // 2
        units = text if length == len(text) else "".join(map(chr, struct.unpack(f"<{length}H", text.encode("utf-16-le", "surrogatepass"))))
        paragraph_runs, character_runs = self._styles(style, length) if style is not None else ([], [])
        out: list[Paragraph] = []
        start = 0
        for line in units.split("\r"):
            stop = start + len(line)
            level, flags, char = next(((a, b, c) for end, a, b, c in paragraph_runs if start < end), (0, None, None))
            paragraph = Paragraph([], level, flags, char)
            at, begun = 0, start
            for end, position, font, symbol, bold, color, extension in character_runs or [(length + 1, 0, None, None, None, None, None)]:
                if end <= begun:
                    continue
                piece = units[begun:min(end, stop)]
                if piece:
                    shown = _ILLEGAL.sub("", piece.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace"))
                    paragraph.runs.append(Run(shown, position, self._font(font), self._font(symbol), bold, color))
                if not at and extension is not None and extension < len(numbered) and numbered[extension]:
                    paragraph.scheme, paragraph.start = numbered[extension]
                at += 1
                begun = min(end, stop)
                if begun >= stop:
                    break
            out.append(paragraph)
            start = stop + 1
        while out and not out[-1].runs:
            out.pop()
        return out

    def _font(self, index: int | None) -> str | None:
        return self.fonts[index] or None if index is not None and 0 <= index < len(self.fonts) else None

    def _styles(self, atom: Atom, length: int):
        """글 서식 토막: 문단 [(끝, 수준, 글머리표, 글머리 글자)], 글자 [(끝, 올림, 글꼴, 기호 글꼴, 굵게, 색, 확장 번호)]."""
        data, at, stop = self.data, atom.start, atom.stop
        paragraphs, characters = [], []
        try:
            total = 0
            while total <= length and at + 6 <= stop:
                count, level, masks = struct.unpack_from("<IHI", data, at)
                at += 10
                flags = char = None
                if masks & 0xF:
                    value = struct.unpack_from("<H", data, at)[0]
                    flags = bool(value & 1) if masks & 1 else None
                    at += 2
                if masks & 0x80:
                    char = chr(struct.unpack_from("<H", data, at)[0])
                    at += 2
                for bit, size in ((0x10, 2), (0x40, 2), (0x20, 4), (0x800, 2), (0x1000, 2), (0x2000, 2), (0x4000, 2), (0x100, 2), (0x400, 2), (0x8000, 2)):
                    at += size if masks & bit else 0
                if masks & 0x100000:
                    at += 2 + 4 * struct.unpack_from("<H", data, at)[0]
                at += (2 if masks & 0x10000 else 0) + (2 if masks & 0xE0000 else 0) + (2 if masks & 0x200000 else 0)
                total += count
                paragraphs.append((total, min(level, 8), flags, char))
            total = 0
            while total <= length and at + 8 <= stop:
                count, masks = struct.unpack_from("<II", data, at)
                at += 8
                bold = extension = font = symbol = color = None
                position = 0
                if masks & 0xFFFF:
                    value = struct.unpack_from("<H", data, at)[0]
                    bold = bool(value & 1) if masks & 1 else None
                    extension = value >> 10 & 0xF
                    at += 2
                if masks & 0x10000:
                    font = struct.unpack_from("<H", data, at)[0]
                    at += 2
                if masks & 0x200000:
                    at += 2
                if masks & 0x400000:
                    at += 2
                if masks & 0x800000:
                    symbol = struct.unpack_from("<H", data, at)[0]
                    at += 2
                if masks & 0x20000:
                    at += 2
                if masks & 0x40000:
                    red, green, blue, scheme = data[at:at + 4]
                    color = f"{red:02X}{green:02X}{blue:02X}" if scheme == 0xFE else None
                    at += 4
                if masks & 0x80000:
                    position = struct.unpack_from("<h", data, at)[0]
                    at += 2
                total += count
                characters.append((total, position, font, symbol, bold, color, extension))
        except struct.error:
            pass
        return paragraphs, characters


# ---------------------------------------------------------------- PPTX 쓰기

def _color(value: int) -> str:
    red, green, blue, scheme = value & 0xFF, value >> 8 & 0xFF, value >> 16 & 0xFF, value >> 24
    return "FFFFFF" if scheme else f"{red:02X}{green:02X}{blue:02X}"


_UNIT = 914400 // 576  # 1/576인치 → EMU


def _fill(frame, body: TextBody, listed: bool) -> None:
    from pptx.dml.color import RGBColor
    from pptx.oxml.ns import qn
    for index, paragraph in enumerate(body.paragraphs):
        target = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        properties = target._p.get_or_add_pPr()
        if paragraph.level:
            properties.set("lvl", str(paragraph.level))
        if any(run.text.strip() for run in paragraph.runs):
            if paragraph.scheme:
                number = properties.makeelement(qn("a:buAutoNum"), {"type": paragraph.scheme, **({"startAt": str(paragraph.start)} if paragraph.start > 1 else {})})
                properties.append(number)
            elif listed and paragraph.bullet is not False or paragraph.bullet:
                properties.append(properties.makeelement(qn("a:buChar"), {"char": "•"}))
            elif listed:
                properties.append(properties.makeelement(qn("a:buNone"), {}))
        for run in paragraph.runs:
            for number, piece in enumerate(re.split("\x0b", run.text)):
                if number:
                    target.add_line_break()
                if not piece:
                    continue
                each = target.add_run()
                each.text = piece
                if run.position:
                    each._r.get_or_add_rPr().set("baseline", str(run.position * 1000))
                if run.bold is not None:
                    each.font.bold = run.bold
                if run.color:
                    each.font.color.rgb = RGBColor.from_string(run.color)
                if run.font:
                    each.font.name = run.font
                if run.symbol:
                    symbol = each._r.get_or_add_rPr()
                    symbol.append(symbol.makeelement(qn("a:sym"), {"typeface": run.symbol}))


def _marks(values: list[int], tolerance: int = 6) -> list[int]:
    out: list[int] = []
    for value in sorted(values):
        if not out or value - out[-1] > tolerance:
            out.append(value)
    return out


def _add_table(slide, shape: Shape) -> bool:
    """칸 도형들의 자리로 표를 만든다: 여러 눈금에 걸친 칸은 병합 칸이다. 글이 있는 칸의 자리가 겹치면 만들지 않는다."""
    filled = lambda cell: bool(cell.body and cell.body.text.strip())  # noqa: E731
    cells = [cell for cell in shape.table if cell.box[2] - cell.box[0] > 6 and cell.box[3] - cell.box[1] > 6]
    if sum(map(filled, cells)) != sum(map(filled, shape.table)):
        return False
    xs, ys = _marks([x for cell in cells for x in (cell.box[0], cell.box[2])]), _marks([y for cell in cells for y in (cell.box[1], cell.box[3])])
    if len(xs) < 2 or len(ys) < 2:
        return False
    place = lambda marks, value: min(range(len(marks)), key=lambda i: abs(marks[i] - value))  # noqa: E731
    taken: set[tuple[int, int]] = set()
    placed: list[tuple[Shape, set[tuple[int, int]]]] = []
    for cell in sorted(cells, key=lambda cell: not filled(cell)):  # 글이 있는 칸부터 자리를 잡는다
        column, end_column, row, end_row = place(xs, cell.box[0]), place(xs, cell.box[2]), place(ys, cell.box[1]), place(ys, cell.box[3])
        spots = {(r, c) for r in range(row, max(end_row, row + 1)) for c in range(column, max(end_column, column + 1))}
        if spots & taken or row >= len(ys) - 1 or column >= len(xs) - 1:
            if filled(cell):
                return False
            continue
        taken |= spots
        placed.append((cell, spots))
    left, top, right, bottom = shape.box
    table = slide.shapes.add_table(len(ys) - 1, len(xs) - 1, left * _UNIT, top * _UNIT, max(right - left, 1) * _UNIT, max(bottom - top, 1) * _UNIT).table
    for cell, spots in placed:
        target = table.cell(*min(spots))
        if len(spots) > 1:
            target.merge(table.cell(*max(spots)))
        if cell.body:
            _fill(target.text_frame, cell.body, False)
    return True


def convert(data: bytes) -> tuple[bytes, PptFile]:
    from pptx import Presentation
    from pptx.util import Emu
    try:
        file = PptFile(data)
    except (struct.error, IndexError, RecursionError) as exc:
        raise LegacyError("PowerPoint 97~2003 파일의 구조가 손상되어 끝까지 읽을 수 없습니다.") from exc
    target = Presentation()
    if all(576 <= value <= 32256 for value in file.size):
        target.slide_width, target.slide_height = (value * _UNIT for value in file.size)
    for source in file.slides:
        title = next((shape for shape in source.shapes if shape.body and shape.body.kind in _TITLES and shape.body.text.strip()), None)
        slide = target.slides.add_slide(target.slide_layouts[5 if title else 6])
        if source.hidden:
            slide._element.set("show", "0")
        for shape in source.shapes:
            left, top, right, bottom = shape.box
            place = [Emu(max(value, minimum) * _UNIT) for value, minimum in ((left, -10000), (top, -10000), (right - left, 1), (bottom - top, 1))]
            if shape.table:
                if not _add_table(slide, shape):
                    for cell in shape.table:
                        if cell.body and cell.body.text.strip():
                            _fill(slide.shapes.add_textbox(*place).text_frame, cell.body, False)
                continue
            if shape.picture:
                _add_picture(file, slide, shape.picture, place)
            if shape.body is None or not shape.body.text.strip():
                if shape.fill and not shape.picture:
                    _paint(slide.shapes.add_shape(1, *place), shape.fill)
                continue
            if shape is title:
                holder = slide.shapes.title
                holder.left, holder.top, holder.width, holder.height = place
                slide.shapes._spTree.append(holder._element)  # 원래 놓인 순서를 지킨다
                _fill(holder.text_frame, shape.body, False)
            else:
                box = slide.shapes.add_textbox(*place)
                if shape.fill:
                    _paint(box, shape.fill)
                _fill(box.text_frame, shape.body, shape.body.kind in _BODIES)
        if source.notes.strip():
            slide.notes_slide.notes_text_frame.text = _ILLEGAL.sub("", source.notes.replace("\x0b", "\n"))
    out = io.BytesIO()
    target.save(out)
    return out.getvalue(), file


def _paint(shape, color: str) -> None:
    from pptx.dml.color import RGBColor
    shape.fill.solid()
    shape.fill.fore_color.rgb = RGBColor.from_string(color)


def _add_picture(file: PptFile, slide, number: int, place) -> None:
    found = file.picture(number)
    if found is None:
        file.missing_pictures += 1
        return
    try:
        slide.shapes.add_picture(io.BytesIO(found[1]), *place)
    except Exception:  # noqa: BLE001 — python-pptx가 다루지 않는 그림 형식(메타파일 등)
        file.missing_pictures += 1
