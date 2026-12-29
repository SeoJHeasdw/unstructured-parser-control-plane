"""동기화: 단어·용어 ID를 매기고 단어와 용어의 연결을 다시 만들며, 원천 마스터의 매핑을 승인된 사전에 맞춘다."""
from collections import defaultdict
import json

from app.standards import designs, links, workflow
from app.standards.dictionary import name_key
from app.standards.workflow import now

BASIS = ("words", "terms", "domains")
SHOWN = 3


def term_systems(term):
    return ", ".join(sorted({s["system"] for s in term.get("sources", []) if s.get("system")}))


def _number(store, db):
    for kind in ("words", "terms"):
        data = store.read(kind, db, deleted=True)
        if not data:
            continue
        entries = data["entries"]
        if workflow.numbered(db, kind, entries) == entries:
            continue
        if kind == "words":
            links.rebind(store, db)
        workflow.publish(db, kind, {row["line"]: row for row in entries}, data["label"], data["saved_by"],
                         data["saved_from"], data["saved_at"])


def sync(store, author=""):
    """단어·용어 ID, 단어마다 연결된 승인 용어와 원천 시스템, 원천 마스터의 매핑 상태를 승인본 기준으로 맞춘다."""
    with store.session(write=True) as db:
        _number(store, db)
        book = links.catalog(store, db)
        systems, connected = defaultdict(set), defaultdict(list)
        for term in (store.read("terms", db) or {}).get("entries", []):
            found = {s["system"] for s in term.get("sources", []) if s.get("system")}
            for key in {name_key(part) for part in book.parts(term)} & book.words.keys():
                systems[key] |= found
                connected[key].append((key, term["line"], term["name"]))
        db.execute("DELETE FROM word_usage")
        db.execute("DELETE FROM word_terms")
        db.executemany("INSERT INTO word_usage VALUES(?,?,?)",
                       ((key, ", ".join(sorted(systems[key])), len(rows)) for key, rows in connected.items()))
        db.executemany("INSERT INTO word_terms VALUES(?,?,?)", (row for rows in connected.values() for row in rows))
        versions = {kind: (store.read(kind, db) or {}).get("fingerprint") for kind in BASIS}
        # 원천 마스터까지 맞춘 뒤에 완료로 적는다. 그 전에 끊기면 판이 비어 있어 다시 동기화하라고 알린다.
        db.execute("INSERT INTO usage_sync VALUES(1,NULL,'','{}') ON CONFLICT(id) DO UPDATE SET versions='{}'")
    master = designs.refresh(store)
    with store.session(write=True) as db:
        db.execute("UPDATE usage_sync SET synced=?,author=?,versions=? WHERE id=1", (now(), author.strip(), json.dumps({} if master["skipped"] else versions)))
    with store.session() as db:
        return {**state(store, db), "master": master}


def state(store, db):
    row = db.execute("SELECT * FROM usage_sync WHERE id=1").fetchone()
    if not row:
        return {"synced": None, "by": "", "stale": True}
    versions = {kind: (store.read(kind, db) or {}).get("fingerprint") for kind in BASIS}
    return {"synced": row["synced"], "by": row["author"], "stale": json.loads(row["versions"]) != versions}


def word_values(db):
    """이름 → (관련 시스템, 연결 용어 수). 동기화한 적이 없으면 None."""
    if not db.execute("SELECT 1 FROM usage_sync WHERE id=1").fetchone():
        return None
    return {row["word"]: (row["systems"], row["terms"]) for row in db.execute("SELECT * FROM word_usage")}


def word_terms(db, name):
    """마지막 동기화 때 그 단어로 만든 용어 이름 몇 개."""
    return [row[0] for row in db.execute("SELECT DISTINCT name FROM word_terms WHERE word=? ORDER BY term LIMIT ?", (name_key(name), SHOWN))]


def word_ids(book, term):
    """용어를 이루는 단어의 ID. 숫자와 등록하지 않은 말은 ID가 없다."""
    return [word["id"] for part in book.parts(term) if (word := book.words.get(name_key(part))) and word.get("id")]
