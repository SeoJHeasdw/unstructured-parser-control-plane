"""대량 추천 대상과 자료 판 고정."""
from concurrent.futures import ThreadPoolExecutor
import json

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.standards import designs
from main import create_app

ROOT = "/api/standards"


@pytest.fixture
def scope(tmp_path):
    with TestClient(create_app(Settings(tmp_path))) as client:
        client.app.state.standards_chat = lambda: pytest.fail("모델 호출")
        design = client.get(ROOT + "/designs/master").json()["design"]
        yield client, client.app.state.standards, design, f"{ROOT}/designs/{design}/recommendations"


def seed(store, design, count=8):
    def values(line):
        row = dict(line=line, system="A" if line <= 500 else "B", schema="DATA", table="ORDER_LOG" if line <= 328 else "OTHER",
                   column=f"ITEM_{line:05}", name="", abbr="", sample="표본 제외")
        if line == 1:
            row["system"] = ""
        status = {329: "approved", 330: "pending", 331: "deleted"}.get(line)
        if 2 <= line <= 85:
            row.update(name="기존 번호", abbr="OLD_NO", basis="원천 매핑 일치")
        payload, search, system, table, state = designs.fields(row)
        return design, line, payload, search, system, table, status or state

    with store.session(write=True) as db:
        db.executemany("INSERT INTO design_rows(design,line,payload,search,system,tbl,state) VALUES(?,?,?,?,?,?,?)",
                       (values(n) for n in range(1, count + 1)))
        db.execute("UPDATE designs SET total=? WHERE id=?", (count, design))
        return designs.metadata(db, design)["revision"]


def draft(client, url, body, key="first"):
    preview = client.post(url + "/preview", json=body)
    preview.raise_for_status()
    return {**body, "scope_digest": preview.json()["scope_digest"], "request_key": key}


def test_filter_50k_freezes_all_matching_targets_and_pages(scope):
    client, store, design, url = scope
    revision = seed(store, design, 50000)
    rule = {"table": {"mode": "values", "values": ["ORDER_LOG"]}}
    body = {"revision": revision, "filters": {"system": "A", "column_filter": json.dumps(rule)}, "documents": []}
    response = client.post(url + "/preview", json=body)
    assert response.status_code == 200
    result = response.json()
    assert [result[k] for k in ("matched", "retained", "target", "groups", "without_evidence")] == [327, 84, 243, 3, 243]
    assert result["estimate"]["billing_tokens"] is None
    assert result["estimate"]["logical_calls_before_retries"] == 489
    with store.session() as db:
        assert db.execute("SELECT count(*) FROM recommend_jobs").fetchone()[0] == 0
    request = {**body, "scope_digest": result["scope_digest"], "request_key": "abc"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = list(pool.map(lambda _: client.post(url, json=request).json(), range(2)))
    assert jobs[0] == jobs[1] and jobs[0]["status"] == "draft"
    job = jobs[0]["id"]
    assert client.get(url).json()[0]["id"] == job
    path = f"{ROOT}/recommendations/{job}"
    assert client.get(path).json()["target"] == 243
    lines = []
    for size in (100, 100, 43):
        page = client.get(path + "/rows", params={"after_line": lines[-1] if lines else 0}).json()
        assert len(page["rows"]) == size and "표본 제외" not in str(page)
        lines.extend(r["line"] for r in page["rows"])
    assert lines == list(range(86, 329))
    with store.session(write=True) as db:
        assert db.execute("SELECT count(*) FROM recommend_jobs").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM registrations").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM recommend_groups").fetchone()[0] == 3
        assert "표본 제외" not in db.execute("SELECT payload FROM recommend_rows LIMIT 1").fetchone()[0]
        designs.bump(db, design)
    assert client.post(url, json=request).json() == jobs[0]
    assert client.post(url, json={**request, "prompt": "변경"}).status_code == 409
    assert client.post(url, json={**request, "request_key": "새 요청"}).status_code == 409
    assert client.post(url + "/preview", json=body).status_code == 409


def test_explicit_exclusion_locks_and_unassigned_system(scope):
    client, store, design, url = scope
    revision = seed(store, design, 331)
    body = {"revision": revision, "lines": [1, 1, 2, 329, 330, 331, 87], "exclude_lines": [2, 2, 329]}
    result = client.post(url + "/preview", json=body).json()
    assert [result[k] for k in ("matched", "excluded", "locked", "retained", "target")] == [6, 2, 2, 0, 2]
    assert client.post(url + "/preview", json={"revision": revision, "lines": [2], "include_linked": True}).json()["target"] == 1
    blank = {"column_filter": json.dumps({"system": {"mode": "values", "values": [""]}})}
    data = {"revision": revision, "filters": blank}
    assert client.post(url + "/preview", json=data).json()["target"] == 1
    for bad in ({"lines": []}, {"lines": [888]}, {"lines": [1], "filters": {}}, {"filters": blank, "exclude_lines": [2]},
                {"lines": [1], "documents": list(range(1, 62))}, {"filters": {"typo": "X"}}):
        assert client.post(url + "/preview", json={"revision": revision, **bad}).status_code == 422
    empty = draft(client, url, {"revision": revision, "lines": [2]})
    assert client.post(url, json=empty).status_code == 422


def test_selected_context_and_model_changes_block_creation(scope, publish_standard):
    client, store, design, url = scope
    revision = seed(store, design)
    note = {"domain": "관리", "title": "업무", "text": "ORDER_LOG 업무 이력"}
    doc = client.post(ROOT + "/sources/note", json=note).json()["id"]
    body = {"revision": revision, "lines": [1], "prompt": "담당 지시"}
    preview = client.post(url + "/preview", json=body).json()
    assert preview["documents"] == [doc] and preview["without_evidence"] == 0
    assert client.post(url + "/preview", json={**body, "documents": []}).json()["without_evidence"] == 1
    body["documents"] = [doc]
    request = draft(client, url, body)
    assert client.post(url, json={**request, "prompt": "다른 지시"}).status_code == 409
    client.post(ROOT + "/folders", json={"domain": "관리", "path": "", "note": "설명 변경"}).raise_for_status()
    assert client.post(url, json=request).status_code == 409
    request = draft(client, url, body)
    publish_standard(client, "words", "단어\t약어\n번호\tNO")
    assert client.post(url, json=request).status_code == 409
    request = draft(client, url, body)
    client.app.state.standards_model_revision = lambda: "changed"
    assert client.post(url, json=request).status_code == 409
    request = draft(client, url, body)
    (store.library / "관리" / "업무.txt").write_text("내용 교체", encoding="utf-8")
    assert client.post(url, json=request).status_code == 409
    client.app.state.standards_chat = lambda: None
    client.get(ROOT + "/sources").raise_for_status()
    assert client.post(url, json=request).status_code == 409
    saved = client.post(url, json=draft(client, url, body)).json()
    assert saved["documents"] == [doc] and saved["without_evidence"] == 1


def test_too_many_linked_files_require_explicit_scope_and_empty_files_are_counted(scope):
    from app.standards import library

    client, store, design, url = scope
    revision = seed(store, design)
    for n in range(61):
        library.save(store, "합성", "", f"기준{n}.txt", b"ORDER_LOG")
    kept = library.save(store, "합성", "", "보관.docx", b"")["id"]
    failed = library.save(store, "합성", "", "빈파일.txt", b"")["id"]
    body = {"revision": revision, "lines": [1]}
    result = client.post(url + "/preview", json=body).json()
    assert len(result["linked_documents"]) == 61 and not result["documents"]
    assert result["requires_document_choice"]
    manual = client.post(url + "/preview", json={**body, "documents": []}).json()
    assert not manual["requires_document_choice"] and manual["scope_digest"] != result["scope_digest"]
    assert client.post(url, json=draft(client, url, body)).status_code == 422
    body["documents"] = [kept, failed, kept]
    saved = client.post(url, json=draft(client, url, body)).json()
    assert saved["documents"] == [kept, failed]
    assert saved["empty_documents"] == saved["failed_documents"] == saved["without_evidence"] == 1


def test_large_direct_selection_freezes_rows_and_ignores_new_documents(scope):
    from app.standards import library

    client, store, design, url = scope
    revision = seed(store, design, 1600)
    body = {"revision": revision, "lines": list(range(1600, 500, -1)), "documents": []}
    request = draft(client, url, body)
    library.save(store, "관리", "", "후속.txt", b"OTHER")
    job = client.post(url, json={**request, "budget": {"attempts": 4000}}).json()
    assert job["target"] == 1100 and not job["documents"] and job["groups"] == 11
    with store.session(write=True) as db:
        db.execute("UPDATE design_rows SET version=2,payload='{}' WHERE line=501")
        designs.bump(db, design)
    path = f"{ROOT}/recommendations/{job['id']}"
    assert client.get(path).json()["budget"] == {"attempts": 4000}
    row, = client.get(path + "/rows?limit=1").json()["rows"]
    assert (row["line"], row["version"], row["column"]) == (501, 1, "ITEM_00501")
    assert client.get(path + "/rows?limit=101").status_code == 422


def test_replaced_file_with_unchanged_stat_can_be_previewed_again(scope):
    import os
    from app.standards import library

    client, store, design, url = scope
    revision = seed(store, design)
    doc = library.save(store, "합성", "", "기준.txt", b"ORDER_LOG")["id"]
    path = store.library / "합성" / "기준.txt"
    body = {"revision": revision, "lines": [1], "documents": [doc]}
    request = draft(client, url, body)
    stat = path.stat()
    path.write_bytes(b"OTHER_LOG")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert client.post(url, json=request).status_code == 409
    library.sync(store)
    preview = client.post(url + "/preview", json=body)
    preview.raise_for_status()
    assert preview.json()["without_evidence"] == 1
    assert client.post(url, json=request).status_code == 409
    assert client.post(url, json={**request, "scope_digest": preview.json()["scope_digest"]}).status_code == 200


def test_only_selected_passages_count_and_index_changes_require_new_preview(scope):
    from app.standards import library, register

    client, store, design, url = scope
    revision = seed(store, design, 600)
    doc = library.save(store, "합성", "", "기준.txt", b"order_ log\npre00505post")["id"]
    library.save(store, "합성", "", "기타.txt", b"OTHER")
    body = {"revision": revision, "filters": {}, "documents": [doc]}
    preview = client.post(url + "/preview", json=body).json()
    with store.session(write=True) as db:
        rows = db.execute("SELECT payload FROM design_rows WHERE state='missing'")
        hits = sum(bool(register._context(db, [doc], json.loads(r[0]))) for r in rows)
        assert preview["with_evidence"] == hits == 245
        db.execute("UPDATE passages SET location='다른 위치' WHERE source=?", (doc,))
    assert client.post(url, json={**body, "scope_digest": preview["scope_digest"], "request_key": "index"}).status_code == 409


def test_a_bulk_work_is_named_and_leaves_the_list_only_when_it_is_not_running(scope):
    client, store, design, url = scope
    revision = seed(store, design)
    job = client.post(url, json=draft(client, url, {"revision": revision, "filters": {}, "documents": []})).json()["id"]
    path = f"{ROOT}/recommendations/{job}"
    client.patch(path, json={"name": "정비 전체"}).raise_for_status()
    assert client.get(url).json()[0]["name"] == client.get(path).json()["name"] == "정비 전체"
    with store.session(write=True) as db:
        db.execute("UPDATE recommend_jobs SET status='running' WHERE id=?", (job,))
    assert client.delete(path).status_code == 409
    with store.session(write=True) as db:
        db.execute("UPDATE recommend_jobs SET status='paused' WHERE id=?", (job,))
    client.delete(path).raise_for_status()
    assert client.get(url).json() == [] and client.get(path).json()["closed"] is True
    assert [item["id"] for item in client.get(url, params={"closed": True}).json()] == [job]
    client.post(path + "/restore").raise_for_status()
    assert client.get(url).json()[0]["id"] == job
    assert client.delete(f"{ROOT}/recommendations/999").status_code == 404
