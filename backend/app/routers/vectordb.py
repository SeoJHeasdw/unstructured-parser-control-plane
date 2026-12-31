"""Milvus 연결 설정·컬렉션 관리와 벡터 DB 탐색 API."""
from typing import Callable

from fastapi import APIRouter, Body, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app import chunk_vectors, embedding, milvus_collections, milvus_settings, vectordb as vdb


router = APIRouter(prefix="/api/vectordb", tags=["vector database browser"])


def _run(fn: Callable, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except vdb.VectorDbError as exc:
        raise HTTPException(exc.status, exc.message) from None


class Target(BaseModel):
    db: str = Field(min_length=1, max_length=255)
    collection: str = Field(min_length=1, max_length=255)


class BrowseBody(Target):
    filter: str = Field("", max_length=4000)
    partition: str | None = Field(None, max_length=255)
    output_fields: list[str] | None = Field(None, max_length=200)
    text_field: str | None = Field(None, max_length=255)
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0, le=vdb.MAX_WINDOW)
    include_vector: bool = True


class ChunkBody(Target):
    pk: str = Field(min_length=1, max_length=512)
    text_field: str | None = Field(None, max_length=255)


class SimilarBody(ChunkBody):
    doc_field: str | None = Field(None, max_length=255)
    limit: int = Field(10, ge=1, le=50)


class DocumentsBody(Target):
    doc_field: str = Field(min_length=1, max_length=255)


class DocumentBody(DocumentsBody):
    value: str = Field(max_length=4000)
    order_field: str | None = Field(None, max_length=255)
    text_field: str | None = Field(None, max_length=255)


def _config(request: Request):
    return vdb.MilvusConfig.from_env(request.app.state.connection_store.environ())


@router.get("/sources")
def sources(request: Request):
    return vdb.sources_info(_config(request))


@router.get("/milvus/settings")
def settings(request: Request):
    return milvus_settings.settings(request.app.state.connection_store)


@router.put("/milvus/settings")
def save_settings(request: Request, body: dict = Body(...)):
    return _run(milvus_settings.settings, request.app.state.connection_store, body)


@router.post("/milvus/check")
def check(request: Request, body: dict | None = Body(None)):
    config = _config(request) if body is None else _run(milvus_settings.settings, request.app.state.connection_store, body, probe=True)
    return vdb.check_connection(config)


@router.get("/milvus/collections")
def collections(request: Request):
    config = _config(request)
    data = _run(milvus_collections.listing, request.app.state.documents.repo, config, chunk_vectors.target(config)["target"])
    gateway = embedding.find_connection("embed", request.app.state.connection_store.environ())
    data["checked"] = []
    if gateway and gateway.configured:
        for model in gateway.models:
            check = request.app.state.connection_checks.last("embed", gateway.for_model(model))
            if check and check.get("ok") and check.get("dims"):
                data["checked"].append({"model": model, "dims": check["dims"]})
    return data


@router.post("/milvus/collections")
@router.patch("/milvus/collections")
@router.delete("/milvus/collections")
def change_collection(request: Request, body: dict = Body(...)):
    config = _config(request)
    return _run(milvus_collections.change, request.app.state.documents.repo, config, chunk_vectors.target(config)["target"],
                request.method, body, chunk_vectors.collection_schema)


@router.get("/{source}/tree")
def tree(request: Request, source: str):
    return _run(lambda: vdb.tree(vdb.get_source(source, _config(request))))


@router.get("/{source}/collection")
def collection(request: Request, source: str, db: str = Query(min_length=1, max_length=255), name: str = Query(min_length=1, max_length=255)):
    return _run(lambda: vdb.collection_detail(vdb.get_source(source, _config(request)), db, name))


@router.post("/{source}/browse")
def browse(request: Request, source: str, body: BrowseBody):
    return _run(lambda: vdb.browse(vdb.get_source(source, _config(request)), body.db, body.collection, filter=body.filter, partition=body.partition or None,
                                   output_fields=body.output_fields, text_field=body.text_field, limit=body.limit, offset=body.offset, include_vector=body.include_vector))


@router.post("/{source}/chunk")
def chunk(request: Request, source: str, body: ChunkBody):
    return _run(lambda: vdb.chunk_detail(vdb.get_source(source, _config(request)), body.db, body.collection, body.pk, text_field=body.text_field))


@router.post("/{source}/similar")
def similar(request: Request, source: str, body: SimilarBody):
    return _run(lambda: vdb.similar(vdb.get_source(source, _config(request)), body.db, body.collection, body.pk, text_field=body.text_field, doc_field=body.doc_field, limit=body.limit))


@router.post("/{source}/documents")
def documents(request: Request, source: str, body: DocumentsBody):
    return _run(lambda: vdb.document_values(vdb.get_source(source, _config(request)), body.db, body.collection, body.doc_field))


@router.post("/{source}/document")
def document(request: Request, source: str, body: DocumentBody):
    return _run(lambda: vdb.read_document(vdb.get_source(source, _config(request)), body.db, body.collection, body.doc_field, body.value, order_field=body.order_field, text_field=body.text_field))
