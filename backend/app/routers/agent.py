"""작업 에이전트(MCP·CLI) 활동 조회. runtime/agent/ 파일은 작업 도구가 쓰고, 여기서는 읽기만 한다."""
from datetime import datetime, timedelta
import json
from pathlib import Path

from fastapi import APIRouter, Query, Request

router = APIRouter(prefix="/api/agent", tags=["agent"])
# 묶음 요약(parse·wait)은 묶음 문서 전체를 호출 기록에 적는다. 문서별 작업 시각은 묶음 기록과 문서 이벤트에서 센다.
BATCH_TOOLS = {"parse", "wait"}
DOCUMENT_LIMIT = 500  # 화면에 보내는 다룬 문서 수(최근 작업부터)
WAITING = {"file", "pending", "queued"}
FINISHED = {"completed": "parsed", "failed": "parse-failed", "unsupported": "unsupported"}
# 묶음 시각(작업 도구)과 문서 이벤트(서버)는 같은 PC 시계지만 초 단위로 잘려 기록된다.
SLACK = timedelta(seconds=2)


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _moment(value) -> datetime | None:
    """작업 도구는 PC 현지 시각, 서버는 UTC로 남긴다. 문자열이 아니라 시각으로 비교한다."""
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.astimezone()


def _recent_lines(handle):
    """Read a JSONL snapshot backwards, splitting bytes before decoding UTF-8."""
    end = handle.seek(0, 2)
    remainder = b""
    while end:
        size = min(end, 64 * 1024)
        end -= size
        handle.seek(end)
        lines = (handle.read(size) + remainder).split(b"\n")
        remainder = lines[0]
        yield from reversed(lines[1:])
    if remainder:
        yield remainder


def _calls(path: Path, limit: int) -> list[dict]:
    calls = []
    try:
        with path.open("rb") as handle:
            for line in _recent_lines(handle):
                try:
                    entry = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(entry, dict):
                    continue
                calls.append({key: entry.get(key) for key in ("ts", "tool", "args", "kind", "repeat", "ms", "result", "text", "docs", "session")})
                if len(calls) >= limit:
                    break
    except OSError:
        pass
    return calls


@router.get("/activity")
def activity(request: Request, limit: int = Query(200, ge=1, le=2000)):
    """작업 에이전트가 남긴 묶음·호출 기록과, 에이전트가 다룬 문서(문서별 마지막 작업과 검수 요청 수)."""
    root = request.app.state.settings.runtime_dir / "agent"
    repo = request.app.state.documents.repo
    documents = {doc["id"]: doc for doc in repo.list_all()}
    seq = {doc_id: doc.get("seq") for doc_id, doc in documents.items()}
    touched: dict[str, dict] = {}

    def entry(doc_id: str) -> dict:
        return touched.setdefault(doc_id, {"last": None, "at": None, "action": None, "batches": [], "calls": 0, "waiting": None})

    def touch(doc_id: str | None, when: str | None, action: str) -> None:
        moment = _moment(when)
        if doc_id not in documents or moment is None:
            return
        item = entry(doc_id)
        if item["last"] is None or moment >= item["last"]:
            item.update(last=moment, at=when, action=action)

    raw_batches = list(reversed(_load(root / "batches.json", {"items": []}).get("items", [])))
    finishes = repo.finish_events(item.get("doc") for batch in raw_batches for item in batch.get("items", [])
                                  if item.get("doc") in documents)
    batches = []
    for batch in raw_batches:
        started, finished = _moment(batch.get("started")), _moment(batch.get("finished"))
        counts: dict[str, int] = {}
        for item in batch.get("items", []):
            state, doc_id = item.get("state", "?"), item.get("doc")
            counts[state] = counts.get(state, 0) + 1
            if doc_id not in documents:
                continue
            record = entry(doc_id)
            if batch.get("n") is not None and batch["n"] not in record["batches"]:
                record["batches"].append(batch["n"])
            # 이 묶음 동안 서버가 이 문서의 처리를 끝낸 시각(문서 이벤트).
            ends = [(when, status) for when, status in finishes.get(doc_id, [])
                    if started and (moment := _moment(when)) and started - SLACK <= moment <= (finished + SLACK if finished else moment)]
            if not ends and state in WAITING and not batch.get("finished") and record["waiting"] is None:
                record["waiting"] = {"batch": batch.get("n"), "since": started}
            if ends:
                touch(doc_id, ends[-1][0], FINISHED[ends[-1][1]])
            elif state == "done":
                touch(doc_id, batch.get("started"), "linked")
            elif state == "error":
                touch(doc_id, batch.get("finished") or batch.get("started"), "batch-error")
        docs = [seq[item["doc"]] for item in batch.get("items", []) if item.get("doc") in seq]
        errors = [item.get("note") for item in batch.get("items", []) if item.get("state") == "error"]
        batches.append({"n": batch.get("n"), "target": batch.get("target"), "reparse": bool(batch.get("reparse")),
                        "started": batch.get("started"), "finished": batch.get("finished"), "error": batch.get("error") or "",
                        "total": len(batch.get("items", [])), "counts": counts, "docs": sorted(d for d in docs if d),
                        "skips": batch.get("skips", {}), "errors": errors})
    calls = _calls(root / "calls.jsonl", limit)
    for call in calls:
        ids = call.get("docs") if isinstance(call.get("docs"), list) else []
        if call.get("tool") not in BATCH_TOOLS:
            for doc_id in ids:
                touch(doc_id, call.get("ts"), str(call.get("tool") or ""))
                if doc_id in documents:
                    entry(doc_id)["calls"] += 1
        call["docs"] = [seq[doc_id] for doc_id in ids if seq.get(doc_id)]
    reviews = repo.review_counts_by_document()
    for review in repo.reviews(limit=5000):
        if review["origin"] == "agent":
            touch(review["document_id"], review["created_at"], "flag")
    rows = []
    for doc_id, item in touched.items():
        doc = documents[doc_id]
        counts = reviews.get(doc_id, {})
        waiting = item["waiting"]
        order = max(filter(None, (item["last"], waiting and waiting["since"])), default=None)
        rows.append((order, {"id": doc_id, "seq": doc.get("seq"), "name": doc["name"], "format": doc["format"], "status": doc["status"],
                        "error_code": doc.get("error_code"), "updated_at": doc["updated_at"],
                        "last_agent_at": item["at"], "last_action": item["action"], "waiting_batch": waiting["batch"] if waiting else None,
                        "batches": sorted(item["batches"], reverse=True), "calls": item["calls"],
                        "reviews": {key: counts.get(key, 0) for key in ("open", "correct", "wrong", "unclear")}}))
    oldest = datetime.min.replace(tzinfo=datetime.now().astimezone().tzinfo)
    handled = [row for _, row in sorted(rows, key=lambda pair: pair[0] or oldest, reverse=True)]
    return {"available": root.is_dir(), "batches": batches, "documents": handled[:DOCUMENT_LIMIT], "documents_total": len(handled),
            "calls": calls}
