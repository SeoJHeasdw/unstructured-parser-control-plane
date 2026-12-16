"""문서마다 저장하는 청크: 파싱 성공 뒤 외부 호출 없이 나누고, 상태는 파싱과 따로 둔다."""
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app import chunk_index
from app.chunk_index import DEFAULT_STRATEGY, build, clean_strategy, strategy_key
from app.chunking import ChunkingError
from app.config import Settings
from main import create_app
from tests.raw_upload import raw

TABLE = "# 보관 조건\n\n| 항목 | 값 |\n|---|---|\n| 온도 | -70 |\n| 습도 | 40 |\n\n## 비고\n\n냉동고 B-2는 점검 중이다.\n"
HEADER_LINE = 3


def _client(tmp_path, **settings):
    return TestClient(create_app(Settings(runtime_dir=tmp_path / "rt", **settings)))


def _wait(fetch, done) -> dict:
    for _ in range(400):
        body = fetch()
        if done(body):
            return body
        time.sleep(0.05)
    raise AssertionError(f"기다린 상태가 되지 않았습니다: {body}")


def _chunks(client, doc_id: str, done=lambda body: body["state"] in ("ready", "failed")) -> dict:
    return _wait(lambda: client.get(f"/api/live/documents/{doc_id}/chunks").json(), done)


def _covering(chunks: list[dict], line: int) -> dict:
    return next(chunk for chunk in chunks if chunk["line"] <= line <= chunk["line_end"])


def _settled(client, doc_id: str) -> None:
    _wait(lambda: client.get(f"/api/live/documents/{doc_id}").json(), lambda doc: doc["status"] != "processing")


def _parsed(client, name: str, data: bytes) -> tuple[str, str]:
    doc = client.post("/api/live/documents", **raw(name, data)).json()
    assert client.post(f"/api/live/documents/{doc['id']}/process", json=None).status_code == 202
    _settled(client, doc["id"])
    return doc["id"], client.get(f"/api/live/documents/{doc['id']}/runs").json()["runs"][0]["run_id"]


def test_build_keeps_the_markdown_lines_each_chunk_came_from():
    lines = TABLE.split("\n")
    for size in (40, 400):
        chunks = build(TABLE, [], clean_strategy({"kind": "element", "params": {"unit": "tokens", "size": size}}))
        for chunk in chunks:
            first, last = chunk["source_spans"][0]["start"], chunk["source_spans"][-1]["end"]
            assert TABLE[first:].startswith(lines[chunk["line"] - 1].strip()), chunk
            assert lines[chunk["line_end"] - 1].strip() and lines[chunk["line_end"] - 1].strip() in TABLE[first:last], chunk
        assert "| 항목 | 값 |" in _covering(chunks, HEADER_LINE)["text"]
        assert chunks[-1]["heading_path"] == ["보관 조건", "비고"]


def test_the_stored_strategy_never_calls_an_embedding_model():
    with pytest.raises(ChunkingError, match="의미 기반"):
        clean_strategy({"kind": "semantic", "params": {}})
    first = clean_strategy(DEFAULT_STRATEGY)
    assert strategy_key(first) == strategy_key(clean_strategy(DEFAULT_STRATEGY))
    assert strategy_key(first) != strategy_key(clean_strategy({"kind": "element", "params": {"unit": "tokens", "size": 800}}))


def test_a_parsed_document_is_chunked_in_the_background(tmp_path):
    with _client(tmp_path) as client:
        doc_id, run_id = _parsed(client, "보관 조건.md", TABLE.encode("utf-8"))
        body = _chunks(client, doc_id)
        assert body["state"] == "ready" and body["run_id"] == run_id and body["is_stale"] is False
        assert body["strategy"]["kind"] == "element" and body["strategy_label"] == "요소 단위(표·그림 구분) · 400토큰"
        assert "| 항목 | 값 |" in _covering(body["chunks"], HEADER_LINE)["text"] and body["chunks"][-1]["line"] == 8
        listed = client.get("/api/live/documents", params={"limit": 10}).json()["documents"][0]
        assert listed["chunks"] == {"state": "ready", "count": len(body["chunks"])}


def test_existing_documents_are_chunked_without_parsing_again(tmp_path):
    with _client(tmp_path, chunk_index=False) as client:
        doc_id, run_id = _parsed(client, "메모.txt", "LOT-7 보관 온도 -70\n".encode("utf-8"))
        assert client.get(f"/api/live/documents/{doc_id}/chunks").json()["state"] == "pending"
        assert client.get("/api/live/documents", params={"limit": 10}).json()["documents"][0]["chunks"]["state"] == "pending"
    with _client(tmp_path) as client:   # 다음 시작에서 채운다
        body = _chunks(client, doc_id)
        assert body["state"] == "ready" and body["run_id"] == run_id
        assert len(client.get(f"/api/live/documents/{doc_id}/runs").json()["runs"]) == 1


def test_chunking_failure_is_its_own_state_and_parsing_stays_done(tmp_path, monkeypatch):
    def refuse(*_):
        raise ChunkingError("이 글은 나눌 수 없습니다(글자 조건).")

    monkeypatch.setattr(chunk_index, "build", refuse)
    with _client(tmp_path, chunk_index=False) as client:
        doc_id, _ = _parsed(client, "긴 글.txt", "본문".encode("utf-8"))
        body = client.post(f"/api/live/documents/{doc_id}/chunks").json()
        assert body["state"] == "failed" and body["chunks"] == [] and "자" in body["error"]
        assert client.get(f"/api/live/documents/{doc_id}").json()["status"] == "completed"
        listed = client.get("/api/live/documents", params={"limit": 10}).json()["documents"][0]
        assert listed["status"] == "completed" and listed["chunks"]["state"] == "failed"


def test_rechunking_without_a_successful_parse_is_refused(tmp_path):
    with _client(tmp_path, chunk_index=False) as client:
        doc = client.post("/api/live/documents", **raw("메모.txt", b"x")).json()
        assert client.get(f"/api/live/documents/{doc['id']}/chunks").json()["state"] == "none"
        assert client.post(f"/api/live/documents/{doc['id']}/chunks").status_code == 409
        assert client.get(f"/api/live/documents/{'0' * 32}/chunks").status_code == 404


def test_a_new_strategy_rechunks_every_document_and_keeps_one_set(tmp_path):
    with _client(tmp_path) as client:
        doc_id, _ = _parsed(client, "보관 조건.md", TABLE.encode("utf-8"))
        before = [chunk["text"] for chunk in _chunks(client, doc_id)["chunks"]]
        bad = client.put("/api/live/chunk-settings", json={"strategy": {"kind": "semantic", "params": {}}})
        assert bad.status_code == 422
        saved = client.put("/api/live/chunk-settings", json={"strategy": {"kind": "fixed", "params": {"unit": "chars", "size": 50, "overlap": 0}}}).json()
        assert saved["origin"] == "saved" and saved["strategy"]["kind"] == "fixed"
        body = _chunks(client, doc_id, lambda b: b["state"] == "ready" and b["strategy"]["kind"] == "fixed")
        assert [chunk["text"] for chunk in body["chunks"]] != before
        assert (tmp_path / "rt" / "settings" / "chunking.json").is_file()
        assert client.put("/api/live/chunk-settings", json={"strategy": None}).json()["origin"] == "default"
        assert client.put("/api/live/chunk-settings", json={}).status_code == 422
    with sqlite3.connect(tmp_path / "rt" / "documents.sqlite3") as conn:
        assert conn.execute("SELECT COUNT(*) FROM chunk_sets WHERE document_id=?", (doc_id,)).fetchone()[0] == 1


def test_a_new_run_replaces_the_previous_runs_chunks(tmp_path):
    with _client(tmp_path) as client:
        doc_id, first = _parsed(client, "메모.txt", "첫 판 LOT-1\n".encode("utf-8"))
        assert _chunks(client, doc_id)["run_id"] == first
        client.post(f"/api/live/documents/{doc_id}/process", json=None)
        _settled(client, doc_id)
        latest = client.get(f"/api/live/documents/{doc_id}/runs").json()["runs"][0]["run_id"]
        assert latest != first
        _chunks(client, doc_id, lambda b: b["state"] == "ready" and b["run_id"] == latest)
    with sqlite3.connect(tmp_path / "rt" / "documents.sqlite3") as conn:
        assert conn.execute("SELECT DISTINCT run_id FROM chunks WHERE document_id=?", (doc_id,)).fetchall() == [(latest,)]


def test_chunk_badges_follow_the_latest_human_verdict(tmp_path):
    with _client(tmp_path) as client:
        doc_id, run_id = _parsed(client, "보관 조건.md", TABLE.encode("utf-8"))
        assert "confirmed-wrong" not in _covering(_chunks(client, doc_id)["chunks"], HEADER_LINE)["flags"]
        review = client.post("/api/live/reviews", json={"document_id": doc_id, "run_id": run_id, "line": HEADER_LINE, "note": "머리행 틀림"})
        assert review.status_code in (200, 201), review.text
        assert client.patch(f"/api/live/reviews/{review.json()['id']}", json={"status": "wrong"}).status_code == 200
        table = _covering(client.get(f"/api/live/documents/{doc_id}/chunks").json()["chunks"], HEADER_LINE)
        assert table["qc_counts"]["wrong"] == 1 and "confirmed-wrong" in table["flags"]
        assert client.patch(f"/api/live/reviews/{review.json()['id']}", json={"status": "correct"}).status_code == 200
        table = _covering(client.get(f"/api/live/documents/{doc_id}/chunks").json()["chunks"], HEADER_LINE)
        assert "qc_counts" not in table and "confirmed-wrong" not in table["flags"]
