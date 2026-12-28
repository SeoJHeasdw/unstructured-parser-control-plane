"""게이트웨이가 잠깐 흔들려도 등록 도우미의 요청 방식이 굳지 않고, 중지와 실패 까닭이 제대로 전달된다."""
from http.client import RemoteDisconnected
from io import BytesIO
from functools import partial
import json
from threading import Event
from urllib import error

import pytest

from app import llm
from tests.test_registration_metrics import harness, work  # noqa: F401
from tests.test_registration_stream import events, of, stream as reasoning_stream
from tests.test_standards_register import setup

ANSWER = '{"standard":[],"nonstandard":[{"name":"장비 번호","definition":"설명"}],"note":""}'
stream = partial(reasoning_stream, thought="")


def thinking(finish="length"):
    frames = [{"choices": [{"delta": {"reasoning_content": "비공개 추론"}, "finish_reason": None}]},
              {"choices": [{"delta": {}, "finish_reason": finish}]}]
    reply = BytesIO("".join(f"data: {json.dumps(f)}\n\n" for f in frames).encode())
    reply.status, reply.headers = 200, {"Content-Type": "text/event-stream"}
    return reply


def http(req, code):
    return error.HTTPError(req.full_url, code, "busy", {}, BytesIO(b"busy"))


@pytest.fixture
def ask(harness, publish_standard, monkeypatch):  # noqa: F811
    client, _, reports = harness
    design, doc, _ = setup(client, publish_standard)
    base = work(client, design, [1], [doc])
    sent = []

    def run(reply, key, **options):
        def send(req, **_):
            sent.append(json.loads(req.data))
            return reply(req, len(sent))
        monkeypatch.setattr(llm.request, "urlopen", send)
        body = dict(version=1, compact=True, stream_key=key*32, **options)
        return events(client.post(base+"/rows/1/suggest", json=body).text)
    run.client, run.base, run.sent, run.reports = client, base, sent, reports
    return run


def quiet(body):
    return body.get("reasoning_effort") == "none"


@pytest.fixture
def dictionary_only(harness, publish_standard, monkeypatch):
    client, _, reports = harness
    rows = "\n".join("MNT\tT\t" + column + "\t" for column in ("EQUIP_NO", "AST_NO", "ZZZZ"))
    design, _, _ = setup(client, publish_standard, rows)
    base = work(client, design, [1, 2, 3], [])
    client.put(base, json={"documents": [], "prompt": ""}).raise_for_status()
    sent = []

    def run(line, *answers):
        replies = iter(answers)

        def send(req, **_):
            prompt, body = json.loads(req.data)["messages"]
            sent.append((prompt["content"], json.loads(body["content"])))
            return stream([next(replies)])

        monkeypatch.setattr(llm.request, "urlopen", send)
        body = dict(version=1, compact=True, stream_key=f"{len(sent):032x}")
        return events(client.post(f"{base}/rows/{line}/suggest", json=body).text)

    run.sent, run.reports = sent, reports
    run.row = lambda line: client.get(base).json()["rows"][line-1]
    return run


@pytest.mark.parametrize("broken", ["형식 밖의 답", '{"standard": [', '{"answer":"다른 형식"}', '{"nonstandard":[{"name":"설명 없음"}]}'])
def test_dictionary_only_retries_only_the_bad_row_with_a_simpler_request(dictionary_only, broken):
    run = dictionary_only
    empty = '{"standard":[],"nonstandard":[],"note":"단서 부족"}'
    assert run(1, empty)[-1][1] == run(3, empty)[-1][1] == "result"
    assert len(run.sent) == 2
    before = [run.row(i) for i in (1, 3)]
    frames = run(2, broken, '{"terms":[{"name":"현장번호","definition":"현장의 번호","abbr":"BAD","id":1,"quote":"가짜 인용"}]}')
    assert [data["컬럼"]["컬럼"] for _, data in run.sent] == ["EQUIP_NO", "ZZZZ", "AST_NO", "AST_NO"]
    first, second = run.sent[-2:]
    assert first[0] != second[0] and '"quote"' not in first[0] and '"terms"' in second[0]
    assert first[1]["근거"] == second[1]["근거"] == [] and second[1]["사전"]["단어"]
    assert broken not in str(second) and "retry_format" in of(frames, "stage")
    assert len(of(frames, "spent")) == 2
    assert frames[-1][1] == "result"
    result = frames[-1][2]
    assert result["dictionary"][0]["name"] == "자산 번호"
    item, = result["nonstandard"]
    assert item["name"] == "현장 번호" and not item["abbr"] and "target" not in item
    assert run.row(2)["proposal"] == result and [run.row(i) for i in (1, 3)] == before
    assert sum(len(c["attempts"]) for c in run.reports[-1]["calls"]) == 2


@pytest.mark.parametrize("line", [2, 3])
def test_persistent_format_failure_leaves_a_reviewable_row_even_without_matches(dictionary_only, line):
    run = dictionary_only
    frames = run(line, "비공개 오답", "비공개 오답")
    assert len(run.sent) == 2 and frames[-1][1] == "failure"
    error = frames[-1][2]
    assert error["status"] == 422 and error["code"] == "format" and "입력 범위" not in error["message"]
    proposal = run.row(line)["proposal"]
    assert proposal["format_error"] and proposal["errors"]["model"] == error["message"]
    assert bool(proposal["dictionary"]) == (line == 2)
    assert "비공개 오답" not in str(proposal) and not proposal["nonstandard"] and not proposal["standard"]
    assert run(line, ANSWER)[-1][1] == "result"
    saved = run.row(line)
    assert not saved["proposal"].get("format_error")
    assert run(line, "오답", "오답")[-1][1] == "failure" and run.row(line) == saved


def test_format_retry_stops_if_someone_changed_the_instructions(harness, publish_standard):
    client, _, _ = harness
    design, _, _ = setup(client, publish_standard, "MNT\tT\tAST_NO\t")
    base = work(client, design, [1], [])
    calls = []

    def change(prompt, data, **options):
        calls.append(prompt)
        client.put(base, json={"documents": [], "prompt": "새 기준"}).raise_for_status()
        return "형식 밖의 답"

    client.app.state.standards_chat = lambda: change
    response = client.post(base + "/rows/1/suggest", json={"version": 1, "compact": True})
    assert response.status_code == 409 and len(calls) == 1
    assert client.get(base).json()["rows"][0]["proposal"] is None


def test_broken_document_reply_does_not_fall_back_to_an_uncited_request(ask):
    frames = ask(lambda *_: stream(["형식 밖의 답"]), "1")
    assert len(ask.sent) == 1 and "retry_format" not in of(frames, "stage")
    assert frames[-1][1] == "failure" and frames[-1][2]["status"] == 422


def test_a_passing_server_error_does_not_leave_reasoning_switched_on(ask):
    frames = ask(lambda req, n: stream([ANSWER]) if n > 2 else (_ for _ in ()).throw(http(req, 502)), "1")
    assert frames[-1][1] == "result" and not quiet(ask.sent[-1])
    ask(lambda *_: stream([ANSWER]), "2")
    assert quiet(ask.sent[-1])


def test_a_gateway_that_always_fails_on_the_option_is_learned(ask):
    def reply(req, _):
        if "reasoning" in json.loads(req.data):
            raise http(req, 500)
        return stream([ANSWER])
    for key in "123":
        assert ask(reply, key)[-1][1] == "result"
    assert len(ask.sent) == 6
    ask(reply, "4")
    assert len(ask.sent) == 7 and ask.sent[-1]["chat_template_kwargs"] == {"enable_thinking": False}


def test_a_rejected_option_is_learned_at_once(ask):
    def reply(req, _):
        if "reasoning" in json.loads(req.data):
            raise http(req, 400)
        return stream([ANSWER])
    ask(reply, "1")
    ask(reply, "2")
    assert len(ask.sent) == 3


def test_one_empty_stream_does_not_turn_streaming_off(ask):
    def empty():
        reply = BytesIO(b": ping\n\n")
        reply.status, reply.headers = 200, {"Content-Type": "text/event-stream"}
        return reply

    def plain():
        reply = BytesIO(json.dumps({"choices": [{"message": {"content": ANSWER}, "finish_reason": "stop"}]}).encode())
        reply.status = 200
        return reply
    assert ask(lambda _, n: empty() if n == 1 else plain(), "1")[-1][1] == "result"
    ask(lambda *_: stream([ANSWER]), "2")
    assert [bool(b.get("stream")) for b in ask.sent] == [True, False, True]


def test_the_second_request_streams_and_says_why(ask):
    frames = ask(lambda _, n: thinking("stop") if n == 1 else stream([ANSWER]), "1", effort="high")
    stages = of(frames, "stage")
    assert stages.index("thinking") < stages.index("retry_thinking")
    assert [b["max_tokens"] for b in ask.sent] == [32768] * 2 and all(b["stream"] for b in ask.sent)
    assert of(frames, "draft") == [{"kind": "nonstandard", "name": "장비 번호"}]


def test_an_answer_cut_short_is_told_apart_from_endless_reasoning(ask):
    cut = ask(lambda *_: stream([ANSWER], "length"), "1", effort="high")[-1][2]
    endless = ask(lambda *_: thinking(), "2", effort="high")[-1][2]
    assert len(ask.sent) == 2 and cut["code"] == endless["code"] == "limit"
    assert "잘렸습니다" in cut["message"] and "추론에" in endless["message"]


def test_a_dropped_connection_reports_when_and_how_much(ask):
    def drop(*_):
        raise RemoteDisconnected("Remote end closed connection without response")
    _, kind, value = ask(drop, "1")[-1]
    assert kind == "failure" and value["status"] == 502
    assert "초 만에" in value["message"] and "KB" in value["message"] and "RemoteDisconnected" not in value["message"]


def test_cancel_closes_the_gateway_response_and_saves_nothing(ask):
    reached, closed = Event(), Event()

    class Slow(BytesIO):
        status, headers = 200, {"Content-Type": "text/event-stream"}

        def readline(self, *_):
            line = super().readline()
            if b"content" in line:
                reached.set()
            if not line:
                self.seek(0)
                return super().readline()
            return line

        def close(self):
            closed.set()
            super().close()

    frame = json.dumps({"choices": [{"delta": {"reasoning_content": "비공개"}, "finish_reason": None}]})

    def reply(*_):
        return Slow(f"data: {frame}\n\n".encode())

    from threading import Thread
    result = []
    worker = Thread(target=lambda: result.extend(ask(reply, "1")))
    worker.start()
    assert reached.wait(5)
    url = f"{ask.base}/streams/{'1'*32}"
    assert ask.client.delete(url).status_code == 204
    worker.join(5)
    assert not worker.is_alive() and closed.is_set()
    assert result[-1][1] == "failure" and result[-1][2]["status"] == 499
    assert not ask.client.get(ask.base).json()["rows"][0].get("proposal")
    assert ask.client.delete(f"{ask.base}/streams/{'9'*32}").status_code == 204


def test_cancel_during_a_request_without_streaming_discards_the_late_answer(ask):
    def reply(req, _):
        assert ask.client.delete(f"{ask.base}/streams/{'1'*32}").status_code == 204
        body = BytesIO(json.dumps({"choices": [{"message": {"content": ANSWER}, "finish_reason": "stop"}]}).encode())
        body.status, body.headers = 200, {"Content-Type": "application/json"}
        return body
    assert ask(reply, "1")[-1][2]["status"] == 499
    assert not ask.client.get(ask.base).json()["rows"][0].get("proposal")
