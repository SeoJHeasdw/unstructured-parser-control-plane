"""PDF 글자 층을 좌표로 읽기: 괘선 표의 병합 칸, 첨자, 줄 끝 붙임표, 저장 순서가 섞인 줄, 표가 아닌 그림."""
import pytest

from app.adapters.pdf_text import parse_pdf_text
from app.config import Settings
from app.run_plan import source_dialect
from app.source_text import read_source
from app.verify import verify
from tests.pdf_fixtures import Page, drawn_pdf

XS = [60, 130, 290, 380, 480]


def read(tmp_path, *pages, rotate=0, options=None):
    path = tmp_path / "쪽.pdf"
    path.write_bytes(drawn_pdf(*pages, rotate=rotate))
    parsed = parse_pdf_text(path, Settings(runtime_dir=tmp_path / "rt"), options)
    source = read_source(path, "PDF", Settings(runtime_dir=tmp_path / "rt"), source_dialect("PDF", {**parsed.evidence, "policies": {"pdf_tables": "cells", **(options or {})}}))
    report = verify(source, parsed.markdown, [loc.model_dump() for loc in parsed.locations], parsed.parser, "PDF", parsed.evidence)
    assert report["spots"] == []
    return parsed


def rows(markdown):
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in markdown.split("\n") if line.startswith("|") and "---" not in line]


def schedule():
    """1~2행과 3~7행의 Days를 따로 병합하고 Temperature는 1~7행을 한 번에 병합한 시험 계획."""
    cells = [(0, 0, "Step"), (0, 1, "Analysis item"), (0, 2, "Days"), (0, 3, "Temperature")]
    for row in range(1, 8):
        cells += [(row, 0, "HCCF"), (row, 1, "ProA-HPLC, SE-HPLC")]
    return cells + [(1, 2, "0,1,3,5", 2), (3, 2, "0,1,3,5", 5), (1, 3, "17~25", 7)]


@pytest.mark.parametrize("draw", ["line", "thin", "dots"])
def test_merged_values_stay_with_every_row_whatever_draws_the_rules(tmp_path, draw):
    page = Page().text(60, 60, "Table 1. Stability plan").table(XS, [80 + 20 * n for n in range(9)], schedule(), draw).text(60, 300, "After the table")
    parsed = read(tmp_path, page)
    assert rows(parsed.markdown) == [["Step", "Analysis item", "Days", "Temperature"]] + [["HCCF", "ProA-HPLC, SE-HPLC", "0,1,3,5", "17~25"]] * 7
    lines = parsed.markdown.split("\n")
    assert lines[0] == "Table 1. Stability plan" and lines[-1] == "After the table"
    assert parsed.evidence["tables"] == {"1": 1}


def test_a_turned_page_reads_the_same_table(tmp_path):
    page = Page(842, 595)
    page.raw("q 0 1 -1 0 842 0 cm")  # 글과 선을 90° 돌려 그리고 쪽 회전으로 바로 세운다
    page.height = 842
    page.table(XS, [80 + 20 * n for n in range(9)], schedule())
    page.height = 595
    page.raw("Q")
    parsed = read(tmp_path, page, rotate=90)
    assert rows(parsed.markdown)[3] == ["HCCF", "ProA-HPLC, SE-HPLC", "0,1,3,5", "17~25"]


def test_scripts_and_line_end_hyphens_are_kept(tmp_path):
    page = (Page().text(60, 100, "Method: SE-").text(60, 114, "HPLC, limit 10").raw("BT /F1 7 Tf 1 0 0 1 123.5 732 Tm (-6) Tj ET").text(130, 114, " mol/L H")
            .raw("BT /F1 7 Tf 1 0 0 1 167.5 726 Tm (2) Tj ET").text(171.5, 114, "O"))
    parsed = read(tmp_path, page)
    assert "SE-HPLC" in parsed.markdown and "10⁻⁶" in parsed.markdown and "H₂O" in parsed.markdown


def test_a_superscript_that_starts_a_note_and_a_trademark_are_told_apart(tmp_path):
    page = Page().raw("BT /F1 7 Tf 1 0 0 1 60 704 Tm (1\\)) Tj ET").text(67, 142, "Batch record").text(200, 142, "Tween").raw("BT /F1 6 Tf 1 0 0 1 226.8 704 Tm (TM) Tj ET")
    assert read(tmp_path, page).markdown.startswith("¹⁾Batch record")
    assert "TweenTM" in read(tmp_path, page).markdown


def test_first_row_superscript_above_the_rule_stays_in_its_cell(tmp_path):
    page = Page().table([60, 160, 260], [100, 120, 140], [(0, 0, ""), (0, 1, "Limit"), (1, 0, "Bioburden"), (1, 1, "CFU/mL")])
    page.text(65, 107.5, "10").raw("BT /F1 6.5 Tf 1 0 0 1 76.1 738 Tm (6) Tj ET")
    assert rows(read(tmp_path, page).markdown)[0] == ["10⁶", "Limit"]


def test_characters_stored_out_of_order_are_read_from_left_to_right(tmp_path):
    # 글꼴마다 따로 그려 영문 괄호가 먼저, 한글이 나중에 저장된 머리글
    page = Page().text(60, 100, "Temperature(").text(141, 100, ")").text(120.8, 100, "냉장")
    assert read(tmp_path, page).markdown == "Temperature(냉장)"


def test_typographic_gaps_between_hangul_and_digits_are_not_spaces(tmp_path):
    page = Page().text(60, 100, "2027").text(84.6, 100, "년 시험").text(200, 100, "저장된 공백")
    assert read(tmp_path, page).markdown.startswith("2027년 시험")


def test_wrapped_cell_text_is_joined(tmp_path):
    page = Page().table([60, 125, 165, 240], [100, 180], [
        (0, 0, "안정성\n시험"), (0, 1, "SE-\nHPLC"), (0, 2, "0,1,3,\n5,7")])
    assert rows(read(tmp_path, page).markdown)[0] == ["안정성 시험", "SE-HPLC", "0,1,3,5,7"]
    page = Page().table([60, 80, 125, 240], [100, 180], [(0, 0, "Q\nA"), (0, 1, "판독값\n평균"), (0, 2, "Assay")])
    assert rows(read(tmp_path, page).markdown)[0] == ["QA", "판독값평균", "Assay"]


def test_rule_only_tables_and_two_column_prose(tmp_path):
    page = Page()
    for y in (100, 116, 170, 300, 316, 420):
        page.line(60, y, 500, y)
    for y, row in ((112, ("Attribute", "Method", "Limit")), (130, ("Assay", "SE-HPLC", "95.0 %")), (146, ("Endotoxin", "LAL", "NMT 0.5 EU/mg")), (160, ("", "", "(kinetic)"))):
        for x, text in zip((60, 200, 350), row):
            if text:
                page.text(x, y, text)
    for x, side in ((60, "left"), (290, "right")):
        for step in range(6):
            page.text(x, 330 + 14 * step, f"{side} column prose number {step} keeps going on")
    parsed = read(tmp_path, page)
    assert rows(parsed.markdown) == [["Attribute", "Method", "Limit"], ["Assay", "SE-HPLC", "95.0 %"], ["Endotoxin", "LAL", "NMT 0.5 EU/mg (kinetic)"]]


def test_boxes_joined_by_arrows_are_not_a_table(tmp_path):
    page = Page().box(60, 100, 160, 140).text(70, 124, "Harvest").box(220, 100, 320, 140).text(230, 124, "Capture").line(160, 120, 220, 120)
    page.box(220, 200, 320, 240).text(230, 224, "Polish").line(270, 140, 270, 200).text(180, 172, "HOLD")
    parsed = read(tmp_path, page)
    assert not rows(parsed.markdown) and all(word in parsed.markdown for word in ("Harvest", "Capture", "Polish", "HOLD"))


def test_page_frame_text_is_not_a_cell(tmp_path):
    page = Page().table([50, 200, 400, 545], [50, 70, 90, 780], [(0, 0, "Document No."), (0, 1, "SOP-QC-0040"), (0, 2, "Rev. 5"),
                                                             (1, 0, "Title"), (1, 1, "Bioburden", 1, 2), (2, 0, "", 1, 3)])
    page.text(60, 120, "1. Purpose").text(60, 140, "This procedure describes the test.")
    page.table([80, 200, 320], [200, 220, 240], [(0, 0, "Item"), (0, 1, "Limit"), (1, 0, "pH"), (1, 1, "7.0")])
    parsed = read(tmp_path, page)
    assert rows(parsed.markdown) == [["Document No.", "SOP-QC-0040", "Rev. 5"], ["Title", "Bioburden", ""], ["Item", "Limit"], ["pH", "7.0"]]
    assert "\n1. Purpose\n" in parsed.markdown


def test_header_cells_split_only_by_background_colour(tmp_path):
    page = Page()
    for left, right in ((60, 160), (160, 260), (260, 400)):
        page.raw("0.8 g").box(left, 100, right, 120, "f").raw("0 g")
    page.line(60, 100, 400, 100).line(60, 120, 400, 120).line(60, 140, 400, 140).line(60, 100, 60, 140).line(400, 100, 400, 140)
    page.line(160, 120, 160, 140).line(260, 120, 260, 140)
    for x, head, value in ((65, "Item", "pH"), (165, "Limit", "6.8-7.2"), (265, "Result", "7.0")):
        page.text(x, 113, head).text(x, 133, value)
    assert rows(read(tmp_path, page).markdown) == [["Item", "Limit", "Result"], ["pH", "6.8-7.2", "7.0"]]


def test_a_blank_merged_cell_after_a_page_break_is_reported(tmp_path):
    first = Page().table(XS[:4], [700, 720, 740, 760], [(0, 0, "Step"), (0, 1, "Item"), (0, 2, "Days"), (1, 0, "HCCF"), (1, 1, "SE-HPLC"), (1, 2, "0,1,3,5", 2),
                                                     (2, 0, "HCCF"), (2, 1, "CE-SDS")])
    second = Page().table(XS[:4], [60, 80, 100, 120], [(0, 0, "Step"), (0, 1, "Item"), (0, 2, "Days"), (1, 0, "HCCF"), (1, 1, "LAL"), (1, 2, "", 2),
                                                    (2, 0, "HCCF"), (2, 1, "pH")])
    warnings = [text for text in read(tmp_path, first, second).warnings if "앞 쪽에서 병합한 칸" in text]
    assert len(warnings) == 1 and "PDF 2쪽" in warnings[0] and "'Days'" in warnings[0]


def test_lines_option_and_earlier_runs_compare_against_line_text(tmp_path):
    page = Page().table(XS, [80 + 20 * n for n in range(9)], schedule())
    parsed = read(tmp_path, page, options={"pdf_tables": "lines"})
    assert not rows(parsed.markdown) and "tables" not in parsed.evidence
    assert source_dialect("PDF", {"kind": "pdf", "policies": {"pdf_tables": "cells"}})["policies"]["pdf_tables"] == "lines"


def test_two_small_lines_beside_a_big_title_are_not_mixed(tmp_path):
    """큰 제목 옆에 적은 두 줄짜리 작은 글. PDFium은 셋을 한 줄로 넘긴다."""
    from tests.pdf_fixtures import Page, drawn_pdf
    from app.config import Settings
    from app.consumer import convert
    page = Page().text(60, 100, "PROPOSAL", 24).text(260, 90, "35p", 8).text(260, 99, "wide 95", 8).text(60, 150, "Body text of the proposal follows here.", 11)
    path = tmp_path / "제목.pdf"
    path.write_bytes(drawn_pdf(page))
    text = convert(path, Settings(runtime_dir=tmp_path / "rt", ocr_enabled=False))["markdown"]
    assert "35p" in text and "wide 95" in text and text.index("PROPOSAL") < text.index("35p") < text.index("wide 95")
