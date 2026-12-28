from collections import Counter
from unittest.mock import Mock

import pytest

from app import repository, search
from app.agent.ops import Ops
from tests.synthetic_files import outlook_msg
from tests.test_contained import NOTE, console, mail, pack
from tests.test_source_ledger import apply, client, dump, ledger, make_source, scan

DOCS = "/api/live/documents"
REVIEWS = "/api/live/reviews"


def test_deepest_unread_child_blocks_root_and_batch(console):
    msg = outlook_msg("전달메일", body="첨부 확인", attachments=[{"name": "final.txt", "data": NOTE}])
    top = console.add("root.eml", mail({"project.zip": pack({"forward.eml": mail({"last.msg": msg})})}))
    assert console.parse(top)["unread"] == 1
    assert console.state(top) != "no_findings"
    assert any(r["code"] == "files_unread" for r in console.gate(top)["reasons"])
    summary = console.client.post("/api/live/batch-outcomes", json={"ids": [top]}).json()
    assert summary["documents"][0]["unread"] == 1


def test_old_comparison_cannot_mark_files_missing_in_new_location(client, dump):
    source = make_source(client)
    apply(client, source, scan(client, source))
    before = ledger(client, source)
    (dump / "SYS_A" / "목록.csv").rename(dump / "목록.csv")
    second = scan(client, source)
    (dump / "new").mkdir()
    url = "/api/live/sources/" + source["id"]
    client.patch(url, json={"root": 0, "folder": "new"}).raise_for_status()
    apply(client, source, second, expected=409)
    assert ledger(client, source) == before


def test_previously_nested_mail_can_expand_on_shallower_path(console):
    letter = mail({"small.zip": pack({"final.txt": NOTE})})
    first = console.add("first.zip", pack({"child.eml": letter}))
    assert console.parse(first)["unread"]
    outer = console.add("later.msg", outlook_msg("일반 전달", body="파일 전달",
                        attachments=[{"name": "standalone.eml", "data": letter}]))
    assert console.parse(outer)["unread"] == 0
    assert sum(d["name"] == "final.txt" for d in console.docs()) == 1


def test_historical_mail_keeps_previous_unread_reason(console):
    doc = console.add("memo.eml", mail({"data.txt": NOTE}))
    console.parse(doc, attached_files="list")
    url = DOCS + "/" + doc
    run = console.client.get(url + "/runs").json()["runs"][0]["run_id"]
    before = console.gate(doc)
    console.parse(doc)
    gate = console.client.get(url + "/verify", params={"run": run}).json()["gate"]
    codes = {reason["code"] for reason in gate["reasons"]}
    assert before["state"] == gate["state"] and "files_unread" in codes
    assert "stale" not in codes and "newer_success" in codes


def test_long_name_cursor_roundtrips(console):
    for i in range(49):
        console.add(f"01-{i:02d}.txt", NOTE)
    console.add("가" * 158 + ".txt", NOTE)
    last = console.add("힣.txt", NOTE)
    params = {"limit": 50, "sort": "name"}
    cursor = console.client.get(DOCS, params=params).json()["next_cursor"]
    result = console.client.get(DOCS, params={**params, "cursor": cursor})
    assert result.status_code == 200 and result.json()["documents"][0]["id"] == last


def test_stamp_precision_distinguishes_quick_changes():
    assert len({repository.now() for _ in range(100)}) > 1


def test_reviews_continue_before_oldest_seen_id(console):
    doc = console.add("data.txt", NOTE)
    console.parse(doc)
    for i in range(3):
        console.client.post(REVIEWS, json={"document_id": doc, "note": str(i), "line": 1}).raise_for_status()
    head = console.client.get(REVIEWS, params={"doc": doc, "limit": 2}).json()
    tail = console.client.get(REVIEWS, params={"doc": doc, "before": head["reviews"][-1]["id"]}).json()
    assert [r["note"] for r in tail["reviews"]] == ["0"] and tail["counts"]["open"] == 3


@pytest.mark.parametrize("working", [1, 0])
def test_batch_reports_unread_children(tmp_path, working):
    api = Mock()
    doc = {"id": "d", "n": 1, "seq": 1, "name": "a.zip", "format": "ZIP", "status": "completed"}
    api.post.return_value = {"documents": [{**doc, "working": working, "unread": 1, "failed_inside": 1-working, "warning_codes": []}]}
    ops = Ops(tmp_path, api=api, roots=[tmp_path], wait_seconds=0)
    ops.documents = lambda: [doc]
    ops.doc_view = lambda item: {"doc": item, "verdict": "ok", "latest": None, "previous": None, "warn": []}
    try:
        text = ops._batch_summary("B1", ["d"], Counter(), Counter())
        assert "내부 파일" in text and "경고 없음" not in text
        if working:
            assert "끝 —" not in text and "wait" in text
        else:
            assert "미열람 1" in text and "실패 1건" in text
    finally:
        ops.close()


def test_duplicate_hit_retains_own_warnings(console):
    for ix in range(2):
        doc = console.add(f"origin{ix}.txt", "동일한 본문 ALPHA 시험 수치".encode("cp949"))
        console.parse(doc, encoding="cp949")
        console.client.post(f"{DOCS}/{doc}/chunks").raise_for_status()

    def folded():
        return console.client.get("/api/search?q=ALPHA").json()["results"][0]["same"][0]

    other = folded()["doc_id"]
    console.client.post(REVIEWS, json={"document_id": other, "line": 1, "status": "wrong", "note": "표준과 다름"}).raise_for_status()
    console.parse(other, encoding="utf-8")
    assert folded()["is_stale"] and "confirmed-wrong" in folded()["flags"]


@pytest.mark.parametrize("use_fts", [False, True])
def test_duplicate_hits_do_not_consume_the_candidate_budget(console, use_fts):
    doc = console.add("test.txt", NOTE)
    console.parse(doc)
    repo = console.client.app.state.documents.repo
    if use_fts and not repo.fts:
        pytest.skip("FTS5 없음")
    run = repo.parse_runs(doc)[0]["run_id"]
    chunks = [{"index": i, "text": "DELTA 공통" if i < 300 else "DELTA 별도 기준 " + "추가 지침 " * 10} for i in range(301)]
    repo.save_chunks(doc, run, "test", {}, chunks=chunks, terms=list(map(search.index_text, chunks)))
    repo.fts = use_fts
    assert len(search.rank(repo, "DELTA")) == 2
