"""시트마다 다른 문서처럼 쓴 합성 통합문서: 이력서 양식, 글상자·체크박스로 쓴 확인서, 질문·답 목록, 열이 많은 표, 도식 그림."""
from __future__ import annotations

import io
import re
import zipfile

R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
MAIN = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"


def _picture(lines: list[str], width: int, height: int, boxes: bool = False) -> io.BytesIO:
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (width, height), "white")
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(size=22)
    for number, line in enumerate(lines):
        if boxes:
            left = 20 + number * (width - 40) // len(lines)
            right = left + (width - 40) // len(lines) - 40
            draw.rectangle((left, 60, right, 130), outline="black", width=2)
            draw.text((left + 12, 82), line, fill="black", font=font)
            if number + 1 < len(lines):
                draw.line((right, 95, right + 40, 95), fill="black", width=3)
        else:
            draw.text((8, 6 + 26 * number), line, fill="navy", font=font)
    out = io.BytesIO()
    image.save(out, "PNG")
    out.seek(0)
    return out


def _marker(tag: str, column: int, row: int, dx: int = 0, dy: int = 0) -> str:
    return (f"<xdr:{tag}><xdr:col>{column}</xdr:col><xdr:colOff>{dx * 9525}</xdr:colOff><xdr:row>{row}</xdr:row>"
            f"<xdr:rowOff>{dy * 9525}</xdr:rowOff></xdr:{tag}>")


def _text_box(number: int, text: str, area: tuple[int, int, int, int]) -> str:
    left, top, right, bottom = area
    paragraphs = "".join(f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>" for line in text.split("\n"))
    return (f'<xdr:twoCellAnchor>{_marker("from", left, top, 6, 2)}{_marker("to", right, bottom, 40, 16)}'
            f'<xdr:sp macro="" textlink=""><xdr:nvSpPr><xdr:cNvPr id="{number}" name="TextBox {number}"/><xdr:cNvSpPr txBox="1"/></xdr:nvSpPr>'
            '<xdr:spPr><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:ln w="9525"><a:solidFill><a:srgbClr val="000000"/></a:solidFill></a:ln></xdr:spPr>'
            f"<xdr:txBody><a:bodyPr/>{paragraphs}</xdr:txBody></xdr:sp><xdr:clientData/></xdr:twoCellAnchor>")


def _overlay(data: bytes, sheets: dict[int, tuple[list, list]]) -> bytes:
    """시트 번호(1부터) → (글상자, 체크박스)를 셀 위에 얹는다. 글상자: (글, 자리), 체크박스: (이름표, 켜짐, (열, px, 행, px, 끝 열, px, 끝 행, px))."""
    source = zipfile.ZipFile(io.BytesIO(data))
    files = {name: source.read(name) for name in source.namelist()}
    types = files["[Content_Types].xml"].decode()
    if 'Extension="vml"' not in types:
        types = types.replace("</Types>", '<Default Extension="vml" ContentType="application/vnd.openxmlformats-officedocument.vmlDrawing"/></Types>')
    for sheet, (boxes, checks) in sheets.items():
        path, rels_path = f"xl/worksheets/sheet{sheet}.xml", f"xl/worksheets/_rels/sheet{sheet}.xml.rels"
        body = files[path].decode()
        rels = files.get(rels_path, b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>').decode()
        if "xmlns:r=" not in body[:400]:
            body = body.replace("<worksheet ", f'<worksheet xmlns:r="{R}" ', 1)
        added = []
        found = re.search(r'Target="[^"]*?(drawing\d+\.xml)"', rels)
        if boxes and found:
            name = f"xl/drawings/{found.group(1)}"
            files[name] = files[name].decode().replace("</wsDr>", "</xdr:wsDr>").replace("<wsDr ", f'<xdr:wsDr xmlns:xdr="{XDR}" xmlns:a="{A}" ').encode() \
                if b"<wsDr" in files[name] else files[name]
            shapes = "".join(_text_box(50 + n, *box) for n, box in enumerate(boxes))
            files[name] = files[name].decode().replace("</xdr:wsDr>", shapes + "</xdr:wsDr>").encode()
        elif boxes:
            name = f"drawing9{sheet}.xml"
            files[f"xl/drawings/{name}"] = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><xdr:wsDr xmlns:xdr="{XDR}" xmlns:a="{A}">'
                                            + "".join(_text_box(50 + n, *box) for n, box in enumerate(boxes)) + "</xdr:wsDr>").encode()
            types = types.replace("</Types>", f'<Override PartName="/xl/drawings/{name}" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/></Types>')
            added.append(f'<Relationship Id="rIdDraw" Type="{R}/drawing" Target="../drawings/{name}"/>')
            body = body.replace("</worksheet>", '<drawing r:id="rIdDraw"/></worksheet>')
        if checks:
            shapes, controls = [], []
            for n, (label, on, anchor) in enumerate(checks, 1):
                shape = 1024 * sheet + n
                state = "<x:Checked>1</x:Checked>" if on else ""
                shapes.append(f'<v:shape id="_x0000_s{shape}" type="#_x0000_t201" style="position:absolute" filled="f" stroked="f"><v:textbox>'
                              f'<div style="text-align:left"><font face="Calibri" size="220">{label}</font></div></v:textbox><x:ClientData ObjectType="Checkbox">'
                              f'<x:Anchor>{", ".join(map(str, anchor))}</x:Anchor>{state}</x:ClientData></v:shape>')
                files[f"xl/ctrlProps/ctrlProp{sheet}{n}.xml"] = f'<formControlPr xmlns="{MAIN}" objectType="CheckBox"{" checked=" + chr(34) + "Checked" + chr(34) if on else ""}/>'.encode()
                added.append(f'<Relationship Id="rIdC{n}" Type="{R}/ctrlProp" Target="../ctrlProps/ctrlProp{sheet}{n}.xml"/>')
                controls.append(f'<control shapeId="{shape}" r:id="rIdC{n}" name="Check {n}"/>')
            files[f"xl/drawings/vmlDrawing9{sheet}.vml"] = ('<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" '
                                                             'xmlns:x="urn:schemas-microsoft-com:office:excel">' + "".join(shapes) + "</xml>").encode()
            added.append(f'<Relationship Id="rIdV" Type="{R}/vmlDrawing" Target="../drawings/vmlDrawing9{sheet}.vml"/>')
            body = body.replace("</worksheet>", '<legacyDrawing r:id="rIdV"/><controls>' + "".join(controls) + "</controls></worksheet>")
        files[path], files[rels_path] = body.encode(), rels.replace("</Relationships>", "".join(added) + "</Relationships>").encode()
    files["[Content_Types].xml"] = types.encode()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for name, content in files.items():
            target.writestr(name, content)
    return out.getvalue()


WIDE_COLUMNS = 28
QUESTIONS = [("작업 전 배관 압력을 확인하였습니까?", "확인함. 1.2 bar"), ("세척 후 잔류 수분 기준은 얼마입니까?", "0.5 % 이하"), ("필터 교체 주기는 어떻게 됩니까?", None),
             ("이상 발생 시 보고 대상은 누구입니까?", "품질 책임자와 설비 담당자"), ("비상 연락망을 게시하였습니까?", None)]


def workbook() -> bytes:
    from openpyxl import Workbook
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont
    from openpyxl.drawing.image import Image
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    book = Workbook()
    thin = Side(style="thin")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)

    form = book.active
    form.title = "이력서"
    form.sheet_view.showGridLines = False
    for column in "ABCDEFGHIJKL":
        form.column_dimensions[column].width = 7
    logo = Image(_picture(["FABRIKAM BIO"], 190, 40))
    form.add_image(logo, "J1")

    def put(area: str, value, *, bold: bool = False, strike: bool = False, fill: str | None = None, diagonal: bool = False) -> None:
        first = area.split(":")[0]
        for row in form[area] if ":" in area else ((form[area],),):
            for cell in row:
                cell.border = Border(left=thin, right=thin, top=thin, bottom=thin, diagonal=thin, diagonalDown=True) if diagonal else box
                if fill:
                    cell.fill = PatternFill("solid", fgColor=fill)
        if ":" in area:
            form.merge_cells(area)
        form[first] = value
        form[first].font = Font(bold=bold, strike=strike)
        form[first].alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    form.merge_cells("A3:L4")
    form["A3"] = "기술 인력 이력서"
    form["A3"].font = Font(bold=True, size=18)
    form["A3"].alignment = Alignment(horizontal="center", vertical="center")
    grey = "E7E6E6"
    put("A6:B9", "사진"), put("C6:D6", "성명", bold=True, fill=grey), put("E6:H6", "김민수"), put("I6:J6", "생년월일", bold=True, fill=grey), put("K6:L6", "1988-03-02")
    put("C7:D7", "소속", bold=True, fill=grey), put("E7:H7", CellRichText(TextBlock(InlineFont(strike=True), "품질관리 1팀"), " 설비관리 2팀"))
    put("I7:J7", "직급", bold=True, fill=grey), put("K7:L7", "책임")
    put("C8:D8", "연락처", bold=True, fill=grey), put("E8:H8", "내선 1204"), put("I8:J8", "병역", bold=True, fill=grey), put("K8:L8", None, diagonal=True)
    put("C9:D9", "주소", bold=True, fill=grey), put("E9:L9", "인천광역시 연수구 송도동 12-3")
    put("A11:B11", "기간", bold=True, fill=grey), put("C11:G11", "근무처", bold=True, fill=grey), put("H11:J11", "담당 업무", bold=True, fill=grey), put("K11:L11", "비고", bold=True, fill=grey)
    career = [("2014~2017", "가온정밀", "설비 점검", None), ("2017~2020", "나래바이오", "세척 밸리데이션", "계약직"), ("2020~현재", "파브리캄", "공정 설비", None)]
    for number, (period, place, work, note) in enumerate(career, start=12):
        put(f"A{number}:B{number}", period, strike=number == 13), put(f"C{number}:G{number}", place, strike=number == 13)
        put(f"H{number}:J{number}", work, strike=number == 13), put(f"K{number}:L{number}", note, diagonal=note is None)
    form.merge_cells("A16:L16")
    form["A16"] = "위 기재 사항은 사실과 다름이 없습니다."

    paper = book.create_sheet("인수확인서")
    paper.sheet_view.showGridLines = False
    paper.merge_cells("B2:H2")
    paper["B2"] = "설비 인수 확인서"
    paper.merge_cells("B4:H5")
    paper["B4"] = "아래 설비를 확인하고 인수하였음을 기록합니다. 이상이 있는 항목은 사유를 함께 적습니다."
    paper["B4"].alignment = Alignment(wrap_text=True)
    paper["B7"], paper["B9"], paper["B11"] = "1. 외관 상태", "2. 부속품", "3. 특이 사항"
    paper["B15"], paper["F15"] = "인수자: 이서연 (서명)", "2026년 12월 3일"

    talk = book.create_sheet("QnA")
    talk.column_dimensions["A"].width, talk.column_dimensions["B"].width = 44, 60
    talk.append(["질문", "답변"])
    for question, answer in QUESTIONS:
        talk.append([question, answer])
    for row in range(2, 7):
        talk.row_dimensions[row].height = 34

    wide = book.create_sheet("설비데이터")
    groups = [("설비", 4), ("압력(bar)", 6), ("온도(°C)", 6), ("유량(L/min)", 6), ("판정", 6)]
    column = 1
    for name, span in groups:
        wide.cell(1, column, name)
        wide.merge_cells(start_row=1, start_column=column, end_row=1, end_column=column + span - 1)
        column += span
    names = ["번호", "설비명", "구역", "담당"] + [f"{n}회" for _ in range(3) for n in range(1, 7)] + ["외관", "누수", "소음", "진동", "청결", "종합"]
    for column, name in enumerate(names, 1):
        wide.cell(2, column, name)
    for row in range(3, 33):
        wide.cell(row, 1, f"EQ-{row - 2:03d}"), wide.cell(row, 2, ["세척기", "멸균기", "펌프"][row % 3]), wide.cell(row, 3, f"{row % 4 + 1}구역"), wide.cell(row, 4, ["김민수", "이서연"][row % 2])
        for column in range(5, 23):
            if (row * column) % 11:
                wide.cell(row, column, round(1 + (row * column % 97) / 10, 1)).number_format = "0.0"
        for column in range(23, 29):
            wide.cell(row, column, "부적합" if (row + column) % 13 == 0 else "적합")

    chart = book.create_sheet("구성도")
    chart["A1"] = "정제수 공급 계통"
    chart.add_image(Image(_picture(["TANK", "PUMP", "FILTER", "LINE"], 760, 190, boxes=True)), "B3")

    out = io.BytesIO()
    book.save(out)
    checks = lambda row, column: [("적합", True, (column, 4, row, 2, column, 60, row, 20)), ("부적합", False, (column, 70, row, 2, column + 1, 60, row, 20))]  # noqa: E731
    return _overlay(out.getvalue(), {
        2: ([("전원 케이블 1개, 설명서 1부\n예비 필터 없음", (3, 8, 7, 9)), ("배관 연결부에 긁힘이 있어 사진을 첨부함", (1, 11, 7, 12))], checks(6, 3)),
        3: ([("6개월마다 교체\n차압 0.3 bar 초과 시 즉시 교체", (1, 3, 2, 3))],
            [("예", True, (1, 4, 5, 6, 1, 50, 5, 28)), ("아니오", False, (1, 70, 5, 6, 1, 150, 5, 28))]),
    })


if __name__ == "__main__":
    import sys
    from pathlib import Path
    Path(sys.argv[1]).write_bytes(workbook())
