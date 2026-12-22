"""finding ID와 사람 판정의 연결. 규칙을 옮기거나 고쳐 규칙 키가 바뀌어 다시 대조해도, 같은 사실은 같은 finding ID를 받아
사람이 남긴 판정(맞음·틀림·보류)이 그 사실에 그대로 붙고 미해결 수·판정 상태가 같다. 이전 규칙의 원장과 근거도 남는다.
의심점 후보의 문서 순서·ID·우선순위·S번호는 qc.finalize 한 단계에서 정한다. 합성 PDF·임시 저장소만 쓴다."""
import sqlite3
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import qc
from app.adapters.registry import ParserRegistry
from app.config import Settings
from app.verify_rules import finding
from app.verify_rules.chart import check_chart
from main import create_app
from tests.pdf_fixtures import text_pdf
from tests.raw_upload import raw

pytest.importorskip("pypdfium2")


def _wait(client, doc_id: str) -> None:
    for _ in range(200):
        if client.get(f"/api/live/documents/{doc_id}").json()["status"] != "processing":
            return
        time.sleep(0.05)


def test_verdicts_on_repeated_text_stay_with_their_facts_after_the_rules_change(tmp_path, monkeypatch):
    monkeypatch.setattr(ParserRegistry, "pdf_models_ready", lambda self: False)
    runtime = tmp_path / "runtime"
    with TestClient(create_app(Settings(runtime_dir=runtime, qc_reverify=False))) as client:
        doc_id = client.post("/api/live/documents", **raw("압력.pdf", text_pdf(["PRESSURE 17 bar", "TEMP 5 C", "PRESSURE 17 bar", "PRESSURE 17 bar"]))).json()["id"]
        client.post(f"/api/live/documents/{doc_id}/process")
        _wait(client, doc_id)
        run_id = client.get(f"/api/live/documents/{doc_id}/runs").json()["runs"][0]["run_id"]
    result = runtime / "results" / f"{doc_id}-{run_id}.md"
    result.write_text(result.read_text(encoding="utf-8").replace("17", "71"), encoding="utf-8")   # 같은 글 세 줄이 똑같이 틀린 결과
    with sqlite3.connect(runtime / "documents.sqlite3") as conn:
        conn.execute("DELETE FROM qc_findings")
        conn.execute("DELETE FROM qc_runs")

    with TestClient(create_app(Settings(runtime_dir=runtime, qc_reverify=False))) as client:
        before = client.get(f"/api/live/documents/{doc_id}/verify").json()
        spots = before["spots"]
        assert [(spot["kind"], spot["line"]) for spot in spots] == [("changed", 1), ("changed", 3), ("changed", 4)]   # 저마다 제 결과 줄을 가리킨다
        for spot, status in zip(spots, ("correct", "wrong", "unclear")):
            client.post("/api/live/reviews", json={"document_id": doc_id, "finding_id": spot["id"], "status": status, "origin": "console"})
        before = client.get(f"/api/live/documents/{doc_id}/verify").json()
    old_key = before["rule_version"]

    monkeypatch.setattr(qc, "_rule_key", "verify-test+rules-moved")
    with TestClient(create_app(Settings(runtime_dir=runtime, qc_reverify=False))) as client:
        after = client.get(f"/api/live/documents/{doc_id}/verify").json()
        assert after["rule_version"] == "verify-test+rules-moved" != old_key
        facts = lambda report: [(spot["key"], spot["id"], spot["ref"], spot["source_hit"], spot["result_hit"]) for spot in report["spots"]]   # noqa: E731
        assert facts(after) == facts(before)
        assert after["verdicts"] == before["verdicts"] and sorted(after["verdicts"].values()) == ["correct", "unclear", "wrong"]
        assert (after["gate"]["state"], after["gate"]["unresolved"]) == (before["gate"]["state"], before["gate"]["unresolved"])
        assert after["rule_history"][0]["rule_version"] == old_key   # 이전 규칙의 원장이 남는다
        kept, _ = client.app.state.documents.repo.qc_findings(doc_id, run_id, old_key, order="document", limit=10)
        assert [spot["id"] for spot in kept] == [spot["id"] for spot in before["spots"]]


def _candidate(line: int, severity: str = "high", unit: str = "p1") -> dict:
    return finding(SimpleNamespace(key=unit, label="1쪽", page=1, sheet=None), severity, "changed", "다름", ref="1쪽",
                   line=line, source="PRESSURE 17 bar", source_hit="17", result="PRESSURE 71 bar", result_hit="71")


def test_finalize_numbers_the_same_fact_by_document_order_not_by_rule_order():
    """근거가 같은 두 후보(같은 종류·단위·참조·글자)는 등장 순번으로 구별한다. 순번은 문서 순서라 규칙이 낸 순서와 관계없다."""
    first, second = _candidate(2), _candidate(5)
    a, _ = qc.finalize([first, second], {"p1": 0}, 100)
    ids_by_line = {spot["line"]: spot["id"] for spot in a}
    first, second = _candidate(2), _candidate(5)
    b, _ = qc.finalize([second, first], {"p1": 0}, 100)
    assert {spot["line"]: spot["id"] for spot in b} == ids_by_line and len(set(ids_by_line.values())) == 2
    assert [spot["key"] for spot in b] == ["S1", "S2"] and [spot["line"] for spot in b] == [2, 5]


def test_finalize_keeps_the_highest_priority_details_within_the_limit():
    spots, dropped = qc.finalize([_candidate(1, "low"), _candidate(2, "high"), _candidate(3, "medium")], {"p1": 0}, 2)
    assert dropped == 1 and [(spot["key"], spot["line"], spot["severity"]) for spot in spots] == [("S1", 2, "high"), ("S2", 3, "medium")]
    assert sorted(spot["rank"] for spot in spots) == [0, 1]


def test_the_chart_rule_reads_only_chart_evidence_and_returns_candidates():
    unit = SimpleNamespace(key="chart1", label="차트 '압력 추이'", page=None, sheet="Meter", note="", chart={
        "title": "압력 추이", "series": [{"name": "압력", "sheet": "Meter", "formula": "'Meter'!$B$2:$B$3", "resolved": True,
                                         "cells": ["B2", "B3"], "values": [17, 21], "cache": {"0": "17", "1": "99"}, "cache_count": 2,
                                         "points_total": 2}]})
    checked = check_chart(unit)
    assert [(spot["kind"], spot["severity"], spot["cell"], spot["sheet"], spot["source_layer"]) for spot in checked.findings] == [
        ("chart_conflict", "high", "B3", "Meter", "xlsx_chart_cache")]
    assert "id" not in checked.findings[0] and "key" not in checked.findings[0]   # ID·S번호는 확정 단계에서
    assert checked.tally == {"conflict": 1} and checked.stats["state"] == "conflict" and checked.stats["spots"] == 1
