"""확정된 청크의 로컬 벡터와 콘솔에서 적재한 Milvus 컬렉션."""
from __future__ import annotations

import heapq
import itertools
import json
import math
import threading

from app import embedding
from app.chunking import ChunkingError, estimate_tokens
from app.repository import ChunkChanged, now
from app.vectordb import MilvusConfig, MilvusSource, Schema, VectorDbError

_CREATE = threading.Lock()
LOCAL_BATCH = 512           # 로컬 의미 검색이 한 번에 메모리에 올리는 청크 수
_FIELDS = {"id": 64, "doc_id": 255, "batch_id": 64, "text": 65535}


def _hash(*items):
    return embedding.text_hash(json.dumps(items, ensure_ascii=False))


def target(config):
    return {**config.public(), "target": _hash(config.uri, config.db) if config.configured else ""}


def _collection(info):
    return "docops_" + _hash(info["model_key"], info["prefix"], info["dims"])[:20]


def _schema(dims):
    fields = [{"fieldName": name, "dataType": "VarChar", "isPrimary": name == "id",
               "elementTypeParams": {"max_length": size}} for name, size in _FIELDS.items()]
    fields.extend([{"fieldName": "chunk_index", "dataType": "Int64"},
                   {"fieldName": "vector", "dataType": "FloatVector", "elementTypeParams": {"dim": dims}}])
    return {"schema": {"autoID": False, "enableDynamicField": False, "fields": fields},
            "indexParams": [{"fieldName": "vector", "indexName": "vector_index", "metricType": "COSINE", "indexType": "AUTOINDEX"}]}


class ChunkStore(MilvusSource):
    def ensure(self, name, dims):
        db = self.default_db
        with _CREATE:
            if name not in self.collections(db):
                self._send("collections/create", self._body(db, name, **_schema(dims)))
                return
        schema = Schema(self.describe(db, name))
        fields = schema.by_name
        if (schema.pk["name"] != "id" or schema.pk["auto_id"] or schema.desc.get("autoID")
                or set(fields) != {*_FIELDS, "chunk_index", "vector"}
                or any(fields[k]["type"] != "VARCHAR" for k in _FIELDS)
                or fields["chunk_index"]["type"] != "INT64" or fields["vector"]["type"] != "FLOAT_VECTOR"
                or fields["vector"]["dim"] != dims or schema.metric_for("vector") not in (None, "COSINE")):
            raise VectorDbError("이름이 같은 컬렉션의 스키마가 달라 적재를 중단했습니다.", 409)

    def publish(self, info, doc_id, rows, vectors):
        name = _collection(info)
        self.ensure(name, info["dims"])
        batch_id = info["batch_id"]
        size = min(128, max(1, 4_000_000 // (65535 + info["dims"] * 24)))
        for start in range(0, len(rows), size):
            records = [{"id": _hash(batch_id, i), "batch_id": batch_id, "chunk_index": i, "doc_id": doc_id,
                        "text": rows[i]["text"], "vector": list(vectors[i])} for i in range(start, min(start + size, len(rows)))]
            result = self._send("entities/upsert", self._body(self.default_db, name, data=records))
            if not isinstance(result, dict) or str(result.get("upsertCount")) != str(len(records)):
                raise VectorDbError("Milvus 적재 건수를 확인할 수 없습니다. 같은 버전으로 다시 시도하세요.", 502)

    def nearest(self, name, batch_ids, vector):
        for start in range(0, len(batch_ids), 256):
            body = self._body(self.default_db, name, data=[list(vector)], annsField="vector", limit=5,
                              filter="batch_id in " + json.dumps(batch_ids[start:start + 256]), consistencyLevel="Strong",
                              outputFields=["batch_id", "doc_id", "chunk_index", "text"])
            matches = self.call("entities/search", body) or []
            yield from (matches[0] if matches and isinstance(matches[0], list) else matches)


def _validate(vectors, dims):
    if not vectors or not dims or any(len(v) != dims or not any(v) or not all(map(math.isfinite, v)) for v in vectors):
        raise ChunkingError("벡터 차원이나 값이 올바르지 않습니다. 임베딩 모델을 확인하세요.")


def _connection(info, environ):
    model = info.get("model")
    gateway = embedding.find_connection(info.get("connection"), environ)
    if not gateway or not gateway.configured or model not in gateway.models:
        raise ChunkingError("설정에서 임베딩 모델을 연결한 뒤 선택하세요.")
    conn = gateway.for_model(model)
    if info.get("model_key") and embedding.model_key(conn) != info["model_key"]:
        raise VectorDbError("모델 연결이 바뀌었습니다. 청크를 다시 임베딩하세요.", 409)
    return conn


def publish(repo, doc_id, saved, body, environ, cache):
    if saved["state"] != "ready" or not saved["chunk_count"]:
        raise ChunkingError("먼저 청크를 적용하세요.")
    destination = body.get("destination", "local")
    if destination not in ("local", "milvus"):
        raise ChunkingError("저장 위치를 확인하세요.")
    config = MilvusConfig.from_env()
    remote = destination == "milvus"
    if remote and (not config.configured or body.get("target") != target(config)["target"]):
        raise VectorDbError("Milvus 연결이 바뀌었습니다. 저장 위치를 다시 확인하세요.", 409)
    conn = _connection({"model": body.get("model"), "connection": body.get("connection")}, environ)
    spec = embedding.spec_for(conn.model_id) or {}
    prefix = spec.get("doc_prefix", "")
    rows = repo.chunk_rows(doc_id, saved["run_id"], saved["strategy_key"])
    if len(rows) != saved["chunk_count"]:
        raise ChunkChanged
    if remote and any(len(c["text"].encode()) > _FIELDS["text"] for c in rows):
        raise ChunkingError("Milvus의 청크 본문 한도(65,535바이트)를 넘습니다. 더 작게 나눠 주세요.")
    texts = [prefix + c["text"] for c in rows]
    if spec.get("max_tokens"):
        over = [str(i + 1) for i, t in enumerate(texts) if estimate_tokens(t) > spec["max_tokens"]]
        if over:
            raise ChunkingError(f"모델의 예상 입력 한도를 넘습니다. 청크 {', '.join(over[:6])}번을 나눠 주세요.")
    vectors = embedding.semantic_embedder(conn, cache, True)(texts)
    dims = len(vectors[0])
    _validate(vectors, dims)
    info = dict(connection=conn.key, model=conn.model_id, model_key=embedding.model_key(conn), dims=dims, count=len(rows),
                prefix=prefix, created_at=now(), storage=destination)
    info["collection"] = _collection(info)
    if remote:
        with repo.connect() as sql:
            repo.check_revision(sql, doc_id, saved["run_id"], body["revision"])
        info.update(target=body["target"], db=config.db, batch_id=_hash(doc_id, saved["run_id"], body["revision"]))
        ChunkStore(config).publish(info, doc_id, rows, vectors)
    repo.link_vectors(doc_id, saved["run_id"], body["revision"], info)
    return info


def _groups(repo):
    groups = {}
    for row in repo.vector_documents():
        info = json.loads(row["embedding"])
        name = _collection(info)
        key = _hash(info.get("target"), name)
        group = groups.setdefault(key, {"id": key, "collection": name, "storage": info.get("storage", "local"),
                                        "db": info.get("db"), "model": info["model"], "dims": info["dims"],
                                        "documents": [], "count": 0})
        group["documents"].append(row)
        group["count"] += row["chunk_count"]
    return groups


def collections(repo):
    items = list(_groups(repo).values())
    for group in items:
        for row in group["documents"]:
            row["created_at"] = json.loads(row.pop("embedding"))["created_at"]
            row.pop("strategy_key")
    return {"collections": items}


def _match(doc, index, score, text):
    return {"doc_id": doc["id"], "name": doc["name"], "index": index, "score": score, "text": text}


def _stored(repo, docs):
    """문서들의 저장 청크 (문서, 번호, 글). 연결 하나로 읽는다."""
    for doc, rows in repo.chunk_rows_of(docs):
        if len(rows) != doc["chunk_count"]:
            raise ChunkChanged
        prefix = json.loads(doc["embedding"])["prefix"]
        for index, row in enumerate(rows):
            yield doc, index, prefix, row["text"]


def _local(repo, docs, conn, cache, q):
    query = embedding.unit_vector(q)
    load = embedding.semantic_embedder(conn, cache, False)
    rows = _stored(repo, docs)
    while batch := list(itertools.islice(rows, LOCAL_BATCH)):
        try:
            vectors = load([prefix + text for _, _, prefix, text in batch])
        except ChunkingError:
            raise ChunkingError("저장 벡터가 없습니다. 다시 임베딩하세요.") from None
        _validate(vectors, len(q))
        for at, score in embedding.top_k(query, [embedding.unit_vector(v) for v in vectors], 5):
            doc, index, _, text = batch[at]
            yield _match(doc, index, score, text)


def _remote(config, group, docs, q):
    batches = {json.loads(doc["embedding"])["batch_id"]: doc for doc in docs}
    for row in ChunkStore(config).nearest(group["collection"], list(batches), q):
        try:
            doc = batches.get(row["batch_id"])
            if not doc or row["doc_id"] != doc["id"]:
                continue
            index, score = int(row["chunk_index"]), float(row["distance"])
            if 0 <= index < doc["chunk_count"] and math.isfinite(score) and isinstance(row["text"], str):
                yield _match(doc, index, score, row["text"])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise VectorDbError("Milvus 검색 결과의 필드를 확인하세요.", 502) from None


def search(repo, body, environ, cache, saved=None):
    question = body.get("question")
    if body.get("allow_model") is not True or not isinstance(question, str) or not 1 <= len(question.strip()) <= 2000:
        raise ChunkingError("모델 호출을 선택하고 1~2,000자의 질문을 입력하세요.")
    key, doc_id = body.get("collection"), body.get("doc_id")
    if saved:
        if not saved["embedding"]:
            raise ChunkingError("먼저 임베딩을 실행하세요.")
        meta = json.loads(saved["embedding"])
        key = _hash(meta.get("target"), _collection(meta))
    group = _groups(repo).get(str(key))
    docs = [d for d in group["documents"] if doc_id is None or d["id"] == doc_id] if group else []
    if not docs or (saved and docs[0]["embedding"] != saved["embedding"]):
        raise ChunkChanged
    info = json.loads(docs[0]["embedding"])
    remote = group["storage"] == "milvus"
    config = MilvusConfig.from_env()
    if remote and (not config.configured or target(config)["target"] != info["target"]):
        raise VectorDbError("적재할 때 사용한 Milvus 연결을 확인하세요.", 409)
    conn = _connection(info, environ)
    prefix = (embedding.spec_for(conn.model_id) or {}).get("query_prefix", "")
    vectors = embedding.embed_batch(conn, [prefix + question.strip()]).vectors
    _validate(vectors, info["dims"])
    matches = _remote(config, group, docs, vectors[0]) if remote else _local(repo, docs, conn, cache, vectors[0])
    top = heapq.nlargest(5, matches, key=lambda row: row["score"])
    latest = _groups(repo).get(key)
    if not latest or docs != [d for d in latest["documents"] if doc_id is None or d["id"] == doc_id]:
        raise ChunkChanged
    if saved:
        return {"matches": [{"index": m["index"], "score": m["score"]} for m in top]}
    return {"matches": top}
