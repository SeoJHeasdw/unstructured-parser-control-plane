"""정답셋 평가기(scripts/qc-eval/gold.py)의 글 맞추기와 정답 형식. 합성 입력만 쓴다."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def gold():
    spec = importlib.util.spec_from_file_location("qc_gold", ROOT / "scripts" / "qc-eval" / "gold.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _find(gold, needle, haystack):
    text, gaps = gold.norm(haystack)
    return gold.find_word(gold.norm(needle)[0], text, gaps)


def test_words_match_on_boundaries_only(gold):
    assert _find(gold, "적합", "판정 부적합") < 0          # '부적합' 안의 '적합'은 다른 낱말
    assert _find(gold, "0.5", "≤ 0.51 EU/mg") < 0          # 숫자 중간
    assert _find(gold, "EQ-FRZ-D", "설비는 EQ-FRZ-D이며") >= 0  # 한국어 조사는 붙어도 된다
    assert _find(gold, "-10.8 °C", "최고 기록은 -10.8 °C다") >= 0
    assert _find(gold, "1,250 개/mL", "입자 1250 개/mL 이하") >= 0  # 천 단위 쉼표는 같은 숫자
    assert _find(gold, "적합", "판정: 적합") >= 0


def test_fact_files_are_validated(gold, tmp_path):
    good = {"id": "T-1", "file": "samples/x.docx", "check": "has", "text": "0.47 bar"}
    path = tmp_path / "facts.jsonl"
    path.write_text(json.dumps(good, ensure_ascii=False) + "\n// 주석 줄\n", encoding="utf-8")
    assert gold.read_jsonl(path)[0]["set"] == tmp_path.name
    for broken, message in (({**good, "check": "maybe"}, "check"), ({**good, "text": ""}, "text"),
                            ({**good, "check": "row", "texts": []}, "texts"), ({**good, "check": "cell"}, "sheet"),
                            ({**good, "severity": "urgent"}, "severity")):
        assert message in gold.invalid(broken)


def test_repository_fact_sets_load_without_duplicates(gold):
    facts = gold.load_facts(list(gold.DEFAULT_SOURCES))
    assert len(facts) > 3000 and len({fact["id"] for fact in facts}) == len(facts)
    edge = [fact for fact in facts if fact.get("set") == "edge-cases"]
    assert edge and all((ROOT / fact["file"]).is_file() for fact in edge)
    pictured = [fact for fact in facts if fact.get("kind") == "image_text"]
    assert pictured and all(fact.get("human") for fact in pictured)  # 그림 속 글자는 사람(또는 OCR) 확인 대상
