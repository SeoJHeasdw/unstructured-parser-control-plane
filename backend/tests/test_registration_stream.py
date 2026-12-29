"""합성 게이트웨이로 등록 SSE의 미검증 답변, 전송 복구와 대량 작업을 확인한다."""
import asyncio
from io import BytesIO
import json
from urllib import error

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


def stream(parts, finish="stop", thought="비공개 추론"):
    chunks = [*[{"reasoning_content": thought}][:bool(thought)], *[{"content": text} for text in parts], {}]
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
        if "원천" in json.loads(body["messages"][1]["content"]):
            assert body["stream"] and '"say"' in body["messages"][0]["content"]
            return gateway(req, **kwargs)
        assert body["stream"]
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
    checked = json.dumps([f for f in frames if f[1] != "thinking"], ensure_ascii=False)
    assert "비공개" not in checked and "숨김" not in checked and "".join(f["text"] for f in of(frames, "thinking")) == "비공개 추론숨김"
    assert "".join(v for _, k, v in frames if k == "delta") == "설비의 번호"
    assert [v for _, k, v in frames if k == "stage"][:6] == ["load", "plan", "waiting", "search", "question", "waiting"]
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
    assert frames[-1][1] == "result" and "target" not in frames[-1][2]["standard"][0]
    assert client.get(base).json()["rows"][0]["proposal"] == frames[-1][2]
    assert client.post(base+"/agent", json=dict(lines=[1], message="질문", connection="other")).status_code == 422


def of(frames, kind):
    return [value for _, name, value in frames if name == kind]


def test_opening_line_is_an_intention_not_a_claim(harness, publish_standard, monkeypatch):
    client, gateway, _ = harness
    design, doc, _ = setup(client, publish_standard)
    base = work(client, design, [1], [doc])
    said = ["1행의 뜻을 업무 자료에서 ", "찾아보겠습니다."]

    prompts = []

    def send(req, **kwargs):
        body = json.loads(req.data)
        prompts.append(body["messages"][0]["content"])
        if not body.get("stream"):
            return gateway(req, **kwargs)
        if "원천" not in json.loads(body["messages"][1]["content"]):
            return stream(['{"answer":"순번입니다.","id":2,"quote":"순서대로 부여하는 번호"}'])
        return stream(['{"say":"', *said, '","action":"answer","li', 'nes":[1]}'])

    monkeypatch.setattr(llm.request, "urlopen", send)
    frames = events(client.post(base+"/agent", json=dict(message="근거는?", lines=[1], stream_key="1"*32)).text)
    kinds = [name for _, name, _ in frames]
    assert of(frames, "say") == ["1행의 뜻을 업무 자료에서 찾아보겠습니다."] and kinds.index("say") < kinds.index("found")
    evidence, = of(frames, "found")
    assert evidence["kind"] == "evidence" and evidence["total"] == len(evidence["items"]) == 1
    assert evidence["items"][0]["source"] == doc and "EQNO는 설비 자산을" in evidence["items"][0]["text"]
    said[:] = ["1행은 설비 자산 ", "번호입니다."]
    frames = events(client.post(base+"/agent", json=dict(message="근거는?", lines=[1], stream_key="2"*32)).text)
    assert not of(frames, "say") and frames[-1][1] == "result"
    client.post(base+"/agent", json=dict(message="근거는?", lines=[1]))
    assert '"say"' in prompts[0] and '"say"' not in prompts[-1]


def test_facts_and_draft_names_arrive_before_the_checked_proposal(harness, publish_standard, monkeypatch):
    client, _, _ = harness
    design, doc, _ = setup(client, publish_standard, "MNT\tEQUIPMENT\tEQUIP_NO\t")
    base = work(client, design, [1], [doc])
    good = '{"name":"설비 자산 번호","definition":"표준 \\"name\\":\\"속임\\"","id":1,"quote":"순서대로 부여하는 번호","reason":""}'
    fake = '{"name":"가짜 번호","definition":"설명","id":1,"quote":"없는 인용"}'
    parts = ['{"standard":[', good[:12], good[12:], ","+fake, '],"nonstandard":[{"name":"장비 ', '번호","definition":"설명"}],"note":"확인"}']
    monkeypatch.setattr(llm.request, "urlopen", lambda req, **_: stream(parts))
    body = dict(version=1, compact=True, stream_key="3"*32)
    response = client.post(base+"/rows/1/suggest", json=body)
    frames = events(response.text)
    assert [f["kind"] for f in of(frames, "found")] == ["evidence", "dictionary"]
    assert of(frames, "found")[0]["items"][0]["location"] and of(frames, "found")[1]["total"]
    assert of(frames, "draft") == [{"kind": "standard", "name": "설비 자산 번호"}, {"kind": "standard", "name": "가짜 번호"},
                                   {"kind": "nonstandard", "name": "장비 번호"}]
    assert "없는 인용" not in response.text
    result = frames[-1][2]
    assert not result["standard"] and [c["name"] for c in result["nonstandard"]] == ["설비 자산 번호", "장비 번호"]
    assert result["nonstandard"][0]["citation"] and "citation" not in result["nonstandard"][1]


@pytest.mark.parametrize("refusal", ["rejected", "empty"])
def test_a_gateway_without_streaming_is_asked_once_more_and_remembered(harness, publish_standard, monkeypatch, refusal):
    client, _, _ = harness
    design, doc, _ = setup(client, publish_standard)
    base = work(client, design, [1], [doc])
    streamed = []

    def send(req, **kwargs):
        body = json.loads(req.data)
        streamed.append(bool(body.get("stream")))
        if body.get("stream"):
            if refusal == "rejected":
                raise error.HTTPError(req.full_url, 400, "stream unsupported", {}, None)
            return empty()
        content = '{"standard":[],"nonstandard":[{"name":"장비 번호","definition":"설명"}],"note":""}'
        reply = BytesIO(json.dumps({"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}).encode())
        reply.status = 200
        return reply

    def empty():
        reply = BytesIO(b": ping\n\n")
        reply.status, reply.headers = 200, {"Content-Type": "text/event-stream"}
        return reply

    monkeypatch.setattr(llm.request, "urlopen", send)
    for key in "4567":
        frames = events(client.post(base+"/rows/1/suggest", json=dict(version=1, compact=True, stream_key=key*32)).text)
        assert frames[-1][1] == "result" and frames[-1][2]["nonstandard"]
    assert streamed[-2:] == [False, False] and sum(streamed) == 3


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


def test_replacing_both_linked_documents_and_retrying_thinking_only(harness, publish_standard, monkeypatch):
    from app.standards import library
    client, _, reports = harness
    store = client.app.state.standards
    design, doc, _ = setup(client, publish_standard)
    second = library.save(store, "합성", "", "이전.txt", "EQNO 제외할 문장".encode())["id"]
    third = library.save(store, "합성", "", "교체.txt", "자산 관리 대상만 구분하는 번호".encode())["id"]
    rid = client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": [1]}).json()["id"]
    base = f"{ROOT}/registrations/{rid}"
    assert set(client.get(base).json()["documents"]) == {doc, second}
    config = dict(documents=[third], prompt="자산 관리 기준")
    assert client.put(base, json=config).json()["documents"] == [third]
    sent = []

    def send(req, **kwargs):
        body = json.loads(req.data)
        sent.append(body)
        data = json.loads(body["messages"][1]["content"])
        if len(sent) == 1:
            message = {"content": "", "reasoning_content": "비공개 추론"}
        else:
            standard = {"name": "자산번호", "definition": "대상을 구분하는 번호", "quote": "관리 대상만 구분하는 번호",
                        "id": data["근거"][0]["id"], "english": "Wrong", "abbr": "BAD"}
            result = {"standard": [standard, {**standard, "name": "제외", "quote": "순서대로 부여하는 번호"}],
                      "nonstandard": [{"name": "관리 번호", "definition": "관리용 번호", "abbr": "BAD"}], "note": "대조 완료"}
            message = {"content": json.dumps(result)}
        reply = BytesIO(json.dumps({"choices": [{"message": message, "finish_reason": "stop"}]}).encode())
        reply.status = 200
        return reply

    monkeypatch.setattr(llm.request, "urlopen", send)
    result = client.post(base+"/agent", json=dict(compact=True, initial=True, lines=[1], message="추천"))
    assert result.json()["lines"] == [1] and not sent
    response = client.post(base+"/rows/1/suggest", json=dict(compact=True, version=1, stream_key="e"*32))
    assert "비공개" not in response.text
    frames = events(response.text)
    assert [(b["max_tokens"], b["reasoning_effort"]) for b in sent] == [(32768, "none"), (32768, "low")]
    for body in sent:
        system, user = body["messages"]
        assert '"english"' not in system["content"] and '"abbr"' not in system["content"]
        assert "제외할 문장" not in user["content"] and "순서대로" not in user["content"]
        assert "자산 관리 대상" in user["content"]
    assert frames[-1][1] == "result"
    result = frames[-1][2]
    assert not result["standard"]
    candidate, other = result["nonstandard"]
    assert candidate["target"]["source"] == third and not other["draft_fields"]
    assert client.get(base).json()["rows"][0]["name"] == ""
    assert len(reports[-1]["calls"][0]["attempts"]) == 2
    choice = dict(line=1, version=1, name=candidate["name"], origin="nonstandard", target=candidate["target"],
                  definition=candidate["definition"], context=result["context"])
    saved = client.post(base+"/rows/1/choose", json=choice).json()
    assert (saved["english"], saved["abbr"], saved["origins"]["english"]) == ("Asset Number", "AST_NO", "words")
    assert len(sent) == 2
    client.put(base, json={**config, "documents": []}).raise_for_status()
    assert client.post(base+"/rows/1/choose", json={**choice, "version": 2}).status_code == 409


def test_compact_without_documents_keeps_dictionary_separate(harness, publish_standard):
    client, _, _ = harness
    design, _, _ = setup(client, publish_standard, "MNT\tEQUIPMENT\tEQUIP_NO\t", origin="")
    base = work(client, design, [1], [])
    calls = []

    def chat(prompt, data, **options):
        calls.append(json.loads(data))
        return json.dumps({"standard": [{"name": "위조 번호", "id": 1, "quote": "없는 근거", "definition": "설명"}],
                           "nonstandard": [{"name": "설비 번호", "definition": "기존 용어"},
                                           {"name": "현장 번호", "definition": "업무용 번호"}], "note": "추정"})

    client.app.state.standards_chat = lambda: chat
    url = base + "/rows/1"
    proposal = client.post(url+"/suggest", json={"compact": True, "version": 1}).json()
    assert len(calls) == 1 and calls[0]["근거"] == [] and calls[0]["사전"]["용어"]
    assert [c["name"] for c in proposal["nonstandard"]] == ["현장 번호"]
    term, = proposal["standard"]
    assert term["name"] == "설비 번호" and "target" not in term and not proposal["dictionary"]
    saved = client.post(url+"/choose", json={**term, "context": proposal["context"], "line": 1, "version": 1}).json()
    assert saved["basis"] == "AI 표준 용어 추천" and saved["origins"]["abbr"] == "term" and not saved["target"]
    assert len(calls) == 1
    client.post(base+"/submit", json={"author": "검토자", "lines": [1], "versions": {"1": saved["version"]},
                                     "context": proposal["context"]}).raise_for_status()
    pending, = client.get(ROOT+"/changes", params={"kind": "terms"}).json()["items"]
    assert pending["after"]["english"] == saved["english"] == "Equipment Number"


def test_compact_bulk_uses_one_request_per_row_and_accounts_for_retries(harness, publish_standard, monkeypatch):
    client, _, _ = harness
    design, _, _ = setup(client, publish_standard, "MNT\tEQUIPMENT\tEQUIP_NO\t\nMNT\tEQUIPMENT\tAST_NO\t")
    path = f"{ROOT}/designs/{design}/recommendations"
    revision = client.get(f"{ROOT}/designs/{design}").json()["design"]["revision"]
    body = draft(client, path, dict(lines=[1, 2], revision=revision, documents=[], compact=True))
    job = client.post(path, json=body).json()
    assert job["estimate"]["logical_calls_before_retries"] == 2
    base = f"{ROOT}/recommendations/{job['id']}"
    requests = []

    def send(req, **kwargs):
        body = json.loads(req.data)
        requests.append(body)
        result = {"standard": [], "nonstandard": [{"name": "현장 번호", "definition": "식별용 번호"}], "note": "참고"}
        message = {"content": "" if len(requests) == 1 else json.dumps(result), "reasoning_content": "추론" if len(requests) == 1 else ""}
        res = BytesIO(json.dumps({"choices": [{"message": message, "finish_reason": "stop"}]}).encode())
        res.status = 200
        return res

    monkeypatch.setattr(llm.request, "urlopen", send)
    command(client, base)
    done = until(client, base)
    assert done["usage"]["attempts"] == len(requests) == 3 and done["usage"]["reserved"] == 0
    assert {b["max_tokens"] for b in requests} == {32768} and "low" in [b["reasoning_effort"] for b in requests]
    detail = client.get(base+"/rows/1").json()
    assert detail["proposal"]["dictionary"][0]["name"] == "설비 번호"
    choice = dict(request_key="select", version=1, candidate_revision=detail["candidate_revision"],
                  origin="dictionary", number=1, values={"definition": "설비를 구분하는 번호"})
    selected = client.post(base+"/rows/1/choose", json=choice).json()
    assert selected["english"] == "Equipment Number" and selected["basis"] == "용어 사전"
    message = {"message": "1행 다시 추천", "lines": [1]}
    plan = client.post(base+"/messages", json=message).json()
    assert plan["estimate"] == 1
    command(client, base, "resuggest", scope_digest=plan["scope_digest"], **message)
    assert until(client, base)["usage"]["attempts"] == 4
    assert client.get(base+"/rows/1").json()["selected"]["name"] == "설비 번호"


def test_final_terms_are_filled_when_the_review_opens(harness, publish_standard):
    client, _, _ = harness
    design, doc, _ = setup(client, publish_standard, "MNT\tEQUIPMENT\tEQNO\t\nMNT\tEQUIPMENT\tEQ_ID\t")
    base = work(client, design, [1, 2], [doc])
    url = base+"/rows/1"
    calls = []

    def chat(prompt, data, **kwargs):
        calls.append(json.loads(data))
        hit = calls[-1]["근거"][0]
        return json.dumps({"definition": "설비 자산을 순서대로 구별하는 번호", "id": hit["id"], "quote": "순서대로 부여하는 번호"})

    client.app.state.standards_chat = lambda: chat
    assert client.post(url+"/finalize", json={"version": 1}).status_code == 422
    row = client.patch(url, json={"field": "name", "value": "장비 고유 번호", "version": 1}).json()
    assert [(p["text"], p["kind"]) for p in row["pieces"]] == [("장비", "unknown"), ("고유", "unknown"), ("번호", "word")]
    blocked = client.post(url+"/finalize", json={"version": 2})
    assert blocked.status_code == 409 and "장비, 고유" in blocked.json()["detail"] and not calls
    client.patch(url, json={"field": "name", "value": "자산 번호", "version": 2}).raise_for_status()
    row = client.post(url+"/finalize", json={"version": 3}).json()
    assert (row["english"], row["abbr"], row["domain"], row["definition"]) == (
        "Asset Number", "AST_NO", "번호 V25", "설비 자산을 순서대로 구별하는 번호")
    assert row["origins"]["definition"] == "ai" and "순서대로" in row["citation"] and not row["notice"]
    assert calls[0]["용어"] == "자산 번호" and [w["단어"] for w in calls[0]["구성 단어"]] == ["자산", "번호"]
    again = client.post(url+"/finalize", json={"version": row["version"]}).json()
    assert again["version"] == row["version"] and len(calls) == 1
    edited = client.patch(url, json={"field": "definition", "value": "직접 쓴 설명", "version": row["version"]}).json()
    kept = client.post(url+"/finalize", json={"version": edited["version"]}).json()
    assert kept["definition"] == "직접 쓴 설명" and len(calls) == 1
    client.app.state.standards_chat = lambda: None
    client.patch(base+"/rows/2", json={"field": "name", "value": "설비 자산 번호", "version": 1}).raise_for_status()
    bare = client.post(base+"/rows/2/finalize", json={"version": 2}).json()
    assert bare["abbr"] == "EQUIP_AST_NO" and "직접 입력" in bare["notice"]
    client.put(base, json={"documents": [], "prompt": "새 지시"}).raise_for_status()
    assert client.post(url+"/finalize", json={"version": kept["version"], "context": "이전"}).status_code == 409


def test_compact_chat_rechecks_the_index_and_repeated_thinking_is_bounded(harness, publish_standard):
    from app.standards import assist, library
    client, _, reports = harness
    store = client.app.state.standards
    design, doc, _ = setup(client, publish_standard)
    base = work(client, design, [1], [doc])
    previous = client.get(base).json()
    calls = []

    def chat(prompt, data, **options):
        calls.append(options["max_tokens"])
        if len(calls) > 1:
            raise assist.ThinkingOnly()
        return json.dumps({"standard": [], "nonstandard": [{"name": "현장 번호", "definition": "구분용 번호"}]})

    client.app.state.standards_chat = lambda: chat
    req = {"lines": [1], "compact": True, "context": previous["context"], "message": "용어 추천해 줘"}
    assert client.post(base+"/agent", json=req).json()["action"] == "suggest"
    assert not calls
    url = base+"/rows/1"
    options = {"version": 1, "compact": True, "context": previous["context"]}
    proposal = client.post(url+"/suggest", json=options).json()
    retry = client.post(url+"/suggest", json=options)
    assert retry.status_code == 422 and "추론만 하고" in retry.json()["detail"]
    assert calls == [32768] * 3
    with store.session() as db:
        path = library.file_of(store, db, doc)
    path.write_text("EQNO 수정된 설명", encoding="utf-8")
    library.sync(store)
    current = client.get(base).json()
    assert current["documents"] == [doc] and current["context"] != previous["context"]
    assert current["rows"][0]["proposal"] == proposal
    assert client.post(base+"/agent", json=req).status_code == 409
    assert client.post(url+"/suggest", json=options).status_code == 409
    assert client.post(url+"/choose", json={**proposal["nonstandard"][0], "line": 1, "version": 1}).status_code == 409
    assert len(calls) == 3
