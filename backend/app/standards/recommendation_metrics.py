"""작업별 전송량과 지연 분포, 검토 현황 집계."""
from collections import Counter
from datetime import datetime
from math import ceil

from app.standards import recommendation_jobs as jobs, recommendation_review as review


def distribution(values):
    ordered = sorted(value for value in values if value is not None)
    return {f"p{n}": round(ordered[ceil(n*len(ordered)/100)-1], 2) if ordered else None for n in (50, 95, 99)}


def measure(store, job):
    with store.session() as db:
        item = jobs.get(db, job)
        used = jobs.usage(db, job)
        first = db.execute("""SELECT min(CASE WHEN kind='queued' AND stage IS NULL THEN at END),
            min(CASE WHEN kind='done' AND stage='review' THEN at END) FROM recommend_events WHERE job=?""",
                           (job,)).fetchone()
        calls = db.execute("""SELECT s.stage,c.status,c.outcome,c.elapsed_ms,c.request_bytes
            FROM recommend_steps s JOIN recommend_calls c ON c.step=s.id WHERE s.job=?""", (job,)).fetchall()
        states = dict(db.execute("SELECT state,count(*) FROM recommend_rows WHERE job=? GROUP BY state", (job,)))
        choices = dict(db.execute("SELECT origin,count(*) FROM recommend_choices WHERE job=? GROUP BY origin", (job,)))
        entries, missing = review.collect(db, job)
    stages = {}
    for stage in sorted({c["stage"] for c in calls}):
        group = [c for c in calls if c["stage"] == stage]
        stages[stage] = {"attempts": len(group), "request_bytes": sum(c["request_bytes"] for c in group),
                         "latency_ms": distribution(c["elapsed_ms"] for c in group)}
    first_ms = None
    if all(first) and all("." in t for t in first):
        first_ms = round((datetime.fromisoformat(first[1])-datetime.fromisoformat(first[0])).total_seconds()*1000)
    issues = Counter(reason for g in review.conflicts(job, entries) for reason in g["reasons"])
    return {"status": item["status"], "rows": sum(states.values()), "states": states,
            "first_review_ms": first_ms, "usage": used, "stages": stages,
            "latency_ms": distribution(c["elapsed_ms"] for c in calls),
            "timed": sum(c["elapsed_ms"] is not None for c in calls),
            "outcomes": dict(Counter(c["outcome"] for c in calls)),
            "http_429": sum(c["status"] == 429 for c in calls),
            "http_5xx": sum(500 <= (c["status"] or 0) < 600 for c in calls),
            "missing": len(missing), "conflict_reasons": dict(issues), "choices": choices}
