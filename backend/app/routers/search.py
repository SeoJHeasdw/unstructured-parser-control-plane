"""저장 청크 검색 시험 API(읽기 전용, 외부 호출 없음)."""
from fastapi import APIRouter, HTTPException, Query, Request

from app import search
from app.retrieval_jobs import QuestionError, QuestionStore

router = APIRouter(prefix="/api/search", tags=["search"])


@router.get("")
def search_chunks(request: Request, q: str = Query("", max_length=1000), limit: int = Query(10, ge=1, le=search.MAX_RESULTS)):
    """키워드 검색. 같은 글의 청크는 한 결과로 접고(same), 결과마다 검수 지점을 붙인다."""
    if not q.strip():
        raise HTTPException(400, "찾을 말을 넣어 주세요.")
    return request.app.state.documents.search(q.strip(), limit)


@router.get("/status")
def search_status(request: Request):
    """색인한 문서·청크 수, 나누는 중·실패, 쓰는 검색 방식(fts5·scan)."""
    return request.app.state.documents.search_status()


@router.post("/evaluate")
def evaluate(request: Request):
    """임베딩 평가와 같은 평가 질문(runtime/retrieval/questions.json)으로 키워드 검색의 상위 적중률을 잰다."""
    service = request.app.state.documents
    try:
        questions = QuestionStore(request.app.state.settings.runtime_dir / "retrieval").load()["questions"]
    except QuestionError as exc:
        raise HTTPException(409, str(exc)) from None
    known = {doc["id"] for doc in service.repo.list_all()}
    return {"total": len(questions), **search.evaluate(service.repo, questions, known)}
