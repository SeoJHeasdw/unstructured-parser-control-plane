"""표준 저장소 한 개에서 공유하는 대량 추천 대기열과 전송 정산."""
from datetime import timezone
from email.utils import parsedate_to_datetime
import json
import sqlite3
from threading import Event, Lock, Thread
from time import time

from fastapi import HTTPException

from app.standards import assist, library, recommendations as drafts, register, registration_agent
from app.standards import recommendation_jobs as jobs
from app.standards.workflow import encode

NEXT = {"standard": "nonstandard", "nonstandard": "review"}
LEASE = 600


def recover(db, expired=False):
    sql = "SELECT id FROM recommend_jobs WHERE status IN ('queued','running','pausing')"
    if expired:
        sql += " AND id IN (SELECT job FROM recommend_steps WHERE status='running' AND lease_until<?)"
    for (job,) in db.execute(sql, (time(),) if expired else ()).fetchall():
        for row in db.execute("SELECT * FROM recommend_steps WHERE job=? AND status='running'", (job,)).fetchall():
            sent = db.execute("""UPDATE recommend_calls SET outcome='unknown_delivery' WHERE step=?
                                 AND fence=? AND outcome='sending'""", (row["id"], row["fence"])).rowcount
            state = "unknown_delivery" if sent else "queued"
            db.execute("UPDATE recommend_steps SET status=?,fence=fence+1 WHERE id=?", (state, row["id"]))
            mark(db, row, state)
            jobs.event(db, job, state, dict(row), "recovery")
        jobs.transition(db, job, "paused", "recovery")


def mark(db, step, state):
    db.execute("""UPDATE recommend_rows SET state=? WHERE job=? AND group_id=? AND (line=? OR ?=0)""",
               (state, step["job"], step["group_id"], step["line"], step["line"]))


def claim(store):
    with store.session(write=True) as db:
        recover(db, expired=True)
        row = db.execute("""SELECT s.*,r.model,j.status AS job_status FROM recommend_steps s
                            JOIN recommend_jobs j ON j.id=s.job JOIN recommend_runs r ON r.job=j.id
                            WHERE s.status='queued' AND s.next_at<=? AND j.status IN ('queued','running')
                            ORDER BY r.turn,s.group_id,s.line,s.id LIMIT 1""", (time(),)).fetchone()
        if not row:
            return
        step = dict(row)
        step["fence"] += 1
        db.execute("UPDATE recommend_steps SET status='running',fence=?,lease_until=? WHERE id=?",
                   (step["fence"], time()+LEASE, step["id"]))
        db.execute("UPDATE recommend_runs SET turn=? WHERE job=?", (time(), step["job"]))
        if row["job_status"] == "queued":
            db.execute("UPDATE recommend_jobs SET status='running' WHERE id=?", (step["job"],))
            jobs.event(db, step["job"], "running")
        if step["line"]:
            mark(db, step, "running")
        jobs.event(db, step["job"], "claimed", step)
        return step


def owned(db, step):
    return db.execute("""SELECT 1 FROM recommend_steps WHERE id=? AND status='running'
                         AND fence=? AND generation=?""", (step["id"], step["fence"], step["generation"])).fetchone()


def settle(db, call, attempt, outcome):
    if call:
        db.execute("""UPDATE recommend_calls SET finished=?,outcome=?,status=?,response_bytes=?,elapsed_ms=?,
                      prompt_tokens=?,completion_tokens=?,total_tokens=? WHERE id=?""",
                   (time(), outcome, *(attempt.get(k) for k in ("status", "response_bytes", "elapsed_ms",
                                                               "prompt_tokens", "completion_tokens", "total_tokens")), call))


def delay(value):
    if value and value.isdigit():
        return min(int(value), 2**31)
    try:
        moment = parsedate_to_datetime(value)
        return max(0, moment.astimezone(timezone.utc).timestamp()-time())
    except (ValueError, TypeError, AttributeError, OverflowError):
        return 2


class Transfer:
    def __init__(self, runner, step, item):
        self.runner, self.store = runner, runner.store
        self.step, self.item = step, item
        self.call = None
        self.attempt = {}
        self.blocked = ""

    def validate(self):
        if self.runner.model() != self.step["model"]:
            raise HTTPException(409, "모델 설정 변경")
        return jobs.check_inputs(self.store, self.item, self.step["model"], self.step["group_id"], self.step["line"])

    def reserve(self, size):
        self.blocked = "stale"
        stamp = self.validate()
        job = self.step["job"]
        with self.store.session(write=True) as db:
            current = jobs.get(db, job)
            if stamp != drafts._stamp(db, current["design"]):
                raise HTTPException(409, drafts.STALE)
            if current["status"] != "running" or not owned(db, self.step) or self.runner.stopping.is_set():
                self.blocked = "paused"
                raise HTTPException(409)
            used = jobs.usage(db, job)
            for key, limit in json.loads(current["budget"]).items():
                if (used[key] >= limit if key == "seconds" else used[key] + (size if key == "request_bytes" else 1) > limit):
                    self.blocked = "budget_" + key
                    jobs.pause(db, job, self.blocked)
                    break
            else:
                self.call = db.execute("""INSERT INTO recommend_calls(step,fence,started,request_bytes)
                                          VALUES(?,?,?,?)""", (self.step["id"], self.step["fence"], time(), size)).lastrowid
                self.blocked = ""
        if self.blocked:
            raise HTTPException(409)

    def observe(self, attempt):
        self.attempt = attempt
        if attempt["retry"]:
            with self.store.session(write=True) as db:
                settle(db, self.call, attempt, "option_retry")
            self.call = None
            self.attempt = {}


def execute(store, step, item, chat):
    job, group, line, stage = (step[k] for k in ("job", "group_id", "line", "stage"))
    prompt = json.loads(item["scope"])["prompt"]
    with store.session() as db:
        ids = json.loads(db.execute("SELECT documents FROM recommend_groups WHERE job=? AND group_id=?",
                                    (job, group)).fetchone()[0])
        rows = [json.loads(r[0]) for r in db.execute("""SELECT payload FROM recommend_rows
                    WHERE job=? AND group_id=? ORDER BY line""", (job, group))]
        if stage == "plan":
            names = library.places(store, ids, db)
        else:
            row = next(r for r in rows if r["line"] == line)
            previous = {r[0]: json.loads(r[1]) for r in db.execute("""SELECT stage,result FROM recommend_steps
                         WHERE job=? AND group_id=? AND line IN (0,?) AND status IN ('done','no_evidence')""",
                                                                  (job, group, line))}
            queries = previous["plan"].get(str(line), [])
            hits = register._context(db, ids, row, queries=queries)
    if stage == "plan":
        summary = [{"line": r["line"], "원천": [r[k] for k in ("system", "schema", "table", "column", "korean", "name")]}
                   for r in rows]
        data = {"기본 지시": prompt, "최근 대화": "", "원천": summary, "선택 자료": [names[i]["자료"] for i in ids]}
        plan = assist.ask(chat, registration_agent.PLAN + "\n모든 행을 추천한다. 추가 검색어만 정한다.",
                          data, policy=assist.INSTRUCTIONS)
        allowed = {r["line"] for r in rows}
        return {q["line"]: [v for w in q["queries"][:5] if (v := assist.string(w, 60))]
                for q in assist.objects(plan, "search", 12) if type(q.get("line")) is int
                and q["line"] in allowed and isinstance(q.get("queries"), list)}
    prior = previous.get("nonstandard", previous.get("standard", {}))
    proposal = {k: prior.get(k, []) for k in ("standard", "nonstandard")}
    errors = prior.get("errors", {})
    prepared = register.inputs(store, row, hits, queries, prompt)
    if stage != "review" or any(proposal.values()):
        register.recommend(stage, chat, prepared, hits, proposal, errors)
    else:
        errors["review"] = "검토할 후보가 없습니다."
    for candidate in proposal["standard"]:
        candidate["target"]["token"] = row["column"]
    return {**proposal, "errors": errors, "hits": len(hits), "queries": queries}


def advance(db, step, result, state, reason, wait):
    job, stage = step["job"], step["stage"]
    db.execute("""UPDATE recommend_steps SET status=?,result=?,reason=?,next_at=?,lease_until=NULL WHERE id=?""",
               (state, encode(result) if result is not None else None, reason, time()+wait, step["id"]))
    jobs.event(db, job, state, step, reason)
    if state in ("done", "no_evidence"):
        if stage == "plan":
            db.execute("""INSERT INTO recommend_steps(job,group_id,line,stage)
                          SELECT job,group_id,line,'standard' FROM recommend_rows WHERE job=? AND group_id=?""",
                       (job, step["group_id"]))
        elif stage in NEXT:
            mark(db, step, "queued")
            db.execute("INSERT INTO recommend_steps(job,group_id,line,stage) VALUES(?,?,?,?)",
                       (job, step["group_id"], step["line"], NEXT[stage]))
        else:
            mark(db, step, "completed")
    else:
        mark(db, step, state)
    if db.execute("SELECT 1 FROM recommend_steps WHERE job=? AND status='running'", (job,)).fetchone():
        return
    pending = db.execute("SELECT 1 FROM recommend_steps WHERE job=? AND status='queued'", (job,)).fetchone()
    if jobs.get(db, job)["status"] == "pausing" and (pending or state in ("unknown_delivery", "stale")):
        why = db.execute("SELECT reason FROM recommend_runs WHERE job=?", (job,)).fetchone()[0]
        jobs.transition(db, job, "paused", why)
    elif not pending:
        partial = db.execute("SELECT 1 FROM recommend_rows WHERE job=? AND state!='completed'", (job,)).fetchone()
        jobs.transition(db, job, "partial" if partial else "completed")


def perform(runner, step):
    store, job = runner.store, step["job"]
    with store.session() as db:
        item = jobs.get(db, job)
    transfer = Transfer(runner, step, item)
    result, reason, state, wait = None, "", "done", 0
    try:
        chat = runner.chat(step["model"], transfer.reserve, transfer.observe)
        result = execute(store, step, item, chat)
        if step["stage"] == "standard" and not result["hits"]:
            state = "no_evidence"
        elif step["stage"] == "review" and (result["errors"].keys() - ({"standard"} if not result["hits"] else set())):
            state = "needs_review"
    except HTTPException as exc:
        state, reason = "failed", "invalid_response" if exc.status_code == 422 else "model"
    except Exception:
        state, reason = "failed", "execution"
    try:
        stamp = transfer.validate()
    except (HTTPException, OSError, ValueError):
        stamp = None
    attempt = transfer.attempt
    code = attempt.get("status")
    uncertain = transfer.call and (not attempt or attempt.get("error") in ("timeout", "transport"))
    with store.session(write=True) as db:
        settle(db, transfer.call, attempt, "unknown_delivery" if uncertain else attempt.get("error") or "received")
        if not owned(db, step):
            return
        if uncertain:
            state, reason = "unknown_delivery", "confirm_before_retry"
        elif stamp != drafts._stamp(db, item["design"]) or transfer.blocked == "stale":
            result, state, reason = None, "stale", "inputs"
        elif transfer.blocked:
            state, reason = "queued", transfer.blocked
        elif code in (401, 403) or (reason == "model" and not transfer.call):
            state, reason = "queued", "connection"
        elif code in (429, 503):
            count = db.execute("SELECT count(*) FROM recommend_calls WHERE step=? AND status IN (429,503)",
                               (step["id"],)).fetchone()[0]
            if count < 3:
                state, reason, wait = "queued", "backoff", delay(attempt.get("retry_after"))
        if (state in ("unknown_delivery", "stale") or reason in ("connection", "paused")) and jobs.get(db, job)["status"] == "running":
            jobs.pause(db, job, reason)
        advance(db, step, result, state, reason, wait)
    runner.wake()


class Runner:
    def __init__(self, store, model, chat):
        self.store, self.model, self.chat = store, model, chat
        self.stopping, self.ready = Event(), Event()
        self.lock = Lock()
        self.threads = []

    def start(self):
        if self.store.database.exists():
            with self.store.session(write=True) as db:
                recover(db)
        for _ in range(2):
            thread = Thread(target=self.work, name="standards-recommend", daemon=True)
            self.threads.append(thread)
            thread.start()

    def wake(self):
        with self.lock:
            self.ready.set()

    def work(self):
        while not self.stopping.is_set():
            self.ready.wait()
            if self.stopping.is_set():
                break
            try:
                with self.lock:
                    step = claim(self.store)
                    if not step:
                        with self.store.session() as db:
                            pending = db.execute("SELECT 1 FROM recommend_jobs WHERE status IN ('queued','running')").fetchone()
                        if not pending:
                            self.ready.clear()
                            continue
                if step:
                    perform(self, step)
                else:
                    self.stopping.wait(0.1)
            except (sqlite3.Error, OSError):
                self.stopping.set()
                self.wake()

    def stop(self):
        self.stopping.set()
        self.wake()
        for thread in self.threads:
            thread.join()
        if self.store.database.exists():
            with self.store.session(write=True) as db:
                recover(db)
