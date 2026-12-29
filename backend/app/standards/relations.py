"""승인 사전, 원천 경로, 업무 자료의 이웃과 인용 근거."""
from collections import defaultdict
from hashlib import sha256
import json
import re

from fastapi import HTTPException

from app.standards import columns, library, links
from app.standards.dictionary import domain_label, identity, name_key, short_path, source_path

DOCS = """SELECT s.id,s.title,s.digest,f.path FROM sources s
          JOIN source_files f ON f.source=s.id"""
PASSAGES = """SELECT p.id,p.source,p.location,p.body,s.digest FROM passages p
              JOIN sources s ON s.id=p.source JOIN source_files f ON f.source=s.id"""
IDENT = r"[A-Za-z_][A-Za-z0-9_$]*"
PATH = re.compile(rf"(?<![A-Za-z0-9_$]){IDENT}(?:\s*\.\s*{IDENT}){{1,3}}(?![A-Za-z0-9_$])")
TOKEN = re.compile(IDENT)
MATCH = ("직접 연결", "원천 경로 일치", "테이블·컬럼 일치", "컬럼명 후보", "약어 후보", "용어명 후보")


def _entry(data, line, version):
    if not data or version and data["fingerprint"] != version:
        raise HTTPException(409, "승인본이 바뀌었습니다. 사전에서 항목을 다시 선택하세요.")
    row = next((r for r in data["entries"] if r["line"] == line), None)
    if not row:
        raise HTTPException(404, "승인 사전에서 항목을 찾지 못했습니다.")
    return row


def _key(term):
    return json.dumps(identity("terms", term), ensure_ascii=False)


def follow_ids(db, original, numbered):
    previous = {row["line"]: row for row in original}
    retained = {_key(row) for row in numbered}
    for row in numbered:
        before = previous[row["line"]]
        if before.get("id") == row["id"]:
            continue
        old = _key(before)
        if old in retained:
            continue
        db.execute("UPDATE term_evidence SET term=? WHERE term=?", (_key(row), old))
        db.execute("UPDATE removed_term_fields SET term=? WHERE term=?", (_key(row), old))


def follow_sources(db, before, after):
    old = set(map(name_key, _paths(before)))
    new = set(map(name_key, _paths(after)))
    if old < new or (new and new < old):
        db.execute("UPDATE OR IGNORE term_evidence SET term=? WHERE term=?", (_key(after), _key(before)))
        db.execute("DELETE FROM term_evidence WHERE term=?", (_key(before),))


def pin(store, body):
    library.sync(store)
    with store.session(write=True) as db:
        term = _entry(store.read("terms", db), body.line, body.version)
        p = db.execute(PASSAGES + " WHERE p.id=? AND p.source=?", (body.passage, body.source)).fetchone()
        if not p or p["digest"] != body.digest or body.quote not in p["body"].splitlines() or not body.quote.strip():
            raise HTTPException(409, "현재 자료에서 인용문을 확인할 수 없습니다. 원본을 다시 열어 주세요.")
        args = (_key(term), body.digest, p["location"], sha256(body.quote.encode()).hexdigest())
        if body.enabled:
            db.execute("INSERT OR IGNORE INTO term_evidence VALUES (?,?,?,?)", args)
        else:
            db.execute("DELETE FROM term_evidence WHERE term=? AND digest=? AND location=? AND quote=?", args)
    return {"enabled": body.enabled}


def _paths(term):
    return [source_path(s) for s in term.get("sources", [])]


def _matches(rows, path, ambiguous=()):
    fields, open_paths = [defaultdict(list) for _ in MATCH], defaultdict(list)
    for row in rows:
        line = row["line"]
        for s in row.get("sources", []):
            if path and source_path(s) != path:
                continue
            if s["system"]:
                (fields[1] if s.get("schema") else open_paths)[(source_path(s) if s.get("schema") else short_path(s)).upper()].append(line)
            for rank, token in ((1, short_path(s)), (2, s["table"] + "." + s["column"]), (3, s["column"])):
                if token and (rank != 1 or s["system"] and name_key(short_path(s)) not in ambiguous):
                    fields[rank][token.upper()].append(line)
        if not path:
            if row.get("abbr"):
                fields[4][row["abbr"].upper()].append(line)
            if len(name_key(row["name"])) >= 2:
                fields[5][name_key(row["name"])].append(line)

    sizes = {len(n) for n in fields[5]}

    def match(quote):
        tokens = set(TOKEN.findall(quote.upper()))
        qualified = [re.sub(r"\s", "", v).upper() for v in PATH.findall(quote)]
        cells = [v.strip().upper() for v in quote.split("|")]
        if len(cells) >= 4 and all(TOKEN.fullmatch(v) for v in cells[:4]) and ".".join(cells[:4]) in fields[1]:
            qualified.append(".".join(cells[:4]))
        elif len(cells) >= 3 and all(TOKEN.fullmatch(v) for v in cells[:3]):
            qualified.append(".".join(cells[:3]))
        found = {}
        for value in qualified:
            rank = 2 if value.count(".") == 1 else 1
            lines = fields[rank].get(value, ())
            if value.count(".") == 3:
                system, _, table, col = value.split(".")
                lines = lines or open_paths.get(f"{system}.{table}.{col}", ())
            for line in lines:
                found[line] = (rank, value.split(".")[-1])
        if qualified:
            return found
        for token in tokens:
            for rank in (3, 4):
                for line in fields[rank].get(token, ()):
                    found.setdefault(line, (rank, token))
        clean = name_key(quote)
        for size in sizes:
            for i in range(len(clean) - size + 1):
                value = clean[i:i+size]
                if value.isascii() and value.upper() not in tokens:
                    continue
                for line in fields[5].get(value, ()):
                    if line not in found:
                        literal = re.search(r"\s*".join(map(re.escape, value)), quote, re.I)
                        found[line] = (5, literal.group() if literal else value)
        return found
    return match


def _hits(db, rows, path="", source=0, ambiguous=()):
    lookup = {_key(row): row["line"] for row in rows}
    saved = defaultdict(set)
    for r in db.execute("SELECT * FROM term_evidence"):
        if r["term"] in lookup:
            saved[r["digest"], r["location"], r["quote"]].add(lookup[r["term"]])
    match = _matches(rows, path, ambiguous)
    seen = set()
    hits = []
    query, args = (" WHERE p.source=?", (source,)) if source else ("", ())
    for p in db.execute(PASSAGES + query + " ORDER BY p.id", args):
        for quote in p["body"].splitlines():
            if not quote.strip():
                continue
            key = p["digest"], p["location"], sha256(quote.encode()).hexdigest()
            candidates = match(quote)
            if not path:
                for line in saved.get(key, ()):
                    candidates.setdefault(line, (0, ""))
            for line, (rank, token) in candidates.items():
                if (key, line) in seen:
                    continue
                seen.add((key, line))
                pinned = line in saved.get(key, ())
                hits.append(dict(source=p["source"], passage=p["id"], location=p["location"],
                                 digest=p["digest"], quote=quote, token=token, term=line,
                                 match=MATCH[rank], rank=0 if pinned else rank, saved=pinned))
    return sorted(hits, key=lambda h: h["rank"])


def explore(store, kind, line, path, version):
    if kind in ("terms", "origin", "source"):
        library.sync(store)
    with store.session() as db:
        data = {k: store.read(k, db) for k in ("terms", "words", "domains")}
        terms = (data["terms"] or {}).get("entries", [])
        ambiguous = columns.crowded_paths(s for term in terms for s in term.get("sources", []))
        book = links.catalog(store, db)
        docs = {d["id"]: d for d in db.execute(DOCS)}
        nodes, hits = {}, []

        def entry(k, row, via=""):
            paths = _paths(row)
            meta = " · ".join(filter(None, [row.get("domain") if k == "terms" else row.get("abbr"),
                                             *paths, row.get("id")]))
            return dict(kind=k, line=row["line"], version=data[k]["fingerprint"], via=via,
                        label=domain_label(row) if k == "domains" else row["name"], meta=meta,
                        description=row.get("description", ""), paths=paths)

        def add(k, row, via):
            if row:
                nodes.setdefault((k, row["line"]), entry(k, row, via))

        def origin(value):
            return dict(kind="origin", line=0, path=value, label=value.split(".")[-1],
                        meta=value.rpartition(".")[0], via="원천 컬럼", version=data["terms"]["fingerprint"])

        def document(d, via):
            return dict(kind="source", line=d["id"], label=d["title"], via=via, version=d["digest"],
                        meta=d["path"].rpartition("/")[0])

        if kind in data:
            row = _entry(data[kind], line, version)
            focus = {**entry(kind, row), "entry": row}
        if kind == "terms":
            parts = book.parts(row)
            for part in parts:
                add("words", book.words.get(name_key(part)), "구성 단어")
            add("domains", book.resolve(row, parts), "적용 도메인")
            for value in _paths(row):
                nodes["origin", value] = origin(value)
            for other in terms:
                if other["line"] == line:
                    continue
                if name_key(row["name"]) == name_key(other["name"]):
                    add("terms", other, "동명 용어")
                elif set(_paths(row)).intersection(_paths(other)):
                    add("terms", other, "원천 공유")
            hits = _hits(db, [row], ambiguous=ambiguous)
            focus["checks"] = book.describe(row)["checks"]
        elif kind in ("words", "domains"):
            if kind == "words":
                for domain in book.domains.values():
                    if name_key(row["name"]) == name_key(domain["name"]):
                        add("domains", domain, "분류어 규격")
            else:
                add("words", book.words.get(name_key(row["name"])), "분류어")
            for term in terms:
                parts = book.parts(term)
                if (kind == "words" and name_key(row["name"]) in map(name_key, parts)
                        or kind == "domains" and book.resolve(term, parts) == row):
                    add("terms", term, "사용 용어")
        elif kind == "origin":
            owners = [t for t in terms if path in _paths(t)]
            if not owners or version and data["terms"]["fingerprint"] != version:
                raise HTTPException(409, "원천 매핑이 바뀌었습니다. 사전에서 다시 선택하세요.")
            focus = origin(path)
            for owner in owners:
                add("terms", owner, "매핑 용어")
            for term in terms:
                if any(p.rpartition(".")[0] == path.rpartition(".")[0] for p in _paths(term)):
                    add("terms", term, "같은 테이블")
            hits = _hits(db, owners, path=path, ambiguous=ambiguous)
        else:
            if line not in docs or version and version != docs[line]["digest"]:
                raise HTTPException(409, "자료가 변경되었거나 이동했습니다. 업무 자료에서 다시 선택하세요.")
            focus = document(docs[line], "")
            for a, b in db.execute("SELECT first,second FROM source_links WHERE first=? OR second=?", (line, line)):
                other = b if a == line else a
                if other in docs:
                    nodes["source", other] = document(docs[other], "연결 자료")
            hits = _hits(db, terms, source=line, ambiguous=ambiguous)
            by_line = {t["line"]: t for t in terms}
            for hit in hits:
                add("terms", by_line[hit["term"]], "직접 연결" if hit["saved"] else hit["match"])
        for hit in hits:
            doc = docs[hit["source"]]
            hit["title"] = doc["title"]
            if kind != "source":
                via = "직접 연결" if hit["saved"] else hit["match"]
                nodes.setdefault(("source", doc["id"]), document(doc, via))
        return {"focus": focus, "nodes": list(nodes.values()), "hits": hits}
