"""현재 콘솔이 만든 Milvus 컬렉션과 문서별 검색 연결."""
import hashlib
import json
import re
from threading import RLock
from uuid import uuid4

from app import vectordb
from app.vectordb import MilvusSource, VectorDbError

operations = RLock()
_CHANGED = "컬렉션이나 연결 상태가 바뀌었습니다. 목록을 새로고침하세요."


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,254}", value):
        raise VectorDbError("이름은 영문 또는 밑줄로 시작하고 영문·숫자·밑줄로 255자까지 입력하세요.")
    if value.lower().startswith("docops_"):
        raise VectorDbError("docops_는 자동 컬렉션에서 쓰는 이름입니다.")
    return value


def _id(desc):
    value = desc.get("collectionID", desc.get("collectionId"))
    return str(value) if str(value).isdigit() and int(value) > 0 else ""


def _registered(repo, target):
    with repo.connect() as sql:
        return {row["name"]: dict(row) for row in sql.execute(
            "SELECT * FROM milvus_collections WHERE target=? ORDER BY name", (target,))}


def choices(repo, target):
    return [{"id": item["collection_id"], "name": item["name"], "dims": item["dims"], "model": item["model"]}
            for item in _registered(repo, target).values()] if target else []


def _links(sql, target, cid):
    return list(sql.execute("""SELECT document_id, embedding FROM chunk_sets WHERE embedding IS NOT NULL
        AND json_extract(embedding, '$.target')=? AND json_extract(embedding, '$.collection_id')=?
        ORDER BY document_id""", (target, cid)))


def _owned(record, desc):
    return bool(record and record["collection_id"] == _id(desc)
                and record["marker"] == desc.get("description") and record["name"] == desc.get("collectionName"))


def _item(repo, source, target, name, record):
    db = source.default_db
    item = dict(name=name, id="", managed=False, rows=None, documents=0, model=None, dims=None,
                metric=None, load=None, revision=None, error=None, fields=[], partitions=None)
    try:
        desc = source.describe(db, name)
        item.update(id=_id(desc), load=desc.get("load"))
        schema = vectordb.Schema(desc)
        item.update(fields=[{key: field[key] for key in ("name", "type", "primary_key", "dim", "max_length")}
                            for field in schema.fields], partitions=desc.get("partitionsNum"))
        vector = schema.vector_field()
        if vector:
            item.update(dims=vector["dim"], metric=schema.metric_for(vector["name"]))
        item["rows"] = source.row_count(db, name)
        if _owned(record, desc):
            with repo.connect() as sql:
                links = _links(sql, target, item["id"])
            stamp = [target, name, item["id"], record["marker"], record["model_key"], item["rows"],
                     desc.get("aliases"), [tuple(link) for link in links]]
            item.update(managed=True, documents=len(links), model=record["model"],
                        revision=hashlib.sha256(json.dumps(stamp).encode()).hexdigest())
        elif record:
            item["error"] = "등록된 컬렉션과 식별 정보가 다릅니다."
    except VectorDbError as exc:
        item["error"] = exc.message
    return item


def listing(repo, config, target):
    result = dict(configured=config.configured, uri=config.public()["uri"], db=config.db, target=target, collections=[])
    if not config.configured:
        return result
    source = MilvusSource(config)
    records = _registered(repo, target)
    names = sorted(source.collections(config.db))
    result["collections"] = vectordb._map(lambda name: _item(repo, source, target, name, records.get(name)), names, 4)
    return result


def verify(repo, source, target, name, cid, model_key, dims=None):
    record = _registered(repo, target).get(name) if isinstance(name, str) else None
    if not record or record["collection_id"] != cid:
        raise VectorDbError(_CHANGED, 409)
    if record["model_key"] and record["model_key"] != model_key:
        raise VectorDbError("이 컬렉션은 다른 임베딩 모델 또는 게이트웨이에 연결되어 있습니다.", 409)
    if dims is not None and record["dims"] != dims:
        raise VectorDbError(f"컬렉션은 {record['dims']}차원, 모델 응답은 {dims}차원입니다. 저장 위치를 다시 선택하세요.", 409)
    desc = source.describe(source.default_db, name)
    if not _owned(record, desc):
        raise VectorDbError(_CHANGED, 409)
    return desc


def bind(repo, info):
    with repo.connect() as sql:
        sql.execute("""UPDATE milvus_collections SET model_key=?, model=?
            WHERE target=? AND collection_id=? AND model_key IS NULL""",
                    (info["model_key"], info["model"], info["target"], info["collection_id"]))


def _apply(repo, target, item, new_name):
    cid = item["id"]
    with repo.connect() as sql:
        sql.execute("BEGIN IMMEDIATE")
        if new_name:
            sql.execute("UPDATE milvus_collections SET name=? WHERE target=? AND collection_id=?", (new_name, target, cid))
        else:
            sql.execute("DELETE FROM milvus_collections WHERE target=? AND collection_id=?", (target, cid))
        for doc_id, raw in _links(sql, target, cid):
            updated = json.dumps({**json.loads(raw), "collection": new_name}) if new_name else None
            sql.execute("UPDATE chunk_sets SET embedding=? WHERE document_id=?", (updated, doc_id))


def change(repo, config, target, method, body, schema_for):
    if not config.configured or body.get("target") != target:
        raise VectorDbError("Milvus 서버 또는 데이터베이스가 바뀌었습니다. 다시 확인하세요.", 409)
    name = _name(body.get("name"))
    source, db = MilvusSource(config), config.db
    with operations:
        records = _registered(repo, target)
        names = source.collections(db)
        if method == "POST":
            dims = body.get("dims")
            if type(dims) is not int or not 2 <= dims <= 32768:
                raise VectorDbError("벡터 차원은 2~32,768 사이의 정수로 입력하세요.")
            if name in names or name in records:
                raise VectorDbError("이미 같은 이름의 컬렉션이 있습니다.", 409)
            marker = "docops:" + uuid4().hex
            source._send("collections/create", source._body(db, name, description=marker, **schema_for(dims)))
            desc = source.describe(db, name)
            cid = _id(desc)
            if not cid or desc.get("description") != marker or desc.get("collectionName") != name:
                raise VectorDbError("생성한 컬렉션의 식별 정보를 확인하지 못했습니다. 실제 목록을 다시 확인하세요.", 502)
            with repo.connect() as sql:
                sql.execute("INSERT INTO milvus_collections(target,collection_id,name,dims,marker) VALUES (?,?,?,?,?)",
                            (target, cid, name, dims, marker))
            return {"name": name, "id": cid}

        if name not in names or name not in records:
            raise VectorDbError("이 콘솔에서 직접 만든 컬렉션만 변경할 수 있습니다.", 409)
        item = _item(repo, source, target, name, records[name])
        if not item["managed"] or body.get("id") != item["id"] or body.get("revision") != item["revision"]:
            raise VectorDbError(_CHANGED, 409)
        if method == "PATCH":
            new = _name(body.get("new_name"))
            if new in names or new in records:
                raise VectorDbError("이미 같은 이름의 컬렉션이 있습니다.", 409)
            source._send("collections/rename", source._body(db, name, newCollectionName=new, newDbName=db))
            if _id(source.describe(db, new)) != item["id"]:
                raise VectorDbError("변경된 이름을 확인하지 못했습니다. 목록을 새로고침하세요.", 502)
        elif method == "DELETE":
            if body.get("confirm") != name:
                raise VectorDbError("삭제할 컬렉션 이름을 정확히 입력하세요.")
            if item["rows"] is None:
                raise VectorDbError("행 수를 확인한 뒤 삭제할 수 있습니다.", 409)
            source._send("collections/drop", source._body(db, name))
            new = None
        else:
            raise VectorDbError("지원하지 않는 요청입니다.")
        _apply(repo, target, item, new)
        return {"name": new, "documents": item["documents"]}
