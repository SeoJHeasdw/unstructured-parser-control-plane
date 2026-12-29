"""대량 작업의 행 요약, 근거 대조와 추가 지시 미리보기."""
import json
import re

from fastapi import HTTPException

from app.standards import register, recommendation_jobs as jobs, recommendation_review as review, recommendations as drafts
from app.standards.dictionary import name_key
from app.standards.workflow import encode


def changed_groups(store, item):
    if item["status"] == "draft":
        return set()
    model = json.loads(item["input_versions"])["model"]
    try:
        jobs.check_inputs(store, item, model, lines=[])
        return set()
    except (HTTPException, OSError):
        changed = set()
        with store.session() as db:
            groups = jobs.groups_for(db, item["id"])
        for group in groups:
            try:
                jobs.check_inputs(store, item, model, group["group_id"], lines=[])
            except (HTTPException, OSError):
                changed.add(group["group_id"])
        return changed


def board(store, job, mode, offset, limit):
    with store.session() as db:
        item = jobs.get(db, job)
    changed = changed_groups(store, item)
    with store.session() as db:
        lexicon = store.lexicon(db)
        duplicate = set()
        if mode == "duplicate":
            entries, _ = review.collect(db, job)
            for conflict in review.conflicts(job, [e for e in entries if e["group_id"] not in changed]):
                duplicate.update(conflict["lines"])
        rows, total = [], 0
        sql = review.REVIEWED + " ORDER BY f.line"
        args = [job]
        if mode == "all":
            sql += " LIMIT ? OFFSET ?"
            args.extend([limit, offset])
            total = json.loads(item["summary"])["target"]
        for rec in db.execute(sql, args):
            row = json.loads(rec["frozen"])
            live = json.loads(rec["live"] or "{}")
            applied = rec["applied_version"]
            state = rec["state"]
            if not rec["batch"] and (rec["group_id"] in changed or rec["version"] != (applied or row["version"])
                    or (applied and rec["applied_digest"] != drafts.digest(live))
                    or (not applied and rec["live_state"] != row["state"])):
                state = "stale"
            proposal = json.loads(rec["result"]) if state == "completed" and rec["result"] else {}
            reason = ""
            if applied and rec["live_state"] in register.OPEN:
                if rec["batch"] and rec["live_state"] == "rejected":
                    reason = "반려"
                elif state == "stale" or rec["batch"]:
                    reason = "판 변경"
                else:
                    reason = review.blocked(live, lexicon)
            ready = bool(applied and not reason and rec["live_state"] == "reviewed" and not rec["batch"] and state not in ("queued", "running", "unknown_delivery", "stale"))
            if mode != "all" and not {
                "completed": state == "completed", "unsupported": proposal and not proposal["standard"] and not any("target" in c for c in proposal["nonstandard"]),
                "duplicate": row["line"] in duplicate, "stale": state == "stale", "applied": ready,
                "failed": state in ("failed", "needs_review", "unknown_delivery"),
            }[mode]:
                continue
            if mode != "all":
                total += 1
            if mode == "all" or offset < total <= offset+limit:
                selected = None
                if applied and rec["applied_digest"] == drafts.digest(live):
                    selected = {k: live.get(k, "") for k in (*review.FIELDS, "basis", "citation")}
                rows.append({**{k: row[k] for k in ("line", "group_id", "system", "schema", "table", "column", "name")},
                             "execution_state": state, "applied_version": applied, "selected": selected,
                             "batch": rec["batch"], "ready": ready, "blocked": reason, "design": item["design"],
                             **{k: [c["name"] for c in proposal.get(k, [])] for k in ("standard", "nonstandard")},
                             "dictionary": [c["name"] for c in proposal.get("dictionary", []) if c.get("basis") != "단어 조합"],
                             "composed": [c["name"] for c in proposal.get("dictionary", []) if c.get("basis") == "단어 조합"]})
    return {"total": total, "rows": rows}


def clarify(text):
    return {"action": "clarify", "message": text}


def targets(db, job, message, lines):
    numbers = re.findall(r"(?<![\w.])(\d{1,10})\s*(행|번)", message)
    mentioned = {int(n) for n, _ in numbers}
    if lines or mentioned:
        selected = set(lines) or mentioned
        if mentioned and mentioned != selected:
            return []
        if not lines and any(unit == "번" for _, unit in numbers):
            ordered = [r[0] for r in db.execute("SELECT line FROM recommend_rows WHERE job=? ORDER BY line", (job,))]
            if any(unit == "번" and 0 < int(n) <= len(ordered) and ordered[int(n)-1] != int(n) for n, unit in numbers):
                return []
        records = db.execute(review.REVIEWED + " AND f.line IN (SELECT value FROM json_each(?)) ORDER BY f.line",
                             (job, encode(sorted(selected)))).fetchall()
        return records if len(records) == len(selected) else []
    else:
        concept = re.match(r"(.+?)(?:은|는|을|를)\s+", message)
        if not concept:
            return []
        term = name_key(concept[1])
        selected = []
        for r in db.execute(review.REVIEWED + " ORDER BY f.line", (job,)):
            row = json.loads(r["frozen"])
            result = json.loads(r["result"] or "{}")
            values = [row[k] for k in ("name", "column", "korean")]
            values.extend(c["name"] for k in ("standard", "nonstandard", "dictionary") for c in result.get(k, []))
            if r["applied_version"]:
                values.append(json.loads(r["live"] or "{}").get("name", ""))
            if term and term in map(name_key, values):
                selected.append(r)
        return selected


def identity(rec):
    row = json.loads(rec["frozen"])
    return {"line": rec["line"], "path": ".".join(row[k] for k in ("system", "schema", "table", "column") if row[k]),
            "applied_version": rec["applied_version"]}


def plan(item, records, message):
    if item["status"] not in ("completed", "partial", "running") or any(
            r["batch"] or r["state"] not in ("completed", "needs_review", "failed") for r in records):
        return clarify("신청 전이며 처리가 끝난 행을 골라 주세요. 중지된 작업은 먼저 재개하거나 해당 단계를 재시도하세요.")
    rows = [identity(r) for r in records]
    fingerprint = [(r["line"], r["version"], r["generation"], r["state"], r["applied_version"]) for r in records]
    return {"action": "suggest", "rows": rows, "message": "추가 지시를 보낼 원천을 확인하세요. 적용한 값은 유지됩니다.",
            "job_revision": item["revision"], "estimate": len(rows) * (1 if json.loads(item["scope"]).get("compact") else 3),
            "scope_digest": drafts.digest([item["id"], item["revision"], fingerprint, message])}


def comparison(rows):
    if len(rows) == 1:
        cited = any(c.get("citation") for kind in ("standard", "nonstandard") for c in rows[0][kind])
        return "아래는 검증한 인용과 추천 당시의 AI 의견입니다." if cited else "업무 자료에서 확인한 인용이 없습니다."
    differences = []
    for kind, title in (("standard", "표준 용어 추천"), ("nonstandard", "비표준 용어 추천"), ("dictionary", "사전 일치")):
        for key, label in (("name", "명칭"), ("definition", "설명"), ("domain", "도메인"), ("abbr", "약어")):
            if len({tuple(sorted(c.get(key, "") for c in r[kind])) for r in rows}) > 1:
                differences.append(title + " " + label)
    if len({tuple(c.get("citation", "") for kind in ("standard", "nonstandard") for c in r[kind]) for r in rows}) > 1:
        differences.append("인용 근거")
    if not differences:
        return "후보 이름·설명·도메인·약어와 인용이 같습니다. 원천별 의미는 직접 확인하세요."
    return "원천별로 " + ", ".join(differences) + " 항목이 다릅니다. 아래 근거와 AI 의견을 확인하세요."


def message(store, job, body):
    text = body.message.strip()
    with store.session() as db:
        item = jobs.get(db, job)
        if "중복" in text and ("보여" in text or "만" in text):
            return {"action": "filter", "filter": "duplicate", "message": "용어명·영문명·약어·설명·원천이 겹치는 행을 표시합니다."}
        records = targets(db, job, text, body.lines)
    if not records or not text:
        return clarify("작업표의 원천 행 번호를 ‘86행, 87행’처럼 적거나 대상 행을 체크하세요. 화면 순번은 사용하지 않습니다.")
    if re.search(r"왜|이유|차이|달라|다른|비교|근거|설명해|[?？]$", text) and not re.search(r"다시\s*추천|재추천", text):
        if len(records) > 12:
            return clarify("비교할 행을 12개 이내로 좁혀 주세요.")
        rows = []
        for record in records:
            result = jobs.checked_proposal(store, job, record["line"])
            rows.append({**identity(record), "review": result.get("review", ""),
                         **{k: result.get(k, []) for k in ("standard", "nonstandard", "dictionary")}})
        return {"action": "answer", "rows": rows, "message": comparison(rows)}
    return plan(item, records, text)


def resuggest(runner, job, body):
    store = runner.store
    signature = drafts.digest(["resuggest", body.model_dump()])
    with store.session() as db:
        if saved := jobs.replay(db, job, body.request_key, signature):
            return saved
        item = jobs.get(db, job)
        run = db.execute("SELECT model FROM recommend_runs WHERE job=?", (job,)).fetchone()
    if not run or runner.model(run[0]) != run[0]:
        raise HTTPException(409, "실행 당시 모델 설정을 확인하세요.")
    with store.session() as db:
        groups = [r[0] for r in db.execute("""SELECT DISTINCT group_id FROM recommend_rows
            WHERE job=? AND line IN (SELECT value FROM json_each(?))""", (job, encode(body.lines)))]
    stamps = {jobs.check_inputs(store, item, run[0], group, lines=body.lines) for group in groups}
    text = body.message.strip()
    with store.session(write=True) as db:
        if saved := jobs.replay(db, job, body.request_key, signature):
            return saved
        item = jobs.get(db, job)
        records = targets(db, job, text, body.lines)
        preview = plan(item, records, text)
        if (not text or not records or preview.get("scope_digest") != body.scope_digest
                or item["revision"] != body.job_revision or stamps != {drafts._stamp(db, item["design"])}):
            raise HTTPException(409, "대상이나 판이 바뀌었습니다. 추가 지시를 다시 확인하세요.")
        for r in records:
            line, group = r["line"], r["group_id"]
            generation = db.execute("""SELECT max(generation)+1 FROM recommend_steps
                WHERE job=? AND group_id=? AND line=?""", (job, group, line)).fetchone()[0]
            if not generation:
                raise HTTPException(409, "묶음 계획부터 재시도하세요.")
            db.execute("INSERT INTO recommend_instructions VALUES(?,?,?,?)", (job, line, generation, text))
            stage = "review" if json.loads(item["scope"]).get("compact") else "standard"
            db.execute("""INSERT INTO recommend_steps(job,group_id,line,stage,generation)
                VALUES(?,?,?,?,?)""", (job, group, line, stage, generation))
            db.execute("UPDATE recommend_rows SET state='queued' WHERE job=? AND line=?", (job, line))
            jobs.event(db, job, "resuggest", {"line": line, "group_id": group})
        if body.budget:
            budget = {**json.loads(item["budget"]), **body.budget}
            db.execute("UPDATE recommend_jobs SET budget=? WHERE id=?", (encode(budget), job))
        if item["status"] == "running":
            db.execute("UPDATE recommend_jobs SET revision=revision+1 WHERE id=?", (job,))
        else:
            jobs.transition(db, job, "queued")
        response = review.remember(db, job, body, signature, drafts._job(jobs.get(db, job)))
    runner.wake()
    return response
