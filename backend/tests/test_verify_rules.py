"""verify_rules로 옮긴 자동 대조 규칙: 모듈 머리에 적은 증거만 받아 확정 전 후보(ID·S번호 없음)를 낸다. 합성 원본 단위·결과만 쓴다."""
from app.source_text import SourceLine, SourceUnit
from app.verify_rules.mail_alternative import check_alternative
from app.verify_rules.normalize import compact


def test_the_mail_alternative_rule_reports_html_only_lines_missing_from_the_result():
    unit = SourceUnit(key="alternative", label="HTML 본문", kind="alternative", lines=[
        SourceLine(text="LOT A031 부적합", ref="HTML 본문 1줄"), SourceLine(text="담당 확인", ref="HTML 본문 2줄")])
    checked = check_alternative(unit, compact("메일 본문 담당 확인"))
    assert [(f["kind"], f["severity"], f["ref"], f["source_hit"]) for f in checked.findings] == [
        ("alternative_only", "high", "HTML 본문 1줄", "LOT A031 부적합")]
    assert "id" not in checked.findings[0] and "key" not in checked.findings[0]
    assert checked.stats["matched_chars"] == len(compact("담당 확인")) and checked.stats["spots"] == 1
    assert check_alternative(unit, compact("LOT A031 부적합 담당 확인")).findings == []
