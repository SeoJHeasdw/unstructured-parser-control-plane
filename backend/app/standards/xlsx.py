"""표를 Excel 통합문서(xlsx)로 쓴다. 표준 라이브러리만 쓴다.

칸은 모두 inline 문자열 또는 정수로 쓴다. '='로 시작하는 글도 수식이 아니라 글로 남는다.
"""
from __future__ import annotations

import io
import re
import unicodedata
from xml.sax.saxutils import escape
import zipfile

# Excel 한 칸의 글자 한도
CELL_LIMIT = 32_767
SHEET_NAME_LIMIT = 31
ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
{sheets}</Types>"""
ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""
STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="2"><font><sz val="11"/><name val="맑은 고딕"/><family val="3"/><charset val="129"/></font><font><b/><sz val="11"/><name val="맑은 고딕"/><family val="3"/><charset val="129"/></font></fonts>
<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FFEDF1EF"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment wrapText="1" vertical="top"/></xf></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


def column(index: int) -> str:
    """0부터 센 열 번호의 Excel 열 이름(0 → A, 26 → AA)."""
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)


def _text(value) -> str:
    return ILLEGAL.sub("", str(value))[:CELL_LIMIT]


def sheet_names(names: list[str]) -> list[str]:
    out: list[str] = []
    for name in names:
        base = re.sub(r"[\[\]:*?/\\]", " ", name).strip().strip("'")[:SHEET_NAME_LIMIT] or "Sheet"
        candidate, number = base, 2
        while candidate.lower() in (item.lower() for item in out):
            suffix = f" ({number})"
            candidate, number = base[:SHEET_NAME_LIMIT - len(suffix)] + suffix, number + 1
        out.append(candidate)
    return out


def _sheet(headers: list[str], rows: list[list]) -> str:
    widths = [min(60, max(8, _width(str(header)) + 2)) for header in headers]
    body = []
    for row_index, row in enumerate([headers, *rows], 1):
        cells = []
        for col_index, value in enumerate(row):
            if value is None or value == "":
                continue
            ref = f"{column(col_index)}{row_index}"
            style = ' s="1"' if row_index == 1 else ""
            if isinstance(value, bool) or not isinstance(value, int):
                text = _text(value)
                if row_index > 1 and "\n" in text:
                    style = ' s="2"'
                if row_index > 1 and col_index < len(widths):
                    widths[col_index] = min(60, max(widths[col_index], max(_width(line) for line in text.split("\n")) + 2))
                cells.append(f'<c r="{ref}" t="inlineStr"{style}><is><t xml:space="preserve">{escape(text)}</t></is></c>')
            else:
                cells.append(f'<c r="{ref}"{style}><v>{value}</v></c>')
        body.append(f'<row r="{row_index}">{"".join(cells)}</row>')
    cols = "".join(f'<col min="{index + 1}" max="{index + 1}" width="{width}" customWidth="1"/>' for index, width in enumerate(widths))
    last = f"{column(max(len(headers), 1) - 1)}{len(rows) + 1}"
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
            '<sheetFormatPr defaultRowHeight="16.5"/>'
            + (f"<cols>{cols}</cols>" if cols else "")
            + f'<sheetData>{"".join(body)}</sheetData>'
            + (f'<autoFilter ref="A1:{last}"/>' if headers else "")
            + "</worksheet>")


def _filters(names: list[str], sheets: list[tuple[str, list[str], list[list]]]) -> str:
    items = "".join(f'<definedName name="_xlnm._FilterDatabase" localSheetId="{index}" hidden="1">'
                    f"'{escape(name.replace(chr(39), chr(39) * 2))}'!$A$1:${column(len(headers) - 1)}${len(rows) + 1}</definedName>"
                    for index, (name, (_, headers, rows)) in enumerate(zip(names, sheets)) if headers)
    return f"<definedNames>{items}</definedNames>" if items else ""


def workbook(sheets: list[tuple[str, list[str], list[list]]]) -> bytes:
    """sheets: (시트 이름, 머리글, 행들). 첫 행은 머리글이고 틀 고정·필터를 건다."""
    if not sheets:
        raise ValueError("시트가 없습니다.")
    names = sheet_names([name for name, _, _ in sheets])
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES.format(sheets="".join(
            f'<Override PartName="/xl/worksheets/sheet{index}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>\n'
            for index in range(1, len(sheets) + 1))))
        archive.writestr("_rels/.rels", ROOT_RELS)
        archive.writestr("xl/workbook.xml", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                         '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                         "<sheets>" + "".join(f'<sheet name="{escape(name, {chr(34): "&quot;"})}" sheetId="{index}" r:id="rId{index}"/>'
                                              for index, name in enumerate(names, 1)) + "</sheets>"
                         + _filters(names, sheets) + "</workbook>")
        archive.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         + "".join(f'<Relationship Id="rId{index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{index}.xml"/>'
                                   for index in range(1, len(sheets) + 1))
                         + f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                         "</Relationships>")
        archive.writestr("xl/styles.xml", STYLES)
        for index, (_, headers, rows) in enumerate(sheets, 1):
            archive.writestr(f"xl/worksheets/sheet{index}.xml", _sheet(headers, rows))
    return buffer.getvalue()
