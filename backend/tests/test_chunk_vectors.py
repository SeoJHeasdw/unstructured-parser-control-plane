from array import array
import pytest

from app import embedding, vectordb
from tests.test_chunk_index import _chunks, _client, _parsed

API = "/api/retrieval"


@pytest.fixture
def models(monkeypatch):
    monkeypatch.delenv("MILVUS_URI", raising=False)
    monkeypatch.setenv("EMBED_BASE_URL", "http://gateway.invalid")
    monkeypatch.setenv("EMBED_MODELS", "test")
    calls = []

    def embed(conn, texts):
        calls.append(texts)
        return embedding.EmbedResponse([array("f", (1, 0) if "열" in t else (0, 1)) for t in texts], 8, .1)
    monkeypatch.setattr(embedding, "embed_batch", embed)
    return calls


def _document(client, name, text):
    doc, run = _parsed(client, name, text.encode())
    return doc, {"run_id": run, "revision": _chunks(client, doc)["revision"], "allow_model": True,
                 "connection": "embed", "model": "test"}


def _groups(client):
    return client.get(API + "/collections").json()["collections"]


def test_local_search_all_documents_current_version_and_model_only(tmp_path, models, monkeypatch):
    with _client(tmp_path) as c:
        a, data = _document(c, "A.txt", "열 관리")
        b, other = _document(c, "B.txt", "밀봉 확인")
        assert _groups(c) == [] and not models
        for doc, params in [(a, data), (b, other)]:
            assert c.post(f"{API}/workspace/{doc}/embed", json=params).json()["storage"] == "local"
        groups = _groups(c)
        assert len(groups) == 1 and len(groups[0]["documents"]) == 2 and len(models) == 2
        payload = {"collection": groups[0]["id"], "question": "열"}
        assert c.post(API + "/search", json=payload).status_code == 400 and len(models) == 2
        payload["allow_model"] = True
        results = c.post(API + "/search", json=payload).json()["matches"]
        assert len(models) == 3 and models[-1] == ["열"]
        assert [r["doc_id"] for r in results] == [a, b]
        assert results[0]["text"] == "열 관리" and results[0]["score"] == 1
        assert len(c.post(API + "/search", json={**payload, "doc_id": b}).json()["matches"]) == 1
        assert c.post(f"{API}/workspace/{a}/apply", json={**data, "items": [{"refs": [0], "text": "새 기준"}]}).status_code == 200
        assert len(_groups(c)[0]["documents"]) == 1
        assert c.post(API + "/search", json={**payload, "doc_id": a}).status_code == 409
        monkeypatch.setenv("EMBED_BASE_URL", "http://other.invalid")
        assert c.post(API + "/search", json=payload).status_code == 409 and len(models) == 4


@pytest.mark.parametrize("mode", ["ok", "short", "collision"])
def test_milvus_is_opt_in_checked_and_scoped(tmp_path, monkeypatch, models, mode):
    monkeypatch.setenv("MILVUS_URI", "https://db.invalid")
    calls, records, created = [], {}, set()
    def send(self, path, body):
        calls.append(path)
        if path == "collections/list":
            return list(created) if mode == "collision" or records else []
        if path == "collections/create":
            created.add(body["collectionName"])
            assert body["schema"]["autoID"] is False and body["indexParams"][0]["metricType"] == "COSINE"
            return {}
        if path == "collections/describe":
            if mode == "collision":
                return {"fields": []}
            return {"fields": [{"name": x, "type": "VarChar", "primaryKey": x == "id"} for x in
                               ("id", "doc_id", "batch_id", "text")] + [{"name": "chunk_index", "type": "Int64"},
                               {"name": "vector", "type": "FloatVector", "params": {"dim": 2}}]}
        if path == "entities/upsert":
            for record in body["data"]:
                records[record["id"]] = record
            return {"upsertCount": 0 if mode == "short" else len(body["data"])}
        if path == "entities/search":
            row = next(iter(records.values()))
            assert row["batch_id"] in body["filter"] and body["consistencyLevel"] == "Strong"
            return [{**row, "distance": 0.95}, {**row, "batch_id": "old", "distance": 1}]
        raise AssertionError(path)

    if mode == "collision":
        from app.chunk_vectors import _collection
        created.add(_collection(dict(model_key=embedding.model_key(embedding.find_connection("embed").for_model("test")), prefix="", dims=2)))
    monkeypatch.setattr(vectordb.MilvusSource, "_send", send)
    with _client(tmp_path) as c:
        doc, params = _document(c, "A.txt", "열 관리")
        url = f"{API}/workspace/{doc}/embed"
        target = c.get(API + "/config").json()["milvus"]
        assert c.post(url, json={**params, "destination": "milvus", "target": "changed"}).status_code == 409
        assert not calls and not models
        data = {**params, "destination": "milvus", "target": target["target"]}
        result = c.post(url, json=data)
        if mode != "ok":
            assert result.status_code in (409, 502) and not _groups(c)
            if mode == "collision":
                assert "entities/upsert" not in calls
            return
        assert result.status_code == 200, result.text
        name = result.json()["collection"]
        assert name.startswith("docops_") and _groups(c)[0]["storage"] == "milvus"
        assert c.post(url, json=data).status_code == 200
        assert len(records) == 1 and len(models) == 1
        r = c.post(API + "/search", json={"collection": _groups(c)[0]["id"], "question": "열", "allow_model": True})
        assert [m["score"] for m in r.json()["matches"]] == [.95]
        assert calls.count("collections/create") == 1 and calls[-1] == "entities/search"
