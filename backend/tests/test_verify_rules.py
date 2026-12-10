"""verify_rules로 옮긴 자동 대조 규칙: 모듈 머리에 적은 증거만 받아 확정 전 후보(ID·S번호 없음)를 낸다. 합성 원본 단위·결과만 쓴다."""
from app.source_text import SourceLine, SourceText, SourceUnit
from app.verify_rules import pictures
from app.verify_rules.mail_alternative import check_alternative
from app.verify_rules.normalize import compact
from app.verify_rules.result import ResultView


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
