"""원천 장부 API: 원천 폴더를 지난 장부와 비교하고, 확인한 뒤 반영한다."""
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.document_set import json_lines, records
from app.service import Conflict
from app.source_service import Busy, SourceError

router = APIRouter(prefix="/api/live/sources", tags=["source ledger"])


class SourceCreate(BaseModel):
    name: str = Field(..., max_length=200)
    root: int = Field(0, ge=0)
    folder: str = Field("", max_length=2000)


class SourceUpdate(BaseModel):
    name: str | None = Field(None, max_length=200)
    root: int | None = Field(None, ge=0)
    folder: str | None = Field(None, max_length=2000)


class FolderRun(BaseModel):
    path: str = Field(..., max_length=4000)


class ApplyRequest(BaseModel):
    record_missing: bool
    parse: bool = False
    via: str = Field("screen", pattern="^(screen|agent)$")


def _service(request: Request):
    return request.app.state.sources


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except SourceError as exc:
        raise HTTPException(400, str(exc))
    except (Busy, Conflict) as exc:
        raise HTTPException(409, str(exc))
    except KeyError:
        raise HTTPException(404, "원천이나 비교를 찾을 수 없습니다.")


@router.get("")
def list_sources(request: Request):
    service = _service(request)
    return {"sources": service.store.sources(), "job": dict(service.job) if service.job else None}


@router.post("", status_code=201)
def create_source(body: SourceCreate, request: Request):
    return _call(_service(request).create, body.name, body.root, body.folder)


@router.post("/runs")
def run_folder(body: FolderRun, request: Request):
    """작업 도구용: 폴더의 원천을 찾거나 만들어 비교하고 바로 반영한다."""
    return _call(_service(request).run_folder, body.path)


@router.get("/{source_id}")
def get_source(source_id: str, request: Request):
    service = _service(request)
    source = _call(service.get, source_id)
    return {**source, "scans": service.store.scans(source_id)}


@router.patch("/{source_id}")
def update_source(source_id: str, body: SourceUpdate, request: Request):
    if body.root is None and body.folder is not None:
        raise HTTPException(400, "폴더를 바꿀 때는 허용 폴더(root)도 함께 보내세요.")
    return _call(_service(request).update, source_id, name=body.name, root_index=body.root, folder=body.folder)


@router.delete("/{source_id}", status_code=204)
def delete_source(source_id: str, request: Request):
    _call(_service(request).remove, source_id)
    return Response(status_code=204)


@router.get("/{source_id}/items")
def ledger_items(source_id: str, request: Request, state: str = Query("present", pattern="^(present|deleted|all)$"),
                 q: str = Query("", max_length=200), offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
    service = _service(request)
    _call(service.get, source_id)
    return service.store.items(source_id, state=state, query=q, offset=offset, limit=limit)


@router.get("/{source_id}/document-set.jsonl")
def export_document_set(source_id: str, request: Request, include_deleted: bool = False):
    service = _service(request)
    source, rows = _call(service.store.document_set, source_id, include_deleted)
    if not source["last_scan_id"]:
        raise HTTPException(409, "비교를 장부에 반영한 뒤 내려받을 수 있습니다.")
    filename = f"document-set-{source['id']}-{source['last_scan_id']}.jsonl"
    data = records(source, rows, service.documents.settings.results)
    return StreamingResponse(json_lines(data), media_type="application/x-ndjson",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.post("/{source_id}/scans", status_code=202)
def start_scan(source_id: str, request: Request):
    return _call(_service(request).scan, source_id)


@router.get("/{source_id}/scans/{scan_id}")
def get_scan(source_id: str, scan_id: str, request: Request):
    return _call(_service(request).scan_of, source_id, scan_id)


@router.get("/{source_id}/scans/{scan_id}/items")
def scan_items(source_id: str, scan_id: str, request: Request,
               verdict: str = Query("", pattern="^(|added|modified|moved|unchanged|missing|unreadable|duplicates|present)$"),
               need: str = Query("", pattern="^(|new|unparsed|parsed|failed|processing|left_out)$"),
               q: str = Query("", max_length=200), offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
    service = _service(request)
    _call(service.scan_of, source_id, scan_id)
    return service.store.scan_items(scan_id, verdict=verdict, need=need, query=q, offset=offset, limit=limit)


@router.post("/{source_id}/scans/{scan_id}/apply", status_code=202)
def apply_scan(source_id: str, scan_id: str, body: ApplyRequest, request: Request):
    return _call(_service(request).apply, source_id, scan_id, record_missing=body.record_missing, parse=body.parse, via=body.via)


@router.post("/{source_id}/scans/{scan_id}/discard")
def discard_scan(source_id: str, scan_id: str, request: Request):
    return _call(_service(request).discard, source_id, scan_id)
