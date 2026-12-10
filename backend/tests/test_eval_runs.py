"""평가 실행 ID와 접수(E8). 조회·취소·질문 상세는 실행 ID로 받아 다른 평가를 읽거나 취소하지 않는다.
교체된 평가의 상세는 410으로 알리고 다른 평가의 질문을 대신 주지 않는다. 두 요청이 겹치면 하나만 계획(청킹·외부 호출)을 만든다."""
import threading

import pytest

from app import retrieval_jobs
from app.routers import retrieval
from tests.test_embedding import (DOC_A, DOC_B, FakeEmbeddings, add_document, clean_env, client, configured, gateway,  # noqa: F401
                                  wait_until)

FIXED = {"id": "fx", "kind": "fixed", "params": {"unit": "chars", "size": 60, "overlap": 0}}


def _body(doc: str, model: str = "fake-small", **extra) -> dict:
    return {"doc_ids": [doc], "presets": [FIXED], "candidates": [{"id": "s", "connection": "embed", "model": model, **extra}], "top_k": 10}


def _finish(client, run_id: str) -> dict:
    return wait_until(lambda: (run := client.get(f"/api/retrieval/runs/{run_id}").json()["run"]) and run["status"] != "running" and run)


def _start(client, body: dict) -> str:
    response = client.post("/api/retrieval/runs", json=body)
    assert response.status_code == 202, response.text
    return response.json()["id"]


def test_e8_a_detail_asked_for_run_a_never_answers_with_run_b(client, configured):
    doc = add_document(client, "냉장.txt", DOC_A)
    client.put("/api/retrieval/questions", json={"questions": [{"question": "질문 A: 냉장 온도", "doc_id": doc, "answer": "2~8 °C"}]})
    run_a = _start(client, _body(doc))
    assert _finish(client, run_a)["status"] == "completed"
    detail_a = client.get(f"/api/retrieval/runs/{run_a}/questions/0", params={"combo": "s::fx"})
    assert detail_a.status_code == 200 and detail_a.json()["question"]["question"] == "질문 A: 냉장 온도"

    client.put("/api/retrieval/questions", json={"questions": [{"question": "질문 B: 경보 확인", "doc_id": doc, "answer": "15분"}]})
    run_b = _start(client, _body(doc))
    assert _finish(client, run_b)["status"] == "completed" and run_b != run_a
    again = client.get(f"/api/retrieval/runs/{run_a}/questions/0", params={"combo": "s::fx"})
    assert again.status_code == 410 and "다른 평가" in again.json()["detail"]        # 전에는 200으로 질문 B가 나왔다
    assert client.get(f"/api/retrieval/runs/{run_a}").status_code == 410
    assert client.get(f"/api/retrieval/runs/{run_b}/questions/0", params={"combo": "s::fx"}).json()["question"]["question"] == "질문 B: 경보 확인"
    assert client.get(f"/api/retrieval/runs/{run_b}/questions/9", params={"combo": "s::fx"}).status_code == 404   # 없는 질문은 만료와 다르다
    assert client.get("/api/retrieval/runs/ffffffffffff").status_code == 404
    assert client.get("/api/retrieval/runs/ffffffffffff/questions/0", params={"combo": "s::fx"}).status_code == 404
    assert client.get("/api/retrieval/runs/current").json()["run"]["id"] == run_b                       # 첫 화면의 발견은 그대로


def test_after_a_restart_the_last_summary_is_readable_but_its_details_are_expired(client, configured):
    doc = add_document(client, "냉장.txt", DOC_A)
    client.put("/api/retrieval/questions", json={"questions": [{"question": "냉장 온도", "doc_id": doc}]})
    run_id = _start(client, _body(doc))
    _finish(client, run_id)
    client.app.state.retrieval_runs = retrieval_jobs.RunManager(client.app.state.retrieval_runs.root)   # 서버를 다시 켠 것처럼
    summary = client.get(f"/api/retrieval/runs/{run_id}").json()["run"]
    assert summary["id"] == run_id and summary["drilldown"] is False
    assert client.get(f"/api/retrieval/runs/{run_id}/questions/0", params={"combo": "s::fx"}).status_code == 410


def test_cancelling_by_id_does_not_cancel_another_run(client, configured):
    doc = add_document(client, "냉장.txt", DOC_A * 30)
    client.put("/api/retrieval/questions", json={"questions": [{"question": "냉장 온도", "doc_id": doc}]})
    first = _start(client, _body(doc))
    _finish(client, first)
    slow = _start(client, _body(doc, "fake-slow", batch_size=1))
    assert client.post(f"/api/retrieval/runs/{first}/cancel").json() == {"cancelled": False}
    assert client.post("/api/retrieval/runs/ffffffffffff/cancel").json() == {"cancelled": False}
    assert client.get(f"/api/retrieval/runs/{slow}").json()["run"]["status"] == "running"
    assert client.post(f"/api/retrieval/runs/{slow}/cancel").json() == {"cancelled": True}
    assert _finish(client, slow)["status"] == "cancelled"


@pytest.fixture
def held_plan(monkeypatch):
    """build_plan 진입을 세고, 첫 호출을 신호가 올 때까지 붙잡는다."""
    entered, release, calls = threading.Event(), threading.Event(), []
    real = retrieval.build_plan

    def held(*args, **kwargs):
        calls.append(1)
        entered.set()
        assert release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(retrieval, "build_plan", held)
    return entered, release, calls


def test_two_starts_at_once_build_one_plan_and_the_loser_calls_no_model(client, configured, held_plan):
    entered, release, calls = held_plan
    doc = add_document(client, "냉장.txt", DOC_A)
    client.put("/api/retrieval/questions", json={"questions": [{"question": "냉장 온도", "doc_id": doc}]})
    body = {**_body(doc), "presets": [{"id": "sem", "kind": "semantic", "params": {"connection": "embed", "model": "fake-small", "size": 200}}]}
    first: dict = {}
    thread = threading.Thread(target=lambda: first.update(response=client.post("/api/retrieval/runs", json=body)))
    thread.start()
    assert entered.wait(10)
    before = len(FakeEmbeddings.calls)
    second = client.post("/api/retrieval/runs", json=body)
    assert second.status_code == 409 and len(FakeEmbeddings.calls) == before and len(calls) == 1   # 탈락한 쪽은 계획도 외부 호출도 없다
    release.set()
    thread.join(10)
    assert first["response"].status_code == 202, first["response"].text
    _finish(client, first["response"].json()["id"])


def test_a_start_cancelled_while_planning_does_not_run_and_frees_the_slot(client, configured, held_plan):
    entered, release, calls = held_plan
    doc = add_document(client, "냉장.txt", DOC_A)
    client.put("/api/retrieval/questions", json={"questions": [{"question": "냉장 온도", "doc_id": doc}]})
    first: dict = {}
    thread = threading.Thread(target=lambda: first.update(response=client.post("/api/retrieval/runs", json=_body(doc))))
    thread.start()
    assert entered.wait(10)
    reserved = client.app.state.retrieval_runs.reserved
    assert reserved and client.post(f"/api/retrieval/runs/{reserved}/cancel").json() == {"cancelled": True}
    release.set()
    thread.join(10)
    assert first["response"].status_code == 409 and "취소" in first["response"].json()["detail"]
    assert client.get(f"/api/retrieval/runs/{reserved}").status_code == 404   # 시작하지 않은 평가
    release.set()
    assert client.post("/api/retrieval/runs", json=_body(doc)).status_code == 202


def test_the_screen_can_cancel_a_start_while_planning_without_its_id(client, configured, held_plan):
    """화면은 시작 요청이 끝나야 실행 ID를 안다. 준비 중에는 '지금 평가 취소'(current)가 그 예약을 푼다."""
    entered, release, calls = held_plan
    doc = add_document(client, "냉장.txt", DOC_A)
    client.put("/api/retrieval/questions", json={"questions": [{"question": "냉장 온도", "doc_id": doc}]})
    first: dict = {}
    thread = threading.Thread(target=lambda: first.update(response=client.post("/api/retrieval/runs", json=_body(doc))))
    thread.start()
    assert entered.wait(10)
    assert client.post("/api/retrieval/runs/current/cancel").json() == {"cancelled": True}
    release.set()
    thread.join(10)
    assert first["response"].status_code == 409 and "취소" in first["response"].json()["detail"]
    assert client.post("/api/retrieval/runs/current/cancel").json() == {"cancelled": False}   # 더 취소할 것이 없다
    assert client.post("/api/retrieval/runs", json=_body(doc)).status_code == 202


def test_bad_plans_and_crashes_do_not_block_the_next_start(client, configured, monkeypatch):
    doc = add_document(client, "냉장.txt", DOC_A)
    client.put("/api/retrieval/questions", json={"questions": [{"question": "냉장 온도", "doc_id": doc}]})
    assert client.post("/api/retrieval/runs", json={"doc_ids": []}).status_code == 400
    assert client.post("/api/retrieval/runs", json=[]).status_code in (400, 422)

    real = retrieval.build_plan
    monkeypatch.setattr(retrieval, "build_plan", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("계획 중 예외")))
    with pytest.raises(RuntimeError):
        client.post("/api/retrieval/runs", json=_body(doc))
    monkeypatch.setattr(retrieval, "build_plan", real)

    run_candidate = retrieval_jobs.EvalRun._run_candidate
    monkeypatch.setattr(retrieval_jobs.EvalRun, "_run_candidate", lambda self, cand: 1 / 0)
    crashed = _start(client, _body(doc))
    assert _finish(client, crashed)["status"] == "failed"
    monkeypatch.setattr(retrieval_jobs.EvalRun, "_run_candidate", run_candidate)
    assert _finish(client, _start(client, _body(doc)))["status"] == "completed"
