"""자동 대조가 조용히 넘기던 오류와, 맞는 결과에 내던 경보. 합성 입력만 쓴다."""
import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import Settings
from app.source_text import SourceLine, SourceText, SourceUnit, read_source
from app.verify import verify
from app.verify_rules import normalize
from app.verify_rules.severity import flips
from tests import edge_case_files as files
from tests.fake_ocr import FakeOcr, brightness

TEXT = ("DOCX", "PDF")


def _lines(items):
    return [SourceLine(text=" | ".join(item), ref=f"표 1 · {i}행", columns=list(item)) if isinstance(item, (list, tuple))
            else SourceLine(text=item, ref=f"본문 {i}줄") for i, item in enumerate(items, 1)]


def _markdown(items):
    out = []
    for item in items:
        if not isinstance(item, (list, tuple)):
            out += ["", item] if out and out[-1].startswith("|") else [item]
            continue
        out.append("| " + " | ".join(item) + " |")
        if len(out) == 1 or not out[-2].startswith("|"):
            out.append("|" + "---|" * len(item))
    return "\n".join(out)


def _check(fmt, source, result, parser="docling"):
    paged = fmt == "PDF"
    unit = SourceUnit(key="p1" if paged else "body", label="1쪽" if paged else "본문", page=1 if paged else None, lines=_lines(source))
    markdown = _markdown(result)
    located = [{"start_line": 1, "end_line": markdown.count("\n") + 1, "page": 1}] if paged else []
    return verify(SourceText(fmt, "test", [unit]), markdown, located, parser, fmt)["spots"]


def _high(spots):
    return any(spot["severity"] == "high" for spot in spots)


# ---------------------------------------------------------------- 숫자 사이의 띄어쓰기

@pytest.mark.parametrize("fmt", TEXT)
@pytest.mark.parametrize("source, result", [
    (["시료 1 2.5 mg 채취", "시료 12.5 mg 이하"], ["시료 12.5 mg 채취", "시료 12.5 mg 이하"]),          # 붙음: 붙은 수가 원본에도 있다
    (["총 125 개 중 12 개 불량, 등급 5"], ["총 12 5 개 중 12 개 불량, 등급 5"]),                        # 갈라짐: 조각이 원본에도 있다
])
def test_numbers_joined_or_split_by_a_space_are_different_numbers(fmt, source, result):
    assert _check(fmt, source, source) == []
    assert _high(_check(fmt, source, result))


def test_a_line_break_between_two_numbers_is_only_a_line_break():
    assert _check("PDF", ["기준은 1 2 단계로 나눈다"], ["기준은 1", "2 단계로 나눈다"]) == []
    assert _check("PDF", ["기준은 1", "2 단계로 나눈다"], ["기준은 1 2 단계로 나눈다"]) == []


# ---------------------------------------------------------------- 두 곳의 값이 서로 바뀜

@pytest.mark.parametrize("fmt", TEXT)
@pytest.mark.parametrize("source, swap", [
    ([["항목", "기준"], ["보관 온도", "2~8 ℃"], ["운송 온도", "-20 ℃"], ["보관 기간", "24개월"]], (1, 2)),
    ([["항목", "기준"], ["보관 기간", "24개월"], ["유효 기간", "36개월"]], (1, 2)),
])
def test_values_swapped_between_two_rows_are_high_and_name_the_row(fmt, source, swap):
    a, b = swap
    result = [list(row) for row in source]
    result[a][1], result[b][1] = result[b][1], result[a][1]
    spots = _check(fmt, source, result)
    assert [spot["severity"] for spot in spots] == ["high", "high"]
    assert source[a][1] in spots[0]["message"] and result[a][1] in spots[0]["message"]


@pytest.mark.parametrize("fmt", TEXT)
@pytest.mark.parametrize("source, result", [
    (["1차 측정 전도도는 1250 이다", "2차 측정 전도도는 1300 이다"], ["1차 측정 전도도는 1300 이다", "2차 측정 전도도는 1250 이다"]),
    (["냉장 시료는 EQ-FRZ-0102 에 보관한다", "냉동 시료는 EQ-REF-0207 에 보관한다"],
     ["냉장 시료는 EQ-REF-0207 에 보관한다", "냉동 시료는 EQ-FRZ-0102 에 보관한다"]),
    (["로트 A 시험 결과는 적합하다", "로트 B 시험 결과는 부적합하다"], ["로트 A 시험 결과는 부적합하다", "로트 B 시험 결과는 적합하다"]),
    (["상한: 1200", "하한: 1000"], ["상한: 1000", "하한: 1200"]),
])
def test_values_swapped_between_two_sentences_are_high_although_each_word_is_still_there(fmt, source, result):
    spots = _check(fmt, source, result)
    assert {spot["line"] for spot in spots} == {1, 2} and all(spot["severity"] == "high" for spot in spots)
    assert any("서로 바뀌었는지" in spot["message"] for spot in spots)


def test_values_swapped_between_neighbouring_rows_of_an_unruled_pdf_table_are_high():
    """원본이 한 줄인 표 행은 앞뒤 결과 행까지 붙여 맞추는데, 다음 행에 있는 제 값과 맞춰 '모두 있음'으로 넘기지 않는다."""
    source = ["07 공급 온도 12.4 °C 11.0-14.0 °C 양호 기록 유지", "08 환수 온도 15.1 °C 12.0-17.0 °C 양호 기록 유지"]
    rows = [["07", "공급 온도", "12.4 °C", "11.0-14.0 °C", "양호", "기록 유지"], ["08", "환수 온도", "15.1 °C", "12.0-17.0 °C", "양호", "기록 유지"]]
    assert _check("PDF", source, rows) == []
    rows[0][3], rows[1][3] = rows[1][3], rows[0][3]
    spots = _check("PDF", source, rows)
    assert {spot["line"] for spot in spots} == {1, 3} and all(spot["severity"] == "high" for spot in spots)


def test_cells_swapped_in_a_table_whose_source_is_a_plain_line_are_reported():
    """선이 없는 PDF 표는 원본이 칸이 아니라 한 줄이다. 낱말이 모두 그 행에 있어도 차례가 다르면 칸이 바뀐 것이다."""
    source = ["잔류 처리제 비색법 ≤ 10 ppm 2.4 ppm 적합"]
    assert _check("PDF", source, [["잔류 처리제", "비색법", "≤ 10 ppm", "2.4 ppm", "적합"]]) == []
    spots = _check("PDF", source, [["2.4 ppm", "비색법", "≤ 10 ppm", "잔류 처리제", "적합"]])
    assert [(spot["kind"], spot["severity"]) for spot in spots] == [("cell_swapped", "high")]


# ---------------------------------------------------------------- 표의 자리와 순서

@pytest.mark.parametrize("fmt", [*TEXT, "MD", "HTML"])
def test_a_value_that_slides_into_an_empty_column_is_reported(fmt):
    source = [["항목", "하한", "상한"], ["압력", "", "5"], ["유량", "1", "9"]]
    assert _check(fmt, source, source) == []
    spots = _check(fmt, source, [source[0], ["압력", "5", ""], source[2]])
    assert [(spot["kind"], spot["severity"], spot["line"]) for spot in spots] == [("cell_moved", "high", 3)]
    assert "3열 → 2열" in spots[0]["message"]


def test_rows_with_column_spans_are_not_read_as_slid_columns():
    """가로 병합 행은 원본 칸 수가 결과 표보다 적다: 자리를 비교할 수 없으니 밀렸다고 하지 않는다."""
    assert _check("HTML", [["구분", "수치"], ["A", "1", "2"]], [["구분", "", "수치"], ["A", "1", "2"]]) == []


@pytest.mark.parametrize("fmt", [*TEXT, "MD"])
def test_two_cells_merged_into_one_leave_a_value_under_the_wrong_header(fmt):
    source = [["개정", "일자", "내용"], ["Rev.4", "2025-01-20", "기준 개정"]]
    spots = _check(fmt, source, [source[0], ["Rev.4 2025-01-20", "", "기준 개정"]])
    assert [(spot["severity"], spot["line"]) for spot in spots] == [("high", 3)]


@pytest.mark.parametrize("fmt", [*TEXT, "MD"])
def test_table_rows_in_another_order_are_one_finding_per_table(fmt):
    source = [["단계", "작업"], ["가", "세척 준비"], ["나", "용매 주입"], ["다", "배수 확인"]]
    spots = _check(fmt, source, [source[0], source[2], source[1], source[3]])
    assert [(spot["kind"], spot["severity"]) for spot in spots] == [("row_moved", "medium")]


def test_a_paragraph_far_from_its_place_is_reported_only_where_the_source_has_a_reading_order():
    source = ["첫째 단계로 밸브를 잠근다", "둘째 단계로 압력을 뺀다", "셋째 단계로 덮개를 연다", "넷째 단계로 필터를 바꾼다"]
    moved = [source[2], source[0], source[1], source[3]]
    assert [(spot["kind"], spot["severity"]) for spot in _check("DOCX", source, moved)] == [("moved", "low")]
    assert _check("PDF", source, moved) == []   # PDF 글자 층의 차례는 그린 차례다(2단 편집)


# ---------------------------------------------------------------- 짧은 글

@pytest.mark.parametrize("fmt", TEXT)
def test_a_short_line_is_not_found_inside_another_number_or_across_a_table_edge(fmt):
    assert [spot["source_hit"] for spot in _check(fmt, ["시험 결과", "7", "기준 7.0 이상"], ["시험 결과", "기준 7.0 이상"])] == ["7"]
    source = ["주요 지표", ["지표", "목표", "Q2"], ["수율", "95", "94"]]
    spots = _check(fmt, source, [source[0], ["", "목표", "Q2"], source[2]])   # '지표'가 표 앞줄 끝에 있다
    assert len(spots) == 1 and "빠진 칸 '지표'" in spots[0]["message"]


@pytest.mark.parametrize("fmt", TEXT)
def test_a_short_line_is_not_found_inside_another_source_line(fmt):
    source = ["Equipment serial", "담당 확인", "Equipment serial: 000-8Q17"]
    assert _check(fmt, source, source) == []
    assert [(spot["kind"], spot["source_hit"]) for spot in _check(fmt, source, source[1:])] == [("missing", "Equipment serial")]


def test_a_dropped_label_row_is_missing_not_changed_into_an_attachment_row():
    source = [["보낸 사람", "field@factory.example"], ["받는 사람", "records@factory.example"], ["1.1", "image/jpeg", "20.8 KB", "cid:photo@factory.example"]]
    spots = _check("EML", source, source[1:])
    assert [(spot["kind"], spot["source_hit"]) for spot in spots] == [("missing", "보낸 사람 | field@factory.example")]


def test_a_verdict_inside_a_table_cell_is_high_and_the_cell_is_quoted_as_shown():
    source = [["단계", "담당"], ["교육 이수", "QA 승인"]]
    spots = _check("DOCX", source, [source[0], ["교육 이수", "QA 반려"]])
    assert [spot["severity"] for spot in spots] == ["high"] and "'QA 승인' → 'QA 반려'" in spots[0]["message"]


def test_a_single_digit_in_an_empty_table_cell_is_not_a_list_number():
    source = [["항목", "값"], ["압력", ""]]
    spots = _check("DOCX", source, [source[0], ["압력", "7"]])
    assert [(spot["kind"], spot["severity"]) for spot in spots] == [("added", "high")]


# ---------------------------------------------------------------- 뜻이 뒤집힘

@pytest.mark.parametrize("before, after", [
    ("개봉한 시약은 다시 사용하지 않는다", "개봉한 시약은 다시 사용한다"), ("무균 구역 출입을 금지한다", "무균 구역 출입을 허용한다"),
    ("시료는 인계 전에 센다", "시료는 인계 후에 센다"), ("시료는 냉장 보관한다", "시료는 냉동 보관한다"),
    ("Samples shall be mixed before use", "Samples shall be mixed after use")])
def test_a_sentence_that_now_says_the_opposite_is_high(before, after):
    assert [spot["severity"] for spot in _check("DOCX", [before], [after])] == ["high"]


def test_opposites_need_the_same_ending():
    assert flips("전에", "후에") and flips("사용하지 않는다", "사용한다")
    assert not flips("전도도", "후반부") and not flips("보관", "보존")


# ---------------------------------------------------------------- XLSX

def _sheet_check(rows, result, order=None):
    lines = [SourceLine(text=" · ".join(map(str, row)), ref=f"{r}행", row=r,
                        cells=[{"cell": f"{chr(64 + c)}{r}", "value": value, "alts": []} for c, value in enumerate(row, 1) if value])
             for r, row in enumerate(rows, 1)]
    markdown, located = ["## 시트: 기록"], []
    for r, row in zip(order or range(1, len(result) + 1), result):
        markdown.append("| " + " | ".join(row) + " |")
        if r:
            located.append({"start_line": len(markdown), "end_line": len(markdown), "sheet": "기록", "row": r, "column": 1, "columns": len(row)})
    source = SourceText("XLSX", "test", [SourceUnit(key="sheet:기록", label="시트 기록", sheet="기록", lines=lines)])
    return verify(source, "\n".join(markdown), located, "docling", "XLSX")["spots"]


@pytest.mark.parametrize("row, result, kind", [
    (["함량", "99.21", "99.20", "0.03%"], ["함량", "99.21", "9920", "0.03%"], "cell_changed"),
    (["함량", "99.21", "99.2", "0.03%"], ["함량", "99.21", "9920", "0.03%"], "cell_changed"),     # '99.2'는 옆 칸 '99.21' 안에도 있다
    (["함량", "99.2", "99.2", "99.2"], ["함량", "99.2", "92.9", "99.2"], "cell_changed"),         # 같은 값이 옆 칸에 있어도 이 칸은 바뀌었다
    (["압력", "1.2", "9.8"], ["압력", "9.8", "1.2"], "cell_moved"),                                # 상한과 하한이 서로 바뀜
    (["수량", "1250"], ["수량", "12 50"], "cell_changed"), (["순도", "적합"], ["순도", "부적합"], "cell_changed"),
    (["순도", "부적합"], ["순도", ""], "cell_missing")])
def test_sheet_values_that_changed_next_to_a_lookalike_are_high(row, result, kind):
    header = ["항목", "가", "나", "다"][:len(row)]
    assert _sheet_check([header, row], [header, row]) == []
    assert [(spot["kind"], spot["severity"]) for spot in _sheet_check([header, row], [header, result])] == [(kind, "high")]


def test_a_sheet_row_repeated_or_made_up_from_fragments_is_reported():
    rows = [["로트", "값"], ["A1", "10.5"], ["A2", "11"]]
    repeated = _sheet_check(rows, [*rows, rows[1]], [1, 2, 3, 0])
    assert [(spot["kind"], spot["line"]) for spot in repeated] == [("added", 5)] and "중복" in repeated[0]["message"]
    invented = _sheet_check(rows, [*rows, ["A", "5"]], [1, 2, 3, 0])   # 'A'와 '5'는 원본 글자의 일부일 뿐이다
    assert [(spot["kind"], spot["line"]) for spot in invented] == [("added", 5)]


# ---------------------------------------------------------------- 맞는 결과에 내던 경보

def _pages(texts):
    return SourceText("PDF", "test", [SourceUnit(key=f"p{n}", label=f"{n}쪽", page=n, lines=_lines(lines)) for n, lines in enumerate(texts, 1)])


def _paged(pages):
    lines, located = [], []
    for page, texts in enumerate(pages, 1):
        located.append({"start_line": len(lines) + 1, "end_line": len(lines) + len(texts), "page": page})
        lines += texts
    return "\n".join(lines), located


def test_page_numbers_of_two_digits_are_the_same_footer():
    source = _pages([[f"본문 {'가나다라마바사아자차카타'[n]} 구역 점검", f"대외비 | 페이지 {n + 1} / 12"] for n in range(12)])
    markdown, located = _paged([[f"본문 {'가나다라마바사아자차카타'[n]} 구역 점검"] for n in range(12)])
    assert verify(source, markdown, located, "docling", "PDF")["spots"] == []


def test_lookalike_table_rows_at_page_edges_are_compared_not_taken_for_a_footer():
    """쪽마다 마지막 줄이 숫자만 다른 표 행이면 모양이 같다. 쪽 번호를 따르지 않는 숫자는 머리말·꼬리말이 아니다."""
    rows = [("10", "14.0"), ("50", "12.7"), ("86", "15.2"), ("91", "13.3")]
    source = _pages([[f"{'가나다라'[n]} 구역 기록을 적는다", "측정 기록", "담당 확인", f"{a} 습도 측정점 {b} 적합"] for n, (a, b) in enumerate(rows)])
    clean = [[f"{'가나다라'[n]} 구역 기록을 적는다", "측정 기록", "담당 확인", f"| {a} | 습도 측정점 | {b} | 적합 |"] for n, (a, b) in enumerate(rows)]
    markdown, located = _paged(clean)
    assert verify(source, markdown, located, "docling", "PDF")["spots"] == []
    spots = verify(source, markdown.replace("12.7", "17.2"), located, "docling", "PDF")["spots"]
    assert [(spot["kind"], spot["page"], spot["source_hit"]) for spot in spots] == [("changed", 2, "12.7")]


def test_a_kept_page_header_is_not_text_without_a_source():
    header = "SOP-QC-9 | 세척 절차"
    bodies = ["첫 구역을 닦는다", "둘째 구역을 닦는다", "셋째 구역을 닦는다"]
    markdown, located = _paged([[header, bodies[0]], [bodies[1]], [bodies[2]]])   # 레이아웃 모델이 한 쪽에서만 본문으로 남김
    assert verify(_pages([[header, body] for body in bodies]), markdown, located, "docling", "PDF")["spots"] == []


@pytest.mark.parametrize("fmt", TEXT)
def test_a_middle_dot_that_starts_a_wrapped_line_is_not_lost(fmt):
    joined, wrapped = ["시행일 2026-02-14 · 제1공장 관리본"], ["시행일 2026-02-14", "· 제1공장 관리본"]
    assert _check(fmt, joined, wrapped) == [] and _check(fmt, wrapped, joined) == []


def test_the_two_micro_signs_are_the_same_letter():
    assert _check("DOCX", ["전도도 1.3 \u00b5S/cm"], ["전도도 1.3 \u03bcS/cm"]) == []
    assert _high(_check("DOCX", ["전도도 1.3 \u00b5S/cm"], ["전도도 1.3 mS/cm"]))


def test_a_word_hyphenated_at_a_pdf_line_end_is_not_changed():
    assert _check("PDF", ["The purification and vali-", "dation of the protein"], ["The purification and validation of the protein"]) == []


def test_a_footnote_mark_that_became_a_plain_digit_is_low_but_a_lost_exponent_is_high():
    assert [spot["severity"] for spot in _check("PDF", ["출하를 보류한다.¹"], ["출하를 보류한다. 1"])] == ["low"]
    assert [spot["severity"] for spot in _check("PDF", ["균수 3 × 10⁶ CFU/mL"], ["균수 3 × 106 CFU/mL"])] == ["high"]


def test_a_symbol_in_a_missing_line_is_not_reported_again_on_another_line():
    source = ["제1공장 · 품질보증 부서", "조직·제품과 관계가 없는 가상 문서"]
    spots = _check("DOCX", source, source[:1])
    assert [(spot["kind"], spot["source_hit"]) for spot in spots] == [("missing", source[1])]


def test_a_dropped_line_is_missing_not_paired_with_a_line_already_explained():
    source = ["1.1 현재 판정 한도 ≤ 1,250 μS/cm", "담당 확인", "참고용 이전 판정 한도 ≤ 1,205 μS/cm"]
    spots = _check("PDF", source, source[:2])
    assert [(spot["kind"], spot["result_hit"]) for spot in spots] == [("missing", "")]


# ---------------------------------------------------------------- 메일

def test_text_added_to_a_mail_body_table_is_reported_but_console_tables_are_not():
    row = lambda *cells, ref: SourceLine(text=" | ".join(cells), ref=ref, columns=list(cells))   # noqa: E731
    source = SourceText("EML", "test", [
        SourceUnit(key="headers", label="메일 헤더", lines=[SourceLine(text="점검 결과", ref="subject"), row("보낸 사람", "qc@example.com", ref="from")]),
        SourceUnit(key="body", label="본문", lines=[row("설비", "압력", ref="표 1 · 1행"), row("P-1", "17 bar", ref="표 1 · 2행")])])
    markdown = "# 점검 결과\n\n| 항목 | 값 |\n|---|---|\n| 보낸 사람 | qc@example.com |\n\n| 설비 | 압력 |\n|---|---|\n| P-1 | 17 bar |"
    assert verify(source, markdown, [], "python-eml", "EML")["spots"] == []
    assert _high(verify(source, markdown + "\n| P-1 | 17 bar |", [], "python-eml", "EML")["spots"])


# ---------------------------------------------------------------- Office 그림 OCR

def _pictured(tmp_path, monkeypatch, reply):
    from app.parsing import ParseEngine
    path = tmp_path / "그림.docx"
    body = files.para(files.run("점검 구역")) + files.para(files.picture(1, "r1")) + files.para(files.picture(2, "r2"))
    path.write_bytes(files.docx(body, {"r1": ("a.png", files.png(40, 30, (10, 10, 10))), "r2": ("b.png", files.png(40, 30, (240, 240, 240)))}))
    fake = FakeOcr(reply)
    try:
        fake.env(monkeypatch, mode="auto", kind="general")
        out, settings = io.StringIO(), Settings(runtime_dir=tmp_path / "rt")
        settings.work.mkdir(parents=True)
        done = ParseEngine(settings).convert(path, "DOCX", {}, {}, out)
    finally:
        fake.close()
    located = [location.model_dump() for location in done.locations]
    spots = verify(read_source(path, "DOCX", None), out.getvalue(), located, done.parser, "DOCX", done.evidence)["spots"]
    return done.evidence["office_ocr"], [spot for spot in spots if spot["kind"] == "image_unread"]


def test_pictures_that_were_read_and_had_no_text_are_not_unread(tmp_path, monkeypatch):
    pytest.importorskip("docling")
    stats, unread = _pictured(tmp_path, monkeypatch, lambda prompt, png: "")
    assert (stats["attempted"], stats["empty"], stats["failed"]) == (2, 2, 0) and unread == []


def test_a_failed_picture_is_reported_although_another_one_was_read(tmp_path, monkeypatch):
    pytest.importorskip("docling")
    stats, unread = _pictured(tmp_path, monkeypatch, lambda prompt, png: "명판 PX-1" if brightness(png) < 128 else (400, {"error": "bad image"}))
    assert (stats["recognized"], stats["failed"]) == (1, 1)
    assert len(unread) == 1 and "2개 중 1개" in unread[0]["message"]


def test_digit_gaps_survive_in_compared_text_only_between_digits():
    assert normalize.compact("1 2.5 mg | 3") == "1 2.5mg3" and normalize.compact("| 1 | 23 |") == "1 23"
    assert normalize.holds("99.2199.20", "99.2") is False and normalize.holds("온도99.2도", "99.2")


_TRADED_ROWS = """
from tests.test_verify_blind_spots import _check
source = [["품목", "제조번호", "위치", "상태", "비고"], ["FBX-101", "2026A031", "랙 D-2", "보류", "동일 보관 구간"],
          ["FBX-101", "2026A032", "랙 D-3", "보류", "동일 보관 구간"]]
result = [list(row) for row in source]
result[1][2], result[2][2] = result[2][2], result[1][2]
print([(spot["kind"], spot["line"]) for spot in _check("PDF", source, result, "pdf-text")])
"""


def test_two_rows_that_traded_a_value_are_paired_with_their_own_rows_on_every_run():
    seeds = ("0", "1", "2", "3")
    runs = [subprocess.run([sys.executable, "-c", _TRADED_ROWS], cwd=Path(__file__).resolve().parents[1], check=True, capture_output=True, encoding="utf-8",
                           env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONIOENCODING": "utf-8"}).stdout.strip() for seed in seeds]
    assert runs == ["[('changed', 3), ('changed', 4)]"] * len(seeds)
