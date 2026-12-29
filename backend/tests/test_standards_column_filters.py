import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from main import create_app

ROOT = "/api/standards"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", "synthetic-admin-key")
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as session:
        yield session


def rule(**columns):
    return json.dumps(columns, ensure_ascii=False)


def contains(text):
    return {"mode": "contains", "text": text}


def values(*items):
    return {"mode": "values", "values": list(items)}


def seed(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\t분류어\n고객\tCUST\tN\n번호\tNO\tY\n명\tNM\tY")
    publish_standard(client, "domains", "분류어\t표준도메인\n번호\tV10\n명\tV50")
    return publish_standard(client, "terms", "용어\t단어 조합\t약어\t도메인\t원천 매핑\n고객 번호\t고객+번호\tCUST_NO\t번호 V10\tCRM.A.CUST_NO\n"
                            "고객 명\t고객+명\tCUST_NM\t명 V50\tERP.B.CUST_NM\n번호\t번호\tNO\t번호 V10\t")


def entries(client, kind="terms", **params):
    response = client.get(f"{ROOT}/dictionary/{kind}/entries", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_dictionary_column_filters_combine_with_search_and_facets_ignore_own_column(client, publish_standard):
    seed(client, publish_standard)
    assert entries(client, column_filter=rule(domain=values("번호 V10")))["matched"] == 2
    both = entries(client, column_filter=rule(domain=values("번호 V10"), sources=contains("crm.a")))
    assert [row["name"] for row in both["entries"]] == ["고객 번호"]
    assert entries(client, q="고객", column_filter=rule(abbr=values("NO")))["matched"] == 0
    assert entries(client, column_filter=rule(sources=values("")))["matched"] == 1  # 빈 값도 고를 수 있다
    options = entries(client, facet="domain", column_filter=rule(domain=values("명 V50"), abbr=contains("cust_no")))
    assert options == {"values": ["번호 V10"], "partial": False}  # 자기 열의 조건은 빼고 다른 열 조건은 적용
    assert entries(client, facet="name", value_q="번호")["values"] == ["고객 번호", "번호"]
    assert entries(client, kind="words", facet="classifier")["values"] == ["N", "Y"]
    assert entries(client, kind="words", column_filter=rule(line=values("2")))["matched"] == 1


def test_bad_column_filters_are_refused(client, publish_standard):
    seed(client, publish_standard)
    for bad in ("{", rule(nothing=contains("a")), rule(name={"mode": "contains", "text": "  "}),
                rule(name={"mode": "values", "values": []}), rule(name={"mode": "like", "text": "a"})):
        assert client.get(f"{ROOT}/dictionary/terms/entries", params={"column_filter": bad}).status_code == 422
    assert client.get(f"{ROOT}/dictionary/terms/entries", params={"facet": "nothing"}).status_code == 422
    assert client.get(f"{ROOT}/designs/1", params={"column_filter": rule(name=contains("a"))}).status_code == 404


def design(client, text):
    response = client.post(ROOT + "/columns", json={"text": text, "shared": True, "label": "목록"})
    assert response.status_code == 200, response.text[:300]
    return response.json()["design"]["id"]


def test_design_column_filters_page_options_and_request_scope(client, publish_standard):
    seed(client, publish_standard)
    sheet = design(client, "시스템\t테이블\t컬럼명\nCRM\tA\tCUST_NO\nCRM\tB\tCUST_NO\nERP\tC\tCUST_NM\nERP\tC\tX")
    url = f"{ROOT}/designs/{sheet}"
    page = client.get(url, params={"column_filter": rule(system=values("CRM"))}).json()
    assert page["matched"] == 2 and {row["system"] for row in page["rows"]} == {"CRM"}
    narrowed = client.get(url, params={"column_filter": rule(system=values("ERP"), column=contains("cust"))}).json()
    assert [row["column"] for row in narrowed["rows"]] == ["CUST_NM"]
    assert client.get(url, params={"state": "missing", "column_filter": rule(system=values("ERP"))}).json()["matched"] == 1
    choices = client.get(url, params={"facet": "table", "column_filter": rule(table=values("A"), system=values("ERP"))}).json()
    assert choices == {"values": ["C"], "partial": False}
    assert client.get(url, params={"facet": "system"}).json()["values"] == ["CRM", "ERP"]
    assert client.get(url, params={"facet": "name", "value_q": "고객"}).json()["values"] == ["고객 명", "고객 번호"]
    bad = client.get(url, params={"column_filter": rule(payload=contains("a"))})
    assert bad.status_code == 422
    revision = page["design"]["revision"]
    sent = client.post(f"{url}/requests", json={"author": "모델링", "revision": revision, "count": 2,
                                                "filters": {"column_filter": rule(system=values("ERP"), column=contains("cust"))}})
    assert sent.status_code == 409  # ERP 필터에는 CUST_NM 한 행뿐이므로 개수가 다르면 거절
    sent = client.post(f"{url}/requests", json={"author": "모델링", "revision": revision, "count": 1,
                                                "filters": {"column_filter": rule(system=values("ERP"), column=contains("cust"))}})
    assert sent.status_code == 409 and "용어명 중복" in sent.json()["detail"]


def test_design_filter_uses_the_value_the_grid_shows_for_ai_drafts(client, publish_standard):
    seed(client, publish_standard)
    sheet = design(client, "시스템\t테이블\t컬럼명\nCRM\tA\tZZ")
    with client.app.state.standards.session(write=True) as db:
        row = json.loads(db.execute("SELECT payload FROM design_rows WHERE design=?", (sheet,)).fetchone()[0])
        row["draft"] = {"name": "초안 용어", "abbr": "DR", "definition": "", "domain": "", "words": "", "basis": "AI 추정"}
        db.execute("UPDATE design_rows SET payload=? WHERE design=?", (json.dumps(row, ensure_ascii=False), sheet))
    url = f"{ROOT}/designs/{sheet}"
    assert client.get(url, params={"column_filter": rule(name=values("초안 용어"))}).json()["matched"] == 1
    assert client.get(url, params={"column_filter": rule(name=values(""))}).json()["matched"] == 0


def test_change_list_column_filters_pending_and_history(client, publish_standard):
    seed(client, publish_standard)
    base = client.get(ROOT + "/dictionary").json()["words"]["fingerprint"]
    one = client.post(ROOT + "/dictionary/words/proposals", json={"text": "단어\t약어\n구매\tBUY\n판매\tSEL", "saved_by": "가", "base": base}).json()
    base = client.get(ROOT + "/dictionary").json()["words"]["fingerprint"]
    client.post(ROOT + "/dictionary/words/proposals", json={"text": "단어\t약어\n재고\tSTK", "saved_by": "나", "base": base, "label": "둘째"})
    pending = client.get(ROOT + "/changes", params={"column_filter": rule(author=values("가"))}).json()
    assert pending["total"] == 2 and {item["name"] for item in pending["items"]} == {"구매", "판매"}
    assert client.get(ROOT + "/changes", params={"column_filter": rule(name=contains("재"), author=values("나"))}).json()["total"] == 1
    assert client.get(ROOT + "/changes", params={"facet": "author"}).json() == {"values": ["가", "나"], "partial": False}
    assert client.get(ROOT + "/changes", params={"facet": "author", "column_filter": rule(author=values("가"), name=values("재고"))}).json()["values"] == ["나"]
    assert client.get(ROOT + "/changes", params={"column_filter": rule(content=contains("buy"))}).json()["total"] == 1
    approved = client.post(ROOT + "/review", headers={"X-Standards-Key": "synthetic-admin-key"},
                           json={"batch": one["batch"], "all_pending": one["count"], "decision": "rejected", "reviewer": "검토", "note": "반려"})
    assert approved.status_code == 200
    history = client.get(ROOT + "/changes", params={"status": "history", "column_filter": rule(status=values("rejected"), reviewer=values("검토"))}).json()
    assert history["total"] == 2
    assert client.get(ROOT + "/changes", params={"status": "history", "facet": "status"}).json()["values"] == ["approved", "rejected"]
