"""공유 사전의 승인본, 변경 이력과 업무 근거 보관."""
from __future__ import annotations

from contextlib import contextmanager, closing
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import uuid

from app.standards.column_filters import setup as register_filters
from app.standards.dictionary import (ISSUES, KINDS, Domain, Issue, Term, Word, from_dict, is_deleted, make_source, merge_sources,
                                      name_key, to_dict)
from app.standards.folder import configured, default_folder
from app.standards.library_sync import Syncer
from app.standards.naming import Lexicon

SCHEMA = 1
ISSUE_LIMIT = 500

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS published(kind TEXT PRIMARY KEY, revision TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS batches(
    id INTEGER PRIMARY KEY, kind TEXT, label TEXT, author TEXT, submitted TEXT, address TEXT, base TEXT
);
CREATE TABLE IF NOT EXISTS changes(
    id INTEGER PRIMARY KEY, batch INTEGER REFERENCES batches, action TEXT, name TEXT,
    prior TEXT, proposed TEXT, warnings TEXT, status TEXT DEFAULT 'pending',
    reviewer TEXT, decided TEXT, note TEXT, fingerprint TEXT
);
CREATE TABLE IF NOT EXISTS undone(
    change_id INTEGER PRIMARY KEY REFERENCES changes, by_change INTEGER NOT NULL REFERENCES changes
);
CREATE INDEX IF NOT EXISTS undone_by ON undone(by_change);
CREATE TABLE IF NOT EXISTS review_originals(
    change_id INTEGER PRIMARY KEY REFERENCES changes, proposed TEXT NOT NULL, warnings TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS designs(
    id INTEGER PRIMARY KEY, label TEXT, area TEXT, source INTEGER, created TEXT, total INTEGER, revision INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS design_rows(
    design INTEGER REFERENCES designs, line INTEGER, version INTEGER DEFAULT 1, payload TEXT, search TEXT,
    system TEXT, tbl TEXT, state TEXT, change_id INTEGER REFERENCES changes, PRIMARY KEY(design,line)
);
CREATE INDEX IF NOT EXISTS design_filter ON design_rows(design,state,line);
CREATE INDEX IF NOT EXISTS design_system ON design_rows(design,system,state,line);
CREATE INDEX IF NOT EXISTS design_empty ON design_rows(design,system) WHERE state!='deleted' AND coalesce(json_extract(payload,'$.name'),'')='';
CREATE INDEX IF NOT EXISTS design_change ON design_rows(change_id);
CREATE TABLE IF NOT EXISTS updates(topic TEXT PRIMARY KEY, version INTEGER DEFAULT 0);
INSERT OR IGNORE INTO updates(topic) VALUES('sources'),('requests'),('dictionary');
CREATE TABLE IF NOT EXISTS bindings(change_id INTEGER PRIMARY KEY REFERENCES changes, signature TEXT);
CREATE INDEX IF NOT EXISTS queue ON changes(batch,status,id);
CREATE INDEX IF NOT EXISTS decisions ON changes(status,decided);
CREATE TABLE IF NOT EXISTS sources(
    id INTEGER PRIMARY KEY, domain TEXT, title TEXT, created TEXT, digest TEXT, size INTEGER,
    UNIQUE(domain,title,digest)
);
CREATE TABLE IF NOT EXISTS source_ids(id INTEGER PRIMARY KEY CHECK(id=1), last INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS source_retired AFTER DELETE ON sources
BEGIN UPDATE source_ids SET last=max(last,OLD.id); END;
CREATE TABLE IF NOT EXISTS passages(
    id INTEGER PRIMARY KEY, source INTEGER REFERENCES sources, location TEXT, body TEXT
);
CREATE INDEX IF NOT EXISTS by_source ON passages(source);
CREATE TABLE IF NOT EXISTS passage_indexes(
    source INTEGER PRIMARY KEY, digest TEXT NOT NULL, count INTEGER NOT NULL, sheet INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sheet_keys(
    source INTEGER, token TEXT, passage INTEGER, PRIMARY KEY(source,token,passage)
) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS passage_insert AFTER INSERT ON passages
BEGIN DELETE FROM passage_indexes WHERE source=NEW.source; END;
CREATE TRIGGER IF NOT EXISTS passage_delete AFTER DELETE ON passages
BEGIN DELETE FROM passage_indexes WHERE source=OLD.source; END;
CREATE TRIGGER IF NOT EXISTS passage_update AFTER UPDATE ON passages
BEGIN DELETE FROM passage_indexes WHERE source IN (OLD.source,NEW.source); END;
CREATE INDEX IF NOT EXISTS by_domain ON sources(domain);
CREATE TABLE IF NOT EXISTS source_assets(
    source INTEGER PRIMARY KEY REFERENCES sources, folder TEXT NOT NULL, format TEXT NOT NULL,
    content BLOB NOT NULL, pages INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS removed_term_fields(term TEXT PRIMARY KEY, fields TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS term_evidence(
    term TEXT, digest TEXT, location TEXT, quote TEXT, PRIMARY KEY(term,digest,location,quote)
);
CREATE INDEX IF NOT EXISTS evidence_source ON term_evidence(digest);
CREATE TABLE IF NOT EXISTS source_links(
    first INTEGER REFERENCES sources, second INTEGER REFERENCES sources,
    PRIMARY KEY(first,second), CHECK(first < second)
);
CREATE INDEX IF NOT EXISTS link_target ON source_links(second);
CREATE TABLE IF NOT EXISTS source_keys(
    source INTEGER REFERENCES sources, token TEXT, passage INTEGER REFERENCES passages,
    PRIMARY KEY(source,token)
);
CREATE INDEX IF NOT EXISTS shared_key ON source_keys(token,source);
CREATE TABLE IF NOT EXISTS registrations(
    id INTEGER PRIMARY KEY, design INTEGER REFERENCES designs, author TEXT, created TEXT,
    prompt TEXT NOT NULL DEFAULT '', documents TEXT, lines TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS registration_linked(
    registration INTEGER NOT NULL, line INTEGER NOT NULL, PRIMARY KEY(registration,line));
CREATE TABLE IF NOT EXISTS registration_rows(
    registration INTEGER REFERENCES registrations, line INTEGER, payload TEXT NOT NULL, PRIMARY KEY(registration,line)
);
CREATE TABLE IF NOT EXISTS recommend_jobs(
    id INTEGER PRIMARY KEY, design INTEGER NOT NULL REFERENCES designs, created TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft', revision INTEGER NOT NULL DEFAULT 1,
    request_key TEXT NOT NULL UNIQUE, request_digest TEXT NOT NULL, scope TEXT NOT NULL,
    input_versions TEXT NOT NULL, budget TEXT NOT NULL, summary TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS recommend_recent ON recommend_jobs(design,id);
CREATE TABLE IF NOT EXISTS recommend_groups(
    job INTEGER NOT NULL REFERENCES recommend_jobs, group_id INTEGER NOT NULL,
    scope TEXT NOT NULL, documents TEXT NOT NULL, PRIMARY KEY(job,group_id)
);
CREATE TABLE IF NOT EXISTS recommend_rows(
    job INTEGER NOT NULL, line INTEGER NOT NULL, group_id INTEGER NOT NULL,
    source_version INTEGER NOT NULL, input_digest TEXT NOT NULL, payload TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'draft', PRIMARY KEY(job,line),
    FOREIGN KEY(job,group_id) REFERENCES recommend_groups(job,group_id)
);
CREATE INDEX IF NOT EXISTS recommend_state ON recommend_rows(job,state,line);
CREATE INDEX IF NOT EXISTS recommend_group_rows ON recommend_rows(job,group_id,line);
CREATE TABLE IF NOT EXISTS recommend_instructions(
    job INTEGER NOT NULL, line INTEGER NOT NULL, generation INTEGER NOT NULL, instruction TEXT NOT NULL,
    PRIMARY KEY(job,line,generation), FOREIGN KEY(job,line) REFERENCES recommend_rows(job,line)
);
CREATE TABLE IF NOT EXISTS recommend_runs(
    job INTEGER PRIMARY KEY REFERENCES recommend_jobs, started REAL, elapsed REAL NOT NULL DEFAULT 0,
    turn REAL NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '', model TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recommend_commands(
    job INTEGER NOT NULL, request_key TEXT NOT NULL, digest TEXT NOT NULL, response TEXT NOT NULL,
    PRIMARY KEY(job,request_key)
);
CREATE TABLE IF NOT EXISTS recommend_steps(
    id INTEGER PRIMARY KEY, job INTEGER NOT NULL, group_id INTEGER NOT NULL, line INTEGER NOT NULL,
    stage TEXT NOT NULL, generation INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'queued',
    fence INTEGER NOT NULL DEFAULT 0, lease_until REAL, next_at REAL NOT NULL DEFAULT 0,
    result TEXT, reason TEXT NOT NULL DEFAULT '', UNIQUE(job,group_id,line,stage,generation),
    FOREIGN KEY(job,group_id) REFERENCES recommend_groups(job,group_id)
);
CREATE INDEX IF NOT EXISTS recommend_queue ON recommend_steps(status,next_at,job);
CREATE INDEX IF NOT EXISTS recommend_pending ON recommend_steps(job,status,id);
CREATE TABLE IF NOT EXISTS recommend_calls(
    id INTEGER PRIMARY KEY, step INTEGER NOT NULL REFERENCES recommend_steps, fence INTEGER NOT NULL,
    started REAL NOT NULL, finished REAL, request_bytes INTEGER NOT NULL, response_bytes INTEGER,
    elapsed_ms REAL, status INTEGER, outcome TEXT NOT NULL DEFAULT 'sending',
    prompt_tokens INTEGER, completion_tokens INTEGER, total_tokens INTEGER
);
CREATE INDEX IF NOT EXISTS recommend_attempts ON recommend_calls(step,fence);
CREATE TABLE IF NOT EXISTS recommend_choices(
    job INTEGER NOT NULL, line INTEGER NOT NULL, candidate_revision TEXT NOT NULL, generation INTEGER NOT NULL,
    origin TEXT NOT NULL, number INTEGER NOT NULL, applied_version INTEGER NOT NULL, applied_digest TEXT NOT NULL,
    applied_at TEXT NOT NULL, batch INTEGER REFERENCES batches, PRIMARY KEY(job,line),
    FOREIGN KEY(job,line) REFERENCES recommend_rows(job,line)
);
CREATE TABLE IF NOT EXISTS recommend_conflict_reviews(
    job INTEGER NOT NULL, conflict TEXT NOT NULL, step INTEGER NOT NULL UNIQUE REFERENCES recommend_steps,
    PRIMARY KEY(job,conflict)
);
CREATE TABLE IF NOT EXISTS recommend_events(
    job INTEGER NOT NULL REFERENCES recommend_jobs, seq INTEGER NOT NULL, at TEXT NOT NULL,
    kind TEXT NOT NULL, group_id INTEGER, line INTEGER, stage TEXT, reason TEXT NOT NULL,
    PRIMARY KEY(job,seq)
);
CREATE TABLE IF NOT EXISTS work_marks(
    kind TEXT NOT NULL, work INTEGER NOT NULL, name TEXT NOT NULL DEFAULT '', closed TEXT, PRIMARY KEY(kind,work)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS mapping_master(id INTEGER PRIMARY KEY CHECK(id=1), design INTEGER REFERENCES designs);
CREATE TABLE IF NOT EXISTS word_usage(word TEXT PRIMARY KEY, systems TEXT NOT NULL, terms INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS word_terms(word TEXT, term INTEGER, name TEXT NOT NULL, PRIMARY KEY(word,term)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS usage_sync(id INTEGER PRIMARY KEY CHECK(id=1), synced TEXT, author TEXT, versions TEXT);
CREATE TABLE IF NOT EXISTS source_files(
    source INTEGER PRIMARY KEY REFERENCES sources, path TEXT NOT NULL UNIQUE, bytes INTEGER NOT NULL,
    mtime REAL NOT NULL, error TEXT NOT NULL DEFAULT ''
);
INSERT OR IGNORE INTO source_ids SELECT 1, max(
    (SELECT coalesce(max(id),0) FROM sources),
    (SELECT coalesce(max(d.value),0) FROM registrations r, json_each(coalesce(r.documents,'[]')) d));
"""
for _topic, _tables in {"sources": ("sources", "source_files", "source_links"),
                         "requests": ("batches", "changes"), "dictionary": ("published",)}.items():
    for _table in _tables:
        for _event in ("INSERT", "UPDATE", "DELETE"):
            SCHEMA_SQL += f"""
                CREATE TRIGGER IF NOT EXISTS sync_{_table}_{_event} AFTER {_event} ON {_table}
                BEGIN UPDATE updates SET version=version+1 WHERE topic='{_topic}'; END;
            """



def fingerprint(kind: str, entries: list[dict]) -> str:
    """같은 사전인지 PC끼리 맞춰 볼 짧은 지문. 줄 번호, 자동으로 부여하는 단어 ID, 빈 값은 빼고 내용만 본다(읽는 열이 늘어도 같은 사전이면 같다)."""
    skip = ("line", "id") if kind == "words" else ("line",)
    body = [{key: value for key, value in entry.items() if key not in skip and value not in ("", [], None)} for entry in entries]
    digest = hashlib.sha256(json.dumps([kind, body], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    return digest[:12]


def summary(kind: str, items: list[Word | Term | Domain], issues: list[Issue], *, headers: list[str], columns: dict, label: str = "",
            saved_at: str | None = None, saved_by: str = "", saved_from: str = "") -> dict:
    entries = [to_dict(item) for item in items]
    deleted = sum(map(is_deleted, items))
    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue.code] = counts.get(issue.code, 0) + 1
    return {
        "kind": kind, "label": label, "saved_at": saved_at, "saved_by": saved_by, "saved_from": saved_from,
        "count": len(entries) - deleted, "deleted": deleted, "fingerprint": fingerprint(kind, entries),
        "headers": headers, "columns": columns, "issue_counts": counts, "issue_labels": {code: ISSUES[code] for code in counts},
        "issues": [issue.__dict__ for issue in issues[:ISSUE_LIMIT]],
    }


def drop_schemas(db):
    """스키마 칸이 있던 용어의 원천을 시스템·테이블·컬럼 세 칸으로 옮긴다.

    점이 든 컬럼명은 앞부분이 테이블로, 테이블이 스키마로 들어가 있었다. 이어 붙인 글은 그대로 두고 칸만 바로잡는다.
    원천 마스터에 그 스키마로 적힌 행이 있으면 실제 스키마이므로 뺀다.
    """
    real = {tuple(name_key(value or "") for value in row) for row in db.execute(
        """SELECT system,json_extract(payload,'$.schema'),tbl,json_extract(payload,'$.column') FROM design_rows
           WHERE coalesce(json_extract(payload,'$.schema'),'')!=''""")}

    def moved(source):
        system, schema, table, column = (source.get(key, "") for key in ("system", "schema", "table", "column"))
        if not schema or tuple(map(name_key, (system, schema, table, column))) in real:
            return make_source(system, table, column)
        return make_source(system, schema, f"{table}.{column}")

    def entry(value):
        if not value or not any("schema" in source for source in value.get("sources") or ()):
            return value
        return {**value, "sources": merge_sources(map(moved, value["sources"]))}

    row = db.execute("SELECT payload FROM published WHERE kind='terms'").fetchone()
    data = json.loads(row[0]) if row else None
    if data and (entries := list(map(entry, data["entries"]))) != data["entries"]:
        data.update(entries=entries, fingerprint=fingerprint("terms", entries))
        db.execute("UPDATE published SET revision=?,payload=? WHERE kind='terms'", (uuid.uuid4().hex, json.dumps(data, ensure_ascii=False)))
    for table, key, column in (("changes", "id", "prior"), ("changes", "id", "proposed"), ("review_originals", "change_id", "proposed")):
        for line, text in db.execute(f"""SELECT {key},{column} FROM {table} WHERE {column} LIKE '%"schema"%'""").fetchall():
            db.execute(f"UPDATE {table} SET {column}=? WHERE {key}=?", (json.dumps(entry(json.loads(text)), ensure_ascii=False), line))


def upgrade(db):
    """예전 판에서 저장한 값을 한 번만 옮긴다."""
    if db.execute("PRAGMA user_version").fetchone()[0]:
        return
    with db:
        db.execute("BEGIN IMMEDIATE")
        drop_schemas(db)
        db.execute("PRAGMA user_version=1")


class StandardsStore:
    def __init__(self, runtime_dir: Path, files: Path | None = None):
        self.root = runtime_dir / "standards"
        self.files = Path(files) if files else self.root / "files"
        self.library = self.files / "업무자료"
        self.results = self.files / "결과"
        self.folders = configured(runtime_dir, files=self.files)
        self.default_folder = default_folder(runtime_dir)
        self.database = self.root / "governance.sqlite3"
        self.transfers = {}
        self.syncer = Syncer()
        self._cache = {}
        self._lexicon = None
        self.catalog = None
        self.entry_indexes = {}
        self._lock = threading.Lock()
        self._initialized = False
        self._listeners = set()

    @contextmanager
    def on_commit(self, callback):
        with self._lock:
            self._listeners.add(callback)
        try:
            yield
        finally:
            with self._lock:
                self._listeners.discard(callback)

    @contextmanager
    def session(self, *, write=False):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            register_filters(db)
            with self._lock:
                if not self._initialized:
                    db.execute("PRAGMA journal_mode=WAL")  # 자료를 색인하는 동안에도 다른 화면이 읽는다
                    db.executescript(SCHEMA_SQL)
                    upgrade(db)
                    self._initialized = True
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
            if write and db.total_changes:
                with self._lock:
                    for notify in self._listeners:
                        notify()

    def admin_key(self):
        configured_key = os.getenv("DOCOPS_STANDARDS_ADMIN_KEY", "").strip()
        if configured_key:
            return configured_key
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        path = self.root / ".admin-key"
        with self._lock:
            try:
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
                    handle.write(secrets.token_urlsafe(24))
            except FileExistsError:
                pass
            return path.read_text(encoding="ascii").strip()

    def read(self, kind: str, db=None, *, deleted: bool = False) -> dict | None:
        """승인본. 삭제(DEL_YN=Y)한 항목은 deleted=True일 때만 entries에 든다(승인·복원·내려받기·삭제 포함 보기)."""
        if kind not in KINDS:
            raise KeyError(kind)
        if db is None and not self.database.exists() and not (self.root / f"{kind}.json").exists():
            return None
        if db is None:
            with self.session() as conn:
                return self.read(kind, conn, deleted=deleted)
        row = db.execute("SELECT revision FROM published WHERE kind=?", (kind,)).fetchone()
        revision = row[0] if row else None
        cached = self._cache.get(kind)
        if not cached or cached[0] != revision:
            data = None
            if row:
                data = json.loads(db.execute("SELECT payload FROM published WHERE kind=?", (kind,)).fetchone()[0])
            elif (path := self.root / f"{kind}.json").exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or data.get("schema") != SCHEMA:
                    raise ValueError("기존 사전의 형식을 확인해 주세요.")
            active = data and {**data, "entries": [entry for entry in data["entries"] if not is_deleted(entry)]}
            cached = (revision, data, active)
            if row:
                self._cache[kind] = cached
        return cached[1] if deleted else cached[2]

    def reset_dictionary(self, kind, confirm):
        if kind not in KINDS:
            raise KeyError(kind)
        legacy = self.root / f"{kind}.json"
        with self.session(write=True) as db:
            pending = db.execute("""SELECT count(*) FROM changes c JOIN batches b ON b.id=c.batch
                                    WHERE b.kind=? AND c.status='pending'""", (kind,)).fetchone()[0]
            if pending:
                raise ValueError(f"승인 대기 {pending:,}건이 있습니다. 승인 관리에서 먼저 처리해 주세요.")
            rows = (self.read(kind, db, deleted=True) or {}).get("entries", [])
            if not rows:
                return 0
            deleted = sum(map(is_deleted, rows))
            if not confirm(len(rows) - deleted, deleted):
                return None
            db.execute("DELETE FROM published WHERE kind=?", (kind,))
            if legacy.exists():
                # published 행이 없으면 read가 같은 이름의 JSON 파일을 다시 읽는다.
                db.execute("INSERT INTO published VALUES(?, 'reset', 'null')", (kind,))
            if kind == "terms":
                db.execute("DELETE FROM removed_term_fields")
            if kind in ("words", "terms"):
                db.execute("DELETE FROM word_usage")
                db.execute("DELETE FROM word_terms")
                db.execute("DELETE FROM usage_sync")
            return len(rows)

    def items(self, kind: str, db=None) -> list[Word | Term | Domain]:
        data = self.read(kind, db)
        return [from_dict(kind, entry) for entry in data["entries"]] if data else []

    def lexicon(self, db=None) -> Lexicon:
        if db is None:
            with self.session() as conn:
                return self.lexicon(conn)
        versions = tuple(self.read(kind, db) for kind in ("words", "terms"))
        cached = self._lexicon
        if cached and all(old is new for old, new in zip(cached[0], versions)):
            return cached[1]
        value = Lexicon(self.items("words", db), self.items("terms", db))
        self._lexicon = (versions, value)
        return value

    def described(self, kind: str) -> dict | None:
        data = self.read(kind)
        return {key: value for key, value in data.items() if key not in ("entries", "schema")} if data else None
