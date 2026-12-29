"""용어 등록 신청의 작업표와 문서 인용·비표준 후보 검증."""
from collections import defaultdict
import hashlib
import json
import re

from fastapi import HTTPException

from app.standards import registration_stream
from app.standards import registration_metrics as metrics
from app.standards import assist, columns, designs, evidence, library, links, naming, registration_prompts, works
from app.standards.dictionary import TERM_ABBR, domain_label, name_key
from app.standards.workflow import encode, now

LIMIT = 100
CHOICES = 5
DOCUMENTS = 60
OPEN = ("missing", "ready", "reviewed", "linked", "ai", "rejected")
REMAINING = tuple(s for s in OPEN if s != "linked")
NAME = registration_stream.NAME

FIELDS = """domain은 분류어와 규격(예: 번호 V25)이다.
comparison에는 원천 컬럼명·기존 한글명과 비교해 의미가 달라지는 지점을 한 문장으로 쓴다. 확신이 없는 항목은 빈 문자열로 둔다.
"""

STANDARD = FIELDS + """원천 컬럼에 쓸 기존 표준 용어를 고른다. 사전의 용어 목록에 있는 이름만 그대로 쓰고 새 용어를 만들지 않는다.
후보 수는 뜻이 맞는 만큼 1~5개로 정하고, 확실하면 적게 낸다. 뜻이 맞는 용어가 없으면 terms를 빈 배열로 둔다.
후보마다 업무 의미를 한 문장으로 설명한다. 컬럼의 뜻을 직접 설명하는 근거가 있으면 id와 그 근거에서 연속된 원문 3~160자 quote를 함께 쓴다.
다음 형식으로만 답한다.
{"terms":[{"name":"용어","domain":"","comparison":"","definition":"설명","id":1,"quote":"원문","reason":"고른 이유"}]}"""

NONSTANDARD = FIELDS + """기존 용어 사전에 없는 새 용어를 업무 자료와 담당자 지시에 맞춰 제안한다.
담당자가 놓친 맥락을 찾으려는 것이다. 후보 수는 추정이 서는 만큼 1~5개로 정하고, 확실하면 적게 낸다.
후보마다 뜻을 한 문장으로 설명하고 추정의 단서를 reason에 적는다. 단서가 없으면 terms를 빈 배열로 둔다. 다음 형식으로만 답한다.
{"terms":[{"name":"용어","domain":"","comparison":"","definition":"설명","reason":"추정 단서"}]}"""


def _row(db, design, line):
    item = db.execute(designs.SELECT + "r.design=? AND r.line=?", (design, line)).fetchone()
    if not item:
        raise HTTPException(404, f"{line}행을 찾지 못했습니다.")
    return designs.unpack(item)


def _work(db, rid):
    item = db.execute("SELECT * FROM registrations WHERE id=?", (rid,)).fetchone()
    if not item:
        raise HTTPException(404, "용어 등록 신청을 찾지 못했습니다.")
    return dict(item)


def start(store, design, body):
    """넘길 행을 고정한다. 필터로 넘기면 아직 매핑되지 않은 행을 앞에서부터 100행, 직접 고르면 매핑된 행도 100행까지 넘긴다.
    같은 행으로 하던 작업이 목록에 있으면 새로 만들지 않고 그 작업을 돌려준다."""
    if len(body.lines) > LIMIT:
        raise HTTPException(422, f"용어 등록 신청은 한 번에 {LIMIT}행까지입니다.")
    if bool(body.lines) == (body.filters is not None):
        raise HTTPException(422, "행 또는 필터 중 하나를 지정하세요.")
    with store.session(write=True) as db:
        designs.metadata(db, design)
        if body.lines:
            states = OPEN
            sql, params = "r.design=? AND r.line IN (" + ",".join("?" * len(body.lines)) + ")", [design, *body.lines]
        else:
            states = REMAINING
            sql, params = designs.where(design, **body.filters.model_dump())
        sql += " AND r.state IN (" + ",".join("?" * len(states)) + ")"
        params = [*params, *states]
        total = db.execute("SELECT count(*) FROM design_rows r WHERE " + sql, params).fetchone()[0]
        lines = [r[0] for r in db.execute("SELECT r.line FROM design_rows r WHERE " + sql + " ORDER BY r.line LIMIT ?",
                                          (*params, LIMIT))]
        if not lines:
            raise HTTPException(422, "넘길 행이 없습니다. 승인 대기·승인 완료·삭제 행은 넘기지 않고, 이미 매핑된 행은 직접 골라야 넘깁니다.")
        same = db.execute(f"""SELECT max(id) FROM registrations WHERE design=? AND lines=?
                              AND id NOT IN ({works.CLOSED}'registration')""",
                          (design, json.dumps(lines))).fetchone()[0]
        rid = same or db.execute("INSERT INTO registrations(design,author,created,lines) VALUES(?,?,?,?)",
                                 (design, body.author.strip(), now(), json.dumps(lines))).lastrowid
        if body.lines:
            db.execute("""INSERT OR IGNORE INTO registration_linked
                          SELECT ?,line FROM design_rows WHERE design=? AND state='linked'
                          AND line IN (SELECT value FROM json_each(?))""", (rid, design, encode(lines)))
        return {"id": rid, "count": len(lines), "skipped": total - len(lines), "reused": bool(same)}


def recent(store, design, closed=False, limit=20):
    with store.session() as db:
        rows = db.execute(f"""WITH remaining AS (
                                SELECT w.id, count(*) AS count, min(r.line) AS first
                                FROM registrations w CROSS JOIN json_each(w.lines) l
                                CROSS JOIN design_rows r ON r.design=w.design AND r.line=l.value
                                WHERE w.design=? AND (r.state IN (SELECT value FROM json_each(?))
                                OR (r.state='linked' AND EXISTS (SELECT 1 FROM registration_linked x
                                    WHERE x.registration=w.id AND x.line=r.line)))
                                AND (w.id IN ({works.CLOSED}'registration'))=?
                                GROUP BY w.id ORDER BY w.id DESC LIMIT ?
                            )
                            SELECT w.id,w.author,w.created,json_array_length(w.lines) AS total,m.count,r.payload
                            FROM remaining m JOIN registrations w ON w.id=m.id
                            JOIN design_rows r ON r.design=w.design AND r.line=m.first
                            ORDER BY w.id DESC""", (design, encode(REMAINING), int(closed), limit))
        result, names = [], works.names(db, "registration")
        for item in rows:
            work = dict(item)
            first = json.loads(work.pop("payload") or "{}")
            work["origin"] = ".".join(filter(None, (first.get(key) for key in ("system", "table", "column"))))
            result.append({**work, "name": names.get(work["id"], ""), "states": {}, "tables": []})
        listed = {work["id"]: work for work in result}
        for item in db.execute("""SELECT w.id,r.state,json_extract(r.payload,'$.system') AS system,json_extract(r.payload,'$.table') AS name
                                  FROM registrations w CROSS JOIN json_each(w.lines) l
                                  CROSS JOIN design_rows r ON r.design=w.design AND r.line=l.value
                                  WHERE w.id IN (SELECT value FROM json_each(?)) ORDER BY l.key""", (encode(list(listed)),)):
            work = listed[item["id"]]
            work["states"][item["state"]] = work["states"].get(item["state"], 0) + 1
            path = ".".join(filter(None, (item["system"], item["name"])))
            if path and path not in work["tables"]:
                work["tables"].append(path)
        return result


def linked_documents(db, rows):
    """행의 테이블·컬럼 식별자가 나오는 업무 자료. 자료마다 몇 행과 이어지는지 센다."""
    tokens = defaultdict(set)
    for row in rows:
        for value in (row.get("column", ""), row.get("table", "")):
            token = value.strip().upper()
            if len(token) >= 4:
                tokens[token].add(row["line"])
    if not tokens:
        return []
    marks = ",".join("?" * len(tokens))
    found = defaultdict(lambda: (set(), set()))
    for item in db.execute(f"""SELECT k.source,k.token FROM source_keys k JOIN source_files f ON f.source=k.source
                               WHERE k.token IN ({marks})""", list(tokens)):
        names, lines = found[item["source"]]
        names.add(item["token"])
        lines.update(tokens[item["token"]])
    ranked = sorted(found.items(), key=lambda kv: (-len(kv[1][1]), kv[0]))[:DOCUMENTS]
    return [{"id": source, "tokens": sorted(names)[:6], "rows": len(lines)} for source, (names, lines) in ranked]


def _present(db, documents):
    """지금도 있는 자료만. 고른 뒤 지운 자료는 빼고 순서는 유지한다."""
    alive = {r[0] for r in db.execute("SELECT source FROM source_files WHERE source IN (SELECT value FROM json_each(?))", (encode(documents),))}
    return [source for source in documents if source in alive]


def _selection(db, work, linked=None):
    if work["documents"] is not None:
        return _present(db, json.loads(work["documents"]))
    if linked is None:
        linked = linked_documents(db, [_row(db, work["design"], n) for n in json.loads(work["lines"])])
    return [d["id"] for d in linked]


def context_key(store, db, work, documents):
    ids = sorted(documents)
    files = db.execute("""SELECT s.id,s.digest,i.digest,f.error FROM sources s JOIN source_files f ON f.source=s.id
                          LEFT JOIN passage_indexes i ON i.source=s.id
                          WHERE s.id IN (SELECT value FROM json_each(?)) ORDER BY s.id""", (encode(ids),))
    versions = [(store.read(k, db) or {}).get("fingerprint") for k in ("words", "terms", "domains")]
    data = [registration_prompts.COMBINED_VERSION, work["prompt"], ids, [tuple(r) for r in files], library.places(store, ids, db), versions]
    return hashlib.sha256(encode(data).encode()).hexdigest()


def view(store, rid):
    with store.session() as db:
        work = _work(db, rid)
        lines = json.loads(work["lines"])
        rows = [_row(db, work["design"], line) for line in lines]
        revisit = {r[0] for r in db.execute("SELECT line FROM registration_linked WHERE registration=?", (rid,))}
        stored = {r["line"]: json.loads(r["payload"]) for r in
                  db.execute("SELECT line,payload FROM registration_rows WHERE registration=?", (rid,))}
        linked = linked_documents(db, rows)
        info = designs.metadata(db, work["design"])
        chosen = _selection(db, work, linked)
        context = context_key(store, db, work, chosen)
        mark = works.mark(db, "registration", rid)
        waiting = [r[0] for r in db.execute("""SELECT c.name FROM changes c JOIN batches b ON b.id=c.batch
                                                WHERE b.kind='words' AND c.status='pending' AND c.action='add'""")]
        words = (store.read("words", db) or {}).get("fingerprint")
    names = library.places(store, [d["id"] for d in linked] + chosen)
    lexicon = store.lexicon()
    for row in rows:
        if row["name"]:
            row["compare"] = naming.similar_terms(lexicon, row["name"], row["abbr"], english=row.get("english", ""))
            row["pieces"] = pieces_of(row["name"], lexicon)
    for proposal in stored.values():
        for kind in ("standard", "nonstandard", "dictionary"):
            for candidate in proposal.get(kind, []):
                candidate["pieces"] = pieces_of(candidate["name"], lexicon)
    return {"id": rid, "words": words, "pending_words": waiting, "design": info, "author": work["author"], "created": work["created"], **mark,
            "prompt": work["prompt"], "documents": chosen, "context": context,
            "removed_documents": len(json.loads(work["documents"])) - len(chosen) if work["documents"] is not None else 0,
            "linked": [{**d, **names.get(d["id"], {})} for d in linked],
            "names": {str(k): v.get("자료", "") for k, v in names.items()},
            "rows": [{**row, "revisit": row["line"] in revisit, "proposal": stored.get(row["line"])} for row in rows]}


def configure(store, rid, body):
    with store.session(write=True) as db:
        work = _work(db, rid)
        check_context(store, db, work, body.context)
        known = {r[0] for r in db.execute("SELECT source FROM source_files")}
        if not set(body.documents) <= known:
            raise HTTPException(409, "업무 자료가 바뀌었습니다. 자료를 다시 골라 주세요.")
        db.execute("UPDATE registrations SET prompt=?,documents=? WHERE id=?",
                   (body.prompt.strip(), json.dumps(list(dict.fromkeys(body.documents))[:DOCUMENTS]), rid))
    return view(store, rid)


def context_tokens(row, queries=()):
    tokens = [row.get("column", ""), row.get("table", ""), *queries, *row.get("column", "").split("_"),
              *re.findall(r"[가-힣]{2,}", row.get("korean", "") + " " + row.get("source_definition", ""))]
    return list(dict.fromkeys(name_key(t).lower() for t in tokens if len(name_key(t)) > 1))[:10]


def _context(db, documents, row, limit=8, queries=()):
    tokens = context_tokens(row, queries)
    if not documents or not tokens:
        return []
    if db.execute("SELECT 1 FROM passage_indexes WHERE sheet=1 AND source IN (SELECT value FROM json_each(?))",
                  (encode(documents),)).fetchone():
        return evidence.ranked(db, documents, row, tokens, [])[:limit]
    scores = " + ".join("CASE WHEN instr(replace(lower(p.body),' ',''),?) THEN ? ELSE 0 END" for _ in tokens)
    params = [v for t in tokens for v in (t, min(len(t), 15))]
    marks = ",".join("?" * len(documents))
    rows = db.execute(f"""SELECT p.id,p.source,p.location,p.body,s.title,{scores} AS score FROM passages p
                          JOIN sources s ON s.id=p.source WHERE p.source IN ({marks}) AND score>0
                          ORDER BY score DESC,p.id LIMIT ?""", (*params, *documents, limit))
    return [dict(r) for r in rows]


SPACING = """name은 단어 단위로 띄어 쓴다. 예를 들어 지점 ID, 사업장 ID처럼 쓴다. 미등록 업무 표현도 의미 단위로 띄어 쓴다.
"""
NEW_TERMS = """비표준 용어는 기존 용어 사전에 없는 새 조합이다. 등록 단어를 먼저 쓰고, 뜻을 담을 단어가 없으면 단어 사전에 없는 현장 표현도 넣는다.
미등록 단어라는 이유로 제외하거나 표준어로 바꾸지 않는다. 적절한 비표준 후보가 없으면 빈 배열을 준다.
비표준 후보는 컬럼을 직역하는 데 그치지 말고 업무 대상과 저장하는 값의 성격이 드러나는 이름을 먼저 제시한다.
유형·구분으로 끝나면 원천 설명, 원천 도메인, 관련 열과 업무 자료에서 분류 코드인지 식별 번호인지 확인한다.
예를 들어 배송 유형은 분류표 값이면 배송 유형 코드, 유형별 식별 번호면 배송 유형 번호다. 작업 일정 구분도 구분 코드나 구분 번호인지 살핀다.
양쪽 해석이 가능하면 각각의 단서와 가정을 reason에 구별해 적는다. 자료형만으로 단정하거나 코드·번호를 일괄로 덧붙이지 않는다.
자체 검토에서도 더 구체적으로 고칠 근거가 있으면 비표준 후보를 보완한다.
"""


def pieces_of(name, lexicon):
    """화면이 표준 단어와 비표준 단어를 나눠 그릴 조각. 승인된 용어는 나누지 않는다."""
    return [] if name_key(name) in lexicon.term_groups else naming.term_pieces(name, lexicon)


class Finisher:
    """후보 이름에 사전으로 단어 조합·영문명·영문 약어·도메인·비교 항목을 붙인다."""

    def __init__(self, store, *, respace=True, db=None):
        self.respace = respace
        self.lexicon = store.lexicon(db)
        self.groups = defaultdict(list)
        for domain in (store.read("domains", db) or {}).get("entries", []):
            self.groups[name_key(domain["name"])].append(domain_label(domain))

    def __call__(self, item, origin, *, column=""):
        name = re.sub(r"\s+", " ", item["name"]).strip()
        if self.respace and NAME.fullmatch(spaced := naming.spaced_name(name, self.lexicon, column)):
            name = spaced
        result = naming.abbreviate_one(name, self.lexicon)
        pieces = naming.term_pieces(name, self.lexicon) if "unknown_word" in result["codes"] else result["pieces"]
        unknown = [p["text"] for p in pieces if p["kind"] == "unknown"]
        parts = [p["name"] or p["text"] for p in pieces]
        last = name_key(parts[-1]) if parts else ""
        choices = self.groups.get(last, [])
        abbr = "" if unknown else result["abbr"]
        words = {name_key(p): {"english": found[0][0].english} for p in parts
                 if (found := self.lexicon.names.get(name_key(p)))}
        english = "" if unknown else links.computed(words, parts, "english")
        term = self.lexicon.terms_by_name.get(name_key(name))
        definition = item["definition"]
        if term:
            abbr = term.abbr or abbr
            english = term.english or english
            definition = term.description or definition
            if term.domain:
                choices = [term.domain]
        draft = {}
        if len(choices) > 1 and item.get("domain") in choices:
            draft["domain"] = item["domain"]
        origins = {"name": "ai", "definition": "term" if term and term.description else "ai", "words": "ai" if unknown else "words",
                   "abbr": "term" if term and term.abbr else "words", "english": "term" if term and term.english else "words",
                   "domain": "term" if term and term.domain else "domain"}
        origins.update({key: "ai" for key in draft})
        return {"name": name, "origin": origin, "origins": origins, "definition": definition, "reason": item.get("reason", ""),
                "words": "+".join(parts), "abbr": abbr, "english": english, "draft_fields": draft,
                "comparison": assist.string(item.get("comparison")), "pieces": pieces_of(name, self.lexicon),
                "cautions": naming.cautions(parts, self.lexicon), "unknown": unknown, "domain": choices[0] if len(choices) == 1 else "", "domains": choices,
                "compare": naming.similar_terms(self.lexicon, name, abbr or draft.get("abbr", ""), english=english),
                **({"citation": item["citation"], "target": item["target"]} if item.get("citation") and item.get("target") else {})}


def _terms(obj):
    out = []
    for item in assist.objects(obj, "terms", CHOICES):
        name, text = item.get("name"), assist.string(item.get("definition"), 500)
        if isinstance(name, str) and NAME.fullmatch(name.strip()) and re.search("[가-힣]", name) and text:
            out.append({**item, "name": name.strip(), "definition": text, "reason": assist.string(item.get("reason"))})
    return out


def _sorted(groups, hits, finish, known=(), *, column=""):
    """모델이 낸 후보를 용어 사전으로 가른다. 승인된 용어면 표준 용어 추천, 아니면 비표준 용어 추천이다.
    기존 용어라고 답했지만 사전에 없는 이름은 원문 인용이 맞을 때만 비표준 쪽에 남긴다."""
    found = {"standard": [], "nonstandard": []}
    seen = {name_key(c["name"]) for c in known}
    for claimed, items in groups:
        for item in items:
            key = name_key(item["name"])
            if key in seen:
                continue
            cited = {k: v for k, v in item.items() if k not in ("citation", "target")}
            if item.get("quote"):
                try:
                    proof = metrics.citation(item, hits)
                    cited.update(citation=f'{proof["title"]} · {proof["location"]} “{proof["quote"]}”',
                                 target={"source": proof["source"], "passage": proof["id"], "quote": proof["quote"]})
                except HTTPException:
                    pass
            kind = "standard" if key in finish.lexicon.term_groups else "nonstandard"
            if claimed == "standard" and kind == "nonstandard" and "target" not in cited:
                continue
            seen.add(key)
            found[kind].append(finish(cited, kind, column=column))
    names = {name_key(c["name"]) for c in found["nonstandard"]}

    def has_more_specific(candidate):
        key = name_key(candidate["name"])
        return key.endswith(("유형", "구분")) and any(key + suffix in names for suffix in ("코드", "번호"))

    found["nonstandard"].sort(key=has_more_specific)
    return found


SHORTLIST = 12


def _lookup(finish, row, queries):
    lex = finish.lexicon
    keys = dict.fromkeys(name_key(k) for k in [row["column"], row.get("korean", ""), row["name"],
                                              *queries, *row.get("candidates", []), *row["column"].split("_")] if k)
    terms, words = {}, {}
    for key in keys:
        for group in (lex.term_groups, lex.terms_by_abbr, lex.terms_by_english):
            for term in group.get(key, [])[:4]:
                terms[term.line] = [term.name, term.abbr, term.domain, term.description[:200]]
        for group in (lex.names, lex.abbrs, lex.english):
            for word, _ in group.get(key, [])[:4]:
                words[word.name] = [word.name, word.english, word.abbr]
    texts = [row.get("korean", ""), row["name"], *queries, *row.get("candidates", []), *words]
    for term in lex.related_terms([text for text in texts if re.search("[가-힣]", text)], SHORTLIST):
        terms.setdefault(term.line, [term.name, term.abbr, term.domain, term.description[:200]])
    return {"용어": list(terms.values())[:SHORTLIST], "단어": list(words.values())[:20]}


REVIEW = """추천 결과를 원천·근거와 대조하여 의미 오류, 중복, 도메인 적합성을 검토한다.
비표준 표현은 사전 규칙 위반으로 감점하지 않는다. note에 검토 의견과 수정 이유를 한두 문장으로 적는다.
수정이 필요하면 standard 또는 nonstandard에 교체할 후보 목록을 완전하게 적고, 유지할 쪽은 생략한다.
표준 후보는 사전의 용어 목록에 있는 이름만 쓴다. 뒷받침하는 근거가 있으면 id와 연속 원문 quote를 함께 쓴다.
{"note":"검토 의견","standard":[{"name":"","definition":"","domain":"","comparison":"","reason":"","id":1,"quote":""}],
"nonstandard":[{"name":"","definition":"","domain":"","comparison":"","reason":""}]}"""


def inputs(store, row, hits, queries, instruction, *, additional="", finish=None):
    column = {"시스템": row.get("system", ""), "스키마": row.get("schema", ""), "테이블": row.get("table", ""),
              "컬럼": row["column"], "자료형": row.get("datatype", ""), "기존 한글명": row.get("korean", ""),
              "기존 설명": row.get("source_definition", "")}
    finish = finish or Finisher(store)
    if row.get("source_domain"):
        column["원천 도메인"] = row["source_domain"]
    context = {"컬럼": column, "근거": assist.placed(store, hits)}
    if instruction:
        context["기본 지시"] = instruction
    if additional:
        context["추가 지시"] = additional
    registration_stream.stage("dictionary")
    dictionary = _lookup(finish, row, queries)
    groups = sorted(finish.groups, key=lambda k: not any(k in name_key(q) for q in [*queries, row["name"]]))
    payload = {**context, "사전": dictionary, "도메인 후보": [d for k in groups for d in finish.groups[k]][:80]}
    known = [finish.lexicon.names[name_key(item[0])][0][0] for item in dictionary["단어"]]
    if relations := naming.word_relations(finish.lexicon, known):
        payload["단어 관계"] = context["단어 관계"] = relations
    return finish, context, payload


NO_TERM = "기존 용어 사전에서 뜻이 맞는 용어를 찾지 못했습니다."


def recommend(stage, chat, inputs, hits, proposal, errors, *, strict=False):
    finish, context, payload = inputs
    column = context["컬럼"]["컬럼"]
    sent = set()
    if stage == "standard":
        if not hits:
            errors[stage] = "고른 업무 자료에서 이 컬럼과 맞는 구간을 찾지 못했습니다."
            return
        obj = metrics.ask(stage, chat, SPACING + STANDARD, payload, sent=sent)
        found = _sorted([(stage, _terms(obj))], [h for h in hits if h["id"] in sent], finish, column=column)
        proposal.update(found)
        if not found["standard"] and not found["nonstandard"]:
            errors[stage] = NO_TERM
    elif stage == "nonstandard":
        obj = metrics.ask(stage, chat, SPACING + NEW_TERMS + NONSTANDARD, context)
        items = _terms(obj)
        found = _sorted([(stage, items)], hits, finish, proposal["standard"] + proposal[stage], column=column)
        proposal["standard"] = proposal["standard"] + found["standard"]
        proposal[stage] = proposal[stage] + found[stage]
        if not items and obj.get("terms") != []:
            errors[stage] = "모델이 추정할 단서를 찾지 못했습니다."
    elif stage == "review":
        verdict = metrics.ask(stage, chat, SPACING + NEW_TERMS + REVIEW, {**payload, "후보": proposal}, sent=sent)
        hits = [h for h in hits if h["id"] in sent]
        proposal["review"] = assist.string(verdict.get("note"), 600)
        if not proposal["review"]:
            errors[stage] = "검토 의견을 받지 못해 최초 후보를 유지했습니다."
            return
        for kind in ("standard", "nonstandard"):
            if not verdict.get(kind):
                continue
            items = _terms({"terms": verdict[kind]})
            revised = _sorted([(kind, items)], hits, finish, column=column)[kind]
            if revised and (not strict or len(revised) == len(verdict[kind])):
                proposal[kind] = revised
                errors.pop(kind, None)
            else:
                errors[stage] = "수정안 검증 실패 · 해당 후보는 최초 추천을 유지했습니다."


def search_words(finish, row, instruction):
    words = []
    for part in row["column"].split("_")[:5]:
        key = name_key(part)
        for word, _ in (finish.lexicon.abbrs.get(key) or finish.lexicon.english.get(key, []))[:2]:
            words.extend([word.name, *word.synonyms[:2]])
    words.extend(re.findall(r"[가-힣]{2,}|[a-zA-Z][a-zA-Z0-9_]+", instruction)[:8])
    return words


def relevant(hits):
    ordered = sorted(hits, key=lambda h: -h["score"])
    direct = [h for h in ordered if h["reason"].startswith("컬럼")]
    if not direct:
        return ordered[:3]
    return (direct + [h for h in ordered if not h["reason"].startswith("컬럼")][:1])[:4]


def glance(hit, row, queries=(), width=96):
    """찾은 구간에서 그 컬럼을 말하는 문장과 맞은 낱말. 컬럼, 검색어, 한글명 순으로 찾고 없으면 자리만 알린다."""
    lines = [line for raw in hit["body"].splitlines() if (line := raw.strip(" -*#|>\t").replace("`", ""))]
    words = [row["column"], *queries, row.get("korean") or ""]
    patterns = [re.compile(r"[\s_]*".join(map(re.escape, letters)), re.I) for w in words if len(letters := re.sub(r"[\s_]", "", w)) > 1]
    text, found = next(((line, m) for pattern in patterns for line in lines if (m := pattern.search(line))), ("", None))
    start = max(0, min(found.start() - 24, len(text) - width)) if found else 0
    return {"title": hit["title"], "location": hit["location"], "source": hit["source"], "passage": hit["id"],
            "text": ("…" if start else "") + text[start:start+width] + ("…" if start + width < len(text) else ""),
            "mark": found.group() if found else ""}


def dictionary_candidates(finish, row, standard):
    result = columns.analyze(finish.lexicon, row["column"], row.get("korean", ""), row.get("system", ""), row.get("table", ""), row.get("schema") or "")
    seen = {name_key(item["name"]) for item in standard}
    found = []
    for name in [result["name"], *result["candidates"]]:
        key = name_key(name)
        if not NAME.fullmatch(name) or not re.search("[가-힣]", name) or key in seen:
            continue
        seen.add(key)
        term = finish.lexicon.terms_by_name.get(key)
        resolved = columns.resolve(finish.lexicon, name)
        if not term and (resolved["basis"] != "단어 조합" or key != name_key(resolved["name"])):
            continue
        origin = "term" if term else "words"
        candidate = finish({"name": name, "definition": term.description if term else ""}, "dictionary", column=row["column"])
        candidate["origins"].update(name=origin, definition=origin)
        candidate["basis"] = "용어 사전" if term else "단어 조합"
        found.append(candidate)
        if len(found) == 3:
            break
    return found


class FormatFailure(HTTPException):
    code = "format"


def _combined_items(reply, *, check_format=False):
    kinds = ("standard", "nonstandard")
    lists = [reply[kind] for kind in kinds if kind in reply]
    if not any(isinstance(value, list) for value in lists):
        if not check_format:
            raise HTTPException(422, "추천 목록을 받지 못했습니다. 이 행을 다시 추천해 주세요.")
        raise assist.InvalidReply()
    items = {kind: [{k: item[k] for k in ("name", "definition", "reason", "id", "quote") if k in item}
                    for item in _terms({"terms": reply.get(kind)})] for kind in kinds}
    if check_format and not any(items.values()) and any(value != [] for value in lists):
        raise assist.InvalidReply()
    return items


def combined(chat, prepared, hits, proposal, errors, *, before_retry=None):
    finish, _, payload = prepared
    row = payload["컬럼"]
    dictionary = payload["사전"]
    dictionary["용어"] = [item[:3] + [item[3][:100]] for item in dictionary["용어"]]
    dictionary["단어"] = dictionary["단어"][:10]
    hints = [row["기존 한글명"], *(v[0] for values in dictionary.values() for v in values)]
    payload["도메인 후보"] = [label for key, labels in finish.groups.items()
                           if any(name_key(value).endswith(key) for value in hints) for label in labels][:10]
    for ref, hit in zip(payload["근거"], hits):
        ref.update(위치=hit["location"], 일치=hit["reason"])
    sent = set()
    simple = before_retry is not None and not hits
    task = registration_prompts.DICTIONARY_ONLY if simple else registration_prompts.COMBINED
    try:
        reply = metrics.ask("combined", chat, task, payload, sent=sent, whole=True)
        items = _combined_items(reply, check_format=simple)
    except assist.InvalidReply:
        if not simple:
            raise
        registration_stream.stage("retry_format")
        before_retry()
        try:
            reply = metrics.ask("combined", chat, registration_prompts.RETRY_TERMS, payload)
            if "terms" in reply and "standard" not in reply and "nonstandard" not in reply:
                reply = {"standard": [], "nonstandard": reply["terms"]}
            items = _combined_items(reply, check_format=True)
        except assist.InvalidReply:
            raise FormatFailure(422, "간단한 형식으로 한 번 더 요청했지만 모델 답변을 읽지 못했습니다. 사전 후보를 고르거나 확정 용어를 직접 입력하세요.")
    proposal.update(_sorted(items.items(), [h for h in hits if h["id"] in sent], finish, column=row["컬럼"]))
    proposal["review"] = assist.string(reply.get("note"), 600)
    if not proposal["standard"]:
        errors["standard"] = NO_TERM
    if not proposal["nonstandard"] and reply.get("nonstandard") != [] and not items["nonstandard"]:
        errors["nonstandard"] = "비표준 후보의 이름과 설명을 확인할 수 없습니다."


def suggest(store, rid, line, chat, options=None):
    compact = options and options.compact
    with store.session() as db:
        work = _work(db, rid)
        lines = json.loads(work["lines"])
        if line not in lines:
            raise HTTPException(404, "이 신청에 없는 행입니다.")
        row = _row(db, work["design"], line)
        if row["state"] not in OPEN or (options and options.version != row["version"]):
            raise HTTPException(409, "원천 행이 바뀌었습니다. 최신 값을 확인하세요.")
        documents = _selection(db, work)
        queries = options.queries if options else []
        registration_stream.stage("search")
        instruction = "\n".join(filter(None, [work["prompt"], options.instruction if options else ""]))
        finish = Finisher(store, db=db)
        if compact:
            context = context_key(store, db, work, documents)
            if options.context and options.context != context:
                raise HTTPException(409, "추천에 쓰는 자료나 지시·사전이 바뀌었습니다. 작업표를 새로고침하세요.")
            extra = search_words(finish, row, instruction)
            hits = relevant(evidence.ranked(db, documents, row, context_tokens(row, queries), extra))
        else:
            hits = _context(db, documents, row, queries=queries)
    registration_stream.found("evidence", len(hits), sorted((glance(h, row, queries) for h in hits), key=lambda item: not item["text"]))
    prepared = inputs(store, row, hits, queries, work["prompt"], additional=options.instruction if options else "", finish=finish)
    entries = prepared[2]["사전"]
    registration_stream.found("dictionary", sum(map(len, entries.values())),
                              [{"name": t[0], "abbr": t[1], "term": True} for t in entries["용어"]] +
                              [{"name": w[0], "abbr": w[2], "term": False} for w in entries["단어"]])
    proposal, errors = {"standard": [], "nonstandard": []}, {}
    facts = dict(version=row["version"], prompt=work["prompt"], documents=documents, queries=queries, hits=len(hits), instruction=instruction)

    def matches():
        return sum(map(len, prepared[2]["사전"].values()))

    if compact:
        known = {**proposal, **facts, "context": context, "dictionary": dictionary_candidates(finish, row, []), "matches": matches()}
        registration_stream.early(known)

        def before_retry():
            with store.session() as db:
                latest, _ = _editable(db, rid, line, row["version"])
                check_context(store, db, latest, context)

        try:
            combined(chat, prepared, hits, proposal, errors, before_retry=before_retry)
        except HTTPException as exc:
            if isinstance(exc, (assist.ThinkingOnly, assist.OutputLimit)):
                reason = exc.detail if isinstance(exc, assist.ThinkingOnly) else "답이 출력 한도에서 잘렸습니다. 이 행을 다시 추천하거나 다른 모델을 고르세요."
                exc = assist.LimitReached(422, reason)
            if isinstance(exc, FormatFailure):
                known["format_error"] = True
            registration_stream.check()
            _keep_known(store, rid, line, row, {**known, "errors": {"model": exc.detail}, "at": now()})
            raise exc
        proposal.update(context=context, dictionary=dictionary_candidates(finish, row, proposal["standard"]))
    else:
        for stage in ("standard", "nonstandard", "review"):
            if stage == "review" and not (options and any(proposal.values())):
                break
            try:
                recommend(stage, chat, prepared, hits, proposal, errors)
            except HTTPException as exc:
                if stage == "nonstandard" and exc.status_code == 409:
                    raise
                errors[stage] = exc.detail
    for candidate in (*proposal["standard"], *proposal["nonstandard"]):
        if "target" in candidate:
            candidate["target"]["token"] = row["column"]
    proposal.update(facts, errors=errors, at=now(), matches=matches())
    registration_stream.check()
    with store.session(write=True) as db:
        designs.checked(db, work["design"], line, row["version"])
        latest = _work(db, rid)
        if (any(latest[k] != work[k] for k in ("prompt", "documents")) or
                compact and context != context_key(store, db, latest, _selection(db, latest))):
            raise HTTPException(409, "맥락 문서 또는 지시가 변경됐습니다. 다시 추천해 주세요.")
        db.execute("INSERT OR REPLACE INTO registration_rows VALUES(?,?,?)", (rid, line, encode(proposal)))
    return proposal


def _keep_known(store, rid, line, row, known):
    """모델이 실패한 행에도 사전 후보를 남긴다. 같은 맥락에서 이미 받은 추천은 덮지 않는다."""
    if not known["dictionary"] and not known.get("format_error"):
        return
    with store.session(write=True) as db:
        work, _ = _editable(db, rid, line, row["version"])
        check_context(store, db, work, known["context"])
        saved = db.execute("SELECT payload FROM registration_rows WHERE registration=? AND line=?", (rid, line)).fetchone()
        previous = json.loads(saved[0]) if saved else {}
        if previous.get("context") == known["context"] and "model" not in previous.get("errors", {}):
            return
        db.execute("INSERT OR REPLACE INTO registration_rows VALUES(?,?,?)", (rid, line, encode(known)))


def _editable(db, rid, line, version):
    work = _work(db, rid)
    if line not in json.loads(work["lines"]):
        raise HTTPException(404, "이 신청에 없는 행입니다.")
    return work, designs.checked(db, work["design"], line, version)


def check_context(store, db, work, expected):
    if expected and context_key(store, db, work, _selection(db, work)) != expected:
        raise HTTPException(409, "업무 자료·지시·사전이 바뀌었습니다. 새로고침한 뒤 신청 용어와 근거를 확인하세요.")


UNCITED = "인용할 업무 자료가 없어 구성 단어의 뜻으로 쓴 설명입니다. 확인하세요."
DESCRIBE = """확정된 용어의 업무 뜻을 한국어 한 문장으로 쓴다. 구성 단어의 뜻과 원천 컬럼, 근거에 맞춘다.
단어 관계의 금칙어는 그 단어의 뜻으로 쓰지 않고, 유의어는 뜻을 구별해 쓴다. 용어 이름을 되풀이하거나 모르는 사실을 더하지 않는다.
컬럼의 뜻을 직접 설명하는 근거가 있으면 id와 연속 원문 3~160자 quote를 함께 쓴다. 그런 근거가 없으면 구성 단어의 뜻만 이어서 쓰고
코드 값·시점·부서 같은 업무 사실은 짐작해 넣지 않는다. 구성 단어의 뜻도 없을 때만 definition을 빈 문자열로 둔다.
{"definition":"설명","id":1,"quote":"원문"}"""


def finalize(store, rid, line, chat, body):
    """확정 용어의 영문명·영문 약어·도메인을 사전으로 채우고 용어 설명을 쓴다. 신청 검토를 열 때 부르며, 사람이 쓴 값은 두고 같은 맥락에서는 다시 만들지 않는다."""
    with store.session() as db:
        work, row = _editable(db, rid, line, body.version)
        check_context(store, db, work, body.context)
        if not row["name"]:
            raise HTTPException(422, f"{line}행의 확정 용어를 먼저 정하세요.")
        finish = Finisher(store, db=db, respace=False)
        if found := naming.nonstandard(row["name"], finish.lexicon):
            if any(piece.get("uncertain") for piece in found):
                raise HTTPException(409, f"{line}행 확정 용어의 단어 경계를 확인하고 단어 사이를 띄어 주세요.")
            raise HTTPException(409, f"{line}행에 표준 단어가 아닌 말이 있습니다 · " + ", ".join(p["text"] for p in found))
        documents = _selection(db, work)
        context = context_key(store, db, work, documents)
        origins = row["origins"] = designs.provenance(row)
        term = finish.lexicon.terms_by_name.get(name_key(row["name"]))
        before = encode(row)
        values = finish({"name": row["name"], "definition": row["definition"]}, "final")
        for key in ("english", "abbr", "domain"):
            if values[key] and not (origins.get(key) == "manual" and row.get(key)) and (key != "domain" or not row["domain"]):
                row[key], origins[key] = values[key], values["origins"][key]
        row["words"] = values["words"]
        mark = hashlib.sha256(encode([row["name"], row["abbr"], row["domain"], context]).encode()).hexdigest()
        wanted = not (origins.get("definition") == "manual" and row["definition"] or term and term.description or row.get("described") == mark)
        picked = origins.get("definition") == "ai" and row["definition"] and row.get("recommendation_context") == context
        shared = _shared(db, work, row, mark) if wanted and not documents and not picked and not row.get("definition") else None
        wanted = wanted and not shared
        hits = relevant(evidence.ranked(db, documents, row, context_tokens(row), search_words(finish, row, work["prompt"]))) if wanted and chat and not picked else []
    notice = ""
    if term and term.description and origins.get("definition") != "manual":
        if row["definition"] != term.description:
            row.update(citation="", target=None)
        row["definition"], origins["definition"] = term.description, "term"
    elif shared:
        row.update(shared, described=mark)
        origins["definition"] = "ai"
    elif wanted and picked:
        row["described"] = mark
    elif wanted:
        notice = _describe(store, chat, row, hits, finish, values, work["prompt"], mark)
    if encode(row) == before:
        with store.session() as db:
            return {**_row(db, work["design"], line), "pieces": values["pieces"], "domains": values["domains"], "notice": notice}
    with store.session(write=True) as db:
        work, _ = _editable(db, rid, line, body.version)
        if context_key(store, db, work, _selection(db, work)) != context:
            raise HTTPException(409, "업무 자료·지시·사전이 바뀌었습니다. 새로고침한 뒤 다시 검토하세요.")
        return {**_save(db, work["design"], row, finish.lexicon), "domains": values["domains"], "notice": notice}


def _shared(db, work, row, mark):
    """같은 규격에서 근거 인용 없이 생성한 설명만 공유한다."""
    found = db.execute("""SELECT payload FROM design_rows WHERE design=? AND line IN (SELECT value FROM json_each(?))
                          AND line!=? AND json_extract(payload,'$.described')=? ORDER BY line LIMIT 1""",
                       (work["design"], work["lines"], row["line"], mark)).fetchone()
    if not found:
        return None
    other = json.loads(found[0])
    if (not other["definition"] or other.get("citation") or other.get("target") or other.get("recommendation_context")
            or designs.provenance(other).get("definition") != "ai"):
        return None
    return {"definition": other["definition"], "citation": "", "target": None}


def _describe(store, chat, row, hits, finish, values, instruction, mark):
    if not chat:
        return "" if row["definition"] else "생성 모델이 연결되지 않았습니다. 용어 설명을 직접 입력하세요."
    words = [found[0][0] for part in values["words"].split("+") if (found := finish.lexicon.names.get(name_key(part)))]
    payload = {"기본 지시": instruction, "용어": row["name"], "구성 단어": [{"단어": w.name, "뜻": w.description[:200]} for w in words],
               "컬럼": {"시스템": row.get("system", ""), "테이블": row.get("table", ""), "컬럼": row["column"], "자료형": row.get("datatype", ""),
                      "기존 한글명": row.get("korean", ""), "기존 설명": row.get("source_definition", "")},
               "근거": assist.placed(store, hits)}
    if relations := naming.word_relations(finish.lexicon, words):
        payload["단어 관계"] = relations
    sent = set()
    try:
        result = metrics.ask("describe", chat, DESCRIBE, payload, sent=sent, whole=True)
    except HTTPException as exc:
        return f"용어 설명을 만들지 못했습니다 · {exc.detail}"
    text = assist.string(result.get("definition"), 2000)
    if not text:
        return "용어 설명을 쓸 단서를 찾지 못했습니다. 직접 입력하세요."
    row.update(definition=text, described=mark, citation="", target=None)
    row["origins"]["definition"] = "ai"
    if result.get("quote"):
        try:
            proof = metrics.citation(result, [h for h in hits if h["id"] in sent])
        except HTTPException:
            return UNCITED
        row["target"] = {"source": proof["source"], "passage": proof["id"], "quote": proof["quote"], "token": row["column"]}
        row["citation"] = f'{proof["title"]} · {proof["location"]} “{proof["quote"]}”'
        return ""
    return UNCITED


def _name(value):
    name = re.sub(r"\s+", " ", value).strip()
    if not NAME.fullmatch(name) or not re.search("[가-힣]", name):
        raise HTTPException(422, "용어는 한글을 포함해 80자 이내로 입력하세요.")
    return name


def _save(db, design, row, lexicon):
    row.pop("draft", None)
    designs.save(db, design, row)
    designs.bump(db, design)
    saved = _row(db, design, row["line"])
    saved["compare"] = naming.similar_terms(lexicon, row["name"], row["abbr"], english=row.get("english", "")) if row["name"] else []
    saved["pieces"] = pieces_of(row["name"], lexicon) if row["name"] else []
    return saved


def edit_cell(store, rid, line, body):
    with store.session(write=True) as db:
        lexicon = store.lexicon(db)
        work, row = _editable(db, rid, line, body.version)
        key, value = body.field, body.value.strip()
        row["origins"] = designs.provenance(row)
        if key in ("standard", "nonstandard", "name"):
            name = _name(value)
            if name != row["name"]:
                manual = {k: row[k] for k in ("english", "abbr") if row["origins"].get(k) == "manual" and row.get(k)}
                designs.rename(row, name, designs.Recommendations(links.catalog(store, db), lexicon))
                row.update(manual)
                row["origins"].update({k: "manual" for k in manual})
            row.update(manual_column=key, basis="직접 수정", citation="", target=None)
            row.pop("recommendation_context", None)
            row["origins"]["name"] = "manual"
        else:
            if key == "abbr":
                value = value.upper()
                if value and (len(value) > 128 or not TERM_ABBR.fullmatch(value)):
                    raise HTTPException(422, "약어는 영문으로 시작하고 영문·숫자·밑줄로 입력하세요.")
            if key in ("english", "domain") and len(value) > 200:
                raise HTTPException(422, "영문명과 도메인은 200자 이내로 입력하세요.")
            row[key] = value
            row["origins"][key] = "manual"
            if key in ("definition", "domain"):
                row.setdefault("manual", {})[key] = value
            if not row["basis"].startswith("AI"):
                row["basis"] = "직접 수정"
        row["reviewed"] = True
        return _save(db, work["design"], row, lexicon)


def choose(store, rid, line, body):
    """고른 후보(또는 직접 고친 값)를 원천 마스터의 그 행에 적는다. 영문 약어는 사전으로 다시 계산한다."""
    with store.session(write=True) as db:
        work, row = _editable(db, rid, line, body.version)
        finish = Finisher(store, db=db, respace=False)
        lexicon = finish.lexicon
        name = _name(body.name)
        saved = db.execute("SELECT payload FROM registration_rows WHERE registration=? AND line=?", (rid, line)).fetchone()
        proposal = json.loads(saved[0]) if saved else {}
        candidate = next((i for i in proposal.get(body.origin, []) if i["name"] == name), {})
        if body.origin != "manual" and not body.confirm_replace and any(
                source == "manual" and key in {"name", "definition", "abbr", "english", "domain"}
                and row.get(key, "") != getattr(body, key).strip() for key, source in designs.provenance(row).items()):
            raise HTTPException(409, "직접 수정한 값이 있습니다. 추천으로 바꿀지 확인하세요.")
        if body.origin != "manual" and (body.context or proposal.get("context") or body.origin == "dictionary"):
            current = context_key(store, db, work, _selection(db, work))
            expected = candidate.get("target")
            if (not candidate or current != proposal.get("context") or (body.context and body.context != current)
                    or bool(expected) != bool(body.target)
                    or (expected and any(expected[k] != getattr(body.target, k) for k in ("source", "passage", "quote")))):
                raise HTTPException(409, "추천 또는 선택한 업무 자료·지시·사전이 바뀌었습니다. 다시 추천해 주세요.")
            row["recommendation_context"] = current
        else:
            row.pop("recommendation_context", None)
        if body.origin != "manual" or name != row["name"]:
            row.pop("manual_column", None)
        if body.origin == "standard" and name_key(name) not in lexicon.term_groups:
            raise HTTPException(409, "승인된 용어 사전에 없는 이름입니다. 비표준 용어 추천으로 고르세요.")
        row.pop("described", None)
        computed = finish({"name": name, "definition": ""}, "dictionary")
        abbr = body.abbr.strip().upper() or columns.resolve(lexicon, name)["abbr"]
        if abbr and not TERM_ABBR.fullmatch(abbr):
            raise HTTPException(422, "영문 약어 형식을 확인하세요.")
        basis = {"standard": "AI 표준 용어 추천", "nonstandard": "AI 비표준 추천",
                 "dictionary": candidate.get("basis")}.get(body.origin, "직접 수정")
        row.update(name=name, abbr=abbr, definition=body.definition.strip(), domain=body.domain.strip() or computed["domain"],
                   english=body.english.strip() or computed["english"], words=computed["words"],
                   basis=basis, reviewed=True, citation="", target=None)
        if body.target and body.origin != "manual":
            if body.target.source not in _selection(db, work) or len(body.target.quote.strip()) < 3:
                raise HTTPException(409, "추천의 인용 원문을 확인하세요.")
            hit = db.execute("SELECT s.title,p.location,p.body FROM passages p JOIN sources s ON s.id=p.source WHERE p.id=? AND s.id=?",
                             (body.target.passage, body.target.source)).fetchone()
            if not hit or body.target.quote not in hit["body"]:
                raise HTTPException(409, "인용한 원문을 확인할 수 없습니다. 다시 추천을 받아 주세요.")
            row["target"] = {**body.target.model_dump(), "token": row["column"]}
            row["citation"] = f'{hit["title"]} · {hit["location"]} “{body.target.quote}”'
        row["origins"] = {}
        row["manual"] = {}
        for key in ("name", "definition", "english", "abbr", "domain", "words"):
            value = candidate.get(key) or candidate.get("draft_fields", {}).get(key)
            source = candidate.get("origins", {}).get(key, "ai") if value == row[key] else "manual"
            if key == "words" and not candidate:
                source = "manual" if computed["unknown"] else "words"
            if key in ("english", "abbr", "domain") and not getattr(body, key).strip() and row[key]:
                source = computed["origins"][key]
            row["origins"][key] = source
            if source == "manual" and key in ("definition", "domain") and row[key]:
                row["manual"][key] = row[key]
        return _save(db, work["design"], row, lexicon)


def submit(store, rid, body, address):
    """이 신청에서 용어·약어를 갖춘 행만 거버넌스 승인으로 보낸다."""
    if not body.author.strip():
        raise HTTPException(422, "요청자를 입력하세요.")
    with store.session(write=True) as db:
        work = _work(db, rid)
        check_context(store, db, work, body.context)
        lines = json.loads(work["lines"])
        ready = dict(db.execute(
            "SELECT line,version FROM design_rows WHERE design=? AND line IN (" + ",".join("?" * len(lines)) + ") AND state IN ('ready','reviewed')",
            (work["design"], *lines)))
        if body.versions is not None and (not body.lines or set(body.versions) != set(body.lines) or
                                          any(ready.get(line) != version for line, version in body.versions.items())):
            raise HTTPException(409, "검토한 행이 바뀌었습니다. 새로고침 후 다시 확인하세요.")
        wanted = [line for line in body.lines if line in ready] if body.lines else list(ready)
        if not wanted:
            raise HTTPException(422, "신청할 수 있는 행이 없습니다. 용어와 영문 약어를 채운 행만 신청합니다.")
        if body.lines and (len(wanted) != len(body.lines) or len(set(wanted)) != len(wanted)):
            raise HTTPException(409, "선택한 행이 바뀌었습니다. 작업표를 다시 확인하세요.")
        info = designs.metadata(db, work["design"])
        rows = [json.loads(r[0]) for r in db.execute("""SELECT payload FROM design_rows
                WHERE design=? AND line IN (SELECT value FROM json_each(?)) ORDER BY line""", (work["design"], encode(wanted)))]
        return designs.enqueue_rows(store, db, info, rows, body, address)
