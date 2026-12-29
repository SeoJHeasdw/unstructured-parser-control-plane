"""대량 추천 후보 검토·원천 반영·신청의 경계와 판 경합."""
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from app.standards import workflow
from tests.test_recommendation_context import prepare
from tests.test_recommendation_runner import command, create, until
from tests.test_recommendations import ROOT, draft
from tests.test_registration_metrics import harness

WORDS = "단어\t약어\t분류어 여부\n설비\tEQ\tN\n장비\tEQM\tN\n번호\tNO\tY"


@pytest.fixture
def words(harness, publish_standard):
    publish_standard(harness[0], "words", WORDS)


def run(client, lines=(86, 87)):
    url = create(client, lines=lines)
    command(client, url)
    until(client, url)
    return url


def choice(client, url, line, **extra):
    detail = client.get(f"{url}/rows/{line}").json()
    applied = detail.get("choice") or {}
    return {"version": applied.get("applied_version", 1), "candidate_revision": detail["candidate_revision"],
            "origin": "nonstandard", "number": 1, "request_key": f"choice-{line}",
            "values": {"abbr": "EQ_NO"}, **extra}


def apply(client, url, line, **extra):
    result = client.post(f"{url}/rows/{line}/choose", json=choice(client, url, line, **extra))
    assert result.status_code == 200, result.text
    return result.json()


def submission(*lines, **extra):
    return {"lines": list(lines), "versions": {str(line): 2 for line in lines}, "author": "합성 담당자",
            "request_key": "submit", **extra}


def test_two_pages_two_terms_and_approval_boundary(harness, publish_standard):
    client, gateway, _ = harness
    publish_standard(client, "words", "단어\t약어\t영문\t분류어 여부\n설비\tEQ\tEquipment\tN\n번호\tNO\tNumber\tY")
    publish_standard(client, "domains", "도메인 그룹\t표준 도메인\n번호\tV25")
    url = create(client, large=True)
    command(client, url)
    until(client, url, timeout=120)
    report = client.get(url+"/conflicts").json()
    assert report["candidates"] == 486 and not report["missing"]
    assert any(g["reasons"] == ["duplicate"] and len(g["lines"]) == 243 for g in report["items"])
    assert client.get(url+"/rows").json()["rows"][-1]["line"] == 185
    assert client.get(url+"/rows?after_line=185").json()["rows"][0]["line"] == 186
    for line in (185, 186):
        result = apply(client, url, line, values={} if line == 185 else {"name": "설비2 번호", "definition": "두 번째 설비 번호"})
        assert result["applied_version"] == 2 and result["abbr"] == ("EQ_NO" if line == 185 else "EQ2_NO") and result["domain"] == "번호 V25"
        detail = client.get(f"{url}/rows/{line}").json()
        assert detail["state"] == "completed" and detail["choice"]["applied_version"] == 2
    assert client.get(ROOT+"/changes").json()["total"] == 0
    body = submission(185, 186)
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: client.post(url+"/submit", json=body), range(2)))
    assert [r.status_code for r in responses] == [200, 200] and responses[0].json() == responses[1].json()
    receipt = responses[0].json()
    assert receipt["count"] == 2 and receipt["rows"] == 2
    assert client.post(url+"/submit", json={**body, "request_key": "other"}).status_code == 409
    assert client.post(url+"/submit", json={**body, "author": "변경"}).status_code == 409
    pending = client.get(ROOT+"/changes", params={"kind": "terms"}).json()["items"]
    assert len(pending) == 2 and all(len(p["after"]["sources"]) == 1 for p in pending)
    review = {"batch": receipt["batch"], "all_pending": 2, "decision": "approved", "reviewer": "검토자"}
    assert client.post(ROOT+"/review", json=review).status_code != 200
    client.post(ROOT+"/review", headers={"X-Standards-Key": "synthetic-admin-key"}, json=review).raise_for_status()
    assert client.post(url+"/submit", json=body).json() == receipt
    assert len(gateway.sent) == 732


def test_conflicting_tables_cannot_silently_merge(harness, words):
    client, _, _ = harness
    _, url, body, _ = prepare(client)
    path = ROOT+"/recommendations/"+str(client.post(url, json=draft(client, url, body)).json()["id"])
    command(client, path)
    until(client, path)
    report = client.get(path+"/conflicts").json()
    assert any("different_tables" in item["reasons"] for item in report["items"])
    apply(client, path, 86)
    apply(client, path, 87, values={"abbr": "EQ_NO", "definition": "검사 순번"})
    report = client.get(path+"/conflicts").json()
    assert "definition" in report["items"][0]["reasons"]
    body = submission(86, 87, merge_groups=[[86, 87]])
    assert client.post(path+"/submit", json=body).status_code == 409
    assert client.get(ROOT+"/changes").json()["total"] == 0
    retry = choice(client, path, 87, request_key="rechoose")
    assert client.post(path+"/rows/87/choose", json=retry).json()["detail"]["differences"]["definition"]
    apply(client, path, 87, request_key="rechoose", confirm_replace=True)
    body["versions"]["87"] = 3
    unconfirmed = client.post(path+"/submit", json={**body, "merge_groups": []})
    assert unconfirmed.status_code == 409 and unconfirmed.json()["detail"]["merge_groups"] == [[86, 87]]
    assert client.post(path+"/submit", json=body).json()["count"] == 1
    [change] = client.get(ROOT+"/changes").json()["items"]
    assert len(change["after"]["sources"]) == 2


def test_choose_is_fenced_idempotent_and_cannot_forge_citation(harness):
    client, _, _ = harness
    url = run(client)
    path = url+"/rows/86/choose"
    body = choice(client, url, 86)
    for change, expected in [({"candidate_revision": "0"*64}, 409), ({"version": 2}, 409),
                             ({"number": 3}, 422), ({"values": {}}, 422), ({"target": {}}, 422)]:
        assert client.post(path, json={**body, **change}).status_code == expected
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda n: client.post(path, json={**body, "request_key": str(n)}), range(2)))
    assert sorted(r.status_code for r in results) == [200, 409]
    index = next(i for i, r in enumerate(results) if r.status_code == 200)
    assert client.post(path, json={**body, "request_key": str(index)}).json() == results[index].json()
    result = apply(client, url, 86, number=2, request_key="second")
    assert result["target"] is None and not result["citation"]
    edited = apply(client, url, 87, values={"name": "새 항목", "abbr": "NEW", "definition": "직접 설명"})
    assert edited["basis"] == "직접 수정" and not edited["target"]


@pytest.mark.parametrize("phase", ["choose", "submit"])
@pytest.mark.parametrize("what", ["source", "dict", "file", "candidate"])
def test_changed_inputs_block_writes(harness, publish_standard, phase, what):
    client, _, _ = harness
    store = client.app.state.standards
    url = run(client)
    body = choice(client, url, 86)
    if phase == "submit":
        apply(client, url, 86)
        apply(client, url, 87)
    if what == "dict":
        publish_standard(client, "words", "단어\t약어\n순번\tSEQ")
    elif what == "file":
        path = store.library / "합성" / "설명.txt"
        path.write_bytes(path.read_bytes().replace(b"ORDER", b"OTHER"))
    else:
        with store.session(write=True) as db:
            if what == "source":
                db.execute("UPDATE design_rows SET version=version+1 WHERE line=86")
            else:
                db.execute("UPDATE recommend_steps SET generation=2 WHERE line=86 AND stage='review'")
    response = (client.post(url+"/rows/86/choose", json=body) if phase == "choose"
                else client.post(url+"/submit", json=submission(86, 87)))
    assert response.status_code == 409, response.text
    assert client.get(ROOT+"/changes").json()["total"] == 0
    with store.session() as db:
        assert not db.execute("SELECT 1 FROM design_rows WHERE state='pending'").fetchone()


def test_semantic_review_is_explicit_budgeted_and_does_not_apply(harness, monkeypatch):
    from app import llm
    from tests.test_recommendation_context import reply

    client, gateway, _ = harness
    store, url, body, _ = prepare(client)
    path = ROOT+"/recommendations/"+str(client.post(url, json=draft(client, url, body)).json()["id"])
    command(client, path)
    summary = until(client, path)
    group = client.get(path+"/conflicts").json()["items"][0]
    target = path+"/conflicts/"+group["id"]+"/review"
    assert len(gateway.sent) == 8
    request = {"job_revision": summary["job_revision"], "request_key": "compare", "budget": {"attempts": 8}}
    result = client.post(target, json=request)
    assert result.status_code == 202 and client.post(target, json=request).json() == result.json()
    assert until(client, path, "paused")["reason"] == "budget_attempts"
    assert len(gateway.sent) == 8
    sent = []

    def send(req, **kwargs):
        data = json.loads(json.loads(req.data)["messages"][1]["content"])
        sent.append(data)
        return reply({"note": "담당자 확인", "citations": [{"id": i, "quote": row["definition"]}
                                                    for i, row in enumerate(data["대조"], 1)]})

    monkeypatch.setattr(llm.request, "urlopen", send)
    command(client, path, "resume", budget={"attempts": 9})
    summary = until(client, path)
    assert summary["usage"]["attempts"] == 9 and summary["counts"] == {"completed": 2}
    assert len(sent) == 1 and "ASSET_LOG" not in str(sent) and "검사.txt" not in str(sent)
    report = client.get(path+"/conflicts").json()["items"][0]
    assert report["review"]["opinion"]["note"] == "담당자 확인"
    assert client.post(target, json={"request_key": "again", "job_revision": summary["job_revision"]}).status_code == 409
    with store.session() as db:
        assert not db.execute("SELECT 1 FROM recommend_choices").fetchone()
        assert not db.execute("SELECT 1 FROM changes").fetchone()


def test_rollback_and_distinct_request_key_race(harness, words, monkeypatch):
    client, _, _ = harness
    url = run(client)
    for line in (86, 87):
        apply(client, url, line, values={"name": f"설비{line} 번호", "definition": "설비 번호"})
    submit = url+"/submit"
    body = submission(86, 87)
    assert client.post(submit, json=submission(86, 87, author=" ")).status_code == 422
    assert client.post(submit, json=submission(86, 86)).status_code == 422
    assert client.post(submit, json=submission(86, 87, 88)).status_code == 409
    assert client.post(submit, json=submission(86, versions={"86": 1})).status_code == 409
    original = workflow.enqueue

    def fail(*args, **kwargs):
        from fastapi import HTTPException
        original(*args, **kwargs)
        raise HTTPException(409, "저장 중 중단")

    with monkeypatch.context() as patch:
        patch.setattr(workflow, "enqueue", fail)
        assert client.post(submit, json=body).status_code == 409
    with client.app.state.standards.session() as db:
        assert not db.execute("SELECT 1 FROM batches WHERE kind='terms'").fetchone()
        assert not db.execute("SELECT 1 FROM changes WHERE status='pending'").fetchone()
        assert not db.execute("SELECT 1 FROM recommend_choices WHERE batch IS NOT NULL").fetchone()
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda key: client.post(submit, json={**body, "request_key": key}), ("a", "b")))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert client.get(ROOT+"/changes").json()["total"] == 2


def test_existing_term_requires_explicit_link_and_pending_is_not_duplicated(harness, publish_standard):
    """승인된 용어를 고르면 표준 용어 추천이고, 영문명·약어는 사전 값을 쓴다."""
    client, _, _ = harness
    publish_standard(client, "terms", "용어\t영문 약어\t원천 매핑 현황\n설비 번호\tEQ_NO\tA.OLD_LOG.ITEM")
    url = run(client)
    for line in (86, 87):
        assert apply(client, url, line, origin="standard")["basis"] == "AI 표준 용어 추천"
    receipt = client.post(url+"/submit", json=submission(86))
    assert receipt.status_code == 409
    expected = receipt.json()["detail"]["existing_terms"]
    assert list(expected) == ["86"]
    assert client.post(url+"/submit", json=submission(86, existing_terms=expected)).status_code == 200
    assert client.post(url+"/submit", json=submission(87, request_key="another",
                                                      existing_terms={"87": expected["86"]})).status_code == 409
    pending = client.get(ROOT+"/changes").json()["items"]
    assert len(pending) == 1 and len(pending[0]["after"]["sources"]) == 2


def test_collision_indexes_and_missing(harness):
    from app.standards.recommendation_review import conflicts

    client, _, _ = harness
    url = create(client, lines=[86, 87])
    report = client.get(url+"/conflicts").json()
    assert len(report["missing"]) == 2 and not report["items"]
    row = {"line": 1, "name": "정비 번호", "abbr": "M_NO", "domain": "번호 V10", "definition": "작업 식별자",
           "system": "S", "table": "X", "column": "M_NO"}
    other = {**row, "line": 2, "name": "보수 번호", "table": "Y"}
    groups = list(conflicts(1, [row, other]))
    assert {g["kind"] for g in groups} == {"meaning", "abbr"}
    changed = {**row, "line": 3, "column": "NO", "domain": "번호 V25"}
    assert list(conflicts(1, [row, changed]))[0]["reasons"] == ["domain"]


def test_bulk_submission_has_no_page_limit(harness, words):
    client, _, _ = harness
    store = client.app.state.standards
    from tests.test_recommendations import seed

    design = client.get(ROOT+"/designs/master").json()["design"]
    revision = seed(store, design, 186)
    url = f"{ROOT}/designs/{design}/recommendations"
    lines = list(range(86, 187))
    body = {"revision": revision, "lines": lines, "documents": []}
    path = ROOT+"/recommendations/"+str(client.post(url, json=draft(client, url, body)).json()["id"])
    command(client, path)
    until(client, path, timeout=60)
    for line in lines:
        values = {"name": f"장비{line} 번호", "abbr": f"EQM{line}_NO", "definition": "장비 번호"} if line != lines[0] else {"abbr": "EQM_NO", "definition": "장비 번호"}
        apply(client, path, line, values=values)
    response = client.post(path+"/submit", json=submission(*lines))
    assert response.status_code == 200 and response.json()["count"] == 101 and response.json()["rows"] == 101
    job = client.get(path).json()
    assert job["applied"] == job["submitted"] == 101
    pending = client.get(ROOT+"/changes").json()["items"][0]
    assert len(pending["after"]["sources"]) == 1
    assert any("검증된 인용 없음" in w for w in pending["warnings"])


def test_same_term_for_two_columns_of_one_table_cannot_be_merged(harness, words):
    client, _, _ = harness
    store, url, body, _ = prepare(client)
    with store.session(write=True) as db:
        db.execute("""UPDATE design_rows SET payload=json_set(payload,'$.table','ASSET_LOG'),
                      tbl='ASSET_LOG' WHERE line=87""")
    path = ROOT+"/recommendations/"+str(client.post(url, json=draft(client, url, body)).json()["id"])
    command(client, path)
    until(client, path)
    found = client.get(path+"/conflicts").json()["items"]
    assert found and not any("different_tables" in g["reasons"] for g in found)
    for line in body["lines"]:
        apply(client, path, line)
    assert client.post(path+"/submit", json=submission(86, 87)).status_code == 409
    assert client.post(path+"/submit", json=submission(86, 87, merge_groups=[[86, 87]])).status_code == 409
    assert client.get(ROOT+"/changes").json()["total"] == 0


def test_unconfirmed_ai_estimates_and_different_meaning(harness, publish_standard, monkeypatch):
    from app import llm
    from tests.test_recommendation_context import reply

    client, gateway, _ = harness
    publish_standard(client, "words", "단어\t약어\t분류어 여부\n설비\tEQ\tN\n번호\tNO\tY\n코드\tCD\tY")
    publish_standard(client, "domains", "도메인 그룹\t표준 도메인\n코드\tV8\n코드\tV10")

    def send(req, **kwargs):
        payload = json.loads(json.loads(req.data)["messages"][1]["content"])
        if "컬럼" in payload and "사전" not in payload:
            return reply({"terms": [{"name": "설비 코드", "definition": "장치 분류", "domain": "코드 V8"}]})
        return gateway(req, **kwargs)

    monkeypatch.setattr(llm.request, "urlopen", send)
    url = run(client)
    apply(client, url, 86, number=2, values={}, request_key="without")
    assert client.get(url+"/rows/86").json()["selected"]["domain"] == ""
    saved = apply(client, url, 86, number=2, values={}, accept_estimates=True)
    assert saved["abbr"] == "EQ_CD" and saved["domain"] == "코드 V8" and saved["origins"]["domain"] == "ai"
    apply(client, url, 87, values={"abbr": "EQ_CD"})
    assert any(g["kind"] == "abbr" for g in client.get(url+"/conflicts").json()["items"])


def test_rejection_retains_history_and_exposes_the_live_row(harness, words):
    from tests.test_shared_governance import review
    client = harness[0]
    url = run(client, lines=[86])
    apply(client, url, 86)
    receipt = client.post(url + "/submit", json=submission(86)).json()
    review(client, receipt, decision="rejected", note="재확인").raise_for_status()
    row, = client.get(url + "/board").json()["rows"]
    assert row["blocked"] == "반려" and row["batch"] == receipt["batch"] and not row["ready"]
    client.post(f"{ROOT}/designs/{row['design']}/registrations", json={"lines": [86]}).raise_for_status()


def test_unapproved_word_never_makes_a_bulk_row_ready(harness, publish_standard):
    client = harness[0]
    publish_standard(client, "words", "단어\t약어\n번호\tNO")
    url = run(client, lines=[86])
    assert apply(client, url, 86)["blocked"] == "표준 단어 승인 필요"
    assert client.get(url + "/board?filter=applied").json()["total"] == 0
    from tests.test_standards_governance import decide, propose
    decide(client, propose(client, "words", text="단어\t약어\n설비\tEQ").json())
    row, = client.get(url + "/board").json()["rows"]
    assert row["blocked"] == "판 변경" and not row["ready"]
