"""쪽 그림으로 확인하지 못했거나 어긋난 PDF 표를 OCR 모델에 다시 묻기(파싱 설정 pdf_model_tables). 모델의 답은 화면과 더 잘 맞을 때만 쓰고, 글자는 늘 PDF에 저장된 것이다."""
import json

import pytest

pytest.importorskip("pypdfium2")

from app.adapters.pdf_text import parse_pdf_text
from app.config import Settings
from app.pdf_model_grid import Read, read_table
from app.pdf_model_rows import compare
from app.run_plan import source_dialect
from app.source_text import read_source
from app.verify import verify
from tests.fake_ocr import FakeOcr
from tests.pdf_fixtures import Page, drawn_pdf

RIGHT = [["Item", "Method", "Limit"], ["Range", "Linearity over the range five points", "0.98"], ["Accuracy", "Spiking study", "2.0"], ["Water", "Titration", "0.50"]]


def html(rows):
    return "<table>" + "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows) + "</table>"


def cells(markdown):
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in markdown.split("\n") if line.startswith("|") and "---" not in line]


def document() -> bytes:
    """Range 행의 둘째 칸에 소제목 두 개가 있고 첫 소제목에 밑줄이 있다."""
    page = Page().table([60, 160, 340, 420], [80, 110, 170, 200, 230], [(r, c, "" if (r, c) == (1, 1) else text) for r, row in enumerate(RIGHT) for c, text in enumerate(row)])
    return drawn_pdf(page.text(161.5, 126, "Linearity over the range").line(161.5, 127.5, 268, 127.5).text(165, 150, "five points"))


@pytest.fixture
def model(monkeypatch):
    made = []

    def start(reply):
        fake = FakeOcr(reply if callable(reply) else lambda prompt, png: reply)
        fake.env(monkeypatch, kind="general")
        made.append(fake)
        return fake
    yield start
    for fake in made:
        fake.close()


@pytest.fixture
def split_rows(monkeypatch):
    """파서가 한 행을 둘로 쪼개는 결함을 심는다. 원본 글자도 같은 함수를 쓰므로 함께 틀린다."""
    import app.pdf_page as pages
    real = pages.grids

    def broken(rulings):
        found = real(rulings)
        for grid in found:
            if len(grid.ys) == 5:
                grid.ys.insert(2, grid.ys[1] + 24)
                grid.owner.insert(2, [len(grid.regions) + at for at in range(len(grid.owner[1]))])
                below = [region for region in grid.regions if region.row >= 2]
                for region in below:
                    region.row += 1
                grid.regions += [pages.Region(2, at, 1, 1) for at in range(len(grid.owner[1]))]
        return found
    monkeypatch.setattr(pages, "grids", broken)


def read(tmp_path, data, choice="ask"):
    path = tmp_path / "표.pdf"
    path.write_bytes(data)
    settings = Settings(runtime_dir=tmp_path / "rt")
    parsed = parse_pdf_text(path, settings, {"pdf_model_tables": choice})
    evidence = {**json.loads(json.dumps(parsed.evidence)), "policies": {"pdf_tables": "cells", "pdf_aligned_tables": "cells"}}
    source = read_source(path, "PDF", settings, source_dialect("PDF", evidence))
    return parsed, verify(source, parsed.markdown, [loc.model_dump() for loc in parsed.locations], parsed.parser, "PDF", evidence)["spots"]


def test_a_confirmed_table_is_not_sent_to_the_model(tmp_path, model):
    fake = model(html(RIGHT))
    parsed, spots = read(tmp_path, document())
    assert cells(parsed.markdown) == RIGHT and spots == [] and fake.requests == [] and "model_checks" not in parsed.evidence


def test_a_connected_model_is_asked_by_default_and_not_when_turned_off(tmp_path, model, split_rows):
    fake = model(html(RIGHT))
    path = tmp_path / "표.pdf"
    path.write_bytes(document())
    parse_pdf_text(path, Settings(runtime_dir=tmp_path / "rt"), {"pdf_model_tables": "leave"})
    assert fake.requests == []
    assert cells(parse_pdf_text(path, Settings(runtime_dir=tmp_path / "rt")).markdown) == RIGHT and len(fake.requests) == 1


def test_without_a_model_the_table_is_left_as_it_was(tmp_path, monkeypatch, split_rows):
    for name in ("OCR_BASE_URL", "OCR_MODEL_ID", "DOC_OCR_BASE_URL", "DOC_OCR_MODEL_ID"):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "표.pdf"
    path.write_bytes(document())
    parsed = parse_pdf_text(path, Settings(runtime_dir=tmp_path / "rt"))
    assert len(cells(parsed.markdown)) == 5 and "model_checks" not in parsed.evidence


def test_a_table_the_parser_got_wrong_follows_the_model_with_the_stored_text(tmp_path, model, split_rows):
    fake = model(html(RIGHT).replace("0.98", "0.93").replace("Titration", "Titratlon"))
    before, _ = read(tmp_path, document(), "leave")
    assert len(cells(before.markdown)) == 5 and fake.requests == []
    parsed, spots = read(tmp_path, document())
    assert cells(parsed.markdown) == RIGHT and [spot for spot in spots if spot["kind"] in ("table_layout", "grid_conflict")] == []
    assert parsed.evidence["model_checks"] == {"1": {"used": 1}} and list(parsed.evidence["model_tables"]) == ["1"] and len(fake.requests) == 1


@pytest.mark.parametrize("answer, state", [
    (html([RIGHT[0], ["Range", "Linearity over the range", "0.98"], ["", "five points Spiking study", ""], ["Accuracy", "Titration", "2.0"], ["Water", "", "0.50"]]), "differs"),
    (html([["Item", "Method Limit"], *([row[0], " ".join(row[1:])] for row in RIGHT[1:])]), "differs"),
    ("표를 읽을 수 없습니다.", "unread"), (html([["Lot", "Result"], ["A-1", "PASS"], ["A-2", "FAIL"]]), "unread"), ("", "unread"),
], ids="rows columns refused another-table empty".split())
def test_a_wrong_answer_never_changes_the_result(tmp_path, model, split_rows, answer, state):
    model(answer)
    before, _ = read(tmp_path, document(), "leave")
    parsed, spots = read(tmp_path, document())
    assert parsed.markdown == before.markdown and "model_tables" not in parsed.evidence and parsed.evidence["model_checks"]["1"][state] == 1
    assert any("모델에 다시 물었더니" in spot["message"] for spot in spots) is (state == "differs")


def test_a_model_that_fails_does_not_stop_the_document(tmp_path, model, split_rows):
    model(lambda prompt, png: (500, {"error": "busy"}))
    parsed, _ = read(tmp_path, document())
    assert len(cells(parsed.markdown)) == 5 and "model_tables" not in parsed.evidence


def test_a_header_table_repeated_on_every_page_is_asked_once_and_a_huge_one_never(tmp_path, model, split_rows, monkeypatch):
    fake = model(html(RIGHT[:2]))
    pages = [Page().table([60, 160, 340, 420], [80, 110, 170, 200, 230], [(r, c, "" if (r, c) == (1, 1) else f"{page}/3" if (r, c) == (3, 2) else text) for r, row in enumerate(RIGHT) for c, text in enumerate(row)])
             .text(161.5, 126, "Linearity over the range").text(165, 150, "five points") for page in range(1, 4)]
    parsed, _ = read(tmp_path, drawn_pdf(*pages))
    assert len(fake.requests) == 1 and list(parsed.evidence["model_checks"]) == ["1"]
    monkeypatch.setattr("app.adapters.pdf_tables.MOST_CELLS", 10)
    parsed, _ = read(tmp_path, drawn_pdf(pages[0]))
    assert len(fake.requests) == 1 and parsed.evidence["model_checks"] == {"1": {"large": 1}}


PARTIES = [["Supplier Name :", "Hanbit Biologics Co., Ltd"], ["Sponsor Name :", "and Northwind Ireland Pharmaceuticals"]]


def parties(shade: float, width: float, tint: bool) -> bytes:
    """'and'가 아래 칸에 든 두 행짜리 표. shade: 선의 밝기. tint: 첫 행을 칠하고 이름 쪽 선은 긋지 않는다."""
    page = Page()
    if tint:
        page.raw("0.9 g").box(60, 84, 470, 104, "f").raw("0 g")
    page.raw(f"{shade} G {width} w")
    for x0, y0, x1, y1 in ((60, 84, 470, 84), (200 if tint else 60, 104, 470, 104), (60, 146, 470, 146), *((x, 84, x, 146) for x in (60, 200, 470))):
        page.raw(f"{x0} {page.height - y0} m {x1} {page.height - y1} l S")
    return drawn_pdf(page.raw("0 G").text(66, 98, "Supplier Name :").text(206, 98, "Hanbit Biologics Co., Ltd").text(206, 118, "and")
                     .text(66, 138, "Sponsor Name :").text(206, 138, "Northwind Ireland Pharmaceuticals"))


@pytest.mark.parametrize("shade, width, tint", [(0, 0.5, False), (0.7, 0.5, False), (0.85, 0.25, False), (0.9, 0.5, False), (0.85, 1, False), (0.8, 2, False), (0, 0.5, True), (0.8, 0.5, True)])
def test_a_table_divided_by_faint_rules_is_confirmed_and_kept(tmp_path, model, shade, width, tint):
    fake = model(html([PARTIES[0], ["", "and"], ["Sponsor Name :", "Northwind Ireland Pharmaceuticals"]]))
    parsed, spots = read(tmp_path, parties(shade, width, tint))
    assert cells(parsed.markdown) == PARTIES and spots == [] and fake.requests == []


# ---------------------------------------------------------------- 칸 대 칸 비교

ROWS = [["Batch", "Assay", ""], ["Batch", "Low", "High"], ["L-1", "11.5", "12.5"], ["L-2", "13.5", ""], ["L-3", "15.5", "16.5"]]


@pytest.mark.parametrize("answer, state", [
    ('<table><tr><td rowspan="2">Batch</td><td colspan="2">Assay</td></tr><tr><td>Low</td><td>High</td></tr><tr><td>L-1</td><td>11.5</td><td>12.5</td></tr>'
     '<tr><td>L-2</td><td>13.5</td><td></td></tr><tr><td>L-3</td><td>15.5</td><td>16.5</td></tr></table>', "same"),
    (html(ROWS), "same"), (html([["Batch", "Assay", "Assay"], ["", "Low", "High"], *ROWS[2:]]), "same"), (html([["Batch", "Assay", ""], ["", "Low", "High"], *ROWS[2:]]), "same"),
    (html([*ROWS[:3], ["L-2", "", "13.5"], ROWS[4]]), "differs"), (html([*ROWS[:2], ["L-1", "12.5", "11.5"], *ROWS[3:]]), "differs"), (html(ROWS[:4]), "differs"),
    (html([*ROWS[:2], ["L-1", "11.6", "12.5"], *ROWS[3:]]), "same"),
], ids="merged plain spread blank moved swapped dropped misread".split())
def test_two_readings_are_compared_by_place_and_not_by_spelling(answer, state):
    assert compare(read_table(answer)[0], ROWS).state == state


def test_values_listed_in_one_cell_and_written_as_rows_are_the_same_table():
    head = ["Grade", "Range", "Score"]
    rows = [head, *(["Sales", name, score] for name, score in (("A. over", "10"), ("B. mid", "9"), ("C. low", "8")))]
    listed = [Read(0, c, 1, 1, text) for c, text in enumerate(head)] + [Read(1, 0, 1, 1, "Sales"), Read(1, 1, 1, 1, "A. over\nB. mid\nC. low"), Read(1, 2, 1, 1, "10\n9\n8")]
    assert compare(listed, rows).state == "same"
    listed[-1].text = "10\n9"
    assert compare(listed, rows).state != "same"


def test_a_row_cut_in_two_is_not_the_same_table():
    rows = [["Item", "Method"], ["Robustness and", "Deliberate variation"], ["other considerations", "Sample digestion and settings"]]
    whole = [Read(0, 0, 1, 1, "Item"), Read(0, 1, 1, 1, "Method"), Read(1, 0, 1, 1, "Robustness and\nother\nconsiderations"), Read(1, 1, 1, 1, "Deliberate variation\nSample digestion\nand settings")]
    assert compare(whole, rows).state == "differs"


# ---------------------------------------------------------------- 고객사에서 재는 도구

def test_the_measuring_script_counts_tables_and_keeps_the_library_untouched(tmp_path, model, split_rows, monkeypatch, capsys):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("table_check_script", Path(__file__).resolve().parents[2] / "scripts" / "table-check.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(tmp_path / "rt"))
    folder = tmp_path / "문서"
    folder.mkdir()
    (folder / "표.pdf").write_bytes(document())
    (folder / "깨짐.pdf").write_bytes(b"not a pdf")
    model(html(RIGHT))
    assert script.main([str(folder), "--out", str(tmp_path / "전후")]) == 0
    shown = capsys.readouterr().out
    assert "물은 표 1" in shown and "모델대로 바꿈: 1쪽" in shown and "파싱 실패" in shown
    assert sorted(path.name for path in (tmp_path / "전후").iterdir()) == ["002_표.after.md", "002_표.before.md"]
    assert not (tmp_path / "rt" / "uploads").exists()
