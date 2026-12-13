from array import array

import pytest

from app import embedding, llm
from app.chunking import Source, run_strategy
from tests.test_chunk_index import _chunks, _client, _parsed, _settled

TABLE = "| 항목 | 최소 | 최대 |\n|---|---|---|\n| 온도 | 2 | 8 |\n| 압력 | 13 | 25 |"
COLUMNS = {"kind": "element", "params": {"table": "columns", "size": 400}}


def test_column_policy_keeps_the_row_identifiers_and_provenance():
    chunks = run_strategy(Source(TABLE), COLUMNS)["chunks"]
    assert len(chunks) == 2
    for c, field in zip(chunks, ("최소", "최대")):
        assert all(word in c["text"] for word in (field, "항목", "온도", "압력"))
        assert "table-column" in c["flags"]
        assert {s["role"] for s in c["source_spans"]} == {"derived"}
    assert "최대" not in chunks[0]["text"] and "최소" not in chunks[1]["text"]


def _ver(saved):
    return {k: saved[k] for k in ("revision", "run_id")}


def test_real_chunks_are_searchable_and_versioned(tmp_path):
    with _client(tmp_path) as client:
        doc, run = _parsed(client, "Limits.md", TABLE.encode())
        other, _ = _parsed(client, "unrelated.md", b"untouched")
        intact = _chunks(client, other)
        saved = _chunks(client, doc)
        url = f"/api/retrieval/workspace/{doc}/apply"
        r = client.post("/api/retrieval/chunk", json={"source": {"doc_id": doc}, "strategies": [COLUMNS]}).json()["results"][0]
        payload = {**_ver(saved), "strategy": COLUMNS, "preview_hash": r["preview_hash"],
                   "items": [{"refs": [0], "text": "재검사 기준"}, {"refs": [1], "text": r["chunks"][1]["text"]}]}
        assert client.post(url, json={**payload, "preview_hash": "old"}).status_code == 409
        assert client.post(url, json={**payload, "items": []}).status_code == 400
        result = client.post(url, json=payload)
        assert result.status_code == 200, result.text
        applied = result.json()
        assert applied["custom"] and applied["chunks"][0]["flags"] == ["edited"]
        assert _chunks(client, other)["revision"] == intact["revision"]
        assert client.post(url, json=payload).status_code == 409
        assert client.get("/api/search", params={"q": "재검사"}).json()["results"][0]["doc_id"] == doc
        assert client.get(f"/api/live/documents/{doc}/result").json()["markdown"].strip() == TABLE
    with _client(tmp_path) as client:
        assert _chunks(client, doc)["revision"] == applied["revision"]
        assert client.get("/api/search/status").json()["pending"] == 0
        assert client.post(url, json={**_ver(applied), "reset": True}).json()["chunks"][0]["text"] == saved["chunks"][0]["text"]


def test_vectors_cache_and_query_use_the_applied_chunks(tmp_path, monkeypatch):
    monkeypatch.setenv("EMBED_BASE_URL", "http://fake.invalid")
    monkeypatch.setenv("EMBED_MODELS", "test")
    calls = []

    def embed(conn, texts):
        calls.append(texts)
        return embedding.EmbedResponse([array("f", (1, 0) if "압력" in t else (0, 1)) for t in texts], 8, .1)

    monkeypatch.setattr(embedding, "embed_batch", embed)
    with _client(tmp_path) as client:
        doc, _ = _parsed(client, "limits.txt", "압력 기준과 온도 기준".encode())
        url = f"/api/retrieval/workspace/{doc}/"
        saved = _chunks(client, doc)
        assert not calls
        items = [{"refs": [0], "text": text} for text in ("온도 기준", "압력 기준")]
        saved = client.post(url + "apply", json={**_ver(saved), "items": items}).json()
        data = {**_ver(saved), "model": "test", "connection": "embed"}
        assert client.post(url + "embed", json=data).status_code == 400 and not calls
        data["allow_model"] = True
        for _ in range(2):
            info = client.post(url + "embed", json=data)
            assert info.status_code == 200, info.text
            assert info.json()["count"] == 2 and info.json()["dims"] == 2
        assert calls == [["온도 기준", "압력 기준"]]
        assert _chunks(client, doc)["embedding"]["model"] == "test"
        match = client.post(url + "query", json={**data, "question": "압력"}).json()["matches"][0]
        assert match == {"index": 1, "score": 1.0}
        after = client.post(url + "apply", json={**_ver(saved), "items": items[1:]}).json()
        assert not after["embedding"]
        assert client.post(url + "embed", json=data).status_code == 409
        assert len(calls) == 2


@pytest.mark.parametrize("reply,code", [("1", 200), ("3", 400), ("잘못된 응답", 400)])
def test_llm_proposes_only_an_existing_boundary(tmp_path, monkeypatch, reply, code):
    conn = llm.ModelConnection("primary", "test", "http://fake.invalid", "", "test")
    monkeypatch.setattr(llm, "suggest_boundary", lambda *args: reply)
    with _client(tmp_path, models=(conn,)) as client:
        doc, _ = _parsed(client, "a.txt", b"First. Second.")
        data = _ver(_chunks(client, doc))
        url = f"/api/retrieval/workspace/{doc}/suggest"
        response = client.post(url, json={**data, "allow_model": True, "connection": "primary", "text": "First. Second."})
        assert response.status_code == code, response.text
        if code == 200:
            assert response.json()["left"] == "First." and response.json()["right"] == "Second."
        assert _ver(_chunks(client, doc)) == data


def test_semantic_draft_uses_cached_vectors_and_reparse_resets_it(tmp_path, monkeypatch):
    monkeypatch.setenv("EMBED_BASE_URL", "http://fake.invalid")
    monkeypatch.setenv("EMBED_MODELS", "test")
    calls = []

    def embed(conn, texts):
        calls.append(texts)
        return embedding.EmbedResponse([array("f", (1, i + 1)) for i, _ in enumerate(texts)], 1, .1)

    monkeypatch.setattr(embedding, "embed_batch", embed)
    with _client(tmp_path) as client:
        doc, run = _parsed(client, "steps.txt", b"Prepare the materials. Check the temperature. Stop if needed.")
        saved = _chunks(client, doc)
        strategy = {"kind": "semantic", "params": {"size": 400, "connection": "embed", "model": "test"}}
        body = {"source": {"doc_id": doc, "run_id": run}, "strategies": [strategy]}
        route = "/api/retrieval/chunk"
        assert client.post(route, json=body).json()["results"][0]["pending"] and not calls
        preview = client.post(route, json={**body, "embed": True}).json()["results"][0]
        assert preview["chunks"] and len(calls) == 1
        payload = {**_ver(saved), "strategy": strategy, "preview_hash": preview["preview_hash"],
                   "items": [{"refs": [i], "text": c["text"]} for i, c in enumerate(preview["chunks"])]}
        url = f"/api/retrieval/workspace/{doc}/apply"
        response = client.post(url, json=payload)
        assert response.status_code == 200, response.text
        assert response.json()["custom"] and len(calls) == 1
        assert client.post(f"/api/live/documents/{doc}/process", json=None).status_code == 202
        _settled(client, doc)
        latest = _chunks(client, doc)
        assert latest["run_id"] != run and not latest.get("custom") and len(calls) == 1
        assert client.post(url, json=payload).status_code == 409
