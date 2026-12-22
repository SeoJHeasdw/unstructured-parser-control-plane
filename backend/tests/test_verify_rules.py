"""verify_rules로 옮긴 자동 대조 규칙: 모듈 머리에 적은 증거만 받아 확정 전 후보(ID·S번호 없음)를 낸다. 합성 원본 단위·결과만 쓴다."""
import os
from pathlib import Path
import subprocess
import sys
import textwrap

from app.source_text import SourceLine, SourceText, SourceUnit
from app.verify_rules import pictures
from app.verify_rules.cells import CellRule
from app.verify_rules.csv_grid import check_csv_grid
from app.verify_rules.hidden_layer import check_hidden_layer
from app.verify_rules.mail_alternative import check_alternative
from app.verify_rules.normalize import compact
from app.verify_rules.result import Coverage, ResultIndex, ResultView
from app.verify_rules.result_only import check_result_only
from app.verify_rules.text import TextRule


def _view(markdown: str, units: list[SourceUnit], locations: list[dict], fmt: str = "PDF") -> ResultView:
    return ResultView(SourceText(format=fmt, method="합성", units=units), markdown, locations, fmt)


def test_the_mail_alternative_rule_reports_html_only_lines_missing_from_the_result():
    unit = SourceUnit(key="alternative", label="HTML 본문", kind="alternative", lines=[
        SourceLine(text="LOT A031 부적합", ref="HTML 본문 1줄"), SourceLine(text="담당 확인", ref="HTML 본문 2줄")])
    checked = check_alternative(unit, compact("메일 본문 담당 확인"))
    assert [(f["kind"], f["severity"], f["ref"], f["source_hit"]) for f in checked.findings] == [
        ("alternative_only", "high", "HTML 본문 1줄", "LOT A031 부적합")]
    assert "id" not in checked.findings[0] and "key" not in checked.findings[0]
    assert checked.stats["matched_chars"] == len(compact("담당 확인")) and checked.stats["spots"] == 1
    assert check_alternative(unit, compact("LOT A031 부적합 담당 확인")).findings == []


def test_the_picture_rules_read_result_lines_and_picture_counts():
    page = SourceUnit(key="p1", label="1쪽", page=1, pictures=1, lines=[SourceLine(text="압력 17 bar", ref="1쪽 1줄")])
    drawn = SourceUnit(key="p2", label="2쪽", page=2, pictures=2, lines=[SourceLine(text="온도 5 C", ref="2쪽 1줄")])
    located = [{"page": 1, "start_line": 1, "end_line": 6}, {"page": 2, "start_line": 7, "end_line": 7}]
    view = _view("압력 17 bar\n<!-- image -->\nBar chart\n\n<!-- image -->\n끝\n온도 5 C", [page, drawn], located)
    found, notes = pictures.unread(view, {"kind": "pdf"})
    # 차트 그림(뒤에 차트 종류 이름)은 빼고, 그림 자리 없이 큰 그림만 센 쪽은 그 쪽 첫 결과 줄에
    assert [(f["kind"], f["line"], f["unit"]) for f in found] == [("image_unread", 5, "p1"), ("image_unread", 7, "p2")] and notes == []
    assert "2쪽의 큰 그림 2개" in found[1]["message"] and "id" not in found[0]
    assert pictures.unread(view, {"kind": "pdf", "picture_ocr": {"2": []}})[0][1:] == []   # 그 쪽 그림을 OCR로 읽었으면 쪽 단위는 없음
    ocr = _view("압력 17 bar\n[그림 속 글자]\nTEMP 5 C", [page], [{"page": 1, "start_line": 1, "end_line": 3}])
    assert pictures.unread(ocr, {"kind": "pdf"}) == ([], [])
    assert [(f["kind"], f["line"], f["unit"]) for f in pictures.ocr_lines(ocr)] == [("image_ocr", 2, "p1")]


def test_the_result_only_rule_reads_the_coverage_left_by_the_text_rule():
    unit = SourceUnit(key="body", label="본문", lines=[SourceLine(text="판정 적합", ref="문단 1"), SourceLine(text="개요", ref="문단 2")])
    view = _view("판정 부적합\n1. 개요\n압력 17 bar\n온도 5 C", [unit], [], fmt="DOCX")
    coverage = Coverage(view)
    coverage.checked.update({1, 2, 3, 4})
    index = ResultIndex([1, 2, 3, 4], view.plain)
    for text in ("판정", "적합", "개요"):   # 본문 글 규칙이 원본 글로 설명한 결과 글자
        coverage.claim(index, compact(text), -1)
    found = check_result_only(view, coverage, "DOCX", [{"kind": "extra_number", "line": 3}])
    # 원본 '적합'에 덧붙은 '부'(판정어라 높음), 목록 번호는 설명된 글, 다른 발견이 있는 줄은 보지 않음
    assert [(f["kind"], f["line"], f["severity"], f["result_hit"]) for f in found] == [("added", 1, "high", "부적합"), ("added", 4, "high", "온도 5 C")]
    assert "(원본 글에 덧붙음)" in found[0]["message"] and "id" not in found[0]
    assert check_result_only(view, coverage, "XLSX", []) == []   # 칸 대조 형식은 칸 규칙이 본다


def test_the_hidden_layer_rule_pairs_each_hidden_block_with_the_same_picture_ocr():
    page = SourceUnit(key="p1", label="1쪽", page=1, regions=[
        {"text": "PRESSURE 71 bar", "chars": 15, "bbox": (0, 0, 100, 50)},
        {"text": "TEMP 5 C", "chars": 8, "bbox": (0, 100, 100, 150)},
        {"text": "LOT 7", "chars": 5, "bbox": (0, 200, 100, 250)}])
    view = _view("PRESSURE 71 bar\nTEMP 5 C\nLOT 7", [page], [{"page": 1, "start_line": 1, "end_line": 3}])
    evidence = {"kind": "pdf", "picture_ocr": {"1": [{"bbox": (0, 0, 100, 50), "text": "PRESSURE 17 bar"},
                                                     {"bbox": (0, 100, 100, 150), "text": "TEMP 5 C"}]}}
    checked = check_hidden_layer(page, view, [1, 2, 3], evidence)
    # 값이 다른 그림, 같은 그림(발견 없음), OCR 짝이 없는 그림
    assert [(f["kind"], f["line"], f["source_hit"], f["result_hit"], f["source_layer"]) for f in checked.findings] == [
        ("hidden_conflict", 1, "71", "17", "pdf_hidden_layer"), ("hidden_layer", 3, "7", "7", "pdf_hidden_layer")]
    assert checked.agreed == 1 and checked.conflicts == 1 and checked.findings[0]["bbox"] == (0, 0, 100, 50)
    assert check_hidden_layer(SourceUnit(key="p2", label="2쪽", page=2), view, [1], evidence) is None


def test_the_csv_grid_rule_compares_records_and_result_cells_by_address():
    unit = SourceUnit(key="table", label="표")
    source = SourceText(format="CSV", method="합성", units=[unit], records=[["LOT", "판정", "압력"], ["A1", "적합", "17"], ["A2", "부적합", "21"]])
    markdown = "| LOT | 판정 | 압력 |\n| --- | --- | --- |\n| A1 | 부적합 | 17 |\n| A2 | 부적합 | 21 |"
    evidence = {"kind": "csv", "delimiter": ",", "delimiter_certain": True, "encoding": "utf-8", "encoding_certain": True}
    checked = check_csv_grid(unit, _view(markdown, [unit], [], fmt="CSV"), source, markdown, evidence)
    assert [(f["kind"], f["cell"], f["line"], f["source_hit"], f["result_hit"]) for f in checked.findings] == [
        ("cell_changed", "2행 2열", 3, "적합", "부적합")]
    assert checked.stats["spots"] == 1 and checked.reasons == [] and checked.contract   # 구분자·인코딩이 확실하고 끝까지 대조
    assert [c["id"] for c in checked.checks] == ["csv_grid"] and "id" not in checked.findings[0]
    unsure = check_csv_grid(unit, _view(markdown, [unit], [], fmt="CSV"), source, markdown, {})
    assert [r["code"] for r in unsure.reasons] == ["no_evidence"] and not unsure.contract
    plain = check_csv_grid(unit, _view("LOT,판정", [unit], [], fmt="CSV"), source, "LOT,판정", evidence)
    assert plain.stats is None and [r["code"] for r in plain.reasons] == ["grid_unavailable"]   # Verifier가 값 기준 칸 대조로 바꾼다


def _row(row: int, *cells: tuple[str, str]) -> SourceLine:
    return SourceLine(text=" · ".join(f"{cell} {value}" for cell, value in cells), ref=f"{row}행", row=row,
                      cells=[{"cell": cell, "value": value, "alts": []} for cell, value in cells])


def test_the_cell_rule_compares_sheet_cells_by_address_and_drops_a_hidden_sheet_missing_from_the_result():
    sheet = SourceUnit(key="sheet:점검", label="시트 '점검'", sheet="점검", lines=[_row(1, ("A1", "LOT"), ("B1", "판정")), _row(2, ("A2", "A031"), ("B2", "적합"))])
    hidden = SourceUnit(key="sheet:초안", label="시트 '초안'", sheet="초안", kind="hidden", lines=[_row(1, ("A1", "초안 값 99.1"))])
    markdown = "## 시트: 점검\n\n| LOT | 판정 | |\n|---|---|---|\n| A031 | 부적합 | 17 |"
    located = [{"sheet": "점검", "row": 1, "start_line": 3, "end_line": 3, "column": 1, "columns": 3},
               {"sheet": "점검", "row": 2, "start_line": 5, "end_line": 5, "column": 1, "columns": 3}]
    view = _view(markdown, [sheet, hidden], located, fmt="XLSX")
    rule = CellRule(view, view.source, "XLSX")
    checked = rule.check(sheet, ResultIndex(view.regions["sheet:점검"], view.plain), True)
    # 원본에서 빈 C2에 생긴 값(숫자라 높음)과 뒤집힌 판정(적합 → 부적합, 높음). 콘솔이 넣은 시트 제목 줄은 결과에만 있는 줄로 세지 않는다
    assert [(f["kind"], f["cell"], f["line"], f["severity"]) for f in checked.findings] == [
        ("cell_added", "C2", 5, "high"), ("cell_changed", "B2", 5, "high")]
    assert not checked.hidden and checked.stats["spots"] == 2 and "id" not in checked.findings[0]
    dropped = rule.check(hidden, ResultIndex(list(view.plain), view.plain), False)
    assert dropped.hidden and dropped.findings == [] and dropped.stats["state"] == "hidden"   # 파서가 숨긴 시트를 넣지 않음


def test_the_text_rule_flags_changed_and_missing_lines_and_leaves_its_coverage_for_the_result_only_rule():
    body = SourceUnit(key="body", label="본문", lines=[SourceLine(text="압력 17 bar 적합", ref="문단 1"), SourceLine(text="담당 확인 완료", ref="문단 2"),
                                                     SourceLine(text="비고 없음", ref="문단 3")])
    draft = SourceUnit(key="notes", label="숨긴 슬라이드 메모", kind="hidden", lines=[SourceLine(text="초안 수치 99.5 확인 필요", ref="메모 1")])
    view = _view("압력 71 bar 적합\n비고 없음\n덧붙은 문장", [body, draft], [], fmt="DOCX")
    whole = ResultIndex(list(view.plain), view.plain)
    coverage = Coverage(view)
    rule = TextRule(view, coverage, view.source, "DOCX", "docling", {}, whole)
    checked = rule.check(body, whole, False, rule.furniture())
    assert [(f["kind"], f["line"], f["severity"], f["source_hit"], f["result_hit"]) for f in checked.findings] == [
        ("changed", 1, "high", "17", "71"), ("missing", 1, "high", "담당 확인 완료", "")]   # 판정어('완료')가 빠지면 높음
    assert "id" not in checked.findings[0] and not checked.hidden and checked.hidden_layer is None
    assert coverage.checked == {1, 2, 3} and coverage.changed == {1}
    assert [f["line"] for f in check_result_only(view, coverage, "DOCX", checked.findings)] == [3]   # '덧붙은 문장'은 역방향 규칙이 짚는다
    hidden = rule.check(draft, whole, False, set())
    assert hidden.hidden and hidden.findings == [] and hidden.stats["state"] == "hidden"   # 파서가 숨긴 단위를 넣지 않음


def test_a_result_line_shared_by_pages_belongs_to_the_earliest_page_in_every_process():
    """여러 쪽이 같은 결과 줄을 가리키면(쪽을 넘는 표) 그 줄은 앞 쪽 단위다. 집합 순서는 문자열 해시를 따라 프로세스마다 달라,
    정하지 않으면 다시 대조한 서버에서 그 줄의 의심점 단위와 finding ID가 바뀌어 사람 판정이 떨어진다."""
    code = textwrap.dedent("""
        from app.source_text import SourceLine, SourceText, SourceUnit
        from app.verify_rules.result import ResultView
        units = [SourceUnit(key=f"p{n}", label=f"{n}쪽", page=n, lines=[SourceLine(text="x", ref="1줄")]) for n in (1, 2, 3)]
        located = [{"page": n, "start_line": 1, "end_line": 3} for n in (3, 1, 2)]
        view = ResultView(SourceText(format="PDF", method="합성", units=units), "a\\nb\\nc", located, "PDF")
        print(view.owner(1), view.unit_of_line(2).key, list(view.regions))
    """)
    backend = Path(__file__).resolve().parents[1]
    seen = {subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONHASHSEED": str(seed)}, cwd=backend,
                           capture_output=True, text=True, check=True).stdout.strip() for seed in range(8)}
    assert seen == {"p1 p1 ['p1', 'p2', 'p3']"}
