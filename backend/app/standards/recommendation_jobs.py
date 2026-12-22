"""대량 추천의 실행 명령, 판 검사와 진행 기록."""
import json
from datetime import datetime, timezone
from time import time

from fastapi import HTTPException

from app.standards import recommendations as drafts, registration_budget, works
from app.standards.workflow import encode


def get(db, job):
    item = db.execute("SELECT * FROM recommend_jobs WHERE id=?", (job,)).fetchone()
    if not item:
        raise HTTPException(404, "대량 추천 작업을 찾지 못했습니다.")
    return item


def event(db, job, kind, step=None, reason=""):
    step = step or {}
    db.execute("""INSERT INTO recommend_events SELECT ?,coalesce(max(seq),0)+1,?,?,?,?,?,?
                  FROM recommend_events WHERE job=?""",
               (job, datetime.now(timezone.utc).isoformat(timespec="milliseconds"), kind, step.get("group_id"), step.get("line"), step.get("stage"), reason, job))


def transition(db, job, status, reason=""):
    db.execute("UPDATE recommend_jobs SET status=?,revision=revision+1 WHERE id=?", (status, job))
    if status == "queued":
        db.execute("UPDATE recommend_runs SET started=?,reason='' WHERE job=?", (time(), job))
    elif status != "pausing":
        db.execute("""UPDATE recommend_runs SET elapsed=elapsed+max(0,?-coalesce(started,?)),
                      started=NULL,reason=? WHERE job=?""", (time(), time(), reason, job))
    else:
        db.execute("UPDATE recommend_runs SET reason=? WHERE job=?", (reason, job))
    event(db, job, status, reason=reason)


def pause(db, job, reason):
    busy = db.execute("SELECT 1 FROM recommend_steps WHERE job=? AND status='running'", (job,)).fetchone()
    transition(db, job, "pausing" if busy else "paused", reason)


def groups_for(db, job):
    return [{**json.loads(r["scope"]), "group_id": r["group_id"], "documents": json.loads(r["documents"])}
            for r in db.execute("SELECT * FROM recommend_groups WHERE job=? ORDER BY group_id", (job,))]


class ChangedDocuments(HTTPException):
    def __init__(self):
        super().__init__(409, drafts.STALE)


def check_inputs(store, item, model, group=None, line=None, *, lines=None):
    frozen = json.loads(item["input_versions"])
    legacy = "agent" not in frozen
    scope = json.loads(item["scope"])
    expected_agent = drafts.prompts.COMBINED_VERSION if scope.get("compact") else (
        2 if frozen.get("agent") == 2 else drafts.prompts.VERSION)
    if "input_bytes" in scope and scope["input_bytes"] != registration_budget.input_bytes():
        raise HTTPException(409, drafts.STALE)
    with store.session() as db:
        stamp = drafts._stamp(db, item["design"])
        if "group_digest" in scope and (scope.get("search_rules") != drafts.search_revision(legacy=legacy)
                or drafts.digest(groups_for(db, item["id"])) != scope["group_digest"]):
            raise HTTPException(409, drafts.STALE)
        try:
            ids = scope["documents"]
            if group:
                ids = json.loads(db.execute("SELECT documents FROM recommend_groups WHERE job=? AND group_id=?",
                                            (item["id"], group)).fetchone()[0])
                if not set(ids) <= set(scope["documents"]):
                    raise HTTPException(409, drafts.STALE)
                frozen["documents"] = [d for d in frozen["documents"] if d["id"] in ids]
            docs = drafts._documents(store, db, ids)
        except (drafts._ChangedFiles, HTTPException, OSError) as exc:
            raise ChangedDocuments() from exc
        if docs != frozen["documents"]:
            raise ChangedDocuments()
        current = drafts.versions_for(store, db, docs, model, scope["prompt"], legacy=legacy,
                                      agent=expected_agent)
        if not frozen["model"]:
            frozen["model"] = model
        if current != frozen:
            raise HTTPException(409, drafts.STALE)
        check_rows(db, item, group, line, lines)
        return stamp


def check_rows(db, item, group, line, lines=None):
    sql = """SELECT f.payload,f.input_digest,d.version,d.state,d.payload AS live,
                    c.applied_version,c.applied_digest,c.batch
             FROM recommend_rows f LEFT JOIN design_rows d ON d.design=? AND d.line=f.line
             LEFT JOIN recommend_choices c ON c.job=f.job AND c.line=f.line
             WHERE f.job=?"""
    args = [item["design"], item["id"]]
    if group:
        sql += " AND f.group_id=?"
        args.append(group)
    if line:
        sql += " AND f.line=?"
        args.append(line)
    if lines is not None:
        sql += " AND f.line IN (SELECT value FROM json_each(?))"
        args.append(encode(lines))
    for record in db.execute(sql, args):
        row = json.loads(record["payload"])
        data = json.loads(record["live"] or "{}")
        if record["applied_version"] is not None:
            if (not record["batch"] and (record["applied_version"] != record["version"]
                    or record["applied_digest"] != drafts.digest(data))):
                raise HTTPException(409, drafts.STALE)
            continue
        if (row["version"] != record["version"] or row["state"] != record["state"]
                or drafts.digest(row) != record["input_digest"]
                or any(data.get(k, [] if k == "candidates" else "") != row[k] for k in drafts.INPUT_FIELDS)):
            raise HTTPException(409, drafts.STALE)


def usage(db, job):
    run = db.execute("SELECT * FROM recommend_runs WHERE job=?", (job,)).fetchone()
    seconds = run["elapsed"] + (max(0, time()-run["started"]) if run["started"] else 0) if run else 0
    stats = db.execute("""SELECT count(*) AS attempts,coalesce(sum(request_bytes),0) AS request_bytes,
                         coalesce(sum(outcome='sending'),0) AS reserved,
                         coalesce(sum(CASE WHEN outcome='sending' THEN request_bytes ELSE 0 END),0) AS reserved_bytes,
                         CASE WHEN count(prompt_tokens)=count(*) THEN sum(prompt_tokens) END AS prompt_tokens,
                         CASE WHEN count(completion_tokens)=count(*) THEN sum(completion_tokens) END AS completion_tokens
                         FROM recommend_calls c JOIN recommend_steps s ON s.id=c.step WHERE s.job=?""", (job,)).fetchone()
    return {**dict(stats), "seconds": seconds}


def summary(store, job):
    with store.session() as db:
        item = get(db, job)
        counts = dict(db.execute("SELECT state,count(*) FROM recommend_rows WHERE job=? GROUP BY state", (job,)))
        run = db.execute("SELECT reason FROM recommend_runs WHERE job=?", (job,)).fetchone()
        choices = db.execute("SELECT count(*),count(batch) FROM recommend_choices WHERE job=?", (job,)).fetchone()
        used = usage(db, job)
        budget = json.loads(item["budget"])
        seq = db.execute("SELECT max(seq) FROM recommend_events WHERE job=?", (job,)).fetchone()[0]
        retryable = [dict(r) for r in db.execute("""SELECT s.group_id,s.line,s.stage,s.status,s.reason,c.conflict
            FROM recommend_steps s LEFT JOIN recommend_conflict_reviews c ON c.step=s.id
            WHERE s.job=? AND (s.status='unknown_delivery' OR
              (s.status IN ('failed','needs_review') AND s.stage!='reconcile'))
            AND NOT EXISTS (SELECT 1 FROM recommend_steps newer WHERE newer.job=s.job AND newer.group_id=s.group_id
              AND newer.line=s.line AND newer.generation>s.generation AND s.line>0) ORDER BY s.id""", (job,))]
        progress = [dict(r) for r in db.execute("""SELECT group_id,count(*) AS total,sum(state='completed') AS done
            FROM recommend_rows WHERE job=? GROUP BY group_id ORDER BY group_id""", (job,))]
        return {"retryable": retryable, "progress": progress, **drafts._job(item), **works.mark(db, "recommendation", job), "group_scopes": groups_for(db, job), "prompt": json.loads(item["scope"])["prompt"], "budget": budget,
                "usage": used, "remaining": {k: max(0, v-used[k]) for k, v in budget.items()},
                "applied": choices[0], "submitted": choices[1], "counts": counts, "last_seq": seq or 0, "reason": run[0] if run else ""}


def events(store, job, after):
    with store.session() as db:
        get(db, job)
        rows = [dict(r) for r in db.execute("""SELECT * FROM recommend_events WHERE job=? AND seq>?
                                                ORDER BY seq LIMIT 200""", (job, after))]
        return {"events": rows, "after": rows[-1]["seq"] if rows else after}


def candidate_revision(job, line, generation, proposal):
    return drafts.digest([job, line, generation, proposal])


def detail(store, job, line):
    with store.session() as db:
        item = get(db, job)
        row = db.execute("SELECT * FROM recommend_rows WHERE job=? AND line=?", (job, line)).fetchone()
        if not row:
            raise HTTPException(404, "이 작업에 없는 행입니다.")
        choice = db.execute("SELECT * FROM recommend_choices WHERE job=? AND line=?", (job, line)).fetchone()
        selected = None
        if choice:
            live = db.execute("SELECT payload FROM design_rows WHERE design=? AND line=?", (item["design"], line)).fetchone()
            if live and drafts.digest(json.loads(live[0])) == choice["applied_digest"]:
                data = json.loads(live[0])
                selected = {k: data.get(k) for k in ("name", "abbr", "english", "domain", "definition", "words",
                                                   "origins", "basis", "target", "citation")}
        instructions = dict(db.execute("SELECT generation,instruction FROM recommend_instructions WHERE job=? AND line=?",
                                       (job, line)))
        rows = db.execute("""SELECT stage,generation,status,reason,result FROM recommend_steps
                             WHERE job=? AND line=? ORDER BY id""", (job, line))
        steps = [{**dict(r), "result": json.loads(r["result"] or "null")} for r in rows]
    try:
        check_inputs(store, item, json.loads(item["input_versions"])["model"], row["group_id"], line)
        stale = False
    except (HTTPException, OSError):
        stale = True
    last = steps[-1] if steps else None
    current = [s for s in steps if s["generation"] == last["generation"]] if last else []
    revision = None
    if not stale and last and last["stage"] == "review" and last["status"] == "done":
        revision = candidate_revision(job, line, last["generation"], last["result"])
    return {"instructions": instructions, "candidate_revision": revision, "choice": dict(choice) if choice else None, "selected": selected,
            "input": json.loads(row["payload"]), "state": "stale" if stale else row["state"], "steps": steps,
            "proposal": None if stale or not steps else next((s["result"] for s in reversed(current) if s["result"]), None)}


def checked_proposal(store, job, line):
    result = detail(store, job, line)
    proposal = result["proposal"]
    if not proposal or result["state"] != "completed":
        raise HTTPException(409, "검토가 끝난 최신 추천이 필요합니다.")
    with store.session() as db:
        group = result["input"]["group_id"]
        verify_citations(db, job, group, proposal)
    return proposal


def verify_citations(db, job, group, proposal):
    ids = json.loads(db.execute("SELECT documents FROM recommend_groups WHERE job=? AND group_id=?",
                                (job, group)).fetchone()[0])
    versions = json.loads(get(db, job)["input_versions"])["documents"]
    allowed = {v["id"]: v for v in versions if v["id"] in ids}
    for candidate in proposal["standard"]:
        target = candidate["target"]
        source = target["source"]
        hit = db.execute("SELECT body,location FROM passages WHERE id=? AND source=?",
                         (target["passage"], source)).fetchone()
        if (not hit or source not in allowed or target["quote"] not in hit["body"]
                or target.get("location") != hit["location"]
                or any(target.get(k) != allowed[source][k] for k in ("digest", "index", "context"))):
            raise HTTPException(409, "선택한 자료의 인용과 판을 다시 확인하세요.")


def replay(db, job, key, signature):
    result = db.execute("SELECT * FROM recommend_commands WHERE job=? AND request_key=?", (job, key)).fetchone()
    if result:
        if result["digest"] != signature:
            raise HTTPException(409, "요청 키와 명령이 일치하지 않습니다.")
        return json.loads(result["response"])


def retry(db, job, body):
    if body.stage == "reconcile":
        result = db.execute("""UPDATE recommend_steps SET status='queued',next_at=0,reason=''
                               WHERE job=? AND group_id=? AND line=? AND stage='reconcile'
                               AND status='unknown_delivery' AND id IN
                               (SELECT step FROM recommend_conflict_reviews WHERE job=? AND conflict=?)""",
                            (job, body.group_id, body.line, job, body.conflict))
        if not result.rowcount or not body.confirm_delivery_risk:
            raise HTTPException(409, "충돌 검토 대상과 중복 전송 가능성을 확인하세요.")
        return
    target = db.execute("""SELECT * FROM recommend_steps WHERE job=? AND group_id=? AND line=? AND stage=?
                           AND generation=(SELECT max(generation) FROM recommend_steps newer WHERE newer.job=recommend_steps.job
                               AND newer.group_id=recommend_steps.group_id AND newer.line=recommend_steps.line
                               AND newer.stage!='reconcile')
                           AND status IN ('unknown_delivery','failed','needs_review')""",
                        (job, body.group_id, body.line, body.stage)).fetchone()
    if not target or (target["status"] == "unknown_delivery" and not body.confirm_delivery_risk):
        raise HTTPException(409, "대상 단계와 중복 전송 가능성 확인이 필요합니다.")
    db.execute("UPDATE recommend_steps SET status='queued',reason='',next_at=0 WHERE id=?", (target["id"],))
    db.execute("""UPDATE recommend_rows SET state='queued' WHERE job=? AND group_id=? AND (?=0 OR line=?)""",
               (job, body.group_id, body.line, body.line))


def control(runner, job, action, body):
    store = runner.store
    signature = drafts.digest([action, body.model_dump()])
    with store.session() as db:
        item = get(db, job)
        if saved := replay(db, job, body.request_key, signature):
            return saved
        run = db.execute("SELECT model FROM recommend_runs WHERE job=?", (job,)).fetchone()
    executing = action in ("start", "resume", "retry")
    if executing:
        model = runner.model(run[0] if run else json.loads(item["input_versions"])["model"])
        if not model or (run and model != run[0]):
            raise HTTPException(409, "생성 모델 연결과 실행 당시 설정을 확인하세요.")
        stamp = check_inputs(store, item, model)
    with store.session(write=True) as db:
        if saved := replay(db, job, body.request_key, signature):
            return saved
        current = get(db, job)
        allowed = {"start": ("draft",), "pause": ("queued", "running"), "resume": ("paused",),
                   "cancel": ("paused", "partial"), "retry": ("paused", "partial")}
        if current["revision"] != body.job_revision or current["status"] not in allowed[action]:
            raise HTTPException(409, "작업 판 또는 상태가 바뀌었습니다. 다시 조회하세요.")
        if executing:
            if stamp != drafts._stamp(db, item["design"]):
                raise HTTPException(409, drafts.STALE)
            if action == "start":
                scope = json.loads(item["scope"])
                if "group_digest" not in scope:
                    groups = drafts.group_scopes(db, groups_for(db, job), scope["documents"], {})
                    db.executemany("UPDATE recommend_groups SET documents=? WHERE job=? AND group_id=?",
                                   ((encode(g["documents"]), job, g["group_id"]) for g in groups))
                    legacy = "agent" not in json.loads(item["input_versions"])
                    scope.update(group_digest=drafts.digest(groups), search_rules=drafts.search_revision(legacy=legacy))
                    db.execute("UPDATE recommend_jobs SET scope=? WHERE id=?", (encode(scope), job))
                db.execute("INSERT INTO recommend_runs(job,model) VALUES(?,?)", (job, model))
                if scope.get("compact"):
                    db.execute("""INSERT INTO recommend_steps(job,group_id,line,stage)
                                  SELECT job,group_id,line,'review' FROM recommend_rows WHERE job=?""", (job,))
                else:
                    db.execute("""INSERT INTO recommend_steps(job,group_id,line,stage)
                                  SELECT job,group_id,0,'plan' FROM recommend_groups WHERE job=?""", (job,))
                db.execute("UPDATE recommend_rows SET state='queued' WHERE job=?", (job,))
            elif action == "retry":
                retry(db, job, body)
            elif not db.execute("SELECT 1 FROM recommend_steps WHERE job=? AND status='queued'", (job,)).fetchone():
                raise HTTPException(409, "자동 재개할 단계가 없습니다. 전송 내역과 재시도 대상을 확인하세요.")
            if body.budget:
                budget = {**json.loads(item["budget"]), **body.budget}
                db.execute("UPDATE recommend_jobs SET budget=? WHERE id=?", (encode(budget), job))
            transition(db, job, "queued")
        elif action == "pause":
            pause(db, job, "user")
        else:
            db.execute("UPDATE recommend_steps SET status='cancelled' WHERE job=? AND status='queued'", (job,))
            db.execute("UPDATE recommend_rows SET state='cancelled' WHERE job=? AND state IN ('queued','running')", (job,))
            transition(db, job, "cancelled")
        response = drafts._job(get(db, job))
        db.execute("INSERT INTO recommend_commands VALUES(?,?,?,?)", (job, body.request_key, signature, encode(response)))
    runner.wake()
    return response
