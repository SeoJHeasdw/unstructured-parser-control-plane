"""묶음별 접근 범위와 원문 판 검증."""
import json
import os
from io import BytesIO

import pytest
from fastapi import HTTPException

from app import llm
from app.standards import designs, library, recommendation_jobs as jobs
from app.standards.recommendation_context import Context
from tests.test_recommendations import ROOT, draft, seed
from tests.test_recommendation_runner import command, until, create
from tests.test_registration_metrics import harness


def prepare(client):
    store = client.app.state.standards
    design = client.get(ROOT + "/designs/master").json()["design"]
    rev = seed(store, design, 87)
    url = f"{ROOT}/designs/{design}/recommendations"
    with store.session(write=True) as db:
        for n, table in [(86, "ASSET_LOG"), (87, "CHECK_LOG")]:
            data = dict(line=n, system="SYS", schema="DATA", table=table, column="EQ_NO", name="", abbr="")
            db.execute("UPDATE design_rows SET payload=?,search=?,system=?,tbl=?,state=? WHERE line=?",
                       (*designs.fields(data), n))
    ids = []
    for label, table in [("설비", "ASSET_LOG"), ("검사", "CHECK_LOG"), ("제외", "ASSET_LOG")]:
        library.save_folder(store, "자료", label, f"{label} 메모")
        ids.append(library.save(store, "자료", label, label+".txt",
                                f"{table} EQ_NO {label} 순서대로 부여하는 번호".encode())["id"])
    body = {"lines": [86, 87], "revision": rev, "documents": ids[:2]}
    return store, url, body, ids


def test_group_scope_across_all_calls_and_restored_draft(harness):
    client, gateway, _ = harness
    store, url, body, ids = prepare(client)
    for invalid in ({"1": ids}, {"3": []}):
        assert client.post(url+"/preview", json={**body, "group_documents": invalid}).status_code == 422
    preview = client.post(url+"/preview", json=body).json()
    assert [g["documents"] for g in preview["group_scopes"]] == [[ids[0]], [ids[1]]]
    request = draft(client, url, body)
    assert client.post(url, json={**request, "group_documents": {"1": []}}).status_code == 409
    job = client.post(url, json=request).json()["id"]
    path = f"{ROOT}/recommendations/{job}"
    command(client, path)
    assert until(client, path)["counts"] == {"completed": 2}
    assert len(gateway.sent) == 8
    for raw in gateway.sent:
        body = json.loads(raw)
        system, user = body["messages"]
        payload = json.loads(user["content"])
        if "원천" in payload:
            assert "최근 대화" not in payload and '"action"' not in system["content"]
            assert '"search"' in system["content"]
        expression = "컬럼" in payload and "사전" not in payload
        assert body["temperature"] == (0.3 if expression else 0)
        data = json.dumps(payload, ensure_ascii=False)
        assert "제외" not in data and "표본 제외" not in data
        assert ("ASSET_LOG" in data) != ("CHECK_LOG" in data)
        local, foreign = ("설비", "검사") if "ASSET_LOG" in data else ("검사", "설비")
        assert local+".txt" in data and foreign+".txt" not in data and foreign+" 메모" not in data
        if "근거" in payload:
            assert local+" 순서대로" in data and foreign+" 순서대로" not in data
    context = Context(store, job, 1)
    assert context.inspect_table(86)[0]["column"] == "EQ_NO"
    with store.session() as db:
        foreign = db.execute("SELECT id FROM passages WHERE source=?", (ids[1],)).fetchone()[0]
    for call in (lambda: context.inspect_table(87), lambda: context.search_documents(87, []),
                 lambda: context.read_passage(foreign), lambda: context.read_sheet(ids[1], "표", 1, 2)):
        with pytest.raises(HTTPException):
            call()
    assert "검사" not in str(context.list_folders())
    result = client.get(path+"/rows/86").json()
    candidate = result["proposal"]["standard"][0]
    assert candidate["target"]["source"] == ids[0] and candidate["target"]["digest"]
    assert "target" not in result["proposal"]["nonstandard"][0]
    jobs.checked_proposal(store, job, 86)
    file = store.library / "자료" / "설비" / "설비.txt"
    stat = file.stat()
    file.write_bytes(file.read_bytes().replace(b"ASSET", b"OTHER"))
    os.utime(file, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(HTTPException) as exc:
        jobs.checked_proposal(store, job, 86)
    assert exc.value.status_code == 409
    assert client.get(path+"/rows/86").json()["proposal"] is None
    assert client.get(path+"/rows/87").json()["state"] == "completed"
    library.sync(store)
    assert client.get(path+"/rows/86").json()["state"] == "stale"



def test_legacy_draft_start_narrows_scope_and_keeps_input(harness):
    client, gateway, _ = harness
    store, url, body, ids = prepare(client)
    job = client.post(url, json=draft(client, url, body)).json()["id"]
    with store.session(write=True) as db:
        db.execute("UPDATE recommend_jobs SET scope=json_remove(scope,'$.group_digest','$.search_rules')")
        db.execute("UPDATE recommend_groups SET documents=?", (json.dumps(ids[:2]),))
    path = f"{ROOT}/recommendations/{job}"
    command(client, path)
    result = until(client, path)
    assert [g["documents"] for g in result["group_scopes"]] == [[ids[0]], [ids[1]]]
    assert len(gateway.sent) == 8 and client.get(path+"/rows").json()["rows"][0]["line"] == 86


def test_override_no_documents_and_tool_guard(harness, monkeypatch):
    client, gateway, _ = harness
    _, url, body, ids = prepare(client)
    body["group_documents"] = {"1": [], "2": [ids[1]]}
    path = f"{ROOT}/recommendations/" + str(client.post(url, json=draft(client, url, body)).json()["id"])

    def send(req, **kwargs):
        stream = gateway(req, **kwargs)
        if "원천" in json.loads(json.loads(req.data)["messages"][1]["content"]):
            return reply({"search": [{"line": 86, "queries": ["설비", "설비"]}, {"line": 999, "queries": ["외부"]}],
                          "lines": [999], "documents": ids, "instruction": "허용 밖 명령"})
        return stream

    monkeypatch.setattr(llm.request, "urlopen", send)
    command(client, path)
    job = until(client, path)
    assert job["with_evidence"] == 1 and len(gateway.sent) == 7
    assert client.get(path+"/rows/86").json()["proposal"]["nonstandard"][0]["basis"] == "원천 정보 기반 추정"
    assert client.get(path+"/rows/87").json()["proposal"]["queries"] == []
    for req in gateway.sent:
        text = json.dumps(json.loads(req), ensure_ascii=False)
        assert "외부" not in text and "허용 밖 명령" not in text and "설비.txt" not in text


def reply(data):
    body = {"choices": [{"message": {"content": json.dumps(data)}, "finish_reason": "stop"}]}
    stream = BytesIO(json.dumps(body).encode())
    stream.status = 200
    return stream


@pytest.mark.parametrize("valid", [True, False])
def test_review_revalidates_revision_and_preserves_first_candidate(harness, monkeypatch, valid):
    client, gateway, _ = harness
    url = create(client)

    def send(req, **kwargs):
        payload = json.loads(json.loads(req.data)["messages"][1]["content"])
        if "후보" in payload:
            return reply({"note": "원천과 비교", "standard": [{"name": "장치 번호", "definition": "번호",
                          "id": payload["근거"][0]["id"] if valid else 999, "quote": "순서대로 부여하는 번호"}]})
        return gateway(req, **kwargs)

    monkeypatch.setattr(llm.request, "urlopen", send)
    command(client, url)
    until(client, url, "completed" if valid else "partial")
    result = client.get(url+"/rows/1").json()
    first = result["steps"][0]["result"]["standard"][0]
    candidate = result["proposal"]["standard"][0]
    assert first["name"] == "설비 번호"
    assert candidate["name"] == ("장치 번호" if valid else "설비 번호")
    assert candidate["target"]["digest"] == first["target"]["digest"]
    if not valid:
        assert result["state"] == "needs_review" and result["proposal"]["errors"]["review"]
        with pytest.raises(HTTPException):
            jobs.checked_proposal(client.app.state.standards, 1, 1)


def test_scoped_sheet_dictionary_and_search(harness, publish_standard):
    client, _, _ = harness
    publish_standard(client, "words", "단어\t약어\t동의어\n설비\tITEM\t장비")
    store = client.app.state.standards
    design = client.get(ROOT + "/designs/master").json()["design"]
    revision = seed(store, design)
    url = f"{ROOT}/designs/{design}/recommendations"
    text = "항목,설명\nITEM_00001,장비 번호\n" + "기타,단서\n"*6
    sheet = library.save(store, "업무", "", "표.csv", text.encode())["id"]
    files = [library.save(store, "업무", "", f"{i}.txt", text.encode())["id"]
             for i, text in enumerate(["ORDER_LOG 단서", "장비", "설비", "정비", "ITEM_00001 인터뷰"])]
    body = dict(revision=revision, lines=[1], documents=[sheet, *files], prompt="정비")
    job = client.post(url, json=draft(client, url, body)).json()["id"]
    ctx = Context(store, job, 1)
    assert ctx.lookup_dictionary("words", "ITEM")["items"][0][0] == "설비"
    hits = ctx.search_documents(1, [])
    assert {h["source"] for h in hits} == set(files + [sheet])
    assert hits[0]["reason"] == "컬럼" and hits[1]["reason"] == "컬럼"
    name = next(h["location"].split(" · ")[0] for h in hits if h["source"] == sheet)
    assert ctx.read_sheet(sheet, name, 7, 1)[0]["unit"] == "passage"
    left = ctx.remaining
    assert ctx.search_documents(1, []) == hits and ctx.remaining == left
    ctx.remaining = 1
    with pytest.raises(HTTPException):
        ctx.inspect_table(1)


def test_changed_file_during_plan_only_stales_its_group(harness, monkeypatch):
    client, gateway, _ = harness
    store, url, body, _ = prepare(client)
    path = f"{ROOT}/recommendations/" + str(client.post(url, json=draft(client, url, body)).json()["id"])

    def replace(req, **kwargs):
        stream = gateway(req, **kwargs)
        data = json.loads(json.loads(req.data)["messages"][1]["content"])
        if "원천" in data and "ASSET_LOG" in str(data):
            (store.library / "자료" / "설비" / "설비.txt").write_bytes(b"changed")
        return stream

    monkeypatch.setattr(llm.request, "urlopen", replace)
    command(client, path)
    assert until(client, path, "partial")["counts"] == {"stale": 1, "completed": 1}
    assert len(gateway.sent) == 5
    assert len(Context(store, 1, 2).compare_candidates(87)) == 2


def test_selection_rejects_cross_group_citation(harness, monkeypatch):
    client, gateway, _ = harness
    store, url, body, ids = prepare(client)
    path = f"{ROOT}/recommendations/" + str(client.post(url, json=draft(client, url, body)).json()["id"])
    with store.session() as db:
        foreign = db.execute("SELECT id FROM passages WHERE source=?", (ids[1],)).fetchone()[0]

    def send(req, **kwargs):
        payload = json.loads(json.loads(req.data)["messages"][1]["content"])
        if "사전" in payload and "후보" not in payload and "ASSET_LOG" in str(payload):
            return reply({"terms": [{"name": "장비 번호", "definition": "번호", "id": foreign,
                                     "quote": "순서대로 부여하는 번호"}]})
        return gateway(req, **kwargs)

    monkeypatch.setattr(llm.request, "urlopen", send)
    command(client, path)
    assert until(client, path, "partial")["counts"] == {"completed": 1, "needs_review": 1}
    result = client.get(path+"/rows/86").json()["proposal"]
    assert not result["standard"] and result["errors"]["standard"] and result["nonstandard"]


def test_policy_uses_evidence_and_review_feedback_without_extra_calls(harness, monkeypatch):
    from urllib.error import HTTPError

    client, gateway, _ = harness
    url = create(client)
    gateway.fault = "citation"
    rejected = []

    def send(req, **kwargs):
        body = json.loads(req.data)
        if body["temperature"] and not rejected:
            rejected.append(body)
            raise HTTPError(req.full_url, 400, "unknown option", {}, None)
        return gateway(req, **kwargs)

    monkeypatch.setattr(llm.request, "urlopen", send)
    command(client, url)
    job = until(client, url, "partial")
    plan, standard, expression, review = map(json.loads, gateway.sent)
    assert [b["temperature"] for b in (plan, standard, expression, review)] == [0, 0, 0.1, 0]
    assert rejected == [{**expression, **llm.NO_THINKING[0]}]
    assert job["usage"]["attempts"] == 5
    assert "컬럼 직접 일치가 없다" in standard["messages"][0]["content"]
    assert "검증된 표준 후보가 없다" in review["messages"][0]["content"]
    assert "없는 인용" not in str(review)
    assert not json.loads(review["messages"][1]["content"])["후보"]["standard"]


def test_policy_is_frozen_at_preview_and_start(harness, monkeypatch):
    from app.standards import registration_prompts as prompts

    client, gateway, _ = harness
    _, url, body, _ = prepare(client)
    request = draft(client, url, body)
    with monkeypatch.context() as change:
        change.setitem(prompts.GUIDANCE, "empty", "다른 규칙")
        assert client.post(url, json=request).status_code == 409
    job = client.post(url, json=request).json()["id"]
    path = f"{ROOT}/recommendations/{job}"
    monkeypatch.setitem(prompts.EXPRESSION_TEMPERATURE, "supported", 0.2)
    assert client.post(path+"/start", json={"job_revision": 1, "request_key": "start"}).status_code == 409
    assert not gateway.sent


def test_previous_prompt_revision_keeps_original_requests(harness):
    client, gateway, _ = harness
    store, url, body, _ = prepare(client)
    body.update(prompt="기존 작업 기준", lines=[86])
    job = client.post(url, json=draft(client, url, body)).json()["id"]
    with store.session(write=True) as db:
        db.execute("""UPDATE recommend_jobs SET scope=json_set(scope,'$.search_rules',?),
                      input_versions=json_set(json_remove(input_versions,'$.agent'),'$.templates',?) WHERE id=?""",
                   ("a1031e0604a3846bbe2e62e799d2c6083d49c508c22f06ab33b508d538653a3d",
                    "8abc4cfb6356b01e759c3c08bf3664e56892c6a79d5f01f14343edca4af87392", job))
    path = f"{ROOT}/recommendations/{job}"
    command(client, path)
    until(client, path)
    plan, *rows = map(json.loads, gateway.sent)
    assert len(rows) == 3 and '"action"' in plan["messages"][0]["content"]
    assert all(b["temperature"] == 0 for b in rows)
    assert all("기존 작업 기준" in b["messages"][0]["content"] for b in rows)
    assert jobs.checked_proposal(store, job, 86)["standard"]


def test_existing_candidate_prompt_version_keeps_its_original_rules(harness):
    from app.standards import recommendations, register

    client, gateway, _ = harness
    store, url, body, _ = prepare(client)
    job = client.post(url, json=draft(client, url, body)).json()["id"]
    with store.session(write=True) as db:
        item = jobs.get(db, job)
        current = json.loads(item["input_versions"])
        assert current["agent"] == 3
        older = recommendations.versions_for(store, db, current["documents"], current["model"],
                                             json.loads(item["scope"])["prompt"], agent=2)
        assert older["templates"] != current["templates"]
        db.execute("UPDATE recommend_jobs SET input_versions=? WHERE id=?", (json.dumps(older), job))
    assert not Context(store, job, 1).finish.refine_candidates
    path = f"{ROOT}/recommendations/{job}"
    command(client, path)
    assert until(client, path)["counts"] == {"completed": 2}
    for request in gateway.sent:
        system = json.loads(request)["messages"][0]["content"]
        assert register.SPACING not in system and register.NEW_TERMS not in system
