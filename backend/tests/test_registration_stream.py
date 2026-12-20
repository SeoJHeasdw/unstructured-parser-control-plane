"""합성 게이트웨이로 등록 SSE의 미검증 답변, 전송 복구와 대량 작업을 확인한다."""
import asyncio
from io import BytesIO
import json

import pytest

from app import llm
from app.standards import registration_stream
from tests.test_recommendation_runner import command, until
from tests.test_recommendations import draft, seed
from tests.test_registration_metrics import ROOT, harness, work
from tests.test_standards_register import setup


def events(text):
    return [tuple(json.loads(v) if k == "data" else v for k, v in
                  (line.split(": ", 1) for line in frame.splitlines())) for frame in text.strip().split("\n\n")]


def stream(parts, finish="stop"):
    chunks = [{"reasoning_content": "비공개 추론"}, *[{"content": text} for text in parts], {}]
    frames = [json.dumps({"choices": [{"delta": d, "finish_reason": None if d else finish}]}) for d in chunks]
    result = BytesIO((": comment\r\n\r\n" + "".join("data: "+f+"\r\n\r\n" for f in frames)
                      + ("data: [DONE]\n\n" if finish else "")).encode())
    result.status = 200
    result.headers = {"Content-Type": "text/event-stream"}
    return result


@pytest.mark.parametrize("outcome", ["valid", "invalid", "truncated", "cut"])
def test_only_answer_text_is_previewed_before_citation(harness, publish_standard, monkeypatch, outcome):
    client, gateway, reports = harness
    design, doc, _ = setup(client, publish_standard)
    base = work(client, design, [1], [doc])
    client.put("/api/models/secondary", json=dict(base_url="https://test.invalid/v1", model_id="second")).raise_for_status()
    answer_calls = []

    def send(req, **kwargs):
        body = json.loads(req.data)
        assert body["model"] == "second" and body["reasoning_effort"] == "high"
        if not body.get("stream"):
            return gateway(req, **kwargs)
        answer_calls.append(body)
        quote = "거짓 인용" if outcome == "invalid" else "순서대로 부여하는 번호"
        return stream(["<thi", "nk>숨김</think>", '{"answer":"설비', '의 ', '\\uBC88', '호",',
                       '"id":2,"quote":"'+quote+'"}'], {"cut": None, "truncated": "length"}.get(outcome, "stop"))

    monkeypatch.setattr(llm.request, "urlopen", send)
    key = "a"*32
    body = dict(message="근거는?", lines=[1], connection="secondary", effort="high", stream_key=key)
    res = client.post(base+"/agent", json=body)
    assert res.headers["content-type"].startswith("text/event-stream")
    frames = events(res.text)
    assert "비공개" not in res.text and "숨김" not in res.text
    assert "".join(v for _, k, v in frames if k == "delta") == "설비의 번호"
    assert [v for _, k, v in frames if k == "stage"][:4] == ["load", "plan", "search", "question"]
    _, kind, final = frames[-1]
    if outcome == "valid":
        assert frames[-2][2] == "verify"
        assert kind == "result" and final["message"] == "설비의 번호" and final["target"]["source"] == doc
    else:
        assert kind == "failure" and final["status"] == 422 and "거짓 인용" not in res.text
    replay = client.get(base+"/streams/"+key+"?after=5")
    assert events(replay.text) == frames[5:]
    assert client.post(base+"/agent", json=body).status_code == 409
    assert len(answer_calls) == len(gateway.sent) == len(reports) == 1
    assert client.get(base+"/streams/"+"b"*32).status_code == 410
    assert client.get(ROOT+"/ai/status").json()["connections"][0]["reasoning"] == "auto"


def test_proposal_only_after_validation(harness, publish_standard):
    client, gateway, _ = harness
    design, doc, _ = setup(client, publish_standard)
    base = work(client, design, [1], [doc])
    gateway.fault = "citation"
    res = client.post(base+"/rows/1/suggest", json=dict(version=1, stream_key="c"*32))
    frames = events(res.text)
    assert [v for _, k, v in frames[:-1] if k == "stage"] == [
        "search", "dictionary", "standard", "verify", "nonstandard", "review"]
    assert "delta" not in res.text and "없는 인용" not in res.text
    assert frames[-1][1] == "result" and not frames[-1][2]["standard"]
    assert client.get(base).json()["rows"][0]["proposal"] == frames[-1][2]
    assert client.post(base+"/agent", json=dict(lines=[1], message="질문", connection="other")).status_code == 422


def test_bulk_stream_follows_commits_and_selected_model(harness):
    client, gateway, _ = harness
    store = client.app.state.standards
    design = client.get(ROOT+"/designs/master").json()["design"]
    rev = seed(store, design)
    path = f"{ROOT}/designs/{design}/recommendations"
    client.put("/api/models/secondary", json=dict(base_url="https://test.invalid", model_id="second")).raise_for_status()
    body = draft(client, path, dict(lines=[1], revision=rev, documents=[], effort="medium", connection="secondary"))
    job = client.post(path, json=body).json()["id"]
    url = f"{ROOT}/recommendations/{job}"

    async def follow():
        subscription = registration_stream.bulk(store, job, 0)
        pending = asyncio.create_task(anext(subscription))
        await asyncio.sleep(0)
        await asyncio.to_thread(command, client, url)
        first = events(await asyncio.wait_for(pending, 5))[0]
        assert first[1] == "progress" and first[2][0]["kind"] == "queued"
        await subscription.aclose()
        result = await asyncio.to_thread(until, client, url)
        tail = registration_stream.bulk(store, job, result["last_seq"]-1)
        assert events(await anext(tail))[0][2][-1]["kind"] == "completed"
        await tail.aclose()
        assert not store._listeners

    asyncio.run(follow())
    kinds = [event["kind"] for event in client.get(url+"/events").json()["events"]]
    assert {"search", "dictionary", "sending"} <= set(kinds)
    assert gateway.sent and all(json.loads(req)["model"] == "second" and
                                json.loads(req)["reasoning_effort"] == "medium" for req in gateway.sent)
