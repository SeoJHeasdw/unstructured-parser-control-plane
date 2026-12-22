"""한 추천 묶음에서 허용한 입력과 색인만 읽는 조회 도구."""
import json
import re

from fastapi import HTTPException

from app.standards import assist, evidence, library, register, registration_budget, registration_stream
from app.standards.dictionary import name_key
from app.standards.workflow import encode

MAX_BYTES = 32768
MAX_LOOKUPS = 12
RULES = 1


def denied():
    raise HTTPException(409, "이 묶음에서 사용할 수 없는 행 또는 자료입니다.")


class Context:
    def __init__(self, store, job, group):
        self.store = store
        self.job, self.group = job, group
        with store.session() as db:
            item = db.execute("""SELECT g.documents,j.scope,j.input_versions FROM recommend_groups g
                              JOIN recommend_jobs j ON j.id=g.job WHERE g.job=? AND g.group_id=?""",
                              (job, group)).fetchone()
            if not item:
                denied()
            scope = json.loads(item["scope"])
            self.prompt = scope["prompt"]
            self.compact = scope.get("compact", False)
            self.additional = ""
            self.ids = json.loads(item["documents"])
            if not set(self.ids) <= set(scope["documents"]):
                denied()
            versions = json.loads(item["input_versions"])
            self.legacy = "agent" not in versions
            self.versions = {d["id"]: d for d in versions["documents"] if d["id"] in self.ids}
            self.dictionary = versions["dictionary"]
            self.rows = {r[0]: json.loads(r[1]) for r in db.execute("""SELECT line,payload FROM recommend_rows
                         WHERE job=? AND group_id=? ORDER BY line""", (job, group))}
            self.places = library.places(store, self.ids, db)
        self.remaining = MAX_BYTES
        self.lookups = MAX_LOOKUPS
        self.cache = {}
        self.finish = register.Finisher(store, refine_candidates=versions.get("agent", 1) >= 3)

    def row(self, line):
        if type(line) is not int or line not in self.rows:
            denied()
        return self.rows[line]

    def bounded(self, key, fetch):
        if key in self.cache:
            return self.cache[key]
        if not self.lookups:
            denied()
        self.lookups -= 1
        values = fetch()
        size = len(encode(values).encode())
        if size > self.remaining:
            raise HTTPException(422, "묶음 조회 결과의 바이트 한도를 넘었습니다.")
        self.remaining -= size
        self.cache[key] = values
        return values

    def list_folders(self):
        return self.bounded("places", lambda: registration_budget.folders([{"id": i, **self.places[i],
                             "상태": "추출 오류" if self.versions[i]["failed"] else
                             "검색 가능" if self.versions[i]["passages"] else "본문 미추출"}
                            for i in self.ids], self.remaining))

    def inspect_table(self, line):
        self.row(line)

        def nearby():
            rows = [{k: r[k] for k in ("line", "column", "datatype", "korean")}
                    for r in sorted(self.rows.values(), key=lambda r: abs(r["line"]-line))[:8]]
            while rows and registration_budget.size(rows) > self.remaining:
                rows.pop()
            return rows
        return self.bounded(("table", line), nearby)

    def lookup_dictionary(self, kind, query):
        if kind not in ("words", "terms", "domains") or not assist.string(query, 80):
            denied()

        def lookup():
            if kind == "domains":
                found = self.finish.groups.get(name_key(query), [])[:5]
            else:
                key = "단어" if kind == "words" else "용어"
                found = register._lookup(self.finish, {"column": query, "name": ""}, [])[key][:5]
            return {"revision": self.dictionary[kind], "items": found}
        return self.bounded((kind, query), lookup)

    def compare_candidates(self, line):
        self.row(line)

        def compare():
            with self.store.session() as db:
                row = db.execute("""SELECT result FROM recommend_steps WHERE job=? AND group_id=? AND line=?
                                  AND stage='review' AND status='done' AND generation=(SELECT max(generation)
                                  FROM recommend_steps newer WHERE newer.job=recommend_steps.job
                                  AND newer.group_id=recommend_steps.group_id AND newer.line=recommend_steps.line)""",
                                 (self.job, self.group, line)).fetchone()
                result = json.loads(row[0]) if row else {}
            return [{"name": c["name"], "compare": c["compare"]} for k in ("standard", "nonstandard")
                    for c in result.get(k, [])]
        return self.bounded(("compare", line), compare)

    def read_passage(self, passage):
        def read():
            with self.store.session() as db:
                hit = db.execute("""SELECT p.id,p.source,p.location,p.body,s.title FROM passages p
                                   JOIN sources s ON s.id=p.source WHERE p.id=? AND p.source IN
                                   (SELECT value FROM json_each(?))""", (passage, encode(self.ids))).fetchone()
                if not hit:
                    denied()
                return dict(hit)
        return self.bounded(("passage", passage), read)

    def read_sheet(self, source, sheet, first_row, count):
        if source not in self.ids or not 1 <= count <= 12 or first_row < 1:
            denied()

        def read():
            with self.store.session() as db:
                return evidence.sheet_excerpts(db, source, sheet, first_row, count)
        return self.bounded(("sheet", source, sheet, first_row, count), read)

    def search_documents(self, line, queries):
        row = self.row(line)
        terms = list(dict.fromkeys(q for q in queries if assist.string(q, 60)))[:5]

        def search():
            instruction = self.additional + "\n" + self.prompt
            if self.compact:
                extra = register.search_words(self.finish, row, instruction)
            else:
                extra = re.findall(r"[가-힣]{2,}|[a-zA-Z][a-zA-Z0-9_]+", instruction)[:5]
                for part in row["column"].split("_")[:5]:
                    for word, _ in self.finish.lexicon.abbrs.get(name_key(part), [])[:2]:
                        extra.extend([word.name, *word.synonyms[:2]])
            with self.store.session() as db:
                hits = evidence.ranked(db, self.ids, row, register.context_tokens(row, terms), extra)
            if self.compact:
                hits = register.relevant(hits)
            while len(hits) > 1 and registration_budget.size(hits) > self.remaining:
                hits.pop()
            return hits
        return self.bounded(("search", line, *terms), search)


def suggest(context, stage, line, previous, chat):
    row = context.row(line)
    queries = [] if context.compact else previous["plan"].get(str(line), [])
    prior = previous.get("nonstandard", previous.get("standard", {}))
    if "evidence" in prior:
        hits = [{**context.read_passage(h["id"]), "reason": h["reason"]} for h in prior["evidence"]]
    else:
        registration_stream.stage("search")
        hits = context.search_documents(line, queries)
    proposal = {k: prior.get(k, []) for k in ("standard", "nonstandard")}
    for candidate in proposal["standard"]:
        target = candidate["target"]
        candidate["target"] = {k: target[k] for k in ("source", "passage", "quote")}
    errors = prior.get("errors", {})
    prepared = register.inputs(context.store, row, hits, queries, context.prompt,
                               additional=context.additional, finish=context.finish)
    payload = prepared[2]
    payload["컬럼"]["관련 열"] = context.inspect_table(line)
    if context.compact:
        register.combined(chat, prepared, hits, proposal, errors)
        proposal["dictionary"] = register.dictionary_candidates(context.finish, row, proposal["standard"])
    elif stage != "review" or any(proposal.values()):
        for ref, hit in zip(payload["근거"], hits):
            ref.update(위치=hit["location"], 일치=hit["reason"])
        register.recommend(stage, chat, prepared, hits, proposal, errors, strict=True, legacy=context.legacy)
    else:
        errors["review"] = "검토할 후보가 없습니다."
    for candidate in proposal["standard"]:
        target = candidate["target"]
        version = context.versions[target["source"]]
        target.update(token=row["column"], digest=version["digest"], index=version["index"],
                      context=version["context"], location=next(h["location"] for h in hits if h["id"] == target["passage"]))
    for candidate in proposal["nonstandard"]:
        candidate["basis"] = "선택 자료 기반 추정" if hits else "원천 정보 기반 추정"
    refs = [{k: h[k] for k in ("id", "source", "location", "reason")} for h in hits]
    return {**proposal, "errors": errors, "hits": len(hits), "queries": queries, "evidence": refs,
            "search_rules": RULES, "documents": context.ids}
