"""구형 문서(DOC·RTF)의 사본을 DOCX로 적는다: 표(행마다 다른 칸 경계·병합), 글상자, 그림, 부분 묶음."""
from __future__ import annotations

from dataclasses import dataclass, field
import io
import re
import zipfile
from xml.sax.saxutils import escape, quoteattr

NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
       'xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" '
       'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
       'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')
ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_SAME_EDGE = 25        # 행마다 조금씩 어긋난 칸 경계를 같은 열로 보는 폭(twip, 1/20pt)
_CONTENT = {"png": "image/png", "jpg": "image/jpeg", "bmp": "image/bmp", "tif": "image/tiff", "emf": "image/x-emf", "wmf": "image/x-wmf",
            "pict": "image/pict"}


def xml_text(value: str) -> str:
    value = value.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return escape(ILLEGAL.sub("", value))


@dataclass
class Row:
    """표 한 행. edges: 칸 경계(twip, 칸 수+1), flags: 칸마다 가로 병합(1이면 앞 칸에 이어짐)·세로 병합(5~6비트), vertical: 칸 → 세로 병합(2 시작·1 이어짐)."""
    cells: list[list[str]]
    edges: list[int]
    flags: list[int]
    vertical: dict[int, int]
    fills: list[str] = field(default_factory=list)
    header: bool = False


class Package:
    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.media: dict[bytes, str] = {}
        self.extensions: set[str] = set()

    def picture(self, extension: str, data: bytes) -> str:
        name = self.media.get(data)
        if name is None:
            name = self.media[data] = f"image{len(self.media) + 1}.{extension}"
            self.files[f"word/media/{name}"] = data
            self.extensions.add(extension)
        return name

    def zip(self, parts: list[tuple[str, str]]) -> bytes:
        """parts: (부분 이름, 콘텐츠 종류 끝 이름)."""
        base = "application/vnd.openxmlformats-officedocument.wordprocessingml."
        overrides = "".join(f'<Override PartName="/word/{name}.xml" ContentType="{base}{kind}+xml"/>' for name, kind in parts)
        types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                 '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                 + "".join(f'<Default Extension="{extension}" ContentType="{_CONTENT[extension]}"/>' for extension in sorted(self.extensions))
                 + f'<Override PartName="/word/document.xml" ContentType="{base}document.main+xml"/>{overrides}</Types>')
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", types)
            archive.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                             '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            for name, data in self.files.items():
                archive.writestr(name, data)
        return out.getvalue()


def table_xml(rows: list[Row]) -> str:
    marks: list[int] = []
    for edge in sorted({edge for row in rows for edge in row.edges}):
        if not marks or edge - marks[-1] > _SAME_EDGE:
            marks.append(edge)
    place = lambda edge: min(range(len(marks)), key=lambda i: abs(marks[i] - edge))  # noqa: E731
    widths = [b - a for a, b in zip(marks, marks[1:])] or [1000] * max((len(row.cells) for row in rows), default=1)
    out = ['<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/></w:tblPr><w:tblGrid>',
           *(f'<w:gridCol w:w="{width}"/>' for width in widths), "</w:tblGrid>"]
    for row in rows:
        spots = [place(edge) for edge in row.edges] if marks else []
        before = f'<w:gridBefore w:val="{spots[0]}"/>' if spots and spots[0] else ""
        header = "<w:tblHeader/>" if row.header else ""
        out.append("<w:tr>" + (f"<w:trPr>{before}{header}</w:trPr>" if before or header else ""))
        index = 0
        while index < len(row.cells):
            content, last = list(row.cells[index]), index
            while last + 1 < len(row.cells) and last + 1 < len(row.flags) and row.flags[last + 1] & 3 == 1:
                last += 1  # 가로로 합쳐 이어지는 칸
                if any("<w:t" in part or "<w:sym" in part for part in row.cells[last]):
                    content += row.cells[last]
            span = max(spots[last + 1] - spots[index], 1) if last + 1 < len(spots) else 1
            vertical = row.vertical.get(index, row.flags[index] >> 5 & 3 if index < len(row.flags) else 0)
            merge = '<w:vMerge w:val="restart"/>' if vertical & 2 else "<w:vMerge/>" if vertical else ""
            grid = f'<w:gridSpan w:val="{span}"/>' if span > 1 else ""
            shade = f'<w:shd w:val="clear" w:color="auto" w:fill="{row.fills[index]}"/>' if index < len(row.fills) and row.fills[index] else ""
            if not content or content[-1].startswith("<w:tbl>"):
                content.append("<w:p/>")
            out.append(f"<w:tc><w:tcPr>{grid}{merge}{shade}</w:tcPr>{''.join(content)}</w:tc>")
            index = last + 1
        if not row.cells:
            out.append("<w:tc><w:p/></w:tc>")
        out.append("</w:tr>")
    return "".join(out) + "</w:tbl>"


def picture_xml(name: str, relation: str, number: int) -> str:
    return (f'<w:drawing><wp:inline><wp:extent cx="1905000" cy="1905000"/><wp:docPr id="{number}" name="{name}"/><a:graphic>'
            f'<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr><pic:cNvPr id="0" name="{name}"/><pic:cNvPicPr/>'
            f'</pic:nvPicPr><pic:blipFill><a:blip r:embed="{relation}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/>'
            '<a:ext cx="1905000" cy="1905000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>'
            "</wp:inline></w:drawing>")


def textbox(content: str) -> str:
    return f'<w:pict><v:shape><v:textbox><w:txbxContent>{content or "<w:p/>"}</w:txbxContent></v:textbox></v:shape></w:pict>'


def relations(items: list[tuple[str, str]]) -> bytes:
    body = "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{kind}" Target={quoteattr(target)}{' TargetMode="External"' if kind == "hyperlink" else ""}/>'
                   for i, (kind, target) in enumerate(items, start=1))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{body}</Relationships>").encode("utf-8")


def part_xml(root: str, body: str, attributes: str = "") -> bytes:
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:{root} {NS}{attributes}>{body}</w:{root}>'.encode("utf-8")
