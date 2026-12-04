"""Build the synthetic parser benchmark from native Office parts, raster images and PDFs."""

from __future__ import annotations

import argparse
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement, parse_xml
from docx.shared import Inches, Pt
from lxml import etree as ET
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import HexColor, black
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from edge_mail import build_emails

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / 'ocr-edge-cases'
FONT_DIR = Path('/Library/Fonts/IBM-Plex-Sans-KR')
FONT_NAME = 'IBM Plex Sans KR'
SYMBOL_FONT = '/System/Library/Fonts/Supplemental/Arial Unicode.ttf'
BLUE = '#233B50'
PALE = '#E8EEF2'
S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'
CT = 'http://schemas.openxmlformats.org/package/2006/content-types'
V = 'urn:schemas-microsoft-com:vml'
O = 'urn:schemas-microsoft-com:office:office'
X = 'urn:schemas-microsoft-com:office:excel'
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
WP = 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing'


def xml(namespace, name):
    return f'{{{namespace}}}{name}'


def sub(parent, namespace, name, value=None, **attributes):
    element = ET.SubElement(parent, xml(namespace, name), **attributes)
    element.text = value
    return element


def rewrite_package(source, target, edit):
    with ZipFile(source) as package:
        parts = {name: package.read(name) for name in package.namelist()}
    edit(parts)
    with ZipFile(target, 'w', ZIP_DEFLATED) as package:
        for name, payload in parts.items():
            package.writestr(name, ET.tostring(payload) if isinstance(payload, ET._Element) else payload)


def fit_print_width(sheet):
    options = sheet.find(xml(S, 'sheetPr'))
    if options is None:
        options = ET.Element(xml(S, 'sheetPr'))
        sheet.insert(0, options)
    sub(options, S, 'pageSetUpPr', fitToPage='1')
    setup = ET.Element(xml(S, 'pageSetup'), paperSize='9', orientation='landscape', fitToWidth='1', fitToHeight='1')
    following = sheet.find(xml(S, 'drawing'))
    if following is None:
        sheet.append(setup)
    else:
        following.addprevious(setup)


def add_form_controls(parts):
    sheet_name = 'xl/worksheets/sheet1.xml'
    rels_name = 'xl/worksheets/_rels/sheet1.xml.rels'
    vml_name = 'xl/drawings/vmlDrawing1.vml'
    sheet = parts[sheet_name] = ET.fromstring(parts[sheet_name])
    rels = parts[rels_name] = ET.fromstring(parts[rels_name])
    types = parts['[Content_Types].xml'] = ET.fromstring(parts['[Content_Types].xml'])
    fit_print_width(sheet)
    legacy = sub(sheet, S, 'legacyDrawing')
    legacy.set(xml(R, 'id'), 'rIdFormDrawing')
    sub(rels, PKG, 'Relationship', Id='rIdFormDrawing', Type=R + '/vmlDrawing', Target='../drawings/vmlDrawing1.vml')
    sub(types, CT, 'Default', Extension='vml', ContentType='application/vnd.openxmlformats-officedocument.vmlDrawing')
    vml = parts[vml_name] = ET.Element('xml', nsmap={'v': V, 'o': O, 'x': X})
    layout = sub(vml, O, 'shapelayout')
    layout.set(xml(V, 'ext'), 'edit')
    sub(layout, O, 'idmap', data='1').set(xml(V, 'ext'), 'edit')
    shape_type = sub(vml, V, 'shapetype', id='_x0000_t201', coordsize='21600,21600')
    shape_type.set(xml(O, 'spt'), '201')
    sub(shape_type, V, 'stroke', joinstyle='miter')
    sub(shape_type, V, 'path').set(xml(O, 'extrusionok'), 'f')

    groups = (
        (2, (('Yes', True, 6, 60), ('No', False, 75, 60))),
        (3, (('Yes', False, 6, 60), ('No', True, 75, 60))),
        (4, (('Cisco', True, 6, 69), ('Juniper', False, 81, 79), ('Other', True, 167, 70))),
        (5, (('Yes', False, 6, 60), ('No', False, 75, 60))),
    )
    shape_id = 1025
    for row, options in groups:
        for label, checked, offset, width in options:
            style = (f'position:absolute;margin-left:{(235 + offset) * .75}pt;'
                     f'margin-top:{(row - 1) * 23 + 3}pt;width:{width * .75}pt;height:16.5pt;z-index:{shape_id - 1024}')
            shape = sub(vml, V, 'shape', id=f'_x0000_s{shape_id}', type='#_x0000_t201', style=style, filled='f', stroked='f')
            box = sub(shape, V, 'textbox', style='mso-direction-alt:auto')
            line = ET.SubElement(box, 'div', style='text-align:left')
            ET.SubElement(line, 'font', face='Arial', size='220', color='#000000').text = label
            data = sub(shape, X, 'ClientData', ObjectType='Checkbox')
            sub(data, X, 'MoveWithCells')
            sub(data, X, 'Anchor', f'1, {offset}, {row - 1}, 4, 1, {offset + width}, {row - 1}, 25')
            sub(data, X, 'AutoFill', 'False')
            sub(data, X, 'AutoLine', 'False')
            sub(data, X, 'TextHAlign', 'Left')
            sub(data, X, 'TextVAlign', 'Center')
            if checked:
                sub(data, X, 'Checked', '1')
            sub(data, X, 'NoThreeD')
            shape_id += 1


def add_hidden_content(parts):
    book = ET.fromstring(parts['xl/workbook.xml'])
    book.findall(f'.//{xml(S, "sheet")}')[1].set('state', 'hidden')
    book.findall(f'.//{xml(S, "sheet")}')[2].set('state', 'veryHidden')
    parts['xl/workbook.xml'] = book
    sheet = ET.fromstring(parts['xl/worksheets/sheet1.xml'])
    sheet.find(f'.//{xml(S, "col")}[@min="4"]').set('hidden', '1')
    sheet.find(f'.//{xml(S, "row")}[@r="4"]').set('hidden', '1')
    empty_result = sheet.find(f'.//{xml(S, "c")}[@r="C5"]')
    if empty_result.find(xml(S, 'v')) is None:
        sub(empty_result, S, 'v', '')
    fit_print_width(sheet)
    parts['xl/worksheets/sheet1.xml'] = sheet


def picture(size, color='white'):
    image = Image.new('RGB', size, color)
    return image, ImageDraw.Draw(image)


def text(draw, xy, value, size, fill=BLUE, bold=False, anchor=None):
    face = FONT_DIR / ('IBMPlexSansKR-Bold.otf' if bold else 'IBMPlexSansKR-Regular.otf')
    font = ImageFont.truetype(SYMBOL_FONT if 'µ' in value else face, size)
    draw.text(xy, value, font=font, fill=fill, anchor=anchor)


def png(image):
    stream = BytesIO()
    image.save(stream, 'PNG', optimize=True)
    stream.seek(0)
    return stream


def plate(value, descriptor, color=BLUE):
    image, draw = picture((240, 76), '#E7EDF0')
    draw.rounded_rectangle((1, 1, 238, 74), 6, outline='#687C89', width=2)
    text(draw, (12, 7), descriptor, 15, color)
    text(draw, (12, 29), value, 26, color, bold=True)
    return image


def instrument(draw, left, top, right, bottom):
    draw.rounded_rectangle((left, top, right, bottom), 38, fill='#82919B', outline='#5A6D79', width=7)
    draw.rounded_rectangle((left + 35, top + 40, right - 35, bottom - 70), 20, fill='#445964')
    cx, cy = (left + right) // 2, (top + bottom) // 2
    draw.ellipse((cx - 72, cy - 72, cx + 72, cy + 72), '#D6E2E8', '#122B38', width=4)
    draw.line((cx, cy, cx + 30, cy - 36), '#AA4742', width=5)
    draw.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), '#AA4742')
    for x in (left + 20, right - 20):
        for y in (top + 25, bottom - 25):
            draw.ellipse((x - 6, y - 6, x + 6, y + 6), '#DFE6E8', '#657780', width=2)


def award(title, group, number=None, dense=False):
    image, draw = picture((1050, 720), '#FAF6E9')
    for offset, width in [(26, 5), (40, 2)]:
        draw.rectangle((offset, offset, 1049 - offset, 719 - offset), outline='#A28749', width=width)
    if number:
        text(draw, (70, 64), number, 22 if dense else 30)
    text(draw, (525, 235), title, 72, bold=True, anchor='mm')
    text(draw, (525, 360), group, 34, bold=True, anchor='mm')
    text(draw, (525, 444), '설비 운영 개선에 기여하여 이 상을 수여합니다.', 25, anchor='mm')
    text(draw, (525, 570), 'Aster 운영위원회', 24, anchor='mm')
    draw.ellipse((819, 502, 929, 612), outline='#97413C', width=5)
    text(draw, (874, 555), '위원회', 21, '#97413C', bold=True, anchor='mm')
    return image


def pdf_text(pdf, x, y, value, size=11, color=BLUE, bold=False):
    pdf.setFont('Helvetica-Bold' if bold else 'Helvetica', size)
    pdf.setFillColor(HexColor(color))
    pdf.drawString(x, y, value)


def pdf_image(pdf, image, x, y, width, height):
    pdf.drawImage(ImageReader(image), x, y, width, height)


def pdf_base(destination, size=(595, 842)):
    if isinstance(destination, Path):
        destination = str(destination)
    return canvas.Canvas(destination, pagesize=size, invariant=True, pageCompression=1)


def certificates(path):
    source = BytesIO()
    pdf = pdf_base(source)
    pdf_image(pdf, award('품질개선상', '동부 운영팀'), 34, 240, 527, 361)
    pdf_text(pdf, 40, 766, 'AW-26-00017', 9)
    pdf.showPage()
    raster = award('현장혁신상', '교정지원팀', 'AW-26-00071').rotate(-2, expand=True, fillcolor='#F7F3E8')
    pdf_image(pdf, raster.rotate(90, expand=True), 89, 122, 415, 595)
    pdf.showPage()
    pdf_image(pdf, award('협력상', '운영 A조', 'AW-26-00107', dense=True), 32, 449, 531, 364)
    pdf_image(pdf, award('안전개선상', '운영 B조', 'AW-26-00170', dense=True), 32, 61, 531, 364)
    pdf.showPage()
    pdf_image(pdf, award('감사장', '문서지원팀'), 42, 220, 511, 350)
    pdf.showPage()
    pdf.save()
    writer = PdfWriter(clone_from=PdfReader(source))
    writer.pages[1].rotate(90)
    writer.write(path)


def mixed_layers(path):
    pdf = pdf_base(path)
    pdf_text(pdf, 42, 786, 'CALIBRATION REPORT', 18, bold=True)
    body, draw = picture((960, 410), '#F3F4EF')
    text(draw, (35, 30), '압력계 교정 결과', 38, bold=True)
    text(draw, (35, 115), '측정값   0.47 bar', 34)
    text(draw, (35, 180), '검증 코드   MIX-0417', 34)
    body = body.rotate(0.7, fillcolor='#F3F4EF')
    pdf_image(pdf, body, 42, 417, 510, 218)
    hidden = pdf.beginText(60, 551)
    hidden.setFont('Helvetica', 13)
    hidden.setTextRenderMode(3)
    hidden.textLine('Observed   0.74 bar')
    hidden.textLine('Record code   MIX-0471')
    pdf.drawText(hidden)
    pdf_text(pdf, 42, 359, 'Instrument: PG-018', 12)
    pdf.showPage()

    pdf_text(pdf, 42, 786, 'INTERNAL REVIEW COPY', 18, bold=True)
    pdf_text(pdf, 42, 734, 'Reference 004207', 14)
    pdf_text(pdf, 42, 734, 'Reference 004207', 14)
    pdf_text(pdf, 42, 681, 'Line: L3-SOUTH', 13)
    pdf_text(pdf, 42, 625, 'Draft limit: 36.0 C', 13)
    pdf.setFillColor(black)
    pdf.rect(39, 619, 140, 22, fill=1, stroke=0)
    pdf_text(pdf, 42, 565, 'Approved limit: 30.0 C', 13)
    pdf_text(pdf, 555, 52, 'GUTTER-9987', 10)
    pdf.setCropBox((0, 0, 541, 842))
    pdf.showPage()
    pdf.save()


def split_register(path):
    pdf = pdf_base(path)
    for number, rows in ((1, [('V-007', '13.08', 'PASS'), ('V-009', '13.80', 'RECHECK'), ('V-010', '', 'continued')]),
                         (2, [('', '0.08', 'PASS'), ('V-011', '0.80', 'HOLD'), ('V-012', '<0.10', 'PASS')])):
        pdf_text(pdf, 43, 792, 'Filter inspection record', 20, bold=True)
        pdf_text(pdf, 43, 764, 'REG-026 / Case file 004018 / ' + str(number), 10)
        pdf.setFillColor(HexColor(PALE))
        pdf.rect(43, 703, 331, 32, fill=1, stroke=0)
        for x, label in zip((51, 173, 284), ('Asset', 'Result (mS/cm)', 'Disposition')):
            pdf_text(pdf, x, 716, label, 11, bold=True)
        for y, row in zip((673, 631, 589), rows):
            for x, value in zip((51, 173, 284), row):
                pdf_text(pdf, x, y, value)
            pdf.setStrokeColor(HexColor(PALE))
            pdf.line(43, y - 13, 374, y - 13)
        pdf_text(pdf, 416, 717, 'Margin note', 11, bold=True)
        pdf_text(pdf, 416, 673, 'Reading order example', 9)
        pdf_text(pdf, 416, 631, 'Calibration ref 0.80', 9)
        pdf_text(pdf, 416, 589, 'Copy for review', 9)
        pdf_text(pdf, 48, 42, f'Sheet {number} / 2', 9)
        pdf.showPage()
    pdf.save()


def inspection_form(path):
    pdf = pdf_base(path)
    pdf_text(pdf, 43, 785, 'Contractor handover form', 19, bold=True)
    pdf_text(pdf, 43, 745, 'Equipment serial', 12)
    pdf.acroForm.textfield(name='serial', value='000-8Q17', x=310, y=735, width=140, height=22)
    for label, name, checked, x, y in (('Approved', 'approved', False, 310, 682), ('Hold', 'hold', True, 400, 682),
                                        ('Cisco', 'cisco', True, 310, 638), ('Other', 'other', False, 400, 638)):
        pdf.acroForm.checkbox(name=name, checked=checked, x=x, y=y, size=13, buttonStyle='check')
        pdf_text(pdf, x + 18, y + 2, label, 10)
    pdf_text(pdf, 43, 686, 'Release status', 12)
    pdf_text(pdf, 43, 641, 'Equipment vendor', 12)
    pdf_image(pdf, plate('HLD-81', 'QA stamp'), 310, 562, 102, 32)
    pdf.showPage()
    pdf.save()


def thumbnail_report(path):
    pdf = pdf_base(path)
    pdf_text(pdf, 45, 784, 'Replacement instrument photo sheet', 18, bold=True)
    image, draw = picture((1300, 750), '#CFD9DF')
    instrument(draw, 400, 126, 1020, 650)
    sticker = plate('EQ-0O81', '현장 자산 번호').resize((126, 40), Image.Resampling.LANCZOS)
    image.paste(sticker, (853, 567))
    patch = plate('COPY-771', '사진 인쇄용').resize((126, 40), Image.Resampling.LANCZOS)
    image.paste(patch, (84, 678))
    pdf_image(pdf, image, 45, 413, 505, 291)
    pdf_text(pdf, 45, 385, 'Fig. 1. Instrument after relocation', 10)
    pdf_text(pdf, 45, 321, 'Fig. 2. Calibration label detail', 10)
    small = plate('CAL-26-081', '0.25 MPa').resize((120, 38), Image.Resampling.LANCZOS)
    pdf_image(pdf, small, 50, 283, 58, 19)
    pdf_image(pdf, patch, 270, 283, 58, 19)
    pdf_text(pdf, 45, 78, 'Survey ticket PH-888', 11)
    pdf.showPage()
    pdf.save()


WORD_NS = f'xmlns:wp="{WP}" xmlns:w="{W}" xmlns:v="{V}" xmlns:o="{O}"'


def floating_picture(document, image, x, y, width, height):
    inline = document.add_paragraph().add_run().add_picture(png(image), Inches(width), Inches(height))._inline
    anchor = parse_xml(f'<wp:anchor {WORD_NS} distT="0" distB="0" distL="0" distR="0" simplePos="0" '
                       'relativeHeight="0" behindDoc="1" locked="0" layoutInCell="1" allowOverlap="1">'
                       '<wp:simplePos x="0" y="0"/>'
                       f'<wp:positionH relativeFrom="page"><wp:posOffset>{int(Inches(x))}</wp:posOffset></wp:positionH>'
                       f'<wp:positionV relativeFrom="page"><wp:posOffset>{int(Inches(y))}</wp:posOffset></wp:positionV>'
                       '</wp:anchor>')
    for child in list(inline):
        if child.tag == xml(WP, 'docPr'):
            anchor.append(OxmlElement('wp:wrapNone'))
        anchor.append(child)
    inline.getparent().replace(inline, anchor)


def word_textbox(document, value, x, y, *, shaded):
    appearance = 'fillcolor="#E8EEF2" strokecolor="#576B78"' if shaded else 'filled="f" stroked="f"'
    pict = parse_xml(f'<w:pict {WORD_NS}><v:shape id="FieldTextBox" coordsize="21600,21600" '
                     'path="m,l21600,0,21600,21600,0,21600xe" '
                     f'style="position:absolute;margin-left:{x}pt;margin-top:{y}pt;width:184pt;height:34pt;'
                     'z-index:3;mso-position-horizontal-relative:page;mso-position-vertical-relative:page" '
                     f'{appearance}><v:textbox inset="5pt,3pt,5pt,2pt">'
                     '<w:txbxContent><w:p><w:r><w:rPr><w:sz w:val="21"/></w:rPr><w:t/></w:r></w:p>'
                     '</w:txbxContent></v:textbox><w10:wrap xmlns:w10="urn:schemas-microsoft-com:office:word" '
                     'type="none"/></v:shape></w:pict>')
    pict.find(f'.//{xml(W, "t")}').text = value
    document.add_paragraph().add_run()._r.append(pict)


def styled_document():
    doc = Document()
    for style in doc.styles:
        if style.type not in (WD_STYLE_TYPE.PARAGRAPH, WD_STYLE_TYPE.CHARACTER):
            continue
        style.font.name = FONT_NAME
        fonts = style.element.get_or_add_rPr().rFonts
        for key in ('asciiTheme', 'hAnsiTheme', 'eastAsiaTheme', 'cstheme'):
            fonts.attrib.pop(xml(W, key), None)
        fonts.set(xml(W, 'eastAsia'), FONT_NAME)
    return doc


def word_scan(path, *, shaded=True):
    doc = styled_document()
    section = doc.sections[0]
    section.top_margin = Inches(1.07)
    section.left_margin = Inches(1.05)
    section.footer.paragraphs[0].text = 'Aster Operations / Archive WO-126'
    page, draw = picture((1080, 1410), '#F8F8F1')
    draw.rectangle((24, 24, 1055, 1385), outline='#9DA7AA', width=3)
    draw.rounded_rectangle((52, 68, 1028, 220), 5, fill='#E7ECEE')
    text(draw, (90, 86), '현장 인수 기록', 51, bold=True)
    text(draw, (93, 165), '보관용 서식   /   2026년 4분기', 25)
    text(draw, (92, 372), '원본 스캔 메모: TEMP-17은 예비 장비에 해당', 28)
    text(draw, (92, 447), '설치 위치: 서측 계측실', 32, bold=True)
    instrument(draw, 200, 605, 881, 1115)
    page.paste(plate('AS-8821', '현장 장비 번호').resize((182, 58)), (639, 1024))
    text(draw, (87, 1242), '현장 서명 확인 / 인수 스캔', 24)
    floating_picture(doc, page, .55, .53, 7.4, 9.66)
    line = doc.add_paragraph()
    line.paragraph_format.space_before = Pt(54)
    run = line.add_run('Final acceptance: LIVE-428')
    run.bold = True
    run.font.size = Pt(15)
    word_textbox(doc, 'Approval ref. AP-026-981', 338, 196, shaded=shaded)
    doc.save(path)


def word_revision(path):
    doc = styled_document()
    section = doc.sections[0]
    section.header.paragraphs[0].text = 'ASTER / Calibration operations / REV-14'
    section.footer.paragraphs[0].text = 'Controlled copy CAL-WO-119'
    doc.add_heading('교정 절차 변경 검토', 0)
    paragraph = doc.add_paragraph('승인 후 기준: ')
    for operation, value, ident in (('del', '15.0 bar', 61), ('ins', '10.5 bar', 62)):
        revision = OxmlElement('w:' + operation)
        revision.set(xml(W, 'id'), str(ident))
        revision.set(xml(W, 'author'), 'Aster reviewers')
        run = OxmlElement('w:r')
        value_element = OxmlElement('w:delText' if operation == 'del' else 'w:t')
        value_element.text = value
        run.append(value_element)
        revision.append(run)
        paragraph._p.append(revision)
    doc.add_paragraph('적용 기준서는 개정 14입니다.')
    table = doc.add_table(rows=2, cols=2)
    table.style = 'Table Grid'
    table.cell(0, 0).text, table.cell(0, 1).text = '대상', '교체 조건'
    table.cell(1, 0).text = '밸브 RV-312'
    nested = table.cell(1, 1).add_table(rows=2, cols=2)
    nested.style = 'Table Grid'
    nested.cell(0, 0).text, nested.cell(0, 1).text = '포트 A', '15 µm'
    nested.cell(1, 0).text, nested.cell(1, 1).text = '포트 B', '5 µm'
    doc.add_page_break()
    doc.add_heading('변경 승인 증빙', 1)
    doc.add_paragraph('사진 1. 변경 승인 도장')
    doc.add_picture(png(plate('REV-14-Z', '승인 도장')), width=Inches(1.05))
    doc.save(path)


def make_images(out):
    base, draw = picture((1500, 950), '#B9C9D1')
    instrument(draw, 365, 143, 1255, 805)
    base.save(out / '12_글자없는_계기사진.png')

    tiny = base.copy()
    tiny.paste(plate('LOT-0O81I', '현장 식별 라벨').resize((135, 43), Image.Resampling.LANCZOS), (1076, 716))
    tiny.save(out / '13_작은명판_설비식별.jpg', quality=79)

    decoration = base.copy()
    decoration.paste(plate('COPY-771', '편집용 시안').resize((135, 43), Image.Resampling.LANCZOS), (1076, 716))
    decoration.save(out / '14_작은워터마크_장식문구.jpg', quality=79)

    screenshot, draw = picture((1540, 880), '#DAE3E8')
    draw.rectangle((0, 0, 1540, 68), '#1E2E3B')
    text(draw, (45, 14), '작업 메신저    저장함    일반 알림    잘 읽기', 26, '#F0F3F5')
    text(draw, (1140, 23), '17:48   82%   WIFI', 20, '#F0F3F5')
    draw.rounded_rectangle((98, 119, 1432, 812), 18, fill='white')
    text(draw, (136, 151), '교정 인수 공지', 46, bold=True)
    text(draw, (138, 240), '오전 교체 완료. 반출 대상은 첨부 메시지 참고.', 35)
    inset, inset_draw = picture((900, 345), '#EEF2F0')
    text(inset_draw, (22, 22), '인수팀 공유 / 09:18', 28)
    text(inset_draw, (22, 114), '작업번호   MSG-4028', 49, bold=True)
    text(inset_draw, (22, 210), '격리 보관   −20 ± 2 °C', 40)
    screenshot.paste(inset.resize((458, 176), Image.Resampling.LANCZOS), (752, 480))
    text(draw, (138, 742), 'Reply   Save as   Export   SCREENSHOT DEMO', 23, '#6E7B85')
    screenshot.save(out / '15_메신저속_첨부캡처.png')

    blur = base.copy()
    obscured = plate('BL-01Z7', '기기 번호').resize((103, 33), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(3.8))
    blur.paste(obscured, (1076, 716))
    blur.save(out / '16_판독불가_번진라벨.jpg', quality=46)

    orientation = plate('EQ-00193', '4번 창고 / 85 µm').resize((720, 228), Image.Resampling.BICUBIC)
    exif = Image.Exif()
    exif[274] = 6
    orientation.rotate(90, expand=True).save(out / '17_EXIF회전_명판.jpg', exif=exif, quality=90)

    first, draw = picture((1050, 740), '#F5F4ED')
    text(draw, (72, 76), '운송 온도 기록지', 46, bold=True)
    text(draw, (72, 188), '1쪽   TC-00871   실측 2.8 °C', 33)
    last, draw = picture((1050, 740), '#F5F4ED')
    text(draw, (72, 76), '운송 온도 기록지', 46, bold=True)
    text(draw, (72, 188), '3쪽   TC-00817   실측 8.2 °C', 33)
    blank = Image.new('RGB', first.size, '#F5F4ED')
    first.save(out / '18_운송기록_다중프레임.tiff', compression='tiff_lzw', save_all=True,
               append_images=[blank, last.rotate(180)])


def slide_deck(path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    overlay = slide.shapes.add_textbox(Inches(1.2), Inches(2.05), Inches(6), Inches(.5))
    overlay.text = '잠정 수량: 120개 (이전 캡처)'
    overlay.text_frame.paragraphs[0].runs[0].font.size = Pt(24)
    pane, draw = picture((990, 580), '#E6EEF2')
    text(draw, (55, 48), '현장 재고 검토', 54, bold=True)
    text(draw, (55, 170), '현재 가용 수량   102개', 42, bold=True)
    text(draw, (55, 264), '보류 수량   18개', 38)
    text(draw, (55, 368), '확정 시각   2026-11-24 17:20', 33)
    slide.shapes.add_picture(png(pane), Inches(.9), Inches(1.35), width=Inches(8))
    title = slide.shapes.add_textbox(Inches(.88), Inches(.55), Inches(8.5), Inches(.65))
    title.text = '분기 재고 현황 / INV-R14'
    title.text_frame.paragraphs[0].runs[0].font.size = Pt(25)
    title.text_frame.paragraphs[0].runs[0].font.color.rgb = RGBColor.from_string('233B50')
    title.text_frame.paragraphs[0].runs[0].font.name = FONT_NAME
    properties = title.text_frame.paragraphs[0].runs[0]._r.get_or_add_rPr()
    sub(properties, 'http://schemas.openxmlformats.org/drawingml/2006/main', 'ea', typeface=FONT_NAME)
    slide.notes_slide.notes_text_frame.text = '발표자 메모: 다음 회의에서만 사용 / NOTES-602'
    deck.save(path)


def make_inputs(base, out, soffice):
    out.mkdir(parents=True, exist_ok=True)
    form = '01_협력사실사_다중체크.xlsx'
    ledger = '02_교정대장_숨김과표시값.xlsx'
    scale = '03_설비기록_1001시트.xlsx'
    rewrite_package(base / form, out / form, add_form_controls)
    rewrite_package(base / ledger, out / ledger, add_hidden_content)
    shutil.copyfile(base / scale, out / scale)
    certificates(out / '04_상장묶음_번호만_텍스트.pdf')
    mixed_layers(out / '05_교정성적서_불일치_글자층.pdf')
    split_register(out / '06_점검대장_쪽경계_표.pdf')
    inspection_form(out / '07_인수양식_입력값과체크.pdf')
    thumbnail_report(out / '08_사진대지_작은라벨과장식.pdf')
    source = out / '09_인수기록_스캔겹침.docx'
    word_scan(source)
    with TemporaryDirectory() as temporary:
        folder = Path(temporary)
        profile = folder / 'profile'
        legacy_source = folder / '10_인수기록_스캔겹침_구형워드.docx'
        word_scan(legacy_source, shaded=False)
        subprocess.run([soffice, f'-env:UserInstallation={profile.as_uri()}', '--headless', '--convert-to',
                        'doc:MS Word 97', '--outdir', temporary, str(legacy_source)], check=True)
        legacy_name = legacy_source.with_suffix('.doc').name
        shutil.copyfile(folder / legacy_name, out / legacy_name)
    word_revision(out / '11_교정절차_변경추적과중첩표.docx')
    make_images(out)
    slide_deck(out / '19_재고현황_오래된레이어.pptx')
    build_emails(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workbooks', required=True, type=Path, help='directory produced by edge_workbooks.mjs')
    parser.add_argument('--output', type=Path, default=DEFAULT_OUT)
    parser.add_argument('--soffice', default='soffice')
    args = parser.parse_args()
    make_inputs(args.workbooks.resolve(), args.output.resolve() / 'inputs', args.soffice)


if __name__ == '__main__':
    main()
