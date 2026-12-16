"""리랭커와 판단 모델의 연결 확인에 쓰는 합성 입력과 응답 검사."""
from dataclasses import dataclass
import json
import math
import time

from app import llm

ROLES = {
    "reranker": ("RERANK", "리랭커 모델", ("rerank", "ranking")),
    "decision": ("DECISION", "판단 모델", ("chat", "classify")),
}


@dataclass(frozen=True)
class ProbeConnection(llm.ModelConnection):
    protocol: str

    def public(self) -> dict:
        return {**super().public(), "protocol": self.protocol}


def load_probe(slot: str, env: dict) -> ProbeConnection:
    prefix, label, protocols = ROLES[slot]

    def field(key):
        return env.get(f"{prefix}_{key}", "").strip()

    return ProbeConnection(slot, field("LABEL") or label, field("BASE_URL").rstrip("/"),
                           field("API_KEY"), field("ID"), field("PROTOCOL") or protocols[0])


def _sample(protocol: str) -> dict:
    if protocol == "classify":
        return {"input": "주문한 제품이 도착했습니다."}
    question = "회의는 몇 시에 시작하나요?"
    documents = ["사무실은 3층입니다.", "회의는 오전 10시에 시작합니다."]
    if protocol == "ranking":
        return {"query": {"text": question}, "passages": [{"text": doc} for doc in documents]}
    return {"query": question, "documents": documents}


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


class UnexpectedRank(ValueError):
    pass


def _verify(protocol: str, payload: dict) -> str:
    if protocol == "classify":
        row, = payload["data"]
        probs = row["probs"]
        if not isinstance(probs, list) or not probs or not all(_number(p) and 0 <= p <= 1 for p in probs):
            raise ValueError()
        return f"분류 확률 {len(probs)}개 수신"
    rows, score = (payload["rankings"], "logit") if protocol == "ranking" else (payload["results"], "relevance_score")
    if not isinstance(rows, list) or len(rows) != 2 or not all(
            type(row["index"]) is int and _number(row[score]) for row in rows):
        raise ValueError()
    scores = {row["index"]: row[score] for row in rows}
    if scores.keys() != {0, 1}:
        raise ValueError()
    if scores[1] <= scores[0]:
        raise UnexpectedRank("시험 질문과 관련 있는 문장의 점수가 더 높지 않습니다.")
    return f"관련 문장 {scores[1]:.4g} · 무관한 문장 {scores[0]:.4g}"


def check_probe(conn: ProbeConnection) -> dict:
    protocol = conn.protocol
    if protocol not in ROLES[conn.key][2]:
        return {"ok": False, "status": None, "latency_ms": 0, "error": "지원하는 API 형식을 선택하세요."}
    if protocol == "chat":
        return llm.check_chat(conn, decision=True)
    started = time.monotonic()
    try:
        status, raw = llm._call(conn, "POST", "/" + protocol, {"model": conn.model_id, **_sample(protocol)})
    except Exception as exc:
        return llm._failure(conn, exc, started)
    result = {"status": status, "latency_ms": round((time.monotonic() - started) * 1000), "model": conn.model_id}
    try:
        reply = _verify(protocol, json.loads(raw))
    except UnexpectedRank as exc:
        return {**result, "ok": False, "error": str(exc)}
    except (KeyError, ValueError, TypeError, OverflowError):
        return {**result, "ok": False, "error": f"/{protocol} 응답 형식이 올바르지 않습니다. API 형식을 확인하세요."}
    return {**result, "ok": True, "reply": reply}
