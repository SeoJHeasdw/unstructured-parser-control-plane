"""바탕과 같은 색으로 숨긴 Office 글자. 합성 파일만 쓴다."""
import io

import pytest

from app.unseen_office import unseen_copy
from tests.test_parse_policy import _parse, client  # noqa: F401 — client는 픽스처

docx = pytest.importorskip("docx")
openpyxl = pytest.importorskip("openpyxl")
pptx = pytest.importorskip("pptx")


def _saved(document) -> bytes:
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _found(tmp_path, data: bytes, extension: str) -> list[str]:
    source = tmp_path / f"a.{extension}"
    source.write_bytes(data)
    return [item["text"] for item in unseen_copy(source, tmp_path / f"b.{extension}", extension)]


def _shade(props, fill: str):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    node = OxmlElement("w:shd")
    for key, value in (("val", "clear"), ("color", "auto"), ("fill", fill)):
        node.set(qn(f"w:{key}"), value)
    props.append(node)


def _letter():
    from docx.enum.style import WD_STYLE_TYPE
    from docx.shared import RGBColor
    white, black = RGBColor(255, 255, 255), RGBColor(0, 0, 0)
    document = docx.Document()
    line = document.add_paragraph("승인 기준 30.0 ")
    line.add_run("이전 기준 36.5").font.color.rgb = white
    hidden = document.styles.add_style("Secret", WD_STYLE_TYPE.CHARACTER)
    hidden.font.color.rgb = white
    document.add_paragraph("").add_run("스타일로 숨긴 71.5", style="Secret")
    bar = document.add_paragraph("")
    bar.add_run("띠 위의 제목 64.5").font.color.rgb = white
    _shade(bar._p.get_or_add_pPr(), "1F3864")
    covered = document.add_paragraph("").add_run("검게 칠한 93.5")
    covered.font.color.rgb = black
    _shade(covered._r.get_or_add_rPr(), "000000")
    table = document.add_table(2, 2)
    for number, (text, fill) in enumerate((("머리글 11.5", "1F3864"), ("빈 척한 칸 12.5", None))):
        table.cell(0, number).paragraphs[0].add_run(text).font.color.rgb = white
        if fill:
            _shade(table.cell(0, number)._tc.get_or_add_tcPr(), fill)
    table.cell(1, 0).text, table.cell(1, 1).text = "값", "13.5"
    painted = document.add_table(1, 1, style="Medium Shading 1 Accent 1")
    painted.cell(0, 0).paragraphs[0].add_run("스타일이 칠한 머리글 14.5").font.color.rgb = white
    return document


def _book():
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Font, PatternFill
    from openpyxl.worksheet.table import Table, TableStyleInfo
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "결과"
    for row in (("항목", "값", "비고"), ("보관 온도", 30.5, "적합"), ("이전 값", 36.5, "초안 & 폐기"), ("제목", "64.5", "조건부 77.5")):
        sheet.append(row)
    white = Font(color="FFFFFFFF")
    sheet["B3"].font = sheet["C3"].font = sheet["B4"].font = sheet["C4"].font = white
    sheet["B4"].fill = PatternFill("solid", fgColor="FF1F3864")
    sheet.conditional_formatting.add("C4", CellIsRule(operator="notEqual", formula=['""'], fill=PatternFill("solid", bgColor="FF1F3864")))
    listed = book.create_sheet("표")
    for row in (("이름", "수량"), ("A", 11.5)):
        listed.append(row)
    listed["A1"].font = listed["B1"].font = white
    listed.add_table(Table(displayName="T1", ref="A1:B2", tableStyleInfo=TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)))
    return book


def _deck():
    from pptx.dml.color import RGBColor
    from pptx.util import Inches
    white = RGBColor(255, 255, 255)
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])

    def box(top: float, text: str, fill=None):
        shape = slide.shapes.add_textbox(Inches(1), Inches(top), Inches(4), Inches(0.5))
        run = shape.text_frame.paragraphs[0].add_run()
        run.text, run.font.color.rgb = text, white
        if fill:
            shape.fill.solid()
            shape.fill.fore_color.rgb = fill
        return run
    box(1, "확정 30.5").font.color.rgb = RGBColor(0, 0, 0)
    box(2, "숨긴 초안 36.5")
    box(3, "띠 위의 제목 64.5", RGBColor(31, 56, 100))
    under = slide.shapes.add_shape(1, Inches(0.5), Inches(4), Inches(6), Inches(1))
    under.fill.solid()
    under.fill.fore_color.rgb = RGBColor(31, 56, 100)
    box(4.2, "도형 위의 글 55.5")
    dark = deck.slides.add_slide(deck.slide_layouts[6])
    dark.background.fill.solid()
    dark.background.fill.fore_color.rgb = RGBColor(0, 0, 0)
    shape = dark.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(0.5))
    for text, color in (("어두운 바탕의 흰 글 77.5", white), ("검은 바탕의 검은 글 88.5", RGBColor(0, 0, 0))):
        run = shape.text_frame.add_paragraph().add_run()
        run.text, run.font.color.rgb = text, color
    return deck


CASES = {
    "docx": (_letter, ["이전 기준 36.5", "스타일로 숨긴 71.5", "검게 칠한 93.5", "빈 척한 칸 12.5"], ["30.0", "64.5", "11.5", "13.5", "14.5"]),
    "xlsx": (_book, ["36.5", "초안 & 폐기"], ["30.5", "적합", "64.5", "77.5", "이름", "수량", "11.5"]),
    "pptx": (_deck, ["숨긴 초안 36.5", "검은 바탕의 검은 글 88.5"], ["30.5", "64.5", "55.5", "77.5"]),
}


@pytest.mark.parametrize("extension", CASES)
def test_only_text_in_the_colour_of_a_known_ground_is_unseen(tmp_path, extension):
    make, unseen, _ = CASES[extension]
    assert _found(tmp_path, _saved(make()), extension) == unseen


@pytest.mark.parametrize("include", [False, True])
@pytest.mark.parametrize("extension", CASES)
def test_unseen_office_text_follows_the_option(client, extension, include):
    pytest.importorskip("docling.document_converter")
    make, unseen, seen = CASES[extension]
    stored, report = _parse(client, f"숨긴 글자.{extension}", _saved(make()), {"office_unseen": "include"} if include else None)
    text = stored["markdown"].replace("&amp;", "&")
    assert [value in text for value in unseen] == [include] * len(unseen), text
    assert all(value in text for value in seen), text
    assert report["spots"] == [], report["spots"]
    assert any("보이지 않는 글" in str(warning) for warning in stored["warnings"]) is not include
    assert stored["evidence"]["policies"]["office_unseen"] == ("include" if include else "exclude")


def test_one_white_piece_of_a_cell_is_removed_and_the_rest_stays(tmp_path):
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont
    book = openpyxl.Workbook()
    book.active["A1"] = CellRichText("현재 30.5 ", TextBlock(InlineFont(color="FFFFFFFF"), "이전 36.5"))
    assert _found(tmp_path, _saved(book), "xlsx") == ["이전 36.5"]
    assert openpyxl.load_workbook(tmp_path / "b.xlsx").active["A1"].value.strip() == "현재 30.5"


def test_white_numbers_behind_a_chart_do_not_raise_a_conflict(client):
    pytest.importorskip("docling.document_converter")
    from openpyxl.chart import BarChart, Reference
    from openpyxl.styles import Font
    book = openpyxl.Workbook()
    sheet = book.active
    for row in (("월", "건수"), ("1월", 12), ("2월", 17)):
        sheet.append(row)
    for row in sheet["A1:B3"]:
        for cell in row:
            cell.font = Font(color="FFFFFFFF")
    sheet["A20"] = "월별 일탈 건수"
    chart = BarChart()
    chart.add_data(Reference(sheet, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    chart.set_categories(Reference(sheet, min_col=1, min_row=2, max_row=3))
    sheet.add_chart(chart, "D2")
    _, report = _parse(client, "차트.xlsx", _saved(book))
    assert [spot for spot in report["spots"] if spot["kind"] == "chart_conflict"] == [], report["spots"]


def test_a_document_with_nothing_else_to_read_keeps_its_unseen_text(client):
    pytest.importorskip("docling.document_converter")
    from docx.shared import RGBColor
    document = docx.Document()
    document.add_paragraph("").add_run("모두 흰 글자 36.5").font.color.rgb = RGBColor(255, 255, 255)
    stored, _ = _parse(client, "빈 화면.docx", _saved(document))
    assert "36.5" in stored["markdown"] and any("보이는 글자가 하나도 없는" in str(warning) for warning in stored["warnings"])
    assert stored["evidence"]["policies"]["office_unseen"] == "include"
