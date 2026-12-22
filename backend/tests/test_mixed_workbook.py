"""시트마다 다른 문서처럼 쓴 통합문서가 화면에 보이는 순서와 뜻 그대로 읽힌다(이력서 양식·확인서·질문 답·넓은 표·도식)."""
import io
import re

import pytest

from app.config import Settings
from app.parsing import ParseEngine
from app.source_text import read_source
from app.verify import verify
from tests.mixed_workbook import QUESTIONS, WIDE_COLUMNS, workbook

pytest.importorskip("docling")


def convert(tmp_path, data: bytes, name: str):
    path = tmp_path / name
    path.write_bytes(data)
    settings = Settings(runtime_dir=tmp_path / "rt")
    settings.work.mkdir(parents=True)
    out = io.StringIO()
    document = ParseEngine(settings).convert(path, path.suffix[1:].upper(), {}, {}, out)
    source = read_source(path, path.suffix[1:].upper(), settings)
    return out.getvalue(), document, verify(source, out.getvalue(), [place.model_dump() for place in document.locations], document.parser,
                                            path.suffix[1:].upper(), document.evidence)


@pytest.fixture(scope="module")
def mixed(tmp_path_factory):
    markdown, document, report = convert(tmp_path_factory.mktemp("mixed"), workbook(), "섞인 통합문서.xlsx")
    names = re.findall(r"## 시트: (.+)", markdown)
    return dict(zip(names, re.split(r"## 시트: .+\n", markdown)[1:])), markdown, document, report


def rows(text: str) -> list[list[str]]:
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in text.splitlines() if line.startswith("|") and not re.fullmatch(r"[|\-\s]+", line)]


def test_struck_values_are_marked_in_the_cell(mixed):
    """취소선을 그은 값이 쓰는 값과 똑같이 나오면 취소한 소속·경력이 검색·답변 근거가 된다."""
    form = mixed[0]["이력서"]
    assert "~~품질관리 1팀~~ 설비관리 2팀" in form
    career = next(row for row in rows(form) if "나래바이오" in row[2])
    assert career[0] == "~~2017~2020~~" and career[2] == "~~나래바이오~~" and career[7] == "~~세척 밸리데이션~~" and career[10] == "계약직"
    assert "~~" not in "".join(text for sheet, text in mixed[0].items() if sheet != "이력서")
    assert any("취소선을 그은 글 4곳" in note for note in mixed[2].warnings)


def test_a_title_merged_over_two_rows_is_written_once(mixed):
    assert mixed[1].count("기술 인력 이력서") == 1 and mixed[1].count("아래 설비를 확인하고 인수하였음을 기록합니다.") == 1
    place = next(place for place in mixed[2].locations if mixed[1].splitlines()[place.start_line - 1] == "기술 인력 이력서")
    assert (place.sheet, place.row) == ("이력서", 3)


def test_boxes_and_checkboxes_outside_tables_follow_the_row_they_sit_on(mixed):
    """표 밖 글상자·체크박스가 시트 끝에 몰리면 어느 항목의 답인지 알 수 없다."""
    lines = [line for line in mixed[0]["인수확인서"].splitlines() if line.strip()]
    assert lines[2:] == ["1. 외관 상태", "체크박스 D7: ☑ 적합", "체크박스 E7: ☐ 부적합", "2. 부속품", "글상자 D9: 전원 케이블 1개, 설명서 1부 예비 필터 없음", "3. 특이 사항",
                         "글상자 B12: 배관 연결부에 긁힘이 있어 사진을 첨부함", "인수자: 이서연 (서명)", "2026년 12월 3일"]
    placed = {mixed[1].splitlines()[place.start_line - 1]: place.row for place in mixed[2].locations if place.sheet == "인수확인서"}
    assert placed["체크박스 D7: ☑ 적합"] == placed["1. 외관 상태"] == 7 and placed["글상자 B12: 배관 연결부에 긁힘이 있어 사진을 첨부함"] == 12


def test_a_box_answer_lands_in_the_answer_cell(mixed):
    answers = {row[0]: row[1] for row in rows(mixed[0]["QnA"])[1:]}
    assert answers[QUESTIONS[2][0]] == "6개월마다 교체 차압 0.3 bar 초과 시 즉시 교체" and answers[QUESTIONS[4][0]] == "☑ 예 ☐ 아니오"
    assert answers[QUESTIONS[0][0]] == QUESTIONS[0][1]


def test_wide_table_and_picture_sheets_keep_their_shape(mixed):
    table = rows(mixed[0]["설비데이터"])
    assert len(table) == 32 and {len(row) for row in table} == {WIDE_COLUMNS}
    assert mixed[0]["구성도"].split() == "정제수 공급 계통 [그림 B3] <!-- image -->".split()


def test_only_the_unread_pictures_are_left_for_a_person(mixed):
    assert {spot["kind"] for spot in mixed[3]["spots"]} == {"image_unread"}


def test_struck_text_on_a_slide_is_marked(tmp_path):
    pptx = pytest.importorskip("pptx")
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "변경 이력"
    box = slide.shapes.add_textbox(914400, 1828800, 4572000, 914400).text_frame.paragraphs[0]
    for text, struck in (("기준 ", False), ("0.50", True), (" bar", True), (" → 0.75 bar", False)):
        run = box.add_run()
        run.text = text
        if struck:
            run.font._element.set("strike", "sngStrike")
    out = io.BytesIO()
    deck.save(out)
    markdown, _, report = convert(tmp_path, out.getvalue(), "변경.pptx")
    assert "기준 ~~0.50 bar~~ → 0.75 bar" in markdown and report["spots"] == []
