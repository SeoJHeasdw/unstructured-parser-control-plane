import io
from zipfile import ZipFile, ZIP_STORED

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.standards.xlsx import workbook
from main import create_app

ROOT = "/api/standards"
KEY = {"X-Standards-Key": "synthetic-admin-key"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", KEY["X-Standards-Key"])
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as session:
        yield session


def test_workbook_signature_and_bad_member(client):
    original = workbook([("목록", ["컬럼명"], [["ABC"]])])
    def upload(data):
        return client.post(ROOT + "/file?filename=columns.xlsx", content=data,
                           headers={"content-type": "application/octet-stream"})
    assert upload(b"\xef\xbb\xbf" + original).status_code == 200
    target = io.BytesIO()
    with ZipFile(io.BytesIO(original)) as source, ZipFile(target, "w", ZIP_STORED) as dest:
        for name in source.namelist():
            dest.writestr(name, source.read(name))
    damaged = upload(target.getvalue().replace(b"ABC", b"XYZ"))
    assert damaged.status_code == 422 and "손상" in damaged.json()["detail"]
    assert "붙여" in upload(b"PK\x03\x04" + bytes(48)).json()["detail"]


def word(client, text):
    base = (client.get(ROOT + "/dictionary").json()["words"] or {}).get("fingerprint")
    return client.post(ROOT + "/dictionary/words/proposals", json={"base": base, "text": text, "saved_by": "작성"})


def review(client, receipt, decision="approved"):
    return client.post(ROOT + "/review", headers=KEY, json={"reviewer": "검토", "batch": receipt["batch"],
        "decision": decision, "all_pending": receipt["count"], "note": "확인"})


def test_reserved_words_and_normalized_english_rechecked_at_approval(client, publish_standard):
    stale = word(client, "단어\t약어\n구매\tTYP").json()
    publish_standard(client, "words", "단어\t약어\t영문명\t이음동의어\t금칙어\n유형\tTYP\tType Name\t종류\t분류")
    for row, conflict in [("종류\tK", "의 동의어"), ("품목\ttyp", "약어"),
                          ("품목\tITM\ttypename", "영문명"), ("품목\tI\tItem\t유형", "의 동의어"),
                          ("품목\tI\n상품\ti", "약어")]:
        text = "단어\t약어\t영문명\t이음동의어\n" + row
        if "\n" not in row:
            alert = client.post(ROOT + "/dictionary/words/check", json={"text": text}).json()
            assert conflict in alert["conflict"]
        result = word(client, text)
        assert result.status_code == 409 and conflict in result.json()["detail"]
    assert review(client, stale).status_code == 409
    assert word(client, "단어\t약어\t영문명\n유형\tTYP\tType Name").status_code == 422


def design(client, text, **options):
    response = client.post(ROOT + "/columns", json={"text": text, "shared": True, "label": "목록", **options})
    assert response.status_code == 200, response.text[:500]
    return response.json()


def test_shared_table_requires_distinct_terms_for_each_origin(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\t분류어\n고객\tCUST\tN\n번호\tNO\tY")
    publish_standard(client, "domains", "분류어\t표준도메인\n번호\tV10")
    data = design(client, "시스템\t테이블\t컬럼명\nCRM\tA\tCUST_NO\nCRM\tB\tCUST_NO\nCRM\tC\tX")
    url = ROOT + "/designs/" + str(data["design"]["id"])
    assert data["rows"][0]["domain"] == "번호 V10"
    assert data["rows"][0]["words"] == "고객+번호"
    assert client.get(url + "?q=CRM&state=missing").json()["matched"] == 1
    patch = {"edits": [{"line": 4, "version": 1, "values": {"name": "고객번호", "definition": "식별 번호"}}]}
    assert client.patch(url, json=patch).status_code == 200
    assert client.patch(url, json=patch).status_code == 409
    page = client.get(url + "?q=식별").json()
    assert page["rows"][0]["abbr"] == "CUST_NO"
    submit = {"author": "담당", "revision": page["design"]["revision"], "lines": [2, 3]}
    assert client.post(url + "/requests", json=submit).status_code == 409
    submit["lines"] = [2]
    result = client.post(url + "/requests", json=submit)
    assert result.status_code == 200, result.text
    assert result.json()["count"] == 1
    assert client.post(url + "/requests", json=submit).status_code == 409
    assert client.get(url + "?state=pending").json()["matched"] == 1
    pending_url = ROOT + f"/batches/{result.json()['batch']}/pending"
    queued = client.get(pending_url).json()
    assert len(queued) == 1 and queued[0]["name"] == "고객 번호" and queued[0]["id"] > 0
    assert review(client, result.json()).status_code == 200
    assert client.get(url + "?state=approved").json()["matched"] == 1
    assert client.get(pending_url).json() == []
    entries = client.get(ROOT + "/dictionary/terms/entries").json()["entries"]
    assert len(entries) == 1 and len(entries[0]["sources"]) == 1
    assert entries[0]["domain"] == "번호 V10"


def test_shared_paging_filter_full_submission_and_rollback(client, publish_standard, tmp_path):
    publish_standard(client, "words", "단어\t약어\t영문명\n고객\tCUST\tCustomer\n번호\tNO\tNumber")
    publish_standard(client, "terms", "용어\t약어\t원천 매핑\t용어 설명\n고객번호\tCUST_NO\tSHOP.MAIN.ID\t고객 식별자")
    source = "시스템\t테이블\t컬럼명\t표본값\n" + "\n".join(
        f"{'SHOP' if i % 2 else 'CRM'}\tT{i}\tCUSTOMER_NUMBER\tPRIVATE_TEST" for i in range(250))
    data = design(client, source)
    assert len(data["rows"]) == 100 and data["matched"] == 250
    assert data["rows"][0]["definition"] == "고객 식별자"
    url = ROOT + "/designs/1"
    assert b"PRIVATE_TEST" not in (tmp_path / "standards/governance.sqlite3").read_bytes()
    assert client.get(url + "?system=SHOP&offset=100").json()["rows"][-1]["table"] == "T249"
    assert client.get(url + "?q=crm%20t248").json()["matched"] == 1
    payload = {"revision": 1, "filters": {"system": "SHOP"}, "count": 125, "author": "설계"}
    assert client.post(url + "/requests", json=payload).status_code == 409
    assert client.post(url + "/requests/check", json=payload).json()["held"] == 125
    edits = [{"line": line, "version": 1, "values": {"name": f"고객{line} 번호"}} for line in range(3, 252, 2)]
    for start in range(0, len(edits), 50):
        client.patch(url, json={"edits": edits[start:start+50]}).raise_for_status()
    payload["revision"] = client.get(url).json()["design"]["revision"]
    batch = client.post(url + "/requests", json=payload).json()
    assert batch["count"] == 125
    pending = client.get(ROOT + "/changes?kind=terms").json()
    assert pending["total"] == 125 and all(len(item["after"]["sources"]) == 1 for item in pending["items"])
    assert client.get(ROOT + "/changes?kind=words").json()["total"] == 0
    bad = client.patch(url, json={"edits": [{"line": line, "version": 1, "values": {"name": "삭제"}} for line in (2, 3)]})
    assert bad.status_code == 409 and client.get(url).json()["rows"][0]["name"] == "고객 번호"
    assert client.get(ROOT + "/dictionary/terms/entries").json()["entries"][0]["name"] == "고객번호"
    assert review(client, batch, "rejected").is_success
    assert client.get(url + "?state=rejected").json()["matched"] == 125
    assert client.get(ROOT + "/designs").json()[0]["revision"] == payload["revision"] + 2
    assert client.patch(url, json={"edits": [{"line": 3, "version": 4, "values": {"abbr": "buy_no"}}]}).is_success
    assert client.get(url).json()["rows"][1]["abbr"] == "BUY_NO"
    from app.standards.sheet_file import read_xlsx
    [output] = read_xlsx(client.get(url + "/xlsx").content)
    assert len(output.rows) == 251 and "PRIVATE_TEST" not in output.text()


def test_design_ai_explicit_inference_and_linked_citations(client, publish_standard):
    import json

    publish_standard(client, "words", "단어\t약어\n고객\tCUST\n번호\tNO")
    def note(title, text):
        return client.post(ROOT + "/sources/note", json={"title": title, "domain": "판매", "text": text}).json()["id"]
    origin = note("명세", "ZZ_ID 원천")
    linked = note("기준", "ZZ_ID는 고객번호입니다")
    note("기타", "ZZ_ID 고객번호 SHOP SALE")
    assert client.post(f"{ROOT}/sources/{origin}/links", json={"target": linked, "enabled": True}).is_success
    calls = []
    def chat(_, data):
        hits = json.loads(data)["근거"]
        calls.append(hits)
        if not hits:
            return json.dumps({"name": "고객번호", "inferred": True, "reason": "약어", "abbr": "WRONG"})
        return json.dumps({"id": hits[0]["id"], "quote": "고객번호입니다", "name": "고객번호",
                           "definition": "식별자", "reason": "원문", "abbr": "WRONG"})
    client.app.state.standards_chat = lambda: chat
    design(client, "테이블\t컬럼명\nSALE\tZZ_ID", area="판매", source=origin)
    url = ROOT + "/designs/1"
    row = {"line": 2, "version": 1}
    assert client.get(url + "/targets").json() == [row]
    assert not calls
    assert client.post(url + "/suggest", json=row).is_success
    result = client.get(url).json()["rows"][0]
    assert result["draft"]["target"]["source"] == linked
    assert result["draft"]["abbr"] == "CUST_NO" and not result["name"]
    assert client.get(url + "/targets").json() == []
    assert client.patch(url, json={"edits": [{"line": 2, "version": 2, "accept": True}]}).is_success
    assert client.get(url).json()["rows"][0]["definition"] == "식별자"
    design(client, "컬럼명\nZZ_ID", table="NEW")
    url = ROOT + "/designs/2"
    assert client.post(url + "/suggest", json=row).status_code == 422
    assert client.post(url + "/suggest", json={**row, "allow_name": True}).is_success
    draft = client.get(url).json()["rows"][0]["draft"]
    assert draft["basis"] == "AI 컬럼명 추정" and "target" not in draft
    assert len(calls) == 2
    assert client.get(ROOT + "/updates").json()["sources"] > 0


def test_name_edit_keeps_source_details_but_removes_previous_dictionary_fallback(client, publish_standard):
    publish_standard(client, "terms", "용어\t약어\t용어 설명\t도메인\n고객번호\tCUST_NO\t사전 정의\t번호 V10")
    design(client, "컬럼명\t설명\t도메인\nCUST_NO\t원천 설명\t번호 V20\nCUST_NO\t\t")
    url = ROOT + "/designs/1"
    assert client.patch(url, json={"edits": [
        {"line": line, "version": 1, "values": {"name": "신규번호"}} for line in (2, 3)]}).is_success
    first, second = client.get(url).json()["rows"]
    assert (first["definition"], first["domain"]) == ("원천 설명", "번호 V20")
    assert (second["definition"], second["domain"]) == ("", "")


def test_cell_proposals_are_versioned_atomic_and_preserve_unedited_values(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\t영문명\t이음동의어\t정의\n고객\tCUST\tCustomer\t손님\t기존 설명\n주문\tORD\tOrder")
    endpoint = ROOT + "/dictionary/words/proposals"
    base = client.get(ROOT + "/dictionary").json()["words"]["fingerprint"]
    edits = [{"line": 2, "values": {"name": "회원", "description": ""}}, {"line": 3, "values": {"abbr": "CUST"}}]
    body = {"mode": "cells", "base": base, "saved_by": "편집자", "edits": edits}
    warning = client.post(ROOT + "/dictionary/words/check", json={"edits": edits, "base": base})
    assert warning.is_success and "약어" in warning.json()["conflict"]
    assert client.post(endpoint, json=body).status_code == 409
    assert not client.get(ROOT + "/batches").json()
    edits[1]["values"] = {"english": "Purchase"}
    assert not client.post(ROOT + "/dictionary/words/check", json={"edits": edits, "base": base}).json()["conflict"]
    result = client.post(endpoint, json=body)
    assert result.is_success, result.text
    assert result.json()["counts"] == {"edit": 2}
    entries = client.get(ROOT + "/dictionary/words/entries").json()["entries"]
    assert entries[0]["name"] == "고객"
    assert review(client, result.json()).is_success
    first, second = sorted(client.get(ROOT + "/dictionary/words/entries").json()["entries"], key=lambda row: row["line"])
    assert first["name"] == "회원" and first["synonyms"] == ["손님"] and first["description"] == ""
    assert second["english"] == "Purchase"
    assert client.post(endpoint, json=body).status_code == 409


def test_correction_updates_only_the_submitted_origin_and_search(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n고객\tCUST\n번호\tNO\n지점\tBR")
    data = design(client, "시스템\t테이블\t컬럼명\nSHOP\tA\tCUST_NO\nSHOP\tB\tCUST_NO")
    url = ROOT + "/designs/" + str(data["design"]["id"])
    receipt = client.post(url + "/requests", json={"author": "작성자", "revision": data["design"]["revision"], "lines": [2]}).json()
    change = client.get(ROOT + "/changes").json()["items"][0]
    cid = change["id"]
    patch = {"name": "지점 번호", "description": "지점의 식별 번호", "abbr": "BR_NO"}
    target = {"batch": receipt["batch"], "ids": [cid], "corrections": {str(cid): patch}}
    impact = client.post(ROOT + "/review/impact", json=target).json()
    assert impact["corrected"][str(cid)]["after"]["words"] == "지점+번호"
    assert client.get(url + "?q=지점").json()["matched"] == 0
    result = client.post(ROOT + "/review", headers=KEY, json={**target, "decision": "approved", "reviewer": "검토자", "impact": impact["version"]})
    assert result.is_success, result.text
    rows = client.get(url + "?q=지점&state=approved").json()["rows"]
    assert len(rows) == 1 and rows[0]["table"] == "A"
    for row in rows:
        assert (row["name"], row["definition"], row["abbr"], row["words"]) == ("지점 번호", "지점의 식별 번호", "BR_NO", "지점+번호")
        assert row["basis"] == "관리자 수정 승인" and not row["citation"] and not row["target"]
    history = client.get(ROOT + "/changes?kind=terms&status=history").json()["items"][0]
    assert history["submitted_entry"] == change["after"]
    assert history["after"]["sources"] == change["after"]["sources"]
    assert history["after"]["name"] == client.app.state.standards.items("terms")[0].name == "지점 번호"
