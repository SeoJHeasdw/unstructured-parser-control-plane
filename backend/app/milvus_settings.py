"""호스트에 저장하는 Milvus 연결과 저장 전 확인."""
from dataclasses import replace
import math
from urllib.parse import urlsplit
from uuid import uuid4

from app.connection_store import ConnectionStore, StoreError, clean_url, _text
from app.vectordb import MilvusConfig, VectorDbError


def _draft(current: MilvusConfig, body: dict) -> MilvusConfig:
    try:
        uri = clean_url(body.get("uri"))
        parts = urlsplit(uri)
        if not uri or parts.port == 0 or any(c.isspace() or c in "?#\\@" for c in uri):
            raise ValueError
    except ValueError:
        raise VectorDbError("Milvus 서버 주소를 확인하세요. 계정과 쿼리를 뺀 http:// 또는 https:// 주소가 필요합니다.") from None
    try:
        db = _text(body.get("db"), "데이터베이스", 255) or "default"
        token = _text(body.get("token"), "토큰", 4096)
    except StoreError as exc:
        raise VectorDbError(str(exc)) from None
    try:
        timeout = float(body.get("timeout", current.timeout))
        if not math.isfinite(timeout) or not 3 <= timeout <= 3600:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        raise VectorDbError("응답 대기 시간은 3~3,600초로 입력하세요.") from None
    if body.get("clear_token") is True:
        token = ""
    elif not token and current.token:
        if uri != current.uri:
            raise VectorDbError("서버 주소가 바뀌었습니다. 토큰을 새로 입력하거나 토큰 없이 연결을 선택하세요.")
        token = current.token
    if not token.isascii():
        raise VectorDbError("토큰은 영문·숫자·기호로 입력하세요.")
    return replace(current, uri=uri, db=db, token=token, timeout=timeout)


def settings(store: ConnectionStore, body: dict | None = None, *, probe=False):
    with store.lock:
        entry = store.saved("milvus") or {}
        current = MilvusConfig.from_env(store.environ())
        if body is not None:
            if body.get("revision") != entry.get("revision", "env"):
                raise VectorDbError("다른 화면에서 연결을 바꿨습니다. 다시 불러온 뒤 확인하세요.", 409)
            if probe:
                return _draft(current, body)
            entry = {"revision": uuid4().hex, "use_env": body.get("use_env") is True}
            if entry["use_env"]:
                current = MilvusConfig.from_env()
                entry.update(uri=None, db=None, token=None, timeout=None)
            else:
                current = _draft(current, body)
                entry.update(uri=current.uri, db=current.db, token=current.token, timeout=str(current.timeout))
            store.save("milvus", entry)
        return {**current.public(), "origin": "env" if entry.get("use_env", True) else "saved",
                "revision": entry.get("revision", "env")}
