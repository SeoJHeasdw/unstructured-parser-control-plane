"""합성 메타파일: 상자마다 글자를 따로 그린 도식(EMF·WMF), 사진 한 장만 담은 EMF."""
from __future__ import annotations

import gzip
import struct


def _record(kind: int, body: bytes) -> bytes:
    body += b"\0" * (-len(body) % 4)
    return struct.pack("<II", kind, 8 + len(body)) + body


def _emf(records: list[bytes], width: int = 800, height: int = 400) -> bytes:
    end = struct.pack("<5I", 14, 20, 0, 16, 20)
    size = 88 + sum(map(len, records)) + len(end)
    header = struct.pack("<II8i4sIIIHHIIIiiii", 1, 88, 0, 0, width, height, 0, 0, width * 26, height * 26, b" EMF", 0x10000, size, len(records) + 2, 1, 0, 0, 0, 0,
                         width, height, 210, 297)
    return header + b"".join(records) + end


def font(number: int, height: int, face: str = "Malgun Gothic") -> bytes:
    name = face.encode("utf-16-le")[:62].ljust(64, b"\0")
    return _record(82, struct.pack("<Iiiiii8B", number, -height, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 0, 0) + name) + _record(37, struct.pack("<I", number))


def text(value: str, x: int, y: int, *, advance: int = 0, glyphs: bool = False) -> bytes:
    raw = value.encode("utf-16-le")
    padded = raw + b"\0" * (-len(raw) % 4)
    gaps = struct.pack(f"<{len(value)}I", *[advance] * len(value)) if advance else b""
    body = struct.pack("<4iIff", 0, 0, -1, -1, 1, 1.0, 1.0) + struct.pack("<iiIII4iI", x, y, len(value), 76, 0x10 if glyphs else 0, 0, 0, -1, -1, 76 + len(padded) if gaps else 0)
    return _record(84, body + padded + gaps)


def moved(x: float, y: float) -> bytes:
    return _record(35, struct.pack("<6f", 1, 0, 0, 1, x, y))


def emf(*records: bytes) -> bytes:
    return _emf([font(1, 20), *records])


def flow_emf() -> bytes:
    """일탈 발견 → QA 통보. '온도 8.5 °C'는 조각 셋으로 나눠 그렸다(실제 프로그램이 흔히 이렇게 쓴다)."""
    return emf(text("일탈 발견", 40, 40), text("온도 ", 40, 120, advance=20), text("8.5", 100, 120, advance=10), text("°C", 136, 120, advance=10),
               moved(400, 0), text("QA 통보", 40, 40))


def photo_emf(rgb: tuple[int, int, int] = (250, 250, 250), side: int = 120) -> bytes:
    """화면 갈무리를 메타파일로 붙인 것: 글자 명령이 없다."""
    header = struct.pack("<IiiHHIIiiII", 40, side, side, 1, 24, 0, 0, 0, 0, 0, 0)
    bits = bytes(reversed(rgb)) * side * side
    body = struct.pack("<4i6i", 0, 0, side, side, 0, 0, 0, 0, side, side) + struct.pack("<6I", 80, 40, 120, len(bits), 0, 0xCC0020) + struct.pack("<ii", side, side)
    return _emf([_record(81, body + header + bits)], side, side)


def flow_wmf(*, compressed: bool = False) -> bytes:
    def record(kind: int, body: bytes) -> bytes:
        body += b"\0" * (len(body) % 2)
        return struct.pack("<IH", 3 + len(body) // 2, kind) + body

    def put(value: str, x: int, y: int) -> bytes:
        raw = value.encode("cp949")
        return record(0x0A32, struct.pack("<hhHH", y, x, len(raw), 0) + raw)

    face = "굴림".encode("cp949").ljust(32, b"\0")
    records = [record(0x02FA, struct.pack("<HhhI", 0, 1, 0, 0)), record(0x02FB, struct.pack("<hhhhh8B", -20, 0, 0, 0, 400, 0, 0, 0, 129, 0, 0, 0, 0) + face),
               record(0x012D, struct.pack("<H", 1)), put("원료 입고", 40, 40), put("LOT-7731", 400, 40), record(0, b"")]
    body = b"".join(records)
    data = struct.pack("<HHHIHIH", 1, 9, 0x300, 9 + len(body) // 2, 2, 30, 0) + body
    placeable = struct.pack("<IHhhhhHI", 0x9AC6CDD7, 0, 0, 0, 800, 400, 96, 0)
    checksum = 0
    for word in struct.unpack("<10H", placeable):
        checksum ^= word
    data = placeable + struct.pack("<H", checksum) + data
    return gzip.compress(data) if compressed else data
