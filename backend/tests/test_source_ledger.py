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
