"""원천 장부: 원천 폴더를 지난 장부와 비교하고(추가·변경·이동·그대로·사라짐), 확인한 뒤 필요한 파일만 문서함에 가져온다."""
import time
import unicodedata

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.source_ledger import Found, InvalidKey, classify, counts, missing_alert, source_key, walk
from app.source_store import SourceStore
from main import create_app

NFD = unicodedata.normalize("NFD", "절차서.txt")


# ------------------------------------------------------------------ 판정(순수 함수)

def test_key_is_nfc_with_forward_slashes_and_keeps_case():
    assert source_key("A\\B\\" + NFD) == "A/B/절차서.txt"
    assert source_key("./Dir//File.PDF") == "Dir/File.PDF"
    with pytest.raises(InvalidKey):
        source_key("a/../b")
    with pytest.raises(InvalidKey):
        source_key("")


def _found(key, sha, error=None):
    return Found(key, key, 10, "2026-01-01T00:00:00+00:00", sha, error)


def test_classify_tells_changes_apart_by_key_and_moves_by_hash():
    previous = {"a.txt": "h1", "b.txt": "h2", "c.txt": "h3", "d.txt": "h4", "g.txt": "h7"}
    found = [_found("a.txt", "h1"), _found("b.txt", "h2x"), _found("sub/c.txt", "h3"), _found("f.txt", "h9"),
             _found("g.txt", None, "읽을 수 없음"), _found("z.txt", "h1")]
    rows = {row["key"]: row for row in classify(previous, found)}
    assert {key: row["verdict"] for key, row in rows.items()} == {
        "a.txt": "unchanged", "b.txt": "modified", "sub/c.txt": "moved", "f.txt": "added", "g.txt": "unreadable",
        "z.txt": "added", "d.txt": "missing"}
    assert rows["sub/c.txt"]["moved_from"] == "c.txt" and rows["b.txt"]["prev_sha256"] == "h2"
    assert rows["z.txt"]["duplicate_of"] == "a.txt" and rows["a.txt"]["duplicate_of"] is None
    assert rows["d.txt"]["prev_sha256"] == "h4"
    summary = counts(list(rows.values()))
    assert summary["missing"] == 1 and summary["unreadable"] == 1 and summary["duplicates"] == 1


def test_a_vanished_key_is_the_origin_of_one_move_only():
    rows = {row["key"]: row["verdict"] for row in classify({"old.txt": "h"}, [_found("n1.txt", "h"), _found("n2.txt", "h")])}
    assert rows == {"n1.txt": "moved", "n2.txt": "added"}


def test_missing_alert_is_for_more_than_a_tenth():
    assert not missing_alert(100, 10) and missing_alert(100, 11) and not missing_alert(0, 0) and not missing_alert(5, 0)


def test_walk_skips_hidden_and_lock_files_and_normalizes_names(tmp_path):
    (tmp_path / "SYS" / ".git").mkdir(parents=True)
    (tmp_path / "SYS" / ".git" / "config").write_text("x", encoding="utf-8")
    (tmp_path / "SYS" / "~$잠금.docx").write_bytes(b"x")
    (tmp_path / "SYS" / "Thumbs.db").write_bytes(b"x")
    (tmp_path / "SYS" / NFD).write_text("본문", encoding="utf-8")
    found = list(walk(tmp_path / "SYS"))
    assert [item.key for item in found] == ["절차서.txt"]
    assert found[0].size == len("본문".encode("utf-8")) and found[0].error is None


def test_store_recovers_interrupted_work(tmp_path):
    store = SourceStore(tmp_path / "db.sqlite3")
    store.initialize()
    source = store.create_source("SYS", str(tmp_path), "")
    scanning = store.create_scan(source, str(tmp_path), "")
    applying = store.create_scan(source, str(tmp_path), "")
    store.finish_scan(applying["id"], [], files=0, size=0, seconds=0, previous_present=0, counts={})
    assert store.set_state(applying["id"], "applying", ("ready",))
    store.recover()
    assert store.scan(scanning["id"])["state"] == "failed" and store.scan(applying["id"])["state"] == "ready"


# ------------------------------------------------------------------ API

@pytest.fixture
def dump(tmp_path, monkeypatch):
    """허용 폴더 아래 원천 덤프 폴더 SYS_A."""
    root = tmp_path / "덤프"
    folder = root / "SYS_A" / "계약"
    folder.mkdir(parents=True)
    (folder / "계약서 A.txt").write_text("계약 A 본문\n", encoding="utf-8")
    (folder / "계약서 B.txt").write_text("계약 B 본문\n", encoding="utf-8")
    (root / "SYS_A" / "목록.csv").write_text("번호,이름\n1,가\n", encoding="utf-8")
    (root / "SYS_A" / "~$잠금.docx").write_bytes(b"lock")
    monkeypatch.setenv("DOCOPS_AGENT_ROOTS", str(root))
    return root


@pytest.fixture
def client(tmp_path, dump):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "runtime"))) as instance:
        yield instance


def settle(client, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if client.get("/api/live/sources").json()["job"] is None:
            return
        time.sleep(0.05)
    raise AssertionError("원천 작업이 끝나지 않았습니다.")


def make_source(client, name="SYS_A", folder="SYS_A"):
    response = client.post("/api/live/sources", json={"name": name, "root": 0, "folder": folder})
    assert response.status_code == 201, response.text
    return response.json()


def scan(client, source):
    response = client.post(f"/api/live/sources/{source['id']}/scans")
    assert response.status_code == 202, response.text
    settle(client)
    body = client.get(f"/api/live/sources/{source['id']}/scans/{response.json()['id']}").json()
    assert body["state"] == "ready", body
    return body


def apply(client, source, scan_body, record_missing=True, parse=False, expected=202):
    response = client.post(f"/api/live/sources/{source['id']}/scans/{scan_body['id']}/apply",
                           json={"record_missing": record_missing, "parse": parse})
    assert response.status_code == expected, response.text
    settle(client)
    return client.get(f"/api/live/sources/{source['id']}/scans/{scan_body['id']}").json()


def items(client, source, scan_body, **params):
    response = client.get(f"/api/live/sources/{source['id']}/scans/{scan_body['id']}/items", params=params)
    assert response.status_code == 200, response.text
    return {row["key"]: row for row in response.json()["items"]}


def ledger(client, source, state="all"):
    body = client.get(f"/api/live/sources/{source['id']}/items", params={"state": state}).json()
    return {row["key"]: row for row in body["items"]}


def documents(client):
    return client.get("/api/live/documents").json()["documents"]


def test_source_names_and_folders_are_checked(client, dump):
    make_source(client)
    assert client.post("/api/live/sources", json={"name": "SYS_A", "root": 0, "folder": "SYS_A"}).status_code == 400
    assert client.post("/api/live/sources", json={"name": "a/b", "root": 0, "folder": "SYS_A"}).status_code == 400
    assert client.post("/api/live/sources", json={"name": "B", "root": 0, "folder": "없는 폴더"}).status_code == 400
    assert client.post("/api/live/sources", json={"name": "B", "root": 0, "folder": "../밖"}).status_code == 400
    assert client.post("/api/live/sources", json={"name": "B", "root": 5, "folder": ""}).status_code == 400


def test_first_scan_adds_everything_and_apply_imports_once(client, dump):
    source = make_source(client)
    first = scan(client, source)
    assert first["counts"]["added"] == 3 and first["files"] == 3 and first["previous_present"] == 0
    assert first["counts"]["needs"]["new"] == 3 and not first["counts"]["missing_alert"]
    assert set(items(client, source, first)) == {"계약/계약서 A.txt", "계약/계약서 B.txt", "목록.csv"}
    assert documents(client) == []  # 비교만으로는 문서함을 바꾸지 않는다

    done = apply(client, source, first)
    assert done["state"] == "applied" and done["outcome"]["imported"] == 3 and done["outcome"]["queued"] == 0
    docs = documents(client)
    assert len(docs) == 3 and {doc["status"] for doc in docs} == {"uploaded"}
    book = ledger(client, source)
    assert {row["state"] for row in book.values()} == {"present"} and all(row["doc_name"] for row in book.values())

    again = scan(client, source)
    assert again["counts"]["unchanged"] == 3 and again["counts"]["needs"]["new"] == 0 and again["counts"]["needs"]["unparsed"] == 3
    apply(client, source, again)
    assert len(documents(client)) == 3


def test_files_without_a_parser_stay_in_the_ledger_but_not_in_the_document_box(client, dump):
    (dump / "SYS_A" / "보고서.hwp").write_bytes(b"HWP Document File")
    (dump / "SYS_A" / "빈 파일.txt").write_bytes(b"")
    source = make_source(client)
    first = scan(client, source)
    assert first["counts"]["added"] == 5 and first["counts"]["needs"]["new"] == 3 and first["counts"]["needs"]["left_out"] == 2
    done = apply(client, source, first)
    assert done["outcome"]["imported"] == 3 and done["outcome"]["left_out"] == 2 and len(documents(client)) == 3
    rows = items(client, source, done)
    assert rows["보고서.hwp"]["document_id"] is None and rows["보고서.hwp"]["note"] == "처리 경로가 없는 형식이라 문서함에 넣지 않음"
    assert rows["빈 파일.txt"]["note"] == "0바이트 파일이라 문서함에 넣지 않음"
    book = ledger(client, source, "present")
    assert set(book) >= {"보고서.hwp", "빈 파일.txt"} and book["보고서.hwp"]["document_id"] is None
    again = scan(client, source)
    assert again["counts"]["unchanged"] == 5 and again["counts"]["missing"] == 0  # 장부에 있으니 다음 비교에서 사라짐이 아니다


def test_changes_moves_and_deletions_are_recorded(client, dump):
    source = make_source(client)
    apply(client, source, scan(client, source))
    folder = dump / "SYS_A"
    (folder / "계약" / "계약서 A.txt").write_text("계약 A 고친 본문\n", encoding="utf-8")
    (folder / "계약" / "계약서 B.txt").rename(folder / "계약서 B(이동).txt")
    (folder / "목록.csv").unlink()
    (folder / "새 문서.txt").write_text("새 본문\n", encoding="utf-8")
    (folder / "사본.txt").write_text("새 본문\n", encoding="utf-8")

    body = scan(client, source)
    rows = items(client, source, body)
    assert {key: row["verdict"] for key, row in rows.items()} == {
        "계약/계약서 A.txt": "modified", "계약서 B(이동).txt": "moved", "새 문서.txt": "added", "사본.txt": "added", "목록.csv": "missing"}
    assert rows["계약서 B(이동).txt"]["moved_from"] == "계약/계약서 B.txt"
    assert rows["새 문서.txt"]["duplicate_of"] == "사본.txt"
    assert body["counts"]["needs"]["new"] == 3 and body["counts"]["needs"]["new_contents"] == 2   # 고친 A, 새 문서와 사본(같은 내용)
    assert body["counts"]["missing_alert"]       # 3개 중 1개가 사라짐

    done = apply(client, source, body, record_missing=True)
    assert done["outcome"]["imported"] == 2       # 같은 내용은 한 번만 가져온다
    assert len(documents(client)) == 5
    book = ledger(client, source)
    assert book["목록.csv"]["state"] == "deleted" and book["목록.csv"]["deleted_scan_id"] == body["id"]
    assert book["계약/계약서 B.txt"]["state"] == "deleted" and book["계약/계약서 B.txt"]["moved_to"] == "계약서 B(이동).txt"
    assert book["계약서 B(이동).txt"]["changed_scan_id"] == body["id"]
    assert book["새 문서.txt"]["document_id"] == book["사본.txt"]["document_id"]
    assert book["계약/계약서 A.txt"]["changed_scan_id"] == body["id"] and book["계약/계약서 A.txt"]["first_scan_id"] != body["id"]


def test_missing_files_stay_until_the_user_records_them(client, dump):
    source = make_source(client)
    apply(client, source, scan(client, source))
    (dump / "SYS_A" / "목록.csv").unlink()
    body = scan(client, source)
    done = apply(client, source, body, record_missing=False)
    assert done["options"] == {"record_missing": False, "parse": False, "via": "screen"}
    assert ledger(client, source)["목록.csv"]["state"] == "present"
    assert items(client, source, body)["목록.csv"]["note"] == "삭제로 기록하지 않음"
    assert scan(client, source)["counts"]["missing"] == 1   # 다음 비교에서 다시 보인다


def test_a_scan_older_than_the_ledger_cannot_be_applied(client, dump):
    source = make_source(client)
    older = scan(client, source)
    newer = scan(client, source)
    apply(client, source, newer)
    assert apply(client, source, older, expected=409)["state"] == "ready"


def test_file_changed_after_the_scan_is_skipped(client, dump):
    source = make_source(client)
    body = scan(client, source)
    (dump / "SYS_A" / "목록.csv").write_text("번호,이름\n1,나\n", encoding="utf-8")
    done = apply(client, source, body)
    assert done["outcome"]["skipped"] == 1 and done["outcome"]["imported"] == 2
    assert "목록.csv" not in ledger(client, source)
    assert items(client, source, body)["목록.csv"]["note"] == "비교한 뒤 파일 내용이 바뀌었습니다."


def test_documents_already_in_the_console_are_reused(client, dump):
    imported = client.post("/api/live/import", json={"root": 0, "paths": ["SYS_A/목록.csv"]}).json()["items"][0]["document"]
    service = client.app.state.documents
    with service.repo.connect() as conn:   # 해시를 바로 기록하기 전에 올린 문서
        conn.execute("UPDATE documents SET source_sha256=NULL WHERE id=?", (imported["id"],))
    source = make_source(client)
    body = scan(client, source)
    assert body["counts"]["needs"] == {"new": 2, "new_contents": 2, "new_bytes": body["counts"]["needs"]["new_bytes"], "unparsed": 1, "parsed": 0,
                                       "failed": 0, "processing": 0, "left_out": 0}
    assert items(client, source, body, need="unparsed")["목록.csv"]["doc_id"] == imported["id"]
    apply(client, source, body)
    assert len(documents(client)) == 3 and ledger(client, source)["목록.csv"]["document_id"] == imported["id"]


def test_parse_is_queued_only_when_asked(client, dump):
    source = make_source(client)
    done = apply(client, source, scan(client, source), parse=True)
    assert done["outcome"]["queued"] == 3
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and any(doc["status"] in ("uploaded", "processing") for doc in documents(client)):
        time.sleep(0.1)
    assert {doc["status"] for doc in documents(client)} == {"completed"}
    body = scan(client, source)
    assert body["counts"]["needs"]["parsed"] == 3


def test_discard_and_folder_outside_the_allowed_roots(client, dump, monkeypatch, tmp_path):
    source = make_source(client)
    body = scan(client, source)
    assert client.post(f"/api/live/sources/{source['id']}/scans/{body['id']}/discard").json()["state"] == "discarded"
    assert items(client, source, body) == {}
    assert client.post(f"/api/live/sources/{source['id']}/scans/{body['id']}/apply", json={"record_missing": True}).status_code == 400
    other = tmp_path / "다른 허용 폴더"
    other.mkdir()
    monkeypatch.setenv("DOCOPS_AGENT_ROOTS", str(other))
    response = client.post(f"/api/live/sources/{source['id']}/scans")
    assert response.status_code == 400 and "허용 폴더에 없습니다" in response.json()["detail"]


def test_name_and_folder_change_and_removal_keeps_documents(client, dump):
    source = make_source(client)
    apply(client, source, scan(client, source))
    make_source(client, name="SYS_B", folder="SYS_A/계약")
    assert client.patch(f"/api/live/sources/{source['id']}", json={"name": "SYS_B"}).status_code == 400
    assert client.patch(f"/api/live/sources/{source['id']}", json={"name": "SYS_C"}).json()["name"] == "SYS_C"
    moved = client.patch(f"/api/live/sources/{source['id']}", json={"root": 0, "folder": "SYS_A/계약"})
    assert moved.status_code == 200 and moved.json()["folder"] == "SYS_A/계약"
    assert client.delete(f"/api/live/sources/{source['id']}").status_code == 204
    assert client.get(f"/api/live/sources/{source['id']}").status_code == 404
    assert [item["name"] for item in client.get("/api/live/sources").json()["sources"]] == ["SYS_B"]
    assert len(documents(client)) == 3  # 문서함의 문서는 그대로


# ------------------------------------------------------------------ 작업 도구의 폴더 parse

def run(client, path):
    response = client.post("/api/live/sources/runs", json={"path": str(path)})
    assert response.status_code == 200, response.text
    settle(client)
    return response.json()


def test_folder_run_registers_compares_and_applies(client, dump):
    first = run(client, dump / "SYS_A")
    assert first["mode"] == "ledger" and first["source"]["name"] == "SYS_A" and first["source"]["folder"] == "SYS_A"
    done = client.get(f"/api/live/sources/{first['source']['id']}/scans/{first['scan']['id']}").json()
    assert done["state"] == "applied" and done["counts"]["added"] == 3
    assert done["options"] == {"record_missing": True, "parse": False, "via": "agent"}
    rows = items(client, first["source"], done, verdict="present")
    assert len(rows) == 3 and all(row["document_id"] for row in rows.values())
    assert {doc["status"] for doc in documents(client)} == {"uploaded"}  # 파싱 접수는 작업 도구의 묶음이 한다

    (dump / "SYS_A" / "목록.csv").write_text("번호,이름\n1,나\n", encoding="utf-8")
    second = run(client, dump / "SYS_A")
    assert second["source"]["id"] == first["source"]["id"]
    body = client.get(f"/api/live/sources/{first['source']['id']}/scans/{second['scan']['id']}").json()
    assert body["state"] == "applied" and body["counts"]["modified"] == 1 and body["counts"]["unchanged"] == 2


def test_folder_run_does_not_record_a_large_disappearance(client, dump):
    source = run(client, dump / "SYS_A")["source"]
    (dump / "SYS_A" / "계약" / "계약서 A.txt").unlink()
    again = run(client, dump / "SYS_A")
    body = client.get(f"/api/live/sources/{source['id']}/scans/{again['scan']['id']}").json()
    assert body["counts"]["missing"] == 1 and body["counts"]["missing_alert"] and body["options"]["record_missing"] is False
    assert ledger(client, source, "deleted") == {}


def test_folder_run_leaves_nested_folders_out_of_the_ledger(client, dump):
    (dump / "SYS_B").mkdir()
    (dump / "SYS_B" / "a.txt").write_text("가", encoding="utf-8")
    make_source(client)
    inside = run(client, dump / "SYS_A" / "계약")
    assert inside["mode"] == "inside" and inside["sources"] == ["SYS_A"] and inside["scan"] is None
    around = run(client, dump)
    assert around["mode"] == "contains" and around["sources"] == ["SYS_A"]
    assert [item["name"] for item in client.get("/api/live/sources").json()["sources"]] == ["SYS_A"]
    other = run(client, dump / "SYS_B")
    assert other["mode"] == "ledger" and other["source"]["name"] == "SYS_B"


def test_folder_run_names_and_limits(client, dump, tmp_path):
    (dump / "x" / "SYS_A").mkdir(parents=True)
    (dump / "x" / "SYS_A" / "a.txt").write_text("가", encoding="utf-8")
    make_source(client, name="SYS_A", folder="SYS_A")
    named = run(client, dump / "x" / "SYS_A")
    assert named["source"]["name"] == "SYS_A (2)"
    outside = tmp_path / "밖"
    outside.mkdir()
    assert client.post("/api/live/sources/runs", json={"path": str(outside)}).status_code == 400
    assert client.post("/api/live/sources/runs", json={"path": "SYS_A"}).status_code == 400  # 전체 경로만
    assert client.post("/api/live/sources/runs", json={"path": str(dump / "SYS_A" / "목록.csv")}).status_code == 400


def _same_bytes(dump):
    folder = dump / "mixed"
    folder.mkdir()
    for name in ("a.csv", "b.txt", "c.TXT", "d.bin"):
        (folder / name).write_bytes(b"name,value\nalpha,10\n")
    (folder / "empty.txt").write_bytes(b"")
    return folder


def _wait_parsed(client):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        docs = documents(client)
        if docs and all(doc["status"] == "completed" for doc in docs):
            return docs
        time.sleep(0.05)
    raise AssertionError(documents(client))


def test_byte_duplicates_preserve_format_and_count_each_parse_once(client, dump):
    folder = _same_bytes(dump)
    source = make_source(client, "mixed", "mixed")
    body = scan(client, source)
    needs = body["counts"]["needs"]
    assert body["counts"]["duplicates"] == 3
    assert (needs["new"], needs["new_contents"], needs["new_bytes"]) == (3, 2, 2 * (folder / "b.txt").stat().st_size)
    assert set(items(client, source, body, need="new")) == {"a.csv", "b.txt", "c.TXT"}
    assert set(items(client, source, body, need="left_out")) == {"d.bin", "empty.txt"}
    done = apply(client, source, body)
    assert done["outcome"]["imported"] == 2 and done["outcome"]["linked"] == 3 and done["outcome"]["left_out"] == 2
    rows = items(client, source, done)
    assert rows["b.txt"]["document_id"] == rows["c.TXT"]["document_id"] != rows["a.csv"]["document_id"]
    assert rows["d.bin"]["doc_id"] is None and rows["d.bin"]["document_id"] is None
    again = scan(client, source)
    assert again["counts"]["needs"]["unparsed"] == 3 and again["counts"]["parse_candidates"] == 2
    assert items(client, source, again, need="unparsed")["b.txt"]["doc_format"] == "TXT"
    assert apply(client, source, again, parse=True)["outcome"]["queued"] == 2
    assert {doc["parser"] for doc in _wait_parsed(client)} == {"python-csv", "python-text"}
    third = scan(client, source)
    assert third["counts"]["needs"]["parsed"] == 3 and third["counts"]["parse_candidates"] == 0
    assert apply(client, source, third, parse=True)["outcome"]["queued"] == 0


def test_reuse_ignores_other_formats_and_prefers_current_success(client, dump):
    from tests.raw_upload import raw

    data = (dump / "SYS_A" / "목록.csv").read_bytes()
    ids = [client.post("/api/live/documents", **raw(name, data)).json()["id"] for name in ("ok.csv", "stale.csv", "other.txt")]
    for doc_id in ids:
        assert client.post(f"/api/live/documents/{doc_id}/process").status_code == 202
    _wait_parsed(client)
    with client.app.state.documents.repo.connect() as conn:
        conn.execute("UPDATE documents SET status='failed', created_at='2999' WHERE id=?", (ids[1],))
    source = make_source(client)
    body = scan(client, source)
    assert items(client, source, body, need="parsed")["목록.csv"]["doc_id"] == ids[0]
    done = apply(client, source, body)
    assert ledger(client, source)["목록.csv"]["document_id"] == ids[0]
    assert items(client, source, done)["목록.csv"]["doc_id"] == ids[0]


def test_skipped_copy_never_gets_a_link_from_a_later_duplicate(client, dump):
    folder = _same_bytes(dump)
    source = make_source(client, "mixed", "mixed")
    body = scan(client, source)
    (folder / "b.txt").write_bytes(b"changed")
    done = apply(client, source, body)
    rows = items(client, source, done)
    assert done["outcome"]["skipped"] == 1 and "b.txt" not in ledger(client, source)
    assert rows["b.txt"]["doc_id"] is None and rows["c.TXT"]["doc_format"] == "TXT"
    assert "바뀌었" in rows["b.txt"]["note"]


def test_normalization_conflict_preserves_the_existing_key(client, dump, monkeypatch):
    from app import source_ledger

    source = make_source(client)
    apply(client, source, scan(client, source))
    before = ledger(client, source)["목록.csv"]
    real_key = source_ledger.source_key
    monkeypatch.setattr(source_ledger, "source_key", lambda path: "목록.csv" if path == "collision.csv" else real_key(path))
    (dump / "SYS_A" / "collision.csv").write_bytes(b"different")
    body = scan(client, source)
    assert body["counts"]["unreadable"] == 1 and body["counts"]["missing"] == 0
    assert "collision.csv" in items(client, source, body)["목록.csv"]["note"]
    apply(client, source, body)
    assert ledger(client, source)["목록.csv"] == before


def _export(client, source, **params):
    import json

    response = client.get(f"/api/live/sources/{source['id']}/document-set.jsonl", params=params)
    assert response.status_code == 200, response.text[:300]
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert "attachment" in response.headers["content-disposition"]
    lines = [json.loads(line) for line in response.content.splitlines()]
    assert len({row["id"] for row in lines}) == len(lines)
    assert all(not isinstance(value, (dict, list)) for row in lines for value in row.values())
    assert source["root"] not in response.text and "source_file" not in response.text
    return {row["file_path"]: row for row in lines}


def test_document_set_keeps_paths_sources_formats_and_stable_ids(client, dump, monkeypatch):
    from hashlib import sha256
    from pathlib import Path

    folder = _same_bytes(dump)
    source = make_source(client, "mixed", "mixed")
    assert client.get(f"/api/live/sources/{source['id']}/document-set.jsonl").status_code == 409
    assert client.get("/api/live/sources/unknown/document-set.jsonl").status_code == 404
    apply(client, source, scan(client, source), parse=True)
    _wait_parsed(client)
    results = client.app.state.documents.settings.results
    reads = []
    original = Path.read_text

    def read(path, *args, **kwargs):
        if path.parent == results:
            reads.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    rows = _export(client, source)
    assert len(reads) == 2 and len(rows) == 5
    csv, txt, copy = rows["a.csv"], rows["b.txt"], rows["c.TXT"]
    assert csv["source_sha256"] == txt["source_sha256"] == copy["source_sha256"]
    assert csv["duplicate_of"] is None and txt["duplicate_of"] == copy["duplicate_of"] == "a.csv"
    assert csv["parse_run_id"] != txt["parse_run_id"] == copy["parse_run_id"]
    assert csv["content"] != txt["content"] == copy["content"] and "alpha" in txt["content"]
    assert txt["content_sha256"] == sha256(txt["content"].encode()).hexdigest()
    assert txt["schema_version"] == "docops.document_set.v1" and txt["content_status"] == "ready"
    assert rows["empty.txt"]["content"] is None and rows["d.bin"]["content_status"] == "left_out"
    assert client.patch(f"/api/live/sources/{source['id']}", json={"name": "renamed"}).status_code == 200
    assert _export(client, source)["b.txt"]["id"] == txt["id"]
    other = make_source(client, "other", "mixed")
    assert apply(client, other, scan(client, other))["outcome"]["imported"] == 0
    alternate = _export(client, other)["b.txt"]
    assert alternate["id"] != txt["id"] and alternate["parse_run_id"] == txt["parse_run_id"]
    (folder / "b.txt").write_bytes(b"replacement")
    apply(client, source, scan(client, source))
    changed = _export(client, source)["b.txt"]
    assert changed["id"] == txt["id"] and changed["source_sha256"] != txt["source_sha256"]
    assert changed["content"] is None and changed["parse_status"] == "uploaded"


def test_document_set_never_sends_old_missing_or_mislinked_content(client, dump):
    source = make_source(client)
    apply(client, source, scan(client, source), parse=True)
    _wait_parsed(client)
    book = ledger(client, source)
    a, b = "계약/계약서 A.txt", "계약/계약서 B.txt"
    service = client.app.state.documents
    with service.repo.connect() as conn:
        conn.execute("UPDATE documents SET status='failed',error_code='read_error' WHERE id=?", (book[a]["document_id"],))
        conn.execute("UPDATE source_items SET document_id=? WHERE key=?", (book["목록.csv"]["document_id"], b))
    rows = _export(client, source)
    assert rows[a]["is_stale"] and rows[a]["content"] is None and rows[a]["error_code"] == "read_error"
    assert rows[b]["content_status"] == "link_mismatch" and rows[b]["content"] is None
    (dump / "SYS_A" / "목록.csv").unlink()
    apply(client, source, scan(client, source), record_missing=False)
    pending = _export(client, source)["목록.csv"]
    assert pending["content_status"] == "unconfirmed" and pending["content"] is None
    apply(client, source, scan(client, source))
    assert "목록.csv" not in _export(client, source)
    removed = _export(client, source, include_deleted=True)["목록.csv"]
    assert removed["state"] == "deleted" and removed["id"] == pending["id"] and removed["content"] is None
    stored = service.get(book[b]["document_id"])
    (service.settings.results / stored["result_file"]).unlink()
    assert _export(client, source)[b]["content_status"] == "result_unavailable"


def test_changed_reusable_path_and_list_failure_are_not_silent(client, dump, monkeypatch):
    from app import source_ledger

    source = make_source(client)
    apply(client, source, scan(client, source))
    before = ledger(client, source)
    body = scan(client, source)
    (dump / "SYS_A" / "목록.csv").write_bytes(b"another file")
    assert apply(client, source, body)["outcome"]["skipped"] == 1
    assert ledger(client, source)["목록.csv"] == before["목록.csv"]

    scandir = source_ledger.os.scandir

    def broken_scan(folder):
        if unicodedata.normalize("NFC", str(folder)).endswith("계약"):
            raise PermissionError("폴더 읽기 실패")
        return scandir(folder)

    monkeypatch.setattr(source_ledger.os, "scandir", broken_scan)
    result = run(client, dump / "SYS_A")
    settle(client)
    assert client.get(f"/api/live/sources/{source['id']}/scans/{result['scan']['id']}").json()["state"] == "failed"
    assert set(ledger(client, source, "present")) == set(before)


def test_existing_scan_database_upgrades_in_place_and_resolves_old_rows(tmp_path):
    from app.repository import DocumentRepository

    db = tmp_path / "old.sqlite3"
    repo = DocumentRepository(db)
    repo.initialize()
    repo.create("txt", "a.txt", "TXT", 3, "txt.txt", source_sha256="same")
    repo.create("csv", "a.csv", "CSV", 3, "csv.csv", source_sha256="same")
    with repo.connect() as conn:
        conn.executescript("""
            CREATE TABLE source_scan_items (
                scan_id TEXT NOT NULL, key TEXT NOT NULL, path TEXT, size INTEGER, mtime TEXT, sha256 TEXT,
                verdict TEXT NOT NULL, prev_sha256 TEXT, moved_from TEXT, duplicate_of TEXT, document_id TEXT, note TEXT,
                PRIMARY KEY (scan_id, key));
            CREATE INDEX documents_source_sha ON documents(source_sha256);
            INSERT INTO source_scan_items(scan_id,key,path,size,sha256,verdict)
                VALUES ('s','x.txt','x.txt',3,'same','added'), ('s','y.csv','y.csv',3,'same','added');
        """)
    store = SourceStore(db)
    store.initialize()
    store.initialize()
    source = store.create_source("test", str(tmp_path), "")
    scan_row = store.create_scan(source, str(tmp_path), "")
    with store.connect() as conn:
        conn.execute("UPDATE source_scan_items SET scan_id=?", (scan_row["id"],))
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 2
    assert store.set_state(scan_row["id"], "ready", ("scanning",))
    preview = store.scan_items(scan_row["id"], need="unparsed")
    assert [row["doc_id"] for row in preview["items"]] == ["txt", "csv"]
    assert store.scan_items(scan_row["id"], need="new")["total"] == 0


def test_ledger_applies_moves_and_reappearance_without_overwriting_alias_history(client, dump):
    folder = _same_bytes(dump)
    source = make_source(client, "mixed", "mixed")
    first = apply(client, source, scan(client, source))
    base = _export(client, source)
    (folder / "b.txt").rename(folder / "moved.txt")
    second = apply(client, source, scan(client, source))
    assert second["outcome"]["imported"] == 0
    snapshot = _export(client, source, include_deleted=True)
    assert snapshot["b.txt"]["state"] == "deleted" and snapshot["b.txt"]["moved_to"] == "moved.txt"
    assert snapshot["moved.txt"]["id"] != base["b.txt"]["id"]
    assert snapshot["c.TXT"]["id"] == base["c.TXT"]["id"]
    (folder / "b.txt").write_bytes((folder / "c.TXT").read_bytes())
    third = apply(client, source, scan(client, source))
    rows = ledger(client, source)
    assert rows["b.txt"]["first_scan_id"] == third["id"] and rows["b.txt"]["moved_to"] is None
    assert rows["c.TXT"]["first_scan_id"] == rows["c.TXT"]["changed_scan_id"] == first["id"]
    assert rows["c.TXT"]["document_id"] == rows["b.txt"]["document_id"] == rows["moved.txt"]["document_id"]
    assert _export(client, source)["b.txt"]["id"] == base["b.txt"]["id"]


def test_each_compare_rehashes_even_when_size_and_timestamp_are_unchanged(client, dump):
    import os

    folder = _same_bytes(dump)
    source = make_source(client, "mixed", "mixed")
    apply(client, source, scan(client, source))
    file = folder / "b.txt"
    stamp = file.stat()
    file.write_bytes(file.read_bytes().replace(b"10", b"11"))
    os.utime(file, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    again = scan(client, source)
    assert again["counts"]["modified"] == 1 and again["counts"]["needs"]["new_contents"] == 1
    assert items(client, source, again)["b.txt"]["duplicate_of"] is None
    apply(client, source, again)
    current = ledger(client, source)
    assert current["b.txt"]["document_id"] != current["c.TXT"]["document_id"]


def test_page_boundaries_and_existing_unsupported_upload_do_not_change_the_plan(client, dump):
    from tests.raw_upload import raw

    folder = _same_bytes(dump)
    data = (folder / "d.bin").read_bytes()
    client.post("/api/live/documents", **raw("other.bin", data)).raise_for_status()
    for i in range(501):
        (folder / f"p{i:03d}.txt").write_bytes(data)
    source = make_source(client, "mixed", "mixed")
    body = scan(client, source)
    assert body["counts"]["needs"]["left_out"] == 2 and body["counts"]["parse_candidates"] == 2
    assert items(client, source, body, need="left_out")["d.bin"]["doc_id"] is None
    done = apply(client, source, body)
    pages = [items(client, source, done, verdict="present", limit=500, offset=start) for start in (0, 500)]
    assert [len(page) for page in pages] == [500, 6]
    assert not pages[0].keys() & pages[1].keys()
    assert done["outcome"]["imported"] == 2 and done["outcome"]["linked"] == 504
    assert pages[0]["b.txt"]["doc_id"] == pages[1]["p500.txt"]["doc_id"]


def test_applied_left_out_filter_keeps_the_recorded_reason_when_support_changes(client, dump):
    (dump / "SYS_A" / "old.bin").write_bytes(b"binary")
    source = make_source(client)
    body = apply(client, source, scan(client, source))
    with client.app.state.sources.store.connect() as conn:
        conn.execute("UPDATE source_scan_items SET match_format=NULL, key='old.rtf', path='old.rtf' WHERE key='old.bin'")
    assert set(items(client, source, body, need="left_out")) == {"old.rtf"}
    (dump / "SYS_A" / "목록.csv").unlink()
    again = apply(client, source, scan(client, source), record_missing=False)
    assert set(items(client, source, again, need="left_out")) == {"old.bin"}
