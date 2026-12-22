"""구형 Office(DOC·XLS·PPT)의 그리기 자료([MS-ODRAW]) 가운데 그림 파일 부분만 꺼낸다."""
from __future__ import annotations

import struct
import zlib

BLIP_FIRST, BLIP_LAST = 0xF018, 0xF117
_KIND = {0xF01A: "emf", 0xF01B: "wmf", 0xF01C: "pict", 0xF01D: "jpg", 0xF01E: "png", 0xF01F: "bmp", 0xF029: "tif", 0xF02A: "jpg"}
_TWO_KEYS = {0x3D5, 0x217, 0x543, 0x47B, 0x6E3, 0x6E1, 0x7A9, 0x6E5}  # 식별값(UID)이 두 개 붙는 종류 번호
_MAX_PICTURE = 200 * 1024 * 1024


def records(data: bytes, at: int = 0, end: int | None = None):
    """이어진 레코드: (종류, 머리값, 본문 시작, 본문 끝). 묶음 레코드 안은 들어가지 않는다."""
    end = len(data) if end is None else end
    while at + 8 <= end:
        head, kind, size = struct.unpack_from("<HHI", data, at)
        yield kind, head, at + 8, min(at + 8 + size, end)
        at += 8 + size


def blip(data: bytes, kind: int, head: int, at: int, end: int) -> tuple[str, bytes] | None:
    """그림 레코드 → (확장자, 파일 바이트)."""
    extension = _KIND.get(kind)
    if extension is None:
        return None
    at += 32 if head >> 4 in _TWO_KEYS else 16
    if extension in ("emf", "wmf", "pict"):
        if at + 34 > end:
            return None
        size, left, top, right, bottom = struct.unpack_from("<iiiii", data, at)
        packed, compression = struct.unpack_from("<I", data, at + 28)[0], data[at + 32]
        body = data[at + 34:min(at + 34 + packed, end)]
        if compression == 0:
            try:
                body = zlib.decompressobj().decompress(body, _MAX_PICTURE)
            except zlib.error:
                return None
        if extension == "wmf" and body[:4] != b"\xd7\xcd\xc6\x9a":  # 크기를 적은 머리(placeable)를 붙여야 단독 파일로 열린다
            box = [max(-32768, min(32767, value)) for value in (left, top, right, bottom)]
            header = struct.pack("<IHhhhhHI", 0x9AC6CDD7, 0, *box, 1440, 0)
            checksum = 0
            for word in struct.unpack("<10H", header):
                checksum ^= word
            body = header + struct.pack("<H", checksum) + body
        return extension, body
    body = data[at + 1:end]
    if extension == "bmp":
        if len(body) < 40:
            return None
        used = struct.unpack_from("<I", body, 32)[0]
        bits = struct.unpack_from("<H", body, 14)[0]
        colors = used or (1 << bits if bits <= 8 else 0)
        body = b"BM" + struct.pack("<IHHI", 14 + len(body), 0, 0, 14 + struct.unpack_from("<I", body)[0] + 4 * colors) + body
    return extension, body


def store_entry(data: bytes, at: int, end: int, delay: bytes = b"") -> tuple[str, bytes] | None:
    """그림 창고의 항목(FBSE): 안에 든 그림, 없으면 다른 스트림(delay)의 자리에 있는 그림."""
    if at + 36 > end:
        return None
    size, _, offset = struct.unpack_from("<III", data, at + 20)
    name = data[at + 33]
    inner = at + 36 + name
    if inner + 8 <= end:
        for kind, head, start, stop in records(data, inner, end):
            return blip(data, kind, head, start, stop)
    if delay and size and offset != 0xFFFFFFFF and offset + 8 <= len(delay):
        head, kind, length = struct.unpack_from("<HHI", delay, offset)
        return blip(delay, kind, head, offset + 8, min(offset + 8 + length, len(delay)))
    return None


def find_blip(data: bytes, at: int, end: int) -> tuple[str, bytes] | None:
    """이어진 레코드에서 첫 그림(그림 레코드이거나 그림을 품은 창고 항목)."""
    for kind, head, start, stop in records(data, at, end):
        if kind == 0xF007:
            found = store_entry(data, start, stop)
        elif BLIP_FIRST <= kind <= BLIP_LAST:
            found = blip(data, kind, head, start, stop)
        else:
            continue
        if found is not None:
            return found
    return None


def options(data: bytes, at: int, end: int) -> dict[int, int]:
    """도형 속성표(OPT): 속성 번호 → 값(긴 값은 길이만)."""
    out: dict[int, int] = {}
    for kind, head, start, stop in records(data, at, end):
        if kind in (0xF00B, 0xF121, 0xF122):
            for i in range(head >> 4):
                if start + 6 * i + 6 > stop:
                    break
                code, value = struct.unpack_from("<HI", data, start + 6 * i)
                out.setdefault(code & 0x3FFF, value)
    return out
