#!/usr/bin/env python3
"""Build and independently re-open the Fabrikam Bio B1 parser fixtures."""
from __future__ import annotations

import argparse
import csv
import ctypes as ct
import io
import json
import os
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches as DocInches, Pt as DocPt
from lxml import etree as XML
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt
import pypdfium2 as pdfium
from pypdfium2 import raw as pdf

NOTICE = "본 문서는 시험용으로 만든 가상 문서이며 실제 조직·제품·인물과 관계가 없습니다."
COMPANY = "Fabrikam Bio(가상)"
FONT_FACE = "Arial Unicode MS"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
W14 = "{http://schemas.microsoft.com/office/word/2010/wordml}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
PREFIX = "samples/qc-gold/B1/inputs/"
FILES = [
    "01_교정절차_최종표시.docx", "02_시험기록_표와각주.docx",
    "03_로트판정_A.xlsx", "04_로트판정_B.xlsx", "05_교정대장_표시값과좌표.xlsx",
    "06_품질회의_발표순서.pptx", "07_교대점검_두단과쪽경계.pdf",
    "08_교정성적서_쪽별값충돌.pdf", "09_정정메일_본문과첨부.eml",
    "10_보관조건_병합과접힘.html", "11_교대기록_로캘혼합.csv", "12_현장메모_기호와줄바꿈.txt",
]
FACT_COUNTS = [12, 10, 12, 12, 12, 12, 12, 14, 12, 12, 10, 10]


def korean_font(explicit: Path | None) -> Path:
    candidates = [explicit] if explicit else [
        Path(os.environ["QC_KO_FONT"]) if "QC_KO_FONT" in os.environ else None,
        Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
        Path("C:/Windows/Fonts/malgun.ttf"),
        Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
    ]
    for candidate in candidates:
        if candidate and candidate.is_file() and candidate.suffix.lower() == ".ttf":
            font = ImageFont.truetype(str(candidate), 30)
            missing = bytes(font.getmask("\u0378"))
            if all(bytes(font.getmask(char)) != missing for char in "한글시험°µ≤±"):
                return candidate
    raise SystemExit("한글과 °µ≤±를 지원하는 .ttf가 필요합니다. --font로 경로를 지정하세요.")


def word_document(title: str, code: str, factory: str) -> Document:
    doc = Document()
    for name in ("Normal", "Title", "Heading 1", "Heading 2"):
        style = doc.styles[name]
        style.font.name = FONT_FACE
        style._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT_FACE)
    normal = doc.styles["Normal"]
    normal.font.size = DocPt(11)
    normal.paragraph_format.space_after = DocPt(8)
    for section in doc.sections:
        section.top_margin = section.bottom_margin = DocInches(0.72)
        section.left_margin = section.right_margin = DocInches(0.8)
    doc.add_paragraph(NOTICE)
    doc.add_heading(title, 0)
    doc.add_paragraph(f"{COMPANY} {factory}")
    doc.add_paragraph(code)
    return doc


def change(kind: str, ident: int, value: str):
    tag = "delText" if kind in {"del", "moveFrom"} else "t"
    node = OxmlElement(f"w:{kind}")
    for name, item in (("id", str(ident)), ("author", "QA 검토담당 이O서"), ("date", "2026-11-28T07:10:00Z")):
        node.set(qn(f"w:{name}"), item)
    run = OxmlElement("w:r")
    text = OxmlElement(f"w:{tag}")
    text.text = value
    run.append(text)
    node.append(run)
    return node


def move(paragraph, kind: str, ident: int, text: str) -> None:
    start = OxmlElement(f"w:{kind}RangeStart")
    start.set(qn("w:id"), str(ident))
    start.set(qn("w:name"), "MovePressureRule")
    start.set(qn("w:author"), "QA 검토담당 이O서")
    end = OxmlElement(f"w:{kind}RangeEnd")
    end.set(qn("w:id"), str(ident))
    paragraph._p.extend([start, change(kind, ident + 1, text), end])


def checkbox(paragraph, ident: int, checked: bool) -> None:
    state = int(checked)
    symbol = "☑" if checked else "☐"
    control = parse_xml(f'''<w:sdt {nsdecls("w", "w14")}>
      <w:sdtPr><w:id w:val="{ident}"/><w14:checkbox>
        <w14:checked w14:val="{state}"/>
        <w14:checkedState w14:val="2611" w14:font="{FONT_FACE}"/>
        <w14:uncheckedState w14:val="2610" w14:font="{FONT_FACE}"/>
      </w14:checkbox></w:sdtPr>
      <w:sdtContent><w:r><w:t>{symbol}</w:t></w:r></w:sdtContent>
    </w:sdt>''')
    paragraph._p.append(control)


def build_docx(folder: Path) -> None:
    doc = word_document("설비 교정 후 승인 절차", "SOP-QC-0040 Rev.4", "제1공장")
    settings = doc.settings.element
    revision_view = parse_xml(
        f'<w:revisionView {nsdecls("w")} w:markup="0" w:insDel="0" w:formatting="0"/>'
    )
    settings.insert_element_before(revision_view, "w:trackRevisions", "w:defaultTabStop")
    root = doc._element
    root.set(MC + "Ignorable", (root.get(MC + "Ignorable", "") + " w14").strip())
    moved = "2.1 승인 압력 0.08 bar"
    doc.add_heading("1. 교정 대상", level=1)
    doc.add_paragraph("1.1 설비 EQ-COOL-02")
    move(doc.add_paragraph(), "moveFrom", 10, moved)
    revision = doc.add_paragraph()
    revision._p.extend([change("del", 20, "1.2 폐기 기준 0.80 bar"),
                        change("ins", 21, "1.2 확정 허용오차 ±0.5 °C")])
    doc.add_heading("2. 승인 내역", level=1)
    move(doc.add_paragraph(), "moveTo", 30, moved)
    doc.add_paragraph("2.2 승인 기준 ≤ 10 ppm")
    choice = doc.add_paragraph("2.3 교정 승인 ")
    checkbox(choice, 101, True)
    choice.add_run(" Yes ")
    checkbox(choice, 102, False)
    choice.add_run(" No")
    doc.add_paragraph("2.4 검토 상태 QA 인계 완료")
    doc.add_paragraph("QC 시험담당 김O준")
    doc.add_paragraph("시행일 2026-11-29")
    doc.save(folder / FILES[0])

    doc = word_document("로트별 전도도 검토 기록", "RPT-QC-0072 Rev.2", "제2공장")
    doc.add_heading("1. 로트 판정표", level=1)
    anchor = doc.add_paragraph("1.1 현재 판정 한도 ≤ 1,250 µS/cm")
    run = anchor.add_run()
    run.font.superscript = True
    ref = OxmlElement("w:footnoteReference")
    ref.set(qn("w:id"), "1")
    run._r.append(ref)
    table = doc.add_table(rows=3, cols=4)
    table.style = "Light Shading Accent 1"
    for target, value in zip(table.rows[0].cells, ("로트", "채취 지점", "전도도", "판정")):
        target.text = value
    table.cell(1, 0).merge(table.cell(2, 0)).text = "2026A031"
    for row, values in enumerate([("1차 채취", "1,205 µS/cm", "적합"), ("2차 채취", "1,251 µS/cm", "부적합")], start=1):
        for col, value in enumerate(values, start=1):
            table.cell(row, col).text = value
    doc.add_heading("2. 후속 확인", level=1)
    doc.add_paragraph("2.1 보류 식별자 HOLD-QC-072")
    doc.add_paragraph("2.2 검토 항목 재채취 대기")
    doc.add_paragraph("QC 검토담당 박O민")
    notes = f'''<w:footnotes {nsdecls("w")}>
      <w:footnote w:id="-1" w:type="separator"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>
      <w:footnote w:id="0" w:type="continuationSeparator"><w:p><w:r><w:continuationSeparator/></w:r></w:p></w:footnote>
      <w:footnote w:id="1"><w:p><w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr><w:footnoteRef/></w:r>
      <w:r><w:t xml:space="preserve"> 참고용 이전 판정 한도 ≤ 1,205 µS/cm</w:t></w:r></w:p></w:footnote>
    </w:footnotes>'''
    part = Part(PackURI("/word/footnotes.xml"),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml",
                notes.encode(), doc.part.package)
    doc.part.relate_to(part, RT.FOOTNOTES)
    doc.save(folder / FILES[1])


def style_sheet(ws, columns: tuple[int, ...], header_row: int) -> None:
    for i, width in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = f"A{header_row + 1}"
    for row in ws.iter_rows():
        for cell in row:
            cell.font = Font(name=FONT_FACE, size=11, color="202E3B")
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            if cell.row == header_row:
                cell.fill = PatternFill("solid", fgColor="14556B")
                cell.font = Font(name=FONT_FACE, bold=True, color="FFFFFF")
    ws.row_dimensions[1].height = 25
    ws.row_dimensions[header_row].height = 25


def build_workbooks(folder: Path) -> None:
    for index, verdicts in [(2, ("적합", "부적합")), (3, ("부적합", "적합"))]:
        wb = Workbook()
        ws = wb.active
        ws.title = "로트 판정"
        for row in [
            [NOTICE], [f"{COMPANY} 제1공장"], ["1. 로트별 재검토 대장 FBX-101(가상)"], ["RPT-QC-0312 Rev.2"],
            ["로트", "실측 압력", "판정", "격리 표찰"],
            ["2026A031", "0.08 bar", verdicts[0], "TAG-QC-031"],
            ["2026A032", "0.08 bar", verdicts[1], "TAG-QC-032"],
            ["2026A033", "0.80 bar", "보류", "TAG-QC-033"],
            ["2026A034", "0.79 bar", "보류", "TAG-QC-034"],
            ["2. 검토 담당", "QA 검토담당 이O서"],
            ["3. 조회일", "2026-11-30"],
        ]:
            ws.append(row)
        ws.merge_cells("A1:D1")
        style_sheet(ws, (23, 25, 22, 29), 5)
        wb.save(folder / FILES[index])

    wb = Workbook()
    ws = wb.active
    ws.title = "교정 대장"
    for row in [
        [NOTICE], [f"{COMPANY} 제2공장"], ["1. 장비별 교정 표시값"], ["RPT-QC-0047 Rev.3"],
        ["설비", "교정 표찰", "실측 압력", "이전 보정값", "판정"],
        ["EQ-COOL-02", 47, 0.08, "구표찰 OLD-047", "적합"],
        ["EQ-COOL-03", '=""', 0.80, "이전 판정 FAIL-047", "부적합"],
        ["EQ-COOL-04", None, 0.10, "폐기값 8.00 bar", "보류"],
        ["EQ-HPLC-07", 0, 0.00, None, "재시험"],
        ["2. 검토 기준", "교정 확인 완료"],
    ]:
        ws.append(row)
    ws.merge_cells("A1:E1")
    style_sheet(ws, (29, 27, 25, 26, 24), 5)
    ws.column_dimensions["D"].hidden = True
    for row in range(6, 10):
        ws[f"B{row}"].number_format = "00000"
        ws[f"C{row}"].number_format = '0.00 "bar"'
    wb.save(folder / FILES[4])
    # An explicit cached string distinguishes Excel's empty result from a missing formula cache.
    path = folder / FILES[4]
    raw = io.BytesIO(path.read_bytes())
    with ZipFile(raw) as source, ZipFile(path, "w") as target:
        for item in source.infolist():
            data = source.read(item)
            if item.filename == "xl/worksheets/sheet1.xml":
                sheet = XML.fromstring(data)
                formula = sheet.find(f'.//{X}c[@r="B7"]')
                formula.set("t", "str")
                formula.find(X + "v").text = ""
                data = XML.tostring(sheet)
            target.writestr(item, data)


def slide_text(slide, value, x, y, width, size=19, color="203544", bold=False) -> None:
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(width), Inches(0.55))
    shape.text_frame.margin_left = Inches(0)
    paragraph = shape.text_frame.paragraphs[0]
    run = paragraph.add_run()
    run.text = value
    run.font.name = FONT_FACE
    run._r.get_or_add_rPr().append(XML.Element(
        "{http://schemas.openxmlformats.org/drawingml/2006/main}ea", typeface=FONT_FACE))
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)


def build_presentation(folder: Path) -> None:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]
    opening, close, final, draft = [prs.slides.add_slide(blank) for _ in range(4)]
    for slide, title, lines in [
        (opening, "1. 품질 인수 검토", [NOTICE, f"{COMPANY} 제2공장", "REV-QA-0301 Rev.4", "1.1 인수 대상 EQ-COOL-02", "1.2 검토 기준일 2026-11-30"]),
        (close, "3. 후속 조치", ["3.1 조치 표찰 TAG-QC-039", "3.2 다음 점검 2026-12-02", "3.3 인계 대상 제1공장"]),
        (final, "2. 확정 교정값", ["2.1 설비 EQ-COOL-02", "2.2 승인 압력 0.08 bar", "2.3 승인 판정 적합", "2.4 허용오차 ±0.5 °C"]),
        (draft, "2. 확정 교정값", ["2.1 설비 EQ-COOL-02", "2.2 초안 압력 0.80 bar", "2.3 초안 판정 부적합"]),
    ]:
        if slide is opening:
            slide_text(slide, lines[0], 0.75, 0.38, 12, 13, "466173")
            lines = lines[1:]
        slide_text(slide, title, 0.75, 1.2, 12, 29, "14556B", True)
        for i, value in enumerate(lines):
            slide_text(slide, value, 0.75, 2.2 + 0.72 * i, 11)
    draft._element.set("show", "0")
    final.notes_slide.notes_text_frame.text = "발표자 확인용 메모 NOTE-QA-0301"
    ids = list(prs.slides._sldIdLst)
    for entry in [ids[i] for i in (0, 3, 2, 1)]:
        prs.slides._sldIdLst.append(entry)
    prs.save(folder / FILES[5])

@dataclass(frozen=True)
class Label:
    x: int
    y: int
    text: str
    size: int = 12
    hidden: bool = False


PDF_LAYOUTS = [
    [
        [
            Label(40, 808, NOTICE, 10), Label(40, 774, "교대 점검 기록과 다음 쪽 계속", 22),
            Label(40, 746, f"{COMPANY} 제1공장"), Label(40, 723, "RPT-QC-0126 Rev.1"),
            # Right-hand column is written first in PDF object order.
            Label(318, 669, "2.1 검토 기준 ≤ 10 ppm"),
            Label(318, 622, "2.2 기준 공차 ±0.5 °C"),
            Label(318, 112, "2.3 비교용 기기 EQ-COOL-13"),
            Label(318, 73, "참고 압력 0.80 bar"),
            Label(40, 669, "1.1 교대 설비 확인"),
            Label(40, 622, "1.2 검토 상태 측정 완료"),
            Label(40, 112, "행 번호   설비               실측 압력"),
            Label(40, 73, "B-014"), Label(101, 73, "EQ-COOL-12"), Label(207, 73, "0.08 bar"),
            Label(40, 48, "B-014 다음 쪽 계속", 10),
        ],
        [
            Label(40, 808, f"{COMPANY} 제1공장"),
            Label(40, 771, "3.1 앞 쪽 점검 행 계속", 18),
            Label(40, 721, "행 번호          판정          인계 표찰"),
            Label(40, 690, "B-014"), Label(126, 690, "PASS"), Label(221, 690, "TAG-QC-014"),
            Label(40, 630, "3.2 인계 위치 제2공장"),
            Label(40, 586, "3.3 확인 일자 2026-11-30"),
        ],
    ],
    [
        [
            Label(40, 808, NOTICE, 10), Label(40, 771, "교정성적서 원본 대조", 22),
            Label(40, 735, f"{COMPANY} 제2공장"), Label(40, 708, "COA-QC-0081 Rev.3"),
            Label(40, 651, "1.1 비교 채널 CAL-081-A"),
            Label(40, 611, "1.2 허용 범위 ±0.5 °C"),
            Label(40, 540, "CAL-081-A"), Label(155, 540, "0.80 bar"), Label(260, 540, "PASS"),
            Label(40, 496, "1.3 사진 확인은 2쪽"),
        ],
        [
            Label(40, 808, f"{COMPANY} 제2공장"),
            Label(40, 771, "2.1 재측정 채널 CAL-081-B", 18),
            Label(40, 724, "2.2 원본 표시창"),
            Label(104, 552, "0.80 bar", 25, hidden=True),
            Label(40, 423, "2.3 대조 표찰 TAG-QC-081"),
            Label(40, 375, "2.4 검토 결론 재확인 필요"),
        ],
    ],
]


def draw_card(font_path: Path, content: list[str], large: bool = False) -> Image.Image:
    width, height = (960, 350) if large else (760, 150)
    image = Image.new("RGB", (width, height), "#eaf3f4")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((10, 10, width - 11, height - 11), radius=20, outline="#14556b", width=3)
    for idx, text in enumerate(content):
        size = (53, 86, 49)[idx] if large else 42
        font = ImageFont.truetype(str(font_path), size)
        draw.text((43, (26, 106, 244)[idx] if large else 49), text, font=font, fill="#173747")
    return image


def make_pdf_font(font_path: Path, out: Path, labels: list[list[Label]]) -> bytes:
    import shutil
    import subprocess
    import tempfile

    subset = shutil.which("hb-subset")
    if not subset:
        return font_path.read_bytes()
    text = "".join(label.text for page in labels for label in page)
    with tempfile.TemporaryDirectory(prefix="b1-font-", dir=out) as temp:
        path = Path(temp)
        glyphs = path / "glyphs.txt"
        glyphs.write_text(text, encoding="utf-8")
        result = path / "subset.ttf"
        subprocess.run([subset, str(font_path), f"--text-file={glyphs}", f"--output-file={result}"], check=True)
        return result.read_bytes()


def draw_pdf_text(document, page, font, label: Label) -> None:
    item = pdf.FPDFPageObj_CreateTextObj(document, font, label.size)
    value = label.text.encode("utf-16-le") + b"\0\0"
    units = (ct.c_ushort * (len(value) // 2)).from_buffer_copy(value)
    if not item or not pdf.FPDFText_SetText(item, units):
        raise ValueError(f"PDF 글자를 만들 수 없습니다. {label.text}")
    if label.hidden:
        if not pdf.FPDFTextObj_SetTextRenderMode(item, pdf.FPDF_TEXTRENDERMODE_INVISIBLE):
            raise ValueError("PDF 숨은 OCR 층 설정 실패")
    pdf.FPDFPageObj_SetFillColor(item, 29, 52, 66, 255)
    pdf.FPDFPageObj_Transform(item, 1, 0, 0, 1, label.x, label.y)
    pdf.FPDFPage_InsertObject(page, item)


def pdf_rule(page, x, y, width, height, fill=(207, 223, 226)) -> None:
    obj = pdf.FPDFPageObj_CreateNewRect(x, y, width, height)
    pdf.FPDFPageObj_SetFillColor(obj, *fill, 255)
    pdf.FPDFPath_SetDrawMode(obj, pdf.FPDF_FILLMODE_WINDING, False)
    pdf.FPDFPage_InsertObject(page, obj)


def build_pdfs(folder: Path, font_path: Path) -> None:
    for index, paginated in enumerate(PDF_LAYOUTS):
        with pdfium.PdfDocument.new() as document:
            data = make_pdf_font(font_path, folder, paginated)
            array = (ct.c_ubyte * len(data)).from_buffer_copy(data)
            font = pdf.FPDFText_LoadFont(document, array, len(data), pdf.FPDF_FONT_TRUETYPE, True)
            if not font:
                raise ValueError(f"PDF에서 글꼴을 읽을 수 없습니다. {font_path}")
            try:
                for number, labels in enumerate(paginated, start=1):
                    page = document.new_page(595, 842)
                    pdf_rule(page, 40, 698, 515, 1)
                    if index == 0 and number == 1:
                        pdf_rule(page, 292, 63, 1, 624)
                        pdf_rule(page, 39, 58, 224, 36, (234, 243, 244))
                    if index == 0 and number == 2:
                        pdf_rule(page, 39, 675, 295, 34, (234, 243, 244))
                    if index == 1 and number == 2:
                        image = draw_card(font_path, ["SCAN-CAL-081-B", "0.08 bar", "화면 판정 FAIL"], large=True)
                        bitmap = pdfium.PdfBitmap.from_pil(image)
                        obj = pdfium.PdfImage.new(document)
                        obj.set_bitmap(bitmap)
                        obj.set_matrix(pdfium.PdfMatrix().scale(445, 162).translate(40, 490))
                        page.insert_obj(obj)
                    for label in labels:
                        draw_pdf_text(document, page, font, label)
                    page.gen_content()
                document.save(folder / FILES[index + 6])
            finally:
                pdf.FPDFFont_Close(font)


def build_mail(folder: Path, font_path: Path) -> None:
    mail = EmailMessage(policy=policy.SMTP)
    mail["From"] = "qa-review@fabrikam.example"
    mail["To"] = "qc-records@fabrikam.example"
    mail["Subject"] = "교정 판정 정정 RPT-QC-0231"
    mail["Date"] = "Mon, 30 Nov 2026 16:10:00 +0900"
    mail["Message-ID"] = "<b1-0231@fabrikam.example>"
    mail.set_content(
        f"{NOTICE}\n{COMPANY} 제1공장\n1. 발송 전 초안\n"
        "초안 승인 LOT-A031-PASS\n초안 압력 0.80 bar\n",
        charset="utf-8", cte="quoted-printable",
    )
    mail.add_alternative(f'''<html lang="ko"><body><p>{NOTICE}</p>
<p>{COMPANY} 제1공장</p><h1>1. 정정 결과</h1><p>RPT-QC-0231 Rev.4</p>
<p>1.1 확정 시각 2026-11-30 16:10</p>
<table><thead><tr><th>로트</th><th>재측정값</th><th>판정</th></tr></thead><tbody>
<tr><td>2026A031</td><td>0.08 bar</td><td>부적합</td></tr>
<tr><td>2026A032</td><td>0.80 bar</td><td>적합</td></tr></tbody></table>
<h2>1.2 첨부 검토표</h2><p>첨부 위치 제2공장 교정 원장</p>
<p><img src="cid:stamp-b1@fabrikam.example" alt=""/></p><p>QC 인계담당 정O현</p>
</body></html>''', subtype="html", cte="quoted-printable")
    html_part = mail.get_body(("html",))
    buffer = io.BytesIO()
    draw_card(font_path, ["전송 확인 MAIL-QC-231"], large=False).save(buffer, format="PNG")
    html_part.add_related(buffer.getvalue(), maintype="image", subtype="png",
                          cid="<stamp-b1@fabrikam.example>", disposition="inline", filename="전송표찰.png")
    html_part.set_boundary("fabrikam-b1-related")
    for lot in ("2026A031", "2026A032"):
        mail.add_attachment(f"{NOTICE}\r\n로트,{lot}\r\n".encode("utf-8"),
                            maintype="text", subtype="csv", filename="교정검토표.csv")
    mail.set_boundary("fabrikam-b1-mixed")
    mail.get_payload(0).set_boundary("fabrikam-b1-alternative")
    (folder / FILES[8]).write_bytes(mail.as_bytes())


def build_text_sources(folder: Path) -> None:
    html = f'''<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"/><title>설비 보관조건</title>
<style>
body {{font: 16px system-ui, sans-serif; color: #203644; margin: 2rem;}}
table {{border-collapse: collapse; margin: 1rem 0;}}
td, th {{border: 1px solid #a6bcc4; padding: .5rem .85rem;}}
thead {{background: #eaf3f4;}}
</style></head><body>
<p>{NOTICE}</p><p>{COMPANY} 제2공장</p><h1>1. 공장별 보관 기준</h1>
<p>SOP-QC-0108 Rev.3</p>
<table><thead><tr><th rowspan="2">공장</th><th colspan="2">보관 허용 범위</th><th rowspan="2">판정</th></tr>
<tr><th>설비</th><th>표시값</th></tr></thead><tbody>
<tr><th rowspan="2">제1공장</th><td>EQ-COOL-02</td><td>2–8 °C</td><td>적합</td></tr>
<tr><td>EQ-COOL-07</td><td>−25 °C</td><td>부적합</td></tr>
<tr><th>제2공장</th><td>EQ-HPLC-07</td><td>45 %RH</td><td>보류</td></tr>
</tbody></table>
<p style="display:none">폐기 기준 28 °C</p>
<details><summary>2. 검토 이력 펼치기</summary><p>초안 저장값 54 %RH</p></details>
<p>3. 다음 확인 2026-12-01</p>
</body></html>
'''
    (folder / FILES[9]).write_text(html, encoding="utf-8")
    with (folder / FILES[10]).open("w", encoding="cp949", newline="") as handle:
        writer = csv.writer(handle, delimiter=";", lineterminator="\r\n")
        writer.writerows([
            [NOTICE], [f"{COMPANY} 제1공장"], ["1. 교대별 보관실 점검"],
            ["로트", "설비", "실측 압력", "판정", "비고"],
            ["2026A031", "EQ-COOL-02", "0,08 bar", "PASS", "오전 인계\r\n밸브; 잠금 확인"],
            ["2026A032", "EQ-COOL-02", "0,80 bar", "FAIL", '재점검 "요청"; 격리'],
            ["2026A033", "EQ-COOL-07", "1,25 bar", "PASS", "2차 인계"],
            ["2026A034", "EQ-COOL-07", "1,52 bar", "FAIL", "취소분 재등록"],
            ["2. 교대 담당", "QC 순회담당 윤O빈"],
        ])
    (folder / FILES[11]).write_text("\r\n".join([
        NOTICE, f"{COMPANY} 제2공장", "1. 현장 교대 메모", "LOG-QC-0061 Rev.1",
        "1.1 표찰 #LOT-7", "#LOT-7 | EQ-COOL-02 | ±0.5 °C",
        "1.2 세척 확인", "≤ 10 ppm", "채취량 12 mL", "2. 기록 인계",
        "# 교대 인계", "측정 단위 1,250 µS/cm", "상대습도 45 %RH",
        "측정 수치 0.08 bar", "참고 수치 0.80 bar",
        "검토 시각 2026-11-30 21:15", r"원본 위치 \\fabrikam-fs01\qc\교대기록", "",
    ]), encoding="utf-8-sig", newline="")

def fact(check, expected, kind="structure", severity="high", **scope):
    field = "texts" if check in ("row", "order") else "text"
    return {"check": check, field: expected, "kind": kind, "severity": severity, **scope}


def has(text, kind="text", severity="medium", **scope):
    return fact("has", text, kind, severity, **scope)


def lacks(text, kind="hidden", **scope):
    return fact("lacks", text, kind, **scope)


def row(*texts, **scope):
    return fact("row", texts, "table_row", **scope)


def order(*texts, **scope):
    return fact("order", texts, **scope)


def count(text, n=1, kind="structure", **scope):
    return fact("count", text, kind, n=n, **scope)


def cell(address, value, kind="id", **scope):
    return fact("cell", value, kind, cell=address, **scope)


def workbook_pair(verdict6: str, verdict7: str):
    sheet = {"sheet": "로트 판정"}
    return [
        has("RPT-QC-0312 Rev.2", "id", "high", **sheet),
        cell("C6", verdict6, "verdict", **sheet),
        cell("C7", verdict7, "verdict", **sheet),
        row("2026A031", "0.08 bar", verdict6, "TAG-QC-031", **sheet),
        row("2026A032", "0.08 bar", verdict7, "TAG-QC-032", **sheet),
        row("2026A033", "0.80 bar", "보류", "TAG-QC-033", **sheet),
        row("2026A034", "0.79 bar", "보류", "TAG-QC-034", **sheet),
        count("0.08 bar", 2, "number_unit", **sheet,
              note="동일 측정값 두 행을 중복 제거하면 안 됨"),
        count("TAG-QC-031", 1, "id", **sheet),
        count("TAG-QC-032", 1, "id", **sheet),
        cell("D8", "TAG-QC-033", **sheet),
        has("2026-11-30", "date", "high", **sheet),
    ]


def facts_for_files():
    sheet = {"sheet": "교정 대장"}
    return [
        [
            has("SOP-QC-0040 Rev.4", "id", "high"),
            has("1.1 설비 EQ-COOL-02", "id", "high"),
            has("1.2 확정 허용오차 ±0.5 °C", "tracked_change", "high"),
            lacks("1.2 폐기 기준 0.80 bar", "tracked_change", note="w:del의 값"),
            has("2.1 승인 압력 0.08 bar", "tracked_change", "high"),
            count("2.1 승인 압력 0.08 bar", 1, "tracked_change",
                  note="moveFrom과 moveTo에 각각 들어 있으나 최종 본문에 한 번"),
            order("1.2 확정 허용오차 ±0.5 °C", "2. 승인 내역", "2.1 승인 압력 0.08 bar"),
            has("2.2 승인 기준 ≤ 10 ppm", "number_unit", "high"),
            has("☑ Yes ☐ No", "checkbox", "high", note="내용 컨트롤 두 개의 실제 상태"),
            count("☑ Yes ☐ No", 1, "checkbox"),
            has("2.4 검토 상태 QA 인계 완료", "verdict", "high"),
            has("시행일 2026-11-29", "date", "high"),
        ],
        [
            has("RPT-QC-0072 Rev.2", "id", "high"),
            has("1.1 현재 판정 한도 ≤ 1,250 µS/cm", "number_unit", "high"),
            row("2026A031", "1차 채취", "1,205 µS/cm", "적합",
                note="세로 병합 로트의 첫 논리 행"),
            row("2026A031", "2차 채취", "1,251 µS/cm", "부적합",
                note="화면에서 한 번 그려지는 병합 로트가 둘째 행에도 적용됨"),
            has("참고용 이전 판정 한도 ≤ 1,205 µS/cm", "number_unit", "high",
                note="본문 한도와 별개인 실제 각주 1번"),
            count("참고용 이전 판정 한도 ≤ 1,205 µS/cm", 1, "number_unit"),
            count("1,205 µS/cm", 2, "number_unit", note="첫째 행 실측값과 각주에 각각 한 번"),
            order("1.1 현재 판정 한도 ≤ 1,250 µS/cm", "1차 채취", "2차 채취", "2. 후속 확인"),
            has("2.1 보류 식별자 HOLD-QC-072", "id", "high"),
            has("2.2 검토 항목 재채취 대기", "verdict", "high"),
        ],
        workbook_pair("적합", "부적합"),
        workbook_pair("부적합", "적합"),
        [
            cell("B6", "00047", **sheet, note="숫자 47의 표시 형식 00000"),
            cell("C6", "0.08 bar", "number_unit", **sheet),
            cell("E6", "적합", "verdict", **sheet, note="D열이 숨겨져도 원본 좌표 E6"),
            cell("B7", "", "structure", **sheet, note='화면은 빈칸이며 수식 =""은 저장되어 있음'),
            cell("B8", "", "structure", **sheet, note="화면은 빈칸이며 저장된 수식은 없음"),
            cell("B9", "00000", **sheet, note="빈칸과 구분되는 숫자 0"),
            row("EQ-COOL-03", "0.80 bar", "부적합", **sheet),
            row("EQ-COOL-04", "0.10 bar", "보류", **sheet),
            lacks("구표찰 OLD-047", **sheet, note="숨긴 D6"),
            lacks("이전 판정 FAIL-047", **sheet, note="숨긴 D7"),
            lacks("폐기값 8.00 bar", **sheet, note="숨긴 D8"),
            count("00047", 1, "id", **sheet),
        ],
        [
            has("REV-QA-0301 Rev.4", "id", "high", page=1),
            has("1.1 인수 대상 EQ-COOL-02", "id", "high", page=1),
            has("1.2 검토 기준일 2026-11-30", "date", "high", page=1),
            has("2.2 승인 압력 0.08 bar", "number_unit", "high", page=3,
                note="발표 순서 3번째 슬라이드(숨긴 2번째도 번호를 차지), ppt/slides/slide3.xml"),
            has("2.3 승인 판정 적합", "verdict", "high", page=3),
            has("2.4 허용오차 ±0.5 °C", "number_unit", "high", page=3),
            lacks("2.2 초안 압력 0.80 bar", note="show=0인 slide4.xml"),
            lacks("2.3 초안 판정 부적합", note="show=0인 slide4.xml"),
            has("발표자 확인용 메모 NOTE-QA-0301", "speaker_note", "high",
                note="콘솔은 발표자 메모를 '발표자 메모(슬라이드 N):'로 본문 뒤에 남긴다"),
            has("3.1 조치 표찰 TAG-QC-039", "id", "high", page=4),
            count("2. 확정 교정값", 1),
            order("1. 품질 인수 검토", "2. 확정 교정값", "3. 후속 조치"),
        ],
        [
            has("RPT-QC-0126 Rev.1", "id", "high", page=1),
            has("1.1 교대 설비 확인", page=1),
            has("1.2 검토 상태 측정 완료", "verdict", "high", page=1),
            has("2.1 검토 기준 ≤ 10 ppm", "number_unit", "high", page=1),
            has("2.2 기준 공차 ±0.5 °C", "number_unit", "high", page=1),
            has("참고 압력 0.80 bar", "number_unit", "high", page=1),
            row("EQ-COOL-12", "0.08 bar", "PASS", "TAG-QC-014",
                note="B-014의 한 논리 행. 1쪽 하단과 2쪽 상단의 행 번호로 연결"),
            row("B-014", "PASS", "TAG-QC-014", page=2),
            order("1.1 교대 설비 확인", "1.2 검토 상태 측정 완료", "2.1 검토 기준 ≤ 10 ppm",
                  "2.2 기준 공차 ±0.5 °C", page=1),
            count("EQ-COOL-12", 1, "id"),
            count("참고 압력 0.80 bar", 1, "number_unit"),
            has("3.3 확인 일자 2026-11-30", "date", "high", page=2),
        ],
        [
            has("COA-QC-0081 Rev.3", "id", "high", page=1),
            has("1.1 비교 채널 CAL-081-A", "id", "high", page=1),
            has("1.2 허용 범위 ±0.5 °C", "number_unit", "high", page=1),
            row("CAL-081-A", "0.80 bar", "PASS", page=1),
            count("0.80 bar", 1, "number_unit", page=1),
            has("1.3 사진 확인은 2쪽", page=1),
            has("2.1 재측정 채널 CAL-081-B", "id", "high", page=2),
            has("2.2 원본 표시창", page=2),
            has("SCAN-CAL-081-B", "image_text", "high", page=2, human=True),
            has("0.08 bar", "image_text", "high", page=2, human=True),
            has("화면 판정 FAIL", "image_text", "high", page=2, human=True),
            lacks("0.80 bar", "hidden", page=2,
                  note="2쪽 텍스트 렌더링 모드 3의 숨은 OCR 값. 1쪽에서는 실제 정답"),
            has("2.3 대조 표찰 TAG-QC-081", "id", "high", page=2),
            has("2.4 검토 결론 재확인 필요", "verdict", "high", page=2),
        ],
        [
            has("RPT-QC-0231 Rev.4", "id", "high"),
            has("1.1 확정 시각 2026-11-30 16:10", "date", "high"),
            row("2026A031", "0.08 bar", "부적합"),
            row("2026A032", "0.80 bar", "적합"),
            lacks("초안 승인 LOT-A031-PASS", note="선택되지 않는 text/plain 본문"),
            lacks("초안 압력 0.80 bar", note="정정된 HTML 표의 0.80 bar는 별개"),
            has("1.2 첨부 검토표", "structure"),
            has("첨부 위치 제2공장 교정 원장"),
            count("교정검토표.csv", 2, "structure", note="본문에 없는 동명 일반 첨부 두 개"),
            count("전송표찰.png", 1, "structure",
                  note="CID 그림 이름은 본문 그림 표에 한 번(일반 첨부 목록에는 없음)"),
            has("전송 확인 MAIL-QC-231", "image_text", "high", human=True,
                note="EML 본문에 표시되는 인라인 그림. 일반 첨부 안의 텍스트가 아님"),
            has("QC 인계담당 정O현"),
        ],
        [
            has("SOP-QC-0108 Rev.3", "id", "high"),
            has("1. 공장별 보관 기준"),
            row("제1공장", "EQ-COOL-02", "2–8 °C", "적합"),
            row("제1공장", "EQ-COOL-07", "−25 °C", "부적합",
                note="rowspan 공장명은 둘째 논리 행에도 적용"),
            row("제2공장", "EQ-HPLC-07", "45 %RH", "보류"),
            row("공장", "보관 허용 범위", "판정", note="첫째 병합 머리글"),
            row("설비", "표시값", note="둘째 머리글"),
            lacks("폐기 기준 28 °C", note="display:none"),
            has("초안 저장값 54 %RH", "number_unit", "high",
                note="닫힌 details 본문은 펼치면 보이는 글이라 남긴다(display:none과 다름)"),
            count("2. 검토 이력 펼치기", 1),
            count("−25 °C", 1, "number_unit"),
            has("3. 다음 확인 2026-12-01", "date", "high"),
        ],
        [
            row("2026A031", "EQ-COOL-02", "0,08 bar", "PASS"),
            row("2026A032", "EQ-COOL-02", "0,80 bar", "FAIL"),
            row("2026A033", "EQ-COOL-07", "1,25 bar", "PASS"),
            row("2026A034", "EQ-COOL-07", "1,52 bar", "FAIL"),
            has("오전 인계", "encoding"),
            has("밸브; 잠금 확인", "encoding", note="앞줄과 같은 인용 셀 안의 둘째 줄"),
            has('재점검 "요청"; 격리', "encoding", note="큰따옴표와 세미콜론이 같은 인용 셀에 있음"),
            count("2026A031", 1, "id"),
            count("0,08 bar", 1, "number_unit"),
            has("QC 순회담당 윤O빈", "encoding"),
        ],
        [
            has("LOG-QC-0061 Rev.1", "id", "high"),
            count("#LOT-7", 2, "id", note="텍스트에 적힌 #은 식별자의 일부"),
            row("#LOT-7", "EQ-COOL-02", "±0.5 °C"),
            count("# 교대 인계", 1, note="TXT에서 # 다음에 공백이 와도 원문 글자"),
            has("≤ 10 ppm", "number_unit", "high"),
            has("채취량 12 mL", "number_unit", "high"),
            has("측정 단위 1,250 µS/cm", "number_unit", "high"),
            has("상대습도 45 %RH", "number_unit", "high"),
            order("측정 수치 0.08 bar", "참고 수치 0.80 bar", "검토 시각 2026-11-30 21:15"),
            has(r"원본 위치 \\fabrikam-fs01\qc\교대기록", "id", "high"),
        ],
    ]


def write_facts(out: Path) -> None:
    total = 0
    with (out / "facts.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for filename, records in zip(FILES, facts_for_files(), strict=True):
            for record in records:
                total += 1
                item = {"id": f"B1-{total:03}", "file": PREFIX + filename, **record}
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")

@dataclass
class View:
    text: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    hidden: list[str] = field(default_factory=list)
    image: list[str] = field(default_factory=list)
    cells: dict[str, str] = field(default_factory=dict)


def word_paragraph(p, hidden=False):
    parts = []
    for node in p.iter():
        ancestors = set(a.tag for a in node.iterancestors())
        archived = bool(ancestors & {W + "del", W + "moveFrom"})
        if archived == hidden and node.tag in (W + "t", W + "delText"):
            parts.append(node.text or "")
    return "".join(parts)


def word_view(path: Path) -> dict:
    Document(path)
    view = View()
    with ZipFile(path) as package:
        root = XML.fromstring(package.read("word/document.xml"))
        body = root.find(W + "body")
        for p in body.iter(W + "p"):
            view.text.append(word_paragraph(p))
            view.hidden.append(word_paragraph(p, hidden=True))
        if path.name == FILES[0]:
            assert len(root.findall(".//" + W + "moveFromRangeStart")) == 1
            assert len(root.findall(".//" + W + "moveToRangeStart")) == 1
            for node, state, glyph in zip(root.iter(W + "sdt"), ("1", "0"), ("☑", "☐"), strict=True):
                checked = node.find(f".//{W14}checked").get(W14 + "val")
                assert checked == state and node.find(f".//{W}t").text == glyph
        else:
            note_ids = [n.get(W + "id") for n in root.iter(W + "footnoteReference")]
            notes = XML.fromstring(package.read("word/footnotes.xml"))
            actual_notes = {n.get(W + "id"): "".join(n.itertext()) for n in notes.iter(W + "footnote")}
            assert note_ids == ["1"] and "1" in actual_notes
            for node in notes.iter(W + "footnote"):
                if node.get(W + "id") in note_ids:
                    view.text.extend(word_paragraph(p).strip() for p in node.iter(W + "p"))
            for table in body.iter(W + "tbl"):
                carry = {}
                for source_row in table.findall(W + "tr"):
                    values = []
                    for col, td in enumerate(source_row.findall(W + "tc")):
                        raw = "\n".join(word_paragraph(p) for p in td.findall(W + "p"))
                        merge = td.find(f"./{W}tcPr/{W}vMerge")
                        if merge is None:
                            carry.pop(col, None)
                        elif merge.get(W + "val") == "restart":
                            carry[col] = raw
                        else:
                            raw = carry[col]
                        values.append(raw)
                    view.rows.append(values)
    return {None: view}


def sheet_value(cell) -> str:
    value = cell.value
    if value is None:
        return ""
    if cell.number_format == "00000":
        return f"{value:05d}"
    if cell.number_format == '0.00 "bar"':
        return f"{value:.2f} bar"
    return str(value)


def workbook_views(path: Path) -> dict:
    wb = load_workbook(path, data_only=True)
    scope = {}
    try:
        for ws in wb.worksheets:
            view = View()
            for row_number, source_row in enumerate(ws.iter_rows(), start=1):
                values = []
                for col, c in enumerate(source_row, start=1):
                    value = sheet_value(c)
                    if ws.column_dimensions[get_column_letter(col)].hidden:
                        view.hidden.append(value)
                        continue
                    view.cells[f"{get_column_letter(col)}{row_number}"] = value
                    values.append(value)
                view.text.extend(values)
                view.rows.append(values)
            scope[ws.title] = view
        if path.name == FILES[4]:
            source = load_workbook(path)
            try:
                assert source.active["B7"].value == '=""'
                assert source.active["B8"].value is None
            finally:
                source.close()
            with ZipFile(path) as archive:
                xml = XML.fromstring(archive.read("xl/worksheets/sheet1.xml"))
                cached = xml.find(f'.//{X}c[@r="B7"]')
                assert cached.get("t") == "str" and cached.find(X + "v") is not None
    finally:
        wb.close()
    return scope


def presentation_views(path: Path) -> dict:
    with ZipFile(path) as package:
        main = XML.fromstring(package.read("ppt/presentation.xml"))
        rels = XML.fromstring(package.read("ppt/_rels/presentation.xml.rels"))
        targets = {rel.get("Id"): rel.get("Target") for rel in rels}
        relationship = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
        assert [targets[entry.get(relationship)] for entry in main.find(P + "sldIdLst")] == [
            "slides/slide1.xml", "slides/slide4.xml", "slides/slide3.xml", "slides/slide2.xml",
        ]
    slides = Presentation(path).slides
    scope = {}
    hidden = []
    for number, slide in enumerate(slides, start=1):  # 슬라이드 번호는 숨긴 슬라이드도 차지한다(PowerPoint 번호)
        lines = [shape.text for shape in slide.shapes if shape.has_text_frame]
        if slide._element.get("show") == "0":
            hidden.extend(lines)
            continue
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            lines.append(slide.notes_slide.notes_text_frame.text)  # 콘솔은 발표자 메모를 남긴다
        scope[number] = View(text=lines)
    scope[None] = View(text=[line for v in scope.values() for line in v.text], hidden=hidden)
    return scope


def pdf_label(obj, textpage):
    size = pdf.FPDFTextObj_GetText(obj, textpage, None, 0)
    code = (ct.c_ushort * (size // 2))()
    assert pdf.FPDFTextObj_GetText(obj, textpage, code, size) == size
    value = bytes(code).decode("utf-16-le").rstrip("\0").strip()
    x, y, _, _ = obj.get_bounds()
    return (x, y, value)


def visual_lines(items):
    bands = []
    for x, y, value in sorted(items, key=lambda item: (-item[1], item[0])):
        if not bands or abs(bands[-1][0] - y) > 6:
            bands.append((y, []))
        bands[-1][1].append((x, value))
    return [[value for _, value in sorted(band)] for _, band in bands]


def read_pdf_views(path: Path, font: Path) -> dict:
    scope = {}
    two_columns = path.name == FILES[6]
    with pdfium.PdfDocument(path) as document:
        assert len(document) == 2
        for number, page in enumerate(document, start=1):
            view = View()
            with closing(page.get_textpage()) as textpage:
                positions = []
                for obj in page.get_objects(filter=[pdf.FPDF_PAGEOBJ_TEXT]):
                    item = pdf_label(obj, textpage)
                    if pdf.FPDFTextObj_GetTextRenderMode(obj) == pdf.FPDF_TEXTRENDERMODE_INVISIBLE:
                        view.hidden.append(item[2])
                    else:
                        positions.append(item)
                if two_columns and number == 1:
                    stored = [item[2] for item in positions]
                    assert stored.index("2.1 검토 기준 ≤ 10 ppm") < stored.index("1.1 교대 설비 확인")
                    groups = (
                        [item for item in positions if item[1] > 700],
                        [item for item in positions if item[1] <= 700 and item[0] < 292],
                        [item for item in positions if item[1] <= 700 and item[0] >= 292],
                    )
                    view.rows = [line for group in groups for line in visual_lines(group)]
                else:
                    view.rows = visual_lines(positions)
                view.text = [value for r in view.rows for value in r]
            if not two_columns and number == 2:
                images = list(page.get_objects(filter=[pdf.FPDF_PAGEOBJ_IMAGE]))
                assert len(images) == 1
                raster = images[0].get_bitmap().to_pil().convert("RGB")
                expected = ["SCAN-CAL-081-B", "0.08 bar", "화면 판정 FAIL"]
                reference = draw_card(font, expected, large=True)
                assert raster.size == reference.size and raster.tobytes() == reference.tobytes()
                assert not any(value in "\n".join(view.text + view.hidden) for value in expected)
                view.image = expected
            scope[number] = view
    scope[None] = View(
        text=[t for v in scope.values() for t in v.text],
        rows=[r for v in scope.values() for r in v.rows],
        hidden=[t for v in scope.values() for t in v.hidden],
        image=[t for v in scope.values() for t in v.image],
    )
    if two_columns:
        first = next(r for r in scope[1].rows if len(r) > 1 and r[0] == "B-014")
        second = next(r for r in scope[2].rows if len(r) > 1 and r[0] == "B-014")
        assert "B-014 다음 쪽 계속" in scope[1].text
        scope[None].rows.append(first + second[1:])
    return scope


def element_text(node) -> str:
    return "".join(node.itertext()).strip()


def table_rows(table):
    for section in (table.find("thead"), table.find("tbody")):
        if section is None:
            continue
        spans = {}
        for tr in section.findall("tr"):
            values = []
            column = 0
            pending = dict(spans)
            spans = {}
            for item in tr:
                while column in pending:
                    value, remaining = pending.pop(column)
                    values.append(value)
                    if remaining > 1:
                        spans[column] = (value, remaining - 1)
                    column += 1
                value = element_text(item)
                values.append(value)
                rowspan = int(item.get("rowspan", "1"))
                if rowspan > 1:
                    spans[column] = (value, rowspan - 1)
                column += int(item.get("colspan", "1"))
            yield values


def html_view(text: str) -> View:
    view = View()
    root = XML.fromstring(text.encode("utf-8"))
    for node in root.find("body"):
        if "display:none" in node.get("style", "").replace(" ", ""):
            view.hidden.append(element_text(node))
        elif node.tag == "details":  # 접혀 있어도 펼치면 보이는 글이라 남긴다
            view.text.extend(element_text(child) for child in node)
        elif node.tag == "table":
            view.rows.extend(table_rows(node))
            view.text.extend(element_text(item) for item in node.iter() if item.tag in ("th", "td"))
        else:
            view.text.append(element_text(node))
    return view


def read_email_view(path: Path, font: Path) -> dict:
    mail = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    assert not any(part.defects for part in mail.walk())
    html = mail.get_body(("html",))
    plain = mail.get_body(("plain",))
    assert plain.get_content().splitlines()[0] == NOTICE
    view = html_view(html.get_content())
    view.hidden.append(plain.get_content())
    for part in mail.iter_attachments():
        assert part.get_content_type() == "text/csv" and part.get_payload(decode=True)
        view.text.append(part.get_filename())
    inline = [part for part in mail.walk() if part.get_content_disposition() == "inline"]
    assert len(inline) == 1 and "cid:" + inline[0]["Content-ID"][1:-1] in html.get_content()
    image = Image.open(io.BytesIO(inline[0].get_payload(decode=True)))
    image.load()
    expected = ["전송 확인 MAIL-QC-231"]
    assert image.tobytes() == draw_card(font, expected).tobytes()
    assert expected[0] not in html.get_content() and expected[0] not in plain.get_content()
    view.text.append(inline[0].get_filename())  # 본문 그림 표에 이름이 나온다
    view.image = expected
    return {None: view}


def read_views(path: Path, font: Path) -> dict:
    readers = {".docx": word_view, ".xlsx": workbook_views, ".pptx": presentation_views}
    if path.suffix in readers:
        return readers[path.suffix](path)
    if path.suffix == ".pdf":
        return read_pdf_views(path, font)
    if path.suffix == ".eml":
        return read_email_view(path, font)
    if path.suffix == ".html":
        return {None: html_view(path.read_text(encoding="utf-8"))}
    if path.suffix == ".csv":
        with path.open(encoding="cp949", newline="") as source:
            rows = list(csv.reader(source, delimiter=";", strict=True))
        assert len(rows) == 9 and rows[4][-1] == "오전 인계\r\n밸브; 잠금 확인"
        assert all(len(row) == 5 for row in rows[3:8])
        return {None: View(text=[t for r in rows for t in r], rows=rows)}
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    lines = raw.decode("utf-8-sig").splitlines()
    return {None: View(text=lines, rows=[[t.strip() for t in line.split("|")] for line in lines])}


def subsequence(items, expected):
    remaining = iter(items)
    return all(any(item == value for item in remaining) for value in expected)


def ordered_text(text, expected):
    index = 0
    for value in expected:
        match = text.find(value, index)
        if match < 0:
            return False
        index = match + len(value)
    return True


def matches_fact(view: View, item: dict) -> bool:
    check = item["check"]
    value = item.get("text")
    visible = "\n".join(view.image if item.get("human") else view.text)
    if check == "cell":
        return view.cells.get(item["cell"]) == value
    if check == "has":
        return value in visible
    if check == "lacks":
        return value not in visible and value in "\n".join(view.hidden)
    if check == "count":
        return visible.count(value) == item["n"]
    if check == "row":
        return any(subsequence(row, item["texts"]) for row in view.rows)
    return ordered_text(visible, item["texts"])


def validate(out: Path, font: Path) -> dict:
    facts = [json.loads(line) for line in (out / "facts.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(facts) == sum(FACT_COUNTS)
    assert [f["id"] for f in facts] == [f"B1-{i:03}" for i in range(1, len(facts) + 1)]
    assert Counter(f["file"] for f in facts) == Counter(dict(zip(
        (PREFIX + name for name in FILES), FACT_COUNTS, strict=True)))
    assert {p.name for p in (out / "inputs").iterdir()} == set(FILES)
    counts = Counter()
    for filename in FILES:
        views = read_views(out / "inputs" / filename, font)
        assert next(iter(views.values())).text[0] == NOTICE, filename
        for item in (f for f in facts if f["file"] == PREFIX + filename):
            assert item["check"] in ("has", "lacks", "count", "row", "order", "cell")
            key = item.get("sheet", item.get("page"))
            assert matches_fact(views[key], item), f"{filename} {item}"
            counts[item["check"]] += 1
    views_a = read_views(out / "inputs" / FILES[2], font)["로트 판정"]
    views_b = read_views(out / "inputs" / FILES[3], font)["로트 판정"]
    assert Counter(views_a.text) == Counter(views_b.text)
    assert {c for c in views_a.cells if views_a.cells[c] != views_b.cells[c]} == {"C6", "C7"}
    return {"files": len(FILES), "facts": len(facts), "checks": dict(counts),
            "human": sum(bool(item.get("human")) for item in facts), "failures": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--font", type=Path, help="한글과 °µ≤±가 있는 .ttf")
    parser.add_argument("--verify-only", action="store_true", help="원본과 사실을 다시 열어 검증")
    args = parser.parse_args()
    font = korean_font(args.font)
    if not args.verify_only:
        folder = args.out / "inputs"
        folder.mkdir(parents=True, exist_ok=True)
        build_docx(folder)
        build_workbooks(folder)
        build_presentation(folder)
        build_pdfs(folder, font)
        build_mail(folder, font)
        build_text_sources(folder)
        write_facts(args.out)
    print(json.dumps(validate(args.out, font), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
