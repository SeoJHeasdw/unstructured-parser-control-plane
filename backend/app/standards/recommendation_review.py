"""묶음 간 후보 비교와 사람이 선택한 용어의 원천 반영·신청."""
from collections import defaultdict
import json
import re

from fastapi import HTTPException

from app.standards import assist, designs, naming, register, recommendation_jobs as jobs, recommendations as drafts
from app.standards import registration_metrics as metrics, registration_prompts as prompts
from app.standards.dictionary import TERM_ABBR, name_key, short_path, source_path
from app.standards.workflow import encode, now

FIELDS = ("name", "abbr", "domain", "definition", "english", "words")
CHANGED = "추천 판 또는 적용한 원천이 바뀌었습니다. 행 상세를 다시 확인하세요."
_ROWS = """SELECT f.line,f.group_id,f.state,f.payload AS frozen,s.generation,s.result,
                     c.candidate_revision,c.origin,c.number,c.applied_version,c.applied_digest,c.batch,
                     d.version,d.state AS live_state,d.payload AS live
              FROM recommend_rows f JOIN recommend_jobs j ON j.id=f.job
              LEFT JOIN recommend_choices c ON c.job=f.job AND c.line=f.line
              LEFT JOIN recommend_steps s ON s.job=f.job AND s.group_id=f.group_id AND s.line=f.line
                  AND s.stage='review' AND s.status='done' AND s.generation=({generation})
              LEFT JOIN design_rows d ON d.design=j.design AND d.line=f.line WHERE f.job=?"""


LATEST = "SELECT max(generation) FROM recommend_steps WHERE job=f.job AND group_id=f.group_id AND line=f.line"
ACCEPTED = _ROWS.format(generation=f"coalesce(c.generation,({LATEST}))")
REVIEWED = _ROWS.format(generation=LATEST)


def validated(db, job, record, revision, *, applied=False):
    if (not record or (not applied and record["state"] != "completed") or not record["result"] or record["batch"]):
        raise HTTPException(409, CHANGED)
    proposal = json.loads(record["result"])
    if jobs.candidate_revision(job, record["line"], record["generation"], proposal) != revision:
        raise HTTPException(409, CHANGED)
    jobs.verify_citations(db, job, record["group_id"], proposal)
    return proposal


def entry(record, row, candidate, revision, kind, number):
    fields = {key: candidate.get(key) or candidate.get("draft_fields", {}).get(key, "") for key in FIELDS}
    return {**fields, **{k: row.get(k, "") for k in ("system", "schema", "table", "column", "area")},
            "line": record["line"], "group_id": record["group_id"], "candidate_revision": revision,
            "origin": kind, "number": number, "applied_version": record["applied_version"],
            "estimates": list(candidate.get("draft_fields", {})), "basis": candidate.get("basis", ""),
            "origins": candidate.get("origins", {}),
            "citation": candidate.get("citation", ""), "compare": candidate.get("compare", [])}


def collect(db, job):
    entries, missing = [], []
    for record in db.execute(ACCEPTED + " ORDER BY f.line", (job,)):
        if record["batch"]:
            continue
        line = record["line"]
        row = json.loads(record["frozen"])
        if (not record["applied_version"] and record["state"] != "completed") or not record["result"]:
            missing.append({"line": line, "state": record["state"]})
            continue
        proposal = json.loads(record["result"])
        revision = jobs.candidate_revision(job, line, record["generation"], proposal)
        if record["applied_version"]:
            live = json.loads(record["live"] or "{}")
            if (record["applied_version"] != record["version"] or record["candidate_revision"] != revision
                    or record["applied_digest"] != drafts.digest(live)):
                missing.append({"line": line, "state": "stale"})
                continue
            entries.append(entry(record, row, live, revision, record["origin"], record["number"]))
        elif record["version"] != row["version"] or record["live_state"] not in register.OPEN:
            missing.append({"line": line, "state": "stale"})
        else:
            for kind in ("standard", "nonstandard", "dictionary"):
                for number, candidate in enumerate(proposal.get(kind, []), 1):
                    entries.append(entry(record, row, candidate, revision, kind, number))
    return entries, missing


def table_key(row):
    return tuple(name_key(row.get(k, "")) for k in ("system", "schema", "table", "area"))


def reasons(kind, members):
    def differs(key):
        return len({name_key(m.get(key, "")) for m in members}) > 1

    if kind == "source":
        return ["schema"] if differs("schema") else []
    if kind == "meaning":
        return ["different_names"] if differs("name") else []
    if kind == "abbr":
        return ["same_abbr"] if differs("name") else []
    issues = [k for k in ("abbr", "domain", "definition", "english", "words") if differs(k)]
    if len({table_key(m) for m in members}) > 1:
        issues.append("different_tables")
    return issues or ["duplicate"]


def conflicts(job, entries):
    buckets = defaultdict(list)
    for member in entries:
        for kind, value in (("name", member["name"]), ("abbr", member["abbr"]),
                            ("meaning", member["definition"]), ("source", short_path(designs.origin(member)))):
            if key := name_key(value):
                buckets[kind, key].append(member)
    for (kind, key), members in buckets.items():
        lines = sorted({m["line"] for m in members})
        if len(lines) < 2:
            continue
        issues = reasons(kind, members)
        if issues:
            yield {"id": drafts.digest([job, kind, key, members]), "kind": kind, "reasons": issues,
                   "lines": lines, "members": members}


def report(store, job, offset, limit):
    with store.session() as db:
        item = jobs.get(db, job)
        entries, missing = collect(db, job)
        reviews = {r["conflict"]: {"status": r["status"], "opinion": json.loads(r["result"] or "null")}
                   for r in db.execute("""SELECT c.conflict,s.status,s.result FROM recommend_conflict_reviews c
                                          JOIN recommend_steps s ON s.id=c.step WHERE c.job=?""", (job,))}
    model = json.loads(item["input_versions"])["model"]
    stale = set()
    for group_id in {c["group_id"] for c in entries}:
        try:
            jobs.check_inputs(store, item, model, group_id, lines=[])
        except (HTTPException, OSError):
            stale.add(group_id)
    if stale:
        lines = {c["line"] for c in entries if c["group_id"] in stale}
        missing.extend({"line": n, "state": "stale"} for n in sorted(lines))
        entries = [c for c in entries if c["group_id"] not in stale]
    groups = list(conflicts(job, entries))
    return {"job_revision": item["revision"], "total": len(groups), "candidates": len(entries),
            "missing": missing, "items": [{**g, "review": reviews.get(g["id"])} for g in groups[offset:offset+limit]]}


def prepare_choice(finish, candidate, body):
    changes = {key: v.strip() for key, v in body.values.model_dump(exclude_none=True).items()}
    name = re.sub(r"\s+", " ", changes.get("name", candidate["name"]))
    if not register.NAME.fullmatch(name) or not re.search("[가-힣]", name):
        raise HTTPException(422, "용어는 한글을 포함해 80자 이내로 입력하세요.")
    changed_name = name != candidate["name"]
    if changed_name:
        base = finish({"name": name, "definition": changes.get("definition", "")}, "nonstandard")
    else:
        base = candidate
    values = {key: base[key] for key in FIELDS}
    origins = dict(base["origins"])
    if changed_name:
        origins["name"] = origins["definition"] = "manual"
    if base.get("draft_fields") and body.accept_estimates:
        values.update(base["draft_fields"])
    for key in ("abbr", "domain", "english", "definition"):
        if key in changes and changes[key] != values[key]:
            values[key] = changes[key].upper() if key == "abbr" else changes[key]
            origins[key] = "manual"
    if not TERM_ABBR.fullmatch(values["abbr"]):
        raise HTTPException(422, "영문 약어를 직접 입력하거나 추천 추정값을 확인하세요.")
    if not values["definition"]:
        raise HTTPException(422, "용어 설명을 입력하세요.")
    quoted = "target" in candidate and not changed_name
    basis = "직접 수정" if changed_name else "AI 표준 용어 추천" if body.origin == "standard" else "AI 비표준 추천"
    if body.origin == "dictionary" and not changed_name:
        basis = candidate["basis"]
    return {**values, "origins": origins, "basis": basis, "reviewed": True,
            "manual": {k: values[k] for k in ("definition", "domain") if origins[k] == "manual"},
            "citation": candidate["citation"] if quoted else "", "target": candidate["target"] if quoted else None}


def remember(db, job, body, signature, response):
    db.execute("INSERT INTO recommend_commands VALUES(?,?,?,?)", (job, body.request_key, signature, encode(response)))
    return response


def blocked(row, lexicon):
    if naming.nonstandard(row["name"], lexicon) and name_key(row["name"]) not in lexicon.term_groups:
        return "표준 단어 승인 필요"
    if designs.state(row) != "reviewed":
        return "용어·약어·테이블 확인 필요"
    return ""


def choose(store, job, line, body):
    signature = drafts.digest(["choose", line, body.model_dump()])
    with store.session() as db:
        item = jobs.get(db, job)
        if saved := jobs.replay(db, job, body.request_key, signature):
            return saved
        row = db.execute(REVIEWED + " AND f.line=?", (job, line)).fetchone()
        if not row:
            raise HTTPException(404, "이 작업에 없는 행입니다.")
        proposal = validated(db, job, row, body.candidate_revision)
    options = proposal.get(body.origin, [])
    if body.number > len(options):
        raise HTTPException(422, "해당 종류의 후보 번호를 확인하세요.")
    model = json.loads(item["input_versions"])["model"]
    stamp = jobs.check_inputs(store, item, model, row["group_id"], line)
    values = prepare_choice(register.Finisher(store, respace=False), options[body.number-1], body)
    with store.session(write=True) as db:
        if saved := jobs.replay(db, job, body.request_key, signature):
            return saved
        current = db.execute(REVIEWED + " AND f.line=?", (job, line)).fetchone()
        validated(db, job, current, body.candidate_revision)
        design = item["design"]
        if (stamp[1] != drafts._stamp(db, design)[1] or body.version != current["version"]
                or body.version != (row["applied_version"] or json.loads(row["frozen"])["version"])):
            raise HTTPException(409, CHANGED)
        live = designs.checked(db, design, line, body.version)
        manual = designs.provenance(live)
        overwritten = {k: {"before": live.get(k, ""), "after": values[k]} for k in FIELDS
                       if manual.get(k) == "manual" and live.get(k, "") != values[k]}
        if overwritten and not body.confirm_replace:
            raise HTTPException(409, {"message": "직접 편집한 값의 교체를 확인하세요.", "differences": overwritten})
        live.update(values)
        live.pop("recommendation_context", None)
        live.pop("draft", None)
        designs.save(db, design, live)
        designs.bump(db, design)
        db.execute("""INSERT INTO recommend_choices(job,line,candidate_revision,generation,origin,number,
                      applied_version,applied_digest,applied_at) VALUES(?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(job,line) DO UPDATE SET candidate_revision=excluded.candidate_revision,
                      generation=excluded.generation,origin=excluded.origin,number=excluded.number,
                      applied_version=excluded.applied_version,applied_digest=excluded.applied_digest,
                      applied_at=excluded.applied_at""", (job, line, body.candidate_revision, current["generation"],
                                                         body.origin, body.number, body.version+1, drafts.digest(live), now()))
        jobs.event(db, job, "applied", {"line": line, "group_id": current["group_id"]})
        return remember(db, job, body, signature, {"line": line, "applied_version": body.version+1,
                                                 "candidate_revision": body.candidate_revision, "blocked": blocked(live, store.lexicon(db)), **values})


def check_merges(rows, confirmed):
    terms = defaultdict(list)
    paths = set()
    for row in rows:
        path = name_key(source_path(designs.origin(row)))
        if path in paths:
            raise HTTPException(409, "승인 원천 경로가 겹칩니다. 시스템·스키마·테이블·컬럼을 확인하세요.")
        paths.add(path)
        terms[name_key(row["name"])].append(row)
    required = []
    for group in terms.values():
        if len(group) < 2:
            continue
        if any(len({r[key] for r in group}) > 1 for key in FIELDS[1:]):
            raise HTTPException(409, "동명 용어의 약어·설명·규격·영문명·단어 조합이 다릅니다. 값을 확인하거나 따로 신청하세요.")
        if len({table_key(row) for row in group}) > 1:
            required.append(sorted(r["line"] for r in group))
    if sorted(required) != sorted(sorted(lines) for lines in confirmed):
        raise HTTPException(409, {"message": "다른 테이블의 동명 용어가 같은 의미인지 확인하세요.", "merge_groups": required})


def check_existing(db, confirmed, changes, groups):
    required = {}
    pending = set()
    for (payload,) in db.execute("""SELECT c.proposed FROM changes c JOIN batches b ON c.batch=b.id
                                   WHERE b.kind='terms' AND c.status='pending' AND c.action!='delete'"""):
        term = json.loads(payload)
        pending.add((name_key(term["name"]), term.get("abbr", ""), name_key(term.get("domain", ""))))
    for (_, name, prior, proposed, _), lines in zip(changes, groups, strict=True):
        if (name_key(name), proposed["abbr"], name_key(proposed.get("domain", ""))) in pending:
            raise HTTPException(409, "같은 용어가 이미 승인 대기 중입니다. 기존 신청을 확인하세요.")
        if prior:
            required.update({line: prior["line"] for line in lines})
    if required != confirmed:
        raise HTTPException(409, {"message": "기존 승인 용어에 반영할 행을 확인하세요.", "existing_terms": required})


def submit(store, job, body, address):
    if not body.author.strip() or len(body.lines) != len(set(body.lines)) or set(body.lines) != set(body.versions):
        raise HTTPException(422, "요청자와 중복 없는 신청 행, 각 행의 적용 후 판을 확인하세요.")
    signature = drafts.digest(["submit", body.model_dump()])
    with store.session() as db:
        item = jobs.get(db, job)
        if saved := jobs.replay(db, job, body.request_key, signature):
            return saved
        groups = defaultdict(list)
        for r in db.execute("""SELECT group_id,line FROM recommend_rows WHERE job=?
                               AND line IN (SELECT value FROM json_each(?))""", (job, encode(body.lines))):
            groups[r["group_id"]].append(r["line"])
    model = json.loads(item["input_versions"])["model"]
    stamps = {jobs.check_inputs(store, item, model, group, lines=lines) for group, lines in groups.items()}
    with store.session(write=True) as db:
        if saved := jobs.replay(db, job, body.request_key, signature):
            return saved
        info = designs.metadata(db, item["design"])
        if {stamp[1] for stamp in stamps} != {drafts._stamp(db, info["id"])[1]}:
            raise HTTPException(409, CHANGED)
        records = db.execute(ACCEPTED + " AND f.line IN (SELECT value FROM json_each(?)) ORDER BY f.line",
                             (job, encode(body.lines))).fetchall()
        if len(records) != len(body.lines):
            raise HTTPException(409, CHANGED)
        rows = []
        for record in records:
            if (record["state"] in ("running", "queued", "unknown_delivery", "stale")
                    or record["live_state"] != "reviewed" or record["version"] != body.versions[record["line"]]
                    or record["applied_version"] != record["version"]):
                raise HTTPException(409, CHANGED)
            validated(db, job, record, record["candidate_revision"], applied=True)
            live = json.loads(record["live"])
            if record["applied_digest"] != drafts.digest(live):
                raise HTTPException(409, CHANGED)
            rows.append(live)
        check_merges(rows, body.merge_groups)
        receipt = designs.enqueue_rows(store, db, info, rows, body, address,
                                       validate=lambda changes, lines: check_existing(db, body.existing_terms, changes, lines))
        db.executemany("UPDATE recommend_choices SET batch=? WHERE job=? AND line=?",
                       ((receipt["batch"], job, line) for line in body.lines))
        jobs.event(db, job, "submitted")
        return remember(db, job, body, signature, {**receipt, "rows": len(rows)})


def find_conflict(db, job, conflict):
    entries, _ = collect(db, job)
    group = next((g for g in conflicts(job, entries) if g["id"] == conflict), None)
    if not group:
        raise HTTPException(409, "충돌 대상이 바뀌었습니다. 통합 검토 목록을 다시 확인하세요.")
    if (set(group["reasons"]) <= {"duplicate", "schema"} or len(group["members"]) > 12):
        raise HTTPException(422, "의미 대조가 필요한 후보 12개 이내의 충돌만 추가 검토할 수 있습니다.")
    return group


def schedule(runner, job, conflict, body):
    store = runner.store
    signature = drafts.digest(["reconcile", conflict, body.model_dump()])
    with store.session() as db:
        item = jobs.get(db, job)
        if saved := jobs.replay(db, job, body.request_key, signature):
            return saved
        run = db.execute("SELECT model FROM recommend_runs WHERE job=?", (job,)).fetchone()
    if not run or runner.model(run[0]) != run[0]:
        raise HTTPException(409, "실행 당시 모델 설정을 확인하세요.")
    stamp = jobs.check_inputs(store, item, run[0])
    with store.session(write=True) as db:
        if saved := jobs.replay(db, job, body.request_key, signature):
            return saved
        current = jobs.get(db, job)
        if (current["status"] not in ("completed", "partial") or current["revision"] != body.job_revision
                or stamp != drafts._stamp(db, item["design"])):
            raise HTTPException(409, "작업 상태 또는 판을 확인하세요.")
        group = find_conflict(db, job, conflict)
        if db.execute("SELECT 1 FROM recommend_conflict_reviews WHERE job=? AND conflict=?", (job, conflict)).fetchone():
            raise HTTPException(409, "이미 검토를 요청한 충돌입니다.")
        generation = db.execute("SELECT count(*)+1 FROM recommend_conflict_reviews WHERE job=?", (job,)).fetchone()[0]
        step = db.execute("""INSERT INTO recommend_steps(job,group_id,line,stage,generation)
                             VALUES(?,?,0,'reconcile',?)""", (job, group["members"][0]["group_id"], generation)).lastrowid
        db.execute("INSERT INTO recommend_conflict_reviews VALUES(?,?,?)", (job, conflict, step))
        if body.budget:
            budget = {**json.loads(item["budget"]), **body.budget}
            db.execute("UPDATE recommend_jobs SET budget=? WHERE id=?", (encode(budget), job))
        jobs.transition(db, job, "queued")
        receipt = remember(db, job, body, signature, {**drafts._job(jobs.get(db, job)), "conflict": conflict})
    runner.wake()
    return receipt


def conflict_for_step(db, step):
    key = db.execute("SELECT conflict FROM recommend_conflict_reviews WHERE step=?", (step["id"],)).fetchone()[0]
    return find_conflict(db, step["job"], key)


def reconcile(store, step, chat):
    with store.session() as db:
        group = conflict_for_step(db, step)
    facts = [{"id": i, "name": c["name"], "abbr": c["abbr"], "domain": c["domain"], "definition": c["definition"]}
             for i, c in enumerate(group["members"], 1)]
    verdict = metrics.ask("reconcile", chat, prompts.RECONCILE, {"대조": facts})
    hits = [{"source": 0, "id": f["id"], "title": f["name"], "location": "후보 설명", "body": f["definition"]}
            for f in facts]
    citations = [assist.citation(c, hits) for c in assist.objects(verdict, "citations", 2)]
    note = assist.string(verdict.get("note"), 600)
    if not note or len({group["members"][c["id"]-1]["line"] for c in citations}) != 2:
        raise HTTPException(422, "두 후보의 설명 인용을 확인하지 못했습니다.")
    return {"note": note, "basis": "후보 설명 기반 AI 검토", "citations": citations}
