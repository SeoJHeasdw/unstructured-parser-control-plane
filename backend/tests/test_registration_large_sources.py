"""대형 합성 통합문서와 복수 파일을 함께 고른 용어 추천."""
import json

from app.standards import library
from app.standards.xlsx import workbook
from tests.test_recommendation_runner import command, until
from tests.test_recommendations import ROOT, draft, seed
from tests.test_registration_metrics import harness


def test_last_row_of_large_sheet_across_multiple_files(harness):
    client, gateway, _ = harness
    store = client.app.state.standards
    design = client.get(ROOT + "/designs/master").json()["design"]
    rev = seed(store, design)
    url = f"{ROOT}/designs/{design}/recommendations"
    headings = ["테이블", "컬럼", *[f"속성{i}" for i in range(9)], "업무 설명"]
    rows = [["OTHER_LOG", f"FIELD_{i:05}", *range(9), "다른 행 설명"] for i in range(49999)]
    rows.append(["ORDER_LOG", "ITEM_00001", *range(9), "순서대로 부여하는 번호"])
    data = workbook([("원천 정의", headings, rows)])
    sheet = library.save(store, "합성 업무", "큰 폴더", "업무 정의.xlsx", data)["id"]
    other = library.save(store, "합성 업무", "", "인터뷰.txt", b"ITEM_00001")["id"]
    body = dict(lines=[1], revision=rev)
    preview = client.post(url+"/preview", json=body).json()
    assert set(preview["documents"]) == {sheet, other}
    path = f"{ROOT}/recommendations/" + str(client.post(url, json=draft(client, url, body)).json()["id"])
    command(client, path)
    until(client, path, timeout=30)
    assert len(gateway.sent) == 4
    for raw in gateway.sent:
        system, user = json.loads(raw)["messages"]
        assert len(system["content"].encode()) + len(user["content"].encode()) <= 32768
        if "근거" in (payload := json.loads(user["content"])):
            first = payload["근거"][0]
            assert "다른 행 설명" not in str(payload)
            assert first["위치"] == "원천 정의 · 50001~50001행"
            assert "업무 설명" in first["text"] and "순서대로 부여하는 번호" in first["text"]
            assert any("인터뷰.txt" in r["자료"] for r in payload["근거"])
    result = client.get(path+"/rows/1").json()["proposal"]
    assert result["nonstandard"][0]["target"]["source"] == sheet


def test_folder_map_does_not_consume_the_whole_plan(harness):
    client, gateway, _ = harness
    store = client.app.state.standards
    design = client.get(ROOT + "/designs/master").json()["design"]
    revision = seed(store, design)
    url = f"{ROOT}/designs/{design}/recommendations"
    library.save_folder(store, "자료", "한글 경로", "설명" * 190)
    docs = [library.save(store, "자료", "한글 경로", f"자료 {i}.txt",
                         ("표현" * 380 + " ITEM_00001 순서대로 부여하는 번호").encode())["id"] for i in range(60)]
    body = dict(lines=[1], documents=docs, revision=revision, prompt="원천을 대조")
    path = f"{ROOT}/recommendations/" + str(client.post(url, json=draft(client, url, body)).json()["id"])
    command(client, path)
    until(client, path)
    assert len(gateway.sent) == 4
    for raw in gateway.sent:
        system, user = json.loads(raw)["messages"]
        assert len(system["content"].encode()) + len(user["content"].encode()) <= 32768
        payload = json.loads(user["content"])
        assert payload["기본 지시"] == body["prompt"]
        if "원천" in payload:
            assert [f["id"] for f in payload["선택 자료"]] == docs


def test_sheet_mcp_and_cli_page_only_visible_registered_rows(harness, monkeypatch, capsys):
    import sys
    from app.standards import mcp

    client, gateway, _ = harness
    store = client.app.state.standards
    binary = workbook([("점검 기록", ["식별자", "메모"], [[f"ROW_{i:02}", "설명" * 320] for i in range(15)])])
    source = library.save(store, "자료", "", "한글 공백.xlsx", binary)["id"]
    monkeypatch.setattr(mcp, "api", lambda path: client.get(ROOT+"/"+path).json())
    args = {"source": str(source), "sheet": "점검 기록", "first": "3", "count": "4"}
    first = mcp.call("sheet", args)
    assert "ROW_01" in first and "ROW_00" not in first and len(first) <= 2200 and "after=" in first
    second = mcp.call("sheet", {**args, "after": first.rsplit("after=", 1)[1]})
    assert "ROW_04" in second and "ROW_05" not in second and "ROW_01" not in second
    monkeypatch.setattr(sys, "argv", ["mcp.py", "sheet", "--source", str(source), "--sheet", "점검 기록", "--first", "3"])
    mcp.cli()
    assert "ROW_01" in capsys.readouterr().out
    for bad in ({"source": "../x"}, {"count": "13"}, {"first": "-1"}, {"cmd": "dir"}):
        result = mcp.respond({"id": 1, "method": "tools/call", "params": {"name": "sheet", "arguments": {**args, **bad}}})
        assert result["result"]["isError"]
    assert not gateway.sent


def test_chat_profiles_have_independent_options_and_cache(harness, monkeypatch):
    from urllib.error import HTTPError
    from app import llm

    client, _, _ = harness
    sent = []

    def gateway(req, **kwargs):
        from io import BytesIO
        body = json.loads(req.data)
        sent.append(body)
        if body.get("reasoning_effort") == "low" and "chat_template_kwargs" in body:
            raise HTTPError(req.full_url, 422, "unsupported", {}, None)
        message = {"content": [{"type": "text", "text": "완료"}], **({"reasoning_content": "생략"} if body.get("reasoning_effort") == "low" else {})}
        stream = BytesIO(json.dumps({"choices": [{"message": message, "finish_reason": "stop"}]}).encode())
        stream.status = 200
        return stream

    monkeypatch.setattr(llm.request, "urlopen", gateway)
    url = "/api/models/primary"
    body = dict(base_url="https://synthetic.invalid/v1", model_id="alias", reasoning="low")
    assert client.put(url, json={**body, "reasoning": "unknown"}).status_code == 400
    assert client.post("/api/models/draft/test", json={**body, "kind": "chat", "key": "primary"}).json()["ok"]
    assert sent[0]["chat_template_kwargs"]["clear_thinking"] and len(sent) == 2
    assert client.put(url, json=body).json()["connections"][0]["reasoning"] == "low"
    revision = client.app.state.standards_model_revision()
    assert client.app.state.standards_chat()("질문", "{}") == "완료"
    assert len(sent) == 3 and sent[-1]["reasoning_effort"] == "low" and sent[-1]["max_tokens"] == 32768
    assert "chat_template_kwargs" not in sent[-1] and "tools" not in sent[-1]
    client.put(url, json={**body, "reasoning": "template"}).raise_for_status()
    assert client.app.state.standards_model_revision() != revision
    assert client.app.state.standards_chat()("질문", "{}") == "완료"
    assert sent[-1]["max_tokens"] == 1536 and sent[-1]["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in sent[-1]
    client.put(url, json={**body, "reasoning": "auto"}).raise_for_status()
    client.app.state.standards_chat()("질문", "{}")
    assert sent[-1]["reasoning_effort"] == "none"


def test_context_budget_refuses_incomplete_required_input(harness, monkeypatch):
    from tests.test_recommendation_runner import create

    client, gateway, _ = harness
    monkeypatch.setenv("DOCOPS_STANDARDS_INPUT_BYTES", "200")
    url = create(client)
    command(client, url)
    assert until(client, url, "partial")["retryable"][0]["reason"] == "context_limit"
    assert not gateway.sent


def test_cut_or_unexpected_tool_replies_do_not_advance(harness, monkeypatch):
    from io import BytesIO
    from app import llm
    from tests.test_recommendation_runner import create

    client, _, _ = harness
    url = create(client)
    messages = iter([*[{"content": "", "reasoning_content": "추론"}] * 2, {"content": '{"search":[]}'},
                     {"content": '{"search":[]}', "tool_calls": [{"name": "shell"}]}])

    def send(req, **kwargs):
        message = next(messages)
        finish = "stop" if "tool_calls" in message else "length"
        stream = BytesIO(json.dumps({"choices": [{"message": message, "finish_reason": finish}]}).encode())
        stream.status = 200
        return stream

    monkeypatch.setattr(llm.request, "urlopen", send)
    command(client, url)
    assert until(client, url, "partial")["retryable"][0]["reason"] == "thinking_only"
    for n in (2, 3):
        command(client, url, "retry", line=0, stage="plan", group_id=1)
        result = until(client, url, "partial")
        assert result["usage"]["attempts"] == n + 1
        assert result["retryable"][0]["reason"] == "incomplete_reply"


def test_split_plan_and_preserve_cited_passages(monkeypatch):
    from app.standards import recommendations, registration_budget

    rows = [dict(line=i, system="S", schema="A", area="", table="ORDERS", column=f"FIELD_{i}",
                 name="", korean="긴 설명" * 35) for i in range(100)]
    assert len(recommendations._partition(rows)) > 1
    assert all(r["group_id"] > 0 for r in rows)
    evidence = [{"id": i, "text": str(i) * 650} for i in range(1, 9)]
    data = {"근거": evidence, "컬럼": {"컬럼": "FIELD_1"}, "추가 지시": "유지",
            "후보": {"standard": [{"name": "값", "target": {"passage": 8}}], "nonstandard": []}}
    monkeypatch.setenv("DOCOPS_STANDARDS_INPUT_BYTES", "1800")
    result = registration_budget.fit("검토", data)
    assert [h["id"] for h in result["근거"]] == [1, 8]
    assert len(data["근거"]) == 8 and result["추가 지시"] == "유지"
    assert registration_budget.size(result) + len("검토".encode()) <= 1800


def test_long_cell_preserves_origin_and_index_invalidation(harness):
    from app.standards import evidence

    client, _, _ = harness
    store = client.app.state.standards
    data = workbook([("등록", ["테이블", "컬럼", "설명"], [
        ["DEMO_LOG", "ITEM_CODE", "가" * 2000 + "마지막 설명"],
        ["OTHER_LOG", "ITEM_CODE", "다른 열"]])])
    source = library.save(store, "합성", "", "원천.xlsx", data)["id"]
    with store.session(write=True) as db:
        hits = evidence.ranked(db, [source], {"column": "ITEM_CODE", "table": "DEMO_LOG"},
                               ["item_code", "demo_log"], ["마지막"])
        assert hits[0]["location"] == "등록 · 2~2행" and "마지막 설명" in hits[0]["body"]
        assert "다른 열" not in hits[0]["body"] and all(len(h["body"]) <= 800 for h in hits)
        before = evidence.index_version(db, source)
        db.execute("UPDATE passages SET body='다시 대조' WHERE id=?", (hits[0]["id"],))
        assert evidence.index_version(db, source) != before
    library.sync(store)
    with store.session() as db:
        assert db.execute("SELECT 1 FROM passage_indexes WHERE source=?", (source,)).fetchone()
        assert evidence.index_version(db, source) != before
