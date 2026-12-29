"""원천 경로를 읽는 법(점이 든 컬럼명)과, 승인된 용어의 원천을 원천 마스터에 더하는 동기화."""
import json

import pytest

from app.standards import designs, naming, usage
from app.standards.dictionary import TERM_FIELDS, build_terms, read_path, source_path
from app.standards.store import StandardsStore
from app.standards.table import read_pasted
from tests.test_shared_governance import client
from tests.test_standards_governance import ROOT, KEY, WORDS, TERMS, decide, entries, propose

DOTTED = "VLT.COPY_TRACE.kind__r.name__x"
SOURCE = {"system": "VLT", "table": "COPY_TRACE", "column": "kind__r.name__x"}
HEAD = "용어 ID\t용어\t단어 조합\t영문 약어\t원천 매핑 현황\n"
ROWS = "시스템\t테이블\t컬럼\t자료형\t기존 한글명\t기존 설명\n"


def read(text):
    items, issues = build_terms(read_pasted(text, TERM_FIELDS))
    return [list(item.sources) for item in items], [(issue.code, issue.detail) for issue in issues]


def master(client):
    design = client.get(ROOT + "/designs/master").json()["design"]
    return f"{ROOT}/designs/{design}"


def rows(client, **params):
    return client.get(master(client), params=params).json()["rows"]


def sync(client):
    return client.post(ROOT + "/dictionary/sync").json()["master"]


@pytest.mark.parametrize("text, expected", [
    ("SHOP.ORD.NO", ("SHOP", "ORD", "NO")),
    ("ORD.NO", ("", "ORD", "NO")),
    (".ORD.NO", ("", "ORD", "NO")),
    (DOTTED, tuple(SOURCE.values())),
    ("VLT.T.a.b.c", ("VLT", "T", "a.b.c")),
    (".T.a.b", ("", "T", "a.b")),
])
def test_dots_after_the_table_belong_to_the_column(text, expected):
    source = read_path(text)
    assert tuple(source.values()) == expected
    assert read_path(source_path(source)) == source
    sources, issues = read("용어\t영문 약어\t원천 매핑 현황\n사본 이름\tCPY_NM\t" + text)
    assert sources == [[source]]
    assert ("dotted_column" in {code for code, _ in issues}) == ("." in expected[2])


def test_split_cells_keep_a_dotted_column_and_reject_dots_elsewhere():
    split = "용어\t영문 약어\t시스템\t테이블\t컬럼\n사본 이름\tCPY_NM\t"
    sources, issues = read(split + "VLT\tCOPY_TRACE\tkind__r.name__x")
    assert sources == [[SOURCE]]
    assert issues == [("dotted_column", f"{DOTTED} · 테이블 COPY_TRACE · 컬럼 kind__r.name__x")]
    for cells, reason in (("VLT\tOWN.COPY_TRACE\tNO", "테이블에 구분 기호가 있음"), ("V.LT\tT\tNO", "시스템에 구분 기호가 있음"),
                          ("VLT\tT\ta..b", "컬럼 누락"), ("VLT\tT\ta.b.", "컬럼 누락")):
        sources, [(code, detail)] = read(split + cells)
        assert (sources, code) == ([[]], "invalid_source") and detail.endswith(reason)


def test_a_dotted_column_survives_approval_and_links_to_the_master(client, publish_standard):
    """승인할 때 사전 전체를 글로 바꿔 다시 읽어도 컬럼이 쪼개지지 않고, 원천 마스터의 같은 컬럼과 이어진다."""
    publish_standard(client, "words", WORDS)
    client.post(master(client) + "/rows?apply=true", json={"text": ROWS + "VLT\tCOPY_TRACE\tkind__r.name__x\t\t\t"}).raise_for_status()
    text = HEAD + f"T1\t설비 번호\t설비+번호\tEQUIP_NO\t{DOTTED}"
    preview = client.post(ROOT + "/dictionary/terms/preview", json={"text": text}).json()
    assert not preview["blocking_error"] and preview["issue_counts"]["dotted_column"] == 1
    decide(client, propose(client, "terms", text=text).json())
    decide(client, propose(client, "terms", mode="cells", edits=[{"line": 2, "values": {"note": "다시 승인"}}]).json())
    assert entries(client, "terms")[0]["sources"] == [SOURCE]
    assert sync(client)["linked"] == 1
    row, = rows(client)
    assert (row["state"], row["name"], row["column"]) == ("linked", "설비 번호", "kind__r.name__x")


def test_a_row_with_a_dotted_column_can_be_requested(client, publish_standard):
    publish_standard(client, "words", WORDS)
    url = master(client)
    client.post(url + "/rows?apply=true", json={"text": ROWS + "VLT\tCOPY_TRACE\tkind__r.name__x\t\t설비 번호\t"}).raise_for_status()
    body = {"author": "담당자", "lines": [1], "revision": client.get(url).json()["design"]["revision"]}
    decide(client, client.post(url + "/requests", json=body).json())
    assert entries(client, "terms")[0]["sources"] == [SOURCE]


def test_a_dotted_column_is_interpreted_as_a_whole(client, publish_standard):
    """마지막 점 뒤만 보면 서로 다른 컬럼이 모두 같은 이름이 된다."""
    publish_standard(client, "words", WORDS)
    text = ROWS + "VLT\tT\tequip.no\t\t\t\nVLT\tT\tast.no\t\t\t"
    client.post(master(client) + "/rows?apply=true", json={"text": text}).raise_for_status()
    assert [r["name"] for r in rows(client)] == ["설비 번호", "자산 번호"]
    assert naming.column_tokens("SHOP.ORD.EQUIP_NO", whole=False)[0] == "EQUIP_NO"


def test_documents_match_a_dotted_column(client, publish_standard):
    publish_standard(client, "terms", HEAD + f"T1\t설비 번호\t\tEQUIP_NO\t{DOTTED}\nT2\t자산 번호\t\tAST_NO\tVLT.COPY_TRACE.owner__r.name__x")
    for name, content in (("a.txt", f"화면의 유형은 {DOTTED}에서 가져온다."), ("b.txt", "COPY_TRACE.kind__r.name__x 참고"),
                          ("c.tsv", "시스템\t테이블\t컬럼\nVLT\tCOPY_TRACE\tkind__r.name__x")):
        saved = client.post(ROOT + "/sources/file", params={"filename": name, "domain": "D"},
                            headers={"Content-Type": "application/octet-stream"}, content=content.encode()).json()
        hits = client.get(ROOT + "/relations", params={"kind": "source", "line": saved["id"]}).json()["hits"]
        assert [(h["term"], h["match"], h["token"]) for h in hits] == [
            (2, "테이블·컬럼 일치" if name == "b.txt" else "원천 경로 일치", "KIND__R.NAME__X")]
    origin = client.get(ROOT + "/relations", params={"kind": "origin", "path": DOTTED}).json()
    assert (origin["focus"]["system"], origin["focus"]["table"], origin["focus"]["label"]) == tuple(SOURCE.values())
    assert {n["label"] for n in origin["nodes"] if n["via"] == "같은 테이블"} == {"자산 번호"}


def test_terms_saved_with_a_schema_are_moved_once(client, publish_standard):
    """스키마 칸이 있던 판에서 잘못 나뉜 승인본·신청·이력을 바로잡는다. 스키마 없는 항목과 원천 마스터 행은 건드리지 않는다."""
    publish_standard(client, "terms", TERMS)
    pending = propose(client, "terms", mode="cells", edits=[{"line": 2, "values": {"note": "대기"}}]).json()
    client.post(master(client) + "/rows?apply=true", json={"text": ROWS + "ERP\tASSET\tAST_NO\t\t\t"}).raise_for_status()
    store = client.app.state.standards
    wrong = {"system": "VLT", "schema": "COPY_TRACE", "table": "kind__r", "column": "name__x"}
    owned = {"system": "ERP", "schema": "OWN", "table": "ASSET", "column": "AST_NO"}
    with store.session(write=True) as db:
        data = json.loads(db.execute("SELECT payload FROM published WHERE kind='terms'").fetchone()[0])
        data["entries"][0]["sources"], data["entries"][1]["sources"] = [wrong], [owned]
        db.execute("UPDATE published SET payload=? WHERE kind='terms'", (json.dumps(data, ensure_ascii=False),))
        change = json.loads(db.execute("SELECT proposed FROM changes WHERE batch=?", (pending["batch"],)).fetchone()[0])
        for column in ("prior", "proposed"):
            entry = {**change, "note": "" if column == "prior" else "대기", "sources": [wrong]}
            db.execute(f"UPDATE changes SET {column}=? WHERE batch=?", (json.dumps(entry, ensure_ascii=False), pending["batch"]))
        db.execute("UPDATE design_rows SET payload=json_set(payload,'$.schema','OWN')")
        db.execute("PRAGMA user_version=0")
    moved = StandardsStore(store.root.parent, files=store.files)
    assert [e["sources"] for e in moved.read("terms")["entries"]] == [[SOURCE], [{"system": "ERP", "table": "ASSET", "column": "AST_NO"}]]
    assert moved.read("terms")["fingerprint"] != data["fingerprint"]
    with moved.session() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 1
        kept = db.execute("SELECT prior,proposed FROM changes WHERE batch=?", (pending["batch"],)).fetchone()
        assert [json.loads(text)["sources"] for text in kept] == [[SOURCE]] * 2
    client.app.state.standards = moved
    decide(client, pending)
    assert (entries(client, "terms")[0]["sources"], entries(client, "terms")[0]["note"]) == ([SOURCE], "대기")
    assert [r["state"] for r in rows(client)] == ["linked"]


def test_sync_adds_the_sources_of_approved_terms_once(client, publish_standard):
    """용어 사전에만 적힌 원천이 원천 마스터 끝에 붙는다. 있던 행의 번호와 값은 그대로다."""
    publish_standard(client, "words", WORDS)
    client.post(master(client) + "/rows?apply=true", json={"text": ROWS + "MNT\tEQUIPMENT\tEQNO\tCHAR(10)\t\t\nMNT\tEQUIPMENT\tMEMO\t\t\t"}).raise_for_status()
    publish_standard(client, "terms", TERMS + f"\nT3\t설비 식별자\t설비+식별자\tEQUIP_IDF\t{DOTTED}\t")
    result = sync(client)
    assert (result["added"], result["linked"], result["skipped"]) == (2, 1, 0)
    assert [(r["line"], r["system"], r["column"], r["state"], r["name"]) for r in rows(client)] == [
        (1, "MNT", "EQNO", "linked", "설비 번호"), (2, "MNT", "MEMO", "missing", ""),
        (3, "ERP", "AST_NO", "linked", "자산 번호"), (4, "VLT", "kind__r.name__x", "linked", "설비 식별자")]
    page = client.get(master(client)).json()
    assert page["design"]["total"] == 4 and page["systems"] == {"MNT": 2, "ERP": 1, "VLT": 1}
    assert rows(client)[0]["datatype"] == "CHAR(10)" and rows(client)[3]["synced"]
    again = sync(client)
    assert (again["added"], again["changed"]) == (0, 0)
    assert client.get(master(client)).json()["design"]["revision"] == page["design"]["revision"]


def test_sync_reports_sources_it_does_not_add(client, publish_standard):
    """삭제(DEL_YN=Y)한 원천은 되살리지 않고, 시스템이 빠진 원천은 더하지 않는다."""
    publish_standard(client, "terms", HEAD + "T1\t설비 번호\t\tEQUIP_NO\tMNT.EQUIPMENT.EQNO\nT2\t자산 번호\t\tAST_NO\tASSET.AST_NO")
    assert sync(client)["added"] == 1
    revision = client.get(master(client)).json()["design"]["revision"]
    client.post(master(client) + "/remove", json={"author": "담당자", "revision": revision, "lines": [1]}).raise_for_status()
    result = sync(client)
    assert (result["added"], result["deleted"], result["no_system"]) == (0, 1, 1)
    assert rows(client) == [] and len(rows(client, state="deleted")) == 1
    client.post(master(client) + "/restore", headers=KEY, json={"lines": [1]}).raise_for_status()
    assert [r["state"] for r in rows(client)] == ["linked"]


def test_rows_from_the_dictionary_stay_and_take_facts_from_a_later_sheet(client, publish_standard):
    publish_standard(client, "words", WORDS)
    publish_standard(client, "terms", TERMS)
    assert sync(client)["added"] == 2
    url = master(client) + "/rows"
    sheet = {"text": ROWS + "MNT\tEQUIPMENT\tEQNO\tVARCHAR(20)\t설비 번호\t예전 설명\nMNT\tEQUIPMENT\tNEW\tDATE\t\t"}
    preview = client.post(url, json=sheet).json()
    assert (preview["added"], preview["filled"], preview["same"]) == (1, 1, 0)
    assert client.post(url + "?apply=true", json=sheet).json()["filled"] == 1
    first = rows(client)[0]
    assert (first["datatype"], first["korean"], first["name"], first["definition"], first["state"]) == (
        "VARCHAR(20)", "설비 번호", "설비 번호", "설비마다 매긴 번호", "linked")
    changed = {"text": ROWS + "MNT\tEQUIPMENT\tEQNO\tINT\t\t"}
    assert client.post(url, json=changed).json()["same"] == 1
    decide(client, propose(client, "terms", mode="cells", edits=[{"line": 2, "values": {"sources": "MNT.EQUIPMENT.EQ_ID"}}]).json())
    decide(client, propose(client, "terms", mode="delete", original="자산 번호").json())
    result = sync(client)
    assert (result["added"], result["unlinked"]) == (1, 2)
    assert [(r["column"], r["state"]) for r in rows(client)] == [
        ("EQNO", "ready"), ("AST_NO", "ready"), ("NEW", "missing"), ("EQ_ID", "linked")]


def test_an_edit_during_sync_skips_only_that_row(client, publish_standard, monkeypatch):
    """계산하는 동안 다른 사람이 한 행을 고치거나 행을 더해도, 그 행만 두고 나머지는 맞춘다."""
    publish_standard(client, "words", WORDS)
    url = master(client)
    client.post(url + "/rows?apply=true", json={"text": ROWS + "MNT\tEQUIPMENT\tEQNO\t\t\t\nERP\tASSET\tAST_NO\t\t\t"}).raise_for_status()
    publish_standard(client, "terms", TERMS + f"\nT3\t설비 식별자\t설비+식별자\tEQUIP_IDF\t{DOTTED}\t")
    unlisted, meanwhile = designs.unlisted, []

    def busy(*args):
        if not meanwhile:
            meanwhile.append(client.patch(url, json={"edits": [{"line": 1, "version": 1, "values": {"definition": "방금 쓴 설명"}}]}).status_code)
            meanwhile.append(client.post(url + "/rows?apply=true", json={"text": ROWS + "VLT\tCOPY_TRACE\tkind__r.name__x\tTEXT\t\t"}).status_code)
        return unlisted(*args)

    monkeypatch.setattr(designs, "unlisted", busy)
    result = sync(client)
    assert meanwhile == [200, 200]
    assert (result["skipped"], result["linked"], result["added"]) == (1, 1, 0)
    first, second, third = rows(client)
    assert (first["definition"], first["state"], second["state"], third["datatype"]) == ("방금 쓴 설명", "missing", "linked", "TEXT")
    with client.app.state.standards.session() as db:
        assert usage.state(client.app.state.standards, db)["stale"]
