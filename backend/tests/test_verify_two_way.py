"""자동 대조의 양방향 검사(결과에만 있는 글), 표 행 칸 대조, 심각도, 읽지 않은 그림, 메일 HTML 본문. 합성 입력만 쓴다."""
from pathlib import Path

import pytest

from app.adapters import docling as docling_adapter
from app import source_text as source_module
from app.source_text import SourceLine, SourceText, SourceUnit, read_source
from app.verify import verify
from tests import edge_case_files as office


def _unit(key, label, lines, page=None, kind="text"):
    return SourceUnit(key=key, label=label, page=page, kind=kind,
                      lines=[line if isinstance(line, SourceLine) else SourceLine(text=line, ref=f"{label} {i}줄")
                             for i, line in enumerate(lines, 1)])


def _row(*cells, ref="표 1 · 1행"):
    return SourceLine(text=" | ".join(cells), ref=ref, columns=list(cells))


def _spots(result):
    return [(spot["kind"], spot["severity"], spot["line"]) for spot in result["spots"]]


# ---------------------------------------------------------------- 결과에만 있는 글

def test_a_verdict_prefixed_in_the_result_is_caught_although_the_source_line_is_inside_it():
    """원본 줄이 결과 줄 안에 그대로 있어도('적합 기기' ⊂ '부적합 기기') 앞에 붙은 '부'가 원본으로 설명되지 않는다."""
    source = SourceText("PDF", "test", [_unit("p1", "1쪽", ["적합 기기의 교정 표지를 바꾼다", "판정 결과 기록"], page=1)])
    result = verify(source, "부적합 기기의 교정 표지를 바꾼다\n판정 결과 기록", [{"start_line": 1, "end_line": 2, "page": 1}], "docling", "PDF")
    assert _spots(result) == [("added", "high", 1)]
    assert "부적합" in result["spots"][0]["result_hit"] and "덧붙음" in result["spots"][0]["message"]
    clean = verify(source, "적합 기기의 교정 표지를 바꾼다\n판정 결과 기록", [{"start_line": 1, "end_line": 2, "page": 1}], "docling", "PDF")
    assert clean["spots"] == []


def test_a_number_appended_to_a_line_is_caught_even_if_the_number_is_elsewhere_in_the_source():
    source = SourceText("DOCX", "test", [_unit("body", "본문", ["온습도계를 점검한다", "기준 온도 37.4 ℃"])])
    result = verify(source, "온습도계를 점검한다 37.4\n기준 온도 37.4 ℃", [], "docling", "DOCX")
    assert _spots(result) == [("added", "high", 1)]


def test_console_labels_and_list_numbers_are_not_extra_text():
    source = SourceText("PPTX", "test", [_unit("p1", "슬라이드 1", ["검토 순서", "주요 지표 확인", "다음 회의 안건 NOTES-602"], page=1)])
    markdown = "검토 순서\n1. 주요 지표 확인\n\n> 발표자 메모(슬라이드 1): 다음 회의 안건 NOTES-602"
    assert verify(source, markdown, [{"start_line": 1, "end_line": 4, "page": 1}], "docling", "PPTX")["spots"] == []


def test_bullet_glyphs_at_line_start_are_compared_the_same_way_on_both_sides():
    """줄 앞 기호를 원본·결과 한쪽에서만 걷으면 '●'가 결과에만 있는 글(또는 빠진 글)로 잡힌다: 표 첫 칸, 굵게 쓴 줄,
    목록 표시 뒤의 기호, 문단 안 줄바꿈, 파서가 목록 표시로 바꾼 기호."""
    source = SourceText("DOCX", "test", [_unit("body", "본문", [
        _row("● 시료 보관", "-70℃"), _row("● 운송", "드라이아이스", ref="표 1 · 2행"),
        "● 주요 내용 굵게", "● 기호만 굵은 줄", "● 목록 안 기호", "● 첫 줄\n● 둘째 줄", "➢ 화살표 글머리 줄", "※ 참고 사항"])])
    markdown = ("| ● 시료 보관 | -70℃ |\n|---|---|\n| ● 운송 | 드라이아이스 |\n\n**● 주요 내용 굵게**\n\n**●** 기호만 굵은 줄\n\n"
                "- ● 목록 안 기호\n\n● 첫 줄  \n● 둘째 줄\n\n- 화살표 글머리 줄\n\n※ 참고 사항")
    assert verify(source, markdown, [], "docling", "DOCX")["spots"] == []


def test_a_bullet_glyph_that_is_not_at_line_start_or_carries_meaning_is_still_compared():
    source = SourceText("DOCX", "test", [_unit("body", "본문", ["시료 보관 기준", "✓ 확인 완료"])])
    result = verify(source, "시료 ● 보관 기준\n\n- 확인 완료", [], "docling", "DOCX")
    kinds = {(spot["kind"], spot["result_hit"] or spot.get("source_hit")) for spot in result["spots"]}
    assert ("added", "●") in kinds
    assert any(spot["kind"] != "added" and "✓" in spot["message"] for spot in result["spots"])


def test_list_numbers_made_from_numbering_formats_are_not_extra_text():
    """Docling은 번호 매기기 서식(lvlText·numFmt)으로 목록 표시를 만든다. 원본 XML에는 글자로 없으므로 결과에만 있는 글이 아니다."""
    lines = ["시료 보관 조건", "운송 조건", "보관 기간 기록", "교정 주기 확인", "세부 절차 안내", "참고 문서 목록"]
    source = SourceText("DOCX", "test", [_unit("body", "본문", lines)])
    markdown = "- 제1조 시료 보관 조건\n- ① 운송 조건\n- →1. 보관 기간 기록\n- 1.2. 교정 주기 확인\n(1) 세부 절차 안내\n- (가) 참고 문서 목록"
    assert verify(source, markdown, [], "docling", "DOCX")["spots"] == []
    inside = verify(source, "시료 ① 보관 조건\n" + "\n".join(lines[1:]), [], "docling", "DOCX")
    assert [(spot["kind"], spot["result_hit"]) for spot in inside["spots"]] == [("added", "①")]


def test_text_moved_to_another_line_is_not_reported_as_extra():
    """원본 한 줄(그림 대체 글 + 링크 글)이 결과에서 두 줄로 나뉘고 순서가 바뀌어도 결과에만 있는 글이 아니다."""
    source = SourceText("HTM", "test", [_unit("body", "본문", ["공정 흐름도 관련 문서 7", "꼬리 문구 9"])])
    markdown = "[관련 문서 7](http://example.invalid)\n\n공정 흐름도\n\n꼬리 문구 9"
    assert verify(source, markdown, [], "docling", "HTM")["spots"] == []


def test_a_hidden_draft_slide_is_not_compared_with_the_visible_slide_it_resembles():
    """숨긴 초안 슬라이드는 보이는 확정 슬라이드와 제목·설비 줄이 같다. 같은 줄로 '결과에 들어갔다'고 보고 초안 값을 '바뀜'으로 짚지 않는다."""
    draft = _unit("p2", "슬라이드 2", ["2. 확정 교정값", "2.1 설비 EQ-COOL-02", "2.2 초안 압력 0.80 bar", "2.3 초안 판정 부적합"], page=2, kind="hidden")
    final = _unit("p3", "슬라이드 3", ["2. 확정 교정값", "2.1 설비 EQ-COOL-02", "2.2 승인 압력 0.08 bar", "2.3 승인 판정 적합"], page=3)
    shown = "2. 확정 교정값\n2.1 설비 EQ-COOL-02\n2.2 승인 압력 0.08 bar\n2.3 승인 판정 적합"
    located = [{"start_line": 1, "end_line": 4, "page": 3}]
    result = verify(SourceText("PPTX", "test", [draft, final]), shown, located, "docling", "PPTX")
    assert result["spots"] == [] and {u["key"]: u["state"] for u in result["units"]}["p2"] == "hidden"
    # 숨긴 슬라이드를 넣은 결과(포함 옵션)에서 바뀐 값은 그대로 짚는다.
    included = "2. 확정 교정값\n2.1 설비 EQ-COOL-02\n2.2 초안 압력 0.80 bar\n2.3 초안 판정 적합\n" + shown
    both = [{"start_line": 1, "end_line": 4, "page": 2}, {"start_line": 5, "end_line": 8, "page": 3}]
    kinds = [(spot["kind"], spot["severity"]) for spot in verify(SourceText("PPTX", "test", [draft, final]), included, both, "docling", "PPTX")["spots"]]
    assert ("changed", "high") in kinds or ("added", "high") in kinds


# ---------------------------------------------------------------- 한 줄 대조·심각도

def test_a_changed_unit_is_not_hidden_by_the_same_unit_on_the_next_row():
    """다음 행에도 '°C'가 있어도 앞뒤 줄 낱말과 맞춰 'C → F'를 놓치지 않는다. 숫자 뒤 단위가 바뀌면 높음."""
    rows = [["온도 기록계", "±0.4 °C", "계측실"], ["초저온 냉동고", "±1.0 °C", "교정연구소"], ["항온 배양기", "±0.5 °C", "계측실"]]
    source = SourceText("DOCX", "test", [_unit("body", "본문", [_row(*row, ref=f"표 1 · {i}행") for i, row in enumerate(rows, 1)])])
    lines = ["| " + " | ".join(row) + " |" for row in rows]
    lines[1] = lines[1].replace("°C", "°F")
    result = verify(source, "\n".join(lines), [], "docling", "DOCX")
    assert _spots(result) == [("changed", "high", 2)]


def test_verdict_and_unit_changes_in_text_are_high():
    source = SourceText("DOCX", "test", [_unit("body", "본문", ["공급 압력은 재측정에서 2.6 bar로 확인되었다", "최종 판정은 PASS로 기록한다"])])
    result = verify(source, "공급 압력은 재측정에서 2.6 mbar로 확인되었다\n최종 판정은 FAIL로 기록한다", [], "docling", "DOCX")
    assert sorted(_spots(result)) == [("changed", "high", 1), ("changed", "high", 2)]


def test_thousands_separators_are_the_same_number():
    source = SourceText("DOCX", "test", [_unit("body", "본문", ["입자 수 1250 개/mL 이하", _row("이론단수", "≥ 2000", "주 피크")])])
    result = verify(source, "입자 수 1,250 개/mL 이하\n\n| 이론단수 | ≥ 2,000 | 주 피크 |", [], "docling", "DOCX")
    assert result["spots"] == []


def test_unlocated_documents_count_against_the_whole_source():
    """위치 없는 결과(메일·DOCX)는 결과 전체를 본다: 다른 단위에 같은 낱말이 있다고 바뀐 낱말을 넘기지 않는다."""
    headers = _unit("headers", "메일 헤더", [_row("보낸 사람", "field@factory.example"), _row("받는 사람", "records@factory.example")])
    files = _unit("attachments", "첨부 목록", [_row("1.1", "image/jpeg", "20.8 KB", "cid:photo@factory.example")])
    source = SourceText("EML", "test", [headers, files])
    markdown = ("| 항목 | 값 |\n|---|---|\n| 보낸 사람 | field@factory.example |\n| 받는 사람 | records@factoay.example |\n\n"
                "| 위치 | 형식 | 크기 | 연결 |\n|---|---|---|---|\n| 1.1 | image/jpeg | 20.8 KB | cid:photo@factory.example |")
    result = verify(source, markdown, [], "python-eml", "EML")
    assert [(kind, line) for kind, _, line in _spots(result)] == [("changed", 4)]


# ---------------------------------------------------------------- 표 행(칸) 대조

def test_swapped_cells_in_a_document_table_are_reported():
    source = SourceText("DOCX", "test", [_unit("body", "본문", [_row("전도도계", "EQ-CND-02", "12개월", "±0.5 µS/cm")])])
    result = verify(source, "| 전도도계 | ±0.5 µS/cm | 12개월 | EQ-CND-02 |", [], "docling", "DOCX")
    assert _spots(result) == [("cell_swapped", "high", 1)]
    assert "자리가 바뀐 칸" in result["spots"][0]["message"]


def test_a_dropped_row_is_missing_where_it_should_be_not_paired_with_a_lookalike_row():
    rows = [("1", "탱크부", "탱크 맨홀", "SUS316L", "25"), ("4", "탱크부", "도어 가스켓", "PTFE", "16"),
            ("6", "탱크부", "탱크 천장", "SUS316L", "25"), ("15", "배관부", "분기 배관", "SUS316L", "25")]
    source = SourceText("DOCX", "test", [_unit("body", "본문", [_row(*row, ref=f"표 1 · {i}행") for i, row in enumerate(rows, 1)])])
    kept = [row for row in rows if row[0] != "6"]
    result = verify(source, "\n".join("| " + " | ".join(row) + " |" for row in kept), [], "docling", "DOCX")
    assert [(spot["kind"], spot["line"], spot["result_role"]) for spot in result["spots"]] == [("missing", 2, "before")]


def test_docx_vertically_merged_cells_repeat_like_the_parser():
    body = office.table([[office.cell(office.para(office.run("보관")), vmerge="restart"), office.cell(office.para(office.run("온도 -70℃")))],
                         [office.cell(office.para(""), vmerge="continue"), office.cell(office.para(office.run("습도 ≤ 30%")))]], 2)
    path = Path(pytest.importorskip("tempfile").mkdtemp()) / "병합.docx"
    path.write_bytes(office.docx(body))
    source = read_source(path, "DOCX", None)
    assert [line.columns for line in source.units[0].lines] == [["보관", "온도 -70℃"], ["보관", "습도 ≤ 30%"]]


def test_markdown_table_rows_with_links_match_the_same_markdown_result(tmp_path):
    """MD 원본은 결과와 같은 Markdown이다: 표 행에 칸 목록이 있어도 링크·강조 표시를 결과 줄처럼 걷고 대조한다."""
    text = ("# 현장 공유\n\n| 파일 | 담당 |\n| --- | --- |\n| [SOP-QC-014_v3.docx](<../01_sop/SOP-QC-014_v3.docx>) | **QC** |\n"
            "| [교정일정_2026.xlsx](../04/교정일정_2026.xlsx) | 설비팀 |\n")
    path = tmp_path / "안내.md"
    path.write_text(text, encoding="utf-8")
    from app.config import Settings
    source = read_source(path, "MD", Settings(runtime_dir=tmp_path / "rt"))
    assert any(line.columns for line in source.units[0].lines)
    result = verify(source, text, [], "python-text", "MD")
    assert result["spots"] == [] and result["units"][0]["coverage"] == 1.0


def test_html_rowspan_cells_repeat_like_the_parser_and_colspan_stays_once(tmp_path):
    path = tmp_path / "병합.html"
    path.write_text("<table><tr><td rowspan=3>A</td><td rowspan=2>B</td><td>c1</td></tr><tr><td>c2</td></tr>"
                    "<tr><td colspan=2>넓음</td></tr><tr><td>x</td><td rowspan=2 colspan=2>Z</td></tr><tr><td>y</td></tr></table>",
                    encoding="utf-8")
    source = read_source(path, "HTML", None)
    assert [line.columns for line in source.units[0].lines] == [["A", "B", "c1"], ["A", "B", "c2"], ["A", "넓음"], ["x", "Z"], ["y", "Z"]]


# ---------------------------------------------------------------- XLSX

def _sheet(rows, name="기록"):
    lines = [SourceLine(text=" · ".join(f"{c} {v}" for c, v in cells), ref=f"{n}행", row=n,
                        cells=[{"cell": c, "value": v, "alts": []} for c, v in cells]) for n, cells in rows]
    return SourceUnit(key=f"sheet:{name}", label=f"시트 {name}", sheet=name, lines=lines)


def test_text_appended_to_a_cell_value_is_not_a_merged_cell():
    sheet = _sheet([(2, [("A2", "EQ-TH-08"), ("B2", "온습도계")]), (3, [("A3", "PX-06"), ("B3", "1.25 bar")])])
    markdown = "## 시트: 기록\n| EQ-TH-08 | 온습도계 37.4 |\n| PX-06 | 1.25 mbar |"
    locations = [{"start_line": 2, "end_line": 2, "sheet": "기록", "row": 2}, {"start_line": 3, "end_line": 3, "sheet": "기록", "row": 3}]
    result = verify(SourceText("XLSX", "test", [sheet]), markdown, locations, "docling", "XLSX")
    assert sorted((s["kind"], s["cell"]) for s in result["spots"]) == [("cell_changed", "B2"), ("cell_changed", "B3")]
    merged = verify(SourceText("XLSX", "test", [_sheet([(2, [("A2", "EQ-TH-08"), ("B2", "온습도계"), ("C2", "37.4")])])]),
                    "## 시트: 기록\n| EQ-TH-08 | 온습도계 37.4 |", locations[:1], "docling", "XLSX")
    assert merged["spots"] == []  # 옆 칸 값이 합쳐진 것은 원본으로 설명된다


def test_values_in_cells_that_are_empty_in_the_source_are_added_unless_vertically_merged():
    sheet = _sheet([(2, [("A2", "구간 1"), ("B2", "17")]), (3, [("B3", "18")])])
    locations = [{"start_line": 2, "end_line": 2, "sheet": "기록", "row": 2}, {"start_line": 3, "end_line": 3, "sheet": "기록", "row": 3}]
    repeated = verify(SourceText("XLSX", "test", [sheet]), "## 시트: 기록\n| 구간 1 | 17 |\n| 구간 1 | 18 |", locations, "docling", "XLSX")
    assert repeated["spots"] == []  # 세로 병합: 파서는 이어지는 행마다 값을 반복한다
    invented = verify(SourceText("XLSX", "test", [sheet]), "## 시트: 기록\n| 구간 1 | 17 |\n| 구간 9 | 18 |", locations, "docling", "XLSX")
    assert [(s["kind"], s["cell"]) for s in invented["spots"]] == [("cell_added", "A3")]


def test_rows_without_a_location_are_compared_only_with_the_sheet_whose_title_they_follow():
    """행 위치를 정하지 못한 표는 앞뒤 시트가 아니라 앞의 '## 시트:' 제목이 가리키는 시트 원본과 대조한다."""
    first = _sheet([(1, [("A1", "Project"), ("B1", "NB-01")])], "#1. General Information")
    middle = _sheet([(1, [("A1", "#4. Downstream Process Development")]), (2, [("A2", "Capture"), ("B2", "Protein A")])], "#4. DSP")
    last = _sheet([(1, [("A1", "Owner"), ("B1", "QA")])], "Last")
    markdown = "\n".join(["## 시트: #1. General Information", "", "| Project | NB-01 |", "|---|---|", "",
                          "## 시트: #4. DSP", "", "| #4. Downstream Process Development | | |", "|---|---|---|", "| Capture | Protein A | |", "",
                          "## 시트: Last", "", "| Owner | QA |", "|---|---|"])
    located = [{"start_line": 3, "end_line": 3, "sheet": "#1. General Information", "row": 1, "column": 1, "columns": 2},
               {"start_line": 14, "end_line": 14, "sheet": "Last", "row": 1, "column": 1, "columns": 2}]
    source = SourceText("XLSX", "test", [first, middle, last])
    assert verify(source, markdown, located, "docling", "XLSX")["spots"] == []
    changed = verify(source, markdown.replace("Protein A", "Protein G"), located, "docling", "XLSX")
    assert changed["spots"] and {s["sheet"] for s in changed["spots"]} == {"#4. DSP"}


def test_cell_spots_quote_the_result_cell_as_shown():
    sheet = _sheet([(1, [("A1", "Step"), ("B1", "Resin")]), (2, [("A2", "Capture"), ("B2", "Protein A")])], "DSP")
    markdown = "## 시트: DSP\n| Step | Resin | |\n|---|---|---|\n| Capture | Protein G | Load 3 g/L |"
    locations = [{"start_line": 2, "end_line": 2, "sheet": "DSP", "row": 1, "column": 1, "columns": 3},
                 {"start_line": 4, "end_line": 4, "sheet": "DSP", "row": 2, "column": 1, "columns": 3}]
    spots = verify(SourceText("XLSX", "test", [sheet]), markdown, locations, "docling", "XLSX")["spots"]
    assert sorted((s["kind"], s["result_hit"]) for s in spots) == [("cell_added", "Load 3 g/L"), ("cell_changed", "Protein G")]
    assert all("ProteinG" not in s["message"] and "Load3g/L" not in s["message"] for s in spots)


def test_chart_data_table_values_are_compared_with_the_chart():
    sheet = _sheet([(1, [("A1", "시험번호"), ("B1", "함량")]), (2, [("A2", "RMQ-1"), ("B2", "99.2")]), (3, [("A3", "RMQ-2"), ("B3", "99.6")])], "차트")
    chart = SourceUnit(key="chart:c1", label="차트 c1", kind="chart", chart={
        "title": "함량 추이", "host": "차트", "series": [{"name": "함량", "values": [99.2, 99.6], "categories": ["RMQ-1", "RMQ-2"], "cache": None,
                                                         "cells": ["B2", "B3"], "sheet": "차트", "resolved": True, "points_total": 2}]})
    table = ["## 시트: 차트", "| 시험번호 | 함량 |", "|---|---|", "| RMQ-1 | 99.2 |", "| RMQ-2 | 99.6 |", "", "함량 추이", "", "<!-- image -->", "",
             "Line chart", "", "|  | 함량 |", "|---|---|", "| RMQ-1 | 99.2 |", "| RMQ-2 | 99.6 |"]
    locations = [{"start_line": 2, "end_line": 2, "sheet": "차트", "row": 1}, {"start_line": 4, "end_line": 4, "sheet": "차트", "row": 2},
                 {"start_line": 5, "end_line": 5, "sheet": "차트", "row": 3}, {"start_line": 7, "end_line": 16, "sheet": "차트"}]
    source = SourceText("XLSX", "test", [sheet, chart])
    clean = verify(source, "\n".join(table), locations, "docling", "XLSX")
    assert [s["kind"] for s in clean["spots"]] == [], clean["spots"]
    changed = table[:]
    changed[15] = "| RMQ-2 | 96.6 |"
    changed[6] = "함량 츄이"
    result = verify(source, "\n".join(changed), locations, "docling", "XLSX")
    assert sorted((s["kind"], s["line"]) for s in result["spots"]) == [("added", 7), ("chart_table", 16)]


# ---------------------------------------------------------------- 읽지 않은 그림

def test_pictures_without_ocr_go_to_a_person_but_charts_and_ocr_results_do_not():
    source = SourceText("DOCX", "test", [_unit("body", "본문", ["점검 구역은 B동 3층이다"])])
    pictured = verify(source, "점검 구역은 B동 3층이다\n\n<!-- image -->", [], "docling", "DOCX")
    assert _spots(pictured) == [("image_unread", "medium", 3)]
    chart = verify(source, "점검 구역은 B동 3층이다\n\n<!-- image -->\n\nBar chart\n\n| | 값 |\n|---|---|", [], "docling", "DOCX")
    assert [s["kind"] for s in chart["spots"]] != ["image_unread"]
    read = verify(source, "점검 구역은 B동 3층이다\n\n<!-- image -->\n\n<!-- docops:supplement -->\n## 보충 추출\n\n- [그림 OCR · 본문] 1,240개",
                  [], "docling", "DOCX")
    assert [s["kind"] for s in read["spots"]] == ["image_ocr"]


def test_big_pdf_pictures_without_ocr_are_flagged_per_page():
    page = _unit("p1", "1쪽", ["사진 대지", "Survey ticket PH-888"], page=1)
    page.pictures = 2
    source = SourceText("PDF", "test", [page])
    result = verify(source, "사진 대지\nSurvey ticket PH-888", [{"start_line": 1, "end_line": 2, "page": 1}], "pdf-text", "PDF",
                    {"kind": "pdf", "picture_ocr": {}})
    assert [(s["kind"], s["page"]) for s in result["spots"]] == [("image_unread", 1)]
    assert "큰 그림 2개" in result["spots"][0]["message"]
    read = verify(source, "사진 대지\nSurvey ticket PH-888", [{"start_line": 1, "end_line": 2, "page": 1}], "pdf-text", "PDF",
                  {"kind": "pdf", "picture_ocr": {"1": [{"bbox": [0, 0, 1, 1], "text": ""}]}})
    assert read["spots"] == []


def test_source_and_parser_use_the_same_big_picture_share():
    assert source_module.PICTURE_SHARE == docling_adapter.PICTURE_SHARE


# ---------------------------------------------------------------- 메일

def test_text_only_in_the_html_alternative_of_a_mail_is_reported():
    """텍스트 본문을 낸 결과에 같은 메일 HTML 본문에만 있는 줄이 없으면 사람이 HTML을 본다(파서의 HTML 읽기가 놓친 줄)."""
    body = _unit("body", "본문", ["점검 결과를 공유합니다.", "압력 17 bar"])
    alternative = _unit("alternative", "표시하지 않은 HTML 본문", [_row("EQ-PUMP-P2", "조사 중 3건", ref="HTML 본문 1.2 표 1 · 1행")], kind="alternative")
    result = verify(SourceText("EML", "test", [body, alternative]), "점검 결과를 공유합니다.\n압력 17 bar", [], "python-eml", "EML")
    assert _spots(result) == [("alternative_only", "high", None)] and "EQ-PUMP-P2" in result["spots"][0]["message"]


def test_mail_headers_are_read_as_label_value_rows(tmp_path):
    from email.message import EmailMessage
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "qc@example.com", "qa@example.com", "점검 결과"
    message.set_content("점검 결과를 공유합니다.")
    path = tmp_path / "점검.eml"
    path.write_bytes(bytes(message))
    source = read_source(path, "EML", None)
    headers = next(unit for unit in source.units if unit.key == "headers")
    assert ["보낸 사람", "qc@example.com"] in [line.columns for line in headers.lines]


def test_partial_picture_ocr_does_not_clear_other_pdf_pages():
    pages = [_unit(f"p{i}", f"{i}쪽", [f"설비 {i}"], page=i) for i in range(1, 4)]
    for page in pages:
        page.pictures = 1
    source = SourceText("PDF", "test", pages)
    text = "설비 1\n[그림 속 글자]\n10 bar\n설비 2\n설비 3\n[그림 속 글자]\n20 bar"
    locations = [{"start_line": start, "end_line": end, "page": page} for page, start, end in [(1, 1, 3), (2, 4, 4), (3, 5, 7)]]
    evidence = {"kind": "pdf", "picture_ocr": {"1": [{"text": "10 bar"}], "3": [{"text": "20 bar"}]}}
    result = verify(source, text, locations, "pdf-text", "PDF", evidence)
    assert [(s["kind"], s["page"]) for s in result["spots"] if s["kind"].startswith("image_")] == [
        ("image_ocr", 1), ("image_unread", 2), ("image_ocr", 3)]


def test_picture_address_outside_an_excel_table_is_not_an_added_number():
    unit = SourceUnit(key="sheet:점검", label="시트 점검", sheet="점검", lines=[
        SourceLine(text="A1 점검표", ref="1행", row=1, cells=[{"cell": "A1", "value": "점검표"}])])
    source = SourceText("XLSX", "test", [unit])
    locations = [{"sheet": "점검", "row": row, "column": col, "columns": 1, "start_line": n, "end_line": n}
                 for row, col, n in [(1, 1, 1), (6, 2, 4)]]

    def check(mark):
        return verify(source, "| 점검표 |\n<!-- image -->\n\n" + mark, locations, "docling", "XLSX")

    assert _spots(check("[그림 B6]")) == [("image_unread", "medium", 2)]
    for added in ("[그림 C6]", "[그림 B6] 99 bar", "[그림 B6] 부적합"):
        assert ("added", "high", 4) in _spots(check(added))


def test_pdf_picture_ocr_proof_only_covers_as_many_as_were_read():
    page = _unit("p1", "1쪽", ["압력"], page=1)
    page.pictures = 2
    source = SourceText("PDF", "test", [page])
    evidence = {"kind": "pdf", "picture_ocr": {"1": [{"text": "10 bar", "bbox": [0, 0, 12, 34]}]}}
    result = verify(source, "압력\n[그림 속 글자]\n10 bar", [{"start_line": 1, "end_line": 3, "page": 1}], "pdf-text", "PDF", evidence)
    unread = [spot for spot in result["spots"] if spot["kind"] == "image_unread"]
    assert len(unread) == 1 and "2개 중 1개" in unread[0]["message"]


@pytest.mark.parametrize("fmt", ["DOCX", "PPTX", "HTML"])
def test_cell_boundary_changes_with_identical_joined_text_are_not_silent(fmt):
    source = SourceText(fmt, "test", [_unit("body", "본문", [
        _row("시험 B", "12", "23"), _row("시험 A", "1", "23", ref="표 1 · 2행"),
        _row("판정", "부", "적합", ref="표 1 · 3행")])])
    clean = "| 시험 B | 12 | 23 |\n| 시험 A | 1 | 23 |\n| 판정 | 부 | 적합 |"
    assert not verify(source, clean, [], "docling", fmt)["spots"]
    shifted = "| 시험 B | 12 | 23 |\n| 시험 A | 12 | 3 |\n| 판정 | 부적합 | |"
    spots = verify(source, shifted, [], "docling", fmt)["spots"]
    assert [(s["line"], s["severity"], s["kind"]) for s in spots] == [(2, "high", "changed"), (3, "high", "changed")]
    assert spots[0]["source_hit"] == "1" and spots[0]["result_hit"] == "12"


def test_column_spans_and_markdown_literals_are_not_cell_edits():
    source = SourceText("HTML", "test", [_unit("body", "본문", [
        _row("구분", "수치"), _row("배관 A | B", "25")])])
    assert not verify(source, "| 구분 | | 수치 |\n| 배관 A \\| B | 25 |", [], "docling", "HTML")["spots"]
