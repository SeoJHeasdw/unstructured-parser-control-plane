"""원천 장부의 SQLite 저장. 문서 DB(documents.sqlite3)에 함께 두어 문서 상태와 바로 잇는다.

- sources: 원천 시스템 이름과 지금 비교할 폴더(허용 폴더 + 그 안 상대 경로).
- source_scans: 비교 한 번. ready(판정까지 끝남) → applied(장부에 반영) 또는 discarded. 반영한 비교의 행이 변경 기록이다.
- source_scan_items: 비교의 행마다 문서 키·원본 해시·판정.
- source_items: 장부. 원천마다 문서 키 하나에 지금 상태(present·deleted)와 원본 해시, 문서함 문서.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import json
import sqlite3
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.adapters.registry import PARSER_BY_EXTENSION
from app.repository import LATEST_RUN, now
from app.source_ledger import PRESENT, source_format

EMPTY_NOTE = "0바이트 파일이라 문서함에 넣지 않음"
UNSUPPORTED_NOTE = "처리 경로가 없는 형식이라 문서함에 넣지 않음"

SCHEMA = '''
CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, root TEXT NOT NULL, folder TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    last_scan_id TEXT                 -- 장부에 마지막으로 반영한 비교
);
CREATE TABLE IF NOT EXISTS source_scans (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id), seq INTEGER NOT NULL,
    root TEXT NOT NULL, folder TEXT NOT NULL,
    base_scan_id TEXT,                -- 비교를 시작할 때 장부에 반영돼 있던 비교. 반영할 때 그대로여야 한다
    state TEXT NOT NULL,              -- scanning | ready | applying | applied | failed | discarded
    created_at TEXT NOT NULL, finished_at TEXT, applied_at TEXT,
    files INTEGER, bytes INTEGER, seconds REAL, previous_present INTEGER,
    counts TEXT,                      -- JSON: 판정별 수와 처리 필요(가져올 것·파싱 전 등)
    options TEXT,                     -- JSON: 반영 때 고른 것(record_missing·parse·via: screen|agent)
    outcome TEXT,                     -- JSON: 반영 결과(가져옴·연결·건너뜀·파싱 접수)
    error TEXT,
    UNIQUE (source_id, seq)
);
CREATE TABLE IF NOT EXISTS source_scan_items (
    scan_id TEXT NOT NULL, key TEXT NOT NULL, path TEXT, size INTEGER, mtime TEXT, sha256 TEXT,
    verdict TEXT NOT NULL, prev_sha256 TEXT, moved_from TEXT, duplicate_of TEXT, document_id TEXT, note TEXT, match_format TEXT,
    PRIMARY KEY (scan_id, key)
);
CREATE INDEX IF NOT EXISTS source_scan_items_verdict ON source_scan_items(scan_id, verdict);
CREATE TABLE IF NOT EXISTS source_items (
    source_id TEXT NOT NULL, key TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT, size INTEGER, mtime TEXT,
    state TEXT NOT NULL,              -- present | deleted
    first_scan_id TEXT NOT NULL, last_scan_id TEXT NOT NULL, changed_scan_id TEXT, deleted_scan_id TEXT, moved_to TEXT,
    document_id TEXT,
    PRIMARY KEY (source_id, key)
);
CREATE INDEX IF NOT EXISTS source_items_sha ON source_items(sha256);
'''
ITEM_FIELDS = ("key", "path", "size", "mtime", "sha256", "verdict", "prev_sha256", "moved_from", "duplicate_of", "document_id", "note")
_DOC = "d.seq AS doc_seq, d.name AS doc_name, d.status AS doc_status, d.format AS doc_format"


_PREFERRED = """(status='completed') DESC, (latest_success_run_id IS NOT NULL) DESC,
                (status='processing') DESC, created_at DESC, seq DESC"""


def match_format(path: str | None, size: int | None) -> str:
    fmt = source_format(path) if path and size else ""
    return fmt if fmt in PARSER_BY_EXTENSION else ""


def row_format(row: dict) -> str:
    fmt = row.get("match_format")
    return fmt if fmt is not None else match_format(row["path"], row["size"])


def _best_document(digest: str, fmt: str) -> str:
    return f"""(SELECT x.id FROM documents x WHERE x.source_sha256={digest} AND x.format={fmt}
                ORDER BY {_PREFERRED} LIMIT 1)"""


class StaleScan(Exception):
    """비교를 시작한 뒤 장부에 다른 비교가 반영됐다."""


def _json(value: str | None) -> Any:
    return json.loads(value) if value else None


def _scan(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    for field in ("counts", "options", "outcome"):
        out[field] = _json(out[field])
    return out


class SourceStore:
    def __init__(self, database: Path):
        self.database = database

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database, timeout=30)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=30000")
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            if "match_format" not in {row[1] for row in conn.execute("PRAGMA table_info(source_scan_items)")}:
                conn.execute("ALTER TABLE source_scan_items ADD COLUMN match_format TEXT")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents'").fetchone():
                conn.execute(f"CREATE INDEX IF NOT EXISTS documents_source_match ON documents(source_sha256, format, {_PREFERRED})")

    def recover(self) -> None:
        """서버가 멈춰 끝나지 않은 일: 비교하던 것은 실패로, 반영하던 것은 다시 반영할 수 있게 둔다(가져온 문서는 해시로 다시 찾는다)."""
        with self.connect() as conn:
            conn.execute("UPDATE source_scans SET state='failed', error='서버가 멈춰 비교가 끝나지 않았습니다. 다시 비교하세요.', finished_at=? "
                         "WHERE state='scanning'", (now(),))
            conn.execute("UPDATE source_scans SET state='ready' WHERE state='applying'")

    # ------------------------------------------------------------ 원천
    def sources(self) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute("""SELECT s.*,
                (SELECT COUNT(*) FROM source_items i WHERE i.source_id=s.id AND i.state='present') AS present,
                (SELECT COUNT(*) FROM source_items i WHERE i.source_id=s.id AND i.state='deleted') AS deleted
                FROM sources s ORDER BY s.name""").fetchall()
            out = []
            for row in rows:
                source = dict(row)
                source["last_scan"] = _scan(conn.execute("SELECT * FROM source_scans WHERE id=?", (row["last_scan_id"],)).fetchone()) if row["last_scan_id"] else None
                source["latest_scan"] = _scan(conn.execute("SELECT * FROM source_scans WHERE source_id=? ORDER BY seq DESC LIMIT 1", (row["id"],)).fetchone())
                out.append(source)
            return out

    def source(self, source_id: str) -> dict | None:
        return next((item for item in self.sources() if item["id"] == source_id), None)

    def create_source(self, name: str, root: str, folder: str) -> dict:
        source_id, stamp = uuid4().hex, now()
        with self.connect() as conn:
            conn.execute("INSERT INTO sources (id,name,root,folder,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                         (source_id, name, root, folder, stamp, stamp))
        return self.source(source_id)  # type: ignore[return-value]

    def update_source(self, source_id: str, *, name: str | None = None, root: str | None = None, folder: str | None = None) -> dict:
        with self.connect() as conn:
            if name is not None:
                conn.execute("UPDATE sources SET name=?, updated_at=? WHERE id=?", (name, now(), source_id))
            if root is not None and folder is not None:
                conn.execute("UPDATE sources SET root=?, folder=?, updated_at=? WHERE id=?", (root, folder, now(), source_id))
        return self.source(source_id)  # type: ignore[return-value]

    def delete_source(self, source_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM source_scan_items WHERE scan_id IN (SELECT id FROM source_scans WHERE source_id=?)", (source_id,))
            conn.execute("DELETE FROM source_items WHERE source_id=?", (source_id,))
            conn.execute("DELETE FROM source_scans WHERE source_id=?", (source_id,))
            conn.execute("DELETE FROM sources WHERE id=?", (source_id,))

    def previous(self, source_id: str) -> dict[str, str | None]:
        """장부에서 있는 것으로 기록된 {문서 키: 원본 해시}."""
        with self.connect() as conn:
            return {row[0]: row[1] for row in conn.execute("SELECT key, sha256 FROM source_items WHERE source_id=? AND state='present'", (source_id,))}

    def items(self, source_id: str, *, state: str = "present", query: str = "", offset: int = 0, limit: int = 100) -> dict:
        where, params = ["i.source_id=?"], [source_id]
        if state in ("present", "deleted"):
            where.append("i.state=?")
            params.append(state)
        if query:
            where.append("i.key LIKE ? ESCAPE '\\'")
            params.append("%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        clause = " AND ".join(where)
        with self.connect() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM source_items i WHERE {clause}", params).fetchone()[0]
            rows = conn.execute(f"SELECT i.*, {_DOC} FROM source_items i LEFT JOIN documents d ON d.id=i.document_id "
                                f"WHERE {clause} ORDER BY i.key LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
        return {"total": total, "items": [dict(row) for row in rows]}

    def document_set(self, source_id: str, include_deleted: bool) -> tuple[dict, list[sqlite3.Row]]:
        with self.connect() as conn:
            conn.execute("BEGIN")
            source = conn.execute("SELECT id, name, last_scan_id FROM sources WHERE id=?", (source_id,)).fetchone()
            if not source:
                raise KeyError(source_id)
            rows = conn.execute(f"""SELECT i.key, i.sha256, i.size, i.mtime, i.state, i.last_scan_id, i.moved_to, i.document_id,
                        d.source_sha256 AS doc_sha, d.format AS doc_format, d.size_bytes AS doc_size,
                        d.status AS parse_status, d.result_file, d.error_code,
                        r.run_id AS parse_run_id, r.result_key, r.parser, r.parser_version, r.warnings, r.warning_codes
                    FROM source_items i LEFT JOIN documents d ON d.id=i.document_id
                    LEFT JOIN parse_runs r ON r.document_id=d.id AND r.run_id={LATEST_RUN}
                    WHERE i.source_id=? AND (? OR i.state='present') ORDER BY i.document_id, i.key""",
                                (source_id, include_deleted)).fetchall()
        return dict(source), rows

    # ------------------------------------------------------------ 비교
    def create_scan(self, source: dict, root: str, folder: str) -> dict:
        scan_id, stamp = uuid4().hex, now()
        with self.connect() as conn:
            seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM source_scans WHERE source_id=?", (source["id"],)).fetchone()[0]
            conn.execute("INSERT INTO source_scans (id,source_id,seq,root,folder,base_scan_id,state,created_at) VALUES (?,?,?,?,?,?,?,?)",
                         (scan_id, source["id"], seq, root, folder, source["last_scan_id"], "scanning", stamp))
        return self.scan(scan_id)  # type: ignore[return-value]

    def scan(self, scan_id: str) -> dict | None:
        with self.connect() as conn:
            return _scan(conn.execute("SELECT * FROM source_scans WHERE id=?", (scan_id,)).fetchone())

    def scans(self, source_id: str, limit: int = 30) -> list[dict]:
        with self.connect() as conn:
            return [_scan(row) for row in conn.execute("SELECT * FROM source_scans WHERE source_id=? ORDER BY seq DESC LIMIT ?", (source_id, limit))]

    def finish_scan(self, scan_id: str, rows: list[dict], *, files: int, size: int, seconds: float, previous_present: int, counts: dict,
                    state: str = "ready") -> None:
        """state: 바로 반영할 비교는 applying으로 끝내 다른 요청이 ready로 보고 반영하지 않게 한다."""
        with self.connect() as conn:
            fields = (*ITEM_FIELDS, "match_format", "scan_id")
            conn.executemany(f"INSERT INTO source_scan_items ({','.join(fields)}) VALUES ({','.join('?' * len(fields))})",
                             ([row.get(field) for field in ITEM_FIELDS] + [row_format(row), scan_id] for row in rows))
            conn.execute("UPDATE source_scans SET state=?, finished_at=?, files=?, bytes=?, seconds=?, previous_present=?, counts=? WHERE id=?",
                         (state, now(), files, size, round(seconds, 2), previous_present, json.dumps(counts, ensure_ascii=False), scan_id))

    def fail_scan(self, scan_id: str, error: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE source_scans SET state='failed', error=?, finished_at=? WHERE id=? AND state='scanning'", (error, now(), scan_id))

    def set_state(self, scan_id: str, state: str, expected: tuple[str, ...]) -> bool:
        with self.connect() as conn:
            marks = ",".join("?" * len(expected))
            return conn.execute(f"UPDATE source_scans SET state=? WHERE id=? AND state IN ({marks})", (state, scan_id, *expected)).rowcount == 1

    def set_outcome(self, scan_id: str, outcome: dict) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE source_scans SET outcome=? WHERE id=?", (json.dumps(outcome, ensure_ascii=False), scan_id))

    def unqueued(self) -> list[tuple[dict, list[str]]]:
        """장부에는 반영했지만 파싱 접수를 끝냈다고 적지 못한 비교와, 그 비교에서 아직 파싱을 맡기지 않은 문서."""
        with self.connect() as conn:
            scans = [_scan(row) for row in conn.execute(
                "SELECT * FROM source_scans WHERE state='applied' AND json_extract(outcome,'$.queueing') ORDER BY applied_at")]
            return [(scan, [row[0] for row in conn.execute("""SELECT DISTINCT i.document_id FROM source_scan_items i
                        JOIN documents d ON d.id=i.document_id WHERE i.scan_id=? AND d.status='uploaded'""", (scan["id"],))])
                    for scan in scans]

    def set_error(self, scan_id: str, error: str | None) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE source_scans SET error=? WHERE id=?", (error, scan_id))

    def discard(self, scan_id: str) -> bool:
        with self.connect() as conn:
            if conn.execute("UPDATE source_scans SET state='discarded' WHERE id=? AND state IN ('ready','failed')", (scan_id,)).rowcount != 1:
                return False
            conn.execute("DELETE FROM source_scan_items WHERE scan_id=?", (scan_id,))
            return True

    def scan_rows(self, scan_id: str, verdicts: tuple[str, ...] = ()) -> list[dict]:
        where, params = "scan_id=?", [scan_id]
        if verdicts:
            where += f" AND verdict IN ({','.join('?' * len(verdicts))})"
            params.extend(verdicts)
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(f"SELECT * FROM source_scan_items WHERE {where} ORDER BY key", params)]

    def scan_items(self, scan_id: str, *, verdict: str = "", need: str = "", query: str = "", offset: int = 0, limit: int = 100) -> dict:
        """반영 전에는 재사용 후보를, 반영 후에는 실제 연결된 문서의 현재 상태를 조회한다."""
        where, params = ["i.scan_id=?"], [scan_id]
        if verdict == "duplicates":
            where.append("i.duplicate_of IS NOT NULL")
        elif verdict == "present":
            where.append(f"i.verdict IN ({','.join('?' * len(PRESENT))})")
            params.extend(PRESENT)
        elif verdict:
            where.append("i.verdict=?")
            params.append(verdict)
        if query:
            where.append("i.key LIKE ? ESCAPE '\\'")
            params.append("%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        with self.connect() as conn:
            conn.execute("BEGIN")
            scan = conn.execute("SELECT state FROM source_scans WHERE id=?", (scan_id,)).fetchone()
            applied = scan and scan["state"] == "applied"
            target = "i.document_id"
            conn.create_function("eligible", 2, match_format, deterministic=True)
            fmt = "COALESCE(i.match_format,eligible(i.path,i.size))"
            if not applied:
                target = _best_document("i.sha256", f"NULLIF({fmt},'')")
            join = f"LEFT JOIN documents d ON d.id={target}"
            need_sql = {"new": f"{fmt}<>'' AND d.id IS NULL AND i.note IS NULL",
                        "left_out": f"{fmt}=''",
                        "unparsed": "d.status='uploaded'", "parsed": "d.status='completed'",
                        "failed": "d.status IN ('failed','unsupported')", "processing": "d.status='processing'"}
            if need in need_sql:
                where.append("i.sha256 IS NOT NULL")
                if applied and need == "left_out":
                    where.append("i.document_id IS NULL AND (i.match_format='' OR (i.match_format IS NULL AND i.note IN (?,?)))")
                    params.extend((EMPTY_NOTE, UNSUPPORTED_NOTE))
                else:
                    where.append(need_sql[need])
            clause = " AND ".join(where)
            order = "i.key" if verdict or need else "(i.verdict='missing'), i.key"
            table = "source_scan_items i"
            if need:
                table += " " + join
            total = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {clause}", params).fetchone()[0]
            if need:
                sql = f"SELECT i.*, d.id AS doc_id, {_DOC} FROM {table} WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?"
            else:
                page = f"SELECT i.* FROM {table} WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?"
                sql = f"SELECT i.*, d.id AS doc_id, {_DOC} FROM ({page}) i {join} ORDER BY {order}"
            rows = conn.execute(sql, (*params, limit, offset)).fetchall()
        return {"total": total, "items": [dict(row) for row in rows]}

    def documents_by_content(self, keys: list[tuple[str, str]]) -> dict[tuple[str, str], dict]:
        best = _best_document("w.digest", "w.fmt")
        out = {}
        with self.connect() as conn:
            for start in range(0, len(keys), 400):
                part = keys[start:start + 400]
                values = ",".join(["(?,?)"] * len(part))
                rows = conn.execute(f"""WITH wanted(digest,fmt) AS (VALUES {values})
                                     SELECT d.id, d.status, d.source_sha256, d.format
                                     FROM wanted w JOIN documents d ON d.id={best}""",
                                    [value for key in part for value in key])
                for row in rows:
                    out[row["source_sha256"], row["format"]] = dict(row)
        return out

    # ------------------------------------------------------------ 반영
    def apply(self, scan: dict, links: dict[str, str], skipped: dict[str, str], *, record_missing: bool, options: dict, outcome: dict,
              notes: dict[str, str] | None = None) -> None:
        """비교를 장부에 반영한다. links: {문서 키: 문서 ID}(있는 파일 중 문서함에 연결된 것), skipped: {문서 키: 사유}(반영하지 않은 것),
        notes: {문서 키: 사유}(장부에는 두되 문서함에 넣지 않은 것). 한 트랜잭션: 그사이 다른 비교가 반영됐으면 StaleScan."""
        notes = notes or {}
        scan_id, source_id, stamp = scan["id"], scan["source_id"], now()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute("SELECT last_scan_id,root,folder FROM sources WHERE id=?", (source_id,)).fetchone()
            if not current or tuple(current) != (scan["base_scan_id"], scan["root"], scan["folder"]):
                raise StaleScan
            conn.executemany("UPDATE source_scan_items SET document_id=? WHERE scan_id=? AND key=?",
                             ((doc_id, scan_id, key) for key, doc_id in links.items()))
            conn.executemany("UPDATE source_scan_items SET note=? WHERE scan_id=? AND key=?",
                             ((note, scan_id, key) for group in (notes, skipped) for key, note in group.items()))
            applied = "scan_id=? AND (document_id IS NOT NULL OR key IN (SELECT key FROM left_out))"
            conn.execute("CREATE TEMP TABLE left_out (key TEXT PRIMARY KEY)")
            conn.executemany("INSERT INTO left_out VALUES (?)", ((key,) for key in notes))
            conn.execute(f"""INSERT INTO source_items
                        (source_id,key,path,sha256,size,mtime,state,first_scan_id,last_scan_id,changed_scan_id,document_id)
                        SELECT ?,key,path,sha256,size,mtime,'present',scan_id,scan_id,scan_id,document_id
                        FROM source_scan_items WHERE {applied}
                        ON CONFLICT(source_id,key) DO UPDATE SET path=excluded.path, sha256=excluded.sha256,
                          size=excluded.size, mtime=excluded.mtime, state='present', last_scan_id=excluded.last_scan_id,
                          document_id=excluded.document_id,
                          first_scan_id=CASE WHEN source_items.state='deleted' THEN excluded.first_scan_id ELSE source_items.first_scan_id END,
                          changed_scan_id=CASE WHEN source_items.state='deleted' OR source_items.sha256 IS NOT excluded.sha256
                              THEN excluded.changed_scan_id ELSE source_items.changed_scan_id END,
                          deleted_scan_id=NULL, moved_to=NULL""", (source_id, scan_id))
            moves = conn.execute(f"SELECT moved_from,key FROM source_scan_items WHERE {applied} AND verdict='moved'", (scan_id,))
            conn.executemany("UPDATE source_items SET state='deleted', deleted_scan_id=?, moved_to=? WHERE source_id=? AND key=?",
                             ((scan_id, key, source_id, origin) for origin, key in moves))
            if record_missing:
                conn.execute("""UPDATE source_items SET state='deleted', deleted_scan_id=? WHERE source_id=? AND state='present'
                                AND key IN (SELECT key FROM source_scan_items WHERE scan_id=? AND verdict='missing')""",
                             (scan_id, source_id, scan_id))
            else:
                conn.execute("UPDATE source_scan_items SET note='삭제로 기록하지 않음' WHERE scan_id=? AND verdict='missing'", (scan_id,))
            conn.execute("UPDATE source_scans SET state='applied', applied_at=?, options=?, outcome=?, error=NULL WHERE id=?",
                         (stamp, json.dumps(options, ensure_ascii=False), json.dumps(outcome, ensure_ascii=False), scan_id))
            conn.execute("UPDATE sources SET last_scan_id=?, updated_at=? WHERE id=?", (scan_id, stamp, source_id))
