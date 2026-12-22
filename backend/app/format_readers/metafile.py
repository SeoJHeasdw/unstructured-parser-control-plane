"""Windows 메타파일(EMF·WMF, 압축한 EMZ·WMZ) 그림: Visio 도식이나 Office에서 '그림(확장 메타파일)'로 붙인 개체에 흔하다.

그리는 명령의 목록이라 글자가 대부분 글자 그대로 들어 있다([MS-EMF]·[MS-EMFPLUS]·[MS-WMF]). 글자는 명령에서 바로 읽고, 글자 명령이 없는 메타파일은
안에 담긴 사진이나 Windows가 그린 그림을 OCR 모델에 보낸다.
"""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import struct
import zlib

from app.textnorm import is_symbol_font, map_symbol_font_text

MAX_BYTES = 64 * 1024 ** 2
_MAX_RECORDS = 500_000
_PLACEABLE = b"\xd7\xcd\xc6\x9a"
_CHARSETS = {0: "cp1252", 1: "cp949", 77: "mac_roman", 128: "cp932", 129: "cp949", 130: "johab", 134: "gbk", 136: "big5", 161: "cp1253", 162: "cp1254",
             163: "cp1258", 177: "cp1255", 178: "cp1256", 186: "cp1257", 204: "cp1251", 222: "cp874", 238: "cp1250"}
_GLYPHS = 0x10       # ETO_GLYPH_INDEX: 글자 코드가 아니라 글꼴 안 그림 번호
_BMP_PIXELS = 10_000  # 이보다 작은 담긴 그림은 무늬·아이콘이다


@dataclass
class _Run:
    text: str
    x: float
    y: float
    width: float
    height: float


@dataclass
class Metafile:
    text: str = ""
    unreadable: int = 0          # 글자 코드 없이 글꼴 그림 번호로만 쓴 글자 묶음
    bitmap: bytes | None = None  # 담긴 사진 가운데 가장 큰 것(BMP 파일)


def _lines(runs: list[_Run]) -> str:
    """그린 순서로 이어진 같은 줄의 조각을 잇는다. 상자마다 따로 그린 글자는 줄로 나눈다."""
    lines: list[str] = []
    before: _Run | None = None
    for run in runs:
        height = max(run.height, before.height) if before else run.height
        gap = run.x - (before.x + before.width) if before else 0.0
        if before and abs(run.y - before.y) <= 0.3 * height and -0.5 * height <= gap <= 1.2 * height:
            lines[-1] += ("" if gap <= 0.15 * height or lines[-1].endswith(" ") else " ") + run.text
        else:
            lines.append(run.text)
        before = run
    return "\n".join(line for line in (" ".join(line.split()) for line in lines) if line)


def _bmp(header: bytes, bits: bytes) -> tuple[int, bytes] | None:
    """DIB(머리 + 화소)를 BMP 파일로. (화소 수, 파일)."""
    if len(header) < 40 or not bits:
        return None
    size, width, height = struct.unpack_from("<Iii", header)
    pixels = abs(width * height)
    if size < 40 or pixels < _BMP_PIXELS:
        return None
    return pixels, b"BM" + struct.pack("<IHHI", 14 + len(header) + len(bits), 0, 0, 14 + len(header)) + header + bits


def _largest(found: list[tuple[int, bytes]]) -> bytes | None:
    return max(found, key=lambda item: item[0])[1] if found else None


def _mapped(face: str, text: str) -> str:
    return map_symbol_font_text(face, text)[0] if is_symbol_font(face) else text


class _Emf:
    """[MS-EMF]. 글자 위치는 월드 변환까지만 따른다(창·뷰포트 배율은 글자끼리의 이웃 관계를 바꾸지 않는다)."""

    def __init__(self, data: bytes):
        self.data = data
        self.fonts: dict[int, tuple[str, float]] = {}
        self.font: tuple[str, float] = ("", 0.0)
        self.world = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        self.stack: list[tuple] = []
        self.runs: list[_Run] = []
        self.plus: list[str] = []
        self.pictures: list[tuple[int, bytes]] = []
        self.unreadable = 0

    def _at(self, x: float, y: float) -> tuple[float, float]:
        a, b, c, d, dx, dy = self.world
        return a * x + c * y + dx, b * x + d * y + dy

    def _add(self, text: str, x: float, y: float, width: float) -> None:
        text = _mapped(self.font[0], text.replace("\0", ""))
        if not text.strip():
            if self.runs and text:  # 띄어쓰기만 그린 조각: 앞 조각의 너비에 넣는다
                self.runs[-1].width += width * abs(self.world[0] or 1.0)
            return
        left, top = self._at(x, y)
        scale, height = abs(self.world[0] or self.world[1] or 1.0), abs(self.world[3] or self.world[2] or 1.0) * self.font[1]
        height = height or 12.0
        self.runs.append(_Run(text, left, top, width * scale if width else 0.5 * height * len(text), height))

    def text_out(self, body: bytes, wide: bool) -> None:
        x, y, count, offset, options = struct.unpack_from("<iiIII", body, 28)
        if options & _GLYPHS:
            self.unreadable += 1
            return
        size = count * (2 if wide else 1)
        raw = body[offset - 8:offset - 8 + size] if offset >= 8 else b""
        advances = struct.unpack_from("<I", body, 64)[0]
        width = 0
        if advances >= 8 and advances - 8 + 4 * count <= len(body):
            width = sum(struct.unpack_from(f"<{count}I", body, advances - 8))
        self._add(raw.decode("utf-16-le" if wide else "cp1252", "replace"), x, y, width)

    def small_text(self, body: bytes) -> None:
        x, y, count, options = struct.unpack_from("<iiII", body)
        if options & _GLYPHS:
            self.unreadable += 1
            return
        at = 28 if options & 0x100 else 44  # ETO_NO_RECT
        raw = body[at:at + count * (1 if options & 0x200 else 2)]  # ETO_SMALL_CHARS
        self._add(raw.decode("cp1252" if options & 0x200 else "utf-16-le", "replace"), x, y, 0)

    def plus_text(self, body: bytes) -> None:
        """EMF+ DrawString: 글자 명령을 EMF+로만 쓴 파일(EMF 명령에도 같은 글이 있으면 쓰지 않는다)."""
        at = 8
        while at + 12 <= len(body):
            kind, _, size, length = struct.unpack_from("<HHII", body, at)
            if kind == 0x401C and length >= 28:
                count = struct.unpack_from("<I", body, at + 20)[0]
                text = " ".join(body[at + 40:at + 40 + 2 * count].decode("utf-16-le", "replace").replace("\0", "").split())
                if text:
                    self.plus.append(text)
            if size < 12:
                break
            at += size

    def picture(self, body: bytes, at: int) -> None:
        header, header_size, bits, bits_size = struct.unpack_from("<4I", body, at)
        if header >= 8 and bits >= 8:
            found = _bmp(body[header - 8:header - 8 + header_size], body[bits - 8:bits - 8 + bits_size])
            if found:
                self.pictures.append(found)

    def world_change(self, body: bytes) -> None:
        matrix, mode = struct.unpack_from("<6f", body), struct.unpack_from("<I", body, 24)[0]
        if mode == 1:
            self.world = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        elif mode == 4:
            self.world = matrix
        elif mode in (2, 3):
            first, second = (matrix, self.world) if mode == 2 else (self.world, matrix)
            a, b, c, d, x, y = first
            e, f, g, h, dx, dy = second
            self.world = (a * e + b * g, a * f + b * h, c * e + d * g, c * f + d * h, x * e + y * g + dx, x * f + y * h + dy)

    def read(self) -> Metafile:
        data, at = self.data, 0
        for _ in range(_MAX_RECORDS):
            if at + 8 > len(data):
                break
            kind, size = struct.unpack_from("<II", data, at)
            if size < 8 or at + size > len(data):
                break
            body = data[at + 8:at + size] if kind in (33, 34, 35, 36, 37, 70, 76, 77, 80, 81, 82, 83, 84, 108, 114) else b""
            at += size
            try:
                if kind in (83, 84):
                    self.text_out(body, kind == 84)
                elif kind == 108:
                    self.small_text(body)
                elif kind == 82:
                    number, height = struct.unpack_from("<Ii", body)
                    self.fonts[number] = (body[32:96].decode("utf-16-le", "replace").split("\0")[0], abs(height))
                elif kind == 37:
                    self.font = self.fonts.get(struct.unpack_from("<I", body)[0], self.font)
                elif kind == 35:
                    self.world = struct.unpack_from("<6f", body)
                elif kind == 36:
                    self.world_change(body)
                elif kind == 33:
                    self.stack.append((self.world, self.font))
                elif kind == 34:
                    back = -struct.unpack_from("<i", body)[0]
                    if 0 < back <= len(self.stack):
                        self.world, self.font = self.stack[-back]
                        del self.stack[-back:]
                elif kind == 70 and body[4:8] == b"EMF+":
                    self.plus_text(body)
                elif kind in (80, 81):
                    self.picture(body, 40)
                elif kind in (76, 77, 114):
                    self.picture(body, 76)
            except struct.error:
                continue  # 짧게 잘린 기록
            if kind == 14:
                break
        return Metafile(_lines(self.runs) or "\n".join(self.plus), self.unreadable, _largest(self.pictures))


_WMF_OBJECTS = {0x02FA, 0x02FC, 0x00F7, 0x01F9, 0x0142, 0x06FF}  # 펜·붓·팔레트·무늬 붓·영역: 글꼴과 같은 번호표를 쓴다


def _read_wmf(data: bytes) -> Metafile:
    at = 22 if data.startswith(_PLACEABLE) else 0
    at += 2 * struct.unpack_from("<H", data, at + 2)[0]
    objects: dict[int, tuple[str, float, str] | None] = {}
    face, height, codec = "", 0.0, "cp949"
    runs: list[_Run] = []
    pictures: list[tuple[int, bytes]] = []

    def keep(value) -> None:
        objects[next(number for number in range(len(objects) + 1) if number not in objects)] = value

    for _ in range(_MAX_RECORDS):
        if at + 6 > len(data):
            break
        words, kind = struct.unpack_from("<IH", data, at)
        if words < 3 or at + 2 * words > len(data):
            break
        body = data[at + 6:at + 2 * words]
        at += 2 * words
        try:
            if kind == 0x02FB:
                name = body[18:50].split(b"\0")[0]
                charset = _CHARSETS.get(body[13], "cp949")
                keep((name.decode(charset, "replace"), abs(struct.unpack_from("<h", body)[0]), charset))
            elif kind in _WMF_OBJECTS:
                keep(None)
            elif kind == 0x01F0:
                objects.pop(struct.unpack_from("<H", body)[0], None)
            elif kind == 0x012D:
                face, height, codec = objects.get(struct.unpack_from("<H", body)[0]) or (face, height, codec)
            elif kind in (0x0521, 0x0A32):
                width = 0
                if kind == 0x0521:
                    count = struct.unpack_from("<H", body)[0]
                    raw = body[2:2 + count]
                    y, x = struct.unpack_from("<hh", body, 2 + count + count % 2)
                else:
                    y, x, count, options = struct.unpack_from("<hhHH", body)
                    start = 16 if options & 0x6 else 8  # 잘라 낼 사각형이 있으면
                    raw = body[start:start + count]
                    gaps = start + count + count % 2
                    if gaps + 2 * count <= len(body):
                        width = sum(struct.unpack_from(f"<{count}h", body, gaps))
                if raw.strip(b" \0"):
                    size = height or 12.0
                    text = _mapped(face, raw.decode("latin-1" if is_symbol_font(face) else codec, "replace"))
                    runs.append(_Run(text, x, y, width or 0.5 * size * len(raw), size))
            elif kind in (0x0F43, 0x0B41):
                start = 22 if kind == 0x0F43 else 20
                size, _, _, _, bits, _, _, _, _, used = struct.unpack_from("<IiiHHIIiiI", body, start)
                colors = 4 * (used or (1 << bits if bits <= 8 else 0))
                found = _bmp(body[start:start + size + colors], body[start + size + colors:])
                if found:
                    pictures.append(found)
        except struct.error:
            continue
        if kind == 0:
            break
    return Metafile(_lines(runs), 0, _largest(pictures))


def plain(data: bytes) -> bytes:
    """압축한 메타파일(EMZ·WMZ)을 푼다."""
    if data[:2] != b"\x1f\x8b":
        return data
    try:
        return zlib.decompressobj(31).decompress(data, MAX_BYTES)
    except zlib.error:
        return b""


def read_metafile(data: bytes) -> Metafile:
    data = plain(data)
    try:
        if data[:4] == b"\x01\0\0\0" and data[40:44] == b" EMF":
            return _Emf(data).read()
        if data.startswith(_PLACEABLE) or data[:4] in (b"\x01\0\x09\0", b"\x02\0\x09\0"):
            return _read_wmf(data)
    except struct.error:
        pass
    return Metafile()


def drawn(data: bytes, longest: int = 2400) -> bytes | None:
    """메타파일을 그린 PNG. Pillow는 Windows에서만 메타파일을 그린다(GDI). 그릴 수 없으면 None."""
    try:
        from PIL import Image, WmfImagePlugin
        if WmfImagePlugin.WmfStubImageFile._handler is None:
            return None
        with Image.open(BytesIO(plain(data)), formats=["WMF"]) as image:
            if min(image.size) < 1:
                return None
            scale = longest / max(image.size)
            dpi = image.info["dpi"]
            image.load(dpi=tuple(value * scale for value in dpi) if isinstance(dpi, tuple) else dpi * scale)
            out = BytesIO()
            image.convert("RGB").save(out, format="PNG")
            return out.getvalue()
    except Exception:  # noqa: BLE001 — 그리지 못하면 읽지 못한 그림으로 센다
        return None
