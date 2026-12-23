"""추론을 끌 수 없는 모델에서도 답을 받고, 기다리는 동안 무엇에 시간이 드는지 보인다."""
from http.client import RemoteDisconnected
from io import BytesIO
import json
from urllib import error

import pytest

from app import llm
from tests.test_registration_metrics import harness, work  # noqa: F401
from tests.test_registration_stream import events, of
from tests.test_standards_register import setup

ANSWER = '{"standard":[],"nonstandard":[{"name":"장비 번호","definition":"설명"}],"note":""}'
DEFINITION = '{"definition":"설비 자산을 순서대로 구별하는 번호"}'
THOUGHT = ["EQNO는 ", "설비를 가리키는 ", "번호로 보인다."]


def reply(parts, finish="stop"):
    frames = [{"choices": [{"delta": d, "finish_reason": None}]} for d in parts] + [{"choices": [{"delta": {}, "finish_reason": finish}]}]
    result = BytesIO("".join(f"data: {json.dumps(f)}\n\n" for f in frames).encode())
    result.status, result.headers = 200, {"Content-Type": "text/event-stream"}
    return result


def always_reasons(body):
    """추론 강도로 low·high만 받고 그 밖의 값은 최대로 본다. 최대면 추론에 한도를 다 쓴다."""
    thought = [{"reasoning_content": t} for t in THOUGHT]
    if body.get("reasoning_effort") not in ("low", "high"):
        return reply(thought, "length")
    return reply([*thought, {"content": DEFINITION if "구성 단어" in body["messages"][1]["content"] else ANSWER}])


@pytest.fixture
def ask(harness, publish_standard, monkeypatch):  # noqa: F811
    client, _, reports = harness
    design, doc, _ = setup(client, publish_standard, "MNT\tEQUIPMENT\tEQNO\t\nMNT\tEQUIPMENT\tEQUIP_NO\t")
    base = work(client, design, [1, 2], [doc])
    sent = []

    def run(answer, key, path="/rows/1/suggest", **options):
        def send(req, **_):
            sent.append(json.loads(req.data))
            return answer(sent[-1])
        monkeypatch.setattr(llm.request, "urlopen", send)
        return events(client.post(base+path, json={"version": 1, "compact": True, "stream_key": key*32, **options}).text)
    run.client, run.base, run.sent, run.reports = client, base, sent, reports
    return run


def test_a_model_that_cannot_stop_reasoning_is_asked_to_reason_less(ask):
    assert ask(always_reasons, "1")[-1][1] == "result"
    assert [b.get("reasoning_effort") for b in ask.sent] == ["none", "low"]
    ask(always_reasons, "2")
    assert [b.get("reasoning_effort") for b in ask.sent[2:]] == ["low"]


def test_without_streaming_the_same_request_is_repeated_at_low_effort(ask):
    def whole(body):
        message = {"content": "", "reasoning_content": "생각"} if body.get("reasoning_effort") != "low" else {"content": '{"options":[{"abbr":"NO","english":"Number"}]}'}
        result = BytesIO(json.dumps({"choices": [{"message": message, "finish_reason": "length" if not message["content"] else "stop"}]}).encode())
        result.status = 200
        return result
    ask(whole, "1")
    ask.sent.clear()
    llm._reasoners.clear()
    options = ask.client.post("/api/standards/ai/word", json={"name": "번호"}).json()["options"]
    assert options[0]["abbr"] == "NO" and [b["reasoning_effort"] for b in ask.sent] == ["none", "low"]


def test_one_request_with_room_to_reason(ask):
    ask(lambda body: reply([{"reasoning_content": "끝나지 않는 추론"}], "length"), "1", effort="high")
    ask(lambda body: reply([{"content": ANSWER[:20]}], "length"), "2", effort="high")
    assert [b["max_tokens"] for b in ask.sent] == [32768, 32768]


def test_a_smaller_context_window_lowers_the_limit_and_keeps_the_effort(ask):
    def small(body):
        if body["max_tokens"] > 8192:
            detail = b'{"message":"max_tokens is too large: 32768. This model\'s maximum context length is 16384 tokens"}'
            raise error.HTTPError("http://x.invalid", 400, "bad", {}, BytesIO(detail))
        return always_reasons(body)
    assert ask(small, "1", effort="high")[-1][1] == "result"
    ask(small, "2", effort="high")
    assert [b["max_tokens"] for b in ask.sent] == [32768, 16384, 8192, 8192]
    assert all(b["reasoning_effort"] == "high" for b in ask.sent)


def test_a_busy_gateway_does_not_drop_the_chosen_effort(ask):
    def busy(body):
        raise error.HTTPError("http://x.invalid", 502, "busy", {}, BytesIO(b"busy"))
    ask(busy, "1", effort="high")
    assert ask.sent and all(b["reasoning_effort"] == "high" for b in ask.sent)


def test_a_gateway_without_effort_still_answers(ask):
    def refuses(body):
        if "reasoning_effort" in body or "chat_template_kwargs" in body:
            raise error.HTTPError("http://x.invalid", 400, "unknown field", {}, BytesIO(b"unknown field"))
        return reply([{"content": ANSWER}])
    assert ask(refuses, "1", effort="high")[-1][1] == "result"


def test_the_wait_shows_what_the_model_is_thinking_and_what_it_cost(ask):
    frames = ask(always_reasons, "1", effort="high")
    assert of(frames, "stage")[-4:] == ["combined", "waiting", "thinking", "combined"]
    assert "".join(t["text"] for t in of(frames, "thinking")) == "".join(THOUGHT)
    spent, = of(frames, "spent")
    assert spent["thinking"]["tokens"] >= 3 and spent["answer"]["tokens"] >= 1
    assert {"tokens", "seconds"} == set(spent["thinking"]) == set(spent["answer"]) and spent["wait"] >= 0
    assert "보인다" not in json.dumps(frames[-1][2], ensure_ascii=False)


def test_a_failed_model_still_leaves_the_dictionary_candidates(ask):
    frames = ask(lambda body: reply([{"reasoning_content": "끝나지 않는 추론"}], "length"), "1", "/rows/2/suggest", effort="high")
    early, = of(frames, "early")
    assert [c["name"] for c in early["dictionary"]] == ["설비 번호"]
    assert frames[-1][1] == "failure" and frames[-1][2]["code"] == "limit" and "32,768" in frames[-1][2]["message"]
    saved = ask.client.get(ask.base).json()["rows"][1]["proposal"]
    assert saved["dictionary"][0]["name"] == "설비 번호" and "32,768" in saved["errors"]["model"]
    choice = {**saved["dictionary"][0], "line": 2, "version": 1, "context": saved["context"]}
    assert ask.client.post(ask.base+"/rows/2/choose", json=choice).json()["name"] == "설비 번호"


def test_a_failed_retry_does_not_replace_candidates_already_received(ask):
    ask(always_reasons, "1", "/rows/2/suggest", effort="high")
    before = ask.client.get(ask.base).json()["rows"][1]["proposal"]
    ask(lambda body: reply([{"reasoning_content": "끝나지 않는 추론"}], "length"), "2", "/rows/2/suggest", effort="high")
    assert ask.client.get(ask.base).json()["rows"][1]["proposal"] == before


def test_the_description_arrives_while_a_gateway_cuts_silent_requests(ask):
    """게이트웨이는 바이트가 오가지 않는 연결을 끊는다. 추론이 길면 스트리밍 없는 요청은 답을 받지 못한다."""
    def cuts_silence(body):
        if not body.get("stream"):
            raise RemoteDisconnected("Remote end closed connection without response")
        return always_reasons(body)
    ask.client.patch(ask.base+"/rows/1", json={"field": "name", "value": "설비 자산 번호", "version": 1}).raise_for_status()
    frames = ask(cuts_silence, "1", "/rows/1/finalize", version=2, effort="high")
    row = frames[-1][2]
    assert row["definition"] == "설비 자산을 순서대로 구별하는 번호" and "구성 단어의 뜻" in row["notice"]
    assert "구성 단어의 뜻만 이어서" in ask.sent[-1]["messages"][0]["content"]
    assert of(frames, "thinking") and "".join(of(frames, "delta")) == row["definition"]


def test_a_picked_candidate_keeps_its_description_without_asking_again(ask):
    picked = json.dumps({"standard": [], "nonstandard": [{"name": "설비 자산 번호", "definition": "추천 때 받은 설명"}], "note": ""})
    ask(lambda body: reply([{"content": picked}]), "2", effort="high")
    candidate = ask.client.get(ask.base).json()["rows"][0]["proposal"]["nonstandard"][0]
    chosen = ask.client.post(ask.base+"/rows/1/choose", json={**candidate, "line": 1, "version": 1}).json()
    ask.sent.clear()
    row = ask(always_reasons, "3", "/rows/1/finalize", version=chosen["version"], effort="high")[-1][2]
    assert row["definition"] == "추천 때 받은 설명" and not ask.sent


def test_both_sides_allow_the_same_length():
    from app.standards import assist
    assert assist.LIMIT == llm.LONG_ANSWER
