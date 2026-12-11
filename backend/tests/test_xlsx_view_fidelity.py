"""원본 보기가 Excel 화면대로 그리는 것: 표시 형식, 표·피벗 스타일, 조건부 서식, 차트, 차트 시트. 합성 파일만 쓴다."""
import datetime as dt
import io
import zipfile

import pytest

from app.source_preview import worksheet_preview
from app.xlsx_numfmt import render

openpyxl = pytest.importorskip("openpyxl")
from openpyxl.styles import Color, Font, PatternFill  # noqa: E402
from openpyxl.styles.differential import DifferentialStyle  # noqa: E402

D = dt.datetime(2026, 12, 11)
NS = ('xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
REL = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
       '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{}</Relationships>')


@pytest.mark.parametrize("value, fmt, shown", [
    (-1234.5, "#,##0.0;[Red]-#,##0.0", "-1,234.5"), (0, "[Blue]#,##0;[Red]-#,##0;[Green]0", "0"),
    (45, "[Red][<60]0;[Blue][>=90]0;0", "45"), (2500000, '0.0,,"M"', "2.5M"), (1234567, "000-0000", "123-4567"),
    (1.25, "# ?/?", "1 1/4"), (3.14159, "# ??/??", "3 14/99"), (123456, "0.00E+00", "1.23E+05"), (123456, "##0.0E+0", "123.5E+3"),
    (1.5, "[h]:mm", "36:00"), (D, 'yyyy"년" m"월" d"일"', "2026년 12월 11일"), (D, "[$-412]yyyy-mm-dd aaaa", "2026-12-11 금요일"),
    (D, "yyyy-mm-dd dddd", "2026-12-11 Friday"), (0.75, "h:mm AM/PM", "6:00 PM"), (0.5, "[$-412]AM/PM h:mm", "오후 12:00"),
    (60, "yyyy-mm-dd", "1900-02-29"), (3.14159265358979, "General", "3.141592654"), (123456789012, "General", "1.23457E+11"),
    (0.1 + 0.2, "General", "0.3"), (0.000012345, "General", "0.000012345"), (True, "General", "TRUE"), (999, ";;;", ""),
    ("ABC", '"품번: "@', "품번: ABC"), ("ABC", "0.00", "ABC"), (123, "[DBNum1][$-412]General", "一百二十三"),
    (123, "[DBNum4][$-412]General", "일백이십삼"), (123, "[DBNum2][$-412]General", "壹百貳拾參"), (5, '0"개"', "5개"),
    (1234.5, "#,##0.00_);[Red](#,##0.00)", "1,234.50 "), (1234567, '_-* #,##0_-;-* #,##0_-;_-* "-"_-;_-@_-', " 1,234,567 "),
])
def test_number_formats_render_like_the_excel_screen(value, fmt, shown):
    assert render(value, fmt).text == shown


def test_format_colors_fills_and_kinds_come_with_the_text():
    red = render(-5, "[Blue]#,##0;[Red]-#,##0;[Green]0")
    assert red.color == "#FF0000" and red.number and red.general is None
    money = render(12345, '_-[$₩-412]* #,##0_-;-[$₩-412]* #,##0_-')
    assert money.fill == (" ₩", " ", "12,345 ")  # 통화 기호는 왼쪽, 숫자는 오른쪽, 사이를 채운다
    assert render(3.5, "General").general == 3.5 and render("글", "General").number is False


def _save(book) -> bytes:
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def _patch(data: bytes, edits: dict[str, callable], extra: dict[str, str] | None = None) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for info in source.infolist():
            body = source.read(info)
            if info.filename in edits:
                body = edits[info.filename](body.decode()).encode()
            archive.writestr(info, body)
        for name, text in (extra or {}).items():
            archive.writestr(name, text)
    return out.getvalue()


def test_sheet_shows_excel_text_korean_builtin_dates_hidden_zeros_and_number_kinds(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "값"
    sheet["A1"], sheet["B1"], sheet["C1"], sheet["D1"] = D, -5, 0, "글"
    sheet["A1"].number_format = "mm-dd-yy"  # 기본 서식 14번: 아래에서 31번으로 바꾼다
    sheet["B1"].number_format = "[Blue]0;[Red]-0"
    sheet["E1"] = 1234567
    sheet["E1"].number_format = '_-* #,##0_-;-* #,##0_-'
    sheet["F1"] = D
    sheet["F1"].number_format = "m/d/yy h:mm"  # 기본 서식 22번: 한국어 Excel은 지역 형식(간단한 날짜)으로 보인다
    sheet.sheet_view.showZeros = False
    # 한국어 Excel은 'yyyy"년" m"월" d"일"'을 정의 없이 기본 서식 31번으로 저장한다(openpyxl은 '일반'으로 읽는다)
    data = _patch(_save(book), {"xl/styles.xml": lambda text: text.replace('numFmtId="14"', 'numFmtId="31"')})
    path = tmp_path / "값.xlsx"
    path.write_bytes(data)
    preview = worksheet_preview(path, "값", "A1")
    row = preview["rows"][0]
    assert row[0] == "2026년 12월 11일" and row[1] == "-5" and row[2] == "" and row[3] == "글" and row[5] == "2026-12-11 0:00"
    looks = {(r, c): preview["styles"][index] for r, c, index in preview["cell_styles"]}
    assert looks[(0, 1)]["color"] == "#FF0000"  # 표시 형식의 색이 글꼴 색보다 앞선다
    assert preview["kinds"][0] == "nn  nn"  # 숫자·날짜는 옆 칸으로 넘치지 않는다(0을 감춘 칸과 글 칸은 아님)
    assert preview["fills"] == [[0, 4, " ", " ", "1,234,567 "]]


def test_only_rows_with_a_fixed_height_are_clipped(tmp_path):
    """Excel은 파일을 열 때 customHeight가 없는 행을 내용에 맞춰 다시 잰다(저장된 ht가 있어도). 고정한 행만 넘치는 글을 자른다."""
    book = openpyxl.Workbook()
    sheet = book.active
    for row in (1, 2, 3):
        sheet.cell(row, 1, "글")
    sheet.row_dimensions[1].height = 15
    sheet.row_dimensions[2].height = 15
    data = _patch(_save(book), {"xl/worksheets/sheet1.xml": lambda text: text.replace('<row r="2" ht="15" customHeight="1"', '<row r="2" ht="15"')})
    path = tmp_path / "행.xlsx"
    path.write_bytes(data)
    preview = worksheet_preview(path, sheet.title, "A1")
    assert preview["fixed_rows"] == [0]
    assert preview["line"] == round(15 / 11, 3)  # openpyxl 기본 행 높이 15pt, 글꼴 11pt
    # 시트 기본 높이를 고정(sheetFormatPr customHeight)하면 높이를 적지 않은 행도 잘린다
    fixed = _patch(data, {"xl/worksheets/sheet1.xml": lambda text: text.replace("<sheetFormatPr ", '<sheetFormatPr customHeight="1" ')})
    path.write_bytes(fixed)
    assert worksheet_preview(path, sheet.title, "A1")["fixed_rows"][:3] == [0, 2, 3]


def test_text_spilling_past_the_last_column_is_drawn_whole(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"], sheet["C1"] = "값", "빈 이웃 칸 위로 넘쳐 보이는 긴 설명 글입니다"
    path = tmp_path / "넘침.xlsx"
    book.save(path)
    preview = worksheet_preview(path, sheet.title, "A1")
    room = sum(preview["widths"][2:])
    assert len(preview["columns"]) > 6 and room >= 21 * 11 * 96 / 72  # 한글 21자가 C열부터 들어갈 폭까지 그린다


def _table_book() -> bytes:
    from openpyxl.worksheet.table import Table, TableStyleInfo
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "표"
    sheet.append(["설비", "온도"])
    for index in range(4):
        sheet.append([f"냉동고 {index + 1}", -70 - index])
    table = Table(displayName="점검", ref="A1:B5")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True, showFirstColumn=True)
    sheet.add_table(table)
    sheet["B3"].fill = PatternFill("solid", fgColor="FFFF00")
    return _save(book)


def test_excel_table_style_lies_under_cell_formatting(tmp_path):
    path = tmp_path / "표.xlsx"
    path.write_bytes(_table_book())
    preview = worksheet_preview(path, "표", "A1")
    looks = {(r, c): preview["styles"][index] for r, c, index in preview["cell_styles"]}
    header, stripe, plain, own = looks[(0, 1)], looks[(1, 1)], looks[(2, 1)], looks[(2, 1)]
    assert header["fill"] == "#4F81BD" and header["color"] == "#FFFFFF" and header["bold"]  # 머리글: 강조색 1, 흰 굵은 글
    assert stripe["fill"] == "#DCE6F2" and stripe["border"]["top"] == [1, "solid", "#95B3D7"]  # 첫 줄무늬, 안쪽 가로선
    assert own["fill"] == "#FFFF00"  # 칸에 직접 칠한 색이 표 스타일보다 앞선다
    assert looks[(3, 0)]["bold"] and "fill" not in looks[(4, 0)]  # 첫 열 굵게, 둘째 줄무늬는 칠하지 않는다
    assert preview["buttons"] == [[0, 0], [0, 1]]  # 머리글 칸의 자동 필터 단추
    del plain


PIVOT_CACHE = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><pivotCacheDefinition {NS} r:id="rId1" recordCount="3">'
               '<cacheSource type="worksheet"><worksheetSource ref="A1:B4" sheet="원천"/></cacheSource><cacheFields count="2">'
               '<cacheField name="판정"><sharedItems count="2"><s v="PASS"/><s v="FAIL"/></sharedItems></cacheField>'
               '<cacheField name="값"><sharedItems containsNumber="1"/></cacheField></cacheFields></pivotCacheDefinition>')
PIVOT_TABLE = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><pivotTableDefinition {NS} name="판정별" cacheId="1" dataCaption="값">'
               '<location ref="A3:B6" firstHeaderRow="1" firstDataRow="1" firstDataCol="1"/><pivotFields count="2">'
               '<pivotField axis="axisRow" showAll="0"><items count="3"><item x="1"/><item x="0"/><item t="default"/></items></pivotField>'
               '<pivotField dataField="1" showAll="0"/></pivotFields><rowFields count="1"><field x="0"/></rowFields>'
               '<rowItems count="3"><i><x/></i><i><x v="1"/></i><i t="grand"><x/></i></rowItems><colItems count="1"><i/></colItems>'
               '<dataFields count="1"><dataField name="합계 : 값" fld="1"/></dataFields>'
               '<pivotTableStyleInfo name="PivotStyleLight16" showRowHeaders="1" showColHeaders="1" showRowStripes="0" showColStripes="0" showLastColumn="1"/>'
               '</pivotTableDefinition>')


def test_pivot_table_style_marks_header_and_grand_total(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "피벗"
    for ref, value in {"A3": "행 레이블", "B3": "합계 : 값", "A4": "FAIL", "B4": 5, "A5": "PASS", "B5": 7, "A6": "총합계", "B6": 12}.items():
        sheet[ref] = value
    source = book.create_sheet("원천")
    source.append(["판정", "값"])
    data = _patch(_save(book), {"xl/workbook.xml": lambda text: text.replace("</workbook>", '<pivotCaches><pivotCache xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" cacheId="1" r:id="rIdPc"/></pivotCaches></workbook>'),
                                "xl/_rels/workbook.xml.rels": lambda text: text.replace("</Relationships>", '<Relationship Id="rIdPc" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/pivotCacheDefinition" Target="pivotCache/pivotCacheDefinition1.xml"/></Relationships>')},
                  {"xl/pivotCache/pivotCacheDefinition1.xml": PIVOT_CACHE, "xl/pivotTables/pivotTable1.xml": PIVOT_TABLE,
                   "xl/worksheets/_rels/sheet1.xml.rels": REL.format('<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/pivotTable" Target="../pivotTables/pivotTable1.xml"/>')})
    path = tmp_path / "피벗.xlsx"
    path.write_bytes(data)
    preview = worksheet_preview(path, "피벗", "A3")
    looks = {(r, c): preview["styles"][index] for r, c, index in preview["cell_styles"]}
    assert looks[(2, 0)]["fill"] == "#DCE6F2" and looks[(2, 0)]["bold"]  # 머리글 행: 강조색 1 밝게 80%
    assert looks[(5, 1)]["bold"] and looks[(5, 1)]["border"]["top"] == [1, "solid", "#95B3D7"]  # 총합계 행
    assert not looks.get((3, 1), {}).get("bold")


def test_conditional_formatting_paints_bars_scales_icons_by_priority(tmp_path):
    from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, DataBarRule, FormulaRule, IconSetRule, Rule
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "판정"
    values = [10, 25, 40, 70, 100]
    for index, value in enumerate(values, start=1):
        sheet.cell(index, 1, f"항목 {index}")
        for column in range(2, 7):
            sheet.cell(index, column, value)
    sheet["G1"], sheet["G2"], sheet["G3"] = "A", "B", "A"
    red = DifferentialStyle(font=Font(color="9C0006"), fill=PatternFill(bgColor="FFC7CE"))
    sheet.conditional_formatting.add("B1:B5", Rule(type="cellIs", operator="greaterThan", formula=["50"], dxf=red, stopIfTrue=True))
    sheet.conditional_formatting.add("B1:B5", Rule(type="top10", rank=1, dxf=DifferentialStyle(font=Font(bold=True))))
    sheet.conditional_formatting.add("A1:A5", FormulaRule(formula=["$B1<30"], fill=PatternFill(bgColor="FFEB9C")))
    sheet.conditional_formatting.add("C1:C5", ColorScaleRule(start_type="min", start_color="F8696B", end_type="max", end_color="63BE7B"))
    sheet.conditional_formatting.add("D1:D5", DataBarRule(start_type="min", end_type="max", color="638EC6", showValue=False))
    sheet.conditional_formatting.add("E1:E5", IconSetRule("3Arrows", "percent", [0, 33, 67]))
    sheet.conditional_formatting.add("G1:G3", Rule(type="duplicateValues", dxf=DifferentialStyle(fill=PatternFill(bgColor="C6EFCE"))))
    path = tmp_path / "조건부.xlsx"
    path.write_bytes(_save(book))
    preview = worksheet_preview(path, "판정", "A1")
    looks = {(r, c): preview["styles"][index] for r, c, index in preview["cell_styles"]}
    assert looks[(3, 1)] == {"color": "#9C0006", "fill": "#FFC7CE"} and looks[(4, 1)] == {"color": "#9C0006", "fill": "#FFC7CE"}  # 멈춤: 상위 1개 굵게는 안 탄다
    assert looks[(0, 0)]["fill"] == "#FFEB9C" and looks[(1, 0)]["fill"] == "#FFEB9C" and "fill" not in looks.get((2, 0), {})  # 상대 참조 $B1
    assert looks[(0, 2)]["fill"] == "#F8696B" and looks[(4, 2)]["fill"] == "#63BE7B"
    bars = {(r, c): bar for r, c, bar in preview["bars"]}
    assert bars[(0, 3)]["end"] == 0.1 and bars[(4, 3)]["end"] == 0.9 and bars[(0, 3)]["gradient"]  # Excel 2007 막대: 10%~90%
    assert preview["rows"][0][3] == ""  # 막대만 보이기(값 감춤)
    assert [entry[3] for entry in preview["icons"]] == [0, 0, 1, 1, 2]  # 백분율은 값 범위의 비율: 67% 지점은 70.3
    assert looks[(0, 6)]["fill"] == "#C6EFCE" and "fill" not in looks.get((1, 6), {})


def test_x14_data_bars_draw_negative_values_from_an_axis(tmp_path):
    from openpyxl.formatting.rule import DataBarRule
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "막대"
    for index, value in enumerate([-10, 0, 30], start=1):
        sheet.cell(index, 1, value)
    sheet.conditional_formatting.add("A1:A3", DataBarRule(start_type="min", end_type="max", color="638EC6"))
    ext = ('<extLst><ext uri="{78C0D931-6437-407d-A8EE-F0AAD7539E65}" xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main">'
           '<x14:conditionalFormattings><x14:conditionalFormatting xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main">'
           '<x14:cfRule type="dataBar" id="{00000000-0000-0000-0000-000000000001}"><x14:dataBar minLength="0" maxLength="100" gradient="0" border="1">'
           '<x14:cfvo type="autoMin"/><x14:cfvo type="autoMax"/><x14:borderColor rgb="FF638EC6"/><x14:negativeFillColor rgb="FFFF0000"/>'
           '<x14:axisColor rgb="FF000000"/></x14:dataBar></x14:cfRule><xm:sqref>A1:A3</xm:sqref></x14:conditionalFormatting>'
           '</x14:conditionalFormattings></ext></extLst>')
    link = ('<extLst><ext uri="{B025F937-C7B1-47D3-B67F-A62EFF666E3E}" xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main">'
            '<x14:id>{00000000-0000-0000-0000-000000000001}</x14:id></ext></extLst></cfRule>')
    data = _patch(_save(book), {"xl/worksheets/sheet1.xml": lambda text: text.replace("</dataBar></cfRule>", "</dataBar>" + link, 1)
                                .replace("</worksheet>", ext + "</worksheet>")})
    path = tmp_path / "막대.xlsx"
    path.write_bytes(data)
    bars = {r: bar for r, _, bar in worksheet_preview(path, "막대", "A1")["bars"]}
    assert bars[0]["axis"] == 0.25 and bars[0]["start"] == 0.0 and bars[0]["end"] == 0.25 and bars[0]["color"] == "#FF0000"
    assert bars[2]["start"] == 0.25 and bars[2]["end"] == 1.0 and bars[2]["gradient"] is False and bars[2]["border"] == "#638EC6"


def test_charts_are_drawn_from_saved_values_or_the_cells_they_point_to(tmp_path):
    from openpyxl.chart import BarChart, PieChart, Reference
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "차트"
    for row in (["월", "실측"], ["1월", 12], ["2월", 15]):
        sheet.append(row)
    bar = BarChart()
    bar.title = "월별"
    bar.add_data(Reference(sheet, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    bar.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=3))
    sheet.add_chart(bar, "D2")
    pie = PieChart()
    pie.add_data(Reference(sheet, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    whole = book.create_chartsheet("차트 시트")
    whole.add_chart(pie)
    path = tmp_path / "차트.xlsx"
    path.write_bytes(_save(book))
    preview = worksheet_preview(path, "차트", "A1")
    chart = preview["drawings"][0]["chart"]
    series = chart["groups"][0]["series"][0]
    assert chart["groups"][0]["type"] == "bar" and chart["title"]["text"] == "월별"
    assert series["name"] == "실측" and series["values"] == [12.0, 15.0] and series["categories"] == ["1월", "2월"]  # 캐시가 없어 칸에서 읽음
    assert series["auto"] == "#4F81BD" and chart["accents"][1] == "#C0504D"
    assert preview["sheets"] == ["차트", "차트 시트"] and preview["chart_sheets"] == ["차트 시트"]
    sheet_chart = worksheet_preview(path, "차트 시트", "A1")
    assert sheet_chart["chartsheet"]["chart"]["groups"][0]["type"] == "pie" and sheet_chart["chartsheet"]["width"] == 864.0


def test_formula_evaluator_follows_excel_rules():
    from app.xlsx_formula import BLANK, Context, compile_formula, evaluate
    cells = {("S", 2, 2): 25.0, ("S", 3, 2): 70.0, ("S", 2, 3): "FAIL"}
    ctx = Context("S", (2, 1), (3, 1), lambda sheet, r, c: cells.get((sheet, r, c), BLANK), lambda sheet: (11, 8), 46367.0)
    run = lambda formula: evaluate(compile_formula(formula), ctx)  # noqa: E731
    assert run("$B2<30") is False  # 상대 행: 규칙 첫 칸(2행)에서 지금 칸(3행)으로 옮겨 B3(70)
    assert run("-2^2") == 4.0 and run('"a"&1.5') == "a1.5" and run("COUNTIF($B$2:$B$11,\">20\")") == 2.0
    assert run('NOT(ISERROR(SEARCH("fail",$C$2)))') is True and run('IFERROR(1/0,"x")') == "x" and run("ISBLANK(D9)") is True
    assert run('$B$2>"a"') is False  # 숫자 < 글
    assert compile_formula("Table1[Col]") is None  # 구조적 참조는 계산하지 않는다(그 규칙은 칠하지 않음)
