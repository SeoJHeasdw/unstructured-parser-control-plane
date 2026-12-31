"""콘솔에서 만든 Milvus 컬렉션과 검색 연결의 수명."""
from array import array

import pytest

from app import embedding, vectordb
from tests.test_chunk_index import _client, _chunks
from tests.test_chunk_vectors import _document, _groups, API

URL = "/api/vectordb/milvus/collections"


@pytest.fixture
def remote(monkeypatch):
    monkeypatch.setenv("MILVUS_URI", "http://milvus.invalid")
    monkeypatch.setenv("MILVUS_DB", "docs")
    monkeypatch.setenv("EMBED_BASE_URL", "http://gateway.invalid")
    monkeypatch.setenv("EMBED_MODELS", "test,other")
    db = {"foreign": {"collectionID": 31, "fields": [], "rows": {}}}
    calls = []

    def send(self, path, body):
        assert body["dbName"] == "docs"
        calls.append(path)
        name = body.get("collectionName")
        if path == "collections/list":
            return list(db)
        if path == "collections/create":
            assert name not in db
            db[name] = {"collectionID": 987654321123456788 + len(db), "collectionName": name, "description": body["description"],
                        "fields": [{"name": f["fieldName"], "type": f["dataType"], "params": f.get("elementTypeParams", {}),
                                    "primaryKey": f.get("isPrimary")} for f in body["schema"]["fields"]],
                        "indexes": body["indexParams"], "rows": {}, "load": "LoadStateLoaded"}
            return {}
        item = db[name]
        if path == "collections/describe":
            return item
        if path == "collections/get_stats":
            return {"rowCount": len(item["rows"])}
        if path == "collections/rename":
            item["collectionName"] = body["newCollectionName"]
            db[body["newCollectionName"]] = db.pop(name)
            return {}
        if path == "collections/drop":
            del db[name]
            return {}
        if path == "entities/upsert":
            item["rows"].update({row["id"]: row for row in body["data"]})
            return {"upsertCount": len(body["data"])}
        if path == "entities/search":
            return [dict(row, distance=1) for row in item["rows"].values()]
        raise AssertionError(path)

    def embed(conn, texts):
        calls.append("embed")
        return embedding.EmbedResponse([array("f", [0, 1]) for _ in texts], 1, .01)
    monkeypatch.setattr(vectordb.MilvusSource, "_send", send)
    monkeypatch.setattr(embedding, "embed_batch", embed)
    return db, calls


def _create(c, dim=2):
    data = c.get(URL).json()
    assert data["configured"] and data["db"] == "docs"
    draft = {"target": data["target"], "name": "qc_docs", "dims": dim}
    res = c.post(URL, json=draft)
    assert res.status_code == 200, res.text
    assert c.post(URL, json=draft).status_code == 409
    return draft


def _selected(c, name):
    data = c.get(URL).json()
    item = next(item for item in data["collections"] if item["name"] == name)
    return dict(item, target=data["target"])


def _drop(c, item, confirm):
    return c.request("DELETE", URL, json=dict(item, confirm=confirm))


def test_create_select_publish_rename_search_and_drop(tmp_path, remote):
    db, calls = remote
    with _client(tmp_path) as c:
        draft = _create(c)
        item = _selected(c, "qc_docs")
        assert item["managed"] and item["id"] == "987654321123456789" and item["rows"] == 0
        assert "embed" not in calls
        doc, params = _document(c, "sample.txt", "배관 압력")
        payload = dict(params, destination="milvus", target=draft["target"], collection=item["name"], collection_id=item["id"])
        assert c.post(f"{API}/workspace/{doc}/embed", json=payload).json()["collection"] == "qc_docs"
        assert len(db["qc_docs"]["rows"]) == 1
        assert _drop(c, item, "qc_docs").status_code == 409
        item = _selected(c, "qc_docs")
        assert item["documents"] == 1 and item["model"] == "test"
        assert c.post(f"{API}/workspace/{doc}/embed", json=dict(payload, model="other")).status_code == 409
        assert calls.count("embed") == 1
        assert c.patch(URL, json=dict(item, new_name="archive")).status_code == 200
        assert _groups(c)[0]["collection"] == "archive" and "qc_docs" not in db
        assert c.post(f"{API}/workspace/{doc}/embed", json=payload).status_code == 409
        query = {"allow_model": True, "question": "압력", "collection": _groups(c)[0]["id"]}
        assert c.post(API + "/compare-search", json=query).json()["results"][0]["doc_id"] == doc
    with _client(tmp_path) as c:
        item = _selected(c, "archive")
        assert item["managed"] and item["documents"] == 1
        assert _drop(c, item, "ARCHIVE").status_code == 400
        assert _drop(c, item, "archive").status_code == 200
        assert set(db) == {"foreign"} and _groups(c) == []
        assert not _chunks(c, doc)["embedding"] and _chunks(c, doc)["state"] == "ready"


def test_external_recreated_and_wrong_dimension_are_protected(tmp_path, remote, monkeypatch):
    db, calls = remote
    with _client(tmp_path) as c:
        foreign = _selected(c, "foreign")
        assert not foreign["managed"]
        assert _drop(c, foreign, "foreign").status_code == 409
        for name in ["123", "a-b", "docops_auto", "foo/bar", ""]:
            assert c.post(URL, json=dict(target=foreign["target"], name=name, dims=4)).status_code == 400
        draft = _create(c, 4)
        item = _selected(c, "qc_docs")
        doc, params = _document(c, "sample.txt", "배관 압력")
        body = dict(params, destination="milvus", target=draft["target"], collection=item["name"], collection_id=item["id"])
        assert c.post(f"{API}/workspace/{doc}/embed", json=body).status_code == 409
        assert "entities/upsert" not in calls
        db["qc_docs"]["collectionID"] += 1
        assert _drop(c, item, "qc_docs").status_code == 409
        assert c.patch(URL, json=dict(item, new_name="other")).status_code == 409
        monkeypatch.setenv("MILVUS_DB", "different")
        assert c.post(URL, json=dict(draft, name="new_docs")).status_code == 409
        assert not {"collections/drop", "collections/rename"}.intersection(calls)


def test_collection_admin_preview_rejects_changed_rows_and_does_not_touch_another_collection(tmp_path, remote):
    db, calls = remote
    with _client(tmp_path) as c:
        draft = _create(c)
        second = c.post(URL, json=dict(draft, name="archive")).json()
        assert c.get(API + "/config").json()["milvus"]["collections"][0]["id"] == second["id"]
        item = _selected(c, "qc_docs")
        assert c.patch(URL, json=dict(item, new_name="archive")).status_code == 409
        db["qc_docs"]["rows"]["external"] = {"text": "추가한 글"}
        assert _drop(c, item, "qc_docs").status_code == 409
        assert "collections/drop" not in calls
        assert c.patch(URL, json=dict(item, new_name="changed")).status_code == 409
        assert set(db) == {"qc_docs", "archive", "foreign"}
