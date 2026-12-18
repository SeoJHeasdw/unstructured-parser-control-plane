"""사전의 계산 열: 단어의 관련 시스템·용어 연결 현황(동기화 때 저장)과 용어의 관련 시스템(원천에서 바로)."""
from collections import defaultdict
import json

from app.standards import links
from app.standards.dictionary import name_key
from app.standards.workflow import now

BASIS = ("words", "terms")


def term_systems(term):
    return ", ".join(sorted({s["system"] for s in term.get("sources", []) if s.get("system")}))


def sync(store, author=""):
    """단어마다 그 단어로 만든 승인 용어 수와 그 용어들의 원천 시스템을 다시 센다."""
    with store.session(write=True) as db:
        book = links.catalog(store, db)
        systems, counts = defaultdict(set), defaultdict(int)
        for term in (store.read("terms", db) or {}).get("entries", []):
            found = {s["system"] for s in term.get("sources", []) if s.get("system")}
            for key in {name_key(part) for part in book.parts(term)} & book.words.keys():
                systems[key] |= found
                counts[key] += 1
        db.execute("DELETE FROM word_usage")
        db.executemany("INSERT INTO word_usage VALUES(?,?,?)",
                       ((key, ", ".join(sorted(systems[key])), counts[key]) for key in counts))
        versions = {kind: (store.read(kind, db) or {}).get("fingerprint") for kind in BASIS}
        db.execute("INSERT OR REPLACE INTO usage_sync VALUES(1,?,?,?)", (now(), author.strip(), json.dumps(versions)))
        return state(store, db)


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
