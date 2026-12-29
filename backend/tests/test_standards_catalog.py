import json
from datetime import date
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.standards.sheet_file import read_file
from app.standards.xlsx import workbook
from main import create_app

ROOT = "/api/standards"
AUTH = {"X-Standards-Key": "synthetic-admin-key"}
WORDS = "단어\t약어\t영문명\t분류어 여부\n고객\tCU\tCustomer\tN\n명\tNM\tName\tY"
DOMAINS = "분류어\t표준도메인\n명\tV10\n명\tV50"
TERMS = ("용어\t단어조합\t영문약어\t도메인\t원천매핑\t용어설명\n"
         "고객 명\t고객 + 명\tCU_NM\t명 V10\tSHOP.ORD.BUYER\t주문자\n"
         "고객2 명\t고객+2+명\tCU2_NM\t명 V10\tBILL.INV.BUYER\t청구 대상")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", AUTH["X-Standards-Key"])
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as c:
        yield c


def entries(c, kind="terms", q=""):
    return c.get(f"{ROOT}/dictionary/{kind}/entries", params={"q": q}).json()["entries"]


def proposal(c, kind, text="", **options):
    base = (c.get(ROOT + "/dictionary").json()[kind] or {}).get("fingerprint")
    res = c.post(f"{ROOT}/dictionary/{kind}/proposals", json={"text": text, "saved_by": "사용자", "base": base, **options})
    assert res.is_success, res.text
    return {"batch": res.json()["batch"], "all_pending": res.json()["count"]}


def approve(c, request, **extra):
    return c.post(ROOT + "/review", headers=AUTH, json={**request, "reviewer": "관리자", "decision": "approved", **extra})


def load(c, publish):
    for kind, text in (("words", WORDS), ("domains", DOMAINS), ("terms", TERMS)):
        publish(c, kind, text)


def test_combined_dictionary_download(client, publish_standard):
    today = date.today().strftime("%Y%m%d")
    load(client, publish_standard)
    assert client.post(ROOT + "/dictionary/sync").is_success
    result = client.get(ROOT + "/dictionary/xlsx")
    assert result.is_success
    assert unquote(result.headers["content-disposition"]).endswith(f"통합사전(용어,단어,도메인)_{today}.xlsx")
    sheets = read_file("all.xlsx", result.content)
    assert [s[0] for s in sheets] == ["용어사전", "단어사전", "도메인사전"]
    for kind, (_, _, text) in zip(("terms", "words", "domains"), sheets):
        single = client.get(f"{ROOT}/dictionary/{kind}/xlsx")
        assert unquote(single.headers["content-disposition"]).endswith(f"_{today}.xlsx")
        assert text == read_file("single.xlsx", single.content)[0][2]
        assert len(text.strip().splitlines()) == 3
    assert "구성 단어 ID" in sheets[0][2] and "SHOP.ORD.BUYER" in sheets[0][2]


def test_combined_dictionary_missing_sheets_keep_headers(client, publish_standard):
    publish_standard(client, "words", WORDS)
    result = client.get(ROOT + "/dictionary/xlsx")
    assert result.is_success
    sheets = read_file("all.xlsx", result.content)
    assert [len(text.strip().splitlines()) for _, _, text in sheets] == [1, 3, 1]


def test_excel_deleted_rows_are_kept_as_deleted_and_memos_cleaned(client, publish_standard):
    publish_standard(client, "words", WORDS)
    data = workbook([("단어", ["삭제여부", "단어", "약어", "정의", "분류어여부"],
                      [[" y ", "고객", "BAD", "", ""], ["N", "명", "NM", "(12/11 검토 요청 - 정의 수정) 명칭 (사람)", "Y"]])])
    raw = client.post(ROOT + "/file?filename=sheet.xlsx", content=data, headers={"content-type": "application/octet-stream"})
    text = raw.json()["sheets"][0]["text"]
    p = client.post(ROOT + "/dictionary/words/preview", json={"text": text}).json()
    assert p["count"] == p["deleted"] == 1 and next(r for r in p["sample"] if r["name"] == "명")["classifier"] == "Y"
    assert p["cleanups"][0]["after"] == "명칭 (사람)"
    req = proposal(client, "words", text, mode="replace", prefixes={"3": p["cleanups"][0]["prefix"]})
    assert req["all_pending"] == 2 and approve(client, req).is_success
    assert [(r["name"], r["description"]) for r in entries(client, "words")] == [("명", "명칭 (사람)")]
    gone = client.get(f"{ROOT}/dictionary/words/entries", params={"deleted": "only"}).json()
    assert [(r["name"], r["deleted"]) for r in gone["entries"]] == [("고객", "Y")] and gone["deleted"] == 1
    for kind, data in (("terms", "삭제여부\t용어\nY\t고객명"), ("words", "단어\t삭제여부\n명\tY")):
        p = client.post(ROOT + f"/dictionary/{kind}/preview", json={"text": data}).json()
        assert (p["count"], p["deleted"]) == (0, 1)


def test_mapping_identity_roundtrip_and_single_edit(client, publish_standard):
    load(client, publish_standard)
    rows = entries(client)
    assert len(rows) == 2 and len(rows[0]["sources"]) == 1
    assert entries(client, q="BILL.INV.BUYER")[0]["description"] == "청구 대상"
    assert client.post(ROOT + "/interpret", json={"text": "CU_NM"}).json()["rows"][0]["status"] == "term"
    assert client.post(ROOT + "/columns", json={"text": "시스템\t테이블\t컬럼\nSHOP\tORD\tBUYER"}).json()["rows"][0]["abbr"] == "CU_NM"
    for kind in ("terms", "domains"):
        data = client.get(f"{ROOT}/dictionary/{kind}/xlsx").content
        text = read_file("out.xlsx", data)[0][2]
        p = client.post(f"{ROOT}/dictionary/{kind}/preview", json={"text": text}).json()
        assert p["count"] == 2
        if kind == "terms":
            assert p["sample"][0]["sources"] == rows[0]["sources"]
        else:
            assert p["headers"] == ["도메인 그룹", "표준 도메인", "형식", "TYPE", "LENGTH", "비고", "DEL_YN"]
            assert (p["sample"][0]["format"], p["sample"][0]["type"], p["sample"][0]["length"]) == ("V", "VARCHAR", "10")
    req = proposal(client, "terms", mode="delete", original=rows[1]["name"], original_line=rows[1]["line"])
    assert approve(client, req).is_success and entries(client) == rows[:1]


def test_cascade_and_replacement_with_audit(client, publish_standard):
    load(client, publish_standard)
    req = proposal(client, "words", "단어\t약어\t영문명\n구매자\tBUY\tBuyer", mode="edit", original="고객")
    impact = client.post(ROOT + "/review/impact", json=req).json()
    assert len(impact["terms"]) == 2
    assert approve(client, req, impact=impact["version"]).is_success
    assert [(r["name"], r["abbr"], r["english"]) for r in entries(client)] == [
        ("구매자 명", "BUY_NM", "Buyer Name"), ("구매자 2 명", "BUY2_NM", "Buyer2 Name")]
    req = proposal(client, "domains", mode="delete", original="명", original_line=entries(client, "domains")[0]["line"])
    plan = client.post(ROOT + "/review/impact", json=req).json()
    assert approve(client, req, impact=plan["version"]).status_code == 409
    assert len(entries(client, "domains")) == 2
    replacements = {str(row["line"]): "명 V50" for row in entries(client)}
    assert approve(client, req, impact=plan["version"], replacements=replacements).is_success
    assert [r["domain"] for r in entries(client)] == ["명 V50", "명 V50"]
    history = client.get(ROOT + "/changes?status=history").json()["items"]
    assert sum(r["action"] == "edit" and r["kind"] == "terms" for r in history) == 4


def test_domain_rename_stale_requests_and_recheck(client, publish_standard):
    load(client, publish_standard)
    change = proposal(client, "domains", "분류어\t표준도메인\n명\tV30", mode="edit", original="명", original_line=2)
    old = client.post(ROOT + "/review/impact", json=change).json()
    pending = proposal(client, "terms", "용어\t단어 조합\t도메인\t원천매핑\n고객4명\t고객+4+명\t명 V10\tWEB.T.NM")
    extra = proposal(client, "terms", "용어\t단어 조합\t도메인\t원천매핑\n고객3명\t고객+3+명\tV10\tAPP.T.NAME")
    assert approve(client, extra).is_success
    assert approve(client, change, impact=old["version"]).status_code == 409
    fresh = client.post(ROOT + "/review/impact", json=change).json()
    assert len(fresh["terms"]) == 3
    assert approve(client, change, impact=fresh["version"]).is_success
    assert approve(client, pending).status_code == 409
    assert {t["domain"] for t in entries(client)} == {"명 V30"}
    rename = proposal(client, "words", "단어\t약어\t분류어여부\n이름\tNAME\tY", mode="edit", original="명")
    assert approve(client, rename).is_success
    assert {t["domain"] for t in entries(client)} == {"이름 V30"}
    assert {t["abbr"] for t in entries(client)} == {"CU_NAME", "CU2_NAME", "CU3_NAME"}
    assert {d["name"] for d in entries(client, "domains")} == {"이름"}
    assert approve(client, proposal(client, "words", mode="delete", original="이름")).status_code == 409


def test_compose_adding_missing_words_and_multiple_source_rows(client, publish_standard):
    text = ("ID\t용어\t단어조합\t시스템\t테이블명\t컬럼명\t용어설명\n"
            "T1\t고객명\t고객+명\tAPP\tTAB\tNAME\t확인\n"
            "T1\t고객명\t고객+명\tWEB\tORD\tNM\t확인")
    publish_standard(client, "terms", text)
    assert len(entries(client)) == 1 and len(entries(client)[0]["sources"]) == 2
    publish_standard(client, "words", WORDS)
    publish_standard(client, "domains", DOMAINS)
    composed = client.get(ROOT + "/dictionary/compose", params={"name": "고객명"}).json()
    assert composed["domains"] == ["명 V10", "명 V50"] and composed["classifier"]
    assert entries(client)[0]["abbr"] == composed["abbr"] == "CU_NM"
    assert entries(client)[0]["english"] == "Customer Name"


def test_inspect_only_quotes_prefixes_and_omits_deleted_rows(client):
    calls = []

    def chat(prompt, data):
        calls.append(json.loads(data))
        return json.dumps({"memos": [{"id": 2, "quote": "지어낸 문구"}, {"id": 3, "quote": "담당자 확인:"},
                                     {"id": 4, "quote": "업무 내용"}]})

    client.app.state.standards_chat = lambda: chat
    text = "삭제여부\t단어\t정의\nY\t제외\t보내지 않음\nN\t명\t담당자 확인: 명칭\nN\t등급\t중요한 업무 내용"
    assert client.post(ROOT + "/dictionary/words/preview", json={"text": text}).is_success
    assert not calls
    result = client.post(ROOT + "/dictionary/words/inspect", json={"text": text}).json()
    assert len(calls) == 1 and "보내지 않음" not in str(calls)
    assert len(result["cleanups"]) == 1 and result["cleanups"][0]["after"] == "명칭"
    assert not client.get(ROOT + "/batches").json()
    bad = client.post(ROOT + "/dictionary/words/proposals", json={"text": text, "base": None, "saved_by": "나",
                                                                   "prefixes": {"3": "잘못된 앞부분"}})
    assert bad.status_code == 422


def test_check_and_import_join_a_name_across_origins(client, publish_standard):
    load(client, publish_standard)
    before = entries(client)
    text = "용어\t단어조합\t원천매핑\n고객 명\t고객+명\tFRONT.T.NM\n고객 명\t고객+명\tBACK.T.NM"
    rows = client.post(ROOT + "/terms/check", json={"text": text}).json()["rows"]
    assert all("registered_name" in row["codes"] for row in rows)
    assert "added_source" in rows[1]["codes"] and "duplicate_name" not in rows[1]["codes"]
    preview = client.post(ROOT + "/dictionary/terms/preview", json={"text": text}).json()
    assert preview["blocking_error"] is None and preview["count"] == 1
    receipt = client.post(ROOT + "/dictionary/terms/proposals", json={
        "text": text, "saved_by": "담당", "base": client.get(ROOT + "/dictionary").json()["terms"]["fingerprint"]}).json()
    assert receipt["counts"] == {"edit": 1}
    [change] = client.get(ROOT + "/changes").json()["items"]
    added = {source["system"] for source in change["after"]["sources"]} - {source["system"] for source in change["before"]["sources"]}
    assert added == {"FRONT", "BACK"} and len(entries(client)) == len(before)


def test_system_counts_group_each_term_once_and_expose_incomplete_mappings(client, publish_standard):
    text = TERMS + "\n주문명\t주문+명\tORD_NM\t명 V10\tORDER.NAME\t주문 표기\n상품명\t상품+명\tITEM_NM\t명 V10\t\t상품 표기"
    publish_standard(client, "terms", text)
    url = ROOT + "/dictionary/terms/entries"
    data = client.get(url, params={"system": "shop"}).json()
    assert data["systems"] == {"SHOP": 1, "BILL": 1} and data["matched"] == 1
    assert data["incomplete"] == 2
    pending = client.get(url, params={"incomplete": True}).json()
    assert [e["name"] for e in pending["entries"]] == ["주문명", "상품명"]


def test_pending_domains_accept_later_classifier_approval(client):
    pending = proposal(client, "domains", DOMAINS)
    words = proposal(client, "words", WORDS)
    assert client.post(ROOT + "/review/impact", json=pending).is_success
    assert approve(client, words).is_success
    plan = client.post(ROOT + "/review/impact", json=pending)
    assert plan.is_success, plan.text
    assert client.post(ROOT + "/dictionary/sync").is_success
    assert approve(client, pending, impact=plan.json()["version"]).is_success
    assert {d["domain"] for d in entries(client, "domains")} == {"V10", "V50"}


def test_pending_domain_rechecks_classifier_and_still_blocks_a_conflicting_group(client):
    pending = proposal(client, "domains", DOMAINS + "\n번호\tV20")
    assert approve(client, proposal(client, "words", WORDS + "\n번호\tNO\tNumber\tN")).is_success
    result = approve(client, pending)
    assert result.status_code == 409 and "번호" in result.json()["detail"] and "Y" in result.json()["detail"]
    assert entries(client, "domains") == []
    assert approve(client, proposal(client, "words", "단어\t분류어 여부\n번호\tY")).is_success
    assert approve(client, pending).is_success
    assert len(entries(client, "domains")) == 3


def test_later_classifier_does_not_override_an_approved_domain(client):
    pending = proposal(client, "domains", DOMAINS)
    assert approve(client, proposal(client, "words", WORDS)).is_success
    other = proposal(client, "domains", "분류어\t표준도메인\t비고\n명\tV10\t승인본")
    assert approve(client, other).is_success
    result = approve(client, pending)
    assert result.status_code == 409 and "겹칩니다" in result.json()["detail"]
    assert [d["note"] for d in entries(client, "domains")] == ["승인본"]


def test_pending_domain_losing_its_classifier_is_blocked(client):
    assert approve(client, proposal(client, "words", WORDS)).is_success
    pending = proposal(client, "domains", DOMAINS)
    assert approve(client, proposal(client, "words", mode="delete", original="명")).is_success
    assert approve(client, pending).status_code == 409


def test_corrected_domain_preview_cascades_and_deletions_stay_locked(client, publish_standard):
    load(client, publish_standard)
    req = proposal(client, "domains", "분류어\t표준도메인\n명\tV12", mode="edit", original="명", original_line=2)
    def target(batch):
        row = client.get(ROOT + "/changes", params={"batch": batch["batch"]}).json()["items"][0]
        return {"batch": batch["batch"], "ids": [row["id"]], "corrections": {str(row["id"]): {"domain": "V20"}}}

    body = target(req)
    impact = client.post(ROOT + "/review/impact", json=body).json()
    assert len(impact["terms"]) == 2 and all(r["after"]["domain"] == "명 V20" for r in impact["terms"])
    assert approve(client, body, impact=impact["version"]).is_success
    assert all(row["domain"] == "명 V20" for row in entries(client))
    assert next(d for d in entries(client, "domains") if d["domain"] == "V20")["length"] == "20"
    delete = proposal(client, "domains", mode="delete", original="명", original_line=2)
    assert client.post(ROOT + "/review/impact", json=target(delete)).status_code == 422
