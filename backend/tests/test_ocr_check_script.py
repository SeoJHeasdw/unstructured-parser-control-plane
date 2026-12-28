"""OCR 확인 스크립트의 채점: 두 모델을 견줄 때 쓰는 수라 결과의 모양이 바뀌면 여기서 걸려야 한다."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("ocr_check_script", ROOT / "scripts" / "ocr-check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ITEM = {"expect": ["12.5 mg/mL", "QA 통보"], "links": [["일탈 발견", "QA 통보 (24시간 이내)"], ["적합?", "출하 승인"]], "numbers": ["12.5", "24"]}


def test_links_are_found_in_both_result_forms(script):
    from app.adapters.ocr import description_block
    from app.fidelity.report import assess
    links = "도식 연결: 일탈 발견 → QA 통보 (24시간 이내)\n적합? →(예) 출하 승인"
    quoted = description_block(links)
    office = assess({"items": [{"kind": "image_description", "text": links, "location": "슬라이드 7 그림"}]}, "본문")[0]
    for text in (quoted, office):
        got = script.score(ITEM, text + "\nQA 통보 12.5 mg/mL")
        assert (got["missed"], got["links_missed"], got["links_extra"], got["invented"]) == ([], [], [], []), text


def test_wrong_links_and_invented_numbers_are_counted(script):
    got = script.score(ITEM, "> [그림 설명 · 모델 생성] 도식 연결: 출하 승인 → 적합?\n\n12.6 mg/mL")
    assert got["missed"] == ["12.5 mg/mL", "QA 통보"] and got["links_missed"] == ["일탈발견 → qa통보(24시간이내)", "적합? → 출하승인"]
    assert got["links_extra"] == ["출하승인 → 적합?"] and got["invented"] == ["12.6"]


def test_the_suggested_level_stops_where_more_requests_stop_helping(script):
    rows = [{"level": level, "per_minute": speed, "failed": failed} for level, speed, failed in ((1, 10, 0), (2, 19, 0), (4, 36, 0), (8, 37, 0), (16, 60, 3))]
    assert script.best_level(rows)["level"] == 4 and script.best_level([{**rows[0], "failed": 1}]) is None


def test_every_expected_word_and_number_belongs_to_a_sample(script):
    folder = ROOT / "samples" / "ocr-check"
    for item in json.loads((folder / "answers.json").read_text(encoding="utf-8")):
        assert (folder / item["file"]).is_file()
        assert set(script.NUMBER.findall(" ".join(item["expect"]))) <= set(item["numbers"]), item["file"]


def test_a_value_the_model_respells_is_counted_apart_from_a_missing_one(script):
    """오타를 고치거나 ℃를 C로, mPa를 MPa로 바꿔 적은 답은 맞은 것도 빠진 것도 아니다."""
    item = {"expect": [], "exact": ["설문폼 V1.2", "-70 ℃", "5 mPa·s", "10⁻³", "SOP_QC-017", "1,234.50"]}
    same = script.score(item, "| 문서 | 설문폼 V1.2 |\n| 온도 | -70 °C |\n| 점도 | 5 mPa·s |\n| 균수 | 10⁻³ |\n| 번호 | SOP\\_QC-017 |\n| 함량 | 1,234.50 |")
    assert same["respelled"] == [] and same["missed"] == [] and same["expect"] == 6
    got = script.score(item, "| 문서 | 설문품 V1.2 |\n| 온도 | 70 C |\n| 점도 | 5 MPa·s |\n| 균수 | 10-3 |\n| 번호 | SOP-QC-017 |")
    assert [text.split(" → ")[1] for text in got["respelled"]] == ["설문품 V1.2", "70 C", "5 MPa·s", "10-3", "SOP-QC-017"] and got["missed"] == ["1,234.50"]


def test_an_added_ocr_model_is_compared_with_the_vision_model_alone(script):
    from app.ocr_model import OcrConnection
    main, reader = OcrConnection("v", "http://v", "", "vlm", kind="general"), OcrConnection("r", "http://r", "", "doc", key="doc_ocr")
    assert script.combinations(main, reader, []) == [(main, None), (main, reader)]
    assert script.combinations(main, main, []) == [(main, None)] and script.combinations(reader, reader, []) == [(reader, None)]
    assert [(each.model_id, extra) for each, extra in script.combinations(main, reader, ["a", "b"])] == [("a", None), ("b", None)]


def test_the_notice_on_every_general_model_result_does_not_bury_the_findings(script, monkeypatch, capsys):
    from app.adapters.ocr import GENERAL_WARNING
    monkeypatch.setattr(script, "read", lambda service, path: ("QA 통보 12.6 mg/mL", [str(GENERAL_WARNING), "답이 끊긴 쪽: 1"], "완료", 1.0, {}))
    script.report(None, {**ITEM, "path": Path("표본.png"), "route": "그림"}, False)
    shown = capsys.readouterr().out
    assert "범용 비전 모델" not in shown and "답이 끊긴 쪽" in shown and "원본에 없는 숫자: 12.6" in shown


def test_the_last_line_says_what_was_wrong(script):
    row = {"failed": 0, "invented": 0, "respelled": 0, "expect": 10, "hit": 10}
    assert "모두 맞게" in script.verdict(row)
    assert "원본에 없는 숫자 2개" in script.verdict({**row, "invented": 2}) and "빠지거나 틀린 글자 3개" in script.verdict({**row, "hit": 7})
