"""저장하는 Markdown에 읽는 데 필요 없는 기호와 글이 섞이지 않는다: 서식 표시, 표 채움, 링크, 첨자, 문단 줄바꿈, 이름표."""
import io
import re

import pytest

from app.adapters.pdf_text import clean, parse_pdf_text
from app.config import Settings
from app.parsing import ParseEngine
from app.source_text import read_source
from app.textnorm import without_page_number
from app.verify import verify
from tests import edge_case_files as files
from tests.pdf_fixtures import Page, drawn_pdf


def convert(tmp_path, name: str, data: bytes):
    pytest.importorskip("docling")
    path = tmp_path / name
    path.write_bytes(data)
    settings = Settings(runtime_dir=tmp_path / "rt")
    settings.work.mkdir(parents=True, exist_ok=True)
    out = io.StringIO()
    parsed = ParseEngine(settings).convert(path, path.suffix[1:].upper(), {}, {}, out)
    spots = verify(read_source(path, path.suffix[1:].upper(), settings), out.getvalue(), [place.model_dump() for place in parsed.locations],
                   parsed.parser, path.suffix[1:].upper(), parsed.evidence)["spots"]
    return out.getvalue(), parsed, spots


def run(text: str, *marks: str) -> str:
    known = {"b": "<w:b/>", "i": "<w:i/>", "u": '<w:u w:val="single"/>', "s": "<w:strike/>", "^": '<w:vertAlign w:val="superscript"/>', "_": '<w:vertAlign w:val="subscript"/>'}
    return f'<w:r><w:rPr>{"".join(known[mark] for mark in marks)}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


def test_emphasis_is_written_once_around_the_text_that_carries_it(tmp_path):
    """Word는 굵은 '2nd'를 '2'와 위첨자 'nd'로 나눠 저장한다. 조각마다 **를 붙이면 '**2****nd**'가 되어 기호가 글자로 보이고 '2nd'로 찾을 수도 없다."""
    markdown, parsed, spots = convert(tmp_path, "서식.docx", files.docx(
        files.para(run("2", "b"), run("nd", "b", "^"), run(" stage", "b"))
        + files.para(run("시험", "b"), run("방법", "b", "i"), run("은 다르다"))
        + files.para(run("주의: ", "b"), run("만지지 말 것"))
        + files.para(run("(1)", "b"), run("항목"))                       # 이 자리의 **는 Markdown에서 굵게로 읽히지 않는다
        + files.para(run("·", "b"), run(" 구분"))
        + files.para(run("표준 ", "b"), run("구", "b", "s"), run(" 신", "b"))
        + files.para(run("별점 ****, 5 * 3 = 15"))))
    assert markdown.split("\n\n") == ["**2nd stage**", "**시험*방법***은 다르다", "**주의:** 만지지 말 것", "(1)항목", "· 구분", "**표준 ~~구~~ 신**",
                                      "별점 ****, 5 * 3 = 15"]
    assert not spots and not any("첨자" in note for note in parsed.warnings)


def test_tables_have_no_padding_and_keep_pipes_readable(tmp_path):
    table = files.table([[files.cell(files.para(run("구분", "b"))), files.cell("결과")],
                         [files.cell("A|B"), files.cell(files.para(run("첫 줄")) + files.para(run("둘째 줄 " + "가" * 40)))], [files.cell("C"), files.cell("1")]], 2)
    markdown, _, spots = convert(tmp_path, "표.docx", files.docx(table))
    assert markdown.split("\n") == ["| 구분 | 결과 |", "| --- | --- |", "| A\\|B | 첫 줄 둘째 줄 " + "가" * 40 + " |", "| C | 1 |"] and not spots


def test_footnote_letters_do_not_read_as_part_of_the_value(tmp_path):
    markdown, parsed, spots = convert(tmp_path, "각주.docx", files.docx(
        files.para(run("12.5"), run("a", "^"), run(" mg, 98"), run("b,c", "^"), run(" %, Tween"), run("TM", "^"), run(", C"), run("max", "_"), run(" 7"))))
    assert markdown == "12.5ᵃ mg, 98ᵇ,ᶜ %, Tween™, Cmax 7" and not spots and not parsed.warnings


def test_a_title_typed_into_the_first_cell_is_not_the_table_header(tmp_path):
    """병합하지 않고 A1에만 적은 제목이 머리글이 되면 청크마다 되풀이되는 머리글이 제목이고 진짜 머리글은 데이터가 된다."""
    data = files.xlsx({"A1": "원료 재검토 대장", "A2": "RPT-QC-0312 Rev.2", "A3": "로트", "B3": "압력", "C3": "판정",
                       "A4": "A031", "B4": "0.08 bar", "C4": "적합", "A5": "A032", "B5": "0.80 bar", "C5": "보류"}, sheet="대장")
    markdown, parsed, spots = convert(tmp_path, "대장.xlsx", data)
    lines = [line for line in markdown.split("\n") if line]
    assert lines[1:5] == ["원료 재검토 대장", "RPT-QC-0312 Rev.2", "| 로트 | 압력 | 판정 |", "| --- | --- | --- |"] and not spots
    rows = {place.row: markdown.split("\n")[place.start_line - 1] for place in parsed.locations}
    assert rows[1] == "원료 재검토 대장" and rows[3].startswith("| 로트") and rows[5].startswith("| A032")


def test_a_first_row_with_one_label_stays_when_the_next_row_is_data(tmp_path):
    data = files.xlsx({"A1": "구분", "A2": "1공장", "B2": "12", "C2": "15", "A3": "2공장", "B3": "9", "C3": "11"}, sheet="집계")
    assert "| 구분 |  |  |" in convert(tmp_path, "집계.xlsx", data)[0]


@pytest.mark.parametrize("text, shown", [
    ("대외비 · 가상 문서   |   페이지  /", "대외비 · 가상 문서"), ("SOP-QC-1 | Page 3 of 12", "SOP-QC-1"), ("- 3 -", ""), ("12쪽", ""), ("문서번호 QC-1  3 / 7", "문서번호 QC-1"),
    ("SOP-01 Rev.3 | 2026-10", "SOP-01 Rev.3 | 2026-10"), ("보류 중인 쪽", "보류 중인 쪽"), ("규격 1/2 인치", "규격 1/2 인치")])
def test_page_numbers_leave_headers_and_footers(text, shown):
    assert without_page_number(text) == shown


def test_quoted_mail_lines_stay_quotes_without_a_backslash():
    assert clean("회신합니다\n> 원문\n# 1번", quoted=True) == "회신합니다\n> 원문\n\\# 1번" and clean("> 원문") == "\\> 원문"
    assert clean("> 5 mg 초과 시 보고", quoted=True) == "\\> 5 mg 초과 시 보고"           # 부등호가 인용 표시로 사라지면 값의 뜻이 바뀐다


# ---------------------------------------------------------------- PDF 문단

def pdf(tmp_path, page: Page, options=None) -> list[str]:
    path = tmp_path / "문단.pdf"
    path.write_bytes(drawn_pdf(page))
    return parse_pdf_text(path, Settings(runtime_dir=tmp_path / "rt"), options).markdown.split("\n")


BODY = ["점검 계획은 운전 구간에서 관찰할 계통을 정하고 담당자와 가능 여부를 확인하였다 정지 상", "태와 부하 상태의 측정값을 한 항목으로 집계하지 않도록 기록을 나누었고 판독이 다른 ",
        "것을 확인하여 두 자료의 경계는 서버 기록으로 맞추었다."]


def write(page: Page, lines: list[str], top: float = 100, left: float = 60, pitch: float = 16) -> Page:
    for number, line in enumerate(lines):
        page.text(left, top + pitch * number, line)
    return page


def test_lines_broken_by_the_page_width_become_one_paragraph(tmp_path):
    """'정지 상⏎태'처럼 끊긴 채 저장하면 '상태'로 찾을 수 없다. 줄 끝에 저장된 공백은 낱말 사이에서 바뀐 줄이다."""
    assert pdf(tmp_path, write(Page(), BODY)) == [BODY[0] + BODY[1] + BODY[2]]
    assert len(pdf(tmp_path, write(Page(), BODY), {"pdf_aligned_tables": "lines"})) == 3


def test_items_labels_and_wide_gaps_are_not_joined(tmp_path):
    items = [f"{number}. 점검 계획은 운전 구간에서 관찰할 계통을 정하고 담당자와 가능 여부를 확인하고 기록" for number in (1, 2, 3)]
    labels = ["2026-10-14 점검 완료", "2026-10-15 점검 완료", "2026-10-16 점검 완료"]
    assert pdf(tmp_path, write(write(Page(), items), labels, top=300)) == items + labels


def test_the_end_of_a_sentence_is_not_taken_for_an_item_mark(tmp_path):
    lines = ["즉시 대응으로 현장 작업자는 장비의 도어가 닫힌 상태인지 확인한 뒤 담당자에게 알렸고 기록하였", "다. 보관품의 이동이 필요한지 확인하는 동안 새 입고는 별도로 대기시켰다."]
    assert pdf(tmp_path, write(Page(), lines)) == ["".join(lines)]


def test_the_source_text_reads_the_same_paragraphs(tmp_path):
    path = tmp_path / "문단.pdf"
    path.write_bytes(drawn_pdf(write(Page(), BODY)))
    settings = Settings(runtime_dir=tmp_path / "rt")
    parsed = parse_pdf_text(path, settings)
    source = read_source(path, "PDF", settings)
    assert [line.text for line in source.units[0].lines] == parsed.markdown.split("\n")
    assert not verify(source, parsed.markdown, [place.model_dump() for place in parsed.locations], parsed.parser, "PDF", parsed.evidence)["spots"]


def test_no_stored_result_has_stray_marks(tmp_path):
    """여러 서식이 섞인 문단에서도 붙은 ****나 빈 서식이 남지 않는다."""
    marks = ["b", "i", "u", "^", "s"]
    body = "".join(files.para(*(run(f"글{n}{'다' if n % 2 else ' '}", *[mark for bit, mark in enumerate(marks) if (n + shift) >> bit & 1]) for n in range(1, 24)))
                   for shift in range(12))
    markdown = convert(tmp_path, "섞임.docx", files.docx(body))[0]
    assert not re.search(r"\*{4,}|~{3,}|\*\*\s+\*\*|[\ufdd0-\ufdd5]", markdown) and markdown.count("**") % 2 == 0
