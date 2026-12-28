"""실제 PDF를 그림으로 바꿔 모델을 재는 스크립트: 옮겨 적는 숫자가 맞아야 하고, 원본을 열지 않아도 어디가 틀렸는지 보여야 한다."""
import importlib.util
import os
from pathlib import Path

import pytest

pytest.importorskip("pypdfium2")

from tests.fake_ocr import FakeOcr
from tests.pdf_fixtures import Page, drawn_pdf, raster_pdf

LINES = ["Batch record of the buffer preparation in the north building", "Lot HB-2031 was prepared on 2031-09-04 by the day shift", "Conductivity 13.8 mS/cm and pressure 0.50 MPa were recorded",
         "The endotoxin result was 0.08 EU/mL against a limit of 0.25", "무균 시험은 14일 동안 진행하고 배양 온도는 22.5 °C 로 유지한다", "The final yield was 94.2 % and the reviewer signed the page"]


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("ocr_real_check_script", Path(__file__).resolve().parents[2] / "scripts" / "ocr-real-check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def folder(tmp_path):
    page = Page()
    for number, line in enumerate(LINES):
        page.text(50, 80 + 24 * number, line, 10)
    place = tmp_path / "문서"
    place.mkdir()
    (place / "배치기록.pdf").write_bytes(drawn_pdf(page))
    (place / "사본.pdf").write_bytes(drawn_pdf(page))
    (place / "스캔.pdf").write_bytes(raster_pdf())
    (place / "깨짐.pdf").write_bytes(b"not a pdf")
    return place


@pytest.fixture
def run(script, folder, tmp_path, monkeypatch, capsys):
    def go(answer, *options):
        fake = FakeOcr(lambda prompt, png: answer)
        fake.env(monkeypatch, kind="general")
        monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(tmp_path / "rt"))
        before = dict(os.environ)
        try:
            code = script.main([str(folder), *options])
        finally:
            fake.close()
        assert dict(os.environ) == before and not (tmp_path / "rt" / "uploads").exists()
        return code, capsys.readouterr().out, fake.requests
    return go


@pytest.mark.parametrize("options", [(), ("--worn",)], ids=["clean", "worn"])
def test_a_right_answer_scores_full_and_lists_no_mistake(run, options):
    code, out, requests = run("\n".join(LINES), *options)
    assert code == 0 and len(requests) == 1
    line = out.split("옮겨 적을 줄")[1]
    assert "숫자 10/10" in line and "숫자+단위 6/6" in line and "원본에 없는 숫자 0" in line and "못 읽은 쪽 0" in line
    assert "같은 파일 1건" in out and "스캔·그림 위주) 1건" in out and "열 수 없음 1건" in out
    assert "→" not in out


def test_misread_values_are_shown_with_the_words_around_them(run, tmp_path):
    answer = "\n".join(LINES).replace("0.08 EU/mL", "0.03 EU/mL").replace("0.50 MPa", "0.50 mPa").replace("무균", "무군")
    _, out, _ = run(answer, "--out", str(tmp_path / "결과"))
    line = out.split("옮겨 적을 줄")[1]
    assert "숫자 9/10" in line and "숫자+단위 4/6" in line and "원본에 없는 숫자 1" in line
    assert any(f"{name}.pdf" in out for name in ("배치기록", "사본")) and "1쪽 숫자: …otoxin result was [0.08] EU/mL against a l… → 0.03\n" in out
    assert "[0.50 MPa] were" in out and "→ 0.50 mPa" in out and "[무균] 시험은" in out and "→ 무군\n" in out
    assert out.count("→") == 3 and "모델이 읽은 글" not in out
    listed = (tmp_path / "결과" / "ocr-real.md").read_text(encoding="utf-8")
    assert ".pdf · 1쪽" in listed and "[0.08] EU/mL" in listed and "### 모델이 읽은 글" in listed


def test_a_range_is_two_numbers_and_struck_text_keeps_its_value(script):
    got = script.score("보관 2~8 °C ~~12.5~~ 13.5", "보관 2 ~ 8 °C 12.5 13.5")
    assert got["total"]["number"] == 4 and got["missed"]["number"] == [] and got["extra"] == []


def test_an_invented_number_is_shown_where_the_model_wrote_it(run):
    _, out, _ = run("\n".join([*LINES, "Checked again by QA at 777 units"]))
    assert "원본에 없는 숫자: 모델이 읽은 글" in out and "[777] units" in out


def test_only_the_first_mistakes_are_printed(run):
    _, out, _ = run("알 수 없는 글", "--show", "2")
    assert out.count("→") == 2 and "그 밖에" in out


def test_a_page_the_model_could_not_read_counts_as_missed(run):
    _, out, _ = run("")
    line = out.split("옮겨 적을 줄")[1]
    assert "숫자 0/10" in line and "못 읽은 쪽 1" in line


def test_markup_of_the_answer_is_not_an_error(script):
    truth = "| 항목 | 값 |\n| --- | --- |\n| 균수 | 10⁶ CFU |\n| 농도 | 5 µg/mL |"
    answer = "<table><tr><td>항목</td><td>값</td></tr><tr><td>균수</td><td>10<sup>6</sup> CFU</td></tr><tr><td>농도</td><td>**5 μg/mL**</td></tr></table>\n> [그림 설명 · 모델 생성] 도식 연결: 1 → 99"
    got = script.score(truth, answer)
    assert got["extra"] == [] and not any(got["missed"].values())
