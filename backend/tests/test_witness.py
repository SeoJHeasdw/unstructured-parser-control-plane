"""파서와 다른 근거로 다시 보는 검증기: 파서와 원본 글자가 함께 틀렸을 때 알리는지, 맞는 결과에는 조용한지. 합성 파일만 쓴다."""
import io
import json
import re
from unittest.mock import patch

import pytest

from app import pdf_page
from app.config import Settings
from app.consumer import convert
from app.run_plan import source_dialect
from app.source_text import read_source
from app.verify import verify
from tests.pdf_fixtures import Page, drawn_pdf

pytest.importorskip("pypdfium2")

TABLE = [["Record", "Lower", "Upper", "Unit", "Rule", "Decision"],
         ["AA_01", "-70", "15.75", "MPa", "< 12", "PASS"],
         ["BB_02", "-20", "23.80", "kPa", "> 15", "FAIL"],
         ["CC_03", "-12", "15.75", "MPa", "< 12", "PASS"],
         ["DD_04", "-20", "34.80", "kPa", "> 15", "FAIL"]]
KINDS = {"grid_conflict", "not_drawn", "drawn_missing", "digit_shape", "cell_missing", "cell_unseen", "cell_value"}


def sheet(rows=TABLE, left=40, width=84, size=11.0, draw="line") -> Page:
    xs, ys = [left + width * k for k in range(len(rows[0]) + 1)], [80 + 32 * k for k in range(len(rows) + 1)]
    return Page().table(xs, ys, [(r, c, text) for r, row in enumerate(rows) for c, text in enumerate(row)], draw, size)


def check(tmp_path, data: bytes, name="표.pdf"):
    path, settings = tmp_path / name, Settings(runtime_dir=tmp_path / "rt", ocr_enabled=False)
    path.write_bytes(data)
    fmt = path.suffix[1:].upper()
    result = convert(path, settings)
    source = read_source(path, fmt, settings, source_dialect(fmt, result["evidence"]))
    return result["markdown"], verify(source, result["markdown"], result["locations"], result["parser"], fmt, result["evidence"])


def damaged(change):
    """파서와 원본 글자가 함께 쓰는 쪽 읽기가 표를 잘못 읽은 상황."""
    real = pdf_page.read_page

    def read(*args, **kwargs):
        page = real(*args, **kwargs)
        for table in page.tables:
            change(table.rows)
        return page
    return patch.object(pdf_page, "read_page", read)


def swap(rows, a, b):
    (r, c), (i, k) = a, b
    rows[r][c], rows[i][k] = rows[i][k], rows[r][c]


def put(row, column, text):
    return lambda rows: rows[row].__setitem__(column, text)


def cross(rows):
    for row in rows:
        row[1], row[2] = row[2], row[1]


def spill(rows):
    rows[2][1], rows[2][2] = rows[2][1] + " " + rows[2][2], ""


@pytest.mark.parametrize("change", [
    put(1, 1, "70"), put(1, 2, "157.5"), put(1, 3, "mPa"), put(1, 4, "> 12"), put(1, 5, "FAIL"), put(2, 0, "BB_20"), put(2, 1, "-21"),
    lambda rows: swap(rows, (1, 2), (2, 2)), lambda rows: swap(rows, (1, 5), (2, 5)), cross, spill,
    lambda rows: rows.insert(1, rows.pop(3)), lambda rows: rows.__setitem__(2, list(rows[1]))],
    ids="minus decimal unit comparison verdict identifier value exchange decisions columns boundary order repeat".split())
def test_a_mistake_shared_by_the_parser_and_the_source_text_is_reported(tmp_path, change):
    data = drawn_pdf(sheet())
    with damaged(change):
        _, result = check(tmp_path, data)
    found = [spot for spot in result["spots"] if spot["kind"] == "grid_conflict"]
    assert found and all(spot["page"] == 1 and spot["bbox"] and spot["source_layer"] == "rendered_pixels" for spot in found)
    grid = next(check for check in result["checks"] if check["id"] == "table_grid")
    assert grid["state"] == "conflict" and grid["conflict"]


def test_one_wrong_value_counts_as_one_cell(tmp_path):
    with damaged(put(2, 1, "-21")):
        _, result = check(tmp_path, drawn_pdf(sheet()))
    grid = next(check for check in result["checks"] if check["id"] == "table_grid")
    assert (grid["conflict"], grid["target"]) == (1, len(TABLE) * len(TABLE[0]))


@pytest.mark.parametrize("page", [
    sheet(), sheet(draw="thin"), sheet(left=20, width=90, size=8), sheet([[*row[:3]] for row in TABLE], width=170, size=14),
    Page().table([40, 140, 240, 340], [80, 110, 140, 170, 200], [(0, 0, "Item", 2, 1), (0, 1, "Limit", 1, 2), (1, 1, "Low"), (1, 2, "High"), (2, 0, "pH"), (2, 1, "6.8"), (2, 2, "7.2"),
                                                                (3, 0, "Purity"), (3, 1, "95.0"), (3, 2, "99.9")]),
    Page().table([40, 140, 340], [80, 110, 160], [(0, 0, "Step"), (0, 1, "Action"), (1, 0, "S-10"), (1, 1, "Hold at 25.0 C\nfor 30 min")]),
], ids=["lines", "thin", "small", "large", "merged", "wrapped"])
def test_the_same_values_in_another_look_stay_quiet(tmp_path, page):
    markdown, result = check(tmp_path, drawn_pdf(page))
    assert not KINDS & {spot["kind"] for spot in result["spots"]}
    grid = next(check for check in result["checks"] if check["id"] == "table_grid")
    assert grid["agreed"] and not grid["conflict"] and grid["derived_from"] == "independent"


def _mapped(shown: str, says: str) -> bytes:
    """화면에는 shown이 그려지지만 글자 층은 says라고 하는 숫자 하나가 든 글꼴."""
    page = Page().text(60, 100, "Lot 7704", 12)
    for k in range(6):
        page.text(60, 140 + 30 * k, f"Limit {shown}{shown}{k}", 12)
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def /CMapType 2 def\n1 begincodespacerange <00> <FF> endcodespacerange\n"
            b"2 beginbfrange <00> <%02X> <0000>\n<%02X> <FF> <%04X> endbfrange\n1 beginbfchar <%02X> <%04X> endbfchar\nendcmap end end"
            % (ord(shown) - 1, ord(shown) + 1, ord(shown) + 1, ord(shown), ord(says)))
    data = drawn_pdf(page)
    body = b"<< /Length %d >>\nstream\n" % len(cmap) + cmap + b"\nendstream"
    bodies = [part.split(b"\nendobj\n")[0] for part in data[:data.rindex(b"xref\n0 ")].split(b" 0 obj\n")[1:]] + [body]
    bodies[2] = bodies[2].replace(b"/Encoding", b"/ToUnicode %d 0 R /Encoding" % len(bodies))
    out, places = bytearray(b"%PDF-1.7\n"), []
    for number, item in enumerate(bodies, 1):
        places.append(len(out))
        out += b"%d 0 obj\n" % number + item + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(bodies) + 1) + b"".join(b"%010d 00000 n \n" % place for place in places)
    return bytes(out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(bodies) + 1, start))


@pytest.mark.parametrize("says, reported", [("7", False), ("8", True), ("9", True)])
def test_digits_whose_drawn_shape_differs_from_the_text_layer(tmp_path, says, reported):
    markdown, result = check(tmp_path, _mapped("7", says))
    assert f"Limit {says}{says}3" in markdown
    found = [spot for spot in result["spots"] if spot["kind"] == "digit_shape"]
    assert bool(found) is reported
    assert not found or f"'{says}'" in found[0]["message"] and "'7'" in found[0]["message"] and found[0]["severity"] == "high"


def test_text_the_page_does_not_show_is_reported_when_the_layer_check_misses_it(tmp_path):
    """가림을 찾는 쪽이 놓친 상황."""
    page = Page().text(60, 100, "Now 17", 12).text(60, 140, "Draft 71", 12).raw("1 1 1 rg 50 690 200 24 re f 0 0 0 rg").text(60, 200, "End", 12)
    with patch("app.pdf_layers._find_covered"):
        markdown, result = check(tmp_path, drawn_pdf(page))
    assert "Draft 71" in markdown and {"Draft", "71"} & {spot["result_hit"] for spot in result["spots"] if spot["kind"] == "not_drawn"}


def test_visible_text_taken_for_hidden_is_reported(tmp_path):
    def wrong(page, textpage, layers):
        import pypdfium2.raw as raw
        from app.pdf_layers import _handle
        for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT], textpage=textpage):
            if obj.extract() == "Limit 4457":
                layers.covered_objects.add(_handle(obj.raw))
    with patch("app.pdf_layers._find_covered", wrong):
        markdown, result = check(tmp_path, drawn_pdf(Page().text(60, 100, "Now 17", 12).text(60, 140, "Limit 4457", 12)))
    assert "4457" not in markdown and "4457" in {spot["source_hit"] for spot in result["spots"] if spot["kind"] == "drawn_missing"}


def test_a_font_missing_on_this_pc_is_not_a_hidden_text(tmp_path):
    """합성 한글 글꼴은 파일에 심지 않았다. 글꼴이 없는 PC에서는 아무것도 그려지지 않는다."""
    _, result = check(tmp_path, drawn_pdf(Page().text(60, 100, "안정성 시험 보고서", 12).text(60, 140, "Lot 17", 12)))
    assert not KINDS & {spot["kind"] for spot in result["spots"]}


def landscape(page: Page) -> bytes:
    """가로로 넓은 쪽을 세로 용지에 돌려 그리고 /Rotate 90으로 세운 PDF(가로 인쇄한 문서)."""
    turned = Page(page.height, page.width).raw(f"q 0 1 -1 0 {page.height} 0 cm")
    turned.content += page.content
    return drawn_pdf(turned.raw("Q"), rotate=90)


@pytest.mark.parametrize("make", [drawn_pdf, landscape])
def test_a_spot_is_marked_where_it_stands_on_the_original_page(tmp_path, make):
    """원본 보기(source-page-locate)가 칠하는 자리와 의심점의 상자가 같은 좌표다."""
    from app.original_view import find, locate
    with damaged(put(2, 1, "-21")):
        _, result = check(tmp_path, make(sheet()))
    spot = next(spot for spot in result["spots"] if spot["kind"] == "grid_conflict")
    (marked,), = locate(tmp_path / "표.pdf", 1, "", [], 0, tuple(spot["bbox"]))["hits"]
    (word,), = find(tmp_path / "표.pdf", 1, "BB_02")["hits"]
    assert marked[0] <= word[0] + 0.01 and marked[1] <= word[1] + 0.01 and marked[2] >= word[2] - 0.01 and marked[3] >= word[3] - 0.01
    assert (marked[2] - marked[0]) * (marked[3] - marked[1]) < 0.06


@pytest.mark.parametrize("rotate", [90, 180])
def test_a_page_shown_on_its_side_is_left_unverified(tmp_path, rotate):
    _, result = check(tmp_path, drawn_pdf(sheet(), rotate=rotate))
    grid = next(item for item in result["checks"] if item["id"] == "table_grid")
    assert grid["state"] == "unverified" and "옆으로 쓴 글" in grid["detail"] and not KINDS & {spot["kind"] for spot in result["spots"]}


def test_a_failed_witness_leaves_the_comparison(tmp_path):
    with patch("app.witness.pdf_sight._see", side_effect=RuntimeError("그리기 실패")):
        markdown, result = check(tmp_path, drawn_pdf(sheet()))
    assert "AA_01" in markdown and any(item["id"] == "witness" and item["state"] == "unverified" for item in result["checks"]) and result["spots"] == []


# ---------------------------------------------------------------- Excel

def book(edit) -> bytes:
    pytest.importorskip("docling")
    import openpyxl
    made = openpyxl.Workbook()
    sheet_ = made.active
    sheet_.append(["Code", "Value", "Note"])
    for k, value in enumerate((120, -5, 0.256), 2):
        sheet_.append([f"T-{k:03d}", value, "ok"])
    edit(sheet_)
    out = io.BytesIO()
    made.save(out)
    return out.getvalue()


def white(cell, form="General"):
    import openpyxl
    cell.font, cell.number_format = openpyxl.styles.Font(color="FFFFFFFF"), form


@pytest.mark.parametrize("form, value, shown", [("[Red]0", 120, True), ("0", 120, False), ("0;[Red]-0", 120, False), ("0;[Red]-0", -120, True), ("#,##0;[Red]-#,##0", -1200, True), ("[White]0", 120, False)])
def test_the_colour_written_in_a_number_format_decides_what_is_visible(tmp_path, form, value, shown):
    def edit(sheet_):
        sheet_["B2"].value = value
        white(sheet_["B2"], form)
    markdown, result = check(tmp_path, book(edit), "색.xlsx")
    assert (f"{abs(value):,}" in markdown or str(abs(value)) in markdown) is shown
    assert not {"cell_missing", "cell_unseen"} & {spot["kind"] for spot in result["spots"]}


def test_a_value_dropped_before_the_comparison_is_reported(tmp_path):
    """보이지 않는 글을 지운 사본에서 보이는 값까지 지운 상황: 파서도 원본 글자도 그 값을 모른다."""
    def edit(sheet_):
        white(sheet_["B2"], "[Red]0")
    with patch("app.xlsx_numfmt.BRACKET_COLOR", re.compile("(?!)")):
        markdown, result = check(tmp_path, book(edit), "색.xlsx")
    assert "120" not in markdown
    assert [(spot["kind"], spot["cell"], spot["source_layer"]) for spot in result["spots"] if spot["kind"] == "cell_missing"] == [("cell_missing", "B2", "raw_xml")]


@pytest.mark.parametrize("form, value", [("0.0%", 0.256), ("#,##0.00", -1234.5), ("(0.0)", 2.6), ("#,##0;(#,##0)", -1200), ("0.0,", 125000), ("0.00E+00", 0.00125), ("yyyy-mm-dd", 45000), ("0;-0;;@", 0), ("+0;-0;0", 7)])
def test_ordinary_number_formats_are_not_reported(tmp_path, form, value):
    def edit(sheet_):
        sheet_["B2"].value, sheet_["B2"].number_format = value, form
    _, result = check(tmp_path, book(edit), "수.xlsx")
    assert not KINDS & {spot["kind"] for spot in result["spots"]}


@pytest.mark.parametrize("form, value", [("0;-0;;@", 0), (";;;", 12), ("0;;", -3)])
def test_a_value_its_number_format_leaves_blank_is_an_empty_cell(tmp_path, form, value):
    def edit(sheet_):
        sheet_["B2"].value, sheet_["B2"].number_format = value, form
    markdown, result = check(tmp_path, book(edit), "빈칸.xlsx")
    assert "| T-002 |  | ok |" in markdown and result["spots"] == []
    assert next(item for item in result["checks"] if item["id"] == "raw_cells")["excluded"] == 1


def test_checks_are_plain_data(tmp_path):
    _, result = check(tmp_path, drawn_pdf(sheet()))
    checks = json.loads(json.dumps([item for item in result["checks"] if "target" in item]))
    assert {item["id"] for item in checks} >= {"table_grid", "drawn_text", "digit_shape"}
    assert all(item["target"] == item["agreed"] + item["conflict"] + item["unverified"] + item["excluded"] for item in checks)
