"""Word 번호 매기기 형식: 한글 번호와 괄호 모양을 결과에 남기고, 자동 대조·청킹이 그 번호를 원본 밖의 글로 보지 않는다."""
import pytest

from app.adapters.word_numbering import korean_counter, needs_template, render_template
from app.chunking import sentence_bounds
from app.config import Settings
from app.source_text import read_source
from app.verify import verify
from tests import edge_case_files as files


@pytest.mark.parametrize("num_fmt, values, expected", [
    ("ganada", [1, 2, 14, 15, 28, 29], ["가", "나", "하", "가", "하", "가"]),
    ("chosung", [1, 3, 14, 15], ["ㄱ", "ㄷ", "ㅎ", "ㄱ"]),
    ("koreanCounting", [1, 9, 10, 11, 20, 21, 99, 100, 101, 110, 1000, 1234, 10000, 12345, 110000],
     ["일", "구", "십", "십일", "이십", "이십일", "구십구", "백", "백일", "백십", "천", "천이백삼십사", "만", "만이천삼백사십오", "십일만"]),
    ("koreanDigital", [1, 10, 100, 205], ["일", "일영", "일영영", "이영오"]),
    ("koreanDigital2", [1, 10, 100], ["一", "一零", "一零零"]),
    ("koreanLegal", [1, 2, 9, 10, 21, 32, 43, 54, 65, 76, 87, 98, 99, 100, 101],
     ["하나", "둘", "아홉", "열", "스물하나", "서른둘", "마흔셋", "쉰넷", "예순다섯", "일흔여섯", "여든일곱", "아흔여덟", "아흔아홉", "백", "백일"]),
])
def test_korean_counters_follow_the_word_compatible_rules(num_fmt, values, expected):
    """LibreOffice가 Word와 맞춘 규칙(i18npool 시험값 포함): 가나다·ㄱㄴㄷ은 14개마다 처음으로, 한자어 수는 단위 앞의 일을 쓰지 않는다."""
    assert [korean_counter(value, num_fmt) for value in values] == expected


def test_out_of_range_counters_and_unknown_formats_stay_digits():
    assert [korean_counter(0, "ganada"), korean_counter(-3, "koreanLegal"), korean_counter(7, "decimal")] == ["0", "-3", "7"]


def test_templates_are_rendered_only_where_docling_loses_the_shape():
    assert needs_template("%1.", {0: "ganada"}) and needs_template("%2.", {0: "ganada", 1: "decimal"})
    assert needs_template("%1)", {0: "decimal"}) and needs_template("(%1)", {0: "decimal"}) and needs_template("제%1장", {0: "decimal"})
    assert not needs_template("%1.", {0: "decimal"}) and not needs_template("%1.%2.", {0: "decimal", 1: "lowerLetter"})
    assert not needs_template("", {0: "ganada"}) and not needs_template("가", {0: "ganada"})  # 번호 자리(%N)가 없는 수준
    counters, formats = {0: 2, 1: 11}, {0: "ganada", 1: "koreanCounting"}
    assert render_template("(%1)-%2.", counters.get, formats.get, lambda value, fmt: "?") == "(나)-십일."
    assert render_template("%1.%2)", counters.get, {0: "decimal", 1: "ganada"}.get, lambda value, fmt: str(value)) == "2.카)"


def _official_document() -> bytes:
    """공문서 항목 번호(1. → 가. → 1) → 가) → (1) → (가) → ①)와 단일 수준 한글 형식."""
    official = [("decimal", "%1."), ("ganada", "%2."), ("decimal", "%3)"), ("ganada", "%4)"), ("decimal", "(%5)"), ("ganada", "(%6)"),
                ("decimalEnclosedCircle", "%7")]
    singles = [("chosung", "%1."), ("koreanCounting", "%1.", 10), ("koreanDigital", "%1.", 10), ("koreanDigital2", "%1.", 10),
               ("koreanLegal", "%1.", 20), ("ganada", "제%1항"), ("decimal", "%1)"), ("decimal", "(%1)"), ("decimal", "%1.")]
    numbering = files.numbering_lists(official, *[[level] for level in singles])
    body = "".join(files.list_para(1, f"수준 {n} 항목", n) + files.list_para(1, f"수준 {n} 둘째", n) for n in range(len(official)))
    body += "".join(files.list_para(k + 2, f"{level[0]} 항목") + files.list_para(k + 2, f"{level[0]} 둘째") for k, level in enumerate(singles))
    return files.docx(body, numbering=numbering)


OFFICIAL_LINES = [
    "1. 수준 0 항목", "2. 수준 0 둘째", "- 가. 수준 1 항목", "- 나. 수준 1 둘째", "- 1) 수준 2 항목", "- 2) 수준 2 둘째",
    "- 가) 수준 3 항목", "- 나) 수준 3 둘째", "- (1) 수준 4 항목", "- (2) 수준 4 둘째", "- (가) 수준 5 항목", "- (나) 수준 5 둘째",
    "- ① 수준 6 항목", "- ② 수준 6 둘째",
    "- ㄱ. chosung 항목", "- ㄴ. chosung 둘째", "- 십. koreanCounting 항목", "- 십일. koreanCounting 둘째",
    "- 일영. koreanDigital 항목", "- 일일. koreanDigital 둘째", "- 一零. koreanDigital2 항목", "- 一一. koreanDigital2 둘째",
    "- 스물. koreanLegal 항목", "- 스물하나. koreanLegal 둘째", "- 제가항 ganada 항목", "- 제나항 ganada 둘째",
    "- 1) decimal 항목", "- 2) decimal 둘째", "- (1) decimal 항목", "- (2) decimal 둘째", "1. decimal 항목", "2. decimal 둘째",
]


def _parse(tmp_path, data: bytes):
    pytest.importorskip("docling.document_converter")
    from app.adapters.docling import DoclingAdapter
    path = tmp_path / "numbering.docx"
    path.write_bytes(data)
    return path, DoclingAdapter(Settings(tmp_path)).parse(path, "DOCX").markdown


def test_korean_numbering_and_bracket_shapes_reach_the_result_without_qc_spots(tmp_path):
    """Docling 기본 처리는 한글 형식을 '- 글'로(번호 없음), 1)·(1)을 1.1.1.·1.로 냈다."""
    path, markdown = _parse(tmp_path, _official_document())
    lines = [line for line in markdown.split("\n") if line.strip()]
    assert [line.strip() for line in lines] == OFFICIAL_LINES
    assert [len(line) - len(line.lstrip()) for line in lines[:14:2]] == [0, 4, 8, 12, 16, 20, 24]  # 수준마다 한 단계씩 들어간다
    source = read_source(path, "DOCX", Settings(runtime_dir=tmp_path))
    assert verify(source, markdown, [], "docling", "DOCX")["spots"] == []


def test_numbered_headings_count_per_list_like_word(tmp_path):
    """Docling 기본 처리: '## 개요'(한글 번호 없음), '1.1. 범위'·'1.3. 준비'(이어 셈), '1 총칙'(제·장 빠짐), '3 숫자 제목'(다른 목록과 이어 셈)."""
    numbering = files.numbering_lists([("ganada", "%1."), ("decimal", "%2)")], [("decimal", "제%1장")], [("decimal", "%1.")])
    body = "".join([
        files.list_para(1, "개요", style="Heading1"), files.list_para(1, "범위", 1), files.list_para(1, "목적", 1),
        files.list_para(1, "절차", style="Heading1"), files.list_para(1, "준비", 1),
        files.list_para(2, "총칙", style="Heading1"), files.list_para(2, "운영", style="Heading1"),
        files.list_para(3, "숫자 제목", style="Heading1"),
    ])
    path, markdown = _parse(tmp_path, files.docx(body, styles=files.heading_style(), numbering=numbering))
    assert [line for line in markdown.split("\n") if line.strip()] == [
        "## 가. 개요", "- 1) 범위", "- 2) 목적", "## 나. 절차", "- 1) 준비", "## 제1장 총칙", "## 제2장 운영", "## 1 숫자 제목"]
    source = read_source(path, "DOCX", Settings(runtime_dir=tmp_path))
    assert verify(source, markdown, [], "docling", "DOCX")["spots"] == []


def test_a_numeral_inside_the_text_is_still_compared():
    """목록 번호로 보는 것은 줄 머리의 번호뿐이다. 글 가운데 끼어든 '스물하나.'는 결과에만 있는 글이다."""
    from app.source_text import SourceText
    from tests.test_verify_two_way import _unit
    source = SourceText("DOCX", "test", [_unit("body", "본문", ["보관 기간 기록", "교정 주기 확인"])])
    clean = verify(source, "- 스물하나. 보관 기간 기록\n- ㄱ. 교정 주기 확인", [], "docling", "DOCX")
    assert clean["spots"] == []
    inside = verify(source, "보관 기간 스물하나. 기록\n교정 주기 확인", [], "docling", "DOCX")
    assert [(spot["kind"], spot["result_hit"]) for spot in inside["spots"]] == [("added", "스물하나.")]


def test_chunking_keeps_the_same_list_numeral_as_the_qc_rules():
    from app import chunking
    from app.textnorm import LIST_NUMERAL
    assert chunking._LIST_NUMERAL == LIST_NUMERAL


def test_list_numbers_at_line_start_do_not_end_a_sentence():
    text = "- 가. 공문 수준 1. 둘째 문장.\n- 십일. 단일 항목이다. 끝.\n## 제1장 총칙. 본문.\n    - (1) 세부. 다음."
    bounds = sentence_bounds(text, 0, len(text))
    parts = [text[a:b] for a, b in zip([0] + bounds, bounds + [len(text)])]
    assert parts == ["- 가. 공문 수준 1. ", "둘째 문장.\n", "- 십일. 단일 항목이다. ", "끝.\n", "## 제1장 총칙. ", "본문.\n    ",
                     "- (1) 세부. ", "다음."]


@pytest.mark.parametrize("fmt,pattern,second,last", [("decimal", "%1.", "2.", "6."), ("ganada", "%1)", "나)", "바)")])
def test_word_cell_lists_are_contained_in_the_table(tmp_path, fmt, pattern, second, last):
    table = files.table([
        [files.cell("구분"), files.cell("조건")],
        [files.cell("시험1"), files.cell(files.list_para(1, "압력 15 kPa") + files.list_para(1, "합격"))],
        [files.cell("시험2"), files.cell(files.list_para(1, "압력 16 kPa") + files.list_para(1, "보류"))],
    ], 2)
    body = files.list_para(1, "요건 12") + table + files.list_para(1, "보고 57") + files.para(files.run("합격"))
    path, result = _parse(tmp_path, files.docx(body, numbering=files.numbering_lists([(fmt, pattern)])))
    assert result.count("압력 15 kPa") == result.count("압력 16 kPa") == result.count("보류") == 1
    assert result.count("합격") == 2
    assert any(line.startswith("| 시험1") and f"{second} 압력 15 kPa" in line for line in result.splitlines())
    assert result.index("시험2") < result.index(f"{last} 보고 57")
    source = read_source(path, "DOCX", Settings(runtime_dir=tmp_path))
    assert not verify(source, result, [], "docling", "DOCX")["spots"]
    assert verify(source, result.replace("15 kPa", "95 kPa"), [], "docling", "DOCX")["spots"]


def test_repeated_word_cell_lists_do_not_turn_item_numbers_into_measurements(tmp_path):
    rows = [[files.cell("지점"), files.cell("점검")]]
    for n in range(1, 8):
        rows.append([files.cell(f"영역 {n}"), files.cell(files.list_para(1, "압력 25 kPa") + files.list_para(1, "온도 70 C"))])
    body = files.list_para(1, "점검 기록") + files.table(rows, 2)
    path, result = _parse(tmp_path, files.docx(body, numbering=files.numbering_lists([("decimal", "%1.")])))
    assert "10. 압력 25 kPa 11. 온도 70 C" in result
    source = read_source(path, "DOCX", Settings(tmp_path))
    assert verify(source, result, [], "docling", "DOCX")["spots"] == []
    bad = result.replace("10. 압력 25 kPa", "10. 압력 99 kPa")
    assert any("99" in s["result"] for s in verify(source, bad, [], "docling", "DOCX")["spots"])
