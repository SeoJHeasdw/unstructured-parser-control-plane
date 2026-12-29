"""사전 열(유의어·비고·형식·TYPE·LENGTH), DEL_YN 삭제와 관리자 복원, 계산 열 동기화."""
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.standards.dictionary import DOMAIN_FIELDS, TERM_FIELDS, WORD_FIELDS, build_domains, build_terms, build_words, source_path
from app.standards.sheet_file import read_file
from app.standards.table import read_pasted
from main import create_app

ROOT = "/api/standards"
AUTH = {"X-Standards-Key": "synthetic-admin-key"}
WORDS = ("단어명\t영문 약어\t영문\t분류어 여부\t동의어\t유의어\n"
         "접수\tRCPT\tReceipt\tN\t수령\t등록\n등록\tREG\tRegistration\tN\t\t접수\n"
         "일자\tDT\tDate\tY\t\t\n번호\tNO\tNumber\tY\t\t")
DOMAINS = "도메인 그룹\t표준 도메인\n일자\tV8\n번호\tV10"
TERMS = ("용어\t단어 조합\t영문 약어\t도메인\t원천 매핑 현황\n"
         "접수 일자\t접수+일자\tRCPT_DT\t일자 V8\tERP.SO.RCPT_DT\n"
         "등록 번호\t등록+번호\tREG_NO\t번호 V10\tMES.ITEM.REG_NO")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", AUTH["X-Standards-Key"])
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as c:
        yield c


def listing(c, kind, **params):
    return c.get(f"{ROOT}/dictionary/{kind}/entries", params=params).json()


def request(c, kind, text="", **options):
    base = (c.get(ROOT + "/dictionary").json()[kind] or {}).get("fingerprint")
    res = c.post(f"{ROOT}/dictionary/{kind}/proposals", json={"text": text, "saved_by": "모델링", "base": base, **options})
    assert res.is_success, res.text
    return res.json()


def approve(c, receipt, **extra):
    body = {"batch": receipt["batch"], "all_pending": receipt["count"], "reviewer": "관리자", "decision": "approved", **extra}
    return c.post(ROOT + "/review", headers=AUTH, json=body)


def load(c):
    for kind, text in (("words", WORDS), ("domains", DOMAINS), ("terms", TERMS)):
        assert approve(c, request(c, kind, text)).is_success


def test_domain_columns_fill_from_the_standard_domain_and_flag_disagreements():
    text = ("도메인 그룹\t표준 도메인\t형식\tTYPE\tLENGTH\n"
            "번호\t번호V10\t\t\t\n금액\t\tN\t\t12, 2\n일시\tDTM\t\tTIMESTAMP\t\n"
            "코드\tV8\t\tVARCHAR2\t10\n수량\tI10\tX\t\t\n여부\tC1\t\tBLOB\t")
    items, issues = build_domains(read_pasted(text, DOMAIN_FIELDS))
    rows = {item.name: (item.domain, item.format, item.type, item.length) for item in items}
    assert rows["번호"] == ("번호V10", "V", "VARCHAR", "10")
    assert rows["금액"] == ("N(12,2)", "N", "NUMERIC", "12,2")
    assert rows["일시"] == ("DTM", "DTM", "TIMESTAMP", "")
    assert {(i.name, i.code) for i in issues} == {("코드", "format_mismatch"), ("수량", "format_mismatch"),
                                                ("수량", "unknown_format"), ("여부", "format_mismatch")}


def test_synonyms_stay_out_and_similar_words_must_be_linked_both_ways():
    text = WORDS + "\n수령\tRCV\tReceive\tN\t\t\n상차\tLOAD\tLoading\tN\t\t적재, 출고"
    words, issues = build_words(read_pasted(text, WORD_FIELDS))
    assert [w.similar for w in words if w.name == "접수"] == [("등록",)]
    codes = {(i.name, i.code, i.detail) for i in issues}
    assert ("접수", "alias_is_word", "수령 → 표준단어 수령") in codes
    assert {("상차", "similar_unknown", "적재"), ("상차", "similar_unknown", "출고")} <= codes
    assert not any(i.code == "similar_one_way" for i in issues)
    _, issues = build_words(read_pasted("단어\t약어\t유의어\n접수\tRCPT\t등록\n등록\tREG\t", WORD_FIELDS))
    assert [(i.name, i.code) for i in issues] == [("접수", "similar_one_way")]


def test_delete_marks_del_yn_and_only_the_admin_restores(client):
    load(client)
    term = listing(client, "terms")["entries"][1]
    assert approve(client, request(client, "terms", mode="delete", original=term["name"], original_line=term["line"])).is_success
    assert [t["name"] for t in listing(client, "terms")["entries"]] == ["접수 일자"]
    gone = listing(client, "terms", deleted="only")
    assert gone["deleted"] == 1 and gone["entries"][0]["deleted"] == "Y" and gone["entries"][0]["sources"] == term["sources"]
    assert gone["systems"] == {"MES": 1}
    assert listing(client, "terms", q="mes.item 등록")["matched"] == 0
    combined = listing(client, "terms", q="mes.item 등록", deleted="include")
    assert combined["systems"] == {"ERP": 1, "MES": 1} and combined["matched"] == 1
    assert client.get(ROOT + "/dictionary").json()["terms"]["count"] == 1
    assert client.post(ROOT + "/columns", json={"text": "시스템\t테이블\t컬럼\nMES\tITEM\tREG_NO"}).json()["rows"][0]["name"] != "등록 번호"
    edit = client.post(ROOT + "/dictionary/terms/proposals", json={
        "mode": "cells", "base": client.get(ROOT + "/dictionary").json()["terms"]["fingerprint"],
        "saved_by": "모델링", "edits": [{"line": term["line"], "values": {"note": "다시 씀"}}]})
    assert edit.status_code == 409
    body = {"lines": [term["line"]], "reviewer": "관리자", "note": "잘못 지움"}
    assert client.post(ROOT + "/dictionary/terms/restore", json=body).status_code == 403
    assert client.post(ROOT + "/dictionary/terms/restore", json=body, headers=AUTH).json()["count"] == 1
    assert [t["name"] for t in listing(client, "terms")["entries"]] == ["접수 일자", "등록 번호"]
    assert client.post(ROOT + "/dictionary/terms/restore", json=body, headers=AUTH).status_code == 409
    history = client.get(ROOT + "/changes", params={"status": "history", "action": "restore"}).json()["items"]
    assert [(h["name"], h["note"], h["before"]["deleted"], h["after"]["deleted"]) for h in history] == [("등록 번호", "잘못 지움", "Y", "")]


def test_adding_a_deleted_word_again_restores_it_through_approval(client):
    load(client)
    assert approve(client, request(client, "words", "단어\t약어\n수량\tQTY")).is_success
    assert approve(client, request(client, "words", mode="delete", original="수량")).is_success
    assert "수량" not in [w["name"] for w in listing(client, "words")["entries"]]
    base = client.get(ROOT + "/dictionary").json()["words"]["fingerprint"]
    merged = client.post(ROOT + "/dictionary/words/proposals", json={"text": "단어\t약어\n수량\tQTY", "saved_by": "모델링", "base": base})
    assert merged.status_code == 422
    receipt = request(client, "words", "단어\t약어\t영문\n수량\tQTY\tQuantity", mode="add")
    assert receipt["counts"] == {"edit": 1}
    assert approve(client, receipt).is_success
    row = next(w for w in listing(client, "words")["entries"] if w["name"] == "수량")
    assert (row["english"], row["deleted"]) == ("Quantity", "")


def test_sync_counts_terms_and_systems_per_word_and_reports_when_stale(client):
    load(client)
    before = listing(client, "words")
    assert before["sync"]["synced"] is None and "usage" not in before["entries"][0]
    state = client.post(ROOT + "/dictionary/sync", params={"by": "모델링"}).json()
    assert state["stale"] is False and state["by"] == "모델링"
    rows = {w["name"]: (w["systems"], w["usage"]) for w in listing(client, "words")["entries"]}
    assert rows == {"접수": ("ERP", 1), "등록": ("MES", 1), "일자": ("ERP", 1), "번호": ("MES", 1)}
    terms = {t["name"]: t["systems"] for t in listing(client, "terms")["entries"]}
    assert terms == {"접수 일자": "ERP", "등록 번호": "MES"}
    assert approve(client, request(client, "terms", "용어\t단어 조합\t도메인\t원천 매핑 현황\n접수 번호\t접수+번호\t번호 V10\tWMS.IN.RCPT_NO")).is_success
    assert listing(client, "words")["sync"]["stale"] is True
    assert listing(client, "terms", q="wms.in 접수")["matched"] == 1
    assert listing(client, "words", q="WMS")["matched"] == 0
    client.post(ROOT + "/dictionary/sync")
    usage = {w["name"]: w["usage"] for w in listing(client, "words", column_filter='{"usage":{"mode":"values","values":["2"]}}')["entries"]}
    assert usage == {"접수": 2, "번호": 2}
    assert listing(client, "words", q="WMS")["matched"] == 2


def test_exported_dictionaries_read_back_without_taking_computed_columns_as_sources(client):
    load(client)
    assert approve(client, request(client, "words", "단어\t약어\n수량\tQTY")).is_success
    assert approve(client, request(client, "words", mode="delete", original="수량")).is_success
    client.post(ROOT + "/dictionary/sync")
    for kind, count in (("words", 4), ("terms", 2), ("domains", 2)):
        data = client.get(f"{ROOT}/dictionary/{kind}/xlsx").content
        text = read_file("out.xlsx", data)[0][2]
        assert text.splitlines()[0].endswith("DEL_YN") or kind != "domains"
        p = client.post(f"{ROOT}/dictionary/{kind}/preview", json={"text": text}).json()
        assert p["count"] == count and p["deleted"] == (kind == "words") and not p["issue_counts"].get("invalid_source")
        if kind == "terms":
            assert p["sample"][0]["sources"] == listing(client, "terms")["entries"][0]["sources"]
        receipt = client.post(f"{ROOT}/dictionary/{kind}/proposals", json={
            "text": text, "saved_by": "모델링", "base": client.get(ROOT + "/dictionary").json()[kind]["fingerprint"]})
        assert receipt.status_code == 422 and "달라진 항목이 없습니다" in receipt.json()["detail"]


def _term_sources(text):
    items, issues = build_terms(read_pasted(text, TERM_FIELDS))
    return [[source_path(s) for s in item.sources] for item in items], [(i.code, i.detail) for i in issues]


def test_term_sources_come_only_from_cells_that_form_a_path():
    """머리글에 시스템·테이블이 든 다른 열이 원천 열로 잡혀도 원천 매핑 현황의 경로를 그대로 쓴다."""
    head = "용어\t영문 약어\t원천 매핑 현황\t시스템\n"
    assert _term_sources(head + "고객 번호\tCUST_NO\tSHOP.ORD.BUYER\tSHOP") == ([["SHOP.ORD.BUYER"]], [])
    assert _term_sources(head + "고객 번호\tCUST_NO\tSHOP.ORD.BUYER\tERP") == (
        [["SHOP.ORD.BUYER"]], [("system_only", "시스템 'ERP'(D2 · 시스템)")])
    assert _term_sources(head.replace("시스템", "시스템 구분") + "고객 번호\tCUST_NO\tSHOP.ORD.BUYER\tERP") == ([["SHOP.ORD.BUYER"]], [])
    whole = "용어\t영문 약어\t원천(시스템.테이블.컬럼)\n고객 번호\tCUST_NO\tSHOP.ORD.BUYER, SHOP.HIST.BUYER"
    assert _term_sources(whole) == ([["SHOP.ORD.BUYER", "SHOP.HIST.BUYER"]], [("multiple_sources", "SHOP.ORD.BUYER, SHOP.HIST.BUYER")])
    assert _term_sources("용어\t영문 약어\t원천 매핑 현황\n고객 번호\tCUST_NO\tSHOP\uff0eORD\uff0eBUYER\u200b") == ([["SHOP.ORD.BUYER"]], [])
    assert _term_sources("용어\t영문 약어\t원천 매핑 현황\t테이블 수\n고객 번호\tCUST_NO\tSHOP.ORD.BUYER\t3") == ([["SHOP.ORD.BUYER"]], [])
    split = "용어\t영문 약어\t시스템\t테이블\t컬럼\n고객 번호\tCUST_NO\tSHOP\t\tBUYER"
    assert _term_sources(split)[1] == [("invalid_source", "시스템 'SHOP'(C2 · 시스템) · 테이블 빈 칸(D2 · 테이블) · 컬럼 'BUYER'(E2 · 컬럼) · 테이블 누락")]
    # 빈 시스템 칸을 =C2&"."&E2&"."&F2 로 이어 붙인 값: 점은 둘이지만 시스템이 없다.
    joined = "용어\t영문 약어\t원천 매핑 현황\n설비 번호\tEQUIP_NO\t.EQUIPMENT.EQNO, .EQUIPMENT.EQNO"
    assert _term_sources(joined) == ([["EQUIPMENT.EQNO"]], [("missing_system", "EQUIPMENT.EQNO")])


def test_a_schema_is_read_from_a_four_part_path_or_its_own_column():
    path = "용어\t영문 약어\t원천 매핑 현황\n고객 번호\tCUST_NO\tSHOP.OPS.ORD.BUYER, SHOP.ORD.BUYER, .OPS.HIST.BUYER"
    assert _term_sources(path) == ([["SHOP.OPS.ORD.BUYER", ".OPS.HIST.BUYER"]], [("missing_system", ".OPS.HIST.BUYER"), ("multiple_sources", "SHOP.OPS.ORD.BUYER, .OPS.HIST.BUYER")])
    split = "용어\t영문 약어\t원천 시스템\t원천 스키마\t원천 테이블\t원천 컬럼\n고객 번호\tCUST_NO\tSHOP\tOPS\tORD\tBUYER"
    assert _term_sources(split) == ([["SHOP.OPS.ORD.BUYER"]], [])


def test_blocked_source_names_the_value_and_its_column(client):
    text = "용어\t영문 약어\t원천 매핑 현황\n고객 번호\tCUST_NO\tSHOP.ORD.BUYER.\n"
    res = client.post(f"{ROOT}/dictionary/terms/proposals", json={"text": text, "saved_by": "모델링", "base": None})
    assert res.status_code == 422
    assert res.json()["detail"] == "2줄 고객 번호 · 원천은 시스템.테이블.컬럼 또는 시스템.스키마.테이블.컬럼 형식으로 입력하세요 · 'SHOP.ORD.BUYER.'(C2 · 원천 매핑 현황) · 컬럼 누락"


def test_valid_mapping_in_i2_ignores_unrelated_headers(client):
    from app.standards.xlsx import workbook

    headers = ["ID", "용어", "영문명", "영문 약어", "용어 설명", "비고", "관련 시스템", "테이블 수", "원천 매핑 현황"]
    row = ["1", "주문 번호", "Order Number", "ORD_NO", "", "", "SHOP", 3, "SHOP.ORD.NO"]
    data = workbook([("용어", headers, [row])])
    res = client.post(ROOT + "/file?filename=terms.xlsx", content=data, headers={"Content-Type": "application/octet-stream"})
    text = res.json()["sheets"][0]["text"]
    url = ROOT + "/dictionary/terms"
    preview = client.post(url + "/preview", json={"text": text}).json()
    receipt = request(client, "terms", text, columns=preview["columns"], has_header=True)
    assert preview["columns"]["table"] is None and preview["columns"]["sources"] == 8
    assert approve(client, receipt).is_success
    assert listing(client, "terms")["entries"][0]["sources"] == [{"system": "SHOP", "table": "ORD", "column": "NO"}]
    manual = {**preview["columns"], "table": 7}
    problem = client.post(url + "/preview", json={"text": text, "columns": manual}).json()
    assert "H2" in problem["blocking_error"] and "테이블 수" in problem["blocking_error"]


def test_source_error_survives_preview_limit_and_names_the_empty_part(client):
    text = "용어\t원천 매핑 현황\n" + "".join(f"항목{i}\t\n" for i in range(501)) + "번호\tSHOP..NO"
    url = ROOT + "/dictionary/terms"
    preview = client.post(url + "/preview", json={"text": text}).json()
    res = client.post(url + "/proposals", json={"text": text, "saved_by": "검토자", "base": None})
    assert res.status_code == 422 and res.json()["detail"] == preview["blocking_error"]
    assert all(s in res.json()["detail"] for s in ["B503", "SHOP..NO", "테이블 누락"])


def test_combined_and_split_sources_keep_exact_matches_only():
    headers = "용어\t약어\t원천(시스템.테이블.컬럼)\t원천 시스템명\t원천 테이블명\t원천 컬럼명\n"
    row = "번호\tNO\tSHOP.ORD.NO\tAPP\tITEM\tID"
    assert _term_sources(headers + row) == ([["SHOP.ORD.NO", "APP.ITEM.ID"]], [("multiple_sources", "SHOP.ORD.NO, APP.ITEM.ID")])
    extra = headers.replace("원천 시스템명", "관련 시스템").replace("원천 테이블명", "테이블 설명").replace("원천 컬럼명", "원천 컬럼 수")
    assert _term_sources(extra + row) == ([["SHOP.ORD.NO"]], [])
