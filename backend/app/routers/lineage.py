"""문서 계보 API(읽기 전용): 실제 파일로 판·포함·참조 관계를 계산한다."""
from fastapi import APIRouter, Request

from app.lineage import build_lineage
from app.repository import now
from app.service import Conflict, MissingDocument

router = APIRouter(prefix="/api/lineage", tags=["document lineage"])


def live_documents(service) -> list[dict]:
    documents = []
    for doc in service.repo.list_all():
        root, state, inspected_at = None, "none", None
        try:
            stored = service.structure(doc["id"])
            if isinstance(stored, dict) and isinstance(stored.get("root"), dict):
                root, state, inspected_at = stored["root"], "ok", stored.get("inspected_at")
            else:
                state = "error"
        except Conflict as exc:
            state = "error" if "읽을 수" in str(exc) else "none"
        except MissingDocument:
            continue
        documents.append({"id": doc["id"], "name": doc["name"], "uploaded_at": doc["created_at"], "size": doc["size_bytes"], "status": doc["status"],
                          "structure": root, "structure_state": state, "inspected_at": inspected_at})
    return documents


@router.get("")
def get_lineage(request: Request):
    return build_lineage(live_documents(request.app.state.documents), source="live", as_of=now())
