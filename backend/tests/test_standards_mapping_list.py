"""원천 매핑 현황: 한 목록으로 모으기, 원천 키로 행 더하기, DEL_YN 삭제와 관리자 복원, 용어가 빈 행 거르기."""
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.standards import designs
from main import create_app

ROOT = "/api/standards"
KEY = {"X-Standards-Key": "synthetic-admin-key"}
COLUMNS = "시스템\t스키마\t테이블\t컬럼\t기존 한글명\n"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", KEY["X-Standards-Key"])
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as session:
        yield session


def sheet(client, text, label):
    res = client.post(ROOT + "/columns", json={"text": COLUMNS + text, "shared": True, "label": label})
    assert res.is_success, res.text
    return res.json()["design"]["id"]


def page(client, design, **params):
    return client.get(f"{ROOT}/designs/{design}", params=params).json()


def test_old_worksheets_merge_into_one_list_keyed_by_origin(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n고객\tCUST\n번호\tNO")
    sheet(client, "MES\tA\tORD\tCUST_NO\t고객 번호\nMES\tA\tORD\tMEMO\t", "첫 작업표")
    sheet(client, "MES\tA\tORD\tCUST_NO\t\nERP\tB\tSO\tCUST_NO\t고객 번호", "둘째 작업표")
    design = client.get(ROOT + "/designs/master").json()["design"]
    assert client.get(ROOT + "/designs/master").json()["design"] == design
    rows = page(client, design)["rows"]
    assert [(r["system"], r["table"], r["column"]) for r in rows] == [("MES", "ORD", "CUST_NO"), ("MES", "ORD", "MEMO"), ("ERP", "SO", "CUST_NO")]
    assert [r["line"] for r in rows] == [1, 2, 3]
    assert (rows[0]["name"], rows[1]["name"], rows[2]["name"]) == ("고객 번호", "", "고객 번호")
    data = page(client, design, empty=True)
    assert data["matched"] == data["empty"] == 1 and data["rows"][0]["column"] == "MEMO"
    assert page(client, design, system="ERP")["matched"] == 1


def test_rows_are_added_by_origin_and_previewed_before_saving(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n고객\tCUST\n번호\tNO")
    design = client.get(ROOT + "/designs/master").json()["design"]
    body = {"text": COLUMNS + "MES\tA\tORD\tCUST_NO\t고객 번호\nMES\tA\tORD\tCUST_NO\t\nMES\t\t\tLOOSE\t\nWMS\tA\tIN\tQTY\t",
            "area": "물류"}
    preview = client.post(f"{ROOT}/designs/{design}/rows", json=body).json()
    assert (preview["added"], preview["same"], preview["invalid_count"]) == (2, 1, 1)
    assert page(client, design)["matched"] == 0
    saved = client.post(f"{ROOT}/designs/{design}/rows", params={"apply": True}, json=body).json()
    assert saved["added"] == 2
    rows = page(client, design)["rows"]
    assert [(r["line"], r["column"], r["name"], r["abbr"], r["area"]) for r in rows] == [
        (1, "CUST_NO", "고객 번호", "CUST_NO", "물류"), (2, "QTY", "", "", "물류")]
    again = client.post(f"{ROOT}/designs/{design}/rows", params={"apply": True}, json=body)
    assert again.status_code == 422


def test_master_spaces_dictionary_words_without_changing_manual_or_linked_names(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\t영문명\n기록자\tAUTH\tAuthor\nID\tID\tIdentifier\n번호\tNO\tNumber")
    publish_standard(client, "terms", "용어\t영문 약어\t원천 매핑 현황\n기록자번호\tAUTH_NO\tSYS.T.LINKED")
    design = client.get(ROOT + "/designs/master").json()["design"]
    url = f"{ROOT}/designs/{design}"
    data = "\n".join("SYS\t\tT\t" + text for text in [
        "AUTH_ID_NO\t", "AUTHOR_ID_NO\t", "LEGACY\t기록자ID번호", "AUTH1_ID_NO\t", "LINKED\t", "EDIT\t"])
    client.post(url + "/rows?apply=true", json={"text": COLUMNS + data}).raise_for_status()
    rows = page(client, design)["rows"]
    for item in rows[:3]:
        assert (item["name"], item["abbr"], item["words"]) == ("기록자 ID 번호", "AUTH_ID_NO", "기록자+ID+번호")
        assert item["english"] == "Author Identifier Number" and item["origins"]["name"] == "words"
    assert rows[0]["candidates"] == ["기록자 ID 번호"]
    assert rows[2]["korean"] == "기록자ID번호"
    assert (rows[3]["name"], rows[3]["abbr"]) == ("기록자1 ID 번호", "AUTH1_ID_NO")
    assert page(client, design, q="기록자ID번호")["matched"] == 3
    client.patch(url, json={"edits": [{"line": 6, "version": 1, "values": {"name": "기록자ID번호"}}]}).raise_for_status()
    client.post(ROOT + "/dictionary/sync").raise_for_status()
    after = page(client, design)["rows"]
    assert [row["name"] for row in after[:4]] == [row["name"] for row in rows[:4]]
    assert [row["name"] for row in after[4:]] == ["기록자번호", "기록자ID번호"]
    assert client.post(ROOT + "/dictionary/sync").json()["master"]["changed"] == 0


def test_rows_are_deleted_with_del_yn_and_only_the_admin_restores(client):
    design = client.get(ROOT + "/designs/master").json()["design"]
    client.post(f"{ROOT}/designs/{design}/rows", params={"apply": True},
                json={"text": COLUMNS + "MES\tA\tORD\tA1\t\nMES\tA\tORD\tA2\t\nERP\tB\tSO\tB1\t"})
    info = page(client, design)
    gone = client.post(f"{ROOT}/designs/{design}/remove", json={
        "author": "모델링", "revision": info["design"]["revision"], "filters": {"system": "MES"}, "count": 2})
    assert gone.json()["count"] == 2
    data = page(client, design)
    assert data["matched"] == 1 and data["counts"]["deleted"] == 2 and data["systems"] == {"ERP": 1}
    removed = page(client, design, state="deleted")["rows"]
    assert [(r["column"], r["deleted"], r["deleted_by"]) for r in removed] == [("A1", "Y", "모델링"), ("A2", "Y", "모델링")]
    body = {"text": COLUMNS + "MES\tA\tORD\tA1\t"}
    assert client.post(f"{ROOT}/designs/{design}/rows", json=body).json()["deleted"] == 1
    assert client.post(f"{ROOT}/designs/{design}/restore", json={"lines": [1]}).status_code == 403
    assert client.post(f"{ROOT}/designs/{design}/restore", json={"lines": [1]}, headers=KEY).json()["count"] == 1
    assert [r["column"] for r in page(client, design)["rows"]] == ["A1", "B1"]
    assert client.post(f"{ROOT}/designs/{design}/restore", json={"lines": [1]}, headers=KEY).status_code == 409
    stale = client.post(f"{ROOT}/designs/{design}/remove", json={
        "author": "모델링", "revision": info["design"]["revision"], "lines": [3]})
    assert stale.status_code == 409


def test_pending_rows_cannot_be_deleted_and_approved_rows_keep_their_state_after_restore(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n고객\tCUST\n번호\tNO")
    publish_standard(client, "domains", "도메인 그룹\t표준 도메인\n번호\tV10")
    design = client.get(ROOT + "/designs/master").json()["design"]
    client.post(f"{ROOT}/designs/{design}/rows", params={"apply": True},
                json={"text": COLUMNS + "MES\tA\tORD\tCUST_NO\t고객 번호"})
    info = page(client, design)
    receipt = client.post(f"{ROOT}/designs/{design}/requests", json={
        "author": "모델링", "revision": info["design"]["revision"], "lines": [1]}).json()
    revision = page(client, design)["design"]["revision"]
    blocked = client.post(f"{ROOT}/designs/{design}/remove", json={"author": "모델링", "revision": revision, "lines": [1]})
    assert blocked.status_code == 409
    client.post(ROOT + "/review", headers=KEY, json={"reviewer": "관리자", "batch": receipt["batch"],
                                                    "all_pending": receipt["count"], "decision": "approved"})
    assert page(client, design)["rows"][0]["state"] == "approved"
    revision = page(client, design)["design"]["revision"]
    assert client.post(f"{ROOT}/designs/{design}/remove", json={"author": "모델링", "revision": revision, "lines": [1]}).is_success
    assert client.post(f"{ROOT}/designs/{design}/restore", json={"lines": [1]}, headers=KEY).is_success
    assert page(client, design)["rows"][0]["state"] == "approved"


def test_a_listed_sheet_marks_its_rows_deleted_and_counts_what_it_could_not_find(client):
    design = client.get(ROOT + "/designs/master").json()["design"]
    client.post(f"{ROOT}/designs/{design}/rows", params={"apply": True},
                json={"text": COLUMNS + "MES\tA\tORD\tA1\t\nMES\tA\tORD\tA2\t\nERP\tB\tSO\tB1\t"})
    body = {"text": COLUMNS + "MES\tA\tORD\tA2\t\nERP\tB\tSO\tNONE\t\n\t\t\tX\t"}
    url = f"{ROOT}/designs/{design}/rows/remove"
    result = client.post(url, json=body).json()
    preview = result.pop("preview")
    assert result == {"found": 1, "pending": 0, "missing": 1, "invalid_count": 1}
    assert client.post(url, params={"apply": True}, json=body).status_code == 422
    assert client.post(url, params={"apply": True, "author": "모델링", "preview": preview}, json=body).json()["found"] == 1
    assert [r["column"] for r in page(client, design)["rows"]] == ["A1", "B1"]
    assert client.post(url, params={"apply": True, "author": "모델링"}, json=body).status_code == 422


def test_practice_fills_tens_of_thousands_of_synthetic_source_rows_once(tmp_path):
    """실습 사전의 원천 매핑 현황은 비어 있지 않다: 여러 시스템의 합성 원천이 상태별로 섞여 들어오고, 다시 열어도 늘지 않는다."""
    from app.standards import practice
    store = practice.PracticeStore(tmp_path)
    practice.prepare(store)
    design = designs.master(store)
    first = designs.page(store, design)
    assert first["matched"] >= 30000 and len(first["systems"]) == 6
    assert {"linked", "ready", "missing"} <= set(first["counts"]) and 0 < first["empty"] < first["matched"] // 2
    lab = designs.page(store, design, empty=True, system="LAB", limit=5)
    assert lab["empty"] == lab["matched"] < first["empty"]
    blanks = lab["rows"]
    assert blanks and all(not row["name"] and row["system"] == "LAB" for row in blanks)
    designs.remove(store, design, SimpleNamespace(author="실습", revision=first["design"]["revision"], lines=[blanks[0]["line"]],
                                                  filters=None, count=None))
    practice.prepare(store)
    again = designs.page(store, design)
    assert again["matched"] == first["matched"] - 1 and again["counts"]["deleted"] == 1


def test_system_counts_include_unassigned_and_match_header_selection(client):
    design = sheet(client, "MES\tA\tT\tA\t\nERP\tB\tT\tB\t\n\tC\tT\tC\t", "합성")
    assert page(client, design)["systems"] == {"MES": 1, "ERP": 1, "": 1}
    picked = page(client, design, column_filter=json.dumps({"system": {"mode": "values", "values": ["", "MES"]}}))
    assert picked["empty"] == picked["matched"] == sum(picked["counts"].values()) == 2
