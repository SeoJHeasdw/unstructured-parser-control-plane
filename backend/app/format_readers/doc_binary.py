"""Word 97~2003 문서(.doc)의 이진 구조 판독([MS-DOC]). 글자·서식·표·번호·각주·메모·글상자를 뜻 그대로 꺼낸다.

DOCX로 옮겨 쓰는 일은 doc_to_docx.py가 한다. 외부 프로그램을 부르지 않고 매크로·OLE 개체를 실행하지 않는다.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
import struct

from app.cfb import CfbError, CompoundFile


class LegacyError(Exception):
    """code: encrypted(암호) · old_version(Word 95 이전) · damaged(구조를 따라갈 수 없음)."""

    def __init__(self, message: str, code: str = "damaged"):
        super().__init__(message)
        self.code = code


# FibRgFcLcb의 (위치, 크기) 쌍 번호
STSHF, FND_REF, FND_TXT, AND_REF, AND_TXT, SED, HDD, BTE_CHPX, BTE_PAPX, FFN = 1, 2, 3, 4, 5, 6, 11, 12, 13, 15
CLX, ATN_OWNERS, SPA_MOM, SPA_HDR, END_REF, END_TXT, DGG, TXBX_TXT, HDR_TXBX_TXT, PLF_LST, PLF_LFO = 33, 36, 40, 41, 46, 47, 50, 56, 58, 73, 74

# 글자 서식(sprm)
C_RMARK_DEL, C_RMARK, C_FDATA, C_OLE2, C_SPEC, C_VANISH, C_STRIKE, C_DSTRIKE = 0x0800, 0x0801, 0x0806, 0x080A, 0x0855, 0x083C, 0x0837, 0x2A53
C_ISS, C_POS, C_FTC0, C_FTC1, C_FTC2, C_ISTD, C_SYMBOL, C_PIC, C_BOLD, C_HPS = 0x2A48, 0x4845, 0x4A4F, 0x4A50, 0x4A51, 0x4A30, 0x6A09, 0x6A03, 0x0835, 0x4A43
# 문단·표 서식
P_ISTD, P_IN_TABLE, P_TTP, P_ILVL, P_ILFO, P_ITAP, P_INNER_CELL, P_INNER_TTP, P_OUTLINE = (
    0x4600, 0x2416, 0x2417, 0x260A, 0x460B, 0x6649, 0x244B, 0x244C, 0x2640)
P_HUGE, P_HUGE_OLD, P_TABLE_PROPS = 0x6646, 0x6645, 0x646B
T_DEF, T_VERT_MERGE, T_MERGE, T_SPLIT, T_HEADER = 0xD608, 0xD62B, 0x5624, 0x5625, 0x3404

_OPERAND = (1, 1, 2, 4, 2, 2, 0, 3)


def sprms(grpprl: bytes):
    """서식 명령 묶음 → (명령, 값 바이트). 잘린 명령에서 멈춘다."""
    at, end = 0, len(grpprl)
    while at + 2 <= end:
        code = grpprl[at] | grpprl[at + 1] << 8
        at += 2
        size = _OPERAND[code >> 13]
        if not size:
            if at >= end:
                return
            if code == T_DEF:
                size = struct.unpack_from("<H", grpprl, at)[0] - 1 if at + 2 <= end else 0
                at += 2
            elif code == 0xC615 and grpprl[at] == 255:  # 탭 바꾸기: 길이를 지운 탭·더한 탭 수로 센다
                removed = grpprl[at + 1] if at + 1 < end else 0
                added_at = at + 2 + 4 * removed
                added = grpprl[added_at] if added_at < end else 0
                size, at = 1 + 4 * removed + 1 + 3 * added, at + 1
            else:
                size, at = grpprl[at], at + 1
        if at + size > end:
            return
        yield code, grpprl[at:at + size]
        at += size


def number(value: bytes, signed: bool = False) -> int:
    return int.from_bytes(value, "little", signed=signed)


@dataclass
class Style:
    index: int
    name: str
    kind: int            # 1 문단, 2 글자, 3 표, 4 번호
    base: int
    builtin: int
    para: bytes = b""
    char: bytes = b""


@dataclass
class Level:
    start: int
    format: int
    text: str            # 자리표시는 %1~%9
    char: bytes = b""


@dataclass
class ListDef:
    lsid: int
    simple: bool
    levels: list[Level]


@dataclass
class ListUse:
    lsid: int
    starts: dict[int, int] = field(default_factory=dict)
    levels: dict[int, Level] = field(default_factory=dict)


@dataclass
class Anchor:
    cp: int
    shape: int


class DocFile:
    """본문·각주·머리말·메모·글상자는 글자 하나의 긴 줄(cp)에 이어 붙어 있다. parts: 이름 → (시작 cp, 끝 cp)."""

    def __init__(self, data: bytes):
        try:
            self.cfb = CompoundFile(data)
            self.main = self.cfb.read("WordDocument", limit=1 << 31)
        except CfbError as exc:
            raise LegacyError("Word 97~2003 문서 구조를 읽을 수 없습니다.") from exc
        main = self.main
        old = main[:2] in (b"\xdc\xa5", b"\xdb\xa5", b"\x99\xa6")
        if not old and (len(main) < 154 or main[:2] != b"\xec\xa5"):
            raise LegacyError("Word 문서 머리 정보가 없습니다.")
        version, flags = struct.unpack_from("<H", main, 2)[0], struct.unpack_from("<H", main, 10)[0]
        if old or version < 0x00C1:
            raise LegacyError("Word 95 이전 판으로 저장한 문서입니다. Word에서 열어 DOCX로 저장한 사본이 필요합니다.", "old_version")
        if flags & 0x0100:
            raise LegacyError("암호가 걸린 Word 문서입니다. 암호를 해제한 사본이 필요합니다.", "encrypted")
        words = struct.unpack_from("<H", main, 32)[0]
        at = 34 + 2 * words
        longs = struct.unpack_from("<H", main, at)[0]
        at += 2
        counts = struct.unpack_from(f"<{longs}i", main, at)
        at += 4 * longs
        pairs = struct.unpack_from("<H", main, at)[0]
        self.pairs = struct.unpack_from(f"<{2 * min(pairs, (len(main) - at - 2) // 8)}I", main, at + 2)
        try:
            self.table = self.cfb.read("1Table" if flags & 0x0200 else "0Table", limit=1 << 31)
        except CfbError as exc:
            raise LegacyError("Word 문서의 서식 표를 읽을 수 없습니다.") from exc
        self.data = self.cfb.read("Data", limit=1 << 31) if self.cfb.find("Data") else b""
        names = ("body", "footnotes", "headers", "macros", "comments", "endnotes", "textboxes", "header_textboxes")
        self.parts: dict[str, tuple[int, int]] = {}
        start = 0
        for name, count in zip(names, counts[3:11]):
            self.parts[name] = (start, start + max(count, 0))
            start += max(count, 0)
        self._pieces()
        self.fonts = self._fonts()
        self._char_runs = self._bins(BTE_CHPX, self._chpx_page)
        self._para_runs = self._bins(BTE_PAPX, self._papx_page)
        self.styles: dict[int, Style] = {}
        self.lists: list[ListDef] = []
        self.uses: list[ListUse] = []
        self.skipped: list[str] = []   # 손상되어 읽지 못한 서식 표(글은 읽는다)
        for label, read in (("스타일", self._styles), ("자동 번호", self._lists)):
            try:
                read()
            except (struct.error, IndexError):
                self.skipped.append(label)

    # -------------------------------------------------------- 구역·글

    def blob(self, index: int) -> bytes:
        if 2 * index + 1 >= len(self.pairs):
            return b""
        offset, size = self.pairs[2 * index], self.pairs[2 * index + 1]
        return self.table[offset:offset + size] if size and offset < len(self.table) else b""

    def plc(self, index: int, width: int) -> tuple[list[int], list[bytes]]:
        """자리(cp) n+1개와 자료 n개."""
        blob = self.blob(index)
        count = (len(blob) - 4) // (4 + width) if len(blob) >= 4 else 0
        if count <= 0:
            return [], []
        places = list(struct.unpack_from(f"<{count + 1}I", blob))
        base = 4 * (count + 1)
        return places, [blob[base + width * i:base + width * (i + 1)] for i in range(count)]

    def _pieces(self) -> None:
        """조각표: 빠른 저장으로 흩어진 글을 cp 순서로 잇는다."""
        clx, at = self.blob(CLX), 0
        extra: list[bytes] = []
        while at < len(clx) and clx[at] == 1:
            size = struct.unpack_from("<H", clx, at + 1)[0]
            extra.append(clx[at + 3:at + 3 + size])
            at += 3 + size
        if at >= len(clx) or clx[at] != 2:
            raise LegacyError("Word 문서의 글 조각표를 읽을 수 없습니다.")
        size = struct.unpack_from("<I", clx, at + 1)[0]
        table = clx[at + 5:at + 5 + size]
        count = (len(table) - 4) // 12
        places = struct.unpack_from(f"<{count + 1}I", table)
        self.pieces: list[tuple[int, int, int, int, bytes]] = []  # 시작 cp, 끝 cp, 파일 위치, 글자 폭, 조각 서식
        texts: list[str] = []
        for i in range(count):
            _, position, modifier = struct.unpack_from("<HIH", table, 4 * (count + 1) + 8 * i)
            start, end = places[i], places[i + 1]
            if end <= start:
                continue
            narrow = bool(position & 0x40000000)
            position &= 0x3FFFFFFF
            width = 1 if narrow else 2
            offset = position // 2 if narrow else position
            raw = self.main[offset:offset + (end - start) * width]
            # cp는 UTF-16 자리 수다: 대리 쌍도 두 자리로 남겨야 뒤 서식 자리가 밀리지 않는다.
            text = raw.decode("cp1252", "replace") if narrow else "".join(map(chr, struct.unpack(f"<{len(raw) // 2}H", raw[:len(raw) // 2 * 2])))
            texts.append(text.ljust(end - start, "\0"))
            grpprl = extra[modifier >> 1] if modifier & 1 and modifier >> 1 < len(extra) else b""
            self.pieces.append((start, end, offset, width, grpprl))
        self.text = "".join(texts)
        self._piece_starts = [piece[0] for piece in self.pieces]

    def _bins(self, index: int, page) -> tuple[list[int], list[int], list[bytes]]:
        """서식 구간(파일 위치 기준): (시작들, 끝들, 서식들)."""
        blob = self.blob(index)
        count = (len(blob) - 4) // 8 if len(blob) >= 4 else 0
        runs: list[tuple[int, int, bytes]] = []
        for i in range(count):
            number_ = struct.unpack_from("<I", blob, 4 * (count + 1) + 4 * i)[0] & 0x3FFFFF
            sheet = self.main[number_ * 512:number_ * 512 + 512]
            if len(sheet) == 512:
                runs += page(sheet)
        runs.sort(key=lambda run: run[0])
        return [run[0] for run in runs], [run[1] for run in runs], [run[2] for run in runs]

    @staticmethod
    def _chpx_page(sheet: bytes) -> list[tuple[int, int, bytes]]:
        count = sheet[511]
        if 4 * (count + 1) + count > 511:
            return []
        places = struct.unpack_from(f"<{count + 1}I", sheet)
        out = []
        for i in range(count):
            at = sheet[4 * (count + 1) + i] * 2
            out.append((places[i], places[i + 1], sheet[at + 1:at + 1 + sheet[at]] if at else b""))
        return out

    @staticmethod
    def _papx_page(sheet: bytes) -> list[tuple[int, int, bytes]]:
        count = sheet[511]
        if 4 * (count + 1) + 13 * count > 511:
            return []
        places = struct.unpack_from(f"<{count + 1}I", sheet)
        out = []
        for i in range(count):
            at = sheet[4 * (count + 1) + 13 * i] * 2
            if not at:
                out.append((places[i], places[i + 1], b"\0\0"))
                continue
            size, begin = (2 * sheet[at] - 1, at + 1) if sheet[at] else (2 * sheet[at + 1], at + 2)
            out.append((places[i], places[i + 1], sheet[begin:begin + size]))
        return out

    def _piece(self, cp: int) -> tuple[int, int, int, int, bytes] | None:
        i = bisect_right(self._piece_starts, cp) - 1
        return self.pieces[i] if i >= 0 and cp < self.pieces[i][1] else None

    def paragraph(self, cp: int) -> tuple[int, bytes]:
        """문단 끝 글자(cp)의 (스타일 번호, 문단 서식)."""
        piece = self._piece(cp)
        if piece is None:
            return 0, b""
        start, _, offset, width, extra = piece
        place = offset + (cp - start) * width
        starts, ends, values = self._para_runs
        i = bisect_right(starts, place) - 1
        if i < 0 or place >= ends[i]:
            return 0, extra
        value = values[i]
        style, grpprl = number(value[:2]), value[2:]
        for code, operand in sprms(grpprl):
            if code in (P_HUGE, P_HUGE_OLD, P_TABLE_PROPS):  # 넓은 표의 서식은 Data 스트림에 따로 있다
                at = number(operand)
                if at + 2 <= len(self.data):
                    size = struct.unpack_from("<H", self.data, at)[0]
                    more = self.data[at + 2:at + 2 + size]
                    grpprl = more if code != P_TABLE_PROPS else grpprl + more
        return style, grpprl + extra

    def runs(self, start: int, end: int):
        """[start, end) 글을 서식이 같은 토막으로: (cp, 글, 서식)."""
        starts, ends, values = self._char_runs
        cp = start
        while cp < end:
            piece = self._piece(cp)
            if piece is None:
                return
            first, last, offset, width, extra = piece
            place = offset + (cp - first) * width
            i = bisect_right(starts, place) - 1
            stop = min(end, last)
            grpprl = b""
            if i >= 0 and place < ends[i]:
                grpprl = values[i]
                stop = min(stop, cp + max((ends[i] - place) // width, 1))
            elif i + 1 < len(starts):
                stop = min(stop, cp + max((starts[i + 1] - place) // width, 1))
            yield cp, self.text[cp:stop], grpprl + extra
            cp = stop

    # -------------------------------------------------------- 글꼴·스타일·번호

    def _fonts(self) -> list[str]:
        blob = self.blob(FFN)
        if len(blob) < 4:
            return []
        count, at, out = struct.unpack_from("<H", blob)[0], 4, []
        for _ in range(count):
            if at >= len(blob):
                break
            size = blob[at]
            name = blob[at + 40:at + 1 + size].decode("utf-16-le", "replace").split("\0", 1)[0]
            out.append(name)
            at += 1 + size
        return out

    def font(self, index: int) -> str | None:
        return self.fonts[index] if 0 <= index < len(self.fonts) else None

    def _styles(self) -> None:
        blob = self.blob(STSHF)
        if len(blob) < 6:
            return
        head = struct.unpack_from("<H", blob)[0]
        count, base_size = struct.unpack_from("<HH", blob, 2)
        at = 2 + head
        for index in range(count):
            if at + 2 > len(blob):
                break
            size = struct.unpack_from("<H", blob, at)[0]
            body = blob[at + 2:at + 2 + size]
            at += 2 + size + size % 2
            if size < base_size or size < 10:
                continue
            first, second, third = struct.unpack_from("<HHH", body)
            kind, base, parts = second & 0xF, second >> 4, third & 0xF
            cursor = base_size
            length = struct.unpack_from("<H", body, cursor)[0] if cursor + 2 <= len(body) else 0
            name = body[cursor + 2:cursor + 2 + 2 * length].decode("utf-16-le", "replace")
            cursor += 2 + 2 * length + 2
            pieces = []
            for _ in range(parts):
                cursor += cursor % 2
                if cursor + 2 > len(body):
                    break
                part = struct.unpack_from("<H", body, cursor)[0]
                pieces.append(body[cursor + 2:cursor + 2 + part])
                cursor += 2 + part
            style = Style(index, name, kind, base, first & 0x0FFF)
            if kind == 1:
                style.para = pieces[0][2:] if pieces else b""
                style.char = pieces[1] if len(pieces) > 1 else b""
            elif kind == 2:
                style.char = pieces[0] if pieces else b""
            self.styles[index] = style

    def style_value(self, index: int, code: int, part: str = "char") -> bytes | None:
        """스타일(기준 스타일까지)이 정한 서식 값."""
        for _ in range(20):
            style = self.styles.get(index)
            if style is None:
                return None
            found = None
            for each, operand in sprms(getattr(style, part)):
                if each == code:
                    found = operand
            if found is not None:
                return found
            if style.base == index or style.base == 0x0FFF:
                return None
            index = style.base
        return None

    def _level(self, blob: bytes, at: int) -> tuple[Level | None, int]:
        if at + 28 > len(blob):
            return None, len(blob)
        start, kind = struct.unpack_from("<iB", blob, at)
        size_char, size_para = blob[at + 24], blob[at + 25]
        at += 28 + size_para
        char = blob[at:at + size_char]
        at += size_char
        length = struct.unpack_from("<H", blob, at)[0] if at + 2 <= len(blob) else 0
        text = blob[at + 2:at + 2 + 2 * length].decode("utf-16-le", "replace")
        shown = "".join(f"%{ord(ch) + 1}" if ord(ch) < 9 else ch for ch in text)
        return Level(start, kind, shown, char), at + 2 + 2 * length

    def _lists(self) -> None:
        offset = self.pairs[2 * PLF_LST] if len(self.pairs) > 2 * PLF_LST + 1 and self.pairs[2 * PLF_LST + 1] else None
        if offset is not None:
            count = struct.unpack_from("<H", self.table, offset)[0]
            at = offset + 2
            heads = []
            for _ in range(count):
                if at + 28 > len(self.table):
                    break
                heads.append((struct.unpack_from("<i", self.table, at)[0], bool(self.table[at + 26] & 1)))
                at += 28
            for lsid, simple in heads:  # 수준 정의는 목록 머리 바로 뒤에 이어진다
                levels = []
                for _ in range(1 if simple else 9):
                    level, at = self._level(self.table, at)
                    if level is None:
                        break
                    levels.append(level)
                self.lists.append(ListDef(lsid, simple, levels))
        blob = self.blob(PLF_LFO)
        if len(blob) >= 4:
            count = struct.unpack_from("<I", blob)[0]
            heads = [struct.unpack_from("<i8xB", blob, 4 + 16 * i) for i in range(count) if 4 + 16 * i + 16 <= len(blob)]
            at = 4 + 16 * len(heads)
            for lsid, overrides in heads:
                use = ListUse(lsid)
                at += 4
                for _ in range(overrides):
                    if at + 8 > len(blob):
                        break
                    start, bits = struct.unpack_from("<iI", blob, at)
                    at += 8
                    if bits & 0x20:
                        level, at = self._level(blob, at)
                        if level is not None:
                            use.levels[bits & 0xF] = level
                    elif bits & 0x10:
                        use.starts[bits & 0xF] = start
                self.uses.append(use)

    # -------------------------------------------------------- 딸린 글의 자리

    def stories(self, index: int, part: str, width: int) -> list[tuple[int, int, bytes]]:
        """딸린 글(각주·메모·글상자·머리말) 하나하나의 (시작 cp, 끝 cp, 자료)."""
        places, items = self.plc(index, width)
        base, limit = self.parts[part]
        out = []
        for i in range(len(places) - 1):
            start, end = base + places[i], base + places[i + 1]
            if start <= end <= limit + 1:
                out.append((start, min(end, limit), items[i] if i < len(items) else b""))
        return out

    def references(self, index: int, width: int) -> list[int]:
        places, items = self.plc(index, width)
        return places[:len(items)]

    def anchors(self, index: int, base: int) -> list[Anchor]:
        places, items = self.plc(index, 26)
        return [Anchor(base + cp, number(item[:4], signed=True)) for cp, item in zip(places, items)]

    def shape_groups(self) -> dict[int, int]:
        """묶음 안 도형 번호 → 맨 바깥 도형 번호(본문에 자리가 적힌 도형)."""
        blob, out = self.blob(DGG), {}

        def walk(at: int, end: int, top: int | None, depth: int) -> None:
            first = None
            while at + 8 <= end and depth < 24:
                head, kind, size = struct.unpack_from("<HHI", blob, at)
                body, following = at + 8, min(at + 8 + size, end)
                if kind == 0xF004:  # 도형 하나
                    shape = _shape_id(blob, body, following)
                    if shape is not None:
                        first = first if first is not None else shape
                        out[shape] = top if top is not None else shape
                elif kind == 0xF003:  # 묶음: 첫 도형이 묶음 자신이다
                    outer = _shape_id(blob, body + 8, following) if depth > 1 else None
                    walk(body, following, top if top is not None else outer, depth + 1)
                elif head & 0xF == 0xF and kind != 0xF000:
                    walk(body, following, top, depth + 1)
                at = following

        at = 0
        while at + 8 <= len(blob):
            head, kind, size = struct.unpack_from("<HHI", blob, at)
            if kind in (0xF000, 0xF002) and head & 0xF == 0xF:
                if kind == 0xF002:
                    walk(at + 8, min(at + 8 + size, len(blob)), None, 1)
                at += 8 + size
            else:
                at += 1  # 그리기 앞에 한 바이트(본문·머리말 구분)가 있다
        return out


def _shape_id(blob: bytes, at: int, end: int) -> int | None:
    while at + 8 <= end:
        _, kind, size = struct.unpack_from("<HHI", blob, at)
        if kind == 0xF00A and size >= 8:
            return struct.unpack_from("<i", blob, at + 8)[0]
        at += 8 + size
    return None
