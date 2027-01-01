"""검증기가 보는 범위: 선 없는 표, 본문의 낱말과 순서, 글자 모양, 스캔의 양, Word·슬라이드·Excel의 저장된 글. 합성 파일만 쓴다.

결과만 고쳐 검증기(look)에 바로 넣는다. 검증기는 원본 글자의 값을 쓰지 않으므로 파서와 원본 글자가 함께 틀린 것과 같다."""
import dataclasses
import importlib.util
import io
from pathlib import Path
import random
from unittest.mock import patch

import pytest

from app.config import Settings
from app.consumer import convert
from app.run_plan import source_dialect
from app.source_text import read_source
from app.verify_rules.result import ResultView
from app.witness import look
from tests.pdf_fixtures import Page, drawn_pdf

pytest.importorskip("pypdfium2")
ROOT = Path(__file__).resolve().parents[2]
ROWS = [["Batch", "Assay", "Water", "Result"], ["LOT-101", "98.70", "0.31", "PASS"], ["LOT-102", "97.15", "0.44", "FAIL"], ["LOT-103", "99.02", "0.28", "PASS"], ["LOT-104", "96.88", "0.57", "FAIL"]]


def plain_table(rows=ROWS, xs=(60, 170, 280, 390), top=120, step=24) -> Page:
    """선이 하나도 없는 표."""
    page = Page().text(60, 80, "Release results by batch", 12)
    for r, row in enumerate(rows):
        for x, text in zip(xs, row):
            if text:
                page.text(x, top + step * r, text, 11)
    return page


def parsed(tmp_path, data: bytes, name="문서.pdf"):
    path, settings = tmp_path / name, Settings(runtime_dir=tmp_path / "rt", ocr_enabled=False)
    path.write_bytes(data)
    fmt = path.suffix[1:].upper()
    result = convert(path, settings)
    assert result["status"] == "completed"
    return result, read_source(path, fmt, settings, source_dialect(fmt, result["evidence"])), fmt


def seen(document, change=lambda text: text):
    """결과를 고친 뒤 검증기만 돌린 것: (의심점, 항목 이름 → 항목)."""
    result, source, fmt = document
    markdown = change(result["markdown"])
    assert change(result["markdown"]) == result["markdown"] or markdown != result["markdown"]
    locations = [{**loc, "end_line": max(loc["end_line"], len(markdown.split("\n")))} if len(result["locations"]) == 1 else loc for loc in result["locations"]]
    report = look(source, ResultView(source, markdown, locations, fmt), fmt, result["evidence"])
    return report.findings, {check["id"]: check for check in report.checks}


def swap(a, b):
    return lambda text: text.replace(a, "\0").replace(b, a).replace("\0", b)


def lines(edit):
    def change(text):
        rows = text.split("\n")
        edit(rows)
        return "\n".join(rows)
    return change


def exchange_rows(text, a="LOT-102", b="LOT-103"):
    rows = text.split("\n")
    i, k = (next(n for n, row in enumerate(rows) if name in row) for name in (a, b))
    rows[i], rows[k] = rows[k], rows[i]
    return "\n".join(rows)


# ---------------------------------------------------------------- 선 없는 표

def test_a_table_without_rules_is_counted_and_confirmed_by_place(tmp_path):
    found, checks = seen(parsed(tmp_path, drawn_pdf(plain_table())))
    assert found == [] and checks["table_place"]["agreed"] == checks["table_place"]["target"] == 20


@pytest.mark.parametrize("change", [
    swap("98.70", "97.15"), swap("0.31", "0.44"), swap("| 98.70 | 0.31 |", "| 0.31 | 98.70 |"), lambda t: t.replace("| 97.15 |", "| 91.75 |"), lambda t: t.replace("0.28", "0.82"), exchange_rows,
    lambda t: t.replace("| 99.02 | 0.28 |", "| 99.02 0.28 |  |"),
], ids="assays waters columns digits decimal rows joined".split())
def test_a_wrong_cell_in_a_table_without_rules_is_reported(tmp_path, change):
    found, checks = seen(parsed(tmp_path, drawn_pdf(plain_table())), change)
    assert [spot for spot in found if spot["kind"] == "grid_conflict"] and checks["table_place"]["conflict"]


def test_a_cell_the_check_cannot_place_is_shown_as_unverified(tmp_path):
    """긴 글을 다르게 이은 칸은 틀렸다고 하지 않지만, 확인하지 못했다고 센다."""
    _, checks = seen(parsed(tmp_path, drawn_pdf(plain_table())), lambda t: t.replace("Batch", "[안쪽 표 1] Batch"))
    assert checks["table_place"]["unverified"] >= 1 and "찾지 못함" in checks["table_place"]["detail"]


def test_lines_stacked_in_one_ruled_cell_are_confirmed_by_place(tmp_path):
    """선으로 나눈 한 칸에 네 줄이 있고 결과는 네 행으로 나눈 통계표."""
    xs, ys = [40, 120, 200, 300], [80, 110, 170, 230]
    cells = [(0, 0, "Year"), (0, 1, "Quarter"), (0, 2, "Rate")]
    for r, year in enumerate(("2025", "2026"), 1):
        cells += [(r, 0, year), (r, 1, "1Q\n2Q\n3Q\n4Q"), (r, 2, "\n".join(f"{r}.{k}7" for k in range(4)))]
    result, source, fmt = parsed(tmp_path, drawn_pdf(Page().table(xs, ys, cells)))
    split = "| Year | Quarter | Rate |\n| --- | --- | --- |\n" + "\n".join(f"| {year} | {k + 1}Q | {r}.{k}7 |" for r, year in enumerate(("2025", "2026"), 1) for k in range(4))
    document = {**result, "markdown": split, "locations": [{**result["locations"][0], "start_line": 1, "end_line": 10}]}, source, fmt
    found, checks = seen(document)
    assert found == [] and checks["table_grid"]["agreed"] == checks["table_grid"]["target"]
    found, _ = seen(document, swap("1.07", "2.07"))
    assert [spot for spot in found if spot["kind"] == "grid_conflict"]


def test_a_value_moved_into_the_empty_cell_beside_it_is_reported(tmp_path):
    rows = [["Batch", "Low", "High"], ["LOT-1", "11.5", "12.5"], ["LOT-2", "13.5", ""], ["LOT-3", "15.5", "16.5"], ["LOT-4", "17.5", "18.5"], ["LOT-5", "19.5", "20.5"]]
    page = Page().table([40, 140, 240, 340], [80 + 30 * k for k in range(7)], [(r, c, text) for r, row in enumerate(rows) for c, text in enumerate(row)])
    found, _ = seen(parsed(tmp_path, drawn_pdf(page)), lambda t: t.replace("| 13.5 |  |", "|  | 13.5 |"))
    assert any("다른 열" in spot["message"] for spot in found if spot["kind"] == "grid_conflict")


OPEN = [["Item", "Limit", "Basis"], ["Assay", "", "In-house"], ["Water", "0.50", "Ph.Eur"], ["Ash", "0.10", "In-house"], ["Lead", "0.05", "ICH Q3D"]]


def _open_sides() -> Page:
    """양옆 세로선을 긋지 않은 표."""
    page, xs, ys = Page(), [60, 180, 300, 420], [90 + 28 * k for k in range(6)]
    for y in ys:
        page.line(xs[0], y, xs[-1], y)
    for x in xs[1:-1]:
        page.line(x, ys[0], x, ys[-1])
    for r, row in enumerate(OPEN):
        for c, text in enumerate(row):
            page.text(xs[c] + 6, ys[r] + 18, text, 11)
    return page


def _table_as(rows):
    head, *body = ["| " + " | ".join(row) + " |" for row in rows]
    return lambda _: "\n".join([head, "| --- " * len(rows[0]) + "|", *body])


def _edited(rows, edit):
    rows = [list(row) for row in rows]
    edit(rows)
    return rows


def test_a_ruled_table_without_side_borders_is_compared_by_its_lines(tmp_path):
    found, checks = seen(parsed(tmp_path, drawn_pdf(_open_sides())), _table_as(OPEN))
    assert found == [] and checks["table_grid"]["agreed"] == checks["table_grid"]["target"] == 14


@pytest.mark.parametrize("edit", [
    lambda rows: rows.__setitem__(1, ["", "Assay", "In-house"]), lambda rows: rows.__setitem__(2, ["Water 0.50", "", "Ph.Eur"]), lambda rows: rows.insert(3, list(rows[2])),
    lambda rows: rows.__setitem__(3, ["0.10", "Ash", "In-house"]), lambda rows: rows.insert(1, rows.pop(4)), lambda rows: rows.__setitem__(4, ["Lead", "0.05", "Ph.Eur"]),
    lambda rows: rows.__setitem__(4, ["Load", "0.05", "ICH Q3D"]),
], ids="shifted joined twice swapped moved copied misread".split())
def test_a_cell_out_of_place_in_a_ruled_table_is_reported(tmp_path, edit):
    found, checks = seen(parsed(tmp_path, drawn_pdf(_open_sides())), _table_as(_edited(OPEN, edit)))
    assert [spot for spot in found if spot["kind"] == "grid_conflict"] and checks["table_grid"]["conflict"]


@pytest.mark.parametrize("lined, names, details", [
    (False, ["Digital system rollout"], ["Survey the current site", "Build the digital system", "Attend the review meeting", "Support the equipment"]),
    (True, ["Digital system rollout"], ["Survey the current site", "Build the digital system", "Attend the review meeting", "Support the equipment"]),
], ids="schedule schedule-lined".split())
def test_a_name_merged_down_the_rows_is_not_a_stray_or_a_repeat(tmp_path, lined, names, details):
    """세로로 병합한 이름은 화면에 한 번 그려도 결과의 행마다 되풀이해 적는다. 오른쪽 칸은 비워 둔 서식이다."""
    page, ys = Page(), [90 + 28 * k for k in range(6)]
    xs = [60 + 90 * k for k in range(len(names) + 1)] + [300, 380, 460]
    head = [*(f"Part {k}" for k in range(len(names))), "Detail", "May", "June"]
    for k, y in enumerate(ys if lined else ()):
        page.line(xs[0] if k in (0, 1, 5) else xs[len(names)], y, xs[-1], y)
    for x in xs if lined else ():
        page.line(x, ys[0], x, ys[-1])
    for x, text in zip(xs, head):
        page.text(x + 6, 108, text, 11)
    for x, name in zip(xs, names):
        for k, word in enumerate(name.split()):
            page.text(x + 6, 166 + 14 * k, word, 11)
    for k, text in enumerate(details):
        page.text(xs[len(names)] + 6, 136 + 28 * k, text, 11)
    found, _ = seen(parsed(tmp_path, drawn_pdf(page)), _table_as([head, *([*names, text, "", ""] for text in details)]))
    assert [spot for spot in found if spot["kind"] == "grid_conflict"] == []


def test_blank_rows_of_a_form_drawn_once_each_are_not_repeats(tmp_path):
    """이름 두 열을 세로로 병합하고 나머지를 비워 둔 낮은 행 셋: 결과의 세 행은 글이 모두 같다."""
    xs, ys = [60, 160, 260, 360, 460], [90, 130, 150, 170, 190, 230, 270, 310]
    head, below = ["Group", "Factor", "Part", "Rate"], [["Sales", "Amount", "Total", "Won"], ["Orders", "Count", "Sum", "Each"], ["Credit", "Grade", "Bond", "Note"]]
    page = Page()
    for k, y in enumerate(ys):
        page.line(xs[2] if k in (2, 3) else xs[0], y, xs[-1], y)
    for x in xs:
        page.line(x, ys[0], x, ys[-1])
    for top, row in zip((90, 190, 230, 270), (head, *below)):
        for x, text in zip(xs, row):
            page.text(x + 6, top + 24, text, 11)
    for x, text in ((166, "Members"), (66, "Skills")):
        page.text(x, 164, text, 11)
    for k in range(3):
        page.text(266, 144 + 20 * k, "Division", 11)
    found, _ = seen(parsed(tmp_path, drawn_pdf(page)), _table_as([head, *[["Skills", "Members", "Division", ""]] * 3, *below]))
    assert [spot for spot in found if spot["kind"] == "grid_conflict"] == []


STEPS = [["Phase", "Action", "Owner"], ["Harvest", "Transfer the pooled harvest into the hold vessel", "Production"], ["Capture", "Load the clarified harvest onto the first column", "Purification"],
         ["Polish", "Collect the flow through between the two marks", "Purification"], ["Fill", "", "Production"], ["Label", "Print two labels for every filled container", "Packaging"]]


@pytest.mark.parametrize("edit, reported", [
    (lambda rows: None, False), (lambda rows: rows.__setitem__(1, rows[1][::-1]), True), (lambda rows: (rows[2].__setitem__(1, STEPS[3][1]), rows[3].__setitem__(1, STEPS[2][1])), True),
    (lambda rows: rows.__setitem__(4, ["Fill", "Production", ""]), True), (lambda rows: rows.insert(3, list(rows[2])), True), (lambda rows: rows.__setitem__(4, ["", "Fill", "Production"]), True),
], ids="same reversed crossed right-to-left twice left-to-right".split())
def test_sentences_out_of_place_in_a_table_without_lines_are_reported(tmp_path, edit, reported):
    found, _ = seen(parsed(tmp_path, drawn_pdf(plain_table(STEPS, (50, 120, 420), step=30))), _table_as(_edited(STEPS, edit)))
    assert bool([spot for spot in found if spot["kind"] == "grid_conflict"]) is reported


def test_a_name_centred_over_merged_columns_is_not_a_shift(tmp_path):
    page = plain_table([["Batch", "Assay", "Water", "Result"], *[[f"LOT-{k}", f"9{k}.7", f"0.3{k}", "PASS"] for k in range(1, 6)]]).text(225, 264, "Not tested", 11).text(60, 264, "LOT-6", 11)
    rows = [["Batch", "Assay", "Water", "Result"], *[[f"LOT-{k}", f"9{k}.7", f"0.3{k}", "PASS"] for k in range(1, 6)], ["LOT-6", "Not tested", "", ""]]
    assert [spot for spot in seen(parsed(tmp_path, drawn_pdf(page)), _table_as(rows))[0] if spot["kind"] == "grid_conflict"] == []


@pytest.mark.parametrize("rows, reported", [(ROWS, True), ([[f"{k}.", f"Chapter about topic {'abcde'[k]}", str(3 + 4 * k)] for k in range(5)], False), (ROWS[:3], False)], ids=["values", "contents", "short"])
def test_a_table_written_as_plain_lines_is_reported(tmp_path, rows, reported):
    """줄을 맞춰 놓은 표를 글줄로 이어 적으면 어느 값이 어느 열의 것인지 잃는다. 목차는 표가 아니다."""
    flat = "Release results by batch\n\n" + "\n\n".join(" ".join(row) for row in rows)
    found, checks = seen(parsed(tmp_path, drawn_pdf(plain_table(rows))), lambda _: flat)
    assert bool([spot for spot in found if spot["kind"] == "table_layout" and spot["bbox"]]) is reported
    assert not reported or checks["table_place"]["conflict"] == 20


# ---------------------------------------------------------------- 본문

BODY = ["The hold time must not exceed 48.5 hours at 25 C.", "Record the reading as > 12 kPa before release.", "Samples taken on site are kept for 730 days."]


@pytest.fixture
def body(tmp_path):
    page = Page()
    for k, text in enumerate(BODY):
        page.text(60, 100 + 60 * k, text, 11)
    return parsed(tmp_path, drawn_pdf(page))


@pytest.mark.parametrize("change, kind", [
    (lambda t: t.replace("48.5", "45.8"), "not_drawn"), (lambda t: t.replace("> 12", "< 12"), "drawn_missing"), (lambda t: t.replace("Samples", "Simples"), "drawn_missing"),
    (lambda t: t.replace("730", "7 30"), "not_drawn"), (lambda t: t.replace(BODY[1], ""), "drawn_missing"), (lambda t: t + "\n\n" + BODY[2], "not_drawn"), (lambda t: t.replace("days", "days 37.4"), "not_drawn"),
], ids="number comparison word split dropped twice invented".split())
def test_a_body_mistake_the_source_text_shares_is_reported(body, change, kind):
    found, _ = seen(body, change)
    assert kind in {spot["kind"] for spot in found}


@pytest.mark.parametrize("change", [lambda t: t.replace("hold time", "**hold time**"), lambda t: t.replace("must not", "must  not"), lambda t: t.replace("> 12", "＞ 12")], ids="bold spaces width".split())
def test_the_same_body_written_another_way_stays_quiet(body, change):
    assert seen(body, change)[0] == []


@pytest.mark.parametrize("change, reported", [(lambda t: t, False), (lambda t: t.replace("5.9 7.51", "5.97.51"), True), (lambda t: t.replace("-14", "14"), True), (lambda t: t.replace("26.5", "-26.5"), True), (lambda t: t.replace("26.5", "- 26.5"), False)],
                         ids="same joined lost-minus made-minus bullet".split())
def test_a_joined_number_or_a_changed_sign_is_reported(tmp_path, change, reported):
    page = Page().text(60, 100, "Rates 5.9 7.51 for the period", 11).text(60, 130, "Change was -14 in total", 11).text(60, 160, "Yield was 26.5 in total", 11)
    found, _ = seen(parsed(tmp_path, drawn_pdf(page)), change)
    assert bool([spot for spot in found if spot["kind"] == "not_drawn"]) is reported


LEFT = ["The left column begins with a sentence", "that continues over several lines of", "text so that the reader keeps going", "down to the end of this paragraph now"]
RIGHT = ["Another subject is treated on the right", "where each of the lines is also long", "enough to look like a normal column", "and it ends at about the same height"]


@pytest.mark.parametrize("order, reported", [
    ([*LEFT, *RIGHT], False), ([*RIGHT, *LEFT], True), ([text for pair in zip(LEFT, RIGHT) for text in pair], True), ([LEFT[0], LEFT[2], LEFT[1], LEFT[3], *RIGHT], True),
], ids="left-first right-first mixed turned".split())
def test_lines_of_one_paragraph_stay_together_in_the_result(tmp_path, order, reported):
    page = Page()
    for k, (a, b) in enumerate(zip(LEFT, RIGHT)):
        page.text(50, 100 + 16 * k, a, 11).text(320, 100 + 16 * k, b, 11)
    found, checks = seen(parsed(tmp_path, drawn_pdf(page)), lambda _: "\n".join(order))
    assert bool([spot for spot in found if spot["kind"] == "reading_order"]) is reported and bool(checks["reading_order"]["conflict"]) is reported


def test_a_lower_paragraph_written_first_is_reported(tmp_path):
    page = Page()
    for k, text in enumerate(LEFT):
        page.text(50, 100 + 16 * k, text, 11)
    for k, text in enumerate(RIGHT):
        page.text(50, 220 + 16 * k, text, 11)
    document = parsed(tmp_path, drawn_pdf(page))
    assert seen(document, lambda _: "\n".join([*LEFT, *RIGHT]))[0] == []
    found, _ = seen(document, lambda _: "\n".join([*RIGHT, *LEFT]))
    assert ["아래 문단" in spot["message"] for spot in found] == [True]


# ---------------------------------------------------------------- 글자 모양

def _shifted(shift: int) -> bytes:
    """화면의 글자보다 shift만큼 뒤의 글자를 말하는 영문 글꼴."""
    page = Page()
    for k, text in enumerate(("Quality of the drug substance", "FINAL RELEASE BY WAREHOUSE", "keep mixing every hour gladly")):
        page.text(60, 100 + 40 * k, text, 14)
    data = drawn_pdf(page)
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /X def /CMapType 2 def\n1 begincodespacerange <00> <FF> endcodespacerange\n"
            b"3 beginbfrange <00> <40> <0000>\n<41> <59> <%04X>\n<61> <79> <%04X> endbfrange\nendcmap end end" % (0x41 + shift, 0x61 + shift))
    bodies = [part.split(b"\nendobj\n")[0] for part in data[:data.rindex(b"xref\n0 ")].split(b" 0 obj\n")[1:]] + [b"<< /Length %d >>\nstream\n" % len(cmap) + cmap + b"\nendstream"]
    bodies[2] = bodies[2].replace(b"/Encoding", b"/ToUnicode %d 0 R /Encoding" % len(bodies))
    out, places = bytearray(b"%PDF-1.7\n"), []
    for number, item in enumerate(bodies, 1):
        places.append(len(out))
        out += b"%d 0 obj\n" % number + item + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(bodies) + 1) + b"".join(b"%010d 00000 n \n" % place for place in places)
    return bytes(out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(bodies) + 1, start))


@pytest.mark.parametrize("shift, reported", [(0, False), (1, True)])
def test_a_font_whose_letters_say_something_else_is_reported_without_digits(tmp_path, shift, reported):
    found, checks = seen(parsed(tmp_path, _shifted(shift)))
    assert bool([spot for spot in found if spot["kind"] == "glyph_shape" and spot["bbox"]]) is reported
    assert checks["glyph_shape"]["state"] == ("conflict" if reported else "done")


def test_hangul_is_left_unverified_on_a_pc_without_a_hangul_font(tmp_path):
    from app.witness import Tally, letters
    with patch.object(letters, "_hangul_fonts", lambda: ()):
        shapes, tally = letters.LetterShapes(), Tally("glyph_shape", "", "")
        shapes.fonts["바탕", "한글"].total = 40
        assert shapes.findings(tally) == [] and tally.unverified == 40


# ---------------------------------------------------------------- 스캔

def _scan(tmp_path) -> Path:
    """글자 층 없이 그림만 든 쪽."""
    import pypdfium2 as pdfium
    page = Page()
    for k in range(24):
        page.text(60, 70 + 28 * k, f"Line {k} records the pressure and the time of the check", 12)
    with pdfium.PdfDocument(drawn_pdf(page)) as pdf:
        picture = pdf[0].render(scale=2).to_pil().convert("RGB")
    out = io.BytesIO()
    picture.save(out, "PDF", resolution=144)
    (tmp_path / "스캔.pdf").write_bytes(out.getvalue())
    return tmp_path / "스캔.pdf"


@pytest.mark.parametrize("read, state", [(24, "done"), (20, "done"), (6, "conflict"), (0, "unverified")])
def test_a_scan_the_model_read_only_in_part_is_reported(tmp_path, read, state):
    path, settings = _scan(tmp_path), Settings(runtime_dir=tmp_path / "rt", ocr_enabled=False)
    source = read_source(path, "PDF", settings, {})
    assert source.units[0].kind == "scan"
    markdown = "\n".join(f"Line {k} records the pressure and the time of the check" for k in range(read)) or "<!-- image -->"
    view = ResultView(source, markdown, [{"page": 1, "start_line": 1, "end_line": max(1, read)}], "PDF")
    report = look(source, view, "PDF", {})
    check = next(check for check in report.checks if check["id"] == "scan_volume")
    assert check["state"] == state and bool(report.findings) is (state == "conflict")


READINGS = [[f"{(k * 37 + c * 53) % 90 + 10}.{(k * 7 + c * 3) % 10}{(k + c * 5) % 10}" for c in range(4)] for k in range(14)]


def _scanned_readings(tmp_path):
    import pypdfium2 as pdfium
    page = Page().text(60, 60, "Pressure readings of the hold vessel during the run", 12)
    for k, row in enumerate(READINGS):
        for c, text in enumerate(row):
            page.text(70 + 110 * c, 100 + 30 * k, text, 12)
    with pdfium.PdfDocument(drawn_pdf(page)) as pdf:
        picture = pdf[0].render(scale=2.2).to_pil().convert("L")
    out = io.BytesIO()
    picture.save(out, "PDF", resolution=72 * 2.2, quality=75)
    (tmp_path / "측정.pdf").write_bytes(out.getvalue())
    return read_source(tmp_path / "측정.pdf", "PDF", Settings(runtime_dir=tmp_path / "rt", ocr_enabled=False), {})


def test_a_digit_the_model_misread_on_a_scan_is_found_by_its_shape(tmp_path):
    """기준 글꼴이 아니라 같은 문서에서 모델이 읽은 다른 숫자들과 견준다. 모델을 다시 부르지 않는다."""
    source = _scanned_readings(tmp_path)

    def check(rows):
        markdown = "Pressure readings of the hold vessel during the run\n\n" + "\n".join("| " + " | ".join(row) + " |" for row in rows)
        view = ResultView(source, markdown, [{"page": 1, "start_line": 1, "end_line": 2 + len(rows)}], "PDF")
        report = look(source, view, "PDF", {})
        return report.findings, next(check for check in report.checks if check["id"] == "scan_digits")

    found, item = check(READINGS)
    assert found == [] and item["agreed"] >= 50 and item["conflict"] == 0
    wrong = [list(row) for row in READINGS]
    true, wrong[6][2] = wrong[6][2], "8" + wrong[6][2][1:] if wrong[6][2][0] != "8" else "4" + wrong[6][2][1:]
    found, item = check(wrong)
    assert [(spot["kind"], spot["result_hit"], spot["source_hit"], spot["severity"]) for spot in found] == [("digit_shape", wrong[6][2], true, "high")] and found[0]["bbox"] and item["conflict"] == 1


SCAN_ROWS = [["Batch", "Before", "After"], ["Test A", "12.5", ""], ["Test B", "", "18.6"], ["Test C", "14.3", "16.4"]]


def _scan_table(tmp_path, rows, *, merged=False, copies=1):
    import pypdfium2 as pdfium
    cells = [(r, c, text) for r, row in enumerate(SCAN_ROWS) for c, text in enumerate(row)]
    if merged:
        cells[1:3] = [(0, 1, "Before and after", 1, 2)]
    page = Page()
    for k in range(copies):
        page.table([50, 180, 310, 440], [100 + k * 200 + i * 32 for i in range(5)], cells)
    with pdfium.PdfDocument(drawn_pdf(page)) as pdf:
        picture = pdf[0].render(scale=2).to_pil().convert("L")
    path = tmp_path / "표 스캔.pdf"
    picture.save(path, "PDF", resolution=144, quality=80)
    source = read_source(path, "PDF", Settings(runtime_dir=tmp_path / "rt", ocr_enabled=False), {})
    assert source.units[0].kind == "scan"
    body = ["| " + " | ".join(row) + " |" for row in rows]
    body.insert(1, "| --- | --- | --- |")
    return source, "\n".join(body), [{"page": 1, "start_line": 1, "end_line": len(body)}]


@pytest.mark.parametrize("after, conflicts", [(["12.5", ""], 0), (["", "12.5"], 2), (["", ""], 1), (["12.5", "42.9"], 1)])
def test_a_scanned_grid_checks_which_cells_are_filled(tmp_path, after, conflicts):
    from app.verify import verify
    rows = [*SCAN_ROWS]
    rows[1] = ["Test A", *after]
    result = verify(*_scan_table(tmp_path, rows), "pdf-text", "PDF", {})
    found = [spot for spot in result["spots"] if spot["kind"] == "scan_cell"]
    assert len(found) == conflicts
    item = next(c for c in result["checks"] if c["id"] == "scan_cells")
    assert (item["conflict"], item["agreed"], item["target"]) == (conflicts, 12 - conflicts, 12)
    assert all(spot["line"] == 3 and spot["page"] == 1 and spot["source_layer"] == "rendered_pixels" and spot["bbox"] for spot in found)
    if conflicts == 2:
        assert {spot["result_hit"] for spot in found} == {"", "12.5"}
        assert len({tuple(spot["bbox"]) for spot in found}) == 2


@pytest.mark.parametrize("rows,options", [(SCAN_ROWS, {"merged": True}), (SCAN_ROWS, {"copies": 2}), (SCAN_ROWS[:-1], {})])
def test_an_ambiguous_scan_table_is_unverified(tmp_path, rows, options):
    source, markdown, locations = _scan_table(tmp_path, rows, **options)
    report = look(source, ResultView(source, markdown, locations, "PDF"), "PDF", {})
    assert not [spot for spot in report.findings if spot["kind"] == "scan_cell"]
    item = next(c for c in report.checks if c["id"] == "scan_cells")
    assert item["state"] == "unverified" and item["unverified"] == len(rows) * 3


# ---------------------------------------------------------------- Word·슬라이드·Excel

def word() -> bytes:
    import docx
    made = docx.Document()
    made.add_paragraph("The chamber is held at -70 C for 48 hours.")
    made.add_paragraph("Deviation DEV-2026-014 was closed by the quality unit.")
    table = made.add_table(rows=5, cols=4)
    for r, row in enumerate(ROWS):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    out = io.BytesIO()
    made.save(out)
    return out.getvalue()


def slides() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches
    made = Presentation()
    slide = made.slides.add_slide(made.slide_layouts[5])
    slide.shapes.title.text = "Release status DEV-2026-014"
    slide.shapes.add_textbox(Inches(1), Inches(1.5), Inches(6), Inches(0.5)).text_frame.text = "The chamber is held at -70 C for 48 hours."
    table = slide.shapes.add_table(5, 4, Inches(1), Inches(2.5), Inches(7), Inches(3)).table
    for r, row in enumerate(ROWS):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
    out = io.BytesIO()
    made.save(out)
    return out.getvalue()


@pytest.fixture(params=["docx", "pptx"])
def office(request, tmp_path):
    pytest.importorskip("docling")
    pytest.importorskip("pptx" if request.param == "pptx" else "docx")
    return parsed(tmp_path, word() if request.param == "docx" else slides(), "문서." + request.param)


def test_the_stored_text_and_tables_of_an_office_file_are_confirmed(office):
    found, checks = seen(office)
    assert found == [] and checks["raw_tables"]["agreed"] == checks["raw_tables"]["target"] == 20
    assert checks["raw_words"]["agreed"] == checks["raw_words"]["target"] and checks["result_values"]["agreed"]


@pytest.mark.parametrize("change, kind", [
    (lambda t: t.replace("-70 C", "70 C"), "part_missing"), (lambda t: t.replace("48 hours", "84 hours"), "not_drawn"), (lambda t: t.replace("DEV-2026-014", "DEV-2026-041"), "part_missing"),
    (swap("98.70", "97.15"), "grid_conflict"), (swap("| 98.70 | 0.31 |", "| 0.31 | 98.70 |"), "grid_conflict"), (exchange_rows, "grid_conflict"), (lambda t: t.replace("| 97.15 |", "|  |"), "grid_conflict"),
    (lines(lambda rows: rows.insert(-1, next(row for row in rows if "LOT-103" in row))), "not_drawn"),
    (lambda t: t.replace("| 97.15 | 0.44 |", "| 97.15 0.44 |  |"), "grid_conflict"), (lambda t: t.replace("| LOT-103 | 99.02 |", "| 99.02 | LOT-103 |"), "grid_conflict"),
], ids="minus digits identifier values columns rows empty twice joined turned".split())
def test_an_office_mistake_the_source_text_shares_is_reported(office, change, kind):
    assert kind in {spot["kind"] for spot in seen(office, change)[0]}


def test_words_in_a_doubtful_place_are_not_called_missing(tmp_path):
    """흰 글자처럼 화면에 보일지 정할 수 없는 글은 결과에 없어도 빠졌다고 하지 않는다."""
    pytest.importorskip("docling")
    docx = pytest.importorskip("docx")
    made = docx.Document()
    made.add_paragraph("Visible text 11")
    made.add_paragraph().add_run("Old draft 8812").font.color.rgb = docx.shared.RGBColor(255, 255, 255)
    out = io.BytesIO()
    made.save(out)
    document = parsed(tmp_path, out.getvalue(), "흰.docx")
    found, checks = seen(document)
    assert "8812" not in document[0]["markdown"] and found == [] and checks["raw_words"]["unverified"]


@pytest.mark.parametrize("fmt", ["docx", "pptx"])
@pytest.mark.parametrize("repeat", [False, True])
def test_values_swapped_between_named_paragraphs(tmp_path, fmt, repeat):
    pytest.importorskip("docling")
    paragraphs = ["Mixing time 15 min", "Holding time 30 min"]
    if repeat:
        paragraphs.append("Mixing time 45 min")
    if fmt == "docx":
        made = pytest.importorskip("docx").Document()
        for text in paragraphs:
            made.add_paragraph(text)
    else:
        made = pytest.importorskip("pptx").Presentation()
        from pptx.util import Inches
        slide = made.slides.add_slide(made.slide_layouts[6])
        for k, text in enumerate(paragraphs):
            slide.shapes.add_textbox(Inches(1), Inches(1 + k), Inches(6), Inches(0.6)).text_frame.text = text
    out = io.BytesIO()
    made.save(out)
    document = parsed(tmp_path, out.getvalue(), "시간." + fmt)
    assert all(text in document[0]["markdown"] for text in paragraphs)
    assert seen(document)[0] == []
    found, checks = seen(document, swap("15 min", "30 min"))
    if repeat:
        assert found == [] and checks["paragraph_values"]["unverified"] == 3
    else:
        assert [(s["source_hit"], s["result_hit"]) for s in found if s["kind"] == "value_swapped"] == [("15", "30"), ("30", "15")]
        assert checks["paragraph_values"]["conflict"] == 2


@pytest.mark.parametrize("form,value,expected,wrong", [
    ("00000", 47, "00047", "47"), ("0.00", 12, "12.00", "12"), ("0.00%", 0.25, "25.00%", "0.25"),
    ('0.0 "bar"', 10.5, "10.5 bar", "10.5 mbar"), ("0.00", 1.125, "1.13", "1.12")])
def test_a_number_can_be_right_but_its_display_wrong(tmp_path, form, value, expected, wrong):
    pytest.importorskip("docling")
    made = pytest.importorskip("openpyxl").Workbook()
    made.active.append(["Item", "Value"])
    made.active.append(["Control", value])
    made.active["B2"].number_format = form
    out = io.BytesIO()
    made.save(out)
    document = parsed(tmp_path, out.getvalue(), "표시.xlsx")
    assert expected in document[0]["markdown"]
    found, checks = seen(document)
    assert found == [] and checks["shown_numbers"]["agreed"] == 1
    found, _ = seen(document, lambda t: t.replace(expected, wrong))
    assert [(s["cell"], s["result_hit"]) for s in found] == [("B2", wrong)]
    cell = next(cell for unit in document[1].units for line in unit.lines for cell in line.cells or [] if cell["cell"] == "B2")
    cell["value"] = wrong
    found, checks = seen(document, lambda t: t.replace(expected, wrong))
    assert [(s["kind"], s["cell"], s["result_hit"]) for s in found] == [("cell_value", "B2", wrong)]
    assert expected in found[0]["message"] and checks["shown_numbers"]["conflict"] == 1


def test_a_builtin_date_is_not_a_plain_number_and_hidden_columns_stay_aligned(tmp_path):
    from app.verify import verify
    pytest.importorskip("docling")
    made = pytest.importorskip("openpyxl").Workbook()
    sheet = made.active
    sheet.append(["Item", "Hidden", "Value"])
    sheet.append(["Date", "draft", 45000])
    sheet.append(["Code", "old", 47])
    sheet.column_dimensions["B"].hidden = True
    sheet["C2"].number_format = "mm-dd-yy"
    sheet["C3"].number_format = "00000"
    out = io.BytesIO()
    made.save(out)
    document = parsed(tmp_path, out.getvalue(), "기본서식.xlsx")
    result, source, fmt = document
    assert "2023-03-15" in result["markdown"] and "00047" in result["markdown"]
    found, checks = seen(document)
    assert not found and checks["shown_numbers"]["unverified"] == checks["shown_numbers"]["agreed"] == 1
    for actual, kind in (("47", "cell_value"), ("00048", "cell_changed")):
        changed = result["markdown"].replace("00047", actual)
        checked = verify(source, changed, result["locations"], result["parser"], fmt, result["evidence"])
        assert [(s["kind"], s["cell"]) for s in checked["spots"]] == [(kind, "C3")]
        assert next(c for c in checked["checks"] if c["id"] == "shown_numbers")["conflict"] == 1


def test_a_text_cell_that_differs_from_the_stored_text_is_reported(tmp_path):
    pytest.importorskip("docling")
    openpyxl = pytest.importorskip("openpyxl")
    made = openpyxl.Workbook()
    for row in ROWS:
        made.active.append(row)
    out = io.BytesIO()
    made.save(out)
    result, source, fmt = parsed(tmp_path, out.getvalue(), "표.xlsx")
    found, checks = seen((result, source, fmt))
    assert found == [] and checks["cell_texts"]["agreed"] == checks["cell_texts"]["target"] > 0
    cell = next(cell for unit in source.units for line in unit.lines for cell in line.cells or [] if cell["value"] == "LOT-102")
    cell["value"] = "LOT-201"
    found, _ = seen((result, source, fmt), lambda t: t.replace("LOT-102", "LOT-201"))
    assert [(spot["kind"], spot["cell"]) for spot in found] == [("cell_value", "A3")]


# ---------------------------------------------------------------- 측정 도구

def test_the_measuring_tool_counts_mistakes_shared_by_the_parser_and_the_source_text(tmp_path):
    spec = importlib.util.spec_from_file_location("qc_measure", ROOT / "scripts" / "qc-eval" / "measure.py")
    measure = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(measure)
    result, source, fmt = parsed(tmp_path, drawn_pdf(plain_table()))
    case = {"file": str(tmp_path / "문서.pdf"), "format": fmt, "source": dataclasses.replace(source, origin=None), "markdown": result["markdown"], "locations": result["locations"],
            "parser": result["parser"], "evidence": result["evidence"]}
    rows = measure.shared_errors([case], 2, random.Random(7))
    summary = measure.shared_summary(rows)
    assert {"digit", "drop_row", "swap_between_rows"} <= set(summary["errors"]["PDF table"])
    assert sum(row["caught"] for row in rows if row["kind"] in ("digit", "decimal", "drop_row", "swap_between_rows")) >= 6
    assert not [row for row in rows if row["kind"] in measure.BENIGN and row["caught"]]


def test_every_finding_of_the_witness_has_a_name_on_screen():
    import ast
    root = Path(__file__).resolve().parents[2]
    kinds = {node.args[2].value for path in (root / "backend/app/witness").glob("*.py") for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
             if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "finding" and len(node.args) > 2}
    assert {"grid_conflict", "glyph_shape", "reading_order", "part_missing", "scan_volume"} <= kinds
    screen = (root / "frontend/src/QcPatterns.tsx").read_text(encoding="utf-8")
    assert [kind for kind in sorted(kinds) if f" {kind}: '" not in screen] == []


def test_every_item_of_the_witness_is_in_the_contract():
    import re
    root = Path(__file__).resolve().parents[2]
    items = {name for path in (root / "backend/app/witness").glob("*.py") for name in re.findall(r'Tally\("([a-z_]+)"', path.read_text(encoding="utf-8"))}
    contract = (root / "docs/API_AND_DATA_CONTRACT.md").read_text(encoding="utf-8")
    assert len(items) > 9 and [name for name in sorted(items) if f"| `{name}` |" not in contract] == []
