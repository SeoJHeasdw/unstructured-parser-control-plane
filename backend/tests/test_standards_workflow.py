import json
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.standards.store import StandardsStore
from main import create_app

ROOT = "/api/standards"
WORDS = "단어\t약어\t정의\n고객\tCUST\t구매자\n번호\tNO\t순서"
AUTH = {"X-Standards-Key": "synthetic-admin-key"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", AUTH["X-Standards-Key"])
    with TestClient(create_app(Settings(runtime_dir=tmp_path)), client=("10.20.0.2", 5000)) as c:
        yield c


def propose(client, text=WORDS, **changes):
    base = (client.get(ROOT + "/dictionary").json()["words"] or {}).get("fingerprint")
    response = client.post(ROOT + "/dictionary/words/proposals", json={"text": text, "base": base, "saved_by": "요청자", **changes})
    assert response.status_code == 200, response.text
    return response.json()


def decide(client, batch, decision="approved", headers=AUTH, **selection):
    return client.post(ROOT + "/review", headers=headers, json={
        "batch": batch["batch"], "reviewer": "관리자", "decision": decision, "note": "검토함",
        **(selection or {"all_pending": batch["count"]})})


def test_only_admin_can_publish_and_partial_decisions_have_history(client, tmp_path):
    assert client.put(ROOT + "/dictionary/words", json={"text": WORDS}).status_code in (404, 405)
    batch = propose(client)
    assert batch["count"] == 2
    assert client.get(ROOT + "/dictionary").json()["words"] is None
    assert client.post(ROOT + "/abbreviate", json={"text": "고객"}).status_code == 409
    assert decide(client, batch, headers={}).status_code == 403
    assert decide(client, batch, "rejected", {"X-Standards-Key": "wrong"}).status_code == 403
    rows = client.get(ROOT + "/changes", params={"batch": batch["batch"]}).json()["items"]
    assert len(rows) == 2 and rows[0]["before"] is None
    assert decide(client, batch, ids=[rows[0]["id"]]).status_code == 200
    assert decide(client, batch).status_code == 409
    assert decide(client, batch, "rejected", ids=[rows[1]["id"]]).status_code == 200
    assert StandardsStore(tmp_path).items("words")[0].name == "고객"
    assert len(StandardsStore(tmp_path).items("words")) == 1
    history = client.get(ROOT + "/changes?status=history").json()["items"]
    assert {i["status"] for i in history} == {"approved", "rejected"}
    assert all(i["reviewer"] == "관리자" and i["author"] == "요청자" and i["note"] == "검토함" for i in history)
    assert AUTH["X-Standards-Key"] not in json.dumps(history)


def test_concurrent_edits_recheck_only_affected_entries_and_rollback_batch(client):
    assert decide(client, propose(client)).status_code == 200
    first = propose(client, "단어\t약어\n고객\tBUYER")
    second = propose(client, "단어\t약어\n주문\tORD\n고객\tC")
    other = propose(client, "단어\t약어\n번호\tNUM")
    assert decide(client, first).status_code == 200
    assert decide(client, second).status_code == 409
    assert decide(client, other).status_code == 200
    rows = client.get(ROOT + "/dictionary/words/entries").json()["entries"]
    assert [(i["abbr"], i["description"]) for i in rows] == [("BUYER", "구매자"), ("NUM", "순서")]
    change = propose(client, "단어\t약어\n구매자\tB", original="고객", mode="edit")
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: decide(client, change).status_code, range(2))) == [200, 409]
    removal = propose(client, "", mode="delete", original="번호")
    assert len(client.app.state.standards.items("words")) == 2
    assert decide(client, removal).status_code == 200
    assert [item.name for item in client.app.state.standards.items("words")] == ["구매자"]


def test_legacy_dictionary_survives_upgrade_and_omissions_are_safe(client, tmp_path):
    path = tmp_path / "standards" / "words.json"
    path.parent.mkdir(exist_ok=True)
    old = {"schema": 1, "fingerprint": "old", "count": 1, "entries": [{"line": 5, "name": "이름", "abbr": "NM"}]}
    path.write_text(json.dumps(old), encoding="utf8")
    batch = propose(client)
    assert batch["count"] == 2
    assert decide(client, batch).status_code == 200
    assert json.loads(path.read_text()) == old
    assert len(StandardsStore(tmp_path).items("words")) == 3
    assert propose(client, mode="replace")["counts"]["delete"] == 1


def test_evidence_domains_sources_and_citations(client, publish_standard):
    from app.standards.xlsx import workbook

    publish_standard(client, "words", WORDS)
    calls = []
    query = {"domain": "판매", "column": "CUST_NO", "sample": "101"}
    def chat(prompt, data):
        calls.append(json.loads(data))
        hit = calls[-1]["근거"][0]
        return json.dumps({"id": hit["id"], "name": "고객번호", "quote": "고객번호", "reason": "식별자", "abbr": "BAD"})

    client.app.state.standards_chat = lambda: chat
    assert client.post(ROOT + "/sources/note", json={"title": "타 업무", "domain": "출고", "text": "CUST_NO 타 업무"}).is_success
    assert client.post(ROOT + "/advice", json={**query, "generate": True}).status_code == 422
    binary = workbook([("설계", ["컬럼", "의미"], [["CUST_NO", "고객번호"]])])
    params = {"domain": "판매", "filename": "설계.xlsx"}
    assert client.post(ROOT + "/sources/file", params=params, content=binary).status_code == 415
    for duplicate in (False, True):
        resp = client.post(ROOT + "/sources/file", params=params, content=binary, headers={"content-type": "application/octet-stream"})
        assert resp.json()["duplicate"] is duplicate
    assert len(client.get(ROOT + "/sources").json()["sources"]) == 2
    read = client.post(ROOT + "/advice", json=query).json()
    assert not calls and read["abbr"] == "CUST_NO" and read["hits"][0]["location"] == "설계 · 1~2행"
    response = client.post(ROOT + "/advice", json={**query, "generate": True}).json()
    assert response["suggestion"]["abbr"] == "CUST_NO" and calls[0]["표본"] == "101"
    assert "타 업무" not in str(calls)
    client.app.state.standards_chat = lambda: lambda *_: '{"id": 2, "name": "오답", "quote": "없는 문구"}'
    assert client.post(ROOT + "/advice", json={**query, "generate": True}).status_code == 422
    assert not client.get(ROOT + "/batches").json()
    rows = client.post(ROOT + "/columns", json={"text": "원천 테이블\t원천 칼럼\t표본 값\nSALE\tCUST_NO\t101"}).json()["rows"]
    assert rows[0]["name"] == "고객번호" and rows[0]["sample"] == "101" and rows[0]["table"] == "SALE"


def test_mcp_uses_only_read_tools(client, monkeypatch, publish_standard):
    from app.standards import mcp

    publish_standard(client, "words", WORDS)
    def api(path, payload=None):
        assert not payload or payload["generate"] is False
        return (client.get(ROOT + "/" + path) if payload is None else client.post(ROOT + "/" + path, json=payload)).json()
    monkeypatch.setattr(mcp, "api", api)
    assert {tool["name"] for tool in mcp.TOOLS} == {"lookup", "column", "sheet"}
    assert "CUST" in mcp.call("lookup", {"query": "고객"})
    assert "고객번호" in mcp.call("column", {"column": "CUST_NO"})
    assert mcp.respond({"id": 1, "method": "tools/call", "params": {"name": "review"}})["result"]["isError"]
    with pytest.raises(ValueError):
        mcp.call("column", {"column": "CUST_NO", "generate": "true"})


def test_evidence_pdf_text_and_scan_warning(client):
    pytest.importorskip("pypdfium2")
    from tests.pdf_fixtures import raster_pdf
    params = {"domain": "온라인", "filename": "source.pdf"}
    headers = {"content-type": "application/octet-stream"}
    response = client.post(ROOT + "/sources/file", params=params, headers=headers, content=raster_pdf(visible="ACCOUNT_NO", image=False))
    assert response.is_success, response.text
    hits = client.get(ROOT + "/evidence", params={"domain": "온라인", "q": "ACCOUNT_NO"}).json()
    assert hits[0]["location"] == "1쪽"
    scan = client.post(ROOT + "/sources/file", params={**params, "filename": "scan.pdf"}, headers=headers, content=raster_pdf(image=False))
    assert scan.status_code == 200 and scan.json()["size"] == 0


@pytest.mark.parametrize("filename,content", [("잠긴 자료.xlsx", b"<## DRM sample ##>" + bytes(64)),
                                              ("암호.xlsx", bytes.fromhex("d0cf11e0a1b11ae1") + bytes(64)),
                                              ("빈 메모.txt", b"  \n")])
def test_a_file_that_cannot_be_read_is_still_stored_with_the_reason(client, filename, content):
    saved = client.post(ROOT + "/sources/file", params={"domain": "온라인", "filename": filename}, content=content,
                        headers={"content-type": "application/octet-stream"})
    assert saved.status_code == 200 and saved.json()["error"]
    listed = next(s for s in client.get(ROOT + "/sources").json()["sources"] if s["id"] == saved.json()["id"])
    assert listed["title"] == filename and listed["error"] == saved.json()["error"]
    assert client.get(f"{ROOT}/sources/{listed['id']}/original").content == content


def test_definition_is_a_draft_and_rejects_invalid_quotes(client):
    data = {"title": "메모", "domain": "판매", "text": "구매자는 주문을 완료한 고객입니다."}
    assert client.post(ROOT + "/sources/note", json=data).is_success
    payload = {"domain": "판매", "name": "구매자"}
    reply = {"id": 1, "definition": "주문을 완료한 고객", "quote": "없는 글자"}
    client.app.state.standards_chat = lambda: lambda *_: json.dumps(reply)
    assert client.post(ROOT + "/definition", json=payload).status_code == 422
    reply["quote"] = "주문을 완료한 고객"
    answer = client.post(ROOT + "/definition", json=payload).json()
    assert answer["title"] == "메모.txt" and answer["definition"] == reply["definition"]
    assert not client.get(ROOT + "/batches").json()


def test_generated_admin_key_stays_on_disk(client, monkeypatch, tmp_path):
    monkeypatch.delenv("DOCOPS_STANDARDS_ADMIN_KEY")
    batch = propose(client)
    secret = (tmp_path / "standards" / ".admin-key").read_text()
    assert secret and secret not in client.get(ROOT + "/batches").text
    assert secret not in client.get(ROOT + "/dictionary").text
    assert decide(client, batch, headers={"X-Standards-Key": secret}).is_success


def test_raw_data_rows_are_transposed_without_saving_samples(client, publish_standard, tmp_path):
    publish_standard(client, "words", WORDS)
    payload = {"samples": True, "table": "ORD", "text": "CUST_NO\tAMT\nV12345\t10\nV12345\t20\nV45678\t30"}
    rows = client.post(ROOT + "/columns", json=payload).json()["rows"]
    assert rows[0]["name"] == "고객번호" and rows[0]["sample"] == "V12345 · V45678"
    assert rows[1]["table"] == "ORD" and rows[1]["sample"] == "10 · 20 · 30"
    assert b"V12345" not in (tmp_path / "standards" / "governance.sqlite3").read_bytes()
    assert client.post(ROOT + "/columns", json={**payload, "text": "ID\tID\na\tb"}).status_code == 422


def test_bulk_requests_paginate_and_partial_publication_keeps_the_remaining_rows(client):
    text = "단어\t약어\n" + "\n".join(f"단어{i}\tW{i}" for i in range(1001))
    batch = propose(client, text)
    assert batch["count"] == 1001
    page = client.get(ROOT + "/changes?offset=1000").json()
    assert page["total"] == 1001 and len(page["items"]) == 1
    assert decide(client, batch, ids=[page["items"][0]["id"]]).is_success
    assert decide(client, batch, all_pending=1000).is_success
    assert client.get(ROOT + "/dictionary").json()["words"]["count"] == 1001


def test_review_corrections_are_previewed_bound_and_audited(client):
    batch = propose(client)
    first, other = client.get(ROOT + "/changes").json()["items"]
    cid = first["id"]
    target = {"ids": [cid], "corrections": {str(cid): {"name": "구매자", "abbr": "buy"}}}
    def preview(**options):
        return client.post(ROOT + "/review/impact", json={"batch": batch["batch"], **target, **options})
    assert preview(corrections={str(other["id"]): {"name": "다른 행"}}).status_code == 422
    for invalid in ({"id": "새 ID"}, {"deleted": "Y"}, {"name": " "}, {"classifier": "X"}, {"line": "3"}, {"abbr": "cust"}):
        assert preview(corrections={str(cid): invalid}).status_code == 422
    impact = preview().json()
    assert impact["corrected"][str(cid)]["after"]["abbr"] == "BUY"
    assert decide(client, batch, **target).status_code == 409
    assert decide(client, batch, "rejected", **target).status_code == 422
    assert decide(client, batch, ids=[cid], corrections={str(cid): {"name": "다른 값"}}, impact=impact["version"]).status_code == 409
    assert decide(client, batch, headers={}, **target, impact=impact["version"]).status_code == 403
    assert client.get(ROOT + "/changes").json()["items"] == [first, other]
    assert decide(client, batch, **target, impact=impact["version"]).is_success
    row = client.get(ROOT + "/changes?status=history").json()["items"][0]
    assert row["submitted_entry"] == first["after"]
    assert row["after"]["abbr"] == "BUY" and row["name"] == "구매자" and row["reviewer"] == "관리자"
    assert client.app.state.standards.items("words")[0].name == "구매자"
    assert client.get(ROOT + "/changes").json()["items"] == [other]
