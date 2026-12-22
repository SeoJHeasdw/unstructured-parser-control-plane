"""합성 PDF: 글자를 그린 래스터 그림 + (선택) 보이지 않는 글자 층(렌더 모드 3)·보이는 글자 줄·쪽 회전.

화면(픽셀)에는 'PRESSURE 17 bar'가 보이고, 숨은 층에는 다른 값을 넣는다.
외부 라이브러리 없이 PDF 객체를 직접 쓴다(그림은 Pillow로 그려 FlateDecode로 넣는다).
"""
from __future__ import annotations

import zlib


def _raster(text: str, width: int, height: int) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.load_default(size=28)
    except TypeError:  # 오래된 Pillow
        font = ImageFont.load_default()
    draw.text((30, 60), text, fill=0, font=font)
    return image.tobytes()


def raster_pdf(shown: str = "PRESSURE 17 bar", hidden: str | None = None, *, rotate: int = 0, visible: str | None = None,
               width: int = 420, height: int = 160, image: bool = True) -> bytes:
    """shown: 그림에 그려진(눈에 보이는) 글자. hidden: 그림 위에 얹는 보이지 않는 글자. visible: 그림 밖 보이는 글자 줄."""
    content = ""
    if image:
        content += f"q {width} 0 0 {height} 0 0 cm /Im1 Do Q\n"
    if hidden:
        content += f"BT 3 Tr /F1 24 Tf 30 70 Td ({hidden}) Tj ET\n"
    if visible:
        content += f"BT 0 Tr /F1 10 Tf 10 6 Td ({visible}) Tj ET\n"
    pixels = zlib.compress(_raster(shown, width, height)) if image else b""
    rotation = f" /Rotate {rotate}" if rotate else ""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}]{rotation} /Resources << /Font << /F1 4 0 R >>"
         + (" /XObject << /Im1 5 0 R >>" if image else "") + " >> /Contents 6 0 R >>").encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        (f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} /ColorSpace /DeviceGray /BitsPerComponent 8 "
         f"/Filter /FlateDecode /Length {len(pixels)} >>\nstream\n").encode() + pixels + b"\nendstream",
        f"<< /Length {len(content.encode())} >>\nstream\n{content}endstream".encode(),
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def sliced_picture_pdf(slices: int, *, text: str = "SOP-104", side: int = 500, tiles: bool = False) -> bytes:
    """보이는 글자 한 줄과 큰 그림 하나. 그림은 가로 띠 slices개(tiles면 slices×slices 조각)로 잘라 저장한다(PDF 저장 프로그램이 흔히 이렇게 한다)."""
    from PIL import Image
    width, height, pixels = 600, 800, 400
    picture = Image.frombytes("L", (pixels, pixels), _raster("LOT A-104", pixels, pixels))
    columns = slices if tiles else 1
    parts, content = [], f"BT /F1 12 Tf 40 760 Td ({text}) Tj ET\n"
    for row in range(slices):
        for column in range(columns):
            box = (pixels * column // columns, pixels * row // slices, pixels * (column + 1) // columns, pixels * (row + 1) // slices)
            scale = side / pixels
            content += (f"q {(box[2] - box[0]) * scale} 0 0 {(box[3] - box[1]) * scale} {50 + box[0] * scale} {100 + side - box[3] * scale} cm "
                        f"/Im{len(parts)} Do Q\n")
            parts.append(picture.crop(box))
    names = " ".join(f"/Im{index} {6 + index} 0 R" for index in range(len(parts)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] /Resources << /Font << /F1 4 0 R >> /XObject << {names} >> >> /Contents 5 0 R >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", f"<< /Length {len(content)} >>\nstream\n{content}endstream".encode()]
    for part in parts:
        data = zlib.compress(part.tobytes())
        objects.append(f"<< /Type /XObject /Subtype /Image /Width {part.width} /Height {part.height} /ColorSpace /DeviceGray /BitsPerComponent 8 "
                       f"/Filter /FlateDecode /Length {len(data)} >>\nstream\n".encode() + data + b"\nendstream")
    return _file(objects)


def _file(objects: list[bytes]) -> bytes:
    out, offsets = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"), []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def text_pdf(lines: list[str], width: int = 300, height: int = 180) -> bytes:
    """보이는 글자 줄만 있는 한 쪽 PDF(위에서 아래로 줄마다 한 번 그림)."""
    content = "".join(f"BT /F1 12 Tf 20 {height - 30 * (index + 1)} Td ({line}) Tj ET\n" for index, line in enumerate(lines))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(content.encode())} >>\nstream\n{content}endstream".encode(),
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


_TO_UNICODE = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /Same def /CMapType 2 def\n"
               b"1 begincodespacerange <0000> <FFFF> endcodespacerange\n1 beginbfrange <0000> <FFFF> <0000> endbfrange\nendcmap end end")


class Page:
    """합성 PDF 쪽 한 장. 자리는 왼쪽 위 기준 pt. 한글은 글자 폭이 크기와 같은 글꼴로, 영문·숫자는 Helvetica로 그린다."""

    def __init__(self, width: int = 595, height: int = 842):
        self.width, self.height, self.content = width, height, []

    def raw(self, content: str) -> "Page":
        self.content.append(content)
        return self

    def text(self, x: float, y: float, text: str, size: float = 10) -> "Page":
        """y는 기준선 자리. 한글이 섞이면 줄 전체를 한글 글꼴로 그린다."""
        at = f"1 0 0 1 {x} {self.height - y} Tm"
        if text.isascii():
            body = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            return self.raw(f"BT /F1 {size} Tf {at} ({body}) Tj ET")
        return self.raw(f"BT /F2 {size} Tf {at} <{text.encode('utf-16-be').hex()}> Tj ET")

    def line(self, x0: float, y0: float, x1: float, y1: float) -> "Page":
        return self.raw(f"0.5 w {x0} {self.height - y0} m {x1} {self.height - y1} l S")

    def box(self, x0: float, y0: float, x1: float, y1: float, paint: str = "S") -> "Page":
        """paint: S 테두리, f 채우기."""
        return self.raw(f"{x0} {self.height - y1} {x1 - x0} {y1 - y0} re {paint}")

    def table(self, xs: list[float], ys: list[float], cells: list[tuple], draw: str = "line", size: float = 10) -> "Page":
        """cells: (행, 열, 글[, 행 병합, 열 병합]). 칸마다 네 변을 그린다. draw: line 선, thin 얇게 채운 사각형, dots 점선."""
        for row, column, text, *spans in cells:
            rows, columns = (*spans, 1, 1)[:2]
            left, top, right, bottom = xs[column], ys[row], xs[column + columns], ys[row + rows]
            for a, b, c, d in ((left, top, right, top), (left, bottom, right, bottom), (left, top, left, bottom), (right, top, right, bottom)):
                if draw == "line":
                    self.line(a, b, c, d)
                elif draw == "thin":
                    self.box(a, b, max(c, a + 0.5), max(d, b + 0.5), "f")
                else:
                    steps = int(max(c - a, d - b) // 2)
                    for step in range(steps + 1):
                        x, y = a + (c - a) * step / steps, b + (d - b) * step / steps
                        self.box(x, y, x + 0.5, y + 0.5, "f")
            for number, line in enumerate(text.split("\n")):
                if line:
                    self.text(left + 5, top + 12 + number * 12, line, size)
        return self


def drawn_pdf(*pages: Page, rotate: int = 0) -> bytes:
    """Page로 그린 쪽들의 PDF. F1 Helvetica, F2 유니코드 그대로 쓰는 한글 글꼴(글꼴 파일 없음, ToUnicode만)."""
    first = 7
    kids = " ".join(f"{first + 2 * index} 0 R" for index in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /Batang /Encoding /Identity-H /DescendantFonts [5 0 R] /ToUnicode 6 0 R >>",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Batang /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
        b"/DW 1000 /W [32 [300]] /FontDescriptor << /Type /FontDescriptor /FontName /Batang /Flags 4 /FontBBox [0 -200 1000 800] /ItalicAngle 0 "
        b"/Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >> >>",
        b"<< /Length %d >>\nstream\n" % len(_TO_UNICODE) + _TO_UNICODE + b"\nendstream",
    ]
    for index, page in enumerate(pages):
        content = "\n".join(page.content).encode("latin-1")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page.width} {page.height}] /Rotate {rotate} "
                       f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {first + 2 * index + 1} 0 R >>".encode())
        objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
