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
    edge = [fact for fact in facts if fact.get("set") in ("edge-cases", "B1")]
    assert {fact["set"] for fact in edge} == {"edge-cases", "B1"} and all((ROOT / fact["file"]).is_file() for fact in edge)
    pictured = [fact for fact in facts if fact.get("kind") == "image_text"]
    assert pictured and all(fact.get("human") for fact in pictured)  # 그림 속 글자는 사람(또는 OCR) 확인 대상


def _result(gold, markdown, fmt="HTML", locations=()):
    from app.source_text import SourceLine, SourceText, SourceUnit
    source = SourceText(fmt, "test", [SourceUnit(key="p1" if locations else "body", label="본문", page=1 if locations else None,
                                                 lines=[SourceLine(text="본문", ref="1줄")])])
    return gold.Result({"markdown": markdown, "source": source, "locations": list(locations), "parser": "docling", "format": fmt,
                        "evidence": {}})


def test_rows_need_whole_cells_and_needles_are_cleaned_like_result_lines(gold):
    result = _result(gold, "# 교대 인계\n\n| 공장 | 보관 허용 범위 - 설비 | 표시값 |\n|---|---|---|\n| 제1공장 | EQ-COOL-02 | 2–8 °C |")
    assert result.check({"check": "count", "text": "# 교대 인계", "n": 1})[0]      # 줄 앞 '# '는 결과에서 제목 표시로 빠진다
    assert not result.check({"check": "row", "texts": ["공장", "보관 허용 범위"]})[0]  # 칸의 일부는 그 칸이 아니다
    assert result.check({"check": "row", "texts": ["제1공장", "2–8 °C"]})[0]


def test_a_page_missing_from_a_located_result_is_an_empty_scope(gold):
    result = _result(gold, "1쪽 글 0.08 bar", fmt="PDF", locations=[{"start_line": 1, "end_line": 1, "page": 1}])
    assert result.check({"check": "has", "text": "0.08 bar", "page": 1})[0]
    assert not result.check({"check": "has", "text": "0.08 bar", "page": 2})[0]  # 문서 전체에서 찾아 맞다고 하지 않는다


def test_micro_sign_and_greek_mu_match_but_milli_does_not(gold):
    assert _find(gold, "1,250 µS/cm", "1250 μS/cm") >= 0
    assert _find(gold, "1,250 µS/cm", "1250 mS/cm") < 0
