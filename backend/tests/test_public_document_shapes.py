"""공개된 제안요청서 PDF·통계표 xlsx에서 나온 모양: 합성 파일로 같은 함정을 만든다."""
import pytest

from app.adapters.pdf_text import parse_pdf_text
from app.config import Settings
from app.consumer import convert
from app.run_plan import source_dialect
from app.source_text import read_source
from app.verify import verify
from tests.pdf_fixtures import Page, drawn_pdf
from tests.test_pdf_aligned import read, rows


def parsed(tmp_path, *pages):
    path = tmp_path / "쪽.pdf"
    path.write_bytes(drawn_pdf(*pages))
    return parse_pdf_text(path, Settings(runtime_dir=tmp_path / "rt"))


def test_labels_left_alone_inside_short_rules_do_not_stop_the_document(tmp_path):
    """이름표 열만 짧은 가로선으로 둘러싸여, 선 안쪽만 남기면 줄마다 한 묶음뿐인 쪽."""
    page = Page()
    for y in (88, 110, 132, 154):
        page.line(75, y, 155, y)
    for y, cells in ((104, [(80, "요구사항"), (123, "분류"), (170, "시스템"), (205, "장비구성"), (250, "요구사항")]), (126, [(80, "요구사항"), (123, "명칭"), (170, "UPS")]),
                     (148, [(128, "정의"), (170, "UPS"), (205, "규격")])):
        for x, text in cells:
            page.text(x, y, text, 9.6)
    text = parsed(tmp_path, page).markdown
    assert all(word in text for word in ("분류", "명칭", "정의", "시스템", "장비구성", "규격"))


@pytest.mark.parametrize("clip, shown", [("75 40 450 8 re W n", True), ("75 40 450 700 re W n", False)])
def test_a_big_shape_clipped_to_a_thin_bar_does_not_hide_the_title(tmp_path, clip, shown):
    """그라데이션 띠는 쪽보다 큰 도형을 띠 모양으로 잘라 칠한다. 잘린 뒤 남는 자리만 글자를 가린다."""
    page = Page().text(180, 200, "Request for Proposal", 28).raw(f"q {clip} 0 0.6 0.9 rg -300 -300 1200 1400 re f Q").text(60, 780, "2025. 5.")
    result = parsed(tmp_path, page)
    assert ("Request for Proposal" in result.markdown) is shown
    assert any("가린 글자" in warning for warning in result.warnings) is not shown


def test_a_line_that_starts_over_at_the_left_is_its_own_line():
    """PDFium이 줄바꿈 없이 이어 준 두 화면 줄: 아래 줄이 왼쪽 끝에서 다시 시작한다."""
    from app.pdf_glyphs import Glyph, whole_lines

    def glyphs(start, x, base, text, step=10):
        return [(start + i, char, Glyph(start + i, char, x + step * i, base - 7, x + step * (i + 1), base, 10, True)) for i, char in enumerate(text)]
    upper, lower = glyphs(0, 60, 100, "급여 등)"), glyphs(10, 66, 120, " ① 인사, 회계 관리")
    after = glyphs(40, 60, 140, "다음")
    lines, numbers = whole_lines([[*upper, (6, " ", None), *lower], after])
    assert ["".join(char for _, char, _ in line).strip() for line in lines] == ["급여 등)", "① 인사, 회계 관리", "다음"] and numbers == [0, 0, 1]
    fraction = [*glyphs(0, 60, 100, "값 = 가나"), *glyphs(10, 100, 112, "다라")]      # 분모는 줄의 왼쪽 끝으로 돌아가지 않는다
    assert len(whole_lines([fraction])[0]) == 1


def _glyph(shape):
    """글자 하나의 그림: 선 이름이면 그 모양을 그린다."""
    from PIL import Image, ImageDraw
    size = (44, 70) if shape in ("「", "」", "『", "』", "bent") else (90, 90)
    image = Image.new("L", size, 255)
    pen = ImageDraw.Draw(image)
    corner = [(4, 4), (38, 4), (38, 14), (14, 14), (14, 64), (4, 64)]
    turned = [(size[0] - x, size[1] - y) for x, y in corner]
    if shape in ("hollow", "checked"):
        pen.rectangle((8, 8, 80, 80), outline=0, width=4)
    if shape == "checked":
        pen.line((22, 42, 40, 62, 66, 22), fill=0, width=6)
    if shape == "rounded":
        pen.rounded_rectangle((8, 8, 80, 80), radius=9, outline=0, width=4)
    if shape == "■":
        pen.rectangle((8, 8, 80, 80), fill=0)
    if shape in ("○", "stamp", "digit"):
        pen.ellipse((8, 8, 80, 80), outline=0, width=4)
    if shape == "stamp":                                   # 원 안의 '인'
        pen.ellipse((22, 24, 48, 48), outline=0, width=4)
        pen.rectangle((58, 20, 61, 56), fill=0)
        pen.line((32, 56, 32, 70, 64, 70), fill=0, width=4)
    if shape == "digit":                                   # 원 안의 1
        pen.rectangle((42, 26, 46, 62), fill=0)
    if shape == "●":
        pen.ellipse((8, 8, 80, 80), fill=0)
    if shape == "◆":
        pen.polygon([(44, 6), (82, 44), (44, 82), (6, 44)], fill=0)
    if shape == "◇":
        pen.polygon([(44, 6), (82, 44), (44, 82), (6, 44)], outline=0, width=4)
    if shape == "▶":
        pen.polygon([(12, 8), (78, 44), (12, 80)], fill=0)
    if shape in ("「", "」"):
        pen.line((4, 64, 4, 4, 38, 4) if shape == "「" else (40, 6, 40, 66, 6, 66), fill=0, width=4)
    if shape in ("『", "』"):
        pen.polygon(corner if shape == "『" else turned, outline=0, width=3)
    if shape == "bent":                                    # ㄴ
        pen.line((4, 4, 4, 64, 38, 64), fill=0, width=4)
    if shape == "letter":
        pen.line((10, 80, 44, 8, 78, 80), fill=0, width=6)
    return image


@pytest.mark.parametrize("shape, expected", [("hollow", "□"), ("rounded", "□"), ("■", "■"), ("○", "○"), ("●", "●"), ("◆", "◆"), ("◇", "◇"), ("▶", "▶"), ("「", "「"), ("」", "」"),
                                             ("『", "『"), ("』", "』"), ("stamp", "㊞"), ("digit", None), ("checked", None), ("bent", None), ("letter", None)])
def test_a_private_character_is_named_only_by_a_plain_shape(shape, expected):
    from app.pdf_layers import drawn_shape
    assert drawn_shape(_glyph(shape)) == expected
    beside = _glyph(shape)                                  # 옆 글자의 끝이 함께 잘려 들어온 그림
    beside.paste(0, (0, 30, 1, 36))
    assert drawn_shape(beside) == expected


def test_a_short_name_in_the_middle_of_a_long_list_is_not_several_rows(tmp_path):
    """두 줄로 접힌 이름표('세부/내용')가 긴 목록 칸의 가운데에 놓인 행은 한 행이다."""
    page = Page().box(60, 80, 420, 100).box(60, 100, 420, 172).line(120, 80, 120, 172).text(65, 94, "항목").text(125, 94, "내용")
    page.text(65, 130.5, "세부").text(65, 149.5, "내용")
    items = ["○ 정기적인 연구데이터 백업 및 보존 정책 설정", "○ 백업 및 보존 교육 지원", "○ 백업 및 보존 운영 기술 지원", "○ 운항관리실 제출을 위한 파일 형식 변환"]
    for number, text in enumerate(items):
        page.text(125, 115 + 16 * number, text)
    markdown, spots = read(tmp_path, page)
    assert len(rows(markdown)) == 2 and rows(markdown)[1][0] == "세부 내용" and all(item in markdown for item in items) and spots == []


def test_wingdings_written_with_windows_letters_are_symbols(tmp_path):
    """Wingdings의 0x80~0x9F를 cp1252 글자로 적은 PDF: 글머리 •가 Ÿ, ①이 빈 글자나 엉뚱한 글자로 나온다."""
    from tests.test_visible_content import _pdf, _stream
    path = tmp_path / "기호.pdf"
    path.write_bytes(_pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /TrueType /BaseFont /ABCDEF+Wingdings-Regular /Encoding /WinAnsiEncoding >>",
        _stream("BT /F2 12 Tf 40 700 Td (\\237) Tj /F1 12 Tf ( Manage the codes) Tj ET\nBT /F2 12 Tf 40 670 Td (\\202) Tj /F1 12 Tf ( Second step) Tj ET\n")]))
    lines = parse_pdf_text(path, Settings(runtime_dir=tmp_path / "rt")).markdown.split("\n")
    assert [line.strip() for line in lines if line.strip()] == ["• Manage the codes", "② Second step"]


def test_a_label_spread_over_its_cell_is_not_two_columns(tmp_path):
    """칸 너비에 맞춰 글자를 벌려 쓴 이름표('비 품 관 리')는 떨어진 값이 아니다. 낱말이 떨어져 있으면 그대로 알린다."""
    def page(labels):
        sheet = Page().table([60, 200, 420], [80, 100, 120, 140, 160], [(row, 0, "") for row in range(4)] + [(row, 1, "Kept as recorded") for row in range(4)])
        for row, label in enumerate(labels):
            sheet.text(66, 94 + 20 * row, label)
        return sheet
    spread = [(" " * 6).join(word) for word in ("비품관리", "수입관리", "영업정보", "계약관리")]
    markdown, spots = read(tmp_path, page(spread))
    assert spots == [] and rows(markdown)[0] == ["비 품 관 리", "Kept as recorded"]
    pair = "비품" + " " * 12 + "수량"
    assert read(tmp_path, page([pair, pair, "비품", pair]))[1][0]["kind"] == "table_layout"          # 하나가 빠진 행은 어느 쪽 값인지 알 수 없다
    assert read(tmp_path, page([pair] * 4))[1] == []                                                   # 행마다 둘 다 있으면 차례로 짝이 남는다
    assert read(tmp_path, page(["12.5" + " " * 12 + "13.1"] * 4))[1][0]["kind"] == "table_layout"      # 이름 없는 숫자 둘은 무엇의 값인지 알 수 없다
    blanks = ["소속 :" + " " * 10 + "직위 :", "전화 : (" + " " * 8 + ")", "성명 :" + " " * 12 + "(인)", "(" + " " * 8 + ") 부문"]
    assert read(tmp_path, page(blanks))[1] == []


# ---------------------------------------------------------------- 통계표 xlsx

def workbook(tmp_path, fill):
    pytest.importorskip("docling.document_converter")
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    sheet.title = "통계"
    fill(sheet)
    path = tmp_path / "통계.xlsx"
    book.save(path)
    settings = Settings(runtime_dir=tmp_path / "rt")
    result = convert(path, settings)
    assert result["status"] == "completed", result["error"]
    return result


def _jobs(sheet):
    sheet["A2"], sheet["A3"], sheet["D5"] = "4. 직업별 취업자", " ", "(단위: 천명)"
    for column, name in enumerate([None, "전체", "관리자", "사무 종사자"], start=1):
        sheet.cell(6, column, name)
        sheet.merge_cells(start_row=6, end_row=7, start_column=column, end_column=column)
        sheet.cell(10, column, f"코드${column}")
    for row in (8, 9, 10):
        sheet.row_dimensions[row].hidden = True
    for number, values in enumerate([["2021", 272, 39, 475], ["2022", 281, 43, 486]], start=11):
        for column, value in enumerate(values, start=1):
            sheet.cell(number, column, value)


def test_header_and_values_split_only_by_hidden_rows_are_one_table(tmp_path):
    result = workbook(tmp_path, _jobs)
    assert rows(result["markdown"]) == [["", "전체", "관리자", "사무 종사자"], ["2021", "272", "39", "475"], ["2022", "281", "43", "486"]], result["markdown"]
    lines = result["markdown"].split("\n")
    assert "4. 직업별 취업자" in lines and "(단위: 천명)" in lines
    where = {loc["row"]: lines[loc["start_line"] - 1] for loc in result["locations"] if loc["sheet"] == "통계" and loc["row"]}
    assert "272" in where[11] and "486" in where[12] and "관리자" in where[6]
    assert result["qc"]["spots"] == 0, result["qc"]


def test_tables_apart_on_screen_stay_apart(tmp_path):
    def fill(sheet):
        for row, values in {1: ["가", "나"], 2: [1, 2], 4: ["다", "라"], 5: [3, 4]}.items():
            for column, value in enumerate(values, start=1):
                sheet.cell(row, column, value)
    assert workbook(tmp_path, fill)["markdown"].count("| --- | --- |\n") == 2


def test_a_group_name_merged_down_over_a_blank_last_row_is_not_a_duplicate(tmp_path):
    """묶음 이름을 빈 줄까지 병합한 통계표: 이름만 되풀이된 행은 원본 행의 중복이 아니다."""
    def fill(sheet):
        for column, name in enumerate(["구분", "연도", "전국", "서울", "비고"], start=1):
            sheet.cell(1, column, name)
        for start, name in ((2, "전입"), (6, "전출")):
            sheet.cell(start, 1, name)
            sheet.cell(start, 5, name)
            for row in range(start + 1, start + 3):
                for column, value in enumerate([2000 + row, 90 * row, 20 * row], start=2):
                    sheet.cell(row, column, value)
            for column in (1, 5):
                sheet.merge_cells(start_row=start, end_row=start + 3, start_column=column, end_column=column)
    result = workbook(tmp_path, fill)
    assert result["qc"]["spots"] == 0, result["qc"]


def test_rows_keep_their_place_after_an_earlier_table_is_joined_or_removed(tmp_path):
    """앞 시트의 표를 잇거나 지우면 파서가 뒤 표의 번호를 다시 매긴다. 뒤 시트의 줄도 제 시트 행을 가리켜야 한다."""
    pytest.importorskip("docling.document_converter")
    from openpyxl import Workbook
    book = Workbook()
    _jobs(book.active)
    book.active.title = "통계"
    second = book.create_sheet("가린 표")
    for row in (1, 2):
        second.append([f"옛 값 {row}", row])
        second.row_dimensions[row].hidden = True
    second["A5"], second["B5"] = "남는 값", 7
    third = book.create_sheet("뒤")
    for row in (["이름", "상용", "임시"], ["가", 11, 12], ["나", 21, 22], ["숨김", 0, 0], ["다", 31, 32]):
        third.append(row)
    third.row_dimensions[4].hidden = True
    path = tmp_path / "여러 시트.xlsx"
    book.save(path)
    result = convert(path, Settings(runtime_dir=tmp_path / "rt"))
    lines = result["markdown"].split("\n")
    where = {loc["row"]: lines[loc["start_line"] - 1] for loc in result["locations"] if loc["sheet"] == "뒤" and loc["row"]}
    assert "상용" in where[1] and "21" in where[3] and "31" in where[5] and 4 not in where, where
    assert result["qc"]["spots"] == 0, result["qc"]


HEADS = ["구분", "전체", "남자", "여자"]


def _sheet(tmp_path, blocks):
    """{시작 행: 행들}. 사이의 행은 비어 있다."""
    def fill(sheet):
        for start, block in blocks.items():
            for at, values in enumerate(block):
                for column, value in enumerate(values, start=1):
                    sheet.cell(start + at, column, value)
    result = workbook(tmp_path, fill)
    assert result["qc"]["spots"] == 0, result["qc"]
    return result, sum(1 for line in result["markdown"].split("\n") if line.startswith("| --- |"))


def test_values_after_a_spacer_row_stay_under_the_header(tmp_path):
    """연도와 분기 사이를 한 줄 띄운 통계표: 아래 묶음은 머리글이 없어 첫 값 행이 머리글이 되면 안 된다."""
    blocks = {1: [HEADS], 3: [["2024", 159, 88, 71], ["2025", 193, 90, 103]], 6: [["1/4", 146, 70, 76], ["2/4", 151, 75, 76]],
              9: [["서울"], ["2024", 31, 15, 16], ["2025", 33, 16, 17]]}
    result, tables = _sheet(tmp_path, blocks)
    assert tables == 1 and rows(result["markdown"])[0] == HEADS, result["markdown"]
    assert [row[0] for row in rows(result["markdown"])] == ["구분", "2024", "2025", "1/4", "2/4", "서울", "2024", "2025"]
    lines = result["markdown"].split("\n")
    assert "| 1/4 |" in lines[next(loc["start_line"] for loc in result["locations"] if loc["row"] == 6) - 1]


@pytest.mark.parametrize("below, why", [
    ({6: [["구분", "전체", "남자", "여자"], ["2025", 1, 2, 3]]}, "제 머리글이 있다"),
    ({6: [["구분", 2023, 2024, 2025], ["서울", 1, 2, 3]]}, "연도가 머리글이다"),
    ({12: [["2025", 146, 70, 76], ["2026", 151, 75, 76]]}, "멀리 떨어져 있다"),
    ({6: [["2025", 146, 70, 76, 5, 6, 7, 8, 9], ["2026", 151, 75, 76, 5, 6, 7, 8, 9]]}, "머리글 없는 열이 더 많다")])
def test_a_table_of_its_own_is_not_pulled_under_the_header_above(tmp_path, below, why):
    _, tables = _sheet(tmp_path, {1: [HEADS, ["2024", 159, 88, 71], ["2025", 193, 90, 103]], **below})
    assert tables == 2, why


def test_a_header_scattered_in_pieces_is_put_back_over_its_values(tmp_path):
    """병합 대신 빈 칸을 두고 여러 행에 흩어 쓴 머리글: 파서는 조각마다 다른 표로 나누고 값 표에는 머리글이 없다."""
    def fill(sheet):
        for cell, text in {"A2": "1. 경제활동인구 총괄", "E4": "(단위: 천명)", "B5": "15세 이상 인구", "D5": "비경제", "E5": "고용률", "C6": "취업자", "D6": "활동인구", "E6": "(%)"}.items():
            sheet[cell] = text
        for start, first in ((9, 2021), (13, 2024)):
            for at in range(2):
                for column, value in enumerate([f"{first + at}년", 45080 + at, 28310 + at, 16770 + at, 62.8], start=1):
                    sheet.cell(start + at, column, value)
    result = workbook(tmp_path, fill)
    found = rows(result["markdown"])
    assert found[:2] == [["", "15세 이상 인구", "", "비경제", "고용률"], ["", "", "취업자", "활동인구", "(%)"]], result["markdown"]
    assert [row[0] for row in found[2:]] == ["2021년", "2022년", "2024년", "2025년"]
    lines = result["markdown"].split("\n")
    assert lines.count("1. 경제활동인구 총괄") == lines.count("(단위: 천명)") == 1 and result["qc"]["spots"] == 0, result["qc"]


def test_ranges_are_names_and_blank_cells_are_not_a_table(tmp_path):
    """'15∼19' 같은 구간은 숫자가 아니라 열 이름이고, 공백만 든 칸은 표가 아니다."""
    def fill(sheet):
        for column, name in enumerate(["구분", "15∼19", "20∼29", "30∼39"], start=1):
            sheet.cell(2, column, name)
        for row in (3, 4, 6, 7):
            for column, value in enumerate([f"{row}월", 171 + row, 3706 + row, 5257 + row], start=1):
                sheet.cell(row, column, value)
        sheet["D1"], sheet["G4"], sheet["G5"] = "(단위: 천명)", " ", "  "
    result = workbook(tmp_path, fill)
    assert [row[0] for row in rows(result["markdown"])] == ["구분", "3월", "4월", "6월", "7월"], result["markdown"]
    assert "(단위: 천명)" in result["markdown"].split("\n") and result["qc"]["spots"] == 0


def test_separate_notes_above_a_headerless_table_are_not_made_its_header(tmp_path):
    """값의 열마다 이름이 있지 않으면 위의 글은 머리글이 아니라 안내다."""
    result = workbook(tmp_path, lambda sheet: [sheet.cell(row, column, value) for row, column, value in
                                               [(1, 1, "작성 기준"), (2, 3, "잠정치"), *((row, column, 10 * row + column) for row in (5, 6, 7) for column in range(1, 7))]])
    assert rows(result["markdown"])[0] == ["51", "52", "53", "54", "55", "56"] and "잠정치" in result["markdown"].split("\n")


def test_a_short_box_label_is_matched_to_its_own_line_before_a_sentence(tmp_path):
    """상자 이름 '교통'이 메모 문장 안의 '교통'과 짝지어지면, 제 줄의 '교통'이 원본에 없는 글로 보인다."""
    pytest.importorskip("docling.document_converter")
    from pptx import Presentation
    from pptx.util import Inches
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    # 저장 순서는 화면 순서와 다르다: 아래 상자들이 먼저 저장돼 있다
    for text, x, y in (("교통 시스템", 4, 2), ("스마트 물류", 4, 1), ("에너지", 1, 3), ("교통", 1, 2), ("물류", 1, 1)):
        slide.shapes.add_textbox(Inches(x), Inches(y), Inches(2), Inches(0.5)).text_frame.text = text
    slide.notes_slide.notes_text_frame.text = "중점 분야는 물류, 교통, 에너지, 보건 등이며 비선호 분야는 따로 적는다."
    path = tmp_path / "분야.pptx"
    deck.save(path)
    result = convert(path, Settings(runtime_dir=tmp_path / "rt"))
    assert "교통" in result["markdown"].split("\n") and result["qc"]["spots"] == 0, result["qc"]


def test_a_hidden_column_and_a_spacer_row_together(tmp_path):
    def fill(sheet):
        for row, values in {1: ["구분", "코드", "전체", "남자"], 2: ["2024", "X1", 159, 88], 4: ["1/4", "X2", 146, 70], 5: ["2/4", "X3", 151, 75]}.items():
            for column, value in enumerate(values, start=1):
                sheet.cell(row, column, value)
        sheet.column_dimensions["B"].hidden = True
    result = workbook(tmp_path, fill)
    assert rows(result["markdown"]) == [["구분", "전체", "남자"], ["2024", "159", "88"], ["1/4", "146", "70"], ["2/4", "151", "75"]]
    assert result["qc"]["spots"] == 0, result["qc"]


def _quarters(page, top, name, lines, name_line=0):
    """이름은 한 번, 값은 줄마다 적고 묶음에만 상자를 두른 행."""
    height = 12 * len(lines) + 4
    page.box(60, top, 420, top + height)
    for x in (110, 160, 240, 330):
        page.line(x, top, x, top + height)
    page.text(66, top + 11 + 12 * name_line, name, 9)
    for number, values in enumerate(lines):
        for x, value in zip((120, 180, 260, 350), values):
            if value:
                page.text(x, top + 11 + 12 * number, value, 9)
    return top + height


@pytest.mark.parametrize("name_line", [0, 1.5])
def test_values_boxed_only_by_group_are_one_row_each_with_the_group_name(tmp_path, name_line):
    page = Page()
    top = _quarters(page, 100, "구분", [["분기", "의류", "주거", "보건"], ["", "신발", "수도", ""]])
    first = [["1/4", "129", "301", "726"], ["2/4", "141", "256", "673"], ["3/4", "112", "229", "717"], ["4/4", "153", "239", "655"]]
    second = [["1/4", "-", "-", "701"], ["2/4", "-", "-", "677"], ["3/4", "-", "-", "724"], ["4/4", "-", "-", "727"]]
    top = _quarters(page, top, "2016", first, name_line)
    top = _quarters(page, top, "2017", second, name_line)
    _quarters(page, top, "2018", [["1/4", "133", "426", "1,137"], ["2/4", "147", "357", "1,060"]], name_line / 3)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [["구분", "분기", "의류 신발", "주거 수도", "보건"], *(["2016", *row] for row in first), *(["2017", *row] for row in second),
                              ["2018", "1/4", "133", "426", "1,137"], ["2018", "2/4", "147", "357", "1,060"]]
    assert spots == []


def test_a_single_value_among_several_lines_is_left_to_a_person(tmp_path):
    """묶음 이름이 아닌 열에 값이 하나뿐이면 어느 줄의 값인지 정할 수 없다."""
    page = Page()
    top = _quarters(page, 100, "구분", [["분기", "의류", "주거", "보건"]])
    _quarters(page, top, "2016", [["1/4", "129", "", "726"], ["2/4", "141", "256", "673"], ["3/4", "112", "", "717"]])
    markdown, spots = read(tmp_path, page)
    assert len(rows(markdown)) == 2 and [spot["kind"] for spot in spots] == ["table_layout"]


@pytest.mark.parametrize("at", [145, 180])
def test_a_total_whose_cell_reaches_over_its_parts_is_a_table_header(tmp_path, at):
    """합계 이름 칸이 내역 열들 위까지 ㄱ자로 이어진 머리글('소득' 아래 '근로·사업'). at: 이름이 자기 열 안에 있거나 옆 열 위로 걸친다."""
    page = Page().box(60, 80, 420, 200)
    for x, top in ((130, 80), (190, 90), (250, 90), (310, 80), (365, 90)):
        page.line(x, top, x, 200)
    page.line(190, 90, 310, 90).line(365, 90, 420, 90)
    for y in (120, 140, 160, 180):
        page.line(60, y, 420, y)
    for x, y, text in ((80, 104, "구분"), (at, 104 if at < 160 else 89, "소득"), (205, 108, "근로"), (265, 108, "사업"), (320, 104, "지출"), (380, 108, "소비")):
        page.text(x, y, text, 9)
    body = [[str(2016 + k), *(f"{k + 1},{n}00" for n in range(1, 6))] for k in range(4)]
    for number, row in enumerate(body):
        for x, text in zip((80, 145, 205, 265, 320, 380), row):
            page.text(x, 134 + 20 * number, text, 9)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [["구분", "소득", "", "", "지출", ""], ["구분", "소득", "근로", "사업", "지출", "소비"], *body] and spots == []


def test_boxes_joined_by_bent_lines_are_not_a_table(tmp_path):
    page = Page().box(60, 80, 160, 120).box(220, 160, 320, 200).line(160, 100, 270, 100).line(270, 100, 270, 160)
    page.text(80, 104, "신청").text(240, 184, "승인")
    assert "|" not in read(tmp_path, page)[0]


def _dotted(page, x, top, bottom, dot=0.45, gap=0.75):
    """토막마다 따로 그린 점선 세로줄."""
    y = top
    while y < bottom:
        page.line(x, y, x, y + dot)
        y += dot + gap
    return page


def test_a_dotted_line_made_of_tiny_strokes_parts_the_columns(tmp_path):
    """옆이 열리고 머리행에 배경을 칠한 표. 값과 증감 사이는 토막으로 그린 점선이다."""
    page = Page().raw("0.85 g").box(60, 80, 420, 100, "f").raw("0 g")
    for y in (80, 100, 120, 140, 160):
        page.line(60, y, 420, y)
    page.line(140, 80, 140, 160).line(280, 80, 280, 160)
    _dotted(_dotted(page, 210, 80, 160), 350, 80, 160)
    table = [["구분", "금액", "증감", "금액", "증감"], ["소득", "1,283", "7.5", "2,975", "5.9"], ["지출", "129", "-0.8", "454", "-3.4"], ["흑자", "13", "40.3", "36", "35.9"]]
    for number, row in enumerate(table):
        for x, text in zip((66, 150, 220, 290, 360), row):
            page.text(x, 94 + 20 * number, text, 9)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == table and spots == []


def test_names_wrapped_to_different_heights_are_one_header_row(tmp_path):
    """세로 가운데에 맞춘 머리글('의류/신발', '주거/수도/광열', '보건')은 여러 행이 합쳐진 것이 아니다."""
    page = Page().box(60, 68, 420, 124).line(120, 80, 420, 80).box(60, 124, 420, 144).box(60, 144, 420, 164)
    names = [["구분"], ["의류", "신발"], ["주거", "수도", "광열"], ["가정용품", "가사", "서비스"], ["보건"], ["교통", "운송"]]
    xs = [66, 126, 186, 246, 306, 366]
    for x in xs[1:]:
        page.line(x - 6, 80, x - 6, 164)
    for x, lines in zip(xs, names):
        for k, text in enumerate(lines):
            page.text(x, 105.5 + 13 * (k - (len(lines) - 1) / 2), text, 9)
    for y, row in ((138, ["2016", "129", "301", "86", "145", "266"]), (158, ["2017", "141", "256", "89", "140", "267"])):
        for x, text in zip(xs, row):
            page.text(x, y, text, 9)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown)[1] == [" ".join(lines) for lines in names] and len(rows(markdown)) == 4 and spots == []


def _drawn_number(page, x, y, wide, tall=10):
    """글자 대신 작은 그림으로 넣은 숫자."""
    return page.raw(f"q {wide} 0 0 {tall} {x} {page.height - y - 2} cm BI /W 2 /H 1 /BPC 8 /CS /G /F /AHx ID 00FF> EI Q")


def _numbers_as_pictures(numbers=True):
    page = Page()
    for row, (first, second) in enumerate([("년 취업자는", "만 천명으로 증가"), ("세이상 고용률은", "로 전년보다 상승"), ("실업자는", "만명으로 감소")]):
        y = 100 + 24 * row
        page.text(90, y, first, 10).text(200, y, second, 10)
        if numbers:
            _drawn_number(_drawn_number(page, 66, y, 23), 92 + 10 * len(first), y, 14 + 9 * row)
    return page


def test_numbers_drawn_as_pictures_are_not_passed_as_read(tmp_path):
    """인쇄 드라이버로 만든 PDF가 숫자만 그림으로 넣으면 글자 층에는 '만 천명'만 남는다. 파서와 원본 글자가 똑같이 빠뜨린다."""
    path = tmp_path / "쪽.pdf"
    path.write_bytes(drawn_pdf(_numbers_as_pictures(), _numbers_as_pictures(numbers=False)))
    settings = Settings(runtime_dir=tmp_path / "rt")
    result = parse_pdf_text(path, settings)
    assert any("그림으로 그려진" in warning and "PDF 쪽: 1 " in warning for warning in result.warnings)
    report = verify(read_source(path, "PDF", settings), result.markdown, [spot.model_dump() for spot in result.locations], result.parser, "PDF", result.evidence)
    assert [(spot["page"], spot["kind"], spot["severity"]) for spot in report["spots"]] == [(1, "source_garbled", "high")]
    assert "그림으로" in report["spots"][0]["message"] and any(reason["code"] == "source_garbled" for reason in report["reasons"])


def test_a_page_with_numbers_drawn_as_pictures_is_read_by_the_ocr_model(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from main import create_app
    from tests.fake_ocr import FakeOcr
    from tests.test_parser_resilience import process
    fake = FakeOcr(lambda prompt, png: "2026년 취업자는 2,926만 6천명으로 증가")
    fake.env(monkeypatch, mode="page")
    try:
        with TestClient(create_app(Settings(tmp_path))) as client:
            stored = process(client, "숫자 그림.pdf", drawn_pdf(_numbers_as_pictures()), timeout=30)
    finally:
        fake.close()
    assert stored["markdown"] == "2026년 취업자는 2,926만 6천명으로 증가" and stored["evidence"]["garbled_read"] == [1]


def test_bullets_and_icons_drawn_as_pictures_are_not_missing_letters(tmp_path):
    page = Page()
    for row in range(5):
        _drawn_number(page, 60, 100 + 20 * row, 10).text(74, 100 + 20 * row, "개인정보 처리 방침을 지킨다", 10)
    assert not any("그림으로 그려진" in warning for warning in parsed(tmp_path, page).warnings)


def test_a_hangul_equation_is_read_in_its_own_letters(tmp_path):
    """한글 수식 글꼴은 글자를 사설 영역에 둔다. 다른 글꼴의 사설 영역 글자는 그대로 둔다."""
    code = "\ue019\ue047\ue0fc\ue048\ue035\ue03d\ue042"          # Z=x+20%
    data = drawn_pdf(Page().text(60, 100, "합격 기준 " + code, 12))
    path = tmp_path / "쪽.pdf"
    path.write_bytes(data.replace(b"/BaseFont /Batang", b"/BaseFont/HyhwpEQ"))
    assert parse_pdf_text(path, Settings(runtime_dir=tmp_path / "rt")).markdown == "합격 기준 Z=x+20%"


def test_a_drawn_fraction_becomes_a_quotient_on_one_line():
    from app.pdf_equation import straighten
    from app.pdf_glyphs import Glyph

    def run(start, text, x, base, size=10, step=10):
        return [(start + k, char, Glyph(start + k, char, x + step * k, base - 0.7 * size, x + step * (k + 1), base, size, True)) for k, char in enumerate(text)]
    bar = [(30, "\ue06d", Glyph(30, "\ue06d", 100, 95, 180, 95, 10, True))]
    lines = [run(0, "+[", 80, 100), run(10, "가나-다", 120, 90), bar, run(40, "라×100", 110, 106), run(50, "⎤", 184, 92), run(60, "⎦", 184, 104), run(70, "다음 줄", 60, 130)]
    marks = {0, 1, 12, 30, 41, 42, 43, 44, 50, 60}
    out = ["".join(char for _, char, _ in line) for line in straighten(lines, marks)]
    assert out == ["+[(가나-다)/(라×100)]", "다음 줄"]
    assert straighten(lines, set()) is lines


def test_a_line_starting_with_a_comparison_is_not_a_quotation(tmp_path):
    """'>= 100 IU/mg'는 Markdown에서 인용으로 그려져 '= 100 IU/mg'로 뜻이 바뀐다."""
    pytest.importorskip("docling")
    from docx import Document
    from pptx import Presentation
    lines = [">= 100 IU/mg (Ph.Eur)", "> 5 mg", "# of samples: 12", "a > b"]
    document = Document()
    document.add_heading("Limits", 1)
    for text in lines:
        document.add_paragraph(text)
    document.add_paragraph("> 95 %", style="List Bullet")
    document.save(tmp_path / "기준.docx")
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Limits"
    slide.shapes.add_textbox(914400, 1828800, 5486400, 914400).text_frame.text = lines[0]
    deck.save(tmp_path / "기준.pptx")
    word, slides = (convert(tmp_path / name, Settings(runtime_dir=tmp_path / "rt")) for name in ("기준.docx", "기준.pptx"))
    assert [line for line in word["markdown"].split("\n") if line][1:] == [r"\>= 100 IU/mg (Ph.Eur)", r"\> 5 mg", r"\# of samples: 12", "a > b", r"- \> 95 %"]
    assert r"\>= 100 IU/mg (Ph.Eur)" in slides["markdown"].split("\n")
    assert word["qc"]["spots"] == slides["qc"]["spots"] == 0


def _checked(tmp_path, name):
    result = convert(tmp_path / name, Settings(runtime_dir=tmp_path / "rt"))
    return result["markdown"], result["qc"]


def test_character_references_typed_into_a_cell_are_not_differences(tmp_path):
    """웹에서 내보낸 통합문서에는 '&nbsp;'가 글자로 들어 있다."""
    def fill(sheet):
        for row in (["제품", "적응증"], ["A정", "Treatment of&nbsp;adults &amp; children"], ["B정", "Pain&nbsp;relief"]):
            sheet.append(row)
    assert workbook(tmp_path, fill)["qc"]["spots"] == 0


def test_the_same_title_over_two_print_areas_is_found_in_both(tmp_path):
    """좌우 두 쪽으로 인쇄하는 통계표는 같은 제목과 단위를 옆 표 위에도 적는다."""
    def fill(sheet):
        sheet["A1"] = sheet["G1"] = "1.1. 전국가구 가계수지 추이"
        sheet["D3"] = sheet["J3"] = "(단위: 천원)"
        for left in (1, 7):
            for row, values in enumerate([["구분", "소득", "지출", "흑자"], ["2025", 5065, 3876, 1189], ["2026", 5295, 3993, 1302]], start=4):
                for column, value in enumerate(values):
                    sheet.cell(row, left + column, value)
    result = workbook(tmp_path, fill)
    assert result["markdown"].count("1.1. 전국가구 가계수지 추이") == 2 and result["qc"]["spots"] == 0


def test_a_value_left_under_a_merged_cell_is_not_shown(tmp_path):
    """병합한 칸 아래에 남은 값은 화면에 보이지 않는다."""
    import zipfile
    def fill(sheet):
        for row in (["구분", "교통 운송"], ["", "교통"], ["2025", 340], ["2026", 338]):
            sheet.append(row)
    workbook(tmp_path, fill)
    merged = tmp_path / "병합.xlsx"
    with zipfile.ZipFile(tmp_path / "통계.xlsx") as before, zipfile.ZipFile(merged, "w") as after:
        for item in before.namelist():
            data = before.read(item)
            if item.endswith("sheet1.xml"):
                data = data.replace(b"</sheetData>", b'</sheetData><mergeCells count="1"><mergeCell ref="B1:B2"/></mergeCells>')
            after.writestr(item, data)
    markdown, qc = _checked(tmp_path, "병합.xlsx")
    assert "| 교통 |" not in markdown and qc["spots"] == 0


def test_a_table_in_the_page_header_is_found_in_the_supplement(tmp_path):
    pytest.importorskip("docling")
    from docx import Document
    document = Document()
    document.add_paragraph("이 절차서는 문서 관리 방법을 정한다. 모든 부서가 따른다.")
    header = document.sections[0].header
    table = header.add_table(3, 3, 5000000)
    for row, values in enumerate([["품질보증부", "문서번호:", "P38A1"], ["", "개정:", "V1"], ["", "시행일:", "2025-09-19"]]):
        for column, value in enumerate(values):
            table.cell(row, column).text = value
    document.save(tmp_path / "절차서.docx")
    markdown, qc = _checked(tmp_path, "절차서.docx")
    assert "문서번호:" in markdown and qc["spots"] == 0


def test_a_two_digit_number_with_a_hyphen_is_a_list_number():
    from app.verify_rules.normalize import LIST_MARKER
    assert LIST_MARKER.match("- 10- 품질 담당자가 확인한다")["marker"] == "10-"
    assert LIST_MARKER.match("10-20 mg") is None and LIST_MARKER.match("- 5 mg") is None


def test_a_line_repeated_across_a_line_break_is_not_extra(tmp_path):
    """'level contributors'가 앞뒤 줄에 걸친 글에서도 이어져 보일 때, 그 글만 있는 줄과 먼저 짝짓는다."""
    pytest.importorskip("docling")
    from pptx import Presentation
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    for place, text in ((1, "2) Identify the first\nlevel contributors"), (3, "4) Identify second\nlevel contributors"), (2, "5) Link second level\ncontributors by logic gates")):
        slide.shapes.add_textbox(914400, 914400 * place, 5486400, 800000).text_frame.text = text
    deck.save(tmp_path / "단계.pptx")
    assert _checked(tmp_path, "단계.pptx")[1]["spots"] == 0


def test_a_sheet_header_without_a_place_does_not_make_the_check_partial(tmp_path):
    def fill(sheet):
        sheet.oddHeader.center.text = "공급 부족 현황"
        for row in (["품목", "상태"], ["A정", "해소"], ["B정", "진행"]):
            sheet.append(row)
    result = workbook(tmp_path, fill)
    assert "unlocated" not in str(result["qc"])


def _requirement(inner_right):
    """요구사항표의 '세부내용' 칸에 머리글을 칠한 작은 표가 든 쪽. inner_right: 안쪽 표의 오른쪽 끝(바깥 표는 420)."""
    page = Page().box(60, 80, 420, 260).line(150, 80, 150, 260).line(105, 120, 105, 260)
    page.line(60, 100, 420, 100).line(60, 120, 420, 120).line(105, 140, 420, 140)
    for x, y, text in ((66, 94, "번호"), (156, 94, "ECR-034"), (66, 114, "명칭"), (156, 114, "무정전 전원장치"), (66, 200, "상세"), (110, 134, "정의"), (156, 134, "규격"), (110, 200, "내용"),
                       (156, 154, "1) 일반 특성"), (156, 250, "2) 납품 후 점검한다")):
        page.text(x, y, text, 9)
    page.raw("0.85 g").box(160, 162, 250, 180, "f").box(250, 162, inner_right, 180, "f").raw("0 g")
    page.box(160, 162, inner_right, 234).line(250, 162, 250, 234)
    for number, row in enumerate([["구분", "요구 규격"], ["냉각", "강제 공냉식"], ["정격", "100% 연속"], ["전압", "380/220V"]]):
        if number:
            page.line(160, 162 + 18 * number, inner_right, 162 + 18 * number)
        page.text(166, 175 + 18 * number, row[0], 9).text(256, 175 + 18 * number, row[1], 9)
    return page


def test_a_one_row_table_inside_a_cell_is_written_apart(tmp_path):
    """다음 쪽으로 이어지는 안쪽 표의 머리글 한 줄만 칸 안에 남은 쪽."""
    page = Page().table([60, 160, 420], [80, 110, 140, 200], [(0, 0, "Number"), (0, 1, "SFR-002"), (1, 0, "Name"), (1, 1, "Common"), (2, 0, "Detail"), (2, 1, "")])
    page.box(172, 156, 408, 180).line(260, 156, 260, 180).text(180, 172, "Work", 9).text(270, 172, "Contents", 9)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [["Number", "SFR-002"], ["Name", "Common"], ["Detail", "[안쪽 표 1]"], ["Work", "Contents"]] and spots == []


@pytest.mark.parametrize("inner_right", [400, 417])
def test_a_table_inside_a_cell_is_written_after_the_table_it_belongs_to(tmp_path, inner_right):
    """안쪽 표의 머리글 배경이나 바깥 선에 바짝 붙은 테두리 때문에 바깥 표를 잃지 않는다."""
    markdown, spots = read(tmp_path, _requirement(inner_right))
    outer, inner = [["번호", "", "ECR-034"], ["명칭", "", "무정전 전원장치"], ["상세", "정의", "규격"], ["상세", "내용", "1) 일반 특성 [안쪽 표 1] 2) 납품 후 점검한다"]], \
        [["구분", "요구 규격"], ["냉각", "강제 공냉식"], ["정격", "100% 연속"], ["전압", "380/220V"]]
    assert rows(markdown) == [*outer, *inner] and "\n\n[안쪽 표 1]\n\n| 구분 |" in markdown and spots == []


def test_a_run_made_with_the_earlier_reading_is_compared_as_before(tmp_path):
    path = tmp_path / "쪽.pdf"
    path.write_bytes(drawn_pdf(_requirement(400)))
    settings = Settings(runtime_dir=tmp_path / "rt")
    new = {**parse_pdf_text(path, settings).evidence, "policies": {"pdf_tables": "cells", "pdf_aligned_tables": "cells"}}
    assert new["reading"] == 6
    texts = ["\n".join(line.text for line in read_source(path, "PDF", settings, source_dialect("PDF", evidence)).units[0].lines)
             for evidence in (new, {key: value for key, value in new.items() if key != "reading"})]
    assert ["안쪽 표" in text for text in texts] == [True, False]


def _width(text: str) -> float:
    """Helvetica 10pt로 쓴 글의 폭."""
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(drawn_pdf(Page().text(50, 50, text))) as pdf:
        textpage = pdf[0].get_textpage()
        boxes = [textpage.get_charbox(at) for at in range(textpage.count_chars())]
        return max(box[2] for box in boxes) - min(box[0] for box in boxes)


def _columns(page, xs, top, bottom, columns, pitch=14, size=9):
    """한 행짜리 괘선 칸들. columns: 칸마다 (줄 번호, 글) 목록."""
    page.box(xs[0], top, xs[-1], bottom)
    for x in xs[1:-1]:
        page.line(x, top, x, bottom)
    for x, lines in zip(xs, columns):
        for at, text in lines:
            page.text(x + 5, top + 12 + pitch * at, text, size)
    return page


@pytest.mark.parametrize("width", [106, 236], ids=["short", "nearly-full"])
def test_underlined_subheadings_do_not_split_the_row(tmp_path, width):
    """칸 왼쪽 선에 붙여 쓴 소제목의 밑줄은 세로선에 닿아도 표의 가로선이 아니다."""
    title = "Validation of working range" if width == 106 else "Deliberate variation of the parameters and of the conditions"
    page = Page().table([60, 160, 420], [80, 110, 240, 270], [(0, 0, "Item"), (0, 1, "Method"), (1, 0, "Range"), (1, 1, ""), (2, 0, "Accuracy"), (2, 1, "Spiking study")])
    size = 10 * width / _width(title)
    page.text(161.5, 126, title, size).line(161.5, 127.5, 161.5 + width, 127.5).text(162, 142, "Linearity: at least five points", 9)
    page.text(161.5, 176, title, size).line(161.5, 177.5, 161.5 + width, 177.5).text(162, 192, "Limits through a selected method", 9)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [["Item", "Method"], ["Range", f"{title} Linearity: at least five points {title} Limits through a selected method"], ["Accuracy", "Spiking study"]] and spots == []


def test_a_rule_right_under_a_value_still_parts_the_rows(tmp_path):
    """글이 칸을 꽉 채워 가로선과 길이가 거의 같아도 두 세로선을 잇는 선은 표의 선이다."""
    page = Page().table([60, 160, 160 + _width("Deliberate variation") + 2], [80, 100, 120, 140], [(k, c, "") for k in range(3) for c in range(2)])
    for k, name in enumerate(("Range", "Limit", "Other")):
        page.text(64, 98 + 20 * k, name, 10).text(161, 98 + 20 * k, "Deliberate variation", 10)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [[name, "Deliberate variation"] for name in ("Range", "Limit", "Other")] and spots == []


def test_a_period_pushed_over_the_rule_stays_with_its_sentence(tmp_path):
    page = Page().box(60, 80, 420, 100).box(60, 100, 420, 120).box(60, 120, 420, 140).line(170, 80, 170, 140).line(360, 80, 360, 140)
    for k, row in enumerate([("항목", "방법", "비고"), ("현황", "업무수행 현황을 명료하게 제시한다.", "제1호"), ("실적", "주요 실적을 제시한다", "")]):
        page.text(66, 94 + 20 * k, row[0], 10).text(191 if k == 1 else 176, 94 + 20 * k, row[1], 10)
        if row[2]:
            page.text(372, 94 + 20 * k, row[2], 10)
    markdown, _ = read(tmp_path, page)
    assert rows(markdown)[1] == ["현황", "업무수행 현황을 명료하게 제시한다.", "제1호"]


def test_items_written_level_with_their_descriptions_are_rows(tmp_path):
    """가로선 없이 항목 이름과 설명의 첫 줄을 같은 높이에 맞춘 작성 지침."""
    names = [(0, "I. 제안개요"), (4, "II. 업체 일반"), (6, "1. 일반현황과"), (7, "자본금"), (9, "2. 조직 및 인원"), (12, "3. 사업 실적")]
    guide = [(0, "제안의 목적과 범위와 추진 방향을 요약하여"), (1, "기술하여야 한다."), (6, "최근 3년간의 자본금과 매출액을 명료하게"), (7, "제시하여야 한다."), (9, "조직과 인원 현황을 제시한다."),
             (12, "주요 사업 실적을 제시한다.")]
    page = _columns(Page().box(60, 80, 420, 100).text(66, 94, "작성항목", 9).text(180, 94, "작성방법", 9).text(368, 94, "비고", 9), [60, 170, 360, 420], 100, 290,
                    [names, guide, [(6, "제1호"), (7, "제2호"), (12, "제3호")]])
    page.line(170, 80, 170, 100).line(360, 80, 360, 100)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [["작성항목", "작성방법", "비고"], ["I. 제안개요", "제안의 목적과 범위와 추진 방향을 요약하여 기술하여야 한다.", ""], ["II. 업체 일반", "", ""],
                              ["1. 일반현황과 자본금", "최근 3년간의 자본금과 매출액을 명료하게 제시하여야 한다.", "제1호 제2호"], ["2. 조직 및 인원", "조직과 인원 현황을 제시한다.", ""],
                              ["3. 사업 실적", "주요 사업 실적을 제시한다.", "제3호"]] and spots == []


def test_a_grade_written_in_two_lines_beside_two_lists_is_one_row(tmp_path):
    columns = [[(3, "보 통"), (4, "(C급)")], [(0, "1. 자료 관리 소홀"), (1, "가. 책상 위 방치"), (2, "나. 이면지 활용"), (3, "2. 사무실 관리 부실"), (4, "가. 문을 연 채 이동"), (5, "나. 출입 열쇠 방치"), (6, "3. 보호구역 소홀"), (7, "가. 통제 미실시")],
               [(1, "○ 책임자 및 직속"), (2, "감독자 경징계"), (3, "○ 사유서와 경위서"), (4, "징구"), (5, "○ 대상자 특별"), (6, "보안교육 실시")]]
    page = _columns(Page(), [60, 120, 280, 420], 100, 220, columns).box(60, 80, 420, 100).text(66, 94, "구분", 9).text(126, 94, "위규사항", 9).text(290, 94, "기준", 9)
    markdown, spots = read(tmp_path, page)
    assert len(rows(markdown)) == 2 and spots == []


@pytest.mark.parametrize("columns", [
    [[(0, "1. 정보 유출"), (1, "가. 구조 유출"), (2, "나. 목록 유출"), (3, "2. 불법 행위"), (4, "가. 해킹 시도"), (5, "나. 악성코드 유포")], [(0.5, "○ 참여 제한"), (1.6, "○ 책임자 및 직속"), (2.6, "감독자 중징계"), (3.7, "○ 교육 실시")]],
    [[(0, "가. 붙임"), (1, "1) 목차"), (2, "2) 지침"), (3, "3) 기준"), (4, "4) 평가표")], [(0, "나. 별지"), (1, "1) 현황"), (2, "2) 자본금"), (3, "3) 총괄표"), (4, "4) 증명서"), (5, "5) 신청서"), (6, "6) 서약서")]],
])
def test_lists_numbered_on_their_own_in_each_cell_are_one_row(tmp_path, columns):
    markdown, spots = read(tmp_path, _columns(Page(), [60, 240, 420], 100, 210, columns).box(60, 210, 420, 230).text(66, 224, "마감", 9).text(246, 224, "마감", 9))
    assert len(rows(markdown)) == 2 and spots == []


def test_same_bullets_side_by_side_are_still_asked_about(tmp_path):
    """기호만 붙은 두 목록이 줄마다 짝을 이루면 어느 값이 어느 항목의 것인지가 뜻이다."""
    columns = [[(k, f"- {name}") for k, name in enumerate(["온도 점검 결과", "압력 점검 결과", "유량 점검 결과", "습도 점검 결과", "차압 점검 결과"])], [(k, f"- {name}") for k, name in enumerate(["적합 판정", "부적합 판정", "보류 판정", "적합 판정", "적합 판정"])]]
    markdown, spots = read(tmp_path, _columns(Page(), [60, 240, 420], 100, 180, columns).box(60, 180, 420, 200).text(66, 194, "마감", 9).text(246, 194, "마감", 9))
    assert len(rows(markdown)) == 6 or [spot["kind"] for spot in spots] == ["table_layout"]


def test_a_name_written_downwards_is_not_several_rows(tmp_path):
    columns = [[(k, char + " ") for k, char in enumerate("입찰보증금")], [(2, "납부")], [(0.8, "· 보증금율 %"), (2, "· 보증금 원정"), (3.2, "· 납부방법 증권")]]
    markdown, spots = read(tmp_path, _columns(Page(), [60, 85, 160, 420], 100, 180, columns).box(60, 180, 420, 200).text(66, 194, "합계", 9).text(170, 194, "없음", 9))
    assert rows(markdown)[0][:2] == ["입찰보증금", "납부"] and len(rows(markdown)) == 2 and spots == []


def test_a_form_to_be_filled_in_stays_as_lines(tmp_path):
    """이름표와 빈자리뿐인 서명란은 표가 아니다. 사이에 낀 안내문도 잘리지 않는다."""
    page = Page().text(60, 100, "년    월    일", 10)
    for k, (left, middle, name, right) in enumerate([("서약자", "업", "체 명:", ""), ("(대표자)", "사", "업자번호:", ""), ("", "직", "위:", ""), ("", "성", "명:", "(서명)"), (None,) * 4,
                                                     ("서약집행자", "소", "속:", ""), ("(사업총괄)", "직", "위:", ""), ("", "성", "명:", "(서명)"), ("", "연", "락 처:", "")]):
        y = 130 + 18 * k
        if left is None:
            page.text(60, y, "* 개인정보는 본 사업 이외의 용도로는 사용하지 않습니다. 동의 □", 10)
            continue
        for x, text in ((60, left), (160, middle), (200, name), (340, right)):
            if text:
                page.text(x, y, text, 10)
    markdown, spots = read(tmp_path, page)
    assert "|" not in markdown and "* 개인정보는 본 사업 이외의 용도로는 사용하지 않습니다. 동의 □" in markdown and spots == []


def test_the_same_parts_in_every_row_of_a_cell_are_not_two_columns(tmp_path):
    """'과 장 / 이름 / (전화)'처럼 행마다 빠짐없이 같은 차례로 적은 칸과, 기간을 채워 넣는 빈칸."""
    page = Page()
    for k, (name, phone) in enumerate([("홍길동", "(042-481-0001)"), ("김하나", "(042-481-0002)"), ("이두리", "(042-481-0003)")]):
        top = 80 + 20 * k
        page.box(60, top, 420, top + 20).line(130, top, 130, top + 20).line(300, top, 300, top + 20)
        page.text(66, top + 14, "담당자", 9).text(136, top + 14, "사무관", 9).text(180, top + 14, name, 9).text(225, top + 14, phone, 9)
        page.text(306, top + 14, ".", 9).text(320, top + 14, ".", 9).text(334, top + 14, ".부터", 9).text(370, top + 14, ".", 9).text(384, top + 14, ".까지", 9)
    assert read(tmp_path, page)[1] == []


def test_the_inner_table_keeps_no_name_when_the_outer_cell_is_all_there_is(tmp_path):
    page = Page().line(60, 80, 420, 80).line(60, 200, 420, 200).line(100, 80, 100, 200).line(150, 80, 150, 200).box(160, 90, 410, 190).line(240, 90, 240, 190)
    for k, (name, text) in enumerate([("업무", "내용"), ("기초", "코드를 관리한다"), ("권한", "사용자를 관리한다"), ("배치", "작업을 조회한다")]):
        page.line(160, 90 + 25 * k, 410, 90 + 25 * k).text(166, 107 + 25 * k, name, 9).text(246, 107 + 25 * k, text, 9)
    markdown, _ = read(tmp_path, page)
    assert rows(markdown)[0] == ["업무", "내용"] and "안쪽 표" not in markdown


def _stacked_dot(page, x, y):
    """짧은 가로획을 쌓아 그린 가운뎃점."""
    for step in range(22):
        page.raw(f"0.06 w {x} {page.height - y + 0.06 * step} m {x + 1.4} {page.height - y + 0.06 * step} l S")
    return page


def test_a_middle_dot_drawn_with_strokes_is_read(tmp_path):
    """한글 프로그램이 만든 PDF는 가운뎃점을 글자가 아니라 짧은 획 여러 개로 그린다."""
    page = Page().text(60, 100, "가정용품", 12).text(112, 100, "가사서비스 증가", 12)
    _stacked_dot(page, 109, 96)
    _stacked_dot(page, 40, 96)                  # 글 사이가 아닌 곳의 점
    page.box(60, 130, 300, 150).box(60, 150, 300, 170).line(180, 130, 180, 170)
    page.text(66, 144, "음식", 10).text(92, 144, "숙박", 10).text(190, 144, "3.5", 10).text(66, 164, "교육", 10).text(190, 164, "2.4", 10)
    _stacked_dot(page, 88.5, 140.5)
    markdown, spots = read(tmp_path, page)
    assert markdown.startswith("가정용품·가사서비스 증가") and rows(markdown)[0] == ["음식·숙박", "3.5"] and markdown.count("·") == 2 and spots == []


def test_cells_holding_only_a_space_do_not_hide_the_header(tmp_path):
    """머리글과 값 사이의 빈 행 몇 칸에 공백 글자만 든 통계표."""
    def fill(sheet):
        for cell, value in {"B5": "전  체", "C5": "비임금", "G5": "임금근로자", "B6": "취업자", "D6": "고용원", "E6": "무급가족", "H6": "상용", "I6": "임시", "D7": "자영업자", "E7": "종사자",
                            "I7": " ", "B8": " ", "B9": " ", "D10": " ", "E10": " "}.items():
            sheet[cell] = value
        for number in range(4):
            sheet.cell(11 + number, 1, str(2021 + number))
            for column in range(2, 10):
                sheet.cell(11 + number, column, 100 * number + column + 0.5)
    result = workbook(tmp_path, fill)
    table = [line for line in result["markdown"].split("\n") if line.startswith("|")]
    assert len(table) == 1 + 3 + 4 and "임금근로자" in table[0] and "2024" in table[-1] and result["qc"]["spots"] == 0


def test_a_title_left_alone_in_a_wide_row_is_a_paragraph(tmp_path):
    def fill(sheet):
        sheet["B1"] = "1.1. 전국가구 가계수지 추이"
        sheet.merge_cells("B1:E1")
        sheet.merge_cells("F1:F2")
        for row, values in enumerate([["구분", "소득", "지출", "흑자"], ["2025", 5065, 3876, 1189], ["2026", 5295, 3993, 1302]], start=4):
            for column, value in enumerate(values, start=1):
                sheet.cell(row, column, value)
    result = workbook(tmp_path, fill)
    assert "\n\n1.1. 전국가구 가계수지 추이\n\n" in result["markdown"] and "| 1.1." not in result["markdown"] and result["qc"]["spots"] == 0


def test_shaded_paragraphs_inside_a_shaded_cell_are_not_a_drawing(tmp_path):
    """Word는 칸 배경 위에 문단의 줄마다 음영을 한 번 더 칠한다."""
    page = Page().raw("0.85 g").box(62, 82, 158, 118, "f").box(162, 82, 318, 118, "f").box(322, 82, 518, 118, "f")
    for left, right in ((68, 152), (168, 312), (328, 512)):
        page.box(left, 87, right, 101, "f").box(left, 101, right, 114, "f")
    page.raw("0 g").box(60, 80, 520, 120).box(60, 120, 520, 170).box(60, 170, 520, 230).line(160, 80, 160, 230).line(320, 80, 320, 230)
    for x, y, lines in ((68, 97, ["Component"]), (168, 97, ["Step 1 contents", "of protocol"]), (328, 97, ["Step 2 contents"]), (68, 134, ["Overall", "(Scope and", "Limitations)"]),
                        (168, 134, ["Defined scope and limitations"]), (328, 134, ["Demonstrate requirements of scope", "met, including process changes"]), (68, 184, ["QRM"]),
                        (168, 184, ["Description of the program", "and approach to site transfer", "risk assessment"]), (328, 184, ["Documented risk control strategy", "and executed summary"])):
        for k, text in enumerate(lines):
            page.text(x, y + 12 * k, text, 9)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [["Component", "Step 1 contents of protocol", "Step 2 contents"], ["Overall (Scope and Limitations)", "Defined scope and limitations", "Demonstrate requirements of scope met, including process changes"],
                              ["QRM", "Description of the program and approach to site transfer risk assessment", "Documented risk control strategy and executed summary"]] and spots == []


@pytest.mark.parametrize("paint, gap, expected", [("S", 6, True), ("f", 6, True), ("f", 0, False)])
def test_only_shades_painted_without_a_gap_are_one_background(paint, gap, expected):
    """칸 안의 도형: 테두리가 있거나 서로 떨어져 있으면 그림이고, 테두리 없이 맞붙은 음영은 배경이다."""
    from app.pdf_rulings import collect, drawing, grids
    import pypdfium2
    page = Page().box(60, 80, 420, 120).box(60, 120, 420, 240).line(180, 80, 180, 240)
    for k in range(2):
        page.box(200, 130 + k * (30 + gap), 400, 160 + k * (30 + gap), paint)
    found = collect(pypdfium2.PdfDocument(drawn_pdf(page))[0], lambda x, y: (x, -y))
    whole = max(grids(found), key=lambda grid: grid.ys[-1] - grid.ys[0])
    assert drawing(whole, found.boxes, found.shaded) is expected


def test_a_symbol_font_without_its_name_is_recognised_by_a_plain_sign(tmp_path):
    """다시 저장하며 글꼴 이름을 잃은 Symbol 글꼴: 모양으로 알아볼 수 있는 글자 하나('=')가 표를 정하면 μ·≥도 읽는다."""
    from app.pdf_layers import symbol_table
    from PIL import Image, ImageDraw
    equals, arrow = Image.new("L", (80, 60), 255), Image.new("L", (80, 60), 255)
    ImageDraw.Draw(equals).rectangle((8, 16, 72, 22), fill=0)
    ImageDraw.Draw(equals).rectangle((8, 38, 72, 44), fill=0)
    ImageDraw.Draw(arrow).line((8, 30, 72, 30, 50, 12), fill=0, width=5)
    assert symbol_table({0xF03D: equals, 0xF06D: arrow}) == "symbol"
    assert symbol_table({0xF077: _glyph("◆")}) == "wingdings"
    assert symbol_table({0xF06D: arrow}) is None and symbol_table({0xF03D: _glyph("letter")}) is None


def _formula(page, x, y):
    """분자·분모·기호를 따로 그린 식: Recovery(%) = (found amount)/(added amount) x 100."""
    page.text(x, y, "Recovery(%)", 10).text(x + 62, y, "==", 10).line(x + 78, y - 3, x + 150, y - 3)
    page.text(x + 80, y - 7, "found amount", 10).text(x + 80, y + 8, "added amount", 10).text(x + 154, y, "x 100", 10)


def test_a_fraction_drawn_with_a_bar_is_one_line(tmp_path):
    """분자·분모를 가로 막대 위아래에 따로 그린 식은 저장 순서로는 'found amount added amount Recovery'로 흩어진다."""
    page = Page().text(60, 100, "The recovery is calculated as follows.", 10)
    _formula(page, 60, 140)
    page.text(60, 180, "It should be within the limits.", 10)
    lines = [line for line in parsed(tmp_path, page).markdown.split("\n") if line.strip()]
    assert lines == ["The recovery is calculated as follows.", "Recovery(%) == (found amount)/(added amount) x 100", "It should be within the limits."]


def test_a_fraction_inside_a_table_cell_is_one_line(tmp_path):
    page = Page().box(50, 80, 420, 100).box(50, 100, 420, 160).box(50, 160, 420, 180).line(150, 80, 150, 180)
    for y, row in ((94, ("Item", "Method")), (134, ("Recovery", "")), (174, ("Range", "80-120%"))):
        page.text(56, y, row[0], 10)
        if row[1]:
            page.text(156, y, row[1], 10)
    _formula(page, 160, 134)
    assert rows(parsed(tmp_path, page).markdown)[1] == ["Recovery", "Recovery(%) == (found amount)/(added amount) x 100"]


def _lines(tmp_path, page):
    return [line for line in parsed(tmp_path, page).markdown.split("\n") if line.strip()]


def _path(page, *points, width=0.6):
    """꺾은선. 점은 왼쪽 위 기준."""
    (x, y), *rest = points
    return page.raw(f"{width} w {x} {page.height - y} m " + " ".join(f"{a} {page.height - b} l" for a, b in rest) + " S")


def test_an_underlined_numerator_over_a_centred_line_is_a_fraction(tmp_path):
    """Word에서 밑줄로 그린 분수: 분자는 '='과 같은 줄이고, 분모는 다음 줄 가운데에 있다."""
    page = Page().text(40, 100, "Continuous dosing ==", 10).text(170, 100, "0.9 mg x 5 d/wk", 10).line(170, 101.5, 243, 101.5).text(182, 114, "24 h x 7 d", 10)
    page.text(256, 100, "==", 10).text(272, 100, "0.16 mg", 10).line(272, 101.5, 307, 101.5).text(274, 114, "1000 L", 10).text(320, 100, "== 0.00016 mg/L", 10)
    page.text(60, 150, "The value is used below.", 10).text(60, 200, "Total ==", 10).text(110, 200, "1,200 won", 10).line(110, 201.5, 153, 201.5).text(112, 214, "(no tax)", 10)
    assert _lines(tmp_path, page)[:2] == ["Continuous dosing == (0.9 mg x 5 d/wk)/(24 h x 7 d) == (0.16 mg)/(1000 L) == 0.00016 mg/L", "The value is used below."]


@pytest.mark.parametrize("below", ["aside", "none"])
def test_an_underlined_numerator_without_its_denominator_is_asked_about(tmp_path, below):
    """분모가 막대에서 비켜 놓였거나(어느 글의 분모인지 정할 수 없다) 다음 쪽으로 넘어간 분수."""
    page = Page().text(60, 100, "Daily dose ==", 10).text(140, 100, "0.5 mg x 2 L", 10).line(140, 101.5, 196, 101.5).text(204, 100, "== 1.0 mg", 10)
    if below == "aside":
        page.text(180, 114, "1000 L per kg", 10)
    assert [spot["kind"] for spot in read(tmp_path, page)[1]] == ["formula_layout"]


def test_a_fraction_after_a_multiplication_sign_is_one_line(tmp_path):
    """'×(' 뒤의 분수. 막대가 글보다 길고, 곱하는 이름은 두 줄로 접혀 가운데에 놓였다."""
    page = Page().text(60, 100, "평점 ＝", 10).text(110, 94, "입찰가격평가", 10).text(120, 106, "배점한도", 10).text(188, 100, "×（", 10)
    page.line(204, 96, 300, 96).text(222, 92, "최저입찰가격", 10).text(222, 107, "해당입찰가격", 10).text(302, 100, "）＋２", 10)
    assert _lines(tmp_path, page) == ["평점 ＝ 입찰가격평가 배점한도 ×（(최저입찰가격)/(해당입찰가격)）＋２"]


@pytest.mark.parametrize("whole", [True, False])
def test_a_root_drawn_with_lines_is_not_lost(tmp_path, whole):
    """근호를 꺾은선으로 그린 식: 글자만 읽으면 '소득 / 가구원수'가 되어 뜻이 바뀐다."""
    page = Page().text(40, 100, "시장소득", 10).text(80, 96, "①②", 5).text(92, 100, "－지출 ／", 10).text(150, 100, "가구원수", 10).text(196, 100, "이다", 10)
    corner, top, end = (144, 101), (147, 90), (191, 90)
    _path(page, (141, 96), corner)
    _path(page, corner, top, end) if whole else _path(_path(page, corner, top), top, end)
    assert _lines(tmp_path, page) == ["시장소득①② －지출 ／ √(가구원수) 이다"]


def test_a_root_sign_with_a_drawn_bar_covers_what_is_under_the_bar(tmp_path):
    """Word는 √를 글자로, 그 위의 가로줄을 선으로 그린다. 줄이 덮은 글까지가 근호 안이다."""
    page = Page().text(60, 100, "표준오차 ＝√", 10).line(120, 91, 172, 91).text(122, 100, "분산＋편차", 10).text(176, 100, "×２", 10)
    page.text(60, 140, "해당란에 √표", 10)
    page.text(60, 200, "편차 ＝√", 24).line(156, 174, 240, 174).line(160, 190, 236, 190).text(170, 186, "제곱의 합", 10).text(175, 201, "시료 수", 10)
    assert _lines(tmp_path, page) == ["표준오차 ＝√(분산＋편차) ×２", "해당란에 √표", "편차 ＝√((제곱의 합)/(시료 수))"]


def test_a_root_over_a_fraction_and_a_fraction_in_a_fraction(tmp_path):
    page = Page().text(60, 120, "SD ==", 10)
    _path(page, (92, 118), (96, 134), (100, 102), (190, 102))
    page.line(106, 117, 184, 117).text(110, 113, "sum of squares", 10).text(125, 128, "n - 1 runs", 10)
    page.text(60, 200, "Rate ==", 10).line(100, 197, 190, 197).text(110, 193, "total amount", 10)
    page.line(115, 212, 175, 212).text(118, 208, "mass kg", 10).text(118, 223, "volume L", 10)
    assert _lines(tmp_path, page) == ["SD == √((sum of squares)/(n - 1 runs))", "Rate == (total amount)/((mass kg)/(volume L))"]


def test_a_formula_that_cannot_be_put_on_one_line_is_left_to_a_person(tmp_path):
    """분자가 두 줄인 분수: 두 줄이 이어지는 글인지 자리로 정할 수 없다."""
    page = Page().text(60, 100, "The result is calculated as follows.", 10).text(60, 150, "Result ==", 10).line(110, 147, 200, 147)
    page.text(112, 131, "found amount", 10).text(112, 143, "blank amount", 10).text(112, 158, "added amount", 10)
    assert [spot["kind"] for spot in read(tmp_path, page)[1]] == ["formula_layout"]


@pytest.mark.parametrize("draw", ["path", "glyph"])
def test_a_matrix_is_left_to_a_person(tmp_path, draw):
    page = Page().text(60, 120, "A ==", 10)
    if draw == "path":
        _path(page, (96, 100), (90, 100), (90, 138), (96, 138))
        _path(page, (154, 100), (160, 100), (160, 138), (154, 138))
    else:
        page.text(84, 132, "((", 38).text(150, 132, "))", 38)
    for y, row in ((112, ("a11", "a12")), (130, ("a21", "a22"))):
        page.text(112, y, row[0], 10).text(134, y, row[1], 10)
    assert "formula_layout" in [spot["kind"] for spot in read(tmp_path, page, also={"drawn_missing", "not_drawn"})[1]]        # 흩어진 조각은 화면의 글과도 다르다


def test_underlines_and_table_rules_are_not_fractions(tmp_path):
    """밑줄 친 소제목과 그 아래 본문, 밑줄 친 값 아래의 긴 문장, 머리글 묶음 아래의 선, 대각선을 그은 칸."""
    page = Page().text(60, 100, "Aseptic preparation", 10).line(60, 101.5, 152, 101.5).text(60, 114, "The handling of sterile product in a controlled area.", 10)
    page.text(60, 150, "Total ==", 10).text(102, 150, "1,200", 10).line(102, 151.5, 128, 151.5).text(60, 164, "The amount above is paid within thirty days.", 10)
    page.text(60, 206, "Item (kg)", 10).text(150, 200, "Amount by year", 10).line(140, 204, 240, 204).text(145, 215, "2024", 10).text(205, 215, "2025", 10)
    page.box(60, 240, 200, 262).line(130, 240, 130, 262).line(110, 262, 130, 240).text(140, 255, "Checked", 10)
    result = parsed(tmp_path, page).markdown
    assert ")/(" not in result and "√" not in result
    assert "formula_layout" not in [spot["kind"] for spot in read(tmp_path, page)[1]]


def test_limits_of_a_sum_are_written_beside_it():
    from app.pdf_equation import flatten
    from app.pdf_glyphs import Glyph
    def put(at, text, x, base, size):
        return [(at + k, char, Glyph(at + k, char, x + 0.5 * size * k, base - 0.7 * size, x + 0.5 * size * (k + 1), base, size, True)) for k, char in enumerate(text)]
    lines = [put(0, "N", 105, 84, 8), [*put(10, "\uf0e5", 100, 103, 20)], put(20, "g", 60, 100, 13), put(25, "day", 74, 100, 13), put(30, "CM", 116, 100, 13), put(40, "k=1", 101, 113, 8), put(50, "next", 60, 126, 11)]
    flat, _, left = flatten(lines, list(range(7)), [], [], {10: "∑"}, [[(73, 90), (67.5, 104)]])         # '/'는 선으로 그렸다
    assert [entry[1] for entry in flat[0]] == ["g/day ∑_{k=1}^{N} CM"] and "".join(char for _, char, _ in flat[1]) == "next" and left == []


def test_numbered_descriptions_without_rules_are_rows(tmp_path):
    """선 없는 '번호와 이름 · 설명' 표: 설명이 여러 줄이고 이름도 줄이 바뀐다. 한 설명은 문단이 둘이다."""
    page = Page().text(80, 90, "Section Number", 11).text(236, 90, "General overview", 11)
    items = [("1.", ["Scope"], ["Includes additional areas where the general", "principles of the annex can be applied."]), ("2.", ["Principle"], ["General principles as applied to the", "manufacture of products."]),
             ("3.", ["Pharmaceutical Quality", "System (PQS)"], ["Highlights the specific requirements of the", "system when applied to sterile products."]), ("4.", ["Premises"], ["General guidance regarding the needs for the", "design of premises and the use of barriers."]),
             ("5.", ["Equipment"], ["General guidance on the design of systems."]), ("6.", ["Environmental process", "monitoring"], ["This section differs from guidance given in", "section four and applies to routine control.", None, "The section also gives guidance on the need", "for simulations."]),
             ("7.", ["Glossary"], ["Explanation of specific terminology."])]
    y = 116
    for number, name, lines in items:
        page.text(85, y, number, 11)
        for k, text in enumerate(name):
            page.text(103, y + 14.5 * k, text, 11)
        for text in lines:
            if text:
                page.text(236, y, text, 11)
            y += 12.6 if text else 10
        y += 12
    markdown, spots = read(tmp_path, page)
    found = rows(markdown)
    assert found[0] == ["Section Number", "General overview"] and found[3] == ["3. Pharmaceutical Quality System (PQS)", "Highlights the specific requirements of the system when applied to sterile products."]
    assert found[6][1].endswith("routine control. The section also gives guidance on the need for simulations.") and len(found) == 8 and spots == []


@pytest.mark.parametrize("lines", [
    [[(88, "*"), (106, "sufficient"), (160, "chemical"), (249, "information"), (316, "about"), (351, "the"), (373, "drug,"), (406, "including"), (460, "higher")],
     [(106, "structure,"), (161, "can"), (184, "be"), (200, "thoroughly"), (260, "established"), (322, "by"), (339, "such"), (367, "chemical"), (454, "methods,")],
     [(106, "relevant"), (152, "correlation"), (211, "to"), (224, "biologic"), (265, "activity"), (307, "demonstrated;"), (383, "and")],
     [(88, "*"), (106, "there"), (137, "exists"), (169, "a"), (178, "well-established"), (264, "manufacturing"), (344, "history.")]],
    [[(51, "12.4"), (79, "In"), (92, "addition,"), (135, "an"), (149, "appropriate"), (207, "degree"), (242, "of"), (255, "end-to-end")],
     [(79, "the"), (97, "system"), (134, "should"), (168, "be"), (182, "conducted"), (232, "to"), (244, "verify"), (275, "the")],
     [(79, "when"), (107, "system"), (142, "components"), (201, "are"), (218, "integrated"), (268, "in")],
     [(51, "12.5"), (79, "deployed"), (124, "in"), (136, "the"), (152, "production"), (204, "environment.")]],
    [[(72, "(5)"), (108, "establish"), (154, "the"), (172, "corrective"), (224, "action"), (257, "to"), (271, "be"), (286, "taken"), (330, "when"), (360, "monitoring")],
     [(72, "control"), (109, "points"), (141, "are"), (159, "not"), (177, "in a state of control;")], [(72, "(6)"), (108, "establish"), (153, "system"), (189, "to"), (202, "verify")],
     [(72, "(7)"), (108, "establish"), (153, "a"), (161, "record-keeping system.")]],
    [[(89, "*"), (107, "Extent"), (140, "of"), (153, "the"), (170, "change")], [(125, "*"), (142, "Change of one parameter outside the range;")], [(125, "*"), (142, "Change of the procedure within existing")],
     [(142, "performance characteristics and criteria;")], [(125, "*"), (142, "Change to a new procedure using another one.")]]])
def test_a_list_with_wide_word_spacing_is_not_a_table(tmp_path, lines):
    """양쪽 맞춤으로 낱말 사이가 벌어진 글머리·번호 목록을 열로 읽지 않는다."""
    page = Page()
    for k, words in enumerate(lines):
        for x, text in words:
            page.raw(f"BT /F1 11 Tf 1 0 0 1 {x} {742 - 13.3 * k:.1f} Tm (\\267) Tj ET") if text == "*" else page.text(x, 100 + 13.3 * k, text, 11)
    markdown, spots = read(tmp_path, page)
    assert "|" not in markdown and spots == []


def test_a_space_narrowed_by_a_slanted_letter_is_kept_in_an_aligned_table():
    """기울임 글꼴의 'f' 상자가 뒤 공백을 거의 다 덮어 글자 사이의 틈으로는 띄어쓰기를 알 수 없다. 공백은 글자로 저장되어 있다."""
    from app.pdf_glyphs import Glyph, Writer
    placed = [Glyph(0, "o", 10, 0, 16, 7, 10, True), Glyph(1, "f", 14, 0, 21.4, 7, 10, True), Glyph(2, " ", 19, 0, 22, 7, 10, True), Glyph(3, "t", 22, 0, 26, 7, 10, True), Glyph(4, "o", 26, 0, 32, 7, 10, True)]
    writer = Writer({}, [[(glyph.index, glyph.text, glyph) for glyph in placed]])
    assert writer.line([glyph for glyph in placed if glyph.text != " "]) == writer.line(placed) == "of to"


def test_wrapped_values_beside_single_values_are_one_row(tmp_path):
    """같은 글('Not predetermined')이 두 줄로 접힌 칸들과 한 줄짜리 값이 나란한 행, 문단이 든 칸이 나란한 행."""
    page = Page()
    xs = [60, 120, 200, 290, 380, 470]
    for y0, y1 in ((80, 100), (100, 120), (120, 150)):
        page.box(60, y0, 470, y1)
    for x in xs[1:-1]:
        page.line(x, 80, x, 150)
    for y, row in ((94, ["Grade", "at rest", "in use", "at rest", "in use"]), (114, ["C", "352 000", "3 520 000", "2 930", "29 300"]), (134, ["D", "3 520 000", "Not", "29 300", "Not"]), (145, ["", "", "predetermined", "", "predetermined"])):
        for x, text in zip(xs, row):
            if text:
                page.text(x + 6, y, text, 9)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown)[-1] == ["D", "3 520 000", "Not predetermined", "29 300", "Not predetermined"] and spots == []
    prose = _columns(Page(), [60, 160, 300, 440], 100, 230, [[(0, "Change of the"), (1, "principle")],
                                                           [(0, "Full validation of new"), (1, "procedure"), (2.4, "And"), (3.8, "Comparative analysis of"), (4.8, "representative samples")],
                                                           [(0, "Analytical procedure"), (1, "attributes are met"), (2, "after change"), (3.4, "And"), (4.8, "Results are comparable"), (5.8, "after change or are"), (6.8, "acceptable")]])
    prose.box(60, 80, 440, 100).text(66, 94, "Risk", 9).text(166, 94, "Strategy", 9).text(306, 94, "Evidence", 9)
    markdown, spots = read(tmp_path, prose)
    assert len(rows(markdown)) == 2 and spots == []


def test_several_names_beside_paragraphs_are_still_left_to_a_person(tmp_path):
    """목차 이름이 여럿인 칸 옆의 작성 방법: 어느 줄이 어느 이름의 것인지 자리로 정할 수 없다."""
    names = [(0, "가. 일반 현황"), (1, "나. 조직인원 및 재무현황"), (2, "다. 주요사업 내용"), (3, "라. 유사 사업 실적")]
    ways = [(0, "일반현황 및 연혁, 조직 및 인원현황"), (1, "자본금 및 매출액(최근 3년간)"), (2, "주요사업실적(최근 3년간)"), (3, "사업 실적 증명서")]
    page = _columns(Page(), [60, 180, 320, 520], 100, 160, [[(1.5, "2. 업체 현황")], names, ways], pitch=12)
    page.box(60, 80, 520, 100).text(66, 94, "작성항목", 9).text(186, 94, "세부 목차", 9).text(326, 94, "비고", 9)
    assert [spot["severity"] for spot in read(tmp_path, page)[1]] == ["high"]


def test_a_bullet_apart_from_its_text_is_not_a_column(tmp_path):
    page = Page()
    for k, text in enumerate(["Filling of products, when unusually at risk.", "Preparation of solutions, when at risk.", "Preparation of components for filling."]):
        page.box(60, 80 + 20 * k, 420, 100 + 20 * k).line(130, 80 + 20 * k, 130, 100 + 20 * k).text(70, 94 + 20 * k, f"Grade {'ACD'[k]}", 9).text(136, 94 + 20 * k, "-", 9).text(160, 94 + 20 * k, text, 9)
    assert read(tmp_path, page)[1] == []


def _overlaid(alpha, blend=""):
    """글 위에 나중에 겹쳐 그린 그림 한 장(투명도 alpha 0~255)이나 섞기 방식(blend)을 준 사각형."""
    from tests.pdf_fixtures import _file
    if blend:
        content = f"BT /F1 12 Tf 40 150 Td (Certificate of tax payment) Tj ET /G1 gs 1 1 0 rg 30 140 220 30 re f"
    else:
        content = "BT /F1 12 Tf 40 150 Td (Certificate of tax payment) Tj ET q 220 0 0 60 30 120 cm /Im1 Do Q"
    pixel = bytes([alpha]) * 16
    return _file([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                  b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Resources << /Font << /F1 4 0 R >> /XObject << /Im1 6 0 R >> /ExtGState << /G1 << /BM /%s >> >> >> /Contents 5 0 R >>" % (blend or "Normal").encode(),
                  b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", b"<< /Length %d >>\nstream\n" % len(content) + content.encode() + b"\nendstream",
                  b"<< /Type /XObject /Subtype /Image /Width 4 /Height 4 /ColorSpace /DeviceGray /BitsPerComponent 8 /SMask 7 0 R /Length 16 >>\nstream\n" + b"\xc8" * 16 + b"\nendstream",
                  b"<< /Type /XObject /Subtype /Image /Width 4 /Height 4 /ColorSpace /DeviceGray /BitsPerComponent 8 /Length 16 >>\nstream\n" + pixel + b"\nendstream"])


@pytest.mark.parametrize("alpha, blend, seen", [(50, "", True), (255, "", False), (255, "Multiply", True), (255, "Normal", False)])
def test_text_under_a_see_through_watermark_is_not_covered(tmp_path, alpha, blend, seen):
    """반투명 워터마크와 형광펜(곱하기로 섞는 사각형)은 글 위에 그려도 글이 보인다."""
    path = tmp_path / "쪽.pdf"
    path.write_bytes(_overlaid(alpha, blend))
    settings = Settings(runtime_dir=tmp_path / "rt")
    try:
        shown = parse_pdf_text(path, settings).markdown
    except Exception as error:  # noqa: BLE001 — 글이 모두 가렸으면 읽을 글자가 없다는 오류
        shown = str(error)
    assert ("Certificate of tax payment" in shown) is seen


def test_reading_a_watermark_does_not_print_an_unsafe_close_warning(tmp_path, caplog):
    path = tmp_path / "쪽.pdf"
    path.write_bytes(_overlaid(50, ""))
    parse_pdf_text(path, Settings(runtime_dir=tmp_path / "rt"))
    assert "Explicitly closing" not in caplog.text


def _picture_of_text(page, x, y, wide, tall=11, words=True):
    """한 줄의 글을 통째로 그림으로 넣은 것. 글자 획이 세로로 되풀이된다."""
    columns = int(wide)
    row = "".join("00" if words and k % 5 in (1, 3) else "FF" if words else "80" for k in range(columns))
    return page.raw(f"q {wide} 0 0 {tall} {x} {page.height - y - 2} cm BI /W {columns} /H 1 /BPC 8 /CS /G /F /AHx ID {row}> EI Q")


@pytest.mark.parametrize("words", [True, False])
def test_a_line_drawn_as_one_long_picture_is_missing_text(tmp_path, words):
    """한글 문서의 안내 문구가 줄째 그림으로 바뀌고 기호와 쉼표만 글자로 남은 PDF. 그림이 한둘뿐이어도 알린다."""
    page = Page().text(60, 100, "세부내용을 작성한다", 10).text(60, 124, "※※", 10)
    _picture_of_text(page, 82, 124, 246, words=words)
    page.text(332, 124, ", ", 10).text(60, 160, "기존 사항과 개선 사항", 10)
    assert any("그림으로 그려진" in warning for warning in parsed(tmp_path, page).warnings) is words


def test_a_letter_standing_on_the_picture_of_a_line_does_not_hide_the_picture(tmp_path):
    """그림으로 바뀐 줄의 괄호 하나만 글자로 남아 그림 끝에 겹친다."""
    page = Page().text(60, 100, "증빙 자료를 붙인다", 10).text(60, 124, "※", 10)
    _picture_of_text(page, 82, 124, 246)
    page.text(318, 124, "( x)", 10).text(60, 160, "기존 사항과 개선 사항", 10)
    assert any("그림으로 그려진" in warning for warning in parsed(tmp_path, page).warnings)


def test_justified_paragraphs_are_not_a_table(tmp_path):
    """양쪽 맞춤으로 낱말 사이가 한 글자만큼 벌어진 영문 문단."""
    page = Page()
    lines = ["(see ICH Q6B). Process related impurities include cell", "(e.g. Host Cell Proteins and DNA) cell culture media", "components and other downstream derived leachables",
             "CQAs for biological products should also include the", "contaminants as defined in the annex of the guide", "intended to be part of the process or adventitious"]
    from PIL import ImageFont
    for k, text in enumerate(lines):
        words = text.split()
        wide = [sum({"i": 2.2, "l": 2.2, "t": 2.8, "f": 2.8, "r": 3.3, "j": 2.2, ".": 2.8, "(": 3.3, ")": 3.3, "m": 8.3, "w": 7.2, "s": 5, "c": 5, "v": 5, "k": 5, "y": 5, "I": 2.8}.get(c, 7 if c.isupper() else 5.56) for c in word) for word in words]
        gap, x = (380 - sum(wide)) / (len(words) - 1), 60.0
        for word, width in zip(words, wide):
            page.text(round(x, 2), 100 + 13 * k, word, 10)
            x += width + gap
    markdown, spots = read(tmp_path, page)
    assert "|" not in markdown and spots == []


def test_names_level_with_their_values_and_a_second_name_below_are_rows(tmp_path):
    """선 없는 물질 목록: 이름과 등급은 늘 같은 높이에 있고, 다른 이름은 여러 줄, 구조식은 글자 몇 개만 조금 낮게 있다. 줄 간격이 행 간격의 반이라 간격으로는 나뉘지 않는다."""
    page = Page()
    table = [(["Solvent"], ["Other Names"], [("Structure", 0)], "Class"), (["1,2-Dichloroethane"], ["sym-Dichloroethane", "Ethylene dichloride", "Ethylene chloride"], [("CH2ClCH2Cl", 0)], "Class 1"),
             (["1,1-Dichloroethene"], ["1,1-Dichloroethylene", "Vinylidene chloride"], [("H2C=CCl2", 0)], "Class 1"), (["1,2-Dichloroethene"], ["1,2-Dichloroethylene", "Acetylene dichloride"], [("ClHC=CHCl", 0)], "Class 2"),
             (["N,N-", "Dimethylformamide"], ["DMF"], [("HCON(CH3)2", 0)], "Class 2"), (["1,4-Dioxane"], ["p-Dioxane", "[1,4]Dioxane"], [("OO", 6)], "Class 2"), (["Ethanol"], ["Ethyl alcohol"], [("CH3CH2OH", 0)], "Class 3"),
             (["Pyridine"], [], [("NN", 7)], "Class 2"), (["Ethyleneglycol"], ["1,2-Dihydroxyethane", "1,2-Ethanediol"], [("HOCH2CH2OH", 0)], "Class 2")]
    y = 100
    for names, others, structure, kind in table:
        page.text(430, y, kind, 10)
        for k, text in enumerate(names):
            page.text(60, y + 13 * k, text, 10)
        for k, text in enumerate(others):
            page.text(180, y + 19 * k, text, 10)
        for text, low in structure:
            page.text(310, y + low, text, 10)
        y += max(34, 19 * len(others))
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [[" ".join(a).replace("- ", "-"), " ".join(b), c[0][0], d] for a, b, c, d in table] and spots == []


def test_a_small_raised_digit_of_the_same_size_is_a_superscript(tmp_path):
    """글자 크기를 줄이지 않고 올려만 쓴 세제곱(m³)."""
    page = Page().text(60, 100, "The unit is mg/m", 11).text(143.6, 97, "33", 11).text(156, 100, " is used", 11)
    assert "mg/m³" in parsed(tmp_path, page).markdown.replace(" ", "")


def test_tildes_typed_as_a_blank_are_not_a_strike_mark():
    from app.verify_rules.normalize import source_line
    from app.verify_rules import normalize
    assert normalize._EMPHASIS.sub("", "- 0000년 ~~~ ~~지운 글~~") == "- 0000년 ~~~ 지운 글"


@pytest.mark.parametrize("dot, expected", [((40, 40, 48, 48), "·"), ((10, 40, 70, 44), None)])
def test_a_tiny_solid_dot_without_a_name_is_a_middle_dot(dot, expected):
    from PIL import Image, ImageDraw
    from app.pdf_layers import small_dot
    image = Image.new("L", (dot[2] - dot[0] + 4, dot[3] - dot[1] + 4), 255)
    ImageDraw.Draw(image).ellipse((2, 2, image.width - 3, image.height - 3), fill=0)
    assert small_dot(image, 80) == expected


def test_a_sentence_folded_beside_a_folded_name_is_one_row(tmp_path):
    """이름과 설명이 우연히 같은 줄 수로 접힌 칸. 줄마다 행으로 나누면 문장이 토막 난다."""
    page = _columns(Page(), [60, 142, 372], 80, 160, [
        [(0, "동의를 거부할"), (1, "권리 및 동의를"), (2, "거부할 경우의"), (3, "불이익")],
        [(0, "위 정보 중 필수적 정보의 수집에 관한 동의는 입찰과"), (1, "업체선정을 위하여 필수적이므로 동의하셔야만 참여가"), (2, "가능하며 선택적 정보의 이용에 관한 동의는 거부하실"), (3, "수 있습니다.")]])
    markdown, spots = read(tmp_path, page)
    assert len(rows(markdown)) == 1 and rows(markdown)[0][0] == "동의를 거부할 권리 및 동의를 거부할 경우의 불이익" and spots == []


def test_an_english_sentence_is_not_cut_into_rows(tmp_path):
    """영문 칸은 문단 사이를 띄워도 한 행이다. 'e.g.,'로 시작하는 줄은 목록 번호가 아니다."""
    page = _columns(Page(), [60, 200, 260, 460], 80, 190, [
        [(0, "Column: chiral phase for"), (1, "the separation of polar"), (2, "analytes on porous silica"), (3, "particles"), (5, "Method of detection: UV")],
        [(0, "Low")],
        [(0, "The column and the detection mode are the"), (1, "main parameters defining the separation,"), (2, "e.g., selectivity and retention. Changing them"), (3, "may result in the need to adapt the system"), (4, "suitability test")]])
    markdown, spots = read(tmp_path, page)
    assert len(rows(markdown)) == 1 and "defining the separation, e.g., selectivity" in markdown and spots == []


def test_a_name_joined_by_a_word_or_a_bracket_is_one_name(tmp_path):
    for name in ([(0, "과제목표"), (1, "및"), (2, "필요성")], [(0, "총사업비"), (1, "(지원금,"), (2, "자기부담금)")]):
        page = _columns(Page(), [60, 160, 460], 80, 140, [name, [(0, "- 지원금을 합한 금액"), (1, "- 자기부담금: 기업이 내는 금액"), (2, "- 비율은 최소 10% 이상")]])
        markdown, spots = read(tmp_path, page)
        assert len(rows(markdown)) == 1 and spots == []


def test_a_head_row_folded_in_every_cell_is_one_row(tmp_path):
    xs = [60, 150, 225, 305, 380, 460]
    names = [[(0, "Type of"), (1, "Control"), (2, "Drug"), (3, "Substance"), (4, "CQA (3.2.S.2.6) /"), (5, "Limit in Drug"), (6, "Substance")],
             [(0, "In Process"), (1, "Controls"), (2, "(Including In-"), (3, "process Testing"), (4, "and Process"), (5, "Parameters)")],
             [(0, "Controls on"), (1, "Material"), (2, "Attributes"), (3, "(Raw"), (4, "Materials/Starting"), (5, "Materials")],
             [(0, "Impact of"), (1, "Manufacturing"), (2, "Process Design")],
             [(0, "Is CQA Tested"), (1, "on Drug"), (2, "Substance/"), (3, "Included in"), (4, "Drug"), (5, "Substance"), (6, "Specification")]]
    page = _columns(_columns(Page(), xs, 80, 190, names), xs, 190, 210, [[(0, text)] for text in ("Purity", "Yes", "No", "No", "Yes")])
    markdown, _ = read(tmp_path, page)
    assert [row[-1] for row in rows(markdown)] == ["Is CQA Tested on Drug Substance/Included in Drug Substance Specification", "Yes"]


def test_items_scores_and_methods_in_step_are_rows(tmp_path):
    """묶음 이름 하나에 항목·배점·평가 방법이 같은 수로 차례차례 놓인 행. 높이가 조금 어긋나고, 방법 칸에는 안쪽 표가 있다."""
    xs, page = [60, 110, 230, 280, 480], Page()
    items = [("(가) 사업의 이해도", None, "(8)", "- 목표에 대한 이해도"), ("(나) 사업수행", "일정 계획", "(8)", "- 준비 및 일정 달성 계획"), ("(다) 인력·조직", "편성 계획", "(7)", "- 인력·조직 편성")]
    page = _columns(page, xs, 100, 400, [[(9, "사업"), (10, "수행"), (11, "계획")], [], [], []])
    page = _columns(page, xs, 80, 100, [[(0, "평가")], [(0, "평가요소")], [(0, "배점")], [(0, "평가 방법")]])
    for k, (name, more, score, how) in enumerate(items):
        y = 125 + 90 * k
        page.text(116, y + (8 if k == 0 else 0), name, 9).text(240, y + (14 if k == 0 else 0), score, 9).text(286, y, how, 9)
        if more:
            page.text(126, y + 14, more, 9)
        for row, cells in enumerate([("구분", "A", "B"), ("점수", str(8 - k), "3")]):
            page.box(290, y + 6 + 18 * row, 350, y + 24 + 18 * row).box(350, y + 6 + 18 * row, 400, y + 24 + 18 * row).box(400, y + 6 + 18 * row, 450, y + 24 + 18 * row)
            for x, text in zip((300, 370, 420), cells):
                page.text(x, y + 19 + 18 * row, text, 9)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown)[1:4] == [["사업 수행 계획", " ".join(filter(None, (name, more))), score, f"{how} [안쪽 표 {k + 1}]"] for k, (name, more, score, how) in enumerate(items)] and spots == []


def test_a_line_that_lost_its_trailing_space_is_still_two_words():
    """줄 끝 공백을 저장하는 문서에도 공백이 오른쪽 끝을 넘어 빠진 줄이 섞여 있다. 어절이 끝난 줄은 띄우고, 낱말 가운데에서 끊긴 줄은 붙인다."""
    from types import SimpleNamespace

    from app.pdf_glyphs import CellLine
    from app.pdf_paragraphs import Line, joined

    texts = [("제안서에 기재된 내용과 시스템 구축에 필요한 관련 자료는 정해진 기한", True), ("안에 제출하여야 하며 이 기한이 지난 뒤에 제출한 자료는 업체와의", False), ("협상이 끝난 것으로 보고 받지 않는 것을 원칙으로 하고 업무 관리시", False),
             ("스템 구축에 드는 비용은 별도로 산정하지 아니하는 것으로 시행하여", False), ("야 한다.", False)]
    lines = [Line(text, CellLine(text, 60, 420 if k < 4 else 100, 10, 30, 30, spaced, 10), 100 + 16 * k, 108 + 16 * k) for k, (text, spaced) in enumerate(texts)]
    text = " ".join(joined(lines, SimpleNamespace(space=0.3)))
    assert "업체와의 협상이" in text and "관리시스템 구축에" in text and "시행하여야 한다" in text


def test_two_pages_side_by_side_are_not_one_table(tmp_path):
    """한 장에 두 쪽을 놓은 PDF: 왼쪽 문단과 오른쪽 서식이 같은 높이에 있어도 한 표가 아니다."""
    page = Page(width=842, height=595)
    for k in range(5):
        page.text(60, 200 + 18 * k, f"{k}번 본사는 귀 기관에서 시행하는 사업에 제안서를 낸다", 10)
        page.text(560, 200 + 18 * k, f"항목 {k + 1}", 10).text(660, 200 + 18 * k, "예", 10).text(740, 200 + 18 * k, "아니오", 10)
    page.text(200, 560, "- 58 -", 9).text(630, 560, "- 59 -", 9)
    markdown, spots = read(tmp_path, page)
    assert not any("본사" in cell for row in rows(markdown) for cell in row) and markdown.count("본사는 귀 기관") == 5 and spots == []


def test_a_table_of_marks_with_raised_notes_and_group_titles(tmp_path):
    """가로선이 위아래뿐인 결과표: 머리행 첫 칸이 비었고, 주석 첨자가 줄보다 높고, 묶음 제목만 있는 줄과 두 줄로 접힌 값이 있다."""
    page, xs = Page().line(60, 110, 500, 110).line(60, 400, 500, 400), [240, 310, 380, 450]
    for x, text in zip(xs, "ABCD"):
        page.text(x, 100, f"Case {text}", 10)
    page.text(267.8, 95.4, "bb", 7)
    body = [("STATUS", None), ("Presence of virus", "--++"), ("Virus-like particles", "-+-+"), ("Virus identified", "n+++"), ("Virus infectious", "n--+"), ("Production virus", "---+"),
            ("ACTION", None), ("Process evaluation", "yyyy"), ("Test for virus", "nyyy")]
    words, y = {"n": "not", "y": "yes", "+": "++", "-": "--"}, 140
    for name, values in body:
        page.text(66, y, name, 10)
        for x, value in zip(xs, values or ""):
            page.text(x + 8, y, words[value], 10)
            if value == "n":
                page.text(x, y + 11, "applicable", 10)
        y += 28
    found = rows(read(tmp_path, page)[0])
    full = {"n": "not applicable", "y": "yes", "+": "++", "-": "--"}
    assert found[0][0] == "" and found[0][2:] == ["Case B", "Case C", "Case D"] and found[0][1].startswith("Case A")
    assert found[1:] == [[name, *([full[value] for value in values] if values else [""] * 4)] for name, values in body]


def test_a_line_of_dashes_is_not_missing_text(tmp_path):
    from app.verify_rules.text import _RULE_LINE
    assert _RULE_LINE.fullmatch("-" * 40) and not _RULE_LINE.fullmatch("--") and not _RULE_LINE.fullmatch("-----1")
    path = tmp_path / "쪽.pdf"
    path.write_bytes(drawn_pdf(Page().text(60, 100, "수행실적을 적는다", 10).text(60, 130, "-" * 90, 8).text(60, 160, "평가결과를 적는다", 10)))
    settings = Settings(runtime_dir=tmp_path / "rt")
    result = convert(path, settings, verify=False)
    report = verify(read_source(path, "PDF", settings, source_dialect("PDF", result["evidence"])), result["markdown"], result["locations"], result["parser"], "PDF", result["evidence"])
    assert report["spots_total"] == 0


def test_a_spread_head_over_merged_columns_stays_in_one_cell(tmp_path):
    """세 열을 묶은 머리글을 '구      분'으로 벌려 쓴 표."""
    page, xs = Page(), [60, 120, 190, 260, 420]
    page.box(60, 80, 260, 100).box(260, 80, 420, 100).text(130, 94, f"구{' ' * 26}분", 10).text(320, 94, "평가요소", 10)
    for k, cells in enumerate([("기술", "정량", "인력", "경력 평가"), ("기술", "정성", "전략", "이해도"), ("가격", "입찰", "금액", "산식 적용")]):
        for left, right, text in zip(xs, xs[1:], cells):
            page.box(left, 100 + 20 * k, right, 120 + 20 * k).text(left + 6, 114 + 20 * k, text, 10)
    assert rows(read(tmp_path, page)[0])[0] == ["구 분", "", "", "평가요소"]


def test_a_plus_minus_drawn_by_a_nameless_font_is_read():
    from PIL import Image, ImageDraw
    from app.pdf_layers import symbol_table

    def shape(plus):
        image = Image.new("L", (64, 77), 255)
        pen = ImageDraw.Draw(image)
        pen.rectangle((4, 28 if plus else 40, 58, 33 if plus else 45), fill=0)
        pen.rectangle((4, 66, 58, 71), fill=0)
        if plus:
            pen.rectangle((28, 5, 33, 58), fill=0)
        return image
    assert symbol_table({0xF0B1: shape(True)}) == "symbol" and symbol_table({0xF0B1: shape(False)}) is None


def test_a_table_touching_the_open_side_of_its_cell_is_read_and_kept_in_place(tmp_path):
    """옆선이 없는 요구사항 표의 칸에 든 산출물 표: 안쪽 표의 오른쪽 선이 바깥 가로선의 끝과 거의 겹치고, 안쪽 칸에는 글상자도 있다. 아래 표가 먼저 저장된 쪽이다."""
    page = Page()
    for y in (500, 520, 540):
        page.line(72, y, 521, y)
    page.line(162, 500, 162, 540).text(80, 514, "요구사항번호", 9).text(170, 514, "PMR-006", 9).text(80, 534, "요구사항 명", 9).text(170, 534, "분쟁의 해결", 9)
    for y in (82, 374, 420):
        page.line(72, y, 521, y)
    page.line(117, 82, 117, 374).line(162, 82, 162, 420)
    for y in (137, 155, 187, 203, 371):
        page.line(170, y, 517, y)
    for x in (170, 211, 416, 516.8):
        page.line(x, 137, x, 371)
    page.box(221, 270, 406, 360)
    page.text(170, 100, "산출물을 요구할 수 있다", 9).text(170, 120, "시스템에 등록해 관리한다", 9)
    for y, cells in ((150, ("연번", "구분", "제출 시기")), (175, ("11", "착수계", "계약 뒤 14일")), (199, ("22", "점검 보고서", "매월 5일")), (220, ("33", "준공계", "종료 15일 전"))):
        for x, text in zip((180, 230, 425), cells):
            page.text(x, y, text, 9)
    page.text(228, 290, "시스템 구성도", 9).text(228, 320, "테이블 목록", 9).text(80, 400, "산출정보", 9).text(170, 400, "계약 산출물", 9)
    markdown, spots = read(tmp_path, page)
    inner = [["연번", "구분", "제출 시기"], ["11", "착수계", "계약 뒤 14일"], ["22", "점검 보고서", "매월 5일"], ["33", "준공계 시스템 구성도 테이블 목록", "종료 15일 전"]]
    assert rows(markdown) == [["", "", "산출물을 요구할 수 있다 시스템에 등록해 관리한다 [안쪽 표 1]"], ["산출정보", "", "계약 산출물"], *inner, ["요구사항번호", "PMR-006"], ["요구사항 명", "분쟁의 해결"]]
    assert spots == []


def test_ranges_written_in_two_lines_in_a_head_row_are_one_name(tmp_path):
    page = _columns(Page(), [60, 130, 210, 300, 390], 80, 118, [[(1, "규모비율")], [(0, "100%"), (2, "이상")], [(0, "80% 이상"), (1, "또는"), (2, "100% 미만")], [(0, "40%"), (2, "미만")]], pitch=11)
    page = _columns(page, [60, 130, 210, 300, 390], 118, 140, [[(0, "점수")], [(0, "100")], [(0, "90")], [(0, "60")]])
    assert read(tmp_path, page)[1] == []


def test_dashes_under_a_merged_line_stay_in_their_columns(tmp_path):
    """병합된 한 칸처럼 보이는 자리에 열마다 '-'가 있는 합계 행은 벌려 쓴 이름이 아니다."""
    page, xs = Page(), [60, 130, 200, 270, 340]
    for k, cells in enumerate([("AA", "11", "22", "33"), ("BB", "44", "55", "66")]):
        for left, right, text in zip(xs, xs[1:], cells):
            page.box(left, 80 + 20 * k, right, 100 + 20 * k).text(left + 20, 94 + 20 * k, text, 10)
    page.box(60, 120, 130, 140).box(130, 120, 340, 140).text(80, 134, "Total", 10)
    for x in (150, 220, 290):
        page.text(x, 134, "--", 10)
    page.box(60, 140, 130, 160).box(130, 140, 340, 160).text(80, 154, "Name", 10).text(180, 154, "(" + " " * 30 + ")", 10)        # 채워 넣을 빈 괄호는 한 칸이다
    assert rows(read(tmp_path, page)[0])[2:] == [["Total", "--", "--", "--"], ["Name", "( )", "", ""]]


def test_a_list_marked_with_a_symbol_font_minus_is_not_a_table():
    from app.pdf_aligned import _LISTED, _MARK
    assert _MARK.fullmatch("\u2212") and _LISTED.match("\u2212 A review of all batches") and _MARK.fullmatch("\u2024")


def test_names_spelled_one_letter_at_a_time_are_not_columns(tmp_path):
    page = Page()
    for k, (name, more) in enumerate([("회사명", "(대표자)"), ("소재지", ""), ("연락처", ""), ("담당자", "(전화번호)")]):
        page.text(60, 100 + 14 * k, f"{name[0]}{' ' * 4}{name[1]}{' ' * 4}{name[2]}{' ' * 4}:", 9)
        if more:
            page.text(260, 100 + 14 * k, more, 9)
    markdown, _ = read(tmp_path, page)
    assert rows(markdown) == [] and "(전화번호)" in markdown


def test_a_table_inside_a_table_inside_a_frame_is_read(tmp_path):
    """요약서 전체를 두른 테두리 안에 표가 있고, 그 아래 인원표의 옆선은 테두리와 거의 겹친다."""
    page = Page().box(42, 60, 382, 520)
    page.line(100, 60, 100, 180).line(222, 100, 222, 180).line(296, 100, 296, 180)
    for y in (80, 100, 120, 140, 160, 180):
        page.line(42, y, 382, y)
    for y, cells in ((74, ("과제명", "품질 기록")), (94, ("주관", "가나 연구소")), (114, ("기간", "12개월", "인원", "3명")), (134, ("금액", "신청", "3천원", "100%")), (154, ("", "지원", "2천원", "80%")), (174, ("", "부담", "1천원", "20%"))):
        for x, text in zip((48, 106, 228, 300), cells):
            if text:
                page.text(x, y, text, 9)
    page.table([45.6, 97, 230, 280, 376.5], [200, 220, 240, 260], [(r, c, f"{'가나다'[r]}{'라마바사'[c]} {r}{c}") for r in range(3) for c in range(4)], size=9)
    page.text(50, 290, "일자리 창출 목표", 9)
    xs, ys = [43.5, 100, 156, 222, 296, 370], [320, 332, 344, 362, 380]
    page.table(xs, ys, [(0, 0, "", 2, 1), (0, 1, "", 1, 2), (0, 3, "", 1, 2)] + [(1, c, "") for c in range(1, 5)] + [(r, c, "") for r in (2, 3) for c in range(5)])
    page.text(55, 335, "구분", 9).text(140, 330, "정규직", 9).text(280, 330, "계약직", 9)
    for x, text in zip(xs[1:], ("현원", "채용예정", "현원", "채용예정")):
        page.text(x + 8, 341, text, 9)
    for y, cells in ((356, ("주관기관", "21명", "3명", "2명", "0명")), (374, ("참여기관", "4명", "1명", "5명", "6명"))):
        for x, text in zip(xs, cells):
            page.text(x + 6, y, text, 9)
    markdown, _ = read(tmp_path, page)
    found = rows(markdown)
    assert ["구분", "현원", "채용예정", "현원", "채용예정"] in found and ["구분", "정규직", "", "계약직", ""] in found and ["과제명", "품질 기록", "", ""] in found


def test_lines_of_a_drawing_across_a_label_are_not_strikes(tmp_path):
    """상자 뒤에 깔린 화살표와 그러데이션 조각은 글자 가운데를 지나도 취소선이 아니다."""
    page = Page().line(60, 97, 103, 97).raw("109 745 m 103 747 l 103 743 l h f").box(50, 80, 109, 110).raw("1 1 1 rg 50.5 732.5 58 29 re f 0 0 0 rg").text(60, 100, "Reduce to")
    page.text(60, 200, "Limit 0.50 bar now 0.75 bar").line(84, 196.6, 120.5, 196.6)
    markdown, _ = read(tmp_path, page)
    assert "Reduce to" in markdown and "~~Reduce" not in markdown and "~~0.50 bar~~" in markdown


@pytest.mark.parametrize("stored", [True, False])
def test_a_word_cut_inside_a_longer_name_is_joined(stored):
    from types import SimpleNamespace

    from app.pdf_glyphs import CellLine
    from app.pdf_paragraphs import Line, joined
    texts = [("이 매뉴얼은 품질경영시스템의 요구 사항을 정하고 부서가 지킬 절차를 적은", True), ("문서이며 조직의 모든 활동은 이 문서에 따라 계획되고 실행되며 평가된", True), ("결과를 바탕으로 고친다 이를 위하여 정해진 주기마다 품질 경영시", False),
             ("스템의 유효성을 점검한다", False)]
    lines = [Line(text, CellLine(text, 60, 420 if k < 3 else 200, 10, 30, 30, spaced and stored, 10), 100 + 16 * k, 108 + 16 * k) for k, (text, spaced) in enumerate(texts)]
    assert "경영시스템의 유효성" in joined(lines, SimpleNamespace(space=0.3))[0]


def test_a_figure_drawn_twice_in_place_is_read_once(tmp_path):
    page = Page().text(60, 60, "Depiction of interactions")
    labels = [(60 + 90 * (k % 4), 120 + 40 * (k // 4), f"Label {k} of plot") for k in range(12)]
    for _ in range(2):
        for x, y, text in labels:
            page.text(x, y, text, 8)
    markdown, spots = read(tmp_path, page)
    assert all(markdown.count(text) == 1 for _, _, text in labels)


def _filled_arrow(page, *points):
    """얇게 채운 사각형 몸통과 세모 화살촉(Word에서 저장한 PDF의 화살표). 마지막 점이 뾰족한 끝이다."""
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        page.box(min(ax, bx) - 0.4, min(ay, by) - 0.4, max(ax, bx) + 0.4, max(ay, by) + 0.4, "f")
    (ax, ay), (x, y) = points[-2:]
    dx, dy = (x > ax) - (x < ax), (y > ay) - (y < ay)
    corners = [(x, y), (x - 6 * dx + 2.5 * dy, y - 6 * dy + 2.5 * dx), (x - 6 * dx - 2.5 * dy, y - 6 * dy - 2.5 * dx)]
    return page.raw(" ".join(f"{a} {page.height - b} {'l' if k else 'm'}" for k, (a, b) in enumerate(corners)) + " h f")


def _diamond(page, x, y, wide, high, *lines):
    page.raw(f"{x} {page.height - y + high} m {x + wide} {page.height - y} l {x} {page.height - y - high} l {x - wide} {page.height - y} l h S")
    for k, text in enumerate(lines):
        page.text(x - 2.4 * len(text), y + 11 * k - 5 * (len(lines) - 1) + 3, text, 9)
    return page


def _decision_tree(extra=False):
    page = _diamond(Page(), 200, 120, 80, 40, "Is impurity greater", "than threshold?")
    _filled_arrow(page, (200, 161), (200, 190))
    page.box(330, 176, 400, 204).text(340, 193, "No action", 9)
    _filled_arrow(page, (80, 190.5), (330, 190.5))
    _filled_arrow(page, (80, 190.5), (80, 260))
    page.text(120, 187, "Yes", 9).text(260, 187, "No", 9)
    _diamond(page, 80, 300, 60, 40, "Structure", "identified?")
    _diamond(page, 330, 300, 60, 40, "Any known", "relevant risks?")
    _filled_arrow(page, (141, 300), (270, 300)).text(190, 297, "Yes", 9)
    page.box(300, 400, 380, 428).text(310, 417, "Safe level", 9).box(40, 400, 130, 428).text(50, 417, "Further study", 9)
    _filled_arrow(page, (80, 341), (80, 400)).text(84, 370, "No", 9)
    _filled_arrow(page, (330, 341), (330, 400)).text(334, 370, "Yes", 9)
    if extra:
        _filled_arrow(page, (460, 300), (391, 300))     # 어느 상자에서도 나오지 않은 화살표
    return page


def test_a_decision_tree_is_not_a_table_and_its_arrows_are_read(tmp_path):
    markdown, spots = read(tmp_path, _decision_tree())
    assert rows(markdown) == [] and spots == []
    links = next(line for line in markdown.split("\n") if "[도형 연결]" in line)
    assert set(links.split("] ")[1].split(" / ")) == {
        "Is impurity greater than threshold? →(No) No action", "Is impurity greater than threshold? →(Yes) Structure identified?", "Structure identified? →(Yes) Any known relevant risks?",
        "Structure identified? →(No) Further study", "Any known relevant risks? →(Yes) Safe level"}


def _plot(page, left=100, top=100):
    """축 숫자와 선 이름이 줄과 열로 맞아 보이는 그래프 셋을 붙여 그린 것."""
    for k in range(3):
        x = left + 110 * k
        page.box(x, top, x + 110, top + 90)
        page.raw(f"{x + 10} {page.height - top - 80} m {x + 90} {page.height - top - 20 - 10 * k} l S").raw(f"{x + 10} {page.height - top - 85} m {x + 90} {page.height - top - 60} l S")
        for row, (name, value) in enumerate((("Upper", "30%"), ("Middle", "20%"), ("Lower", "15%"))):
            page.text(x + 8, top + 20 + 26 * row, f"{name}{k}", 8).text(x + 70, top + 20 + 26 * row, value, 8)
    return page


def test_labels_inside_a_plot_are_reported_once_as_a_drawing(tmp_path):
    markdown, spots = read(tmp_path, _plot(Page(), top=100).text(100, 400, "Design space for drying"))
    assert rows(markdown) == [] and [spot["kind"] for spot in spots] == ["drawing_layout"]


def test_an_arrow_that_could_not_be_followed_is_still_reported(tmp_path):
    markdown, spots = read(tmp_path, _decision_tree(extra=True))
    assert "[도형 연결]" in markdown and [spot["kind"] for spot in spots] in ([], ["drawing_layout"])


def test_boxes_drawn_with_four_lines_are_a_flow_not_a_table(tmp_path):
    page = Page()
    for k, (upper, lower) in enumerate((("입찰등록", "제안서 제출"), ("제안서", "심사"), ("협상대상", "선정 통보"), ("협상", "계약체결"))):
        x = 60 + 110 * k
        page.line(x, 100, x + 80, 100).line(x, 140, x + 80, 140).line(x, 100, x, 140).line(x + 80, 100, x + 80, 140)
        page.text(x + 8, 116, upper, 9).text(x + 8, 130, lower, 9)
    page.text(60, 160, "다음 절차", 9)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [] and spots == []


def _named_row(tmp_path, columns, xs, pitch=12):
    """이름 열과 내용 열들로 된 표의 한 행. (결과의 행, 의심점 심각도)"""
    deep = max(at for members in columns for at, _ in members) + 1
    page = _columns(Page(), xs, 120, 124 + pitch * deep, columns, pitch=pitch)
    for left, right, text in zip(xs, xs[1:], ("구분", "내용", "비고", "근거", "기타")):
        page.box(left, 100, right, 120).text(left + 6, 114, text, 9)
    markdown, spots = read(tmp_path, page)
    return rows(markdown)[1:], [spot["severity"] for spot in spots]


@pytest.mark.parametrize("columns", [
    [[(1, "제조"), (2, "공정")], [(0, "- 범위를 고정해 관리한다"), (2, "- 첫 배치로 확인한다"), (3, "처음 세 배치를 본다"), (4, "- 재현성에 초점을 둔다")],
     [(0, "- 설계 공간 안에서 조정한다"), (2, "- 전 주기에 걸쳐 확인한다"), (4, "- 관리 전략에 초점을 둔다"), (5, "- 통계 방법을 쓴다")]],
    [[(1, "발주지원")], [(0, "사업대상"), (1, "관련 자료 및 평가 기준"), (3, "조달요청서")], [(0, "과업지시서"), (2, "설계도서검토"), (4, "평가기준")], [(1, "시공과장"), (2, "설계과장"), (3, "계약과장")]],
    [[(1, "수집 이용"), (2, "항목")], [(0, "[필수 정보]"), (1, "개인 식별 정보"), (2, "성명과 주소"), (3, "[선택 정보]"), (4, "부서와 직위")], [(2, "계약 종료일까지")]],
    [[(1, "산도")], [(0, "4.5-5.5"), (1, "CPP"), (2, "(PA >5.5)")], [(0, "4.0-6.0"), (1, "CPP"), (2, "(NR)")]],
])
def test_one_name_beside_cells_of_different_depth_is_one_row(tmp_path, columns):
    """이름이 하나뿐인 행은 칸마다 줄 수가 달라도 모두 그 이름의 내용이다: 어느 줄이 어느 줄의 짝인지 물을 것이 없다."""
    found, severities = _named_row(tmp_path, columns, [60, 130, 270, 420, 520][:len(columns) + 1])
    assert len(found) == 1 and severities == []


def test_projects_and_their_periods_line_by_line_become_rows(tmp_path):
    columns = [[(1, "이순신")], [(0, "00풋볼 / 000소프트"), (1, "00테니스 / 000게임즈"), (2, "00야구 / 000게임")], [(0, "12~13년 / 팀장"), (1, "14~15년 / PD"), (2, "15~17년 / PD")]]
    found, severities = _named_row(tmp_path, columns, [60, 130, 270, 420])
    assert [[row[0], row[1][:4], row[2][:6]] for row in found] == [["이순신", "00풋볼", "12~13년"], ["이순신", "00테니", "14~15년"], ["이순신", "00야구", "15~17년"]] and severities == []


def test_a_long_list_set_in_columns_is_not_several_rows(tmp_path):
    names = [f"{a}{b} 전문직" for a in "가나다라마바사" for b in "강산들길"]
    columns = [[(k, name) for k, name in enumerate(names)], [(0, "가나다라마바사아자차"), (1, "전문직"), (2, "가들 전문직")], [(k, "보조 " + name) for k, name in enumerate(names[:21])], [(k, name + " 등") for k, name in enumerate(names)]]
    columns[1] += [(k + 3, f"{name} 둘") for k, name in enumerate(names[:9])]
    found, severities = _named_row(tmp_path, columns, [60, 170, 280, 390, 500])
    assert len(found) == 1 and severities == []


def test_a_note_box_laid_over_a_table_is_kept_whole_after_the_table(tmp_path):
    page = Page()
    for k, (left, right) in enumerate(((60, 200), (200, 340), (340, 480))):
        page.box(left, 80, right, 124).box(left, 124, right, 420)
        page.text(left + 8, 95, ("LEAST", "LOWER MIDDLE", "UPPER MIDDLE")[k], 9).text(left + 8, 107, ("DEVELOPED", "INCOME", "INCOME")[k], 9).text(left + 8, 119, ("COUNTRIES", "TERRITORIES", "STATES")[k], 9)
        for row in range(12 if k < 2 else 23):
            page.text(left + 8, 138 + 12 * row, f"{'ABC'[k]}land {'abcdefghijklmnopqrstuvwxyz'[row] * 4}", 9)
    page.raw("1 1 1 rg 70 542 m 320 542 l 326 542 330 538 330 532 c 330 452 l 330 446 326 442 320 442 c 70 442 l 64 442 60 446 60 452 c 60 532 l 60 538 64 542 70 542 c h f 0 0 0 rg")     # 모서리가 둥근 흰 상자
    note = ["(1) The resolution adopted in December decided that the state will", "graduate five years after the adoption of the resolution in total.", "(2) The second state exceeded the threshold and remains in the list"]
    for k, text in enumerate(note):
        page.text(68, 320 + 12 * k, text, 8.5)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown)[0] == ["LEAST DEVELOPED COUNTRIES", "LOWER MIDDLE INCOME TERRITORIES", "UPPER MIDDLE INCOME STATES"]
    after = markdown.split("|")[-1]
    assert "graduate five years after the adoption of the resolution in total." in after and "remains in the list" in after and spots == []


def test_a_root_over_squares_and_an_underlined_plus_are_read(tmp_path):
    page = Page().text(60, 100, "The spread is on the order of +0.5 of the mean").line(191.2, 101.5, 197, 101.5)
    page.text(75, 150, "s + a", 14).text(83.5, 143, "2", 8).text(107, 143, "2", 8)
    page.raw("70 691 m 73 710 l S").raw("73 710 m 113 710 l S")
    markdown, _ = read(tmp_path, page)
    assert "order of ±0.5 of the mean" in markdown and "√(s²+ a²)" in markdown


LANES = [(0, ["Test"], ["Test article"], ["Capability"], ["Limitation"]),
         (30, ["Antibody making", "Production"], ["Lysate of cells and all", "their culture medium"], ["Specific antigens"], ["Failing to produce many", "antibodies in animals or", "in some cases"]),
         (80, ["In vivo assay"], ["Lysate of cells"], ["Limited range"], ["Failing to replicate", "in the test system"]),
         (118, ["1. Cell bank"], ["1. Lysate of cells for", "co-cultivation"], [], []),
         (142, ["2. Production", "testing"], ["2. Unprocessed bulk"], [], []),
         (210, ["TEM:"], [], [], ["Low sensitivity. Does", "not indicate infection"]),
         (244, ["1. Cell bank"], ["1. Viable cells"], ["Virus and particles", "of all kinds seen in", "the bulk"], ["Qualitative only"]),
         (290, ["Retrovirus", "infectivity"], ["Cell-free culture"], ["Infectious ones"], ["Failing to form plaques"]),
         (330, ["Cocultivation"], ["Viable cells"], ["Infectious ones"], ["Failing to replicate"])]


def test_a_table_ruled_only_under_its_header_is_read_to_the_end(tmp_path):
    """행 사이가 크게 벌어지고 칸마다 줄 수가 다른 Word 표: 첫 열의 항목 높이에서 다른 칸의 글이 시작한다."""
    page = Page().text(60, 80, "Table 2. Examples of the use and limitations of assays which can be used to test").line(60, 112, 520, 112)
    for top, *cells in LANES:
        for x, lines in zip((62, 165, 290, 410), cells):
            for k, text in enumerate(lines):
                page.text(x, 104 + top + 11.5 * k, text, 10)
    page.text(60, 480, "a. In addition, it may be difficult to distinguish the test article from the cells used as an indicator.").text(290, 800, "34")
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [[" ".join(cell) for cell in cells] for _, *cells in LANES] and spots == []
    assert "Table 2. Examples" in markdown.split("|")[0] and markdown.rstrip().endswith("34")


def test_the_last_cell_wider_than_the_ones_above_stays_in_the_table(tmp_path):
    page = Page()
    for y, name, level, text in ((100, "Type of product", "low", "No effect on the item"), (112, "", "", "observed for any kind"), (124, "Total content", "low", "Low effect observed"), (136, "pH", "low", "It is a non-ionic one"),
                                 (148, "Ionic strength", "low", "It is a non-ionic one"), (160, "Interaction", "low", "Disruption that lowers"), (172, "", "", "probability of contact with"), (184, "", "", "product")):
        for x, cell in ((60, name), (200, level), (300, text)):
            if cell:
                page.text(x, y, cell, 10)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown)[-1] == ["Interaction", "low", "Disruption that lowers probability of contact with product"] and spots == []


def test_two_columns_of_bullets_on_a_slide_are_not_a_table(tmp_path):
    left = ["- Risk review was named as", "needing additional clarity", "in the concept paper", "- This topic was addressed", "by training materials only", "for the present time"]
    right = ["- The revision gave a chance", "to change the old wording", "to the new one there", "- This change brings it", "in line with the definition", "of risk assessment"]
    page = Page()
    for k, (a, b) in enumerate(zip(left, right)):
        for x, text in ((60, a), (320, b)):
            page.text(x + (0 if text[0] == "-" else 9), 100 + 14 * k + (3 if k > 3 else 0), text, 10)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [] and spots == []


def test_words_set_so_close_that_no_space_is_stored_are_parted(tmp_path):
    page = Page()
    def words(y, *texts):
        x = 60.0
        for text in texts:
            page.text(x, y, text, 11)
            x += sum({"i": 0.222, "l": 0.222, "t": 0.278, "r": 0.333, "f": 0.278, "m": 0.833, "c": 0.5, "s": 0.5, "k": 0.5, "v": 0.5, "y": 0.5, "z": 0.5, "x": 0.5, "w": 0.722, "O": 0.778, "W": 0.944}.get(char, 0.556) for char in text) * 11 + 1.35
    words(100, "Operation", "and", "maintenance", "and", "configuration", "management")
    words(130, "W", "ork areas are kept clean at all times of the year")
    markdown, _ = read(tmp_path, page)
    assert "Operation and maintenance and configuration management" in markdown and "Work areas are kept clean" in markdown


def test_a_short_paragraph_set_wider_than_the_list_below_is_joined():
    from types import SimpleNamespace

    from app.pdf_glyphs import CellLine
    from app.pdf_paragraphs import Line, joined
    rows = [("본인은 귀 기관의 입찰공고 및 제안요청서 등 제반 사항을 모두 승낙", 80, 480, 100), ("하오며 아래 별지 서류를 구비하여 입찰 참가를 신청합니다", 60, 400, 124)]
    rows[1] = (rows[1][0] + " 이 뜻을 분명히 확인하", 60, 480, 124)
    rows += [("였음을 증명합니다", 60, 140, 148)]
    rows += [(f"{k}. 붙임 서류의 이름을 길게 적은 {name} 한 부와 그 사본", 100, 380, 174 + 18 * k) for k, name in enumerate("가나다라마", start=1)]
    lines = [Line(text, CellLine(text, left, right, 10, 30, 30, False, 9 if text.startswith("였") else 10), base - 8, base) for text, left, right, base in rows]
    out = joined(lines, SimpleNamespace(space=0.3))
    assert "승낙하오며 아래" in out[0] and out[0].endswith("확인하였음을 증명합니다") and len(out) == 6


def test_a_turned_line_split_in_two_is_one_line():
    from app.pdf_glyphs import Glyph, whole_lines
    turned = [(k, char, Glyph(k, char, 25.0, -72.0 - 6 * k, 37.0, -72.0 - 6 * k, 9.0, False)) for k, char in enumerate("WHOReport")]
    assert ["".join(char for _, char, _ in line) for line in whole_lines([turned[:2], turned[2:]])[0]] == ["WHOReport"]


def _border_ring(*boxes):
    """칸마다 바깥·안쪽 사각형을 한 경로에 모아 칠한 테두리(짝홀 채우기). 도형의 상자는 표 전체를 덮지만 칠해진 곳은 선뿐이다."""
    path = ""
    for x0, y0, x1, y1 in boxes:
        path += f"{x0} {842 - y1} {x1 - x0} {y1 - y0} re {x0 + 0.6} {842 - y1 + 0.6} {x1 - x0 - 1.2} {y1 - y0 - 1.2} re "
    return path + "f*"


def test_table_borders_painted_as_one_shape_after_the_text_do_not_hide_it(tmp_path):
    page = Page()
    boxes = [(60 + 110 * c, 100 + 24 * r, 170 + 110 * c, 124 + 24 * r) for r in range(3) for c in range(3)]
    for k, (x0, y0, _, _) in enumerate(boxes):
        page.text(x0 + 8, y0 + 16, f"Value {k}", 9)
    page.raw(_border_ring(*boxes))
    page.text(60, 300, "Old draft value", 9).raw("1 1 1 rg").box(55, 288, 200, 306, "f").raw("0 0 0 rg")       # 흰 상자로 덮은 글은 여전히 가린 글이다
    result = parsed(tmp_path, page)
    assert all(f"Value {k}" in result.markdown for k in range(9)) and "Old draft value" not in result.markdown
    assert sum("가린 글자" in warning for warning in result.warnings) == 1


def _statistics(page, elbow=False):
    """세로선이 머리글에만 있고 본문은 큰 칸 하나인 통계표. elbow: 첫 묶음 이름의 칸이 옆 칸들 위까지 ㄱ자로 이어진다."""
    xs, top, head, bottom = [60, 120, 180, 240, 300, 360], 100, 140, 300
    page.line(60, top, 360, top).line(60, head, 360, head).line(60, bottom, 360, bottom).line(60, top, 60, bottom).line(120, top, 120, bottom).line(360, top, 360, bottom)
    names = ["", "전체", "취업자", "실업자", "비율"]
    if elbow:
        page.line(180, 108, 300, 108)
    for k, x in enumerate(xs[2:5], start=2):
        page.line(x, 108 if elbow and k in (2, 3) else top, x, head)
    for x, name in zip(xs, names):
        if name:
            page.text(x + 8, 128, name, 9)
    years = ["2021", "2022", "2023", "2024. 3", "4", "5", "2025. 1", "2", "3"]
    for k, year in enumerate(years):
        y = 156 + 12 * k + 8 * (k > 2) + 8 * (k > 5)
        for x, text in zip(xs, (year, f"4{k},080", f"2{k},310", f"1,0{k}7", f"6{k}.8")):
            page.text(x + 14, y, text, 9)
    return page, years


@pytest.mark.parametrize("elbow", [False, True])
def test_values_under_columns_ruled_only_in_the_header_stay_in_their_columns(tmp_path, elbow):
    page, years = _statistics(Page(), elbow)
    markdown, spots = read(tmp_path, page)
    found = rows(markdown)
    assert found[-9:] == [[year, f"4{k},080", f"2{k},310", f"1,0{k}7", f"6{k}.8"] for k, year in enumerate(years)] and found[-10] == ["", "전체", "취업자", "실업자", "비율"] and spots == []


def test_names_spread_over_a_narrow_header_cell_are_read_as_words(tmp_path):
    xs = [60, 110, 160, 210]
    cells = [(0, 0, "하도급\n거 래\n계 약\n당사자"), (0, 1, "계절조정\n참 가 율\n(%)"), (0, 2, "60 세\n이 상"), (1, 0, "비 품 관 리", 1, 2), (1, 2, "본사 및\n그 외")]
    markdown, _ = read(tmp_path, Page().table(xs, [100, 156, 190], cells, size=9))
    assert rows(markdown) == [["하도급 거래 계약 당사자", "계절조정 참가율 (%)", "60 세 이상"], ["비 품 관 리", "", "본사 및 그 외"]]


def test_a_signature_block_without_colons_is_not_a_table(tmp_path):
    page = Page()
    for y, cells in ((100, ((380, "년"), (420, "월"), (460, "일"))), (120, ((250, "신청인"), (400, "(서명 또는"), (455, "인)"))), (142, ((60, "주식회사 가나다"), (160, "대표이사"), (250, "귀하")))):
        for x, text in cells:
            page.text(x, y, text, 9)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [] and spots == []


def test_a_raised_mark_followed_by_a_comma_and_a_space_is_raised(tmp_path):
    page = Page().text(60, 100, "Tested -", 9).text(94.2, 97, "g", 6).text(97.6, 97, ",", 6).text(101, 97, "j", 6)
    assert "ᵍ, ʲ" in read(tmp_path, page)[0]


def test_bars_painted_into_a_schedule_are_reported(tmp_path):
    def schedule(bars):
        page = Page()
        for row, column in bars:
            page.raw("0.7 g").box(160 + 40 * column, 120 + 20 * row, 200 + 40 * column, 140 + 20 * row, "f").raw("0 g")
        return page.table([60, 160, 200, 240, 280, 320], [100, 120, 140, 160, 180], [(0, c, name) for c, name in enumerate(["추진 내용", "5월", "6월", "7월", "8월"])]
                          + [(r, 0, name) for r, name in enumerate(["진단", "구축", "점검"], start=1)] + [(r, c, "") for r in (1, 2, 3) for c in (1, 2, 3, 4)], size=9)
    markdown, spots = read(tmp_path, schedule([(0, 0), (1, 1), (1, 2), (2, 3)]))
    assert rows(markdown)[1] == ["진단", "", "", "", ""] and [spot["kind"] for spot in spots] == ["table_layout"] and "4곳" in spots[0]["message"]
    assert read(tmp_path, schedule([(0, 3), (1, 3), (2, 3)]))[1] == [] and read(tmp_path, schedule([]))[1] == []


def test_words_cut_at_the_end_of_a_cell_line_are_joined_and_whole_words_are_not(tmp_path):
    from collections import Counter

    from app.pdf_glyphs import broken
    words = Counter(["프로세스를", "유지관리"])
    for usual in (True, False):
        assert broken("분야의 경험을 보", "유하여야 함", words, usual) and broken("즉시 투입 이행할 수 있어", "야 하며", words, usual) and broken("적합하다고 판단되는 요원", "에 대해서는", words, usual)
        assert not broken("최근 3년간의", "자본금 및 매출액", words, usual) and not broken("자 산 매 출 액", "당기순이익", words, usual) and not broken("특정 업무의", "프로세스를 점검", words, usual)
    assert broken("위험 관리를 수행", "방안과 함께", words, True) and not broken("위험 관리를 수행", "방안과 함께", words, False)
