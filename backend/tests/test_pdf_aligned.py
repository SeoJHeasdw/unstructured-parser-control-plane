"""선으로 다 나뉘지 않은 PDF 표: 글자가 놓인 자리로 열과 행을 정하고, 정할 수 없으면 사람에게 알린다."""
import pytest

from app.adapters.base import ParserError
from app.adapters.pdf_text import parse_pdf_text
from app.config import Settings
from app.run_plan import source_dialect
from app.source_text import read_source
from app.verify import verify
from tests.pdf_fixtures import Page, drawn_pdf, raster_pdf

HEAD = ["No", "Asset", "Result", "Verdict"]
ROWS = [["1", "EQ-101", "12.5 bar", "PASS"], ["2", "EQ-102", "", "FAIL"], ["3", "", "9.8 bar", "PASS"], ["4", "EQ-104", "10.1 bar", ""],
        ["5", "EQ-105", "7.7 bar", "PASS"]]
XS = [60, 110, 220, 330]


def read(tmp_path, *pages, options=None, earlier=False, also=frozenset()):
    """(결과, 표 구조 의심점). earlier: 정렬로 표를 읽기 전 실행처럼 설정 기록 없이 대조한다. also: 함께 날 수 있는 다른 의심점."""
    path = tmp_path / "쪽.pdf"
    path.write_bytes(drawn_pdf(*pages))
    settings = Settings(runtime_dir=tmp_path / "rt")
    parsed = parse_pdf_text(path, settings, options)
    policies = {"pdf_tables": "cells", **({} if earlier else {"pdf_aligned_tables": "cells", **(options or {})})}
    source = read_source(path, "PDF", settings, source_dialect("PDF", {**parsed.evidence, "policies": policies}))
    spots = verify(source, parsed.markdown, [loc.model_dump() for loc in parsed.locations], parsed.parser, "PDF", parsed.evidence)["spots"]
    assert {spot["kind"] for spot in spots} <= {"table_layout", "formula_layout", "drawing_layout"} | also
    return parsed.markdown, spots


def rows(markdown):
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in markdown.split("\n") if line.startswith("|") and "---" not in line]


def placed(page, table, xs=XS, top=100, pitch=18, size=10):
    for number, row in enumerate(table):
        for x, text in zip(xs, row):
            if text:
                page.text(x, top + pitch * number, text, size)
    return page


def test_a_table_without_rules_keeps_the_place_of_blank_cells(tmp_path):
    page = placed(Page().text(60, 70, "Monthly check of the assets in the clean room and the utility area."), [HEAD, *ROWS])
    page.text(60, 230, "Every value was measured with a calibrated instrument and filed.")
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [HEAD, *ROWS] and spots == []
    assert markdown.startswith("Monthly check") and markdown.endswith("filed.")


@pytest.mark.parametrize("draw", ["frame", "header", "shade"])
def test_a_table_with_only_a_few_rules_is_read_by_alignment(tmp_path, draw):
    page = Page()
    if draw == "frame":
        page.box(55, 86, 400, 196).line(55, 106, 400, 106)
    elif draw == "header":
        page.line(55, 106, 400, 106)
    else:
        for number in range(1, 6, 2):
            page.raw("0.9 g").box(55, 88 + 18 * number, 400, 106 + 18 * number, "f").raw("0 g")
    markdown, spots = read(tmp_path, placed(page, [HEAD, *ROWS]))
    assert rows(markdown) == [HEAD, *ROWS] and spots == []


def test_rows_packed_between_the_header_rule_and_the_frame_are_separated(tmp_path):
    page = Page().box(55, 86, 400, 196).line(55, 106, 400, 106)
    for x in (100, 210, 320):
        page.line(x, 86, x, 196)
    markdown, spots = read(tmp_path, placed(page, [HEAD, *ROWS]))
    assert rows(markdown) == [HEAD, *ROWS] and spots == []


def test_wrapped_text_stays_in_the_cell_it_belongs_to(tmp_path):
    long = ["Leak found at the joint so the", "part was replaced and tested", "Calibration expired so another", "instrument was used instead"]
    page = Page()
    for number, (name, first, second) in enumerate([("EQ-101", *long[:2]), ("EQ-102", *long[2:]), ("EQ-103", *long[:2]), ("EQ-104", *long[2:])]):
        top = 120 + 34 * number
        page.text(60, top + 6, name).text(330, top + 6, "PASS").text(130, top, first).text(130, top + 12, second)   # 세로 가운데 맞춤
    page.text(60, 100, "Asset").text(130, 100, "Action").text(330, 100, "Verdict")
    markdown, spots = read(tmp_path, page)
    assert rows(markdown)[:3] == [["Asset", "Action", "Verdict"], ["EQ-101", " ".join(long[:2]), "PASS"], ["EQ-102", " ".join(long[2:]), "PASS"]]
    assert len(rows(markdown)) == 5 and spots == []


def test_narrow_columns_printed_from_a_sheet_are_told_apart(tmp_path):
    """오른쪽 맞춤 숫자와 왼쪽 맞춤 글 사이가 낱말 사이만큼 좁다. 값과 단위 사이는 열 경계가 아니다."""
    table = [("7", "washer"), ("120", "steam boiler"), ("35", "pump"), ("8", "mixer"), ("246", "cooler")]
    page = Page().text(60, 100, "Asset").text(118, 100, "Qty").text(150, 100, "Name").text(240, 100, "Limit").text(60, 70, "1. Stock list of the area")
    for number, (count, name) in enumerate(table):
        y = 118 + 14 * number
        page.text(60, y, f"EQ-10{number}").text(140 - 5.56 * len(count), y, count).text(142.6, y, name).text(240, y, f"{number + 2}.5 bar")
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [["Asset", "Qty", "Name", "Limit"]] + [[f"EQ-10{n}", count, name, f"{n + 2}.5 bar"] for n, (count, name) in enumerate(table)]
    assert spots == []


def test_a_group_name_written_once_belongs_to_every_row_of_its_group(tmp_path):
    items = [("Assay", "99.1"), ("Purity", "98.7"), ("Water", "0.4")] * 2
    page = Page().text(60, 100, "Stage").text(140, 100, "Item").text(240, 100, "Result")
    for number, (item, value) in enumerate(items):
        page.text(140, 118 + 18 * number, item).text(240, 118 + 18 * number, value)
    page.text(60, 118 + 18, "Raw").text(60, 118 + 18 * 4, "Final")
    markdown, spots = read(tmp_path, page)
    assert rows(markdown)[1:] == [["Raw" if n < 3 else "Final", *item] for n, item in enumerate(items)] and spots == []


def test_a_note_beside_a_ruled_table_is_not_a_column(tmp_path):
    page = placed(Page(), [HEAD, *ROWS])
    for y in (86, 106, 124, 142, 160, 178, 196):
        page.line(55, y, 400, y)
    for number, note in enumerate(["Margin note", "copy for review", "ref 0.80", "checked twice"]):
        page.text(440, 100 + 18 * number, note)
    markdown, _ = read(tmp_path, page)
    assert rows(markdown) == [HEAD, *ROWS] and "Margin note" in markdown


def _prose(columns, width):
    page, words = Page(), "the record is kept by the owner and every value outside its limit gets a cause and a plan before the next review of the area".split()
    for column in range(columns):
        for line in range(12):
            text, at = "", (column * 7 + line * 5) % len(words)
            while len(text) + len(words[at % len(words)]) < width:
                text, at = f"{text} {words[at % len(words)]}".strip(), at + 1
            page.text(50 + column * 500 / columns, 100 + 14 * line, text, 9)
    return page


def _diagram():
    page = Page()
    for row in range(3):
        for column in range(3):
            left, top = 60 + 160 * column, 100 + 80 * row
            page.box(left, top, left + 110, top + 40).text(left + 20, top + 24, f"Step {row}{column}")
    return page


def _signatures():
    return Page().text(60, 100, "Prepared Kim").text(240, 100, "Reviewed Lee").text(420, 100, "Approved Park") \
        .text(60, 116, "2026-03-02").text(240, 116, "2026-03-03").text(420, 116, "2026-03-05")


def _pairs():
    return placed(Page(), [["Document", "SOP-QC-0040"], ["Revision", "Rev.5"], ["Title", "Cleaning"], ["Owner", "Quality"]], [60, 200])


@pytest.mark.parametrize("page", [_prose(2, 48), _prose(3, 30), _diagram(), _signatures(), _pairs()], ids=["two", "three", "diagram", "signatures", "pairs"])
def test_pages_that_only_look_aligned_are_not_tables(tmp_path, page):
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [] and spots == []


def test_a_table_that_cannot_be_decided_stays_text_and_goes_to_a_person(tmp_path):
    """줄 간격이 모두 같고 첫 열이 비어, 아래 줄이 다른 행인지 이어지는 글인지 정할 수 없다."""
    lines = [("A", "sampling of the upper tank", "hold"), ("", "area before cleaning", "open"), ("", "sampling of the lower tank", "hold"),
             ("", "area after the cleaning ran", "done"), ("B", "rinse", "open"), ("", "swab of the lower tank wall", "hold"), ("", "area", "")]
    page = placed(Page(), [("Id", "Point", "State"), *lines], [60, 120, 300], pitch=12)
    markdown, spots = read(tmp_path, page)
    if rows(markdown):                      # 칸으로 정했다면 원본의 줄이 그대로 행이어야 한다
        assert rows(markdown) == [["Id", "Point", "State"], *map(list, lines)]
    else:
        assert [(spot["kind"], spot["severity"], spot["page"]) for spot in spots] == [("table_layout", "medium", 1)] and spots[0]["line"] and spots[0]["bbox"]


def test_lists_side_by_side_in_a_ruled_row_are_reported_once_per_table(tmp_path):
    cells = [(0, 0, "Area"), (0, 1, "Item"), (0, 2, "Result")]
    for row in (1, 2):
        cells += [(row, 0, f"Hall {row}"), (row, 1, "Assay\nPurity\nWater"), (row, 2, "27.5\n10.8\n12.0")]
    markdown, spots = read(tmp_path, Page().table([60, 130, 200, 260], [100, 120, 162, 204], cells))
    assert rows(markdown)[1] == ["Hall 1", "Assay Purity Water", "27.5 10.8 12.0"]
    assert [(spot["kind"], spot["severity"]) for spot in spots] == [("table_layout", "high")] and "2곳" in spots[0]["message"]


def test_numbers_on_separate_lines_of_a_cell_are_never_joined(tmp_path):
    page = Page().table([60, 90, 200], [100, 160], [(0, 0, "27.5\n10.8\n12.0"), (0, 1, "three readings")])
    assert rows(read(tmp_path, page)[0])[0][0] == "27.5 10.8 12.0"
    page = Page().table([60, 98, 200], [100, 160], [(0, 0, "123456\n789"), (0, 1, "one long number")])
    assert rows(read(tmp_path, page)[0])[0][0] == "123456789"


def test_earlier_runs_are_told_which_tables_to_parse_again(tmp_path):
    page = Page().box(55, 86, 400, 196).line(55, 106, 400, 106)
    for x in (100, 210, 320):
        page.line(x, 86, x, 196)
    packed = placed(page, [HEAD, *ROWS])
    plain = placed(Page(), [HEAD, *ROWS])
    markdown, spots = read(tmp_path, packed, plain, options={"pdf_aligned_tables": "lines"}, earlier=True)
    assert len(rows(markdown)) == 2 and [(spot["page"], spot["severity"]) for spot in spots] == [(1, "high"), (2, "medium")]
    assert all("다시 파싱하면" in spot["message"] for spot in spots)


def _spread_sheet(blank_row: int | None = None, blank_column: int = 0):
    """Excel 기본 모양: 머리글은 왼쪽, 숫자는 오른쪽 맞춤이고 선이 없다. blank_column 열은 값이 하나도 없다."""
    starts, names = [60 + 48 * k for k in range(8)], ["1st", "2nd", "3rd", "4th", "1st", "2nd", "3rd", "4th"]
    page = Page().text(starts[0], 86, "Heat (C)").text(starts[4], 86, "Flow (L)")
    for x, name in zip(starts, names):
        page.text(x, 100, name)
    values = [["" if column == blank_column else f"{(7 * row + 3 * column) % 11}.{(row + column) % 10}" for column in range(8)] for row in range(9)]
    for number, row in enumerate(values, start=1):
        if number - 1 == blank_row:
            continue
        for x, text in zip(starts, row):
            if text:
                page.text(x + 45 - 5.0 * len(text), 100 + 14 * number, text)
    kept = [row for number, row in enumerate(values) if number != blank_row]
    return page, [["Heat (C)", "", "", "", "Flow (L)", "", "", ""], names, *kept]


@pytest.mark.parametrize("blank", [0, 1, 4, 7])
def test_numbers_stay_under_their_own_header_when_a_column_is_empty(tmp_path, blank):
    """왼쪽 맞춤 머리글은 옆 열의 오른쪽 맞춤 숫자와 거의 붙어 보인다. 빈 열까지 있으면 값이 한 열씩 밀렸다."""
    page, table = _spread_sheet(blank_column=blank)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == table and spots == []


def test_a_blank_row_does_not_cut_the_table_in_two(tmp_path):
    page, table = _spread_sheet(blank_row=4)
    assert rows(read(tmp_path, page)[0]) == table


def test_lines_stored_out_of_order_are_read_from_top_to_bottom(tmp_path):
    lines = ["Answers", "Checked. 1.2 bar", "0.5 % or less", "Every six months", "Quality lead and facility owner"]
    page = Page()
    for number in (0, 4, 1, 2, 3):
        page.text(60, 100 + 40 * number, lines[number])
    markdown, spots = read(tmp_path, page)
    assert [line for line in markdown.split("\n") if line] == lines and spots == []


def test_two_columns_of_prose_keep_the_stored_order(tmp_path):
    left, right = [f"Left paragraph line {n} goes on" for n in range(6)], [f"Right paragraph line {n} goes on" for n in range(6)]
    page = Page()
    for x, column in ((60, left), (320, right)):
        for number, text in enumerate(column):
            page.text(x, 100 + 13 * number, text)
    assert [line for line in read(tmp_path, page)[0].split("\n") if line] == [*left, *right]


def test_an_empty_sheet_is_not_an_unread_scan(tmp_path):
    """양면 인쇄의 빈 뒷면까지 '글자를 놓친 쪽'으로 알리면 볼 곳이 묻힌다."""
    markdown, spots = read(tmp_path, Page().text(60, 100, "Cover"), Page(), Page().text(60, 100, "Body"))
    assert spots == [] and "Cover" in markdown and "Body" in markdown


def test_a_page_whose_picture_cannot_be_drawn_is_not_blank(tmp_path):
    """풀지 못하는 방식으로 저장한 스캔은 하얗게 그려진다. 빈 쪽으로 넘기면 한 쪽이 아무 표시 없이 사라진다."""
    path = tmp_path / "스캔.pdf"
    data = raster_pdf("PRESSURE 17 bar")
    path.write_bytes(data.replace(b"/Filter /FlateDecode", b"/Filter /JBIG2Decode"))
    with pytest.raises(ParserError) as error:
        parse_pdf_text(path, Settings(runtime_dir=tmp_path / "rt"))
    assert error.value.code == "no_text"
    assert [unit.kind for unit in read_source(path, "PDF", Settings(runtime_dir=tmp_path / "rt")).units] == ["scan"]


def test_text_next_to_a_number_starts_at_its_own_header(tmp_path):
    """숫자 열 오른쪽에 글 열이 오면 '37 펌프'처럼 거의 붙어 보인다. 옆 칸이 비면 긴 글은 그 위로 넘친다."""
    xs = [60, 118, 166, 262, 330]
    head, table = ["No", "Max", "Asset", "Verdict", "Note"], [["EQ-1", "6841", "Pump", "FAIL", ""], ["EQ-2", "37", "Stirrer 2", "", "Kept"], ["EQ-3", "", "Heat exchanger of line 4 north", "", ""],
                                                                  ["EQ-4", "921", "Pump", "PASS", ""], ["EQ-5", "67", "Stirrer 2", "PASS", "Kept"]]
    page = placed(Page(), [head], xs)
    for number, row in enumerate(table, start=1):
        for column, (x, text) in enumerate(zip(xs, row)):
            if text:
                page.text(x + 46 - 5.56 * len(text) if column == 1 else x, 100 + 18 * number, text)
    markdown, spots = read(tmp_path, page)
    assert rows(markdown) == [head, *table] and spots == []


def test_struck_text_is_marked_but_rules_and_underlines_are_not(tmp_path):
    page = Page().text(60, 100, "Limit 0.50 bar now 0.75 bar").line(84, 96.6, 120.5, 96.6).text(60, 130, "Underlined words").line(60, 131.5, 140, 131.5)
    page.box(55, 160, 300, 200).line(150, 160, 150, 200).line(55, 180, 300, 180)
    for y, row in ((174, ("Team", "QC 1")), (194, ("Role", "Lead"))):
        page.text(60, y, row[0]).text(155, y, row[1])
    page.line(155, 170.6, 176, 170.6)
    markdown, spots = read(tmp_path, page)
    assert "Limit ~~0.50 bar~~ now 0.75 bar" in markdown and "\nUnderlined words" in markdown
    assert rows(markdown) == [["Team", "~~QC 1~~"], ["Role", "Lead"]] and spots == []


UNDERLINED = [["Document No. :", "RFP-2031"], ["Supplier Name :", "Hanbit Biologics Co., Ltd"], ["", "and"], ["Sponsor Name :", "Northwind Ireland Pharmaceuticals"]]


def underlined(table, pitch, size, start=206, bare=("and",)):
    """값마다 아래에 줄을 그은 표지. bare: 줄을 긋지 않은 글."""
    page = placed(Page(), table, [66, 206], pitch=pitch, size=size)
    for number, (_, value) in enumerate(table):
        if value not in bare:
            page.line(start, 103 + pitch * number, 500, 103 + pitch * number)
    return page


@pytest.mark.parametrize("extra", [[], [["Issue Date :", "09 Sep 2031"]], [["Issue Date :", "09 Sep 2031"], ["Due Date :", "30 Sep 2031"]]], ids=["last", "one-after", "two-after"])
@pytest.mark.parametrize("pitch, size, start", [(18, 14, 206), (24, 14, 206), (18, 10, 66), (24, 12, 66), (40, 10, 66)])
def test_a_line_without_a_rule_between_ruled_values_is_its_own_row(tmp_path, extra, pitch, size, start):
    table = [*UNDERLINED, *extra]
    markdown, spots = read(tmp_path, underlined(table, pitch, size, start))
    assert rows(markdown) == table and spots == []


@pytest.mark.parametrize("above, below", [("Northwind Ireland Pharmaceuticals and its", "affiliates"), ("Hanbit", "Biologics")], ids=["filled", "close"])
def test_a_value_folded_above_its_rule_stays_in_one_cell(tmp_path, above, below):
    """칸을 채워 접힌 글과, 행 간격보다 가까운 두 줄은 한 칸이다."""
    page = underlined([["Document No. :", "RFP-2031"], ["Project Name :", "K7 mAb"], ["Issue Date :", "09 Sep 2031"]], 28, 10, 66)
    folded = 28 if above.startswith("Northwind") else 12
    base = 156 + 28 + folded
    page.text(206, base - folded, above).text(66, base, "Sponsor Name :").text(206, base, below).line(66, base + 3, 500, base + 3)
    markdown, _ = read(tmp_path, page)
    assert rows(markdown)[-1] == ["Sponsor Name :", f"{above} {below}"]


def test_a_run_made_before_the_lone_line_rule_is_compared_by_its_own_rule(tmp_path):
    from app.pdf_page import READING
    path = tmp_path / "쪽.pdf"
    path.write_bytes(drawn_pdf(underlined(UNDERLINED, 24, 14)))
    settings = Settings(runtime_dir=tmp_path / "rt")
    evidence = {**parse_pdf_text(path, settings).evidence, "policies": {"pdf_tables": "cells", "pdf_aligned_tables": "cells"}}
    said = lambda reading: str(read_source(path, "PDF", settings, source_dialect("PDF", {**evidence, "reading": reading})).units)  # noqa: E731
    assert said(5) != said(READING)
