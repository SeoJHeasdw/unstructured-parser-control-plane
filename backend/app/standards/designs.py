"""모델링팀의 공유 컬럼 작업표와 용어별 신청."""
from collections import defaultdict
import json
import re
from types import SimpleNamespace

from fastapi import HTTPException

from app.standards import column_filters, columns, links, workflow
from app.standards.dictionary import TERM_ABBR, Term, domain_label, name_key, source_path, to_dict
from app.standards.workflow import encode

PAGE = 100
EDITABLE = {"name", "abbr", "definition", "domain", "system", "table"}
LOCKED = {"approved", "pending"}


def metadata(db, design):
    item = db.execute("SELECT * FROM designs WHERE id=?", (design,)).fetchone()
    if not item:
        raise HTTPException(404, "공유 작업표를 찾지 못했습니다.")
    return dict(item)


def listing(store):
    with store.session() as db:
        return [dict(r) for r in db.execute("SELECT * FROM designs ORDER BY id DESC")]


def origin(row):
    return {key: row.get(key, "") for key in ("system", "table", "column")}


def state(row):
    if row.get("draft"):
        return "ai"
    if not row["name"] or not TERM_ABBR.fullmatch(row["abbr"]) or not row.get("table"):
        return "missing"
    if row.get("reviewed"):
        return "reviewed"
    return "linked" if row["basis"] == "원천 매핑 일치" else "ready"


def fields(row):
    search = " ".join(row.get(key, "") for key in ("system", "schema", "table", "column", "korean", "name",
                                                  "abbr", "definition", "domain", "words", "datatype")).casefold()
    if row.get("draft"):
        search += " " + " ".join(row["draft"].get(k, "") for k in ("name", "abbr", "definition", "domain")).casefold()
    return encode(row), search, row.get("system", ""), row.get("table", ""), state(row)


class Recommendations:
    def __init__(self, book, lexicon):
        self.book = book
        self.lexicon = lexicon
        self.domains = defaultdict(list)
        self.cache = {}
        for domain in book.domains.values():
            self.domains[name_key(domain["name"])].append(domain_label(domain))

    def complete(self, row):
        path = name_key(source_path(origin(row)))
        matches = self.lexicon.by_source.get(path, ())
        term = matches[0] if len(matches) == 1 and name_key(matches[0].name) == name_key(row["name"]) else None
        term = term or self.lexicon.terms_by_name.get(name_key(row["name"]))
        key = (row["name"], term.line if term else None)
        if key not in self.cache:
            parts = self.book.parts({"name": row["name"], "words": term.words if term else ""}) if row["name"] else []
            choices = self.domains.get(name_key(parts[-1]), []) if parts else []
            self.cache[key] = ("+".join(parts), choices[0] if len(choices) == 1 else "")
        words, domain = self.cache[key]
        row["words"] = words
        row["domain"] = row.get("domain") or (term.domain if term else "") or domain
        row["definition"] = (term.description if term else "") or row.get("definition", "")


def create(store, body, rows):
    if not rows:
        raise HTTPException(422, "원천 컬럼이 없습니다. 열과 머리글을 확인해 주세요.")
    lexicon = store.lexicon()
    with store.session() as db:
        rules = Recommendations(links.catalog(store, db), lexicon)
    samples = {}
    for row in rows:
        sample = row.pop("sample", "")
        if sample:
            samples[row["line"]] = sample
        row["system"] = row.get("system") or body.system.strip()
        row["table"] = row.get("table") or body.table.strip()
        for key in ("definition", "domain"):
            if row.get(key):
                row["source_" + key] = row[key]
        if body.system or body.table:
            row.update(columns.analyze(lexicon, row["column"], row["korean"], row["system"], row["table"]))
        rules.complete(row)
    with store.session(write=True) as db:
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
COLUMNS = {key: shown(key) for key in ("column", "name", "definition", "abbr", "domain", "words", "basis",
                                      "datatype", "schema", "korean")}
COLUMNS |= {"line": "r.line", "state": "r.state", "system": "r.system", "table": "r.tbl"}


def where(design, q="", state="", system="", table="", column_filter="", facet=""):
    criteria = column_filters.read(column_filter, COLUMNS, facet)
    criteria.pop(facet, None)
    sql, params = "r.design=?", [design]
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
    return {**json.loads(item["payload"]), "version": item["version"], "state": item["state"],
            "batch": item["batch"], "note": item["note"]}


SELECT = """SELECT r.*,c.batch,c.note FROM design_rows r LEFT JOIN changes c ON c.id=r.change_id WHERE """


def page(store, design, offset=0, limit=PAGE, facet="", value_q="", **filters):
    sql, params = where(design, facet=facet, **filters)
    with store.session() as db:
        info = metadata(db, design)
        if facet:
            return column_filters.sql_options(db, COLUMNS[facet], f" FROM design_rows r WHERE {sql}", params, value_q)
        counts = dict(db.execute("SELECT state,count(*) FROM design_rows WHERE design=? GROUP BY state", (design,)))
        systems = dict(db.execute("SELECT system,count(*) FROM design_rows WHERE design=? AND system!='' GROUP BY system", (design,)))
        matched, ready = db.execute("SELECT count(*),sum(r.state IN ('ready','reviewed')) FROM design_rows r WHERE " + sql, params).fetchone()
        rows = db.execute(SELECT + sql + " ORDER BY r.line LIMIT ? OFFSET ?", (*params, limit, offset))
        return {"design": info, "matched": matched, "ready": ready or 0, "counts": counts, "systems": systems,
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


def edit(store, design, edits):
    lexicon = store.lexicon()
    with store.session(write=True) as db:
        rules = Recommendations(links.catalog(store, db), lexicon)
        for patch in edits:
            row = checked(db, design, patch.line, patch.version)
            values = {k: v.strip() for k, v in patch.values.items()}
            if not values.keys() <= EDITABLE or any(len(v) > (4000 if k == "definition" else 200) for k, v in values.items()):
                raise HTTPException(422, f"{patch.line}행의 수정 항목과 글자 수를 확인해 주세요.")
            if patch.accept:
                draft = row.get("draft")
                if not draft:
                    raise HTTPException(409, "적용할 AI 초안이 없습니다.")
                row.update(citation="", target=None)
                row.update(draft)
            elif not values:
                raise HTTPException(422, "수정할 셀이 없습니다.")
            if "name" in values and values["name"] != row["name"]:
                row.update(name=values["name"], domain=row.get("source_domain", ""),
                           definition=row.get("source_definition", ""), citation="", target=None)
                row["abbr"] = columns.resolve(lexicon, row["name"])["abbr"]
                rules.complete(row)
                row.update(row.get("manual", {}))
            if "abbr" in values:
                values["abbr"] = values["abbr"].upper()
            row.update(values)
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
                        WHERE p.id=? AND s.id=? AND s.domain=(SELECT area FROM designs WHERE id=?)""",
                        (target.passage, target.source, design)).fetchone()
                    if not hit or (target.quote and target.quote not in hit["body"]):
                        raise HTTPException(409, "원문을 확인할 수 없습니다. 자료를 다시 선택하세요.")
                    row["target"] = {**target.model_dump(), "token": row["column"]}
                    row["citation"] = f'{hit["title"]} · {hit["location"]} {target.quote}'.strip()
                elif patch.inference:
                    row.update(basis=patch.inference, citation="", target=None)
            row.pop("draft", None)
            save(db, design, row)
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
    labels = {"missing": "보완 필요", "ready": "사전 추천", "linked": "기존 매핑", "ai": "AI 초안", "pending": "승인 대기",
              "reviewed": "검토 완료", "approved": "승인 완료", "rejected": "반려"}
    return info["label"], [("컬럼 설계", ["행", "업무 영역", "원천 시스템", "원천 스키마", "원천 테이블", "원천 컬럼",
                       "자료형", "기존 한글명", "용어", "용어 설명", "영문 컬럼명", "도메인", "단어 조합", "산출 기준", "업무 근거", "신청 번호", "처리 의견", "상태", "미적용 AI 용어", "미적용 AI 설명", "AI 근거"],
        [[r["line"], info["area"], *[r.get(k, "") for k in ("system", "schema", "table", "column", "datatype", "korean",
            "name", "definition", "abbr", "domain", "words", "basis", "citation", "batch", "note")], labels[r["state"]],
          *[r.get("draft", {}).get(k, "") for k in ("name", "definition")],
          r.get("draft", {}).get("citation") or r.get("draft", {}).get("basis", "")] for r in rows])]


def requests(store, design, body, address):
    if not body.author.strip() or bool(body.lines) == (body.filters is not None):
        raise HTTPException(422, "요청자와 신청할 행 또는 필터를 확인하세요.")
    with store.session(write=True) as db:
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
        current = store.read("terms", db) or {}
        book = links.catalog(store, db)
        changes, groups = grouped_changes(rows, current, book)
        proposal = SimpleNamespace(label=(info["label"] + " · " + body.note.strip())[:120].rstrip(" ·"),
                                   saved_by=body.author, base=current.get("fingerprint"))
        receipt = workflow.enqueue(store, db, "terms", proposal, address, changes, book)
        ids = [r[0] for r in db.execute("SELECT id FROM changes WHERE batch=? ORDER BY id", (receipt["batch"],))]
        db.executemany("UPDATE design_rows SET version=version+1,state='pending',change_id=? WHERE design=? AND line=?",
                       ((cid, design, line) for cid, lines in zip(ids, groups, strict=True) for line in lines))
        bump(db, design)
        return receipt


def grouped_changes(rows, current, book):
    by_name, by_path = defaultdict(list), defaultdict(list)
    for entry in current.get("entries", []):
        by_name[name_key(entry["name"])].append(entry)
        for source in entry.get("sources", []):
            by_path[name_key(source_path(source))].append(entry)
    grouped, owners = {}, {}
    for row in rows:
        source = origin(row)
        if any(re.search(r"[.,;、\r\n]", v) for v in source.values()):
            raise HTTPException(422, f'{row["line"]}행의 시스템·테이블·컬럼을 한 칸씩 나누세요.')
        path = name_key(source_path(source))
        key = name_key(row["name"]), row["abbr"], name_key(row["domain"])
        matches = by_path.get(path) or [t for t in by_name[key[0]] if t["abbr"] == row["abbr"]
                                       and (not key[2] or not t.get("domain") or name_key(t["domain"]) == key[2])]
        if len(matches) > 1 or (matches and name_key(matches[0]["name"]) != key[0]):
            raise HTTPException(409, f'{row["line"]}행의 기존 용어를 구별할 수 없습니다. 사전에서 원천과 동명 용어를 확인하세요.')
        prior = matches[0] if matches else None
        group = ("existing", prior["line"]) if prior else key
        if owners.setdefault(path, (group, row.get("schema"))) != (group, row.get("schema")):
            raise HTTPException(409, f'{row["line"]}행의 원천에 서로 다른 용어 또는 스키마가 있습니다. 시스템·테이블을 구분해 주세요.')
        if group not in grouped:
            after = dict(prior) if prior else to_dict(Term(row["name"], line=row["line"]))
            after.update(abbr=row["abbr"], description=row["definition"] or after.get("description", ""),
                         domain=row["domain"] or after.get("domain", ""), words=row["words"] or after.get("words", ""))
            if not prior:
                after["english"] = links.computed(book.words, book.parts(after), "english")
            grouped[group] = (prior, after, {name_key(source_path(s)): s for s in after.get("sources", [])}, [], set())
        _, after, sources, lines, notes = grouped[group]
        if row["abbr"] != after["abbr"] or (key[2] and key[2] != name_key(after["domain"])) or (
                row["definition"] and after["description"] and row["definition"] != after["description"]):
            raise HTTPException(409, f'{row["line"]}행과 {lines[0]}행의 용어 설명·약어·도메인이 다릅니다. 따로 신청하거나 값을 맞추세요.')
        after["description"] = row["definition"] or after["description"]
        sources[path] = source
        lines.append(row["line"])
        if row.get("citation"):
            notes.add(row["citation"])
        elif row["basis"].startswith("AI"):
            notes.add(row["basis"] + " · 원문 없음")
    changes, groups = [], []
    for prior, after, sources, lines, notes in grouped.values():
        after["sources"] = list(sources.values())
        if after == prior:
            raise HTTPException(409, f"{lines[0]}행은 승인본과 같습니다. 신청 대상에서 제외하세요.")
        checks = book.describe(after)["checks"]
        expected = links.computed(book.words, book.parts(after), "abbr")
        if expected and expected != after["abbr"]:
            checks.append("단어 사전 약어와 다름 · " + expected)
        changes.append(("edit" if prior else "add", after["name"], prior, after, checks + sorted(notes)))
        groups.append(lines)
    return changes, groups
