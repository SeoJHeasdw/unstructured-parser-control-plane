"""모델 연결: 상태 보기, 화면에서 저장·되돌리기, 사용자가 누른 경우에만 실행하는 연결 확인."""
from fastapi import APIRouter, Body, HTTPException, Request

from app.adapters.ocr import layout_ready
from app.connection_checks import CheckStore
from app.connection_store import CHAT_KEYS, ConnectionStore, StoreError, clean_models, clean_ocr_patch, clean_patch, clean_probe_patch, clean_url
from app.embedding import check_embedding, find_connection
from app.llm import ModelConnection, check_chat, list_models
from app.model_probes import ROLES, ProbeConnection, check_probe, load_probe
from app.ocr_model import DEFAULTS as OCR_DEFAULTS, GENERAL_DEFAULTS, MAIN_LABEL, READER_LABEL, OcrConnection, check_ocr, choose_method, load_ocr, load_reader, prompt_defaults

router = APIRouter(prefix="/api/models", tags=["model connections"])
OCR_SLOTS = {"ocr": load_ocr, "doc_ocr": load_reader}


def _store(request: Request) -> ConnectionStore:
    return request.app.state.connection_store


def _checks(request: Request) -> CheckStore:
    return request.app.state.connection_checks


def _checked(request: Request, slot: str, conn) -> dict:
    found = _checks(request).last(slot, conn)
    return {"check": found} if found else {}


def _chat(request: Request) -> list[ModelConnection]:
    return _store(request).chat_connections(request.app.state.settings.models)


def _find(request: Request, key: str) -> ModelConnection:
    candidates = [load_probe(key, _store(request).environ())] if key in ROLES else _chat(request)
    for conn in candidates:
        if conn.key == key:
            if not conn.configured:
                raise HTTPException(409, "주소와 모델 ID가 설정되지 않았습니다.")
            return conn
    raise HTTPException(404, "연결을 찾을 수 없습니다.")


def _embed(request: Request, model: str | None = None) -> ModelConnection:
    conn = find_connection("embed", _store(request).environ())
    if not conn or not conn.configured:
        raise HTTPException(409, "임베딩 게이트웨이 주소가 설정되지 않았습니다.")
    chosen = (model or "").strip() or (conn.models[0] if conn.models else "")
    if not chosen:
        raise HTTPException(409, "확인할 임베딩 모델 ID가 없습니다.")
    return conn.for_model(chosen)


def _listing(request: Request) -> dict:
    store = _store(request)
    chat = [{**conn.public(), "saved": store.saved(conn.key) is not None, **_checked(request, conn.key, conn)} for conn in _chat(request)]
    environ = store.environ()
    embed = find_connection("embed", environ)
    embedding = {**embed.public(), "saved": store.saved("embed") is not None} if embed else None
    if embed:
        checks = {model: found for model in embed.models if (found := _checks(request).last("embed", embed.for_model(model)))}
        embedding.update({"checks": checks} if checks else {})
    def ocr_view(slot: str) -> dict:
        conn = OCR_SLOTS[slot](environ)
        method = choose_method(conn, layout_ready(request.app.state.settings))
        return {**conn.public(), "method": {"mode": method.mode, "reason": method.reason, "prompt_field": method.prompt_field},
                "saved": store.saved(slot) is not None, "defaults": OCR_DEFAULTS, **_checked(request, slot, conn)}
    probes = {key: {**(probe := load_probe(key, environ)).public(), "saved": store.saved(key) is not None, **_checked(request, key, probe)} for key in ROLES}
    return {"connections": chat, "embedding": embedding, "ocr": {**ocr_view("ocr"), "general_defaults": GENERAL_DEFAULTS}, "doc_ocr": ocr_view("doc_ocr"), **probes}


@router.get("")
def connections(request: Request):
    return _listing(request)


# ---------------------------------------------------------------- 저장 전 확인(입력 중인 값으로)

def _draft(request: Request, body: dict) -> tuple[str, ModelConnection]:
    if not isinstance(body, dict):
        raise HTTPException(400, "설정 형식이 올바르지 않습니다.")
    kind = body.get("kind")
    try:
        url = clean_url(body.get("base_url"))
        if isinstance(kind, str) and kind in ROLES:
            patch = clean_probe_patch(kind, body)
            stored = load_probe(kind, _store(request).environ())
            model = patch["model_id"]
        elif kind == "embed":
            models = clean_models(body.get("models"))
            model = str(body.get("model") or (models[0] if models else "")).strip()
            stored = find_connection("embed", _store(request).environ())
        elif kind == "chat" and body.get("key") in CHAT_KEYS:
            patch = clean_patch(body, embed=False)
            model = patch["model_id"]
            stored = next((c for c in _chat(request) if c.key == body["key"]), None)
        else:
            raise HTTPException(400, "확인할 연결 종류가 올바르지 않습니다.")
    except StoreError as exc:
        raise HTTPException(400, str(exc)) from None
    if not url:
        raise HTTPException(400, "Base URL을 입력하세요.")
    if body.get("clear_api_key") is True:
        key = ""
    elif isinstance(body.get("api_key"), str) and body["api_key"].strip():
        key = body["api_key"].strip()
    else:
        key = stored.api_key if stored else ""
    if kind in ROLES:
        return kind, ProbeConnection(kind, "확인", url, key, model, patch["protocol"])
    reasoning = patch.get("reasoning", stored.reasoning if stored else "auto") if kind == "chat" else "auto"
    return kind, ModelConnection(str(body.get("key") or "embed"), "확인", url, key, model, reasoning=reasoning)


def _ocr_patch(slot: str, body: dict) -> dict:
    return clean_ocr_patch(body if slot == "ocr" or not isinstance(body, dict) else {**body, "model_kind": "document"})


def _ocr_draft(request: Request, body: dict, slot: str) -> OcrConnection:
    try:
        patch = _ocr_patch(slot, body)
    except StoreError as exc:
        raise HTTPException(400, str(exc)) from None
    if not patch["base_url"] or not patch["model_id"]:
        raise HTTPException(400, "Base URL과 모델 ID를 입력하세요.")
    stored = OCR_SLOTS[slot](_store(request).environ())
    key = patch.get("api_key", stored.api_key)
    defaults = prompt_defaults(patch["kind"])
    return OcrConnection(patch["label"] or (MAIN_LABEL if slot == "ocr" else READER_LABEL), patch["base_url"], key, patch["model_id"], patch["mode"],
                         *(patch[name] or defaults[name] for name in ("text_prompt", "table_prompt", "page_prompt")), patch["kind"], key=slot)


@router.post("/draft/test")
def draft_test(request: Request, body: dict = Body(...)):
    if isinstance(body, dict) and body.get("kind") in ("ocr", "doc_ocr"):
        draft = _ocr_draft(request, body, body["kind"])
        return _checks(request).record(body["kind"], draft, check_ocr(draft, layout_ready(request.app.state.settings)))
    kind, conn = _draft(request, body)
    if not conn.model_id:
        raise HTTPException(400, "확인할 모델 ID를 입력하세요.")
    result = check_probe(conn) if isinstance(conn, ProbeConnection) else check_embedding(conn) if kind == "embed" else check_chat(conn)
    return _checks(request).record("embed" if kind == "embed" else conn.key, conn, result)


@router.post("/draft/models")
def draft_models(request: Request, body: dict = Body(...)):
    if isinstance(body, dict) and body.get("kind") in ("ocr", "doc_ocr"):
        try:
            url = clean_url(body.get("base_url"))
        except StoreError as exc:
            raise HTTPException(400, str(exc)) from None
        if not url:
            raise HTTPException(400, "Base URL을 입력하세요.")
        if body.get("clear_api_key") is True:
            key = ""
        elif isinstance(body.get("api_key"), str) and body["api_key"].strip():
            key = body["api_key"].strip()
        else:
            key = OCR_SLOTS[body["kind"]](_store(request).environ()).api_key
        return list_models(ModelConnection(body["kind"], "확인", url, key, ""))
    return list_models(_draft(request, body)[1])


# ---------------------------------------------------------------- 임베딩 연결

@router.put("/embedding")
def save_embedding(request: Request, body: dict = Body(...)):
    try:
        _store(request).save("embed", clean_patch(body, embed=True))
    except StoreError as exc:
        raise HTTPException(400, str(exc)) from None
    return _listing(request)


@router.delete("/embedding/saved")
def forget_embedding(request: Request):
    _store(request).forget("embed")
    return _listing(request)


@router.post("/embedding/test")
def test_embedding(request: Request, body: dict | None = Body(None)):
    conn = _embed(request, (body or {}).get("model"))
    return _checks(request).record("embed", conn, check_embedding(conn))


@router.post("/embedding/models")
def embedding_models(request: Request):
    return list_models(_embed(request))


# ---------------------------------------------------------------- OCR 모델 연결

def _save_ocr(request: Request, slot: str, body: dict) -> dict:
    try:
        _store(request).save(slot, _ocr_patch(slot, body))
    except StoreError as exc:
        raise HTTPException(400, str(exc)) from None
    return _listing(request)


def _test_ocr(request: Request, slot: str) -> dict:
    conn = OCR_SLOTS[slot](_store(request).environ())
    if not conn.configured:
        raise HTTPException(409, f"{conn.label} 주소와 모델 ID가 설정되지 않았습니다.")
    return _checks(request).record(slot, conn, check_ocr(conn, layout_ready(request.app.state.settings)))


@router.put("/ocr")
def save_ocr(request: Request, body: dict = Body(...)):
    return _save_ocr(request, "ocr", body)


@router.delete("/ocr/saved")
def forget_ocr(request: Request):
    _store(request).forget("ocr")
    return _listing(request)


@router.post("/ocr/test")
def test_ocr(request: Request):
    return _test_ocr(request, "ocr")


@router.put("/doc_ocr")
def save_doc_ocr(request: Request, body: dict = Body(...)):
    return _save_ocr(request, "doc_ocr", body)


@router.delete("/doc_ocr/saved")
def forget_doc_ocr(request: Request):
    _store(request).forget("doc_ocr")
    return _listing(request)


@router.post("/doc_ocr/test")
def test_doc_ocr(request: Request):
    return _test_ocr(request, "doc_ocr")


def _model_slot(key: str) -> str:
    if key not in CHAT_KEYS and key not in ROLES:
        raise HTTPException(404, "연결을 찾을 수 없습니다.")
    return key


@router.put("/{key}")
def save_model(key: str, request: Request, body: dict = Body(...)):
    try:
        slot = _model_slot(key)
        patch = clean_probe_patch(slot, body) if slot in ROLES else clean_patch(body, embed=False)
        _store(request).save(slot, patch)
    except StoreError as exc:
        raise HTTPException(400, str(exc)) from None
    return _listing(request)


@router.delete("/{key}/saved")
def forget_model(key: str, request: Request):
    _store(request).forget(_model_slot(key))
    return _listing(request)


@router.post("/{key}/test")
def run_test(key: str, request: Request):
    conn = _find(request, key)
    return _checks(request).record(key, conn, check_probe(conn) if isinstance(conn, ProbeConnection) else check_chat(conn))


@router.post("/{key}/models")
def available(key: str, request: Request):
    return list_models(_find(request, key))
