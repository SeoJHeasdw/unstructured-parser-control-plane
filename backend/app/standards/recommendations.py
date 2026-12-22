"""원천 매핑 목록에서 대량 추천의 대상과 입력 판을 고정한다."""
from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json

from fastapi import HTTPException

from app.standards import assist, designs, evidence, library, register, registration_agent
from app.standards import registration_budget, registration_prompts as prompts
from app.standards import works
from app.standards.workflow import encode, now

GROUP_SIZE = 100
GROUP_FIELDS = ("system", "schema", "table", "area")
INPUT_FIELDS = (*GROUP_FIELDS, "column", "datatype", "korean", "source_definition", "name", "abbr",
                "english", "domain", "definition", "candidates")
STALE = "원천 목록, 자료 또는 추천 조건이 바뀌었습니다. 최신 목록과 자료를 불러와 다시 미리보세요."


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _targets(db, design, body):
    if designs.metadata(db, design)["revision"] != body.revision:
        raise HTTPException(409, STALE)
    if (body.lines is None) == (body.filters is None) or body.lines == []:
        raise HTTPException(422, "선택 행 또는 필터 하나만 지정하세요.")
    if body.lines:
        sql = "r.design=? AND r.line IN (SELECT value FROM json_each(?))"
        params = [design, encode(body.lines)]
    else:
        sql, params = designs.where(design, **body.filters.model_dump())
    excluded = set(body.exclude_lines)
    counts = dict(matched=0, excluded=0, locked=0, retained=0, linked=0)
    targets = []
    for item in db.execute("SELECT r.line,r.version,r.state,r.payload FROM design_rows r WHERE " + sql + " ORDER BY r.line", params):
        counts["matched"] += 1
        line, version, state, raw = item
        if line in excluded:
            counts["excluded"] += 1
            continue
        if state not in register.OPEN:
            counts["locked"] += 1
            continue
        if state == "linked":
            counts["linked"] += 1
            if not body.include_linked:
                counts["retained"] += 1
                continue
        data = json.loads(raw)
        row = {k: data.get(k, "") for k in INPUT_FIELDS}
        row.update(line=line, version=version, state=state, candidates=data.get("candidates", []))
        targets.append(row)
    if (body.lines and counts["matched"] != len(set(body.lines))) or counts["excluded"] != len(excluded):
        raise HTTPException(422, "목록에 없는 행 또는 범위를 벗어난 제외 행을 확인하세요.")
    return counts, targets


def _linked(db, rows):
    identifiers = [[r["line"], r[k].strip().upper()] for r in rows for k in ("table", "column") if len(r[k].strip()) >= 4]
    return [dict(r) for r in db.execute("""
        SELECT k.source AS id,count(DISTINCT json_extract(j.value,'$[0]')) AS rows
        FROM json_each(?) j CROSS JOIN source_keys k ON k.token=json_extract(j.value,'$[1]')
        JOIN source_files f ON f.source=k.source GROUP BY k.source ORDER BY rows DESC,k.source""", (encode(identifiers),))]


class _ChangedFiles(Exception):
    pass


@contextmanager
def _read_inputs(store):
    try:
        with store.session() as db:
            yield db
    except _ChangedFiles as exc:
        library.refresh_changed(store, exc.args[0])
        raise HTTPException(409, "선택 문서 내용이 바뀌었습니다. 자료를 확인하고 대상을 다시 계산하세요.") from exc


def _documents(store, db, ids):
    versions = []
    changed = []
    places = library.places(store, ids, db)
    for source in ids:
        file = db.execute("""SELECT f.path,f.error,s.digest FROM source_files f JOIN sources s ON s.id=f.source
                             WHERE f.source=?""", (source,)).fetchone()
        if not file or source not in places:
            raise HTTPException(409, STALE)
        path = store.library / file["path"]
        content = hashlib.sha256(file["path"].encode() + b"\0")
        try:
            if not path.resolve().is_relative_to(store.library.resolve()):
                raise HTTPException(409, STALE)
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    content.update(block)
        except OSError as exc:
            raise HTTPException(409, STALE) from exc
        if content.hexdigest() != file["digest"]:
            changed.append(file["path"])
            continue
        index, count = evidence.index_version(db, source)
        versions.append(dict(id=source, digest=file["digest"], context=digest(places[source]),
                             index=index, passages=count, failed=bool(file["error"])))
    if changed:
        raise _ChangedFiles(changed)
    return versions


def _evidence(db, ids, rows):
    if not ids or not rows:
        return 0
    # 등록 작업의 부분 문자열 일치를 유지하며 선택 구간을 한 번만 읽는다.
    trie = {}
    for row in rows:
        for token in register.context_tokens(row):
            node = trie
            for char in token:
                node = node.setdefault(char, {})
            node.setdefault(None, []).append(row["line"])
    found = set()
    for (body,) in db.execute("""SELECT replace(lower(body),' ','') FROM passages
                                WHERE source IN (SELECT value FROM json_each(?))""", (encode(ids),)):
        for start, char in enumerate(body):
            node = trie.get(char)
            pos = start + 1
            while node and pos < len(body):
                node = node.get(body[pos])
                if node and None in node:
                    found.update(node.pop(None))
                    if len(found) == len(rows):
                        return len(found)
                pos += 1
    return len(found)


def _partition(rows):
    buckets = defaultdict(list)
    for row in rows:
        buckets[tuple(row[k] for k in GROUP_FIELDS)].append(row)
    groups = []
    row_budget = registration_budget.input_bytes() // 2
    for key, members in sorted(buckets.items()):
        count = used = 0
        for row in members:
            size = registration_budget.size(registration_agent.plan_row(row)) + 2
            if not count or count >= GROUP_SIZE or used + size > row_budget:
                groups.append(dict(zip(GROUP_FIELDS, key)))
                count = used = 0
            count += 1
            used += size
            row["group_id"] = len(groups)
    return groups


def search_revision(*, legacy=False):
    from app.standards.recommendation_context import RULES
    return digest([RULES, registration_agent.LEGACY_GROUP_PLAN if legacy else prompts.GROUP_PLAN])


def group_scopes(db, groups, ids, overrides):
    if any(n < 1 or n > len(groups) or not set(docs) <= set(ids) for n, docs in overrides.items()):
        raise HTTPException(422, "묶음 번호와 미리보기에서 선택한 자료 범위를 확인하세요.")
    tables = {g["table"].strip().upper() for g in groups if g["table"].strip()}
    areas = {g["area"].strip() for g in groups if g["area"].strip()}
    matches = defaultdict(set)
    domains = {}
    if ids:
        for source, domain in db.execute("SELECT id,domain FROM sources WHERE id IN (SELECT value FROM json_each(?))",
                                         (encode(ids),)):
            domains[source] = domain
        for source, token in db.execute("""SELECT source,token FROM source_keys WHERE source IN
                (SELECT value FROM json_each(?)) AND token IN (SELECT value FROM json_each(?))""",
                                        (encode(ids), encode(sorted(tables)))):
            matches[source].add(token)
    scopes = []
    for n, group in enumerate(groups, 1):
        table = group["table"].strip().upper()
        area = group["area"].strip()
        relevant = [i for i in ids if (not matches[i] or table in matches[i])
                    and (not area or domains.get(i) not in areas or domains[i] == area)]
        scopes.append({"group_id": n, **group, "documents": sorted(set(overrides.get(n, relevant)))})
    return scopes


def _scope(body, ids):
    return dict(revision=body.revision, filters=body.filters.model_dump() if body.filters else None,
                lines=sorted(set(body.lines or [])), exclude_lines=sorted(set(body.exclude_lines)),
                include_linked=body.include_linked, prompt=body.prompt, documents=ids)


def versions_for(store, db, documents, model, prompt, *, legacy=False, agent=prompts.VERSION):
    tasks = [register.LEGACY_STANDARD if legacy else register.STANDARD, register.NONSTANDARD, register.REVIEW]
    versions = dict(documents=documents, model=model, rules=1, group_size=GROUP_SIZE, prompt=digest(prompt),
                    dictionary={k: (store.read(k, db) or {}).get("fingerprint") for k in ("words", "terms", "domains")})
    if legacy:
        versions["templates"] = digest([assist.POLICY, assist.INSTRUCTIONS, registration_agent.PLAN, *tasks])
    else:
        versions["agent"] = agent
        if agent == prompts.COMBINED_VERSION:
            tasks = [prompts.COMBINED]
        elif agent >= 3:
            tasks.extend([register.SPACING, register.NEW_TERMS])
        versions["templates"] = digest([prompts.PREAMBLE, prompts.GUIDANCE, prompts.EXPRESSION_TEMPERATURE,
                                        prompts.GROUP_PLAN, prompts.RECONCILE, *tasks])
    return versions


def _snapshot(store, db, design, body, connection):
    counts, rows = _targets(db, design, body)
    linked = _linked(db, rows)
    ids = body.documents
    if ids is None:
        ids = [d["id"] for d in linked] if len(linked) <= register.DOCUMENTS else []
    ids = sorted(set(ids))
    if len(ids) > register.DOCUMENTS:
        raise HTTPException(422, "맥락 문서는 60개 이내로 다시 골라 주세요.")
    documents = _documents(store, db, ids)
    groups = _partition(rows)
    groups = group_scopes(db, groups, ids, body.group_documents)
    scope = _scope(body, ids)
    scope.update(group_digest=digest(groups), search_rules=search_revision(), input_bytes=registration_budget.input_bytes())
    versions = versions_for(store, db, documents, connection(), body.prompt,
                            agent=prompts.COMBINED_VERSION if body.compact else prompts.VERSION)
    if body.compact:
        scope["compact"] = True
    by_documents = defaultdict(list)
    for row in rows:
        by_documents[tuple(groups[row["group_id"]-1]["documents"])].append(row)
    evidence = sum(_evidence(db, selected, members) for selected, members in by_documents.items())
    requires_choice = body.documents is None and len(linked) > register.DOCUMENTS
    fingerprint = digest([design, scope, versions, rows, requires_choice])
    calls = len(rows) if body.compact else len(groups) + len(rows) * 2 + evidence
    estimate = dict(logical_calls_before_retries=calls, billing_tokens=None, currency_cost=None)
    summary = dict(**counts, revision=body.revision, target=len(rows), documents=ids, groups=len(groups),
                   group_size=GROUP_SIZE, without_evidence=len(rows)-evidence, with_evidence=evidence,
                   failed_documents=sum(d["failed"] for d in documents),
                   empty_documents=sum(not d["failed"] and not d["passages"] for d in documents),
                   scope_digest=fingerprint, estimate=estimate)
    if body.compact:
        summary["compact"] = True
    if body.connection or body.effort:
        summary.update(connection=body.connection, effort=body.effort)
    return summary, scope, versions, groups, rows, linked, requires_choice


def preview(store, design, body, connection):
    with _read_inputs(store) as db:
        summary, _, _, groups, _, linked, requires_choice = _snapshot(store, db, design, body, connection)
        return {**summary, "group_scopes": groups, "linked_documents": linked, "requires_document_choice": requires_choice}


def _job(item):
    return {**json.loads(item["summary"]), "id": item["id"], "design": item["design"], "created": item["created"],
            "status": item["status"], "job_revision": item["revision"]}


def _existing(db, key, signature):
    job = db.execute("SELECT * FROM recommend_jobs WHERE request_key=?", (key,)).fetchone()
    if job:
        if job["request_digest"] != signature:
            raise HTTPException(409, "이미 사용한 요청 키입니다. 대상과 지시를 다시 확인하세요.")
        return _job(job)


def _stamp(db, design):
    return (designs.metadata(db, design)["revision"],
            tuple(db.execute("SELECT version FROM updates WHERE topic IN ('sources','dictionary') ORDER BY topic").fetchall()))


def create(store, design, body, connection):
    request = body.model_dump()
    for field in ("connection", "effort", "compact"):
        if not request[field]:
            request.pop(field)
    if not request["author"]:
        request.pop("author")
    if not request["group_documents"]:
        request.pop("group_documents")
    signature = digest([design, request])
    with _read_inputs(store) as db:
        if job := _existing(db, body.request_key, signature):
            return job
        stamp = _stamp(db, design)
        summary, scope, versions, groups, rows, _, requires_choice = _snapshot(store, db, design, body, connection)
    if body.scope_digest != summary["scope_digest"]:
        raise HTTPException(409, STALE)
    if not rows:
        raise HTTPException(422, "추천 대상이 없습니다. 제외 행과 기존 매핑 유지 조건을 확인하세요.")
    if requires_choice:
        raise HTTPException(422, "연결 문서가 60개를 넘습니다. 사용할 문서를 직접 골라 주세요.")
    summary["author"] = body.author.strip()
    frozen = [(r["line"], r["group_id"], r["version"], digest(r), encode(r)) for r in rows]
    if versions["model"] != connection():
        raise HTTPException(409, STALE)
    with store.session(write=True) as db:
        if job := _existing(db, body.request_key, signature):
            return job
        if stamp != _stamp(db, design):
            raise HTTPException(409, STALE)
        job = db.execute("""INSERT INTO recommend_jobs(design,created,request_key,request_digest,scope,input_versions,budget,summary)
                            VALUES(?,?,?,?,?,?,?,?)""", (design, now(), body.request_key, signature, encode(scope),
                                                          encode(versions), encode(body.budget), encode(summary))).lastrowid
        db.executemany("INSERT INTO recommend_groups(job,group_id,scope,documents) VALUES(?,?,?,?)",
                       ((job, g["group_id"], encode({k: g[k] for k in GROUP_FIELDS}), encode(g["documents"])) for g in groups))
        db.executemany("""INSERT INTO recommend_rows(job,line,group_id,source_version,input_digest,payload)
                          VALUES(?,?,?,?,?,?)""", ((job, *row) for row in frozen))
        return _existing(db, body.request_key, signature)


def recent(store, design, closed=False):
    with store.session() as db:
        designs.metadata(db, design)
        names = works.names(db, "recommendation")
        return [{**_job(r), "name": names.get(r["id"], "")} for r in db.execute(
            f"""SELECT * FROM recommend_jobs WHERE design=? AND (id IN ({works.CLOSED}'recommendation'))=?
                ORDER BY id DESC LIMIT 20""", (design, int(closed)))]


def page(store, job, after_line, limit):
    with store.session() as db:
        if not db.execute("SELECT 1 FROM recommend_jobs WHERE id=?", (job,)).fetchone():
            raise HTTPException(404, "대량 추천 작업을 찾지 못했습니다.")
        rows = db.execute("""SELECT f.payload,f.state,c.applied_version,c.batch
                             FROM recommend_rows f LEFT JOIN recommend_choices c ON c.job=f.job AND c.line=f.line
                             WHERE f.job=? AND f.line>? ORDER BY f.line LIMIT ?""", (job, after_line, limit))
        return {"rows": [{**json.loads(r[0]), "execution_state": r[1], "applied_version": r[2], "batch": r[3]}
                         for r in rows]}
