"""게이트웨이가 잠깐 흔들려도 등록 도우미의 요청 방식이 굳지 않고, 중지와 실패 까닭이 제대로 전달된다."""
from http.client import RemoteDisconnected
from io import BytesIO
import json
from threading import Event
from urllib import error

import pytest

from app import llm
from tests.test_registration_metrics import harness, work  # noqa: F401
from tests.test_registration_stream import events, of, stream
from tests.test_standards_register import setup

ANSWER = '{"standard":[],"nonstandard":[{"name":"장비 번호","definition":"설명"}],"note":""}'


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

    def run(reply, key):
        def send(req, **_):
            sent.append(json.loads(req.data))
            return reply(req, len(sent))
        monkeypatch.setattr(llm.request, "urlopen", send)
        body = dict(version=1, compact=True, stream_key=key*32)
        return events(client.post(base+"/rows/1/suggest", json=body).text)
    run.client, run.base, run.sent, run.reports = client, base, sent, reports
    return run


def quiet(body):
    return body.get("reasoning_effort") == "none"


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
    frames = ask(lambda _, n: thinking() if n == 1 else stream([ANSWER]), "1")
    stages = of(frames, "stage")
    assert stages.index("thinking") < stages.index("retry_thinking") and "retry_output" not in stages
    assert [b["max_tokens"] for b in ask.sent] == [4096, 8192] and all(b["stream"] for b in ask.sent)
    assert of(frames, "draft") == [{"kind": "nonstandard", "name": "장비 번호"}]
    assert "비공개" not in json.dumps(frames, ensure_ascii=False)


def test_an_answer_cut_short_is_told_apart_and_its_drafts_are_sent_again(ask):
    frames = ask(lambda _, n: stream([ANSWER], "length" if n == 1 else "stop"), "1")
    stages = of(frames, "stage")
    assert "retry_output" in stages and "retry_thinking" not in stages
    assert len(of(frames, "draft")) == 2


def test_a_model_known_to_reason_gets_the_larger_limit_from_the_start(ask):
    frames = ask(lambda *_: thinking(), "1")
    assert frames[-1][1] == "failure" and "추론" in frames[-1][2]["message"]
    ask(lambda *_: thinking(), "2")
    assert [b["max_tokens"] for b in ask.sent] == [4096, 8192, 8192]
    plain = BytesIO(json.dumps({"choices": [{"message": {"content": ANSWER}, "finish_reason": "stop"}]}).encode())
    plain.status = 200
    ask(lambda *_: plain, "3")
    ask(lambda *_: stream([ANSWER]), "4")
    assert ask.sent[-1]["max_tokens"] == 4096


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
