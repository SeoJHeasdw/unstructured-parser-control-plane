"""File metadata, explicit parsing, and local result routes."""
from importlib.util import find_spec
import shutil
from typing import Literal

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask
from app import edge_cases, parser_flow
from app.adapters.ocr import layout_ready
from app.chunking import ChunkingError
from app.docling_models import missing_files
from app.ocr_model import choose_method, load_models
from app.models import DocumentHistory, DocumentList, DocumentPage, LiveDocument, ParseResult, ParseRunList, ProcessOptions, StoredParseRun
from app.service import Conflict, InvalidName, MissingDocument, MissingRun, QueueUnavailable
from app.source_find import search as search_source

router = APIRouter(prefix="/api/live/documents", tags=["local documents"])
summary_router = APIRouter(prefix="/api/live", tags=["local documents"])


def _policies(request: Request) -> list[dict]:
    """파싱 설정 항목마다 왜 갈리는지 적은 엣지 케이스(id·제목)를 붙인다."""
    paired: dict[str, list[dict]] = {}
    for case in edge_cases.CASES:
        if case.policy:
            paired.setdefault(case.policy, []).append({"id": case.id, "title": case.title})
    return [{**item, "edge_cases": paired.get(item["key"], [])} for item in request.app.state.documents.policies.listing()]


@summary_router.get("/parse-settings")
def parse_settings(request: Request):
    """파싱 설정 항목(고를 값·추천 기본값·이유)과 지금 쓰는 값. 새 파싱에 쓰이고, 문서별 다시 파싱 옵션이 먼저다."""
    return {"policies": _policies(request)}


@summary_router.get("/edge-cases")
def edge_case_catalog(request: Request):
    """엣지 케이스 목록(app/edge_cases.py)과 파싱 설정 항목의 지금 값. 서버 상태를 바꾸지 않는다."""
    current = {item["key"]: item["value"] for item in request.app.state.documents.policies.listing()}
    listing = edge_cases.listing()
    for case in listing["cases"]:
        if case["policy"]:
            case["policy"]["value"] = current.get(case["policy"]["key"])
    return listing


@summary_router.get("/parser-flow")
def parser_flow_listing(request: Request):
    """형식마다 원본이 결과가 되고 확인되기까지의 단계(app/parser_flow.py)와 이 PC의 지금 상태. 모델은 설정만 보고 호출하지 않는다."""
    state = request.app.state
    ocr, reader = load_models(state.connection_store.environ())
    listing = parser_flow.listing({item["key"]: item["value"] for item in state.documents.policies.listing()})
    return {**listing, "model": {"configured": ocr.configured, "kind": ocr.public().get("model_kind"), "reader": reader is not ocr},
            "pdf_layout_model": state.documents.parsers.parser_name("PDF") == "docling"}


@summary_router.put("/parse-settings")
def save_parse_settings(request: Request, body: dict = Body(...)):
    """values: {항목: 값}. 값이 null이면 저장값을 지워 .env·추천 기본값으로 돌린다. 이미 만든 결과는 다시 파싱해야 바뀐다."""
    values = body.get("values") if isinstance(body, dict) else None
    if not isinstance(values, dict) or not values:
        raise HTTPException(422, "values에 바꿀 항목을 넣어 주세요.")
    try:
        request.app.state.documents.policies.update(values)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {"policies": _policies(request)}


@summary_router.get("/chunk-settings")
def chunk_settings(request: Request):
    """문서마다 저장하는 청크의 전략(지금 값·출처·기본값)과 백그라운드 청킹 진행."""
    service = request.app.state.documents
    return {**service.chunk_settings.listing(), "indexing": dict(service.chunk_state)}


@summary_router.put("/chunk-settings")
def save_chunk_settings(request: Request, body: dict = Body(...)):
    """strategy: {kind, params}. null이면 기본 전략으로 돌린다. 바꾸면 모든 문서를 새 전략으로 다시 나눈다(외부 호출 없음)."""
    if not isinstance(body, dict) or "strategy" not in body:
        raise HTTPException(422, "strategy를 넣어 주세요(기본으로 돌리려면 null).")
    service = request.app.state.documents
    try:
        listing = service.update_chunk_strategy(body["strategy"])
    except ChunkingError as exc:
        raise HTTPException(422, str(exc))
    return {**listing, "indexing": dict(service.chunk_state)}


@summary_router.get("/parsers")
def parser_catalog(request: Request):
    settings = request.app.state.settings
    vision, ocr = load_models(request.app.state.connection_store.environ())
    missing = missing_files(settings.docling_artifacts)
    return {
        "routes": request.app.state.documents.parsers.routes(),
        "docling_installed": find_spec("docling") is not None,
        "pdf_model_directory": bool(settings.docling_artifacts and settings.docling_artifacts.is_dir()),
        "pdf_models_ready": not missing,
        "pdf_missing_files": missing,
        "ocr_enabled": settings.ocr_enabled,
        # 설정 여부만 본다(호출하지 않음)
        "ocr_models_found": ocr.configured,
        "ocr_model": {key: value for key, value in ocr.public().items() if key in ("label", "model_id", "model_kind", "configured")}
        | {"mode": choose_method(ocr, layout_ready(settings)).mode},
        "vision_model": None if vision is ocr else {key: value for key, value in vision.public().items() if key in ("label", "model_id", "model_kind", "configured")},
    }


@summary_router.get("/qc-summary")
def qc_summary(request: Request):
    """처리 깔때기(반입 전체 → 파싱 완료 → 자동 대조 → 검수 필요·판정 불가·통과 후보)와 파싱하지 못한 사유별 수."""
    return request.app.state.documents.qc_summary()


@summary_router.get("/qc-patterns")
def qc_patterns(request: Request, seed: int = Query(0, ge=0, le=2**32 - 1)):
    return request.app.state.documents.qc_patterns(seed)


@summary_router.get("/qc-sample")
def qc_sample(request: Request, mode: Literal["priority", "random"] = "priority",
              limit: int = Query(20, ge=1, le=100), seed: int = Query(0, ge=0, le=2**32 - 1)):
    return request.app.state.documents.qc_sample(mode, limit, seed)


@summary_router.post("/batch-outcomes")
def batch_outcomes(request: Request, body: dict = Body(...)):
    """ids: 문서 ID 목록. 문서마다 상태·실패 코드·경고 코드만 준다(작업 도구의 큰 묶음 요약)."""
    ids = body.get("ids") if isinstance(body, dict) else None
    if not isinstance(ids, list) or not all(isinstance(value, str) for value in ids):
        raise HTTPException(422, "ids에 문서 ID 목록을 넣어 주세요.")
    return {"documents": request.app.state.documents.repo.outcomes(ids)}


@summary_router.get("/changes")
def document_changes(request: Request):
    """문서 목록 변경 표식. 작업 에이전트·허용 폴더 가져오기·다른 창이 올린 문서를 문서함이 알아채도록 가볍게 묻는다."""
    return {"documents": request.app.state.documents.repo.stamp()}


_STATUSES = ("all", "attention", "uploaded", "processing", "completed", "failed", "unsupported", "no_text")


@router.get("", response_model=DocumentPage | DocumentList)
def list_documents(request: Request, q: str | None = Query(None, max_length=200), status: str | None = Query(None, max_length=20),
                   format: str | None = Query(None, max_length=400), sort: str | None = Query(None, pattern="^(recent|updated|name)$"),
                   cursor: str | None = Query(None, max_length=4096), limit: int | None = Query(None, ge=1, le=500),
                   ids: str | None = Query(None, max_length=33 * 200),
                   qc: str | None = Query(None, pattern="^(needs_review|undetermined|no_findings|pass_candidate)$")):
    """문서 목록. 조건이 없으면 전체 목록, 조건이 있으면 한 쪽과 전체 수·확장자/상태별 수."""
    service = request.app.state.documents
    if ids is not None:
        return {"documents": service.documents_by_id([value for value in ids.split(",") if value][:200])}
    if all(value is None for value in (q, status, format, sort, cursor, limit, qc)):
        return {"documents": service.repo.list_all()}
    if status not in (None, *_STATUSES):
        raise HTTPException(400, "status 값을 확인해 주세요.")
    formats = None if not format else ["" if value.strip() == "-" else value.strip().lstrip(".").upper() for value in format.split(",") if value.strip()]
    return service.documents_page(query=q or "", status=status or "all", formats=formats, sort=sort or "recent",
                                  cursor=cursor, limit=limit or 50, qc_state=qc)

@router.post("", response_model=LiveDocument, status_code=201)
async def upload_document(request: Request, filename: str = Query(..., min_length=1)):
    """본문은 파일 바이트 그대로다(application/octet-stream). 고객사 보안 프로그램이 multipart 전송을 막는다."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
        raise HTTPException(415, "파일 내용을 그대로(application/octet-stream) 보내 주세요.")
    try:
        return await request.app.state.documents.store(filename, request.stream())
    except InvalidName as exc:
        raise HTTPException(400, str(exc))

@router.get("/{doc_id}", response_model=LiveDocument)
def get_document(doc_id: str, request: Request):
    try:
        return request.app.state.documents.get(doc_id)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")

@router.post("/{doc_id}/process", response_model=LiveDocument, status_code=202)
def process_document(doc_id: str, request: Request, options: ProcessOptions | None = Body(None)):
    """파싱 접수. 본문(선택)으로 텍스트·CSV의 원천 계약(구분자·인코딩), 통합문서의 숨긴 행·열 정책,
    그림 설명(모델 생성) 여부를 지정할 수 있다."""
    try:
        document = request.app.state.documents.enqueue(doc_id, options.model_dump(exclude_none=True) if options else None)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    except QueueUnavailable as exc:
        raise HTTPException(503, str(exc))
    return document

@router.get("/{doc_id}/result", response_model=ParseResult)
def get_result(doc_id: str, request: Request):
    try:
        return request.app.state.documents.result(doc_id)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))

@router.get("/{doc_id}/contained")
def get_contained(doc_id: str, request: Request):
    """메일의 첨부·ZIP 속 파일과 그것을 등록한 문서(files), 이 문서가 든 메일·ZIP(inside). 파싱하지 않는다."""
    try:
        return request.app.state.documents.contained(doc_id)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")

@router.get("/{doc_id}/chunks")
def get_chunks(doc_id: str, request: Request):
    """저장 청크와 상태: none(성공한 파싱 없음) · pending(나누는 중) · failed(나누지 못함, error) · ready."""
    try:
        return request.app.state.documents.chunk_view(doc_id)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")

@router.post("/{doc_id}/chunks")
def rechunk(doc_id: str, request: Request):
    """최신 성공 실행을 지금 전략으로 다시 나눈다(파싱은 다시 하지 않는다)."""
    try:
        return request.app.state.documents.chunk_now(doc_id)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))

@router.get("/{doc_id}/runs", response_model=ParseRunList)
def get_parse_runs(doc_id: str, request: Request):
    try:
        return {"runs": request.app.state.documents.parse_runs(doc_id)}
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")

@router.get("/{doc_id}/runs/{run_id}", response_model=StoredParseRun)
def get_parse_run(doc_id: str, run_id: str, request: Request):
    try:
        return request.app.state.documents.parse_run(doc_id, run_id)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except MissingRun:
        raise HTTPException(404, "파싱 실행 결과를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))

@router.get("/{doc_id}/source")
def get_original(doc_id: str, request: Request, view: str | None = Query(None, pattern="^display$")):
    """원본 파일. view=display면 Word 원본의 기호 글꼴 글자를 유니코드로 바꾼 원문 보기용 사본(내려받기는 늘 원본)."""
    cleanup = None
    try:
        if view == "display":
            doc, path, cleanup = request.app.state.documents.display_original(doc_id)
        else:
            doc, path = request.app.state.documents.original(doc_id)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    pdf = doc["format"] == "PDF"
    return FileResponse(path, media_type="application/pdf" if pdf else "application/octet-stream",
                        filename=doc["name"], content_disposition_type="inline" if pdf else "attachment",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "Cross-Origin-Resource-Policy": "same-origin",
                                 "Content-Security-Policy": "frame-ancestors 'self'"},
                        background=BackgroundTask(shutil.rmtree, cleanup, ignore_errors=True) if cleanup else None)

@router.get("/{doc_id}/source-preview")
def get_source_preview(doc_id: str, request: Request, sheet: str | None = Query(None, max_length=31), cell: str = Query("A1", max_length=10)):
    try:
        return request.app.state.documents.source_preview(doc_id, sheet, cell)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))

@router.get("/{doc_id}/source-media")
def get_source_media(doc_id: str, request: Request, part: str = Query(..., min_length=4, max_length=300)):
    """통합문서 안 그림 한 장(source-preview의 drawings·pictures가 준 경로). TIFF는 PNG로 바꿔 준다."""
    try:
        data, kind = request.app.state.documents.source_media(doc_id, part)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    return Response(content=data, media_type=kind, headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff",
                                                            "Cross-Origin-Resource-Policy": "same-origin"})

@router.get("/{doc_id}/source-image")
def get_source_image(doc_id: str, request: Request, frame: int = Query(1, ge=1, le=10_000)):
    """그림 원본의 한 프레임을 PNG로(TIFF처럼 브라우저가 못 그리는 형식, 여러 쪽 그림). 헤더 X-Frame-Count에 전체 프레임 수."""
    try:
        data, total = request.app.state.documents.source_image(doc_id, frame)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    return Response(content=data, media_type="image/png", headers={"X-Frame-Count": str(total), "Cache-Control": "no-store"})

@router.get("/{doc_id}/source-page")
def get_source_page(doc_id: str, request: Request, page: int = Query(1, ge=1, le=100_000)):
    """PDF 원본 한 쪽을 PNG로(찾은 글자를 그 위에 칠하는 보기). 헤더 X-Page-Count에 전체 쪽 수."""
    try:
        data, total = request.app.state.documents.source_page(doc_id, page)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    return Response(content=data, media_type="image/png", headers={"X-Page-Count": str(total), "Cache-Control": "no-store"})


@router.get("/{doc_id}/source-page-locate")
def locate_on_source_page(doc_id: str, request: Request, page: int = Query(1, ge=1, le=100_000), text: str = Query("", max_length=2000),
                          near: list[str] = Query([], max_length=8), nth: int = Query(0, ge=0, le=1000), box: str = Query("", max_length=80)):
    """결과의 칸·줄(text, 같은 행의 다른 칸 near)이나 자동 대조의 상자(box)가 PDF 원본 한 쪽의 어디인지. 모양은 source-page-find와 같고 hits는 0~1곳."""
    try:
        return request.app.state.documents.source_page_locate(doc_id, page, text, near, nth, box)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))


@router.get("/{doc_id}/source-page-find")
def find_on_source_page(doc_id: str, request: Request, page: int = Query(1, ge=1, le=100_000),
                        find: str = Query(..., max_length=200), ignore_spaces: bool = Query(False)):
    """PDF 원본 한 쪽에서 찾은 자리의 상자: hits는 찾은 자리마다 [왼쪽, 위, 오른쪽, 아래](source-page 그림에 대한 0~1 비율)의 목록."""
    try:
        return request.app.state.documents.source_page_find(doc_id, page, find, ignore_spaces)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))

@router.get("/{doc_id}/history", response_model=DocumentHistory)
def get_history(doc_id: str, request: Request):
    try:
        request.app.state.documents.get(doc_id)
        return {"id": doc_id, "history": request.app.state.documents.repo.history(doc_id)}
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")


@router.post("/{doc_id}/structure")
def inspect_structure(doc_id: str, request: Request):
    try:
        return request.app.state.documents.inspect(doc_id)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))


@router.get("/{doc_id}/structure")
def get_structure(doc_id: str, request: Request):
    try:
        return request.app.state.documents.structure(doc_id)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))


@router.get("/{doc_id}/source-text")
def get_source_text(doc_id: str, request: Request, unit: str | None = Query(None, max_length=300),
                    find: str | None = Query(None, max_length=200), limit: int = Query(50, ge=1, le=500),
                    ignore_spaces: bool = Query(False), run: str | None = Query(None, max_length=32)):
    """파서와 별개로 읽은 원본 글자. 기본은 단위 목록(쪽·슬라이드·시트·본문)이고, unit=키면 그 단위의 줄, find=글자면 찾은 줄.
    run=실행 ID면 그 실행을 만든 파싱 설정으로 읽는다(없으면 문서 기본 보기). 응답마다 읽은 조건(basis)이 있다."""
    try:
        doc, source, basis = request.app.state.documents.source_text_for(doc_id, run)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except MissingRun:
        raise HTTPException(404, "파싱 실행 결과를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))
    if find:
        found = search_source(source, find, limit, ignore_spaces)
        no_text = [unit.label for unit in source.units if unit.kind in ("scan", "garbled")]
        return {"id": doc_id, "format": source.format, "method": source.method, "find": find, "ignore_spaces": ignore_spaces,
                **found, "truncated": source.truncated, "no_text_units": len(no_text), "no_text_labels": no_text[:10], "basis": basis}
    if unit:
        found = source.unit(unit)
        if found is None:
            raise HTTPException(404, "원본 단위를 찾을 수 없습니다.")
        return {"id": doc_id, "format": source.format, "method": source.method, "unit": source.unit_dict(found), "basis": basis}
    return {"id": doc_id, **source.index(), "basis": basis}


@router.get("/{doc_id}/verify")
def verify_document(doc_id: str, request: Request, run: str | None = Query(None, max_length=32),
                    severity: str | None = Query(None, max_length=40), unit: str | None = Query(None, max_length=300),
                    kind: str | None = Query(None, max_length=200), order: str = Query("priority", pattern="^(priority|document)$"),
                    offset: int = Query(0, ge=0, le=1_000_000), limit: int = Query(400, ge=1, le=1000),
                    unreviewed: bool = Query(False)):
    """파싱 결과를 원본 글자와 자동 대조한 원장(판정이 아니라 사람이 볼 곳의 후보). 의심점(S번호)은 한 쪽씩 준다."""
    severities = [value for value in (severity or "").split(",") if value]
    if any(value not in ("high", "medium", "low") for value in severities):
        raise HTTPException(400, "severity는 high, medium, low를 쉼표로 이어 씁니다.")
    kinds = [value for value in (kind or "").split(",") if value]
    try:
        return request.app.state.documents.verify(doc_id, run, severity=severities or None, unit=unit or None, kind=kinds or None,
                                                  order=order, offset=offset, limit=limit, unreviewed=unreviewed)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except MissingRun:
        raise HTTPException(404, "파싱 실행 결과를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(409, str(exc))


@router.post("/{doc_id}/verify/spots/{ref}/reading", status_code=201)
def reread_spot(doc_id: str, ref: str, request: Request, run: str | None = Query(None, max_length=32)):
    """의심점의 자리를 OCR 모델로 다시 읽는다(사람이 누를 때만). 답과, 원본 글자·결과의 값 가운데 답에 없는 것을 기록한다."""
    try:
        return request.app.state.documents.reread(doc_id, run, ref)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except MissingRun:
        raise HTTPException(404, "파싱 실행 결과를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(404 if "지점이 없습니다" in str(exc) else 409, str(exc))


@router.get("/{doc_id}/verify/spots/{ref}")
def verify_spot(doc_id: str, ref: str, request: Request, run: str | None = Query(None, max_length=32)):
    """의심점 하나(S번호 또는 finding ID). 상세 목록 한 쪽에 들지 않은 지점도 바로 연다."""
    try:
        return request.app.state.documents.finding(doc_id, run, ref)
    except MissingDocument:
        raise HTTPException(404, "문서를 찾을 수 없습니다.")
    except MissingRun:
        raise HTTPException(404, "파싱 실행 결과를 찾을 수 없습니다.")
    except Conflict as exc:
        raise HTTPException(404 if "지점이 없습니다" in str(exc) else 409, str(exc))
