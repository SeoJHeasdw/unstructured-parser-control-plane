"""자리로 칸을 정하지 못한 PDF 표: 줄과 칸의 경계만 OCR 모델에 묻고 글자는 PDF에 저장된 것을 쓴다. 맞지 않는 답은 버리고 사람에게 돌린다."""
import io
import json

from fastapi.testclient import TestClient
import pytest

from app.adapters.pdf_text import parse_pdf_text
from app.config import Settings
from app.notices import codes_of
from app.pdf_glyphs import Glyph
from app.pdf_model_grid import as_dict, fit, from_dict
from app.run_plan import source_dialect
from app.source_text import read_source
from app.verify import verify
from main import create_app
from tests.fake_ocr import FakeOcr
from tests.pdf_fixtures import Page, drawn_pdf
from tests.raw_upload import raw

HEAD = ["Id", "Point", "State"]
XS = [60, 120, 300]
# 줄 간격이 모두 같고 첫 열이 비어, 아래 줄이 다른 행인지 이어지는 글인지 자리로는 정할 수 없다.
LINES = [("A", "sampling of the upper tank", "hold"), ("", "area before cleaning", ""), ("", "sampling of the lower tank", "hold"),
         ("", "area after the cleaning ran", "done"), ("B", "rinse", "open"), ("", "swab of the lower tank wall", "hold"), ("", "area", "")]
ROWS = [["A", "sampling of the upper tank area before cleaning", "hold"], ["", "sampling of the lower tank", "hold"],
        ["", "area after the cleaning ran", "done"], ["B", "rinse", "open"], ["", "swab of the lower tank wall area", "hold"]]


def unclear(page=None):
    page = page or Page()
    for number, row in enumerate([HEAD, *LINES]):
        for x, text in zip(XS, row):
            if text:
                page.text(x, 100 + 12 * number, text)
    return page


def html(rows):
    return "<table>" + "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows) + "</table>"


def cells(markdown):
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in markdown.split("\n") if line.startswith("|") and "---" not in line]


@pytest.fixture
def model(monkeypatch):
    made = []

    def start(reply, **options):
        fake = FakeOcr(reply if callable(reply) else lambda prompt, png: reply)
        fake.env(monkeypatch, **options)
        made.append(fake)
        return fake
    yield start
    for fake in made:
        fake.close()


def read(tmp_path, *pages, rotate=0):
    path = tmp_path / "표.pdf"
    path.write_bytes(drawn_pdf(*pages, rotate=rotate))
    settings = Settings(runtime_dir=tmp_path / "rt")
    parsed = parse_pdf_text(path, settings)
    evidence = json.loads(json.dumps(parsed.evidence))
    source = read_source(path, "PDF", settings, source_dialect("PDF", {**evidence, "policies": {"pdf_tables": "cells", "pdf_aligned_tables": "cells"}}))
    return parsed, verify(source, parsed.markdown, [loc.model_dump() for loc in parsed.locations], parsed.parser, "PDF", evidence)["spots"]


def test_without_a_model_the_table_goes_to_a_person(tmp_path):
    parsed, spots = read(tmp_path, unclear())
    assert cells(parsed.markdown) == [] and [spot["kind"] for spot in spots] == ["table_layout"]
    assert "model_tables" not in parsed.evidence


def test_the_model_draws_the_cells_and_the_stored_text_fills_them(tmp_path, model):
    """모델이 글자를 다르게 읽어도 결과에는 PDF에 저장된 글자만 들어간다."""
    fake = model(html([HEAD, *ROWS]).replace("cleaning", "cIeaning").replace("swab", "swap"))
    parsed, spots = read(tmp_path, unclear().text(60, 400, "Kept in the archive."))
    assert cells(parsed.markdown) == [HEAD, *ROWS] and spots == []
    assert "cIeaning" not in parsed.markdown and "swap" not in parsed.markdown and parsed.markdown.endswith("Kept in the archive.")
    assert len(fake.requests) == 1 and "table-model" in codes_of(parsed.warnings) and list(parsed.evidence["model_tables"]) == ["1"]
    assert "ocr-read" not in codes_of(parsed.warnings)       # 모델이 읽은 글은 들어가지 않았다
    assert parsed.evidence["ocr_timing"]["table_calls"] == 1


def test_a_general_model_is_asked_for_a_table_too(tmp_path, model):
    fake = model("표입니다.\n\n| " + " |\n| ".join(" | ".join(row) for row in [HEAD, ["---"] * 3, *ROWS]) + " |\n", kind="general")
    parsed, spots = read(tmp_path, unclear())
    assert cells(parsed.markdown) == [HEAD, *ROWS] and spots == [] and "<table>" in fake.requests[0]["prompt"]
    assert "ocr-general" not in codes_of(parsed.warnings)


@pytest.mark.parametrize("answer", [
    html([HEAD, *ROWS[:1], ["hold", *ROWS[1][:2]], *ROWS[2:]]),                              # 값이 다른 열에
    html([HEAD, *ROWS[:4]]),                                                                 # 마지막 행을 빠뜨림
    html([HEAD, ROWS[0], *ROWS[2:]]),                                                        # 가운데 행을 빠뜨림: 그 줄이 옆 행에 합쳐지면 안 된다
    html([HEAD, *ROWS, ["C", "flush of the return line", "open"]]),                          # 없는 행을 지어냄
    html([HEAD, *ROWS[:2], ["", "area after the cleaning ran", ""], *ROWS[3:]]),              # 값을 빠뜨림
    html([[*HEAD, "Note"], *([*row, "ok"] for row in ROWS)]),                                 # 없는 열을 지어냄
    html([[HEAD[0], " ".join(HEAD[1:])], *([row[0], " ".join(row[1:])] for row in ROWS)]),    # 두 열을 하나로
    "Id Point State\nA sampling of the upper tank area before cleaning hold",                 # 표가 아닌 답
    html([HEAD, *ROWS[:2]]) + html([HEAD, *ROWS[2:]]),                                        # 표를 둘로
    "", "<table><tr><td>", "<table></table>", "| a |\n| b |",
])
def test_an_answer_that_does_not_match_the_page_is_dropped(tmp_path, model, answer):
    model(answer)
    before, _ = read(tmp_path, unclear())
    assert "model_tables" not in before.evidence and "table-model" not in codes_of(before.warnings)
    parsed, spots = read(tmp_path, unclear())
    assert cells(parsed.markdown) == [] and [spot["kind"] for spot in spots] == ["table_layout"]
    assert "sampling of the upper tank" in parsed.markdown


def test_tables_that_are_already_clear_are_not_sent_to_the_model(tmp_path, model):
    fake = model(html([HEAD, *ROWS]))
    page = Page()
    for number, row in enumerate([["No", "Asset", "Result"], ["1", "EQ-101", "12.5 bar"], ["2", "EQ-102", "9.8 bar"], ["3", "EQ-103", "7.7 bar"]]):
        for x, text in zip(XS, row):
            page.text(x, 100 + 18 * number, text)
    parsed, spots = read(tmp_path, page)
    assert len(cells(parsed.markdown)) == 4 and spots == [] and fake.requests == []


def test_a_failing_model_does_not_stop_the_document(tmp_path, model, monkeypatch):
    monkeypatch.setattr("app.ocr_model.time.sleep", lambda seconds: None)
    model(lambda prompt, png: (500, {"error": "down"}))
    parsed, spots = read(tmp_path, unclear())
    assert "sampling of the upper tank" in parsed.markdown and [spot["kind"] for spot in spots] == ["table_layout"]


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_the_model_sees_the_table_where_it_is_drawn(tmp_path, model, rotate):
    from PIL import Image
    seen = []

    def reply(prompt, png):
        image = Image.open(io.BytesIO(png)).convert("L")
        dark = [sum(1 for value in image.crop((0, int(image.height * k / 4), image.width, int(image.height * (k + 1) / 4))).tobytes() if value < 128) for k in range(4)]
        seen.append((image.size, dark))
        return html([HEAD, *ROWS])
    model(reply)
    read(tmp_path, unclear(Page().box(40, 300, 500, 700, "f")), rotate=rotate)
    (size, dark), = seen
    assert max(size) / min(size) == pytest.approx(272 / 104, rel=0.12) and all(0 < count < 0.4 * size[0] * size[1] / 4 for count in dark)


def test_lists_side_by_side_in_a_cell_still_need_a_person(tmp_path, model):
    """모델이 줄을 나눈 목록으로 읽은 칸이 나란하면 어느 값이 어느 항목의 것인지는 모델의 답에도 없다."""
    grid = [(0, 0, "Area"), (0, 1, "Item"), (0, 2, "Result")]
    for row in (1, 2):
        grid += [(row, 0, f"Hall {row}"), (row, 1, "Assay\nPurity\nWater"), (row, 2, "27.5\n10.8\n12.0")]
    model(html([["Area", "Item", "Result"], *([f"Hall {n}", "Assay<br>Purity<br>Water", "27.5<br>10.8<br>12.0"] for n in (1, 2))]))
    parsed, spots = read(tmp_path, Page().table([60, 130, 200, 260], [100, 120, 162, 204], grid))
    assert [(spot["kind"], spot["severity"]) for spot in spots] == [("table_layout", "high")] and "model_tables" not in parsed.evidence


def test_merged_cells_from_the_model_follow_the_same_rule_as_drawn_ones(tmp_path, model):
    """세로로 병합한 칸의 값은 행마다, 가로로 병합한 칸의 값은 맨 왼쪽 칸에 적는다(OTSL 답)."""
    page = Page().box(55, 86, 400, 190)
    for number, (item, value) in enumerate([("Assay", "42.3"), ("Purity", "78.8"), ("Water", "46.5"), ("Assay", "41.9"), ("Purity", "56.7")]):
        page.text(150, 118 + 14 * number, item).text(300, 118 + 14 * number, value)
    page.text(60, 100, "Group").text(150, 100, "Item").text(300, 100, "Result").text(60, 132, "Raw").text(60, 167, "Final").line(55, 106, 400, 106)
    for x in (140, 290):
        page.line(x, 86, x, 190)
    model("<fcel>Group<fcel>Item<fcel>Result<nl><fcel>Raw<fcel>Assay<fcel>42.3<nl><ucel><fcel>Purity<fcel>78.8<nl><ucel><fcel>Water<fcel>46.5<nl>"
          "<fcel>Final<fcel>Assay<fcel>41.9<nl><ucel><fcel>Purity<fcel>56.7<nl>")
    parsed, spots = read(tmp_path, page)
    assert cells(parsed.markdown)[1:] == [["Raw", "Assay", "42.3"], ["Raw", "Purity", "78.8"], ["Raw", "Water", "46.5"], ["Final", "Assay", "41.9"], ["Final", "Purity", "56.7"]]
    assert spots == []


def _glyphs(rows, xs, size=10, width=5):
    out = []
    for number, row in enumerate(rows):
        for x, text in zip(xs, row):
            for at, char in enumerate(text):
                if char != " ":
                    out.append(Glyph(len(out), char, x + at * width, 100 + 14 * number - 7, x + (at + 1) * width, 100 + 14 * number, size, True))
    return out


def test_two_columns_read_as_one_or_one_read_as_two_are_not_accepted():
    rows = [["Name", "Qty", "Note"], ["EQ-1", "121", "measured"], ["EQ-2", "128", "checked"], ["EQ-3", "16", "on hold"]]
    glyphs = _glyphs(rows, [60, 160, 180])
    assert fit(html(rows), glyphs) is not None
    joined = html(rows[:1]).replace("</table>", "") + "".join(f"<tr><td>{a}</td><td colspan='2'>{b}{c}</td></tr>" for a, b, c in rows[1:]) + "</table>"
    assert fit(joined, glyphs) is None
    centered = _glyphs([["", "Name", "Qty"], ["EQ-1", "", "121"], ["EQ-2", "", "128"], ["EQ-3", "", "16"]], [60, 110, 180])
    assert fit(html([["", "Name", "Qty"], ["EQ-1", "", "121"], ["EQ-2", "", "128"], ["EQ-3", "", "16"]]), centered) is None


def test_rows_read_as_one_or_dropped_are_not_accepted():
    """빠진 행의 값이 옆 행에 합쳐지면 틀린 짝이 맞는 값처럼 보인다."""
    rows = [["Asset", "Day", "Note"], ["EQ-1", "2026-01-02", "ok"], ["EQ-2", "2026-01-03", ""], ["EQ-3", "2026-01-04", "late"], ["EQ-4", "2026-01-05", "ok"]]
    glyphs = _glyphs(rows, [60, 140, 260])
    assert fit(html(rows), glyphs) is not None
    for gone in range(1, 5):
        assert fit(html(rows[:gone] + rows[gone + 1:]), glyphs) is None
    assert fit(html([*rows[:1], ["EQ-1 EQ-2", "2026-01-02 2026-01-03", "ok"], *rows[3:]]), glyphs) is None


@pytest.mark.parametrize("column", [1, 2])
def test_a_value_between_two_headers_is_left_to_a_person(column):
    """오른쪽에 붙은 번호는 값이 없는 옆 열의 머리글에 더 가까워 보인다. 모델은 가까운 머리글 아래로 넣지만 어느 열인지는 그림만으로 알 수 없다."""
    head = ["Basis", "Number", "Opinion", "State"]
    glyphs = _glyphs([head, *([""] * 3 + ["wait"] for _ in range(4))], [60, 140, 240, 340]) + _glyphs([[""], ["8"], ["8"], ["8"], ["8"]], [230])
    for index, glyph in enumerate(glyphs):
        glyph.index = index
    answer = [["", "", "", "wait"] for _ in range(4)]
    for row in answer:
        row[column] = "8"
    assert fit(html([head, *answer]), glyphs) is None


def test_the_kept_grid_reads_back_the_same():
    rows = [["Name", "Qty"], ["EQ-1", "121"], ["", "128"]]
    grid = fit("<table><tr><td>Name</td><td>Qty</td></tr><tr><td rowspan='2'>EQ-1</td><td>121</td></tr><tr><td>128</td></tr></table>", _glyphs(rows, [60, 160]))
    again = from_dict(json.loads(json.dumps(as_dict(grid))))
    assert [[(r.row, r.column, r.rows, r.columns) for r in [again.regions[n]]][0] for row in again.owner for n in row] == \
           [[(r.row, r.column, r.rows, r.columns) for r in [grid.regions[n]]][0] for row in grid.owner for n in row]
    assert from_dict({}) is None and from_dict({"xs": [1], "ys": [1, 2]}) is None


def test_runs_with_and_without_model_cells_do_not_share_the_source(tmp_path, model, monkeypatch):
    """원본 글자는 그 실행의 경계로 읽는다. 다른 실행의 읽기를 돌려쓰면 표 행이 통째로 다르다고 나온다."""
    settings = Settings(runtime_dir=tmp_path / "rt")
    model(html([HEAD, *ROWS]))
    runs = []
    with TestClient(create_app(settings)) as client:
        service = client.app.state.documents
        doc = client.post("/api/live/documents", **raw("표.pdf", drawn_pdf(unclear()))).json()
        for connected in (True, False):
            if not connected:
                monkeypatch.delenv("OCR_BASE_URL")
            _, run = service.begin(doc["id"])
            service.process(doc["id"], run)
            runs.append(run)
        rows = [[line.columns for line in service.source_text_for(doc["id"], run)[1].unit("p1").lines if line.columns] for run in runs]
        spots = [client.get(f"/api/live/documents/{doc['id']}/verify", params={"run": run}).json()["spots"] for run in runs]
    assert rows == [[HEAD, *ROWS], []]
    assert [[spot["kind"] for spot in found] for found in spots] == [[], ["table_layout"]]
