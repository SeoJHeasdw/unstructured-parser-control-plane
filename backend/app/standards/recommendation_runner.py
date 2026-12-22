"""표준 저장소 한 개에서 공유하는 대량 추천 대기열과 전송 정산."""
from datetime import timezone
from email.utils import parsedate_to_datetime
import json
import sqlite3
from threading import Event, Lock, Thread
from time import time

from fastapi import HTTPException

from app.standards import recommendations as drafts, recommendation_context, recommendation_review, registration_agent
from app.standards import assist, recommendation_jobs as jobs, registration_budget, registration_stream
from app.standards.workflow import encode

NEXT = {"standard": "nonstandard", "nonstandard": "review"}
LEASE = 600
SLOTS = 2
STOP_SECONDS = 5  # 모델 호출 중인 작업을 끝까지 기다리지 않는다. 다음 시작의 recover가 이어 간다.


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
    if step["stage"] == "reconcile":
        return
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

    def report(self, name):
        if name == "retry_output":
            with self.store.session(write=True) as db:
                if owned(db, self.step):
                    settle(db, self.call, self.attempt, name)
                    jobs.event(db, self.step["job"], name, self.step)
            self.call, self.attempt = None, {}
            return
        if name not in ("search", "dictionary", "verify") or name == getattr(self, "last_tool", None):
            return
        self.last_tool = name
        with self.store.session(write=True) as db:
            if owned(db, self.step):
                jobs.event(db, self.step["job"], name, self.step)

    def validate(self):
        if self.runner.model(self.step["model"]) != self.step["model"]:
            raise HTTPException(409, "모델 설정 변경")
        if self.step["stage"] == "reconcile":
            with self.store.session() as db:
                recommendation_review.conflict_for_step(db, self.step)
            return jobs.check_inputs(self.store, self.item, self.step["model"])
        return jobs.check_inputs(self.store, self.item, self.step["model"], self.step["group_id"], self.step["line"])

    def unchanged(self, db, stamp):
        current = drafts._stamp(db, self.item["design"])
        if current == stamp:
            return True
        if not stamp or stamp[1] != current[1] or self.step["stage"] == "reconcile":
            return False
        try:
            jobs.check_rows(db, self.item, self.step["group_id"], self.step["line"])
        except HTTPException:
            return False
        return True

    def reserve(self, size):
        self.blocked = "stale"
        stamp = self.validate()
        job = self.step["job"]
        with self.store.session(write=True) as db:
            current = jobs.get(db, job)
            if not self.unchanged(db, stamp):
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
                jobs.event(db, job, "sending", self.step)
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


def execute(store, step, chat, *, legacy):
    job, group, line, stage = (step[k] for k in ("job", "group_id", "line", "stage"))
    if stage == "reconcile":
        return recommendation_review.reconcile(store, step, chat, legacy=legacy)
    context = recommendation_context.Context(store, job, group)
    if stage == "plan":
        return registration_agent.group_plan(context, chat)
    with store.session() as db:
        previous = {r[0]: json.loads(r[1]) for r in db.execute("""SELECT stage,result FROM recommend_steps
                     WHERE job=? AND group_id=? AND ((line=0 AND stage='plan') OR (line=? AND generation=?))
                     AND status IN ('done','no_evidence')""",
                                                              (job, group, line, step["generation"]))}
        if step["generation"] > 1:
            instruction = db.execute("""SELECT instruction FROM recommend_instructions
                WHERE job=? AND line=? AND generation=?""", (job, line, step["generation"])).fetchone()[0]
            context.additional = instruction
    return recommendation_context.suggest(context, stage, line, previous, chat)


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
            db.execute("INSERT INTO recommend_steps(job,group_id,line,stage,generation) VALUES(?,?,?,?,?)",
                       (job, step["group_id"], step["line"], NEXT[stage], step["generation"]))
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
        failed_review = db.execute("SELECT 1 FROM recommend_steps WHERE job=? AND stage='reconcile' AND status!='done'",
                                   (job,)).fetchone()
        jobs.transition(db, job, "partial" if partial or failed_review else "completed")


def perform(runner, step):
    store, job = runner.store, step["job"]
    with store.session() as db:
        item = jobs.get(db, job)
    transfer = Transfer(runner, step, item)
    result, reason, state, wait = None, "", "done", 0
    try:
        chat = runner.chat(step["model"], transfer.reserve, transfer.observe)
        with registration_stream.track(transfer):
            result = execute(store, step, chat, legacy="agent" not in json.loads(item["input_versions"]))
        if step["stage"] == "standard" and not result["hits"]:
            state = "no_evidence"
        elif step["stage"] == "review":
            if "dictionary" in result:
                if not any(result[key] for key in ("standard", "nonstandard", "dictionary")):
                    state = "needs_review"
            elif result["errors"].keys() - ({"standard"} if not result["hits"] else set()):
                state = "needs_review"
    except registration_budget.ContextLimit:
        state, reason = "failed", "context_limit"
    except assist.ThinkingOnly:
        state, reason = "failed", "thinking_only"
    except assist.IncompleteReply:
        state, reason = "failed", "incomplete_reply"
    except HTTPException as exc:
        state, reason = "failed", "invalid_response" if exc.status_code == 422 else "model"
    except Exception:
        state, reason = "failed", "execution"
    changed_documents = False
    try:
        stamp = transfer.validate()
    except jobs.ChangedDocuments:
        stamp, changed_documents = None, True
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
        elif step["stage"] == "reconcile" and stamp != drafts._stamp(db, item["design"]):
            result, state, reason = None, "stale", "conflict"
        elif changed_documents:
            result, state, reason = None, "stale", "documents"
            db.execute("""UPDATE recommend_steps SET status='stale',reason='documents'
                          WHERE job=? AND group_id=? AND status='queued'""", (job, step["group_id"]))
            db.execute("UPDATE recommend_rows SET state='stale' WHERE job=? AND group_id=?", (job, step["group_id"]))
        elif not transfer.unchanged(db, stamp) or transfer.blocked == "stale":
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
        stop = state == "unknown_delivery" or reason in ("connection", "paused", "inputs")
        if stop and jobs.get(db, job)["status"] == "running":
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
        for _ in range(SLOTS):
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
            thread.join(timeout=STOP_SECONDS)
        if any(thread.is_alive() for thread in self.threads):
            return  # 아직 모델 응답을 기다리는 작업은 다음 시작의 recover가 대기열로 되돌린다
        if self.store.database.exists():
            with self.store.session(write=True) as db:
                recover(db)
