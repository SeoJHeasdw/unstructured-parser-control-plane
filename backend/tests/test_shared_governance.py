import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from main import create_app
from tests.test_standards_governance import ROOT, KEY, WORDS, TERMS, decide, entries, propose


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", KEY["X-Standards-Key"])
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as c:
        yield c


def review(c, receipt, **kw):
    return c.post(ROOT + "/review", headers=KEY, json={"reviewer": "담당자", "batch": receipt["batch"],
                  **({} if "ids" in kw else {"all_pending": receipt["count"]}), "decision": "approved", **kw})


@pytest.mark.parametrize("kind,table", [
    ("words", "단어\tDEL_YN\n설비\tY\n자산\tN"),
    ("words", "단어\tDEL_YN\t약어\n번호\tY\tNO\n자산\tN\tAST"),
    ("domains", "도메인 그룹\t표준 도메인\tDEL_YN\n번호\tV10\tY\n번호\tV20\tN"),
])
def test_sheet_deletions_require_the_same_impact_checks(client, publish_standard, kind, table):
    publish_standard(client, "words", WORDS)
    publish_standard(client, "domains", "분류어\t표준도메인\n번호\tV10\n번호\tV20")
    publish_standard(client, "terms", "용어\t단어 조합\t도메인\n설비 번호\t설비+번호\t번호 V10")
    receipt = propose(client, kind, text=table).json()
    assert receipt["counts"] == {"delete": 1}
    assert review(client, receipt).status_code == 409
    if kind == "domains":
        impact = client.post(ROOT + "/review/impact", json={"batch": receipt["batch"], "all_pending": 1}).json()
        assert impact["choices"] == {"번호 V10": ["번호 V20"]}
        assert review(client, receipt, replacements={2: "번호 V20"}, impact=impact["version"]).is_success


def test_sheet_term_deletion_can_omit_abbreviation(client, publish_standard):
    publish_standard(client, "terms", TERMS)
    r = propose(client, "terms", text="용어 ID\t용어\tDEL_YN\nT1\t설비 번호\tY").json()
    assert r["counts"] == {"delete": 1}
    decide(client, r)
    assert entries(client, "terms", deleted="only")[0]["sources"]


def test_wrong_schema_is_not_dropped(client):
    text = "용어\t시스템\t스키마\t테이블\t컬럼\n설비 번호\tS\tA.B\tT\tC"
    preview = client.post(ROOT + "/dictionary/terms/preview", json={"text": text}).json()
    assert "스키마" in preview["blocking_error"]
    assert propose(client, "terms", text=text).status_code == 422


def test_synonym_promotion_must_stay_a_pair_and_keep_distinct_meanings(client, publish_standard):
    publish_standard(client, "words", WORDS)
    r = propose(client, mode="add", text="단어\t영문\t약어\t단어 정의\n장비\tDevice\tDEV\t측정 도구").json()
    items = client.get(ROOT + "/changes", params={"batch": r["batch"]}).json()["items"]
    ids = {i["name"]: i["id"] for i in items}
    for name in ids:
        assert review(client, r, ids=[ids[name]], decision="rejected", note="보류").status_code == 409
        assert review(client, r, ids=[ids[name]]).status_code == 409
    body = {"batch": r["batch"], "ids": list(ids.values()), "corrections": {ids["장비"]: {"description": "제조에 쓰는 기계"}}}
    assert client.post(ROOT + "/review/impact", json=body).status_code == 409
    assert review(client, r).is_success


def test_mutual_similar_words_are_decided_together(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n등록\tREG\n접수\tRCPT\n정리\tCLR")
    edits = [{"line": 2, "values": {"similar": "접수"}}, {"line": 3, "values": {"similar": "등록"}},
             {"line": 4, "values": {"description": "별도 수정"}}]
    r = propose(client, mode="cells", edits=edits).json()
    ids = [i["id"] for i in client.get(ROOT + "/changes", params={"batch": r["batch"]}).json()["items"]]
    assert review(client, r, ids=ids[:1]).status_code == 409
    assert review(client, r, ids=ids[2:]).is_success
    assert review(client, r, ids=ids[:2]).is_success


def test_a_stale_source_delete_cannot_erase_a_new_file(client):
    item = client.post(ROOT + "/sources/note", json={"domain": "D", "title": "시험", "text": "첫 내용"}).json()
    url = f"{ROOT}/sources/{item['id']}"
    digest = client.get(ROOT + "/sources").json()["sources"][0]["digest"]
    client.post(ROOT + "/folders", json={"domain": "D", "path": "보관"}).raise_for_status()
    client.post(url + "/move", json={"domain": "D", "folder": "보관"}).raise_for_status()
    assert client.delete(url, params={"digest": digest}).status_code == 409
    digest = client.get(ROOT + "/sources").json()["sources"][0]["digest"]
    path = client.app.state.standards.library / "D" / "보관" / "시험.txt"
    path.write_text("변경한 문장", encoding="utf-8")
    assert client.delete(url, params={"digest": digest}).status_code == 409
    assert path.read_text("utf-8") == "변경한 문장"
    digest = client.get(ROOT + "/sources").json()["sources"][0]["digest"]
    client.delete(url, params={"digest": digest}).raise_for_status()
    assert not path.exists()
    assert list((client.app.state.standards.library / ".휴지통").rglob("시험.txt"))


def test_four_cell_evidence_resolves_only_the_named_schema(client, publish_standard):
    publish_standard(client, "terms", "용어 ID\t용어\t원천 매핑\nT1\t구매 번호\tOPS.A.ORDERS.TICKET\nT2\t판매 번호\tOPS.B.ORDERS.TICKET")
    for name, content in (("a.txt", "OPS.ORDERS.TICKET"), ("b.tsv", "시스템\t스키마\t테이블\t컬럼\nOPS\tB\tORDERS\tTICKET")):
        saved = client.post(ROOT + "/sources/file", params={"filename": name, "domain": "D"},
                            headers={"Content-Type": "application/octet-stream"}, content=content.encode()).json()
        hits = client.get(ROOT + "/relations", params={"kind": "source", "line": saved["id"]}).json()["hits"]
        if name == "a.txt":
            assert not any(hit["match"] == "원천 경로 일치" for hit in hits)
        else:
            assert [(h["term"], h["match"]) for h in hits] == [(3, "원천 경로 일치")]


def test_pinned_quote_survives_single_source_replacement(client, publish_standard):
    text = "용어\t영문 약어\t원천 매핑\n설비 번호\tEQ_NO\tOPS.T.C"
    summary = publish_standard(client, "terms", text)
    client.post(ROOT + "/sources/note", json={"domain": "D", "title": "메모", "text": "OPS.T.C는 설비 번호다."}).raise_for_status()

    def hits():
        return client.get(ROOT + "/relations", params={"kind": "terms", "line": 2}).json()["hits"]
    hit = hits()[0]
    client.post(ROOT + "/relations/evidence", json={"line": 2, "version": summary["fingerprint"], "enabled": True,
                **{k: hit[k] for k in ("source", "passage", "quote", "digest")}}).raise_for_status()
    assert propose(client, "terms", mode="edit", original="설비 번호", original_line=2, text=text + ", OPS.T.D").status_code == 422
    decide(client, propose(client, "terms", mode="edit", original="설비 번호", original_line=2, text=text.replace("OPS.T.C", "OPS.T.D")).json())
    assert hits()[0]["saved"]


def test_restore_domain_rechecks_classifier(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\t분류어 여부\n번호\tNO\tY")
    publish_standard(client, "domains", "분류어\t표준도메인\n번호\tV20")
    decide(client, propose(client, "domains", mode="delete", original="번호").json())
    decide(client, propose(client, text="단어\t분류어 여부\n번호\tN").json())
    assert client.post(ROOT + "/dictionary/domains/restore", headers=KEY, json={"lines": [2], "reviewer": "담당자"}).status_code == 409


def test_restore_recomputes_only_derived_term_values(client, publish_standard):
    publish_standard(client, "words", WORDS)
    publish_standard(client, "terms", TERMS)
    decide(client, propose(client, "terms", mode="delete", original="설비 번호").json())
    decide(client, propose(client, text="단어\t약어\n설비\tEQP").json())
    client.post(ROOT + "/dictionary/terms/restore", headers=KEY, json={"lines": [2], "reviewer": "담당자"}).raise_for_status()
    assert entries(client, "terms")[0]["abbr"] == "EQP_NO"


def test_two_browsers_cannot_delete_the_same_file_twice(client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    item = client.post(ROOT + "/sources/note", json={"domain": "D", "title": "파일", "text": "본문"}).json()
    digest = client.get(ROOT + "/sources").json()["sources"][0]["digest"]
    start = Barrier(2)

    def erase(_):
        start.wait(timeout=5)
        return client.delete(f"{ROOT}/sources/{item['id']}", params={"digest": digest})

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(erase, range(2)))
    assert sorted(r.status_code for r in results) in ([200, 404], [200, 409])
    assert len(list((client.app.state.standards.library / ".휴지통").rglob("파일.txt"))) == 1
