"""모델링팀의 원천 마스터(원천 컬럼 한 목록)와 용어별 신청. 행은 시스템·테이블·컬럼으로 알아본다."""
from collections import defaultdict
import hashlib
import json
import re
from types import SimpleNamespace

from fastapi import HTTPException

from app.standards import column_filters, columns, links, naming, workflow
from app.standards.dictionary import (FORMATS, TERM_ABBR, TERM_VALUES, Term, differing, exceeds, is_deleted, domain_code, domain_label, make_source, merge_sources, name_key,
                                      source_path, source_problem, to_dict)
from app.standards.workflow import encode

PAGE = 100
EDITABLE = {"name", "abbr", "definition", "domain", "system", "table"}
LOCKED = {"approved", "pending", "deleted"}
MASTER = "원천 마스터"
LINKED = "원천 매핑 일치"
STATES = {"missing": "입력 필요", "ready": "사전으로 채움", "ai": "AI 초안", "reviewed": "검토 완료", "linked": "이미 매핑됨",
          "pending": "승인 대기", "rejected": "반려", "approved": "승인 완료", "deleted": "삭제"}
TEMPLATE = {"add": ("원천 시스템", "원천 테이블", "원천 컬럼", "자료형", "기존 한글명", "기존 설명"),
            "remove": ("원천 시스템", "원천 테이블", "원천 컬럼")}


def metadata(db, design):
    item = db.execute("SELECT * FROM designs WHERE id=?", (design,)).fetchone()
    if not item:
        raise HTTPException(404, "공유 작업표를 찾지 못했습니다.")
    return dict(item)


def listing(store):
    with store.session() as db:
        return [dict(r) for r in db.execute("SELECT * FROM designs ORDER BY id DESC")]


def origin(row):
    return make_source(row.get("system", ""), row.get("table", ""), row.get("column", ""))


def state(row):
    if row.get("deleted") == "Y":
        return "deleted"
    if row.get("draft"):
        return "ai"
    if not row["name"] or not TERM_ABBR.fullmatch(row["abbr"]) or not row.get("table"):
        return "missing"
    if row.get("reviewed"):
        return "reviewed"
    return "linked" if row["basis"] == LINKED else "ready"


def fields(row):
    return encode(row), columns.search_text(row), row.get("system", ""), row.get("table", ""), state(row)


def matching_domain(choices, datatype):
    if len(choices) == 1:
        return domain_label(choices[0])
    match = re.fullmatch(r"([A-Z0-9]+)(?:\((\d+(?:,\d+)?)\))?", name_key(datatype))
    if not match:
        return ""
    compatible = [domain_label(d) for d in choices if (code := domain_code(d))
                  and match[1] in FORMATS[code[0]][1] and (match[2] or "") == code[1]]
    return compatible[0] if len(compatible) == 1 else ""


def provenance(row):
    if "origins" in row:
        return row["origins"]
    if row.get("reviewed"):
        return {k: "manual" for k in row.get("manual", {})}
    exact = row.get("basis") in {LINKED, "용어 영문명 일치", "표준 용어"}
    result = {}
    if row.get("abbr") and (exact or row.get("basis") == "단어 조합"):
        result["name"] = result["abbr"] = "term" if exact else "words"
    if row.get("words"):
        result["words"] = "words"
    if row.get("domain") and not row.get("source_domain"):
        result["domain"] = "dictionary" if exact else "domain"
    if exact and row.get("definition") and row["definition"] != row.get("source_definition"):
        result["definition"] = "term"
    return result


class Recommendations:
    def __init__(self, book, lexicon):
        self.book = book
        self.lexicon = lexicon
        self.domains = defaultdict(list)
        self.cache = {}
        for domain in book.domains.values():
            self.domains[name_key(domain["name"])].append(domain)

    def analyze(self, column, korean, system="", table=""):
        result = columns.analyze(self.lexicon, column, korean, system, table)
        if result["basis"] in (LINKED, "원천 매핑 중복", "동명 용어 · 원천 확인 필요"):
            return result
        names = {name: naming.spaced_name(name, self.lexicon, column) for name in {result["name"], *result["candidates"]}}
        result["name"] = names[result["name"]]
        result["candidates"] = list(dict.fromkeys(names[name] for name in result["candidates"]))
        return result

    def complete(self, row):
        matches = self.lexicon.at_source(origin(row))
        term = matches[0] if len(matches) == 1 and name_key(matches[0].name) == name_key(row["name"]) else None
        term = term or self.lexicon.terms_by_name.get(name_key(row["name"]))
        key = (row["name"], term.line if term else None, row.get("datatype", ""))
        if key not in self.cache:
            parts = self.book.parts({"name": row["name"], "words": term.words if term else ""}) if row["name"] else []
            choices = self.domains.get(name_key(parts[-1]), []) if parts else []
            self.cache[key] = ("+".join(parts), matching_domain(choices, key[2]),
                               links.computed(self.book.words, parts, "english"))
        words, domain, english = self.cache[key]
        row["words"] = words
        row["english"] = (term.english if term else "") or english
        row["domain"] = row.get("domain") or (term.domain if term else "") or domain
        row["definition"] = (term.description if term else "") or row.get("definition", "")
        origins = row["origins"] = {}
        if term or (row["abbr"] and words):
            origins["name"] = "term" if term else "words"
        if row["abbr"]:
            origins["abbr"] = "term" if term and term.abbr else "words"
        if words:
            origins["words"] = "term" if term and term.words else "words"
        if row["english"]:
            origins["english"] = "term" if term and term.english else "words"
        if row["domain"] and not row.get("source_domain"):
            origins["domain"] = "term" if term and term.domain else "domain"
        if term and term.description:
            origins["definition"] = "term"


def prepare(store, db, body, rows):
    """붙여 넣은 원천 컬럼을 사전으로 채운다(용어·약어·도메인). 표본 값은 돌려주기만 하고 저장하지 않는다."""
    lexicon = store.lexicon(db)
    rules = Recommendations(links.catalog(store, db), lexicon)
    for row in rows:
        row["system"] = row.get("system") or body.system.strip()
        row["table"] = row.get("table") or body.table.strip()
    results, samples = {}, {}
    for row in rows:
        sample = row.pop("sample", "")
        if sample:
            samples[row["line"]] = sample
        if body.area:
            row["area"] = body.area
        for key in ("definition", "domain"):
            if row.get(key):
                row["source_" + key] = row[key]
        path = name_key(source_path(origin(row)))
        key = row["column"], row["korean"], bool(row["table"]), path if path in lexicon.by_source else ""
        if key not in results:
            results[key] = rules.analyze(row["column"], row["korean"], row["system"], row["table"])
        row.update(results[key])
        rules.complete(row)
    return samples


def create(store, body, rows):
    if not rows:
        raise HTTPException(422, "원천 컬럼이 없습니다. 열과 머리글을 확인해 주세요.")
    with store.session(write=True) as db:
        samples = prepare(store, db, body, rows)
        if body.source and not db.execute("SELECT 1 FROM sources WHERE id=? AND domain=?", (body.source, body.area)).fetchone():
            raise HTTPException(409, "업무 자료의 영역이 변경됐습니다. 자료를 다시 선택하세요.")
        design = db.execute("INSERT INTO designs(label,area,source,created,total) VALUES(?,?,?,?,?)",
                            (body.label.strip() or "원천 컬럼", body.area, body.source, workflow.now(), len(rows))).lastrowid
        db.executemany("INSERT INTO design_rows(design,line,payload,search,system,tbl,state) VALUES(?,?,?,?,?,?,?)",
                       ((design, r["line"], *fields(r)) for r in rows))
    return {**page(store, design), "samples": samples}


def shown(key):
    """작업표가 셀에 보이는 값. AI 초안이 있으면 초안 값."""
    stored = f"json_extract(r.payload,'$.{key}')"
    if key in DRAFTED:
        return f"CASE WHEN json_extract(r.payload,'$.draft') IS NOT NULL THEN json_extract(r.payload,'$.draft.{key}') ELSE {stored} END"
    return stored


DRAFTED = {"name", "definition", "abbr", "domain", "words", "basis"}
COLUMNS = {key: shown(key) for key in ("column", "name", "definition", "abbr", "domain", "words", "basis", "english",
                                      "datatype", "korean")}
COLUMNS |= {"line": "r.line", "state": "r.state", "system": "r.system", "table": "r.tbl"}


def where(design, q="", state="", system="", table="", column_filter="", facet="", empty=False):
    """삭제(DEL_YN=Y)한 행은 상태 'deleted'로 고를 때만 보인다. empty는 용어가 빈 행만."""
    criteria = column_filters.read(column_filter, COLUMNS, facet)
    criteria.pop(facet, None)
    sql, params = "r.design=?", [design]
    if state != "deleted":
        sql += " AND r.state!='deleted'"
    if empty:
        sql += " AND coalesce(json_extract(r.payload,'$.name'),'')=''"
    for field, value in (("state", state), ("system", system), ("tbl", table)):
        if value:
            sql += f" AND r.{field}=?"
            params.append(value)
    for word in q.casefold().split():
        sql += " AND instr(r.search,?)>0"
        params.append(word)
    parts, values = column_filters.conditions(criteria, COLUMNS)
    return " AND ".join([sql, *parts]), params + values


def unpack(item):
    row = json.loads(item["payload"])
    return {**row, "origins": provenance(row), "version": item["version"], "state": item["state"],
            "batch": item["batch"], "note": item["note"]}


SELECT = """SELECT r.*,c.batch,c.note FROM design_rows r LEFT JOIN changes c ON c.id=r.change_id WHERE """


def page(store, design, offset=0, limit=PAGE, facet="", value_q="", ready_only=False, **filters):
    sql, params = where(design, facet=facet, **filters)
    if ready_only:
        sql += " AND r.state IN ('ready','reviewed')"
    with store.session() as db:
        info = metadata(db, design)
        if facet:
            return column_filters.sql_options(db, COLUMNS[facet], f" FROM design_rows r WHERE {sql}", params, value_q)
        system = filters.get("system") or ""
        rule = column_filters.read(filters.get("column_filter"), COLUMNS).get("system")

        def included(value):
            return (not system or system == value) and (not rule or column_filters.matches(
                value, {"system": str}, {"system": rule}))

        counts, systems = defaultdict(int), defaultdict(int)
        for value, status, size in db.execute("""SELECT system,state,count(*) FROM design_rows
                                                 WHERE design=? GROUP BY system,state""", (design,)):
            if status != "deleted":
                systems[value] += size
            if included(value):
                counts[status] += size
        empty = sum(size for value, size in db.execute("""SELECT system,count(*) FROM design_rows
                    WHERE design=? AND state!='deleted' AND coalesce(json_extract(payload,'$.name'),'')=''
                    GROUP BY system""", (design,)) if included(value))
        matched, ready, available = db.execute(
            "SELECT count(*),sum(r.state IN ('ready','reviewed')),sum(r.state NOT IN ('linked','pending','approved','deleted')) "
            "FROM design_rows r WHERE " + sql, params).fetchone()
        rows = db.execute(SELECT + sql + " ORDER BY r.line LIMIT ? OFFSET ?", (*params, limit, offset))
        return {"design": info, "matched": matched, "ready": ready or 0, "available": available or 0, "counts": counts, "systems": systems, "empty": empty,
                "rows": [unpack(item) for item in rows]}


def checked(db, design, line, version):
    item = db.execute("SELECT * FROM design_rows WHERE design=? AND line=?", (design, line)).fetchone()
    if not item or item["version"] != version or item["state"] in LOCKED:
        raise HTTPException(409, f"{line}행이 바뀌었거나 이미 신청됐습니다. 최신 값을 확인해 주세요.")
    return json.loads(item["payload"])


def save(db, design, row):
    db.execute("""UPDATE design_rows SET version=version+1,payload=?,search=?,system=?,tbl=?,state=?,change_id=NULL
                  WHERE design=? AND line=?""", (*fields(row), design, row["line"]))


def bump(db, design):
    db.execute("UPDATE designs SET revision=revision+1 WHERE id=?", (design,))
    return metadata(db, design)


def rename(row, name, rules):
    row.pop("recommendation_context", None)
    row.pop("described", None)
    row.update(name=name, domain=row.get("source_domain", ""),
               definition=row.get("source_definition", ""), citation="", target=None)
    row["abbr"] = columns.resolve(rules.lexicon, row["name"])["abbr"]
    rules.complete(row)
    row.update(row.get("manual", {}))
    row["origins"].update({k: "manual" for k in row.get("manual", {})})
    row.pop("manual_column", None)


def edit(store, design, edits):
    with store.session(write=True) as db:
        lexicon = store.lexicon(db)
        info = metadata(db, design)
        moved = set()
        rules = Recommendations(links.catalog(store, db), lexicon)
        for patch in edits:
            row = checked(db, design, patch.line, patch.version)
            row["origins"] = provenance(row)
            values = {k: v.strip() for k, v in patch.values.items()}
            if not values.keys() <= EDITABLE or any(len(v) > (4000 if k == "definition" else 200) for k, v in values.items()):
                raise HTTPException(422, f"{patch.line}행의 수정 항목과 글자 수를 확인해 주세요.")
            if patch.accept:
                draft = row.get("draft")
                if not draft:
                    raise HTTPException(409, "적용할 AI 초안이 없습니다.")
                row.update(citation="", target=None)
                row.update(draft)
                row["english"] = ""
                row["origins"] = {k: "ai" for k in draft if draft[k]}
            elif not values:
                raise HTTPException(422, "수정할 셀이 없습니다.")
            if "name" in values and values["name"] != row["name"]:
                rename(row, values["name"], rules)
            if "abbr" in values:
                values["abbr"] = values["abbr"].upper()
            previous = origin_key(row)
            row.update(values)
            if previous != origin_key(row):
                if source_problem(origin(row)):
                    raise HTTPException(422, f"{patch.line}행의 원천 시스템·테이블을 확인하세요.")
                moved.add(patch.line)
                db.execute("""DELETE FROM registration_rows WHERE line=? AND registration IN
                              (SELECT id FROM registrations WHERE design=?)""", (patch.line, design))
                for key in ("citation", "target", "described", "recommendation_context"):
                    row.pop(key, None)
            row["origins"].update({k: "ai" if patch.inference else "manual" for k in values})
            row["reviewed"] = True
            if not patch.accept:
                for key in ("definition", "domain"):
                    if key in values and not (patch.target or patch.inference):
                        row.setdefault("manual", {})[key] = values[key]
                if not row["basis"].startswith("AI") or "name" in values:
                    row["basis"] = "직접 수정"
                if patch.clear_target:
                    row.update(citation="", target=None)
                if patch.target:
                    target = patch.target
                    hit = db.execute("""SELECT s.title,p.location,p.body FROM sources s JOIN passages p ON s.id=p.source
                        WHERE p.id=? AND s.id=? AND s.domain=?""",
                        (target.passage, target.source, row.get("area") or info["area"])).fetchone()
                    if not hit or (target.quote and target.quote not in hit["body"]):
                        raise HTTPException(409, "원문을 확인할 수 없습니다. 자료를 다시 선택하세요.")
                    row["target"] = {**target.model_dump(), "token": row["column"]}
                    row["citation"] = f'{hit["title"]} · {hit["location"]} {target.quote}'.strip()
                elif patch.inference:
                    row.update(basis=patch.inference, citation="", target=None)
            row.pop("draft", None)
            save(db, design, row)
        if moved:
            seen = {}
            for line, payload in db.execute("SELECT line,payload FROM design_rows WHERE design=?", (design,)):
                key = origin_key(json.loads(payload))
                if key in seen and (line in moved or seen[key] in moved):
                    raise HTTPException(409, f"{seen[key]}행과 {line}행의 원천이 같습니다. 삭제 행도 확인해 주세요.")
                seen[key] = line
        return bump(db, design)


def targets(store, design, **filters):
    sql, params = where(design, **filters)
    with store.session() as db:
        return [dict(r) for r in db.execute("SELECT line,version FROM design_rows r WHERE " + sql +
            " AND state IN ('ready','missing','rejected') AND coalesce(json_extract(payload,'$.reviewed'),0)=0"
            " AND (json_extract(payload,'$.name')='' OR json_extract(payload,'$.abbr')='' OR json_extract(payload,'$.definition')='')"
            " ORDER BY line", params)]


def suggest(store, design, body, chat):
    with store.session() as db:
        sheet = metadata(db, design)
        row = checked(db, design, body.line, body.version)
    args = SimpleNamespace(column=row["column"], korean=row["name"], table=row["table"], system=row["system"],
                           sample=body.sample, datatype=row["datatype"], domain=sheet["area"], source=sheet["source"],
                           hint="", generate=True, allow_inference=body.allow_inference, allow_name=body.allow_name)
    result = columns.advise(store, args, chat)
    proposal = result["suggestion"]
    draft = {k: proposal[k] for k in ("name", "abbr", "definition", "reason")}
    draft["basis"] = proposal["inference"] or "AI 원문 인용"
    if not draft["definition"] and name_key(row["name"]) == name_key(draft["name"]):
        draft["definition"] = row["definition"]
    proof = next((h for h in result["hits"] if h["id"] == proposal["id"]), None)
    if proof:
        draft["target"] = {"source": proof["source"], "passage": proof["id"], "quote": proposal["quote"], "token": row["column"]}
        draft["citation"] = f'{proof["title"]} · {proof["location"]} “{proposal["quote"]}”'
    lexicon = store.lexicon()
    with store.session(write=True) as db:
        current = checked(db, design, body.line, body.version)
        candidate = {**current, **draft, "domain": current.get("source_domain", "")}
        Recommendations(links.catalog(store, db), lexicon).complete(candidate)
        current["draft"] = {**draft, "words": candidate["words"], "domain": candidate["domain"]}
        save(db, design, current)
        return bump(db, design)


def export_rows(store, design):
    with store.session() as db:
        info = metadata(db, design)
        rows = [unpack(r) for r in db.execute(SELECT + "r.design=? ORDER BY r.line", (design,))]
    return info["label"], [(MASTER, ["행", "업무 영역", "원천 시스템", "원천 테이블", "원천 컬럼",
                       "자료형", "기존 한글명", "용어", "용어 설명", "영문 컬럼명", "도메인", "단어 조합", "산출 기준", "업무 근거", "신청 번호", "처리 의견", "상태", "미적용 AI 용어", "미적용 AI 설명", "AI 근거"],
        [[r["line"], info["area"], *[r.get(k, "") for k in ("system", "table", "column", "datatype", "korean",
            "name", "definition", "abbr", "domain", "words", "basis", "citation", "batch", "note")], STATES[r["state"]],
          *[r.get("draft", {}).get(k, "") for k in ("name", "definition")],
          r.get("draft", {}).get("citation") or r.get("draft", {}).get("basis", "")] for r in rows])]


def _requested(store, db, design, body):
    """신청할 행: 표에서 고른 줄이거나 필터에 걸린 행 전체."""
    info = metadata(db, design)
    if body.revision != info["revision"]:
        raise HTTPException(409, "다른 사람이 작업표를 변경했습니다. 최신 값을 확인하고 다시 신청하세요.")
    if body.lines:
        sql = "design=? AND line IN (" + ",".join("?" for _ in body.lines) + ")"
        params = [design, *body.lines]
    else:
        sql, params = where(design, **body.filters.model_dump())
    sql += " AND state IN ('ready', 'reviewed')"
    rows = [json.loads(item[0]) for item in db.execute("SELECT payload FROM design_rows r WHERE " + sql + " ORDER BY line", params)]
    if not rows or len(rows) != (len(body.lines) or body.count):
        raise HTTPException(409, "신청할 수 있는 행이 달라졌습니다. 원천 테이블·용어명·영문 약어를 확인하세요.")
    return info, rows


SHOWN_CONFLICTS = 200


def dictionary_version(db):
    return db.execute("SELECT version FROM updates WHERE topic='dictionary'").fetchone()[0]


def request_terms(store, db):
    current = store.read("terms", db, deleted=True) or {}
    active, removed = [], set()
    for entry in current.get("entries", []):
        if is_deleted(entry):
            removed.add(name_key(entry["name"]))
        else:
            active.append(entry)
    return {**current, "entries": active, "pending": workflow.pending_terms(db), "removed": removed}


def check_request(store, design, body):
    """신청하기 전에 함께 신청할 수 없는 행을 모두 찾는다. 아무것도 저장하지 않는다."""
    if bool(body.lines) == (body.filters is not None):
        raise HTTPException(422, "신청할 행 또는 필터를 확인하세요.")
    with store.session() as db:
        _, rows = _requested(store, db, design, body)
        version = dictionary_version(db)
        changes, _, held = screened(rows, request_terms(store, db), links.catalog(store, db), store.lexicon(db))
    lines = {line for item in held for line in item["lines"]}
    return {"dictionary_version": version, "rows": len(rows), "ready": len(rows) - len(lines), "terms": len(changes), "held": len(lines), "held_lines": sorted(lines), "conflicts_total": len(held),
            "conflicts": [{**item, "lines": item["lines"][:50], "count": len(item["lines"])} for item in held[:SHOWN_CONFLICTS]]}


def requests(store, design, body, address):
    if not body.author.strip() or bool(body.lines) == (body.filters is not None):
        raise HTTPException(422, "요청자와 신청할 행 또는 필터를 확인하세요.")
    with store.session(write=True) as db:
        info, rows = _requested(store, db, design, body)
        return enqueue_rows(store, db, info, rows, body, address)


OUTDATED = "인용한 업무 자료가 바뀌거나 지워짐 · 설명의 근거 재확인 필요"


def current_citations(db, rows):
    """지금 자료에서 다시 찾은 인용만 승인자에게 보낸다. 찾지 못한 인용은 빼고 그 사실을 적는다."""
    for row in rows:
        target = row.get("target") or {}
        if row.get("citation") and target.get("source") and target.get("quote") and not db.execute(
                "SELECT 1 FROM passages p JOIN source_files f ON f.source=p.source WHERE p.source=? AND instr(p.body,?)>0",
                (target["source"], target["quote"])).fetchone():
            row = {**row, "citation": "", "target": None, "outdated": True}
        yield row


def enqueue_rows(store, db, info, rows, body, address, *, validate=None):
    design = info["id"]
    rows = list(current_citations(db, rows))
    if getattr(body, "dictionary_version", None) not in (None, dictionary_version(db)):
        raise HTTPException(409, "사전이 변경됐습니다. 충돌 검사를 다시 진행하세요.")
    current = request_terms(store, db)
    book = links.catalog(store, db)
    held = []
    if getattr(body, "held", None) is None:
        changes, groups = grouped_changes(rows, current, book, store.lexicon(db))
    else:
        changes, groups, held = screened(rows, current, book, store.lexicon(db))
        lines = sorted({line for item in held for line in item["lines"]})
        if len(lines) != body.held or lines != sorted(body.held_lines or []) or not changes:
            raise HTTPException(409, "보류할 행이 달라졌습니다. 충돌을 다시 확인하고 신청하세요." if changes else "보류한 행을 빼면 신청할 행이 없습니다.")
    if validate:
        validate(changes, groups)
    proposal = SimpleNamespace(label=(info["label"] + " · " + body.note.strip())[:120].rstrip(" ·"),
                               saved_by=body.author, base=current.get("fingerprint"))
    receipt = workflow.enqueue(store, db, "terms", proposal, address, changes, book)
    ids = [r[0] for r in db.execute("SELECT id FROM changes WHERE batch=? ORDER BY id", (receipt["batch"],))]
    db.executemany("UPDATE design_rows SET version=version+1,state='pending',change_id=? WHERE design=? AND line=?",
                   ((cid, design, line) for cid, lines in zip(ids, groups, strict=True) for line in lines))
    bump(db, design)
    return {**receipt, "held": body.held} if held else receipt


FIELDS = {"abbr": "영문 약어", "domain": "도메인", "definition": "용어 설명", "english": "영문명"}


def screened(rows, current, book, lexicon):
    held = []
    changes, groups = grouped_changes(rows, current, book, lexicon, held)
    return changes, groups, held


def _differences(rows):
    """행끼리 다른 칸과 값마다의 행 수(많은 것부터)."""
    out = []
    for field, label in FIELDS.items():
        values = defaultdict(list)
        for row in rows:
            if value := (row.get(field) or "").strip():
                values[value].append(row["line"])
        if len(values) > 1:
            shown = sorted(values.items(), key=lambda item: -len(item[1]))
            out.append({"label": label, "values": [{"value": value, "count": len(lines), "line": lines[0]} for value, lines in shown[:5]], "total": len(shown)})
    return out


WIDEN = "추천 · 도메인이 큰 쪽을 다른 용어로 만들어 연결하세요. 한 용어로 쓰려면 모든 원천을 담는 큰 도메인으로 맞추세요."
ROW_VALUES = {"abbr": "abbr", "domain": "domain", "definition": "description", "english": "english", "words": "words"}


def as_term(row):
    return {dest: row.get(field) or "" for field, dest in ROW_VALUES.items()}


def grouped_changes(rows, current, book, lexicon, held=None):
    """행을 용어별로 묶은 변경과 변경마다의 줄. 어긋난 행이 있으면 오류로 멈추고, held를 주면 멈추지 않고 거기에 모두 모은다."""
    by_name, entries = defaultdict(list), {}
    for entry in current.get("entries", []):
        by_name[name_key(entry["name"])].append(entry)
        entries[entry["line"]] = entry
    grouped, paths, blocked = {}, defaultdict(list), set()

    def conflict(among, message, status=409):
        if held is None:
            raise HTTPException(status, message)
        lines = [row["line"] for row in among if row["line"] not in blocked]
        if lines:
            held.append({"lines": lines, "name": among[0]["name"], "message": message, "fields": _differences(among)})
            blocked.update(lines)

    def place(row):
        """행이 가리키는 승인 용어. 없으면 새 용어다."""
        source = origin(row)
        if problem := source_problem(source):
            raise HTTPException(422, f'{row["line"]}행의 시스템·테이블·컬럼을 한 칸씩 나누세요 · {problem}')
        key = name_key(row["name"])
        linked = [entries[term.line] for term in lexicon.at_source(source)]
        if other := next((term for term in linked if name_key(term["name"]) != key), None):
            raise HTTPException(409, f'{row["line"]}행의 원천은 승인 용어 ‘{other["name"]}’에 연결되어 있습니다. 용어를 바꾸려면 사전에서 그 용어의 원천을 먼저 빼세요.')
        matches = linked or by_name.get(key, ())
        if len(matches) > 1:
            raise HTTPException(409, f'{row["line"]}행의 기존 용어를 구별할 수 없습니다. 사전에서 같은 이름의 용어를 먼저 정리하세요.')
        prior = matches[0] if matches else None
        if prior and any(provenance(row).get(field) == "term" and row.get(field) != prior.get(ROW_VALUES[field], "")
                         for field in ("definition", "abbr", "domain", "words")):
            raise HTTPException(409, f'{row["line"]}행의 승인 용어가 변경됐습니다. 사전을 동기화하고 다시 검토하세요.')
        if not prior and key in current.get("removed", ()):
            raise HTTPException(409, f"{row['line']}행은 삭제된 용어입니다. 관리자가 사전에서 복원한 뒤 동기화하세요.")
        if not prior and (found := naming.nonstandard(row["name"], lexicon)):
            if any(piece.get("uncertain") for piece in found):
                raise HTTPException(409, f'{row["line"]}행 ‘{row["name"]}’의 단어 경계를 확인하고 단어 사이를 띄어 주세요.')
            raise HTTPException(409, f'{row["line"]}행 ‘{row["name"]}’에 표준 단어가 아닌 말이 있습니다 · '
                                + ", ".join(piece["text"] for piece in found) + ". 단어로 먼저 신청해 승인받거나 표준 단어로 바꾸세요.")
        return prior

    def span(among):
        return f"{among[0]['line']}행" + (f" 외 {len(among) - 1}행" if len(among) > 1 else "")

    def within(prior, members):
        """도메인에 다 들어가는 행. 원천 자료형이 더 긴 행은 추천과 함께 뺀다."""
        domain = next((row["domain"] for row in members if row.get("domain")), "") or (prior or {}).get("domain", "")
        kept = workflow.source_keys(prior) if prior and not differing({"domain": prior.get("domain")}, {"domain": domain}) else {}
        over = [row for row in members if name_key(source_path(origin(row))) not in kept and exceeds(row.get("datatype"), domain)]
        if over:
            term = {**to_dict(Term(over[0]["name"], line=0)), **(prior or {"words": over[0].get("words", "")}), "domain": domain}
            conflict(over, f"{span(over)} · " + workflow.too_long(book, term, [(source_path(origin(row)), row["datatype"]) for row in over]))
        return [row for row in members if row not in over]

    def fitting(prior, members):
        """승인된 용어에 원천을 더할 수 있는 행. 그 용어의 설명이나 규격과 다른 행은 까닭과 함께 뺀다. 이미 연결된 원천의 행이 있으면 용어를 고치는 신청이다."""
        known = {name_key(source_path(source)) for source in prior.get("sources", [])}
        if any(name_key(source_path(origin(row))) in known for row in members):
            return members
        apart = defaultdict(list)
        for row in members:
            values = {**as_term(row), "english": ""}
            labels = differing(prior, values)
            shown = ", ".join(f"{label}(승인 ‘{prior[key][:30]}’ · 이 행 ‘{values[key][:30]}’)" for key, label in TERM_VALUES if label in labels)
            if "도메인" in labels:
                shown += f" 값이 다릅니다. {WIDEN}"
            elif shown:
                shown += " 값이 다릅니다. 같은 뜻이면 동기화하거나 값을 맞추고, 다른 뜻이면 용어명을 나누세요."
            apart[shown].append(row)
        fits = apart.pop("", [])
        for shown, among in apart.items():
            conflict(among, f"{span(among)} · 승인된 ‘{prior['name']}’ 용어와 {shown}")
        return fits

    def combine(prior, members):
        """한 용어로 묶은 행을 변경 한 건으로 만든다. 용어 설명과 규격은 용어 하나에 하나라 서로 다르면 묶지 않는다."""
        lines, merged = span(members), {}
        for row in members:
            values = as_term(row)
            if labels := differing(merged, values):
                raise HTTPException(409, f"{lines} · 같은 용어 ‘{row['name']}’의 {', '.join(labels)} 값이 다릅니다. "
                                    + (WIDEN if "도메인" in labels else "같은 뜻이면 값을 맞추고, 다른 뜻이면 용어명을 나누세요."))
            merged = {key: merged.get(key) or value for key, value in values.items()}
        manual = next((row["english"] for row in members if row.get("english") and row.get("origins", {}).get("english") == "manual"), "")
        notes = set()
        if prior:
            merged["english"] = manual or prior.get("english", "")
            if manual and manual != prior.get("english"):
                notes.add("직접 입력한 영문명으로 변경")
        after = dict(prior) if prior else to_dict(Term(members[0]["name"], line=members[0]["line"]))
        after.update({key: value or after.get(key, "") for key, value in merged.items()},
                     sources=merge_sources(after.get("sources", []), [origin(row) for row in members]))
        after["english"] = after["english"] or ("" if prior else links.computed(book.words, book.parts(after), "english"))
        if after == prior:
            raise HTTPException(409, f"{lines} · 승인본과 같습니다. 신청 대상에서 제외하세요.")
        for row in members:
            if row.get("outdated"):
                notes.add(OUTDATED)
            if row.get("citation"):
                notes.add(row["citation"])
            elif row["basis"].startswith("AI"):
                notes.add(row["basis"] + " · 검증된 인용 없음")
            elif row.get("origins", {}).get("definition") == "ai":
                notes.add("AI 용어 설명 · 검증된 인용 없음")
        checks = book.describe(after)["checks"] + naming.cautions(book.parts(after), book.lexicon)
        expected = links.computed(book.words, book.parts(after), "abbr")
        if expected and expected != after["abbr"]:
            checks.append("단어 사전 약어와 다름 · " + expected)
        return ("edit" if prior else "add", after["name"], prior, after, checks + sorted(notes))

    for row in rows:
        paths[name_key(source_path(origin(row)))].append(row)
        try:
            prior = place(row)
        except HTTPException as exc:
            conflict([row], exc.detail, exc.status_code)
            continue
        grouped.setdefault(prior["line"] if prior else name_key(row["name"]), (prior, []))[1].append(row)
    for path, among in paths.items():
        if len(among) > 1:
            conflict(among, f"원천 경로가 겹칩니다 · {path}")
    changes, groups = [], []
    for prior, among in grouped.values():
        members = [row for row in among if row["line"] not in blocked]
        if prior:
            members = fitting(prior, members)
        if members := within(prior, members):
            try:
                changes.append(combine(prior, members))
                groups.append(members)
            except HTTPException as exc:
                conflict(members, exc.detail, exc.status_code)
    for indexes, message in workflow.term_conflicts([change[2:4] for change in changes], entries.values(), current.get("pending", ())):
        among = [row for index in indexes for row in groups[index]]
        conflict(among, f"{among[0]['line']}행 · {message}")
    ready = [(change, [row["line"] for row in members]) for change, members in zip(changes, groups) if members[0]["line"] not in blocked]
    return [change for change, _ in ready], [lines for _, lines in ready]


def origin_key(row):
    return tuple(name_key(row.get(key, "")) for key in ("system", "table", "column"))


def master(store):
    """원천 마스터로 쓰는 하나의 목록. 처음 열 때 만들고, 그전에 만든 작업표의 행을 모은다(같은 원천은 나중 작업표의 행)."""
    with store.session(write=True) as db:
        row = db.execute("SELECT design FROM mapping_master WHERE id=1").fetchone()
        if row:
            db.execute("UPDATE designs SET label=? WHERE id=? AND label!=?", (MASTER, row[0], MASTER))
            return row[0]
        design = db.execute("INSERT INTO designs(label,area,source,created,total) VALUES(?,?,?,?,0)",
                            (MASTER, "", None, workflow.now())).lastrowid
        merged = {}
        for item in db.execute("""SELECT r.*,d.area FROM design_rows r JOIN designs d ON d.id=r.design
                                  WHERE r.design!=? ORDER BY r.design,r.line""", (design,)):
            payload = json.loads(item["payload"])
            payload.setdefault("area", item["area"] or "")
            merged[origin_key(payload)] = (payload, item["search"], item["system"], item["tbl"], item["state"], item["change_id"])
        for line, (payload, search, system, tbl, current, change) in enumerate(merged.values(), 1):
            payload["line"] = line
            db.execute("""INSERT INTO design_rows(design,line,payload,search,system,tbl,state,change_id)
                          VALUES(?,?,?,?,?,?,?,?)""", (design, line, encode(payload), search, system, tbl, current, change))
        db.execute("UPDATE designs SET total=? WHERE id=?", (len(merged), design))
        db.execute("INSERT INTO mapping_master VALUES(1,?)", (design,))
        return design


def relinked(row, current, lexicon, rules, analyzed):
    """승인된 사전에 맞춘 행과 상태. 사람이 고친 행은 같은 이름의 용어에 연결됐거나, 비어 있던 약어가 풀릴 때만 바꾼다."""
    if current == "rejected":
        return row, current
    matches = lexicon.at_source(origin(row))
    term = matches[0] if len(matches) == 1 else None
    touched = current == "ai" or (row.get("reviewed") and current != "approved")
    if touched and (not term or name_key(term.name) != name_key(row["name"])):
        abbr = columns.resolve(lexicon, row["name"])["abbr"] if current == "missing" and row["name"] and not row["abbr"] else ""
        if not abbr:
            return row, current
        new = {**row, "abbr": abbr}
        rules.complete(new)
        new.update(row.get("manual", {}))
        new["origins"] = {**new["origins"], **{k: v for k, v in provenance(row).items() if v == "manual" and row.get(k)}}
        return new, state(new)
    new = {k: v for k, v in row.items() if k not in PERSONAL}
    if term:
        new.update(name=term.name, abbr=term.abbr, basis=LINKED, candidates=[term.name],
                   domain=term.domain or row.get("source_domain", ""), definition=term.description or row.get("source_definition", ""))
        rules.complete(new)
        if current == "approved" and name_key(row["name"]) == name_key(term.name):
            return {**row, **{k: new[k] for k in ("name", "abbr", "domain", "definition", "words", "english")}}, current
        return new, state(new)
    key = row["column"], row.get("korean", ""), bool(row.get("table"))
    if key not in analyzed:
        analyzed[key] = rules.analyze(row["column"], row.get("korean", ""), table=row.get("table", ""))
    new.update(analyzed[key], domain=row.get("source_domain", ""), definition=row.get("source_definition", ""))
    rules.complete(new)
    return new, state(new)


PERSONAL = {"reviewed", "described", "draft", "manual", "manual_column", "recommendation_context", "citation", "target"}


def rewrite(db, design, row, after, version):
    """사전에 맞춘 행을 저장한다. 읽은 뒤에 다른 사람이 고친 행이면 그대로 두고 거짓을 돌려준다."""
    text, search, system, table, _ = fields(row)
    return bool(db.execute("""UPDATE design_rows SET version=version+1,payload=?,search=?,system=?,tbl=?,state=?,
                              change_id=CASE WHEN ?='approved' THEN change_id END WHERE design=? AND line=? AND version=?""",
                           (text, search, system, table, after, after, design, row["line"], version)).rowcount)


def relink(store, db, design, items):
    """(행, 상태, 판)을 승인된 사전에 맞춰 저장한다."""
    lexicon = store.lexicon(db)
    rules, analyzed = Recommendations(links.catalog(store, db), lexicon), {}
    for row, current, version in items:
        rewrite(db, design, *relinked(row, current, lexicon, rules, analyzed), version)


def listed(db, design):
    """원천 마스터에 있는 원천과 그 상태. 삭제한 행도 든다."""
    return {tuple(name_key(value or "") for value in found): status for *found, status in db.execute(
        """SELECT system,tbl,json_extract(payload,'$.column'),state FROM design_rows
           WHERE design=? ORDER BY state!='deleted'""", (design,))}


def append(db, design, rows):
    """행을 목록 끝에 더한다. 있던 행의 번호와 순서는 바뀌지 않는다."""
    start = db.execute("SELECT coalesce(max(line),0) FROM design_rows WHERE design=?", (design,)).fetchone()[0]
    for line, row in enumerate(rows, start + 1):
        row["line"] = line
    db.executemany("INSERT INTO design_rows(design,line,payload,search,system,tbl,state) VALUES(?,?,?,?,?,?,?)",
                   ((design, r["line"], *fields(r)) for r in rows))
    db.execute("UPDATE designs SET total=(SELECT count(*) FROM design_rows WHERE design=?) WHERE id=?", (design, design))


def unlisted(terms, known, counts):
    """승인된 용어의 원천 가운데 원천 마스터에 없는 것."""
    found = {}
    for source in (s for term in terms for s in term.get("sources", [])):
        key = origin_key(source)
        if not source["system"]:
            counts["no_system"] += 1
        elif known.get(key) == "deleted":
            counts["deleted"] += 1
        elif key not in known:
            found[key] = {**source, "datatype": "", "korean": "", "synced": workflow.now()}
    return found


def refresh(store):
    """원천 마스터를 승인된 사전에 맞춘다: 매핑 상태와 사전으로 채운 값을 고치고, 용어에만 있는 원천은 행으로 더한다.
    승인 대기·삭제 행은 두고, 계산하는 동안 바뀐 행은 건너뛴다."""
    counts = {"linked": 0, "unlinked": 0, "filled": 0, "changed": 0, "added": 0, "deleted": 0, "no_system": 0, "skipped": 0}
    design = master(store)
    with store.session() as db:
        snapshot = dictionary_version(db)
        lexicon = store.lexicon(db)
        rules, analyzed, edits = Recommendations(links.catalog(store, db), lexicon), {}, []
        for version, current, payload in db.execute(
                "SELECT version,state,payload FROM design_rows WHERE design=? AND state NOT IN ('pending','deleted')", (design,)):
            row = json.loads(payload)
            new, after = relinked(row, current, lexicon, rules, analyzed)
            if new != row or after != current:
                edits.append((new, current, after, version))
        fresh = {key: relinked(row, "ready", lexicon, rules, analyzed)[0] for key, row in
                 unlisted((store.read("terms", db) or {}).get("entries", []), listed(db, design), counts).items()}
    if not edits and not fresh:
        return counts
    with store.session(write=True) as db:
        if snapshot != dictionary_version(db):
            counts["skipped"] = len(edits) + len(fresh)
            return counts
        for new, before, after, version in edits:
            if not rewrite(db, design, new, after, version):
                counts["skipped"] += 1
                continue
            counts["changed"] += 1
            counts["linked"] += after == "linked" != before
            counts["unlinked"] += before in ("linked", "approved") and after != before and after != "linked"
            counts["filled"] += before == "missing" and after in ("ready", "reviewed")
        known = listed(db, design) if fresh else {}
        added = [row for key, row in fresh.items() if key not in known]
        if added:
            append(db, design, added)
            counts["added"] = len(added)
        if added or counts["changed"]:
            bump(db, design)
    return counts


FACTS = ("datatype", "korean", "source_definition", "source_domain", "area")


def add_rows(store, design, body, rows, apply):
    """원천 컬럼을 더한다. 이미 있는 원천은 그대로 두고, 삭제한 원천은 되살리지 않고 따로 센다(관리자 복원).
    용어 사전에서 온 행은 원천 DB의 사실(자료형·기존 한글명 등)이 비어 있으므로 빈 칸만 채운다."""
    with store.session(write=apply) as db:
        samples = prepare(store, db, body, rows)
        metadata(db, design)
        existing = {}
        for item in db.execute("SELECT version,payload,state FROM design_rows WHERE design=? ORDER BY state!='deleted'", (design,)):
            current = json.loads(item["payload"])
            existing[origin_key(current)] = (current, item["state"], item["version"])
        added, filled, same, deleted, invalid, seen = [], [], [], [], [], set()
        for row in rows:
            key = origin_key(row)
            if not row.get("table") or not row.get("column"):
                invalid.append(row["line"])
            elif key in seen:
                same.append(row["line"])
            elif key in existing:
                current, status, version = existing[key]
                facts = {k: row[k] for k in FACTS if row.get(k) and not current.get(k)}
                if status == "deleted":
                    deleted.append(row["line"])
                elif facts and current.get("synced") and status != "pending":
                    filled.append(({**current, **facts}, status, version))
                else:
                    same.append(row["line"])
            else:
                added.append(row)
            seen.add(key)
        result = {"added": len(added), "filled": len(filled), "same": len(same), "deleted": len(deleted), "invalid": invalid[:50],
                  "invalid_count": len(invalid), "sample": [{k: r.get(k, "") for k in ("line", "system", "table", "column", "name", "abbr")}
                                                            for r in added[:20]]}
        if not apply:
            return result
        if not added and not filled:
            raise HTTPException(422, "더할 새 원천 컬럼이 없습니다.")
        given = [row["line"] for row in added]
        append(db, design, added)
        lines = dict(zip(given, (row["line"] for row in added)))
        relink(store, db, design, filled)
        bump(db, design)
        return {**result, "samples": {lines[k]: v for k, v in samples.items() if k in lines}}


def remove_listed(store, design, rows, author, apply, preview=""):
    """Excel·붙여넣기로 받은 원천 목록과 같은 행을 DEL_YN=Y로 남긴다. apply가 거짓이면 찾은 행 수만 센다."""
    wanted = {origin_key(row) for row in rows if row.get("table") and row.get("column")}
    with store.session(write=apply) as db:
        revision = metadata(db, design)["revision"]
        token = hashlib.sha256(encode([design, revision, sorted(wanted)]).encode()).hexdigest()
        found, pending, seen = [], [], set()
        for item in db.execute("SELECT line,payload,state,change_id FROM design_rows WHERE design=? AND state!='deleted'", (design,)):
            payload = json.loads(item["payload"])
            key = origin_key(payload)
            if key in wanted:
                if key in seen:
                    raise HTTPException(409, "같은 원천이 여러 행입니다. 행 번호를 확인해 개별 삭제하세요.")
                seen.add(key)
                (pending if item["state"] == "pending" else found).append((payload, item["state"], item["change_id"]))
        result = {"preview": token, "found": len(found), "pending": len(pending), "missing": len(wanted) - len(found) - len(pending),
                  "invalid_count": len(rows) - len(wanted)}
        if not apply:
            return result
        if not found:
            raise HTTPException(422, "지울 원천 컬럼을 찾지 못했습니다.")
        if preview != token:
            raise HTTPException(409, "삭제할 목록이 변경됐습니다. 미리보기를 다시 확인해 주세요.")
        for payload, current, change in found:
            payload.update(deleted="Y", deleted_by=author.strip(), deleted_at=workflow.now(), prior={"state": current, "change": change})
            save(db, design, payload)
        bump(db, design)
        return result


def matched_rows(db, design, body):
    if bool(body.lines) == (body.filters is not None):
        raise HTTPException(422, "행 또는 필터 중 하나를 지정하세요.")
    if body.lines:
        sql = "r.design=? AND r.line IN (" + ",".join("?" for _ in body.lines) + ")"
        params = [design, *body.lines]
    else:
        sql, params = where(design, **body.filters.model_dump())
    return db.execute("SELECT r.line,r.payload,r.state,r.change_id FROM design_rows r WHERE " + sql + " ORDER BY r.line", params).fetchall()


def remove(store, design, body):
    """원천 행을 DEL_YN=Y로 남긴다. 승인 대기 중인 행은 신청이 끝난 뒤 지운다."""
    with store.session(write=True) as db:
        info = metadata(db, design)
        if body.revision != info["revision"]:
            raise HTTPException(409, "다른 사람이 목록을 변경했습니다. 최신 값을 확인하고 다시 지우세요.")
        rows = matched_rows(db, design, body)
        if not rows or len(rows) != (len(body.lines) or body.count):
            raise HTTPException(409, "지울 행이 달라졌습니다. 목록을 새로 읽어 주세요.")
        if any(r["state"] == "pending" for r in rows):
            raise HTTPException(409, "승인 대기 중인 행은 지울 수 없습니다. 처리 결과를 받은 뒤 지우세요.")
        for item in rows:
            if item["state"] != "deleted":
                payload = json.loads(item["payload"])
                payload.update(deleted="Y", deleted_by=body.author.strip(), deleted_at=workflow.now(),
                               prior={"state": item["state"], "change": item["change_id"]})
                save(db, design, payload)
        bump(db, design)
        return {"count": len(rows)}


def restore(store, design, lines):
    with store.session(write=True) as db:
        metadata(db, design)
        sql = "design=? AND line IN (" + ",".join("?" for _ in lines) + ") AND state='deleted'"
        rows = db.execute("SELECT payload FROM design_rows WHERE " + sql, (design, *lines)).fetchall()
        if len(rows) != len(set(lines)):
            raise HTTPException(409, "삭제된 행이 아닙니다. 목록을 새로 읽어 주세요.")
        for item in rows:
            payload = json.loads(item["payload"])
            prior = payload.pop("prior", None) or {}
            for key in ("deleted", "deleted_by", "deleted_at"):
                payload.pop(key, None)
            save(db, design, payload)
            if prior.get("state") in ("approved", "rejected"):
                db.execute("UPDATE design_rows SET state=?,change_id=? WHERE design=? AND line=?",
                           (prior["state"], prior["change"], design, payload["line"]))
        relink(store, db, design, [(json.loads(r["payload"]), r["state"], r["version"]) for r in db.execute(
            "SELECT payload,state,version FROM design_rows WHERE design=? AND state!='rejected' AND line IN ("
            + ",".join("?" for _ in lines) + ")", (design, *lines)).fetchall()])
        bump(db, design)
        return {"count": len(rows)}
