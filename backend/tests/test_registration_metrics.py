"""합성 업무 자료와 전송 대역으로 등록 도우미의 호출량을 비교한다."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from threading import Barrier
from time import sleep
from urllib import error

import pytest
from fastapi.testclient import TestClient

from app import llm
from app.config import Settings
from app.standards import assist
from app.standards.registration_metrics import summarize
from main import create_app
from tests.test_standards_register import ROOT, setup


class Gateway:
    def __init__(self):
        self.sent = []
        self.reject = False
        self.usage = {"prompt_tokens": 31, "completion_tokens": 7, "total_tokens": 38}
        self.fault = ""
        self.barrier = None

    def __call__(self, req, **kwargs):
        self.sent.append(req.data)
        if self.reject:
            self.reject = False
            raise error.HTTPError(req.full_url, 400, "unknown option", {}, None)
        body = json.loads(req.data)
        payload = json.loads(body["messages"][1]["content"])
        finish = "stop"
        if "원천" in payload:
            question = "근거는?" in payload.get("담당자 요청", "")
            result = {"action": "answer", "lines": [1]} if question else {"action": "suggest", "all": True}
        elif "후보" in payload:
            result = {"note": "확인 완료"}
        elif "컬럼" not in payload:
            result = {"answer": "추천 이유", "id": 2, "quote": "설비 번호"}
        elif "사전" in payload:
            if self.fault == "timeout":
                raise error.URLError(TimeoutError("비공개 원문"))
            if self.fault == "delay":
                sleep(0.01)
            quote = "없는 인용" if self.fault == "citation" else "순서대로 부여하는 번호"
            result = {"terms": [{"name": "설비 번호", "definition": "설비 식별 번호",
                                 "id": payload["근거"][0]["id"], "quote": quote}]}
            if self.fault == "length":
                finish = "length"
        else:
            if self.barrier:
                self.barrier.wait(timeout=5)
            result = {"terms": [{"name": "장비 번호", "definition": payload["컬럼"]["컬럼"]}]}
        content = '{"terms":[' if finish == "length" else json.dumps(result, ensure_ascii=False)
        reply = {"choices": [{"message": {"content": content}, "finish_reason": finish}]}
        if self.usage is not None:
            reply["usage"] = self.usage
        stream = BytesIO(json.dumps(reply, ensure_ascii=False).encode())
        stream.status = 200
        return stream


@pytest.fixture
def harness(tmp_path, monkeypatch):
    gateway = Gateway()
    monkeypatch.setattr(llm.request, "urlopen", gateway)
    monkeypatch.setattr(llm, "_context", lambda: None)
    conn = llm.ModelConnection("primary", "", "https://synthetic.invalid", "private-key", "private-model")
    with TestClient(create_app(Settings(tmp_path, models=(conn,)))) as client:
        reports = []
        client.app.state.registration_observer = reports.append
        yield client, gateway, reports


def prepare(client, publish_standard, count):
    rows = "\n".join(f"MNT\tEQUIPMENT\tEQNO_{n:04}\t" for n in range(1, count + 1))
    return setup(client, publish_standard, rows)[:2]


def work(client, design, lines, documents):
    rid = client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": lines}).json()["id"]
    url = f"{ROOT}/registrations/{rid}"
    client.put(url, json={"documents": documents, "prompt": "설비 기준"}).raise_for_status()
    return url


def plan(client, url, lines):
    result = client.post(url + "/agent", json={"lines": lines, "initial": True, "history": "",
                                               "message": f"{len(lines)}행의 용어를 추천하고 검토해 주세요."})
    result.raise_for_status()
    return result.json()


def suggest(client, url, line=1):
    response = client.post(f"{url}/rows/{line}/suggest", json={"version": 1, "queries": [], "instruction": ""})
    response.raise_for_status()
    return response.json()


def calls(reports):
    return [call for report in reports for call in report["calls"]]


def test_registration_call_contract_and_retry(harness, publish_standard, monkeypatch):
    client, gateway, reports = harness
    design, doc = prepare(client, publish_standard, 1)
    url = work(client, design, [1], [doc])
    assert not gateway.sent and not reports
    logical = []
    original = assist.ask

    def tracked(chat, task, payload, **kwargs):
        logical.append(json.dumps(payload, ensure_ascii=False))
        return original(chat, task, payload, **kwargs)

    monkeypatch.setattr(assist, "ask", tracked)
    gateway.reject = True
    assert plan(client, url, [1]) == {"action": "suggest", "lines": [1], "queries": {},
                                     "instruction": "", "message": "1개 행을 찾았습니다."}
    assert len(logical) == 1 and len(gateway.sent) == 2
    row = suggest(client, url)
    assert set(row) == {"standard", "nonstandard", "errors", "review", "at", "version", "prompt",
                        "documents", "queries", "hits", "matches", "instruction"}
    assert row["standard"][0]["name"] == "설비 번호" and row["review"] == "확인 완료"
    assert row["nonstandard"][0]["name"] == "장비 번호" and not row["errors"]
    assert client.get(url).json()["rows"][0]["proposal"] == row
    assert len(logical) == 4 and len(gateway.sent) == 5
    bodies = list(map(json.loads, gateway.sent))
    assert bodies[0] == {**bodies[1], **llm.NO_THINKING[0]}
    assert all(body["max_tokens"] == 1536 for body in bodies)
    assert [body["temperature"] for body in bodies] == [0, 0, 0, 0.3, 0]
    assert "동명 이의어" in bodies[-1]["messages"][0]["content"]
    for body in bodies:
        system, user = body["messages"]
        assert system["role"] == "system" and user["role"] == "user"
        assert "설비 기준" not in system["content"] and "설비 기준" in user["content"]
    assert [body["messages"][1]["content"] for body in bodies[1:]] == logical
    answer = client.post(url + "/agent", json={"message": "1행 근거는?", "lines": [1]}).json()
    assert answer["action"] == "answer" and "AI 후보" in answer["citation"]
    assert len(logical) == 6 and len(gateway.sent) == 7
    for raw in gateway.sent[-2:]:
        body = json.loads(raw)
        assert body["temperature"] == 0
        assert "1행 근거는?" not in body["messages"][0]["content"]
        assert json.loads(body["messages"][1]["content"])["담당자 요청"] == "1행 근거는?"
    assert [c["stage"] for c in calls(reports)] == ["plan", "standard", "nonstandard", "review", "plan", "question"]
    attempts = [a for c in calls(reports) for a in c["attempts"]]
    assert [a["request_bytes"] for a in attempts] == list(map(len, gateway.sent))
    assert [a["status"] for a in attempts] == [400] + [200] * 6
    assert attempts[0]["prompt_tokens"] is None and attempts[1]["prompt_tokens"] == 31
    assert attempts[1]["request_bytes"] < attempts[0]["request_bytes"]
    assert attempts[0]["retry"] and not any(a["retry"] for a in attempts[1:])
    assert attempts[0]["response_bytes"] is None and attempts[1]["response_bytes"] > 0
    for call, body in zip(calls(reports), map(json.loads, gateway.sent[1:]), strict=True):
        prompt, data = [m["content"] for m in body["messages"]]
        assert call["temperature"] == body["temperature"]
        assert call["prompt_bytes"] == len(prompt.encode())
        assert call["field_bytes"] == {k: len(json.dumps(v, ensure_ascii=False).encode())
                                       for k, v in json.loads(data).items()}
    assert all(value not in str(reports) for value in ("private-key", "private-model", "synthetic.invalid",
                                                       "EQNO", "설비", "정비", "인터뷰", "추천 이유"))


def test_no_evidence_missing_usage_and_chat_double(harness, publish_standard):
    client, gateway, reports = harness
    design, _ = prepare(client, publish_standard, 1)
    url = work(client, design, [1], [])
    gateway.usage = None
    plan(client, url, [1])
    row = suggest(client, url)
    assert not row["standard"] and not row["hits"] and row["review"]
    assert [c["stage"] for c in calls(reports)] == ["plan", "nonstandard", "review"]
    assert [json.loads(raw)["temperature"] for raw in gateway.sent] == [0, 0.1, 0]
    assert "근거가 없다" in json.loads(gateway.sent[-1])["messages"][0]["content"]
    assert len(gateway.sent) == 3 and not any(c["verified"] for c in calls(reports))
    for stage in summarize(reports).values():
        assert stage["prompt_tokens"] is stage["completion_tokens"] is stage["total_tokens"] is None
    reports.clear()
    client.app.state.standards_chat = lambda: lambda prompt, data, **options: '{"terms":[]}'
    assert not suggest(client, url)["nonstandard"]
    assert [(c["stage"], c["attempts"]) for c in calls(reports)] == [("nonstandard", [])]


@pytest.mark.parametrize("fault", ["length", "citation", "timeout", "delay"])
def test_bad_or_slow_standard_keeps_other_candidates(harness, publish_standard, fault):
    client, gateway, reports = harness
    design, doc = prepare(client, publish_standard, 1)
    url = work(client, design, [1], [doc])
    gateway.fault = fault
    gateway.usage = {"prompt_tokens": 0, "completion_tokens": True, "total_tokens": -2}
    row = suggest(client, url)
    standard, other, review = calls(reports)
    assert row["nonstandard"] and row["review"] and other["error"] is review["error"] is None
    assert not client.get(url).json()["rows"][0]["name"]
    assert not client.get(ROOT + "/changes").json()["total"]
    assert bool(row["standard"]) == (fault in ("delay", "citation"))
    assert all(("target" in c) == (fault == "delay") for c in row["standard"])
    assert ("standard" in row["errors"]) == (fault in ("length", "timeout"))
    attempt, = standard["attempts"]
    assert attempt["total_tokens"] is attempt["completion_tokens"] is None
    assert attempt["prompt_tokens"] == (None if fault == "timeout" else 0)
    assert attempt["truncated"] == (fault == "length")
    assert standard["rejected"] == int(fault == "citation")
    assert standard["verified"] == int(fault == "delay")
    assert standard["error"] == {"length": "invalid_json", "timeout": "model"}.get(fault)
    assert attempt["error"] == ("timeout" if fault == "timeout" else None)
    if fault == "delay":
        assert standard["elapsed_ms"] >= attempt["elapsed_ms"] >= 9
    assert "비공개" not in str(reports)


def test_two_registrations_overlap_without_mixing_rows_or_measurements(harness, publish_standard):
    client, gateway, reports = harness
    design, doc = prepare(client, publish_standard, 2)
    first = work(client, design, [1], [doc])
    second = work(client, design, [2], [])
    gateway.barrier = Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(suggest, client, first), pool.submit(suggest, client, second, 2)]
        rows = [future.result() for future in futures]
    assert [row["nonstandard"][0]["definition"] for row in rows] == ["EQNO_0001", "EQNO_0002"]
    assert len(reports) == 2 and len(gateway.sent) == 5
    for line, url in enumerate((first, second), 1):
        report, = [r for r in reports if r["registration"] == int(url.split("/")[-1])]
        assert report["line"] == line
        stages = (["standard"] if line == 1 else []) + ["nonstandard", "review"]
        assert [c["stage"] for c in report["calls"]] == stages
        bodies = [raw for raw in gateway.sent if f"EQNO_{line:04}".encode() in raw]
        assert [a["request_bytes"] for c in report["calls"] for a in c["attempts"]] == list(map(len, bodies))
        assert client.get(url).json()["rows"][0]["proposal"] == rows[line - 1]


def test_observation_is_optional_and_nonfatal(harness, publish_standard):
    client, gateway, reports = harness
    design, doc = prepare(client, publish_standard, 1)
    url = work(client, design, [1], [doc])

    def broken(_):
        raise RuntimeError("계측 실패")

    client.app.state.registration_observer = None
    original = suggest(client, url)
    client.app.state.registration_observer = broken
    observed = suggest(client, url)
    assert gateway.sent[:3] == gateway.sent[3:]
    assert {**original, "at": observed["at"]} == observed
    conn = client.app.state.settings.models[0]
    assert isinstance(llm.answer(conn, "질문", '{"최근 대화":""}', max_tokens=100, observe=broken), str)


def test_before_transport_failure_and_invalid_response_are_distinct(harness, publish_standard, monkeypatch):
    client, gateway, reports = harness
    design, doc = prepare(client, publish_standard, 1)
    url = work(client, design, [1], [doc])
    body = {"lines": [1], "message": "추천"}

    def unavailable():
        raise OSError("private-path")

    monkeypatch.setattr(llm, "_context", unavailable)
    assert client.post(url + "/agent", json=body).status_code == 502
    assert not gateway.sent and not calls(reports)[0]["attempts"]
    monkeypatch.setattr(llm, "_context", lambda: None)
    raw = BytesIO(b'{"choices":')
    raw.status = 200
    monkeypatch.setattr(llm.request, "urlopen", lambda *args, **kwargs: raw)
    assert client.post(url + "/agent", json=body).status_code == 502
    attempt, = calls(reports)[1]["attempts"]
    assert attempt["error"] == "response" and attempt["status"] == 200
    assert attempt["response_bytes"] == len(b'{"choices":')
    assert "private-path" not in str(reports)


@pytest.mark.parametrize("count,reject", [(1, False), (10, False), (100, False), (300, False), (300, True)])
def test_synthetic_baseline(harness, publish_standard, count, reject):
    client, gateway, reports = harness
    design, doc = prepare(client, publish_standard, count)
    gateway.reject = reject
    for start in range(1, count + 1, 100):
        lines = list(range(start, min(count + 1, start + 100)))
        url = work(client, design, lines, [doc])
        assert plan(client, url, lines)["lines"] == lines
        for line in lines:
            row = suggest(client, url, line)
            assert not row["errors"] and row["standard"] and row["nonstandard"] and row["review"]
    expected = {"plan": (count + 99) // 100, "standard": count, "nonstandard": count, "review": count}
    assert Counter(c["stage"] for c in calls(reports)) == expected
    assert len(gateway.sent) == sum(expected.values()) + int(reject)
    assert sum(c["verified"] for c in calls(reports)) == count
    totals = summarize(reports)
    assert sum(t["request_bytes"] for t in totals.values()) == sum(map(len, gateway.sent))
    for stage, n in expected.items():
        total = totals[stage]
        retried = reject and stage == "plan"
        assert total["calls"] == n and total["attempts"] == n + int(retried)
        assert total["retries"] == int(retried)
        assert total["prompt_tokens"] == (None if retried else 31 * n)
        assert total["completion_tokens"] == (None if retried else 7 * n)
        assert total["total_tokens"] == (None if retried else 38 * n)
        assert total["elapsed_ms"] > 0
    print(json.dumps({"rows": count, "retry": reject, "stages": totals}))


def test_compact_18_rows_with_five_thousand_dictionary_entries(harness, publish_standard, monkeypatch):
    from app.standards import workflow
    client, gateway, reports = harness
    design, doc = prepare(client, publish_standard, 18)
    store = client.app.state.standards
    with store.session(write=True) as db:
        for kind in ("words", "terms"):
            entries = list(store.read(kind, db)["entries"])
            entries.extend({"line": n + 2, "name": f"합성{n}", "abbr": f"X{n}", "english": f"Synthetic {n}"}
                           for n in range(len(entries), 2500))
            workflow.publish(db, kind, dict(enumerate(entries)), "합성", "담당", "", workflow.now())
    assert sum(store.read(k)["count"] for k in ("words", "terms")) == 5000
    lines = list(range(1, 19))
    base = work(client, design, lines, [doc])
    plan(client, base, lines)
    for line in lines:
        suggest(client, base, line)
    old = sum(map(len, gateway.sent))
    assert len(gateway.sent) == 55
    reports.clear()
    sent = []

    def combined(req, **kwargs):
        sent.append(req.data)
        payload = json.loads(json.loads(req.data)["messages"][1]["content"])
        hit, = payload["근거"]
        assert "합성2499" not in str(payload)
        result = {"standard": [{"name": "설비 번호", "definition": "설비 식별 번호", "id": hit["id"],
                                "quote": "순서대로 부여하는 번호"}],
                  "nonstandard": [{"name": "장비 번호", "definition": "업무용 번호"}], "note": "확인 완료"}
        stream = BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps(result)}, "finish_reason": "stop"}]}).encode())
        stream.status = 200
        return stream

    monkeypatch.setattr(llm.request, "urlopen", combined)
    response = client.post(base+"/agent", json={"lines": lines, "initial": True, "compact": True, "message": "추천"})
    assert response.json()["lines"] == lines
    for line in lines:
        row = client.post(f"{base}/rows/{line}/suggest", json={"version": 1, "compact": True}).json()
        assert row["standard"] and row["nonstandard"] and row["review"]
    assert len(sent) == 18 and sum(map(len, sent)) < old / 2
    assert summarize(reports)["combined"]["verified"] == 18
    print({"before_bytes": old, "after_bytes": sum(map(len, sent))})
