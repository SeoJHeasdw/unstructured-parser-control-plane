"""SQLite document records and atomic lifecycle transitions."""
import base64
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
import json
import re
import sqlite3
from uuid import uuid4
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.capacity import HEAVY_BYTES, HEAVY_WORKBOOK_BYTES
from app.contained import CONTAINERS, MAX_LEVEL, NOTHING_TO_READ, listed
from app.formats import IMAGE_FORMATS


class ChunkChanged(Exception):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


RESULT_NAME = re.compile(r"^[0-9a-f]{32}-[0-9a-f]{32}\.md$")


def result_name(doc_id: str, run_id: str) -> str:
    """성공 실행의 결과 Markdown 이름(results 폴더 안). 실행마다 다르다."""
    return f"{doc_id}-{run_id}.md"


# 결과 파일 이름이 가리키는 실행: '{문서 ID}-{실행 ID}.md'이고 실행 ID가 16진수일 때만.
_NAMED_RUN = ("CASE WHEN length(d.result_file) = 68 AND d.result_file = d.id || '-' || substr(d.result_file, 34, 32) || '.md' "
              "AND substr(d.result_file, 34, 32) NOT GLOB '*[^0-9a-f]*' THEN substr(d.result_file, 34, 32) END")
# 문서의 최신 성공 실행. 포인터가 없으면(이관 전, 시작 때 결과를 확인하지 못한 문서) 결과 파일 이름으로 읽는다.
LATEST_RUN = f"COALESCE(d.latest_success_run_id, {_NAMED_RUN})"
# 실행의 결과 저장 키. 키가 없는 예전 실행은 이름 규칙으로 읽는다.
_RUN_KEY = "COALESCE(r.result_key, r.document_id || '-' || r.run_id || '.md')"
# 메모리를 많이 쓰는 작업: 큰 파일이거나, 파서를 한 번 죽여 다시 하는 파일.
_HEAVY_JOB = (f"(j.crashes > 0 OR d.size_bytes >= CASE WHEN d.format IN ('XLSX', 'XLSM', 'XLS') THEN {HEAVY_WORKBOOK_BYTES} ELSE {HEAVY_BYTES} END)")

# 안에 든 파일(c)을 읽었는지. 글자 없는 그림(no_text)은 읽을 것이 없어 읽은 것으로 센다. d: 꺼내 등록한 문서.
_UNREAD_FILE = ("(c.child_id IS NULL AND c.note NOT IN (" + ", ".join(f"'{note}'" for note in sorted(NOTHING_TO_READ)) + ") OR c.child_id IS NOT NULL AND NOT "
                "(d.status='completed' OR (d.status='failed' AND d.error_code='no_text' AND d.format IN ("
                + ", ".join(f"'{fmt}'" for fmt in sorted(IMAGE_FORMATS)) + "))))")
# 문서(root)마다 그 안의 모든 단계의 파일. scope는 root를 거르는 조건.
_INSIDE = """WITH RECURSIVE inside(root, parent_id, seq, child_id) AS (
    SELECT parent_id, parent_id, seq, child_id FROM contained_files {scope}
    UNION SELECT i.root, n.parent_id, n.seq, n.child_id FROM inside i JOIN contained_files n ON n.parent_id=i.child_id)"""


def _pdf_pages(evidence: dict | None) -> int | None:
    if isinstance(evidence, dict) and evidence.get("kind") == "pdf":
        pages = evidence.get("pages")
        if type(pages) is int and 0 < pages < 2**63:
            return pages
    return None


def ocr_counts(evidence: dict | None) -> dict[str, int | None]:
    timing = evidence.get("ocr_timing") if isinstance(evidence, dict) else None
    if isinstance(timing, dict):
        calls = timing.get("calls")
        descriptions = timing.get("description_calls", 0)
        retries = timing.get("retries", 0)
        reused = timing.get("reused", 0)
        if all(type(n) is int and 0 <= n < 2**63 for n in (calls, descriptions, retries, reused)) and descriptions <= calls:
            return {"ocr_calls": calls - descriptions + reused, "ocr_descriptions": descriptions, "ocr_retries": retries}
    return {"ocr_calls": None, "ocr_descriptions": None, "ocr_retries": None}


def _saved_evidence(value: str | None) -> dict | None:
    if not value:
        return None
    try:
        return json.loads(value)
    except ValueError:
        return None


class DocumentRepository:
    def __init__(self, database: Path):
        self.database = database
        self.fts = False   # 이 Python의 SQLite에 FTS5가 있으면 initialize가 켠다

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database, timeout=30)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=30000")
            connection.execute("PRAGMA synchronous=NORMAL")
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")  # 여러 작업자가 기록하는 동안에도 화면이 읽는다
            before_contained = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='contained_files'").fetchone() is None
            conn.executescript('''
            CREATE TABLE IF NOT EXISTS documents (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, format TEXT NOT NULL,
                size_bytes INTEGER NOT NULL, status TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                parser TEXT, parser_version TEXT, error TEXT,
                source_file TEXT NOT NULL, result_file TEXT, run_id TEXT,
                result_parser TEXT, result_parser_version TEXT, result_warnings TEXT, error_code TEXT
            );
            CREATE TABLE IF NOT EXISTS document_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id TEXT NOT NULL REFERENCES documents(id),
                created_at TEXT NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS events_document ON document_events(document_id, id);
            CREATE TABLE IF NOT EXISTS parse_runs (
                document_id TEXT NOT NULL REFERENCES documents(id),
                run_id TEXT NOT NULL,
                completed_at TEXT, parser TEXT, parser_version TEXT,
                ocr_enabled INTEGER, warnings TEXT NOT NULL, locations TEXT NOT NULL, duration_ms INTEGER, fidelity TEXT,
                PRIMARY KEY (document_id, run_id)
            );
            -- 접수한 파싱 작업. 서버가 다시 떠도 남아 이어서 처리한다. 끝나면(finish) 지운다.
            CREATE TABLE IF NOT EXISTS parse_jobs (
                document_id TEXT PRIMARY KEY REFERENCES documents(id),
                run_id TEXT NOT NULL,
                plan TEXT NOT NULL,               -- JSON: 접수할 때 정한 실행 조건
                unattended INTEGER NOT NULL DEFAULT 0,  -- 지켜보는 사람이 없는 묶음 작업
                running INTEGER NOT NULL DEFAULT 0,
                crashes INTEGER NOT NULL DEFAULT 0,     -- 처리 중에 파서나 서버가 죽은 횟수
                tries INTEGER NOT NULL DEFAULT 0,       -- 모델 게이트웨이 장애로 미룬 횟수
                not_before REAL NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS parse_jobs_due ON parse_jobs(not_before);
            CREATE INDEX IF NOT EXISTS parse_jobs_running ON parse_jobs(running) WHERE running=1;
            CREATE TABLE IF NOT EXISTS review_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id TEXT NOT NULL REFERENCES documents(id),
                run_id TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, decided_at TEXT,
                origin TEXT NOT NULL, spot TEXT, kind TEXT NOT NULL, severity TEXT,
                page INTEGER, sheet TEXT, cell TEXT, line INTEGER, line_end INTEGER, ref TEXT,
                note TEXT NOT NULL, source_text TEXT, source_hit TEXT, result_text TEXT, result_hit TEXT,
                status TEXT NOT NULL DEFAULT 'open', comment TEXT, batch INTEGER
            );
            CREATE INDEX IF NOT EXISTS reviews_document ON review_requests(document_id, id);
            CREATE INDEX IF NOT EXISTS reviews_status ON review_requests(status, id);
            CREATE INDEX IF NOT EXISTS reviews_updated ON review_requests(updated_at);
            -- 자동 대조 원장(2026-11-27): 실행·규칙 버전마다 한 번 계산해 둔다. 화면·에이전트·검수 요청이 같은 원장을 본다.
            CREATE TABLE IF NOT EXISTS qc_runs (
                document_id TEXT NOT NULL REFERENCES documents(id),
                run_id TEXT NOT NULL,
                rule_version TEXT NOT NULL,
                state TEXT NOT NULL,              -- pending | done | unavailable(원본을 읽을 수 없음)
                machine_state TEXT,               -- needs_review | undetermined | no_findings | pass_candidate (사람 판정 전)
                settled TEXT,                     -- 의심점이 없거나 모두 확인됐을 때의 상태(undetermined | no_findings | pass_candidate)
                spots_total INTEGER, high INTEGER, blocking INTEGER,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT, duration_ms INTEGER,
                result TEXT,                      -- JSON: method·summary·units·notes·reasons·checks(의심점 제외)
                PRIMARY KEY (document_id, run_id, rule_version)
            );
            CREATE TABLE IF NOT EXISTS qc_findings (
                document_id TEXT NOT NULL, run_id TEXT NOT NULL, rule_version TEXT NOT NULL,
                seq INTEGER NOT NULL,             -- S번호(문서 순서)
                finding_id TEXT NOT NULL,
                rank INTEGER NOT NULL,            -- 검수 우선순위(0부터)
                severity TEXT NOT NULL, kind TEXT NOT NULL, unit TEXT, page INTEGER, sheet TEXT, line INTEGER, line_end INTEGER,
                data TEXT NOT NULL,
                PRIMARY KEY (document_id, run_id, rule_version, seq)
            );
            -- 사람이 의심점 자리를 모델로 다시 읽은 기록. 결과와 판정은 바꾸지 않는다.
            CREATE TABLE IF NOT EXISTS spot_readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id TEXT NOT NULL, run_id TEXT NOT NULL, finding_id TEXT NOT NULL,
                created_at TEXT NOT NULL, data TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS spot_readings_finding ON spot_readings(document_id, run_id, finding_id, id);
            CREATE INDEX IF NOT EXISTS qc_findings_rank ON qc_findings(document_id, run_id, rule_version, rank);
            CREATE UNIQUE INDEX IF NOT EXISTS qc_findings_id ON qc_findings(document_id, run_id, rule_version, finding_id);
            -- 문서마다 저장하는 청크(app/chunk_index.py). 한 문서에 최신 성공 실행·지금 전략의 묶음 하나만 남긴다.
            CREATE TABLE IF NOT EXISTS milvus_collections (
                target TEXT NOT NULL, collection_id TEXT NOT NULL, name TEXT NOT NULL, dims INTEGER NOT NULL,
                marker TEXT NOT NULL, model_key TEXT, model TEXT,
                PRIMARY KEY (target, collection_id), UNIQUE (target, name)
            );
            CREATE TABLE IF NOT EXISTS chunk_sets (
                document_id TEXT NOT NULL REFERENCES documents(id),
                run_id TEXT NOT NULL,
                strategy_key TEXT NOT NULL,
                strategy TEXT NOT NULL,           -- JSON: 나눈 전략(kind·name·params)
                state TEXT NOT NULL,              -- ready | failed
                error TEXT, chunk_count INTEGER NOT NULL DEFAULT 0, text_sha256 TEXT,
                created_at TEXT NOT NULL,
                PRIMARY KEY (document_id, run_id, strategy_key)
            );
            -- 메일의 첨부와 ZIP 속 파일(app/contained.py). 꺼내 등록한 문서(child_id) 또는 꺼내지 않은 이유(note). 최신 성공 실행의 것만 둔다.
            CREATE TABLE IF NOT EXISTS contained_files (
                parent_id TEXT NOT NULL REFERENCES documents(id), seq INTEGER NOT NULL,
                address TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL,
                child_id TEXT REFERENCES documents(id), note TEXT,
                PRIMARY KEY (parent_id, seq)
            );
            CREATE TABLE IF NOT EXISTS contained_history (
                document_id TEXT NOT NULL, run_id TEXT NOT NULL, unread TEXT NOT NULL,
                PRIMARY KEY (document_id, run_id));
            CREATE INDEX IF NOT EXISTS contained_files_child ON contained_files(child_id);
            CREATE TABLE IF NOT EXISTS chunks (
                document_id TEXT NOT NULL, run_id TEXT NOT NULL, strategy_key TEXT NOT NULL, idx INTEGER NOT NULL,
                data TEXT NOT NULL,               -- JSON: 글·결과 구간·쪽·시트·제목 경로·종류·표시
                PRIMARY KEY (document_id, run_id, strategy_key, idx)
            );
            ''')
            # Upgrade existing databases in-place; preserve every existing document and event.
            conn.execute("BEGIN IMMEDIATE")
            fields = {row[1] for row in conn.execute("PRAGMA table_info(chunk_sets)")}
            for field in ("revision", "embedding"):
                if field not in fields:
                    conn.execute(f"ALTER TABLE chunk_sets ADD COLUMN {field} TEXT")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(documents)")}
            for column in ("result_parser", "result_parser_version", "result_warnings", "error_code", "source_sha256"):
                if column not in columns:
                    conn.execute(f"ALTER TABLE documents ADD COLUMN {column} TEXT")
            if "seq" not in columns:
                # 문서 번호(D번호). 화면과 작업 에이전트가 같은 번호로 문서를 부른다. 기존 문서는 올린 순서대로 매긴다.
                conn.execute("ALTER TABLE documents ADD COLUMN seq INTEGER")
                ordered = conn.execute("SELECT rowid FROM documents ORDER BY created_at, rowid")
                conn.executemany("UPDATE documents SET seq=? WHERE rowid=?",
                                 ((seq, row[0]) for seq, row in enumerate(ordered, 1)))
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS documents_seq ON documents(seq)")
            try:
                conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5(terms, tokenize=\"unicode61 remove_diacritics 0 tokenchars '_'\")")
                self.fts = True
            except sqlite3.OperationalError:
                self.fts = False
            run_columns = {row[1] for row in conn.execute("PRAGMA table_info(parse_runs)")}
            if "duration_ms" not in run_columns:
                conn.execute("ALTER TABLE parse_runs ADD COLUMN duration_ms INTEGER")
            if "fidelity" not in run_columns:
                conn.execute("ALTER TABLE parse_runs ADD COLUMN fidelity TEXT")
            for column in ("evidence", "options"):
                if column not in run_columns:
                    # evidence: 판정 근거(CSV 인코딩·구분자·열 수 등), options: 사용자가 지정한 원천 계약(구분자·인코딩)
                    conn.execute(f"ALTER TABLE parse_runs ADD COLUMN {column} TEXT")
            if "result_key" not in run_columns:
                conn.execute("ALTER TABLE parse_runs ADD COLUMN result_key TEXT")
            if "warning_codes" not in run_columns:
                conn.execute("ALTER TABLE parse_runs ADD COLUMN warning_codes TEXT")
            if "latest_success_run_id" not in columns:
                conn.execute("ALTER TABLE documents ADD COLUMN latest_success_run_id TEXT")
            # 최신 성공 실행 포인터는 그 문서의 성공 실행(parse_runs 행)만 가리킨다.
            conn.execute("""CREATE TRIGGER IF NOT EXISTS documents_latest_success_insert BEFORE INSERT ON documents
                WHEN NEW.latest_success_run_id IS NOT NULL
                BEGIN SELECT RAISE(ABORT, 'latest_success_run_id: 새 문서에는 성공 실행이 없습니다'); END""")
            conn.execute("""CREATE TRIGGER IF NOT EXISTS documents_latest_success_update BEFORE UPDATE OF latest_success_run_id ON documents
                WHEN NEW.latest_success_run_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM parse_runs WHERE document_id = NEW.id AND run_id = NEW.latest_success_run_id)
                BEGIN SELECT RAISE(ABORT, 'latest_success_run_id: 이 문서의 성공 실행이 아닙니다'); END""")
            if "settled" not in {row[1] for row in conn.execute("PRAGMA table_info(qc_runs)")}:
                conn.execute("ALTER TABLE qc_runs ADD COLUMN settled TEXT")
            review_columns = {row[1] for row in conn.execute("PRAGMA table_info(review_requests)")}
            for column in ("finding_id", "rule_version"):
                if column not in review_columns:
                    conn.execute(f"ALTER TABLE review_requests ADD COLUMN {column} TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS reviews_finding ON review_requests(document_id, run_id, finding_id)")
            conn.execute("UPDATE documents SET result_parser=parser WHERE result_file IS NOT NULL AND result_parser IS NULL")
            conn.execute("UPDATE documents SET result_parser_version=parser_version WHERE result_file IS NOT NULL AND result_parser_version IS NULL")
            # Older results did not record warnings. Default to the same OCR warning for PDFs.
            conn.execute("UPDATE documents SET result_warnings=? WHERE result_file IS NOT NULL AND result_warnings IS NULL AND format='PDF'", (json.dumps(["OCR 미적용: 스캔·이미지 페이지 내용 누락 가능"], ensure_ascii=False),))
            conn.execute("UPDATE documents SET result_warnings='[]' WHERE result_file IS NOT NULL AND result_warnings IS NULL")
            # Legacy metadata identifies only the last successful artifact.
            conn.execute(f"""
                INSERT OR IGNORE INTO parse_runs (document_id, run_id, completed_at, parser, parser_version, ocr_enabled, warnings, locations)
                SELECT d.id, substr(d.result_file, 34, 32),
                    COALESCE((SELECT e.created_at FROM document_events e
                        WHERE e.document_id=d.id AND e.status='completed' ORDER BY e.id DESC LIMIT 1),
                        CASE WHEN d.status='completed' THEN d.updated_at END),
                    d.result_parser, d.result_parser_version, NULL, d.result_warnings, '[]'
                FROM documents d
                WHERE ({_NAMED_RUN}) IS NOT NULL
            """)
            if "last_duration_ms" not in columns:
                conn.execute("ALTER TABLE documents ADD COLUMN last_duration_ms INTEGER")
                conn.execute(f"""UPDATE documents AS d SET last_duration_ms=(
                    SELECT r.duration_ms FROM parse_runs r WHERE r.document_id=d.id AND r.run_id={LATEST_RUN})
                    WHERE d.result_file IS NOT NULL""")
            summary_columns = ("pdf_pages", "ocr_calls", "ocr_descriptions", "ocr_retries")
            missing = [column for column in summary_columns if column not in columns]
            if missing:
                for column in missing:
                    conn.execute(f"ALTER TABLE documents ADD COLUMN {column} INTEGER")
                rows = conn.execute(f"""SELECT d.id, r.evidence FROM documents d JOIN parse_runs r
                    ON r.document_id=d.id AND r.run_id={LATEST_RUN} WHERE d.format='PDF' AND r.evidence IS NOT NULL""")
                for row in rows:
                    evidence = _saved_evidence(row["evidence"])
                    values = {"pdf_pages": _pdf_pages(evidence), **ocr_counts(evidence)}
                    if any(values[column] is not None for column in missing):
                        conn.execute("""UPDATE documents SET pdf_pages=COALESCE(pdf_pages, :pdf_pages),
                            ocr_calls=:ocr_calls, ocr_descriptions=:ocr_descriptions, ocr_retries=:ocr_retries WHERE id=:id""",
                                     {"id": row["id"], **values})
            for column in ("level", "zip_level"):   # 올린 파일은 0, 메일·ZIP에서 꺼낸 문서는 든 문서보다 하나 깊다. zip_level은 지나온 ZIP 수
                if column not in columns:
                    conn.execute(f"ALTER TABLE documents ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
            if before_contained:
                rows = conn.execute(f"""SELECT d.id, r.evidence FROM documents d JOIN parse_runs r
                    ON r.document_id=d.id AND r.run_id={LATEST_RUN} WHERE d.format IN ('EML', 'MSG') AND r.evidence IS NOT NULL""").fetchall()
                counts = [(row["id"], listed(_saved_evidence(row["evidence"]))) for row in rows]
                conn.executemany("INSERT INTO contained_files (parent_id, seq, address, name, size, note) VALUES (?, 1, '', ?, 0, 'older')",
                                 ((doc_id, f"첨부 {count}개") for doc_id, count in counts if count))

    @staticmethod
    def _event(conn: sqlite3.Connection, document_id: str, status: str, message: str) -> None:
        conn.execute("INSERT INTO document_events (document_id, created_at, status, message) VALUES (?, ?, ?, ?)", (document_id, now(), status, message))

    def create(self, doc_id: str, name: str, format: str, size: int, source_file: str, message: str | None = None,
               source_sha256: str | None = None) -> dict[str, Any]:
        timestamp = now()
        with self.connect() as conn:
            conn.execute("INSERT INTO documents (id,name,format,size_bytes,status,created_at,updated_at,source_file,source_sha256,seq) "
                         "VALUES (?,?,?,?,?,?,?,?,?,(SELECT COALESCE(MAX(seq), 0) + 1 FROM documents))",
                         (doc_id,name,format,size,"uploaded",timestamp,timestamp,source_file,source_sha256))
            self._event(conn, doc_id, "uploaded", message or "파일을 로컬에 저장했습니다. 아직 처리하지 않았습니다.")
        return self.get(doc_id)  # type: ignore[return-value]

    def get(self, doc_id: str) -> dict[str, Any] | None:
        """문서 행과 최신 성공 실행(latest_run, 없으면 None)."""
        with self.connect() as conn:
            row = conn.execute(f"SELECT d.*, {LATEST_RUN} AS latest_run FROM documents d WHERE d.id=?", (doc_id,)).fetchone()
            return dict(row) if row else None

    def list_all(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM documents ORDER BY created_at DESC, rowid DESC")]

    # ------------------------------------------------------------ 문서함 목록(서버 쪽 검색·상태·확장자·정렬·커서)
    _DISPLAY_STATUS = ("CASE WHEN status='failed' AND error_code='no_text' AND format IN ('PNG','JPG','JPEG','BMP','TIFF','TIF','GIF','WEBP') "
                       "THEN 'no_text' ELSE status END")
    _SORTS = {
        # 정렬 이름 → (ORDER BY, 커서 열, 다음 쪽 조건)
        "recent": ("seq DESC", ("seq",), "seq < ?"),
        "updated": ("updated_at DESC, seq DESC", ("updated_at", "seq"), "(updated_at < ? OR (updated_at = ? AND seq < ?))"),
        "name": ("name COLLATE NOCASE ASC, seq ASC", ("name", "seq"), "(name COLLATE NOCASE > ? OR (name COLLATE NOCASE = ? AND seq > ?))"),
    }

    def _filters(self, query: str, status: str, formats: list[str] | None) -> tuple[list[str], list[Any]]:
        where: list[str] = []
        params: list[Any] = []
        text = (query or "").strip()
        if text:
            number = re.fullmatch(r"(?:[dD]\s*-?\s*|#)?0*(\d{1,9})", text)
            where.append("(instr(lower(name || ' ' || format || ' ' || id), lower(?)) > 0" + (" OR seq = ?" if number else "") + ")")
            params.append(text)
            if number:
                params.append(int(number.group(1)))
        if status and status != "all":
            if status == "attention":
                where.append(f"{self._DISPLAY_STATUS} IN ('failed', 'unsupported')")
            else:
                where.append(f"{self._DISPLAY_STATUS} = ?")
                params.append(status)
        if formats is not None:
            where.append(f"format IN ({', '.join('?' * len(formats))})" if formats else "0")
            params += formats
        return where, params

    def list_page(self, *, query: str = "", status: str = "all", formats: list[str] | None = None, sort: str = "recent",
                  cursor: str | None = None, limit: int = 50,
                  qc_filter: tuple[str, Callable[[dict], bool]] | None = None) -> dict[str, Any]:
        """한 쪽(limit)과 조건에 맞는 전체 수, 다음 쪽 커서, 확장자·상태별 수.

        확장자별 수는 검색·상태 조건을 적용한 전체 집합 기준이고(확장자 조건은 빼고), 상태별 수는 검색·확장자 조건 기준이다.
        커서는 정렬 열 + 문서 번호(바뀌지 않음)의 키라서, 읽는 사이에 새 문서가 올라와도 같은 행이 두 번 나오지 않는다."""
        order, columns, after = self._SORTS.get(sort, self._SORTS["recent"])
        where, params = self._filters(query, status, formats)
        page_where, page_params = list(where), list(params)
        if cursor:
            key = _decode_cursor(cursor, len(columns))
            if key is not None:
                page_where.append(after)
                page_params += [key[0]] if len(columns) == 1 else [key[0], key[0], key[1]]
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        page_clause = (" WHERE " + " AND ".join(page_where)) if page_where else ""
        with self.connect() as conn:
            source = "documents"
            if qc_filter:
                version, matches = qc_filter
                conn.execute("BEGIN")
                conn.execute("CREATE TEMP TABLE qc_selection (id TEXT PRIMARY KEY) WITHOUT ROWID")
                scope = self._qc_overview(conn, version, None)
                conn.executemany("INSERT INTO qc_selection VALUES (?)", ((r["id"],) for r in scope if matches(r)))
                source = "(SELECT * FROM documents WHERE id IN (SELECT id FROM qc_selection))"
            rows = [dict(row) for row in conn.execute(f"SELECT * FROM {source}{page_clause} ORDER BY {order} LIMIT ?", (*page_params, limit + 1))]
            total = conn.execute(f"SELECT COUNT(*) FROM {source}{clause}", params).fetchone()[0]
            format_where, format_params = self._filters(query, status, None)
            formats_count = {row[0]: row[1] for row in conn.execute(
                f"SELECT format, COUNT(*) FROM {source}" + (" WHERE " + " AND ".join(format_where) if format_where else "") + " GROUP BY format",
                format_params)}
            status_where, status_params = self._filters(query, "all", formats)
            statuses = {row[0]: row[1] for row in conn.execute(
                f"SELECT {self._DISPLAY_STATUS} AS display, COUNT(*) FROM {source}" + (" WHERE " + " AND ".join(status_where) if status_where else "")
                + " GROUP BY display", status_params)}
        following = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            following = _encode_cursor([last[column] for column in columns])
        return {"documents": rows, "total": total, "next_cursor": following, "facets": {"formats": formats_count, "statuses": statuses}}

    def stamp(self) -> str:
        """목록과 판정 집계의 변경 표식."""
        with self.connect() as conn:
            count, last, changed = conn.execute("SELECT COUNT(*), COALESCE(MAX(seq), 0), COALESCE(MAX(updated_at), '') FROM documents").fetchone()
            checked = conn.execute("SELECT COALESCE(MAX(updated_at), '') FROM qc_runs").fetchone()[0]  # 자동 대조 배지
            reviewed = conn.execute("SELECT COALESCE(MAX(updated_at), '') FROM review_requests").fetchone()[0]
        return f"{count}:{last}:{changed}:{checked}:{reviewed}"

    def get_many(self, ids: list[str]) -> list[dict[str, Any]]:
        if not ids:
            return []
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(f"SELECT * FROM documents WHERE id IN ({', '.join('?' * len(ids))})", ids)]

    def outcomes(self, ids: list[str]) -> list[dict[str, Any]]:
        """문서마다 상태·실패 코드와 최신 성공 실행의 경고 코드(많은 문서를 한 번에 요약할 때)."""
        found = []
        with self.connect() as conn:
            for start in range(0, len(ids), self._IDS_PER_QUERY):
                chunk = ids[start:start + self._IDS_PER_QUERY]
                rows = conn.execute(f"""SELECT d.id, d.seq, d.name, d.format, d.status, d.error_code, r.warning_codes FROM documents d
                    LEFT JOIN parse_runs r ON r.document_id=d.id AND r.run_id={LATEST_RUN}
                    WHERE d.id IN ({', '.join('?' * len(chunk))})""", chunk)
                for row in rows:
                    item = dict(row)
                    item["warning_codes"] = [code or "other" for code in json.loads(item["warning_codes"] or "[]")]
                    if item["format"] in CONTAINERS:
                        unread = self._unread_rows(conn, item["id"])
                        item.update(unread=len(unread), working=sum(r["status"] == "processing" for r in unread),
                                    failed_inside=sum(r["status"] == "failed" for r in unread))
                    found.append(item)
        return found

    def claim(self, doc_id: str, run_id: str, parser: str | None, plan: str | None = None, unattended: bool = False) -> bool:
        """문서를 처리 중으로 바꾼다. plan(JSON)을 주면 같은 트랜잭션에서 작업 대기열에 넣는다."""
        with self.connect() as conn:
            return self._claim(conn, doc_id, run_id, parser, plan, unattended, "status != 'processing'", "로컬 처리 요청을 접수했습니다.")

    def _claim(self, conn: sqlite3.Connection, doc_id: str, run_id: str, parser: str | None, plan: str | None, unattended: bool,
               when: str, message: str) -> bool:
        changed = conn.execute(f"UPDATE documents SET status='processing', updated_at=?, parser=?, error=NULL, error_code=NULL, run_id=? WHERE id=? AND {when}",
                               (now(), parser, run_id, doc_id)).rowcount
        if changed:
            self._event(conn, doc_id, "processing", message)
            conn.execute("DELETE FROM parse_jobs WHERE document_id=?", (doc_id,))
            if plan is not None:
                conn.execute("INSERT INTO parse_jobs (document_id, run_id, plan, unattended) VALUES (?, ?, ?, ?)", (doc_id, run_id, plan, int(unattended)))
        return bool(changed)

    # ------------------------------------------------------------ 작업 대기열
    def job(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM parse_jobs WHERE run_id=?", (run_id,)).fetchone()
            return dict(row) if row else None

    def next_job(self, moment: float) -> dict[str, Any] | None:
        """지금 처리할 수 있는 가장 앞의 작업을 처리 중으로 표시해 돌려준다.
        메모리를 많이 쓰는 작업(큰 파일, 파서를 한 번 죽인 파일)은 그런 작업이 처리 중이면 건너뛰고 뒤의 작업을 준다."""
        with self.connect() as conn:
            if conn.execute("SELECT 1 FROM parse_jobs WHERE running=0 AND not_before<=? LIMIT 1", (moment,)).fetchone() is None:
                return None
            conn.execute("BEGIN IMMEDIATE")
            joined = "parse_jobs j JOIN documents d ON d.id=j.document_id"
            crowded = conn.execute(f"SELECT 1 FROM {joined} WHERE j.running=1 AND {_HEAVY_JOB} LIMIT 1").fetchone() is not None
            row = conn.execute(f"SELECT j.rowid, j.* FROM {joined} WHERE j.running=0 AND j.not_before<=? "
                               + (f"AND NOT {_HEAVY_JOB} " if crowded else "") + "ORDER BY j.not_before, j.rowid LIMIT 1", (moment,)).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE parse_jobs SET running=1 WHERE rowid=?", (row["rowid"],))
            return dict(row)

    def has_jobs(self, ready_by: float | None = None) -> bool:
        with self.connect() as conn:
            if ready_by is None:
                return conn.execute("SELECT 1 FROM parse_jobs LIMIT 1").fetchone() is not None
            return conn.execute("SELECT 1 FROM parse_jobs WHERE running=1 OR not_before<=? LIMIT 1", (ready_by,)).fetchone() is not None

    def defer_job(self, run_id: str, not_before: float, *, crashed: bool = False, message: str) -> None:
        with self.connect() as conn:
            column = "crashes" if crashed else "tries"
            conn.execute(f"UPDATE parse_jobs SET running=0, not_before=?, {column}={column}+1 WHERE run_id=?", (not_before, run_id))
            row = conn.execute("SELECT document_id FROM parse_jobs WHERE run_id=?", (run_id,)).fetchone()
            if row:
                self._event(conn, row[0], "processing", message)

    def release_jobs(self, run_id: str | None = None) -> None:
        """정상 종료: 하던 작업(run_id가 없으면 전부)을 죽은 횟수에 세지 않고 대기로 돌린다."""
        with self.connect() as conn:
            if run_id is None:
                conn.execute("UPDATE parse_jobs SET running=0 WHERE running=1")
            else:
                conn.execute("UPDATE parse_jobs SET running=0 WHERE run_id=?", (run_id,))

    def drop_job(self, run_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM parse_jobs WHERE run_id=?", (run_id,))

    def recover_jobs(self, max_crashes: int) -> list[tuple[str, str]]:
        """시작할 때: 처리 중에 멈춘 작업을 대기로 돌리고, 죽은 횟수가 max_crashes에 이른 (문서, 실행)을 돌려준다."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE parse_jobs SET running=0, crashes=crashes+1, not_before=1 WHERE running=1")
            conn.execute("DELETE FROM parse_jobs WHERE NOT EXISTS (SELECT 1 FROM documents d WHERE d.id=parse_jobs.document_id "
                         "AND d.status='processing' AND d.run_id=parse_jobs.run_id)")
            return [(row[0], row[1]) for row in conn.execute("SELECT document_id, run_id FROM parse_jobs WHERE crashes>=?", (max_crashes,))]

    def finish(self, doc_id: str, run_id: str, *, status: str, parser: str | None, parser_version: str | None, result_file: str | None, error: str | None, warnings: list[str] | None = None, ocr_enabled: bool | None = None, locations: list[dict] | None = None, duration_ms: int | None = None, error_code: str | None = None, fidelity: dict | None = None, evidence: dict | None = None, options: dict | None = None, qc_version: str | None = None, warning_codes: list[str | None] | None = None,
               contained: list[dict] | None = None, follow: Iterable[tuple[str, str, str | None, str, str | None]] = ()) -> bool:
        """contained: 안에 든 파일의 행(address·name·size·child_id·note). follow: 이어서 파싱할 문서(문서, 실행, 파서, 실행 조건 JSON, 재처리할 성공 실행).
        성공 실행과 같은 트랜잭션에서 남겨, 결과를 확정한 뒤 서버가 꺼져도 안에 든 파일의 파싱이 빠지지 않는다."""
        assert status in {"completed", "failed", "unsupported"}
        with self.connect() as conn:
            if status == "completed":
                if contained is not None:
                    conn.execute("BEGIN IMMEDIATE")
                    previous = conn.execute(f"SELECT {LATEST_RUN} FROM documents d WHERE d.id=?", (doc_id,)).fetchone()
                timestamp = now()
                warnings_json = json.dumps(warnings or [], ensure_ascii=False)
                changed = conn.execute("UPDATE documents SET status=?, updated_at=?, parser=?, parser_version=?, result_file=?, result_parser=?, result_parser_version=?, result_warnings=?, error=NULL, error_code=NULL, run_id=NULL WHERE id=? AND status='processing' AND run_id=?", (status, timestamp, parser, parser_version, result_file, parser, parser_version, warnings_json, doc_id, run_id)).rowcount
                if changed:
                    conn.execute("INSERT INTO parse_runs (document_id, run_id, completed_at, parser, parser_version, ocr_enabled, warnings, locations, duration_ms, fidelity, evidence, options, result_key, warning_codes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (doc_id, run_id, timestamp, parser, parser_version, ocr_enabled, warnings_json, json.dumps(locations or [], ensure_ascii=False), duration_ms,
                         json.dumps(fidelity, ensure_ascii=False) if fidelity is not None else None,
                         json.dumps(evidence, ensure_ascii=False) if evidence is not None else None,
                         json.dumps(options, ensure_ascii=False) if options else None, result_file,
                         json.dumps(warning_codes) if warning_codes is not None else None))
                    conn.execute("""UPDATE documents SET latest_success_run_id=:run_id, last_duration_ms=:duration,
                        pdf_pages=COALESCE(:pages, pdf_pages), ocr_calls=:ocr_calls, ocr_descriptions=:ocr_descriptions,
                        ocr_retries=:ocr_retries WHERE id=:id""",
                                 {"id": doc_id, "run_id": run_id, "duration": duration_ms, "pages": _pdf_pages(evidence),
                                  **ocr_counts(evidence)})
                    if contained is not None:
                        if previous and previous[0]:
                            conn.execute("INSERT OR REPLACE INTO contained_history VALUES(?,?,?)",
                                         (doc_id, previous[0], json.dumps(self._unread_rows(conn, doc_id), ensure_ascii=False)))
                        conn.execute("DELETE FROM contained_files WHERE parent_id=?", (doc_id,))
                        conn.executemany("INSERT INTO contained_files (parent_id, seq, address, name, size, child_id, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                         ((doc_id, seq, row["address"], row["name"], row["size"], row["child_id"], row["note"])
                                          for seq, row in enumerate(contained, start=1)))
                        for child_id, child_run, child_parser, plan, retry in follow:
                            if retry and not conn.execute("""SELECT 1 FROM documents WHERE id=? AND status='completed'
                                                            AND latest_success_run_id=?""", (child_id, retry)).fetchone():
                                continue
                            when = "status='completed'" if retry else "status='uploaded'"
                            self._claim(conn, child_id, child_run, child_parser, plan, True, when, "이 파일이 든 문서를 파싱해 함께 접수했습니다.")
                    if qc_version:
                        # 성공 실행과 같은 트랜잭션에서 자동 대조 대기를 등록한다: 결과를 확정한 뒤 작업자가 죽어도 '미평가'가 남는다.
                        conn.execute("INSERT OR IGNORE INTO qc_runs (document_id, run_id, rule_version, state, created_at, updated_at) VALUES (?, ?, ?, 'pending', ?, ?)",
                                     (doc_id, run_id, qc_version, timestamp, timestamp))
            else:
                # Keep the last successful result and its parser metadata on failure.
                changed = conn.execute("UPDATE documents SET status=?, updated_at=?, parser=?, error=?, error_code=?, run_id=NULL WHERE id=? AND status='processing' AND run_id=?", (status, now(), parser, error, error_code, doc_id, run_id)).rowcount
            conn.execute("DELETE FROM parse_jobs WHERE run_id=?", (run_id,))
            if changed:
                self._event(conn, doc_id, status, "파싱을 완료했습니다." if status == "completed" else (error or "처리하지 못했습니다."))
            return bool(changed)

    def parse_runs(self, doc_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(f"""
                SELECT r.run_id, r.completed_at, r.parser, r.parser_version, r.ocr_enabled, r.duration_ms,
                    CASE WHEN d.format='PDF' THEN r.evidence END AS evidence,
                    COALESCE(r.run_id = {LATEST_RUN}, 0) AS is_latest
                FROM parse_runs r JOIN documents d ON r.document_id=d.id
                WHERE r.document_id=? ORDER BY r.completed_at DESC, r.rowid DESC
            """, (doc_id,))
            runs = []
            for row in rows:
                run = dict(row)
                run.update(ocr_counts(_saved_evidence(run.pop("evidence"))))
                runs.append(run)
            return runs

    def parse_run(self, doc_id: str, run_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(f"""
                SELECT r.run_id, r.completed_at, r.parser, r.parser_version, r.ocr_enabled, r.duration_ms, r.warnings, r.locations, r.fidelity,
                    r.evidence, r.options, r.warning_codes, {_RUN_KEY} AS result_key,
                    COALESCE(r.run_id = {LATEST_RUN}, 0) AS is_latest
                FROM parse_runs r JOIN documents d ON r.document_id=d.id
                WHERE r.document_id=? AND r.run_id=?
            """, (doc_id, run_id)).fetchone()
            return dict(row) if row else None

    def record_event(self, doc_id: str, status: str, message: str) -> None:
        with self.connect() as conn:
            self._event(conn, doc_id, status, message)

    def recover_interrupted(self) -> int:
        message = "서버가 재시작되어 처리가 중단되었습니다. 다시 실행해 주세요."
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            orphan = "status='processing' AND id NOT IN (SELECT document_id FROM parse_jobs)"
            ids = [row[0] for row in conn.execute(f"SELECT id FROM documents WHERE {orphan}")]
            conn.execute(f"UPDATE documents SET status='failed', updated_at=?, error=?, error_code='interrupted', run_id=NULL WHERE {orphan}", (now(), message))
            for doc_id in ids:
                self._event(conn, doc_id, "failed", message)
            return len(ids)

    def finish_events(self, document_ids) -> dict[str, list[tuple[str, str]]]:
        """문서별 처리 끝 이벤트(완료·실패·처리 경로 없음)의 (시각, 상태), 오래된 것부터."""
        ids = list(dict.fromkeys(document_ids))
        result: dict[str, list[tuple[str, str]]] = {}
        with self.connect() as conn:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                rows = conn.execute("SELECT document_id, created_at, status FROM document_events WHERE status IN ('completed', 'failed', 'unsupported') "
                                    f"AND document_id IN ({', '.join('?' * len(chunk))}) ORDER BY id", chunk)
                for doc_id, created_at, status in rows:
                    result.setdefault(doc_id, []).append((created_at, status))
        return result

    def history(self, doc_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return [dict(row) for row in conn.execute("SELECT created_at,status,message FROM document_events WHERE document_id=? ORDER BY id", (doc_id,))]

    # ------------------------------------------------------------ 메일의 첨부와 ZIP 속 파일
    def set_level(self, doc_id: str, level: int, zip_level: int, *, created: bool) -> dict | None:
        """꺼낸 문서의 깊이. 이미 있던 문서면 더 얕은 쪽을 남긴다."""
        with self.connect() as conn:
            if created:
                conn.execute("UPDATE documents SET level=?, zip_level=? WHERE id=?", (level, zip_level, doc_id))
            else:
                conn.execute("UPDATE documents SET level=MIN(level, ?), zip_level=MIN(zip_level, ?) WHERE id=?", (level, zip_level, doc_id))
                if level < MAX_LEVEL:
                    prior = conn.execute(f"""SELECT r.run_id,r.options,r.evidence FROM documents d JOIN parse_runs r
                        ON r.document_id=d.id AND r.run_id={LATEST_RUN}
                        WHERE d.id=? AND d.status='completed' AND EXISTS (
                            SELECT 1 FROM contained_files c WHERE c.parent_id=d.id AND
                            (c.note='too-deep' OR (c.note='nested-zip' AND ?=0 AND d.format!='ZIP')))""", (doc_id, zip_level)).fetchone()
                    if prior:
                        return dict(prior)
        return None

    def contained(self, doc_id: str) -> list[dict[str, Any]]:
        """안에 든 파일과 그것을 등록한 문서의 지금 상태. unread_inside: 그 문서 안에서 읽지 않은 파일 수."""
        with self.connect() as conn:
            rows = [dict(row) for row in conn.execute(f"""SELECT c.seq, c.address, c.name, c.size, c.note, c.child_id, {_UNREAD_FILE} AS unread,
                    d.seq AS doc_seq, d.name AS doc_name, d.format, d.status, d.error, d.error_code
                FROM contained_files c LEFT JOIN documents d ON d.id=c.child_id WHERE c.parent_id=? ORDER BY c.seq""", (doc_id,))]
            inner = self._unread_files(conn, [row["child_id"] for row in rows if row["child_id"]])
        return [{**row, "unread": bool(row["unread"]), "unread_inside": inner.get(row["child_id"], 0)} for row in rows]

    def containers(self, ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        """문서마다 그것이 첨부·ZIP 항목으로 든 문서들(먼저 올린 것부터)."""
        out: dict[str, list[dict[str, Any]]] = {}
        wanted = list(dict.fromkeys(ids))
        with self.connect() as conn:
            for start in range(0, len(wanted), self._IDS_PER_QUERY):
                part = wanted[start:start + self._IDS_PER_QUERY]
                for row in conn.execute(f"""SELECT DISTINCT c.child_id, d.id, d.seq, d.name, d.format FROM contained_files c JOIN documents d ON d.id=c.parent_id
                        WHERE c.child_id IN ({', '.join('?' * len(part))}) ORDER BY d.seq""", part):
                    item = dict(row)
                    out.setdefault(item.pop("child_id"), []).append(item)
        return out

    def _unread_files(self, conn: sqlite3.Connection, ids: list[str] | None) -> dict[str, int]:
        """문서마다 안에 든 파일(안쪽 단계 포함) 가운데 읽지 않은 수. 0이면 없다. ids=None이면 전체 문서."""
        out: dict[str, int] = {}
        for start in range(0, len(ids) if ids is not None else 1, self._IDS_PER_QUERY):
            part = ids[start:start + self._IDS_PER_QUERY] if ids is not None else []
            scope = f"WHERE parent_id IN ({', '.join('?' * len(part))})" if ids is not None else ""
            out.update({row[0]: row[1] for row in conn.execute(f"""{_INSIDE.format(scope=scope)}
                SELECT i.root, COUNT(DISTINCT c.rowid) FROM inside i JOIN contained_files c ON c.parent_id=i.parent_id AND c.seq=i.seq
                LEFT JOIN documents d ON d.id=c.child_id WHERE {_UNREAD_FILE} GROUP BY i.root""", part)})
        return out

    @staticmethod
    def _unread_rows(conn, doc_id):
        return [dict(row) for row in conn.execute(f"""{_INSIDE.format(scope='WHERE parent_id=?')}
            SELECT c.name, c.note, d.status, d.error_code FROM inside i
            JOIN contained_files c ON c.parent_id=i.parent_id AND c.seq=i.seq LEFT JOIN documents d ON d.id=c.child_id
            WHERE {_UNREAD_FILE} ORDER BY i.root!=i.parent_id, c.parent_id, c.seq""", (doc_id,))]

    def unread_files(self, doc_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return self._unread_rows(conn, doc_id)

    def unread_at_run(self, doc_id, run_id):
        with self.connect() as conn:
            conn.execute("BEGIN")
            if conn.execute(f"SELECT 1 FROM documents d WHERE d.id=? AND {LATEST_RUN}=?", (doc_id, run_id)).fetchone():
                return self._unread_rows(conn, doc_id)
            row = conn.execute("SELECT unread FROM contained_history WHERE document_id=? AND run_id=?", (doc_id, run_id)).fetchone()
            if row:
                return json.loads(row[0])
            run = conn.execute("SELECT evidence FROM parse_runs WHERE document_id=? AND run_id=?", (doc_id, run_id)).fetchone()
            return None if run and listed(_saved_evidence(run[0])) else []

    # ------------------------------------------------------------ 검수 요청(V번호)
    # 사람이 원문 대조로 확인할 곳. 작업 에이전트(flag)나 화면(자동 대조 지점의 판정)이 만들고, 사람이 맞음·틀림·보류를 남긴다.
    _REVIEW_COLUMNS = ("run_id", "origin", "spot", "kind", "severity", "page", "sheet", "cell", "line", "line_end", "ref",
                       "note", "source_text", "source_hit", "result_text", "result_hit", "status", "comment", "batch",
                       "finding_id", "rule_version")
    _REVIEW_SELECT = """
        SELECT r.*, d.seq AS document_seq, d.name AS document_name, d.format AS document_format, d.status AS document_status,
            CASE WHEN r.run_id IS NULL THEN NULL ELSE COALESCE(r.run_id = """ + LATEST_RUN + """, 0) END AS is_latest_run
        FROM review_requests r JOIN documents d ON d.id = r.document_id"""

    def _review(self, conn: sqlite3.Connection, review_id: int) -> dict[str, Any] | None:
        row = conn.execute(self._REVIEW_SELECT + " WHERE r.id=?", (review_id,)).fetchone()
        return dict(row) if row else None

    def review(self, review_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            return self._review(conn, review_id)

    def reconcile_latest(self, results: Path) -> dict[str, int]:
        """최신 성공 실행 포인터와 실행별 결과 키를 결과 파일 이름·성공 이력·실제 파일과 대조해 맞춘다(서버 시작 때).
        기준은 결과 파일 이름이 가리키는 실행이다(완료 시각으로 추측하지 않음). 이미 맞는 행은 다시 쓰지 않고,
        확인하지 못한 문서는 포인터를 비우고 사유별로 센다."""
        counts: Counter[str] = Counter()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for doc_id, run_id in conn.execute("SELECT document_id, run_id FROM parse_runs WHERE result_key IS NULL").fetchall():
                name = result_name(doc_id, run_id)
                if RESULT_NAME.fullmatch(name) and (results / name).is_file():
                    conn.execute("UPDATE parse_runs SET result_key=? WHERE document_id=? AND run_id=?", (name, doc_id, run_id))
                    counts["result_keys"] += 1
            rows = conn.execute("""
                SELECT d.id, d.status, d.result_file, d.latest_success_run_id,
                    (SELECT COUNT(*) FROM parse_runs r WHERE r.document_id = d.id)
                FROM documents d
                WHERE (d.result_file IS NOT NULL OR d.latest_success_run_id IS NOT NULL)
                    AND (d.latest_success_run_id IS NULL OR d.result_file IS NULL
                         OR d.result_file != d.id || '-' || d.latest_success_run_id || '.md')""").fetchall()
            for doc_id, status, name, pointer, successes in rows:
                target, problem = self._named_success(conn, results, doc_id, name)
                if problem:
                    counts[problem] += 1
                elif status != "completed" and successes > 1:
                    counts["previous_success"] += 1   # 재처리 중·실패: 앞선 성공본을 계속 가리킨다
                if target != pointer:
                    conn.execute("UPDATE documents SET latest_success_run_id=? WHERE id=?", (target, doc_id))
                    counts["filled" if pointer is None else "corrected" if target else "cleared"] += 1
        return dict(counts)

    @staticmethod
    def _named_success(conn: sqlite3.Connection, results: Path, doc_id: str, name: str | None) -> tuple[str | None, str | None]:
        """결과 파일 이름이 가리키는 이 문서의 성공 실행(확인되면)과, 확인하지 못한 사유."""
        if name is None:
            return None, "no_result_file"
        if not RESULT_NAME.fullmatch(name):
            return None, "legacy_name"
        if not name.startswith(doc_id + "-"):
            return None, "foreign_run"
        run_id = name[33:65]
        if not conn.execute("SELECT 1 FROM parse_runs WHERE document_id=? AND run_id=?", (doc_id, run_id)).fetchone():
            return None, "no_run"
        if not (results / name).is_file():
            return None, "missing_file"
        return run_id, None

    def create_review(self, document_id: str, fields: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """(검수 요청, 새로 만들었는지). 같은 실행의 같은 자동 대조 지점(S번호)은 하나만 둔다."""
        values = {key: fields.get(key) for key in self._REVIEW_COLUMNS}
        values["status"] = values["status"] or "open"
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            timestamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            row = None
            if values["finding_id"] and values["run_id"]:
                # 같은 실행의 같은 의심점(finding ID)은 하나만. 규칙 버전이 바뀌어 S번호가 달라져도 같은 사실이면 같은 V다.
                row = conn.execute("SELECT id FROM review_requests WHERE document_id=? AND run_id=? AND finding_id=?",
                                   (document_id, values["run_id"], values["finding_id"])).fetchone()
            elif values["spot"] and values["run_id"]:
                row = conn.execute("SELECT id FROM review_requests WHERE document_id=? AND run_id=? AND spot=? AND finding_id IS NULL",
                                   (document_id, values["run_id"], values["spot"])).fetchone()
            if row:
                return self._review(conn, row[0]), False  # type: ignore[return-value]
            columns = ("document_id", "created_at", "updated_at", "decided_at", *self._REVIEW_COLUMNS)
            row_values = (document_id, timestamp, timestamp, timestamp if values["status"] != "open" else None,
                          *(values[key] for key in self._REVIEW_COLUMNS))
            cursor = conn.execute(f"INSERT INTO review_requests ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})", row_values)
            return self._review(conn, cursor.lastrowid), True  # type: ignore[return-value]

    def reviews(self, document_id: str | None = None, status: str | None = None, limit: int = 500, before: int | None = None) -> list[dict[str, Any]]:
        where, params = [], []
        if before is not None:
            where.append("r.id<?")
            params.append(before)
        if document_id:
            where.append("r.document_id=?")
            params.append(document_id)
        if status:
            where.append("r.status=?")
            params.append(status)
        query = self._REVIEW_SELECT + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY r.id DESC LIMIT ?"
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(query, (*params, limit))]

    def review_counts(self, document_id: str | None = None) -> dict[str, int]:
        query = "SELECT status, COUNT(*) FROM review_requests" + (" WHERE document_id=?" if document_id else "") + " GROUP BY status"
        with self.connect() as conn:
            return {row[0]: row[1] for row in conn.execute(query, (document_id,) if document_id else ())}

    def review_counts_by_document(self) -> dict[str, dict[str, int]]:
        with self.connect() as conn:
            result: dict[str, dict[str, int]] = {}
            for document_id, status, count in conn.execute("SELECT document_id, status, COUNT(*) FROM review_requests GROUP BY document_id, status"):
                result.setdefault(document_id, {})[status] = count
            return result

    def update_review(self, review_id: int, status: str | None = None, comment: str | None = None) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            timestamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            current = conn.execute("SELECT status FROM review_requests WHERE id=?", (review_id,)).fetchone()
            if not current:
                return None
            sets, params = ["updated_at=?"], [timestamp]
            if status is not None:
                sets += ["status=?", "decided_at=?"]
                params += [status, timestamp if status != "open" else None]
            if comment is not None:
                sets.append("comment=?")
                params.append(comment)
            conn.execute(f"UPDATE review_requests SET {', '.join(sets)} WHERE id=?", (*params, review_id))
            return self._review(conn, review_id)

    def run_reviews(self, document_id: str, run_id: str) -> list[dict[str, Any]]:
        """그 실행의 검수 요청 전부(청크에 판정을 잇는 데 쓴다). 최신 V번호 먼저."""
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT id, finding_id, spot, status, comment, origin, kind, severity, page, sheet, cell, line, line_end, ref, note, "
                "source_hit, result_hit, decided_at FROM review_requests WHERE document_id=? AND run_id=? ORDER BY id DESC",
                (document_id, run_id))]

    def review_verdicts(self, document_id: str, run_id: str) -> tuple[dict[str, str], dict[str, int]]:
        """(finding ID → 사람 판정, 이 실행의 검수 요청 상태별 수)."""
        with self.connect() as conn:
            rows = conn.execute("SELECT finding_id, status FROM review_requests WHERE document_id=? AND run_id=?", (document_id, run_id)).fetchall()
        verdicts = {row[0]: row[1] for row in rows if row[0]}
        counts: dict[str, int] = {}
        for _, status in rows:
            counts[status] = counts.get(status, 0) + 1
        return verdicts, counts

    # ------------------------------------------------------------ 자동 대조 원장
    def qc_run(self, document_id: str, run_id: str, rule_version: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM qc_runs WHERE document_id=? AND run_id=? AND rule_version=?",
                               (document_id, run_id, rule_version)).fetchone()
            return dict(row) if row else None

    def mark_qc(self, document_id: str, run_id: str, rule_version: str, state: str, message: str) -> None:
        timestamp = now()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO qc_runs (document_id, run_id, rule_version, state, created_at, updated_at, result) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(document_id, run_id, rule_version) DO UPDATE SET state=excluded.state, updated_at=excluded.updated_at, result=excluded.result",
                (document_id, run_id, rule_version, state, timestamp, timestamp, json.dumps({"error": message}, ensure_ascii=False)))

    def save_qc(self, document_id: str, run_id: str, rule_version: str, header: dict, spots: list[dict],
                machine_state: str, duration_ms: int, settled: str | None = None) -> None:
        """원장을 한 트랜잭션으로 바꿔 쓴다(같은 키의 이전 의심점은 지운다)."""
        timestamp = now()
        counts = sum(1 for spot in spots if spot["severity"] == "high")
        blocking = sum(1 for item in header.get("reasons", []) if item.get("blocking"))
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM qc_findings WHERE document_id=? AND run_id=? AND rule_version=?", (document_id, run_id, rule_version))
            conn.executemany(
                "INSERT INTO qc_findings (document_id, run_id, rule_version, seq, finding_id, rank, severity, kind, unit, page, sheet, line, line_end, data) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ((document_id, run_id, rule_version, int(spot["key"][1:]), spot["id"], spot["rank"], spot["severity"], spot["kind"],
                  spot.get("unit"), spot.get("page"), spot.get("sheet"), spot.get("line"), spot.get("line_end"),
                  json.dumps(spot, ensure_ascii=False)) for spot in spots))
            conn.execute(
                "INSERT INTO qc_runs (document_id, run_id, rule_version, state, machine_state, settled, spots_total, high, blocking, created_at, updated_at, "
                "completed_at, duration_ms, result) "
                "VALUES (?, ?, ?, 'done', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(document_id, run_id, rule_version) DO UPDATE SET state='done', machine_state=excluded.machine_state, settled=excluded.settled, "
                "spots_total=excluded.spots_total, high=excluded.high, blocking=excluded.blocking, updated_at=excluded.updated_at, "
                "completed_at=excluded.completed_at, duration_ms=excluded.duration_ms, result=excluded.result",
                (document_id, run_id, rule_version, machine_state, settled, header.get("spots_total", len(spots)), counts, blocking, timestamp, timestamp,
                 timestamp, duration_ms, json.dumps(header, ensure_ascii=False)))

    def qc_findings(self, document_id: str, run_id: str, rule_version: str, *, severity: list[str] | None = None,
                    unit: str | None = None, kind: list[str] | None = None, order: str = "priority",
                    offset: int = 0, limit: int = 400, exclude_statuses: tuple[str, ...] | None = None) -> tuple[list[dict], int]:
        """원장의 의심점 한 쪽(우선순위 또는 문서 순서)과 조건에 맞는 전체 수.
        exclude_statuses: 그 판정이 있는 의심점을 뺀다(같은 실행의 검수 요청을 하위 질의로 보므로 수가 많아도 된다)."""
        where = ["document_id=?", "run_id=?", "rule_version=?"]
        params: list[Any] = [document_id, run_id, rule_version]
        if severity:
            where.append(f"severity IN ({', '.join('?' * len(severity))})")
            params += severity
        if kind:
            where.append(f"kind IN ({', '.join('?' * len(kind))})")
            params += kind
        if unit:
            where.append("unit=?")
            params.append(unit)
        if exclude_statuses:
            where.append("finding_id NOT IN (SELECT r.finding_id FROM review_requests r WHERE r.document_id=qc_findings.document_id "
                         f"AND r.run_id=qc_findings.run_id AND r.finding_id IS NOT NULL AND r.status IN ({', '.join('?' * len(exclude_statuses))}))")
            params += list(exclude_statuses)
        clause = " AND ".join(where)
        sort = "rank" if order == "priority" else "seq"
        with self.connect() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM qc_findings WHERE {clause}", params).fetchone()[0]
            rows = conn.execute(f"SELECT data FROM qc_findings WHERE {clause} ORDER BY {sort} LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
        return [json.loads(row[0]) for row in rows], total

    def qc_finding(self, document_id: str, run_id: str, rule_version: str, ref: str) -> dict | None:
        """S번호(S441) 또는 finding ID(F…)로 의심점 하나."""
        with self.connect() as conn:
            if ref.startswith("S"):
                row = conn.execute("SELECT data FROM qc_findings WHERE document_id=? AND run_id=? AND rule_version=? AND seq=?",
                                   (document_id, run_id, rule_version, int(ref[1:]))).fetchone()
            else:
                row = conn.execute("SELECT data FROM qc_findings WHERE document_id=? AND run_id=? AND rule_version=? AND finding_id=?",
                                   (document_id, run_id, rule_version, ref)).fetchone()
            return json.loads(row[0]) if row else None

    def save_spot_reading(self, document_id: str, run_id: str, finding_id: str, data: dict) -> dict:
        created = now()
        with self.connect() as conn:
            conn.execute("INSERT INTO spot_readings (document_id, run_id, finding_id, created_at, data) VALUES (?, ?, ?, ?, ?)",
                         (document_id, run_id, finding_id, created, json.dumps(data, ensure_ascii=False)))
        return {**data, "created_at": created}

    def spot_readings(self, document_id: str, run_id: str) -> dict[str, dict]:
        """의심점마다 마지막으로 다시 읽은 기록."""
        with self.connect() as conn:
            rows = conn.execute("SELECT finding_id, created_at, data FROM spot_readings WHERE document_id=? AND run_id=? ORDER BY id", (document_id, run_id)).fetchall()
        return {finding_id: {**json.loads(data), "created_at": created} for finding_id, created, data in rows}

    def qc_needed(self, rule_version: str) -> list[tuple[str, str, bool]]:
        """현재 규칙의 원장이 없는 '최신 성공 실행'(문서 번호 큰 것부터): [(문서 ID, 실행 ID, 다른 규칙의 원장이 있는지)].
        다른 규칙의 원장이 있으면 규칙이 바뀐 것(다시 대조), 없으면 아직 대조하지 않은 것(미평가)."""
        with self.connect() as conn:
            rows = conn.execute(f"""
                SELECT l.id, l.run,
                    EXISTS (SELECT 1 FROM qc_runs o WHERE o.document_id=l.id AND o.run_id=l.run
                            AND o.rule_version != ? AND o.state='done') AS stale
                FROM (SELECT d.id, d.seq, {LATEST_RUN} AS run FROM documents d) l
                WHERE l.run IS NOT NULL
                    AND NOT EXISTS (SELECT 1 FROM qc_runs q WHERE q.document_id=l.id AND q.run_id=l.run
                                    AND q.rule_version=? AND q.state IN ('done', 'unavailable'))
                ORDER BY l.seq DESC
            """, (rule_version, rule_version)).fetchall()
        return [(row[0], row[1], bool(row[2])) for row in rows]

    # ------------------------------------------------------------ 청크(app/chunk_index.py)
    def chunks_needed(self, strategy_key: str) -> list[tuple[str, str]]:
        """지금 전략의 청크 묶음(성공·실패 모두)이 없는 '최신 성공 실행'(문서 번호 큰 것부터)."""
        with self.connect() as conn:
            rows = conn.execute(f"""
                SELECT l.id, l.run FROM (SELECT d.id, d.seq, {LATEST_RUN} AS run FROM documents d) l
                WHERE l.run IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM chunk_sets c WHERE c.document_id=l.id AND c.run_id=l.run AND (c.strategy_key=? OR c.strategy_key LIKE 'doc:%'))
                ORDER BY l.seq DESC
            """, (strategy_key,)).fetchall()
        return [(row[0], row[1]) for row in rows]

    @staticmethod
    def check_revision(conn, document_id: str, run_id: str, revision: str) -> None:
        row = conn.execute(f"""SELECT 1 FROM documents d JOIN chunk_sets c ON c.document_id=d.id
            WHERE d.id=? AND d.status='completed' AND {LATEST_RUN}=? AND c.run_id=?
            AND COALESCE(c.revision, c.strategy_key)=?""", (document_id, run_id, run_id, revision)).fetchone()
        if not row:
            raise ChunkChanged

    def vector_inventory(self):
        with self.connect() as conn:
            rows = conn.execute(f"""SELECT d.id, d.name, d.format, d.seq, d.status, c.state, c.chunk_count, c.embedding
                FROM documents d LEFT JOIN chunk_sets c ON c.document_id=d.id AND c.run_id={LATEST_RUN}
                WHERE {LATEST_RUN} IS NOT NULL ORDER BY d.seq DESC""")
            yield from map(dict, rows)

    def vector_documents(self) -> list[dict]:
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(f"""
                SELECT d.id, d.name, c.run_id, COALESCE(c.revision,c.strategy_key) revision,
                       c.strategy_key, c.chunk_count, c.embedding
                FROM chunk_sets c JOIN documents d ON c.document_id=d.id
                WHERE c.embedding IS NOT NULL AND c.state='ready' AND d.status='completed'
                    AND c.run_id={LATEST_RUN} ORDER BY c.created_at DESC, d.id""")]

    def link_vectors(self, document_id: str, run_id: str, revision: str, info: dict) -> None:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self.check_revision(conn, document_id, run_id, revision)
            conn.execute("UPDATE chunk_sets SET embedding=? WHERE document_id=?", (json.dumps(info), document_id))

    def save_chunks(self, document_id: str, run_id: str, strategy_key: str, strategy: dict, *, chunks: list[dict],
                    error: str | None = None, text_sha256: str | None = None, terms: list[str] | None = None,
                    expected: str | None = None) -> None:
        """한 문서의 청크 묶음을 바꾼다: 같은 문서의 다른 실행·전략 묶음과 그 검색 색인은 지운다. error가 있으면 실패 묶음(청크 없음).
        terms: 청크마다 검색 색인에 넣을 조각(app/search.index_text)."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if expected is not None:
                self.check_revision(conn, document_id, run_id, expected)
            if self.fts:
                conn.execute("DELETE FROM chunk_fts WHERE rowid IN (SELECT rowid FROM chunks WHERE document_id=?)", (document_id,))
            conn.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
            conn.execute("DELETE FROM chunk_sets WHERE document_id=?", (document_id,))
            conn.execute("INSERT INTO chunk_sets (document_id, run_id, strategy_key, strategy, state, error, chunk_count, text_sha256, created_at, revision) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (document_id, run_id, strategy_key, json.dumps(strategy, ensure_ascii=False), "failed" if error else "ready",
                          error, 0 if error else len(chunks), text_sha256, now(), uuid4().hex))
            if not error:
                for index, chunk in enumerate(chunks):
                    rowid = conn.execute("INSERT INTO chunks (document_id, run_id, strategy_key, idx, data) VALUES (?, ?, ?, ?, ?)",
                                         (document_id, run_id, strategy_key, index, json.dumps(chunk, ensure_ascii=False))).lastrowid
                    if self.fts and terms is not None:
                        conn.execute("INSERT INTO chunk_fts (rowid, terms) VALUES (?, ?)", (rowid, terms[index]))

    def chunk_set(self, document_id: str) -> dict[str, Any] | None:
        """문서에 남은 청크 묶음(최신 실행·지금 전략이 아닐 수 있다)."""
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM chunk_sets WHERE document_id=? ORDER BY created_at DESC LIMIT 1", (document_id,)).fetchone()
        return dict(row) if row else None

    def chunk_rows(self, document_id: str, run_id: str, strategy_key: str) -> list[dict]:
        with self.connect() as conn:
            return [json.loads(row[0]) for row in conn.execute(
                "SELECT data FROM chunks WHERE document_id=? AND run_id=? AND strategy_key=? ORDER BY idx",
                (document_id, run_id, strategy_key))]

    def chunk_rows_of(self, sets: Iterable[dict]) -> Iterator[tuple[dict, list[dict]]]:
        """청크 묶음(id·run_id·strategy_key)마다 저장 청크. 묶음이 많아도 연결은 하나다."""
        with self.connect() as conn:
            for item in sets:
                yield item, [json.loads(row[0]) for row in conn.execute(
                    "SELECT data FROM chunks WHERE document_id=? AND run_id=? AND strategy_key=? ORDER BY idx",
                    (item["id"], item["run_id"], item["strategy_key"]))]

    # 새로 파싱한 문서의 이전 실행 청크는 다시 나누기 전까지 검색과 평가에서 뺀다(지운 값이 검색으로 돌아오지 않게).
    _CURRENT = f"c.run_id = {LATEST_RUN}"
    _SEARCH_ROW = ("SELECT c.rowid AS rowid, c.document_id, c.run_id, c.idx, c.data, d.name, d.seq, d.format, d.status, d.source_sha256 "
                   f"FROM chunks c JOIN documents d ON d.id = c.document_id WHERE {_CURRENT}")

    @staticmethod
    def _search_row(row: sqlite3.Row) -> dict[str, Any]:
        out = dict(row)
        out["chunk"] = json.loads(out.pop("data"))
        return out

    def search_places(self, matches: list[dict]) -> list[dict]:
        with self.connect() as conn:
            rows = []
            for hit in matches:
                row = conn.execute(self._SEARCH_ROW + " AND c.document_id=? AND c.idx=?",
                                   (hit["doc_id"], hit["index"])).fetchone()
                if not row:
                    raise ChunkChanged
                item = self._search_row(row)
                if item["chunk"]["text"] != hit["text"]:
                    raise ChunkChanged
                rows.append(item)
            return rows

    def search_chunks(self, match: str, limit: int, doc_ids=None) -> list[tuple[dict[str, Any], float]]:
        """FTS5 후보(bm25 낮을수록 좋음)와 청크·문서 행."""
        from app.search import candidates
        with self.connect() as conn:
            scope = "AND c.document_id IN (SELECT value FROM json_each(?))" if doc_ids is not None else ""
            params = (match, json.dumps(doc_ids)) if scope else (match,)
            hits = conn.execute(f"""SELECT c.rowid AS rowid,c.document_id,c.run_id,c.idx,c.data,d.name,d.seq,d.format,
                                    d.status,d.source_sha256,bm25(chunk_fts) AS score
                                    FROM chunk_fts JOIN chunks c ON c.rowid=chunk_fts.rowid JOIN documents d ON d.id=c.document_id
                                    WHERE chunk_fts MATCH ? AND {self._CURRENT} {scope} ORDER BY rank""", params)
            return candidates(((self._search_row(row), row["score"]) for row in hits), limit)

    def all_chunks(self, doc_ids=None) -> list[dict[str, Any]]:
        """FTS5가 없을 때 훑을 모든 저장 청크."""
        with self.connect() as conn:
            scope = " AND c.document_id IN (SELECT value FROM json_each(?))" if doc_ids is not None else ""
            return [self._search_row(row) for row in conn.execute(self._SEARCH_ROW + scope, (json.dumps(doc_ids),) if scope else ())]

    def chunk_texts(self, document_id: str) -> list[str]:
        with self.connect() as conn:
            return [json.loads(row[0])["text"] for row in conn.execute(
                f"SELECT c.data FROM chunks c JOIN documents d ON d.id=c.document_id WHERE c.document_id=? AND {self._CURRENT} ORDER BY c.idx", (document_id,))]

    def search_stats(self) -> dict[str, int]:
        with self.connect() as conn:
            row = conn.execute(f"""SELECT coalesce(sum(c.state='ready'),0), coalesce(sum(c.state='failed'),0),
                                          coalesce(sum(CASE WHEN c.state='ready' THEN c.chunk_count END),0)
                                   FROM chunk_sets c JOIN documents d ON d.id=c.document_id WHERE {self._CURRENT}""").fetchone()
        return {"documents": row[0], "failed": row[1], "chunks": row[2]}

    def set_source_sha256(self, document_id: str, digest: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE documents SET source_sha256=? WHERE id=?", (digest, document_id))

    def without_source_sha256(self) -> list[dict[str, Any]]:
        """원본 해시를 아직 기록하지 않은 문서(해시를 바로 기록하기 전에 올린 문서)."""
        with self.connect() as conn:
            return [dict(row) for row in conn.execute("SELECT id, source_file, size_bytes FROM documents WHERE source_sha256 IS NULL ORDER BY rowid")]

    def chunk_overview_for(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        """문서함 한 쪽의 청크 상태: {문서 ID: {latest(최신 성공 실행), run_id, strategy_key, state, chunk_count, error}}."""
        wanted = list(dict.fromkeys(ids))
        out: dict[str, dict[str, Any]] = {}
        with self.connect() as conn:
            for start in range(0, len(wanted), self._IDS_PER_QUERY):
                part = wanted[start:start + self._IDS_PER_QUERY]
                marks = ",".join("?" * len(part))
                for row in conn.execute(f"""
                    SELECT d.id, {LATEST_RUN} AS latest, c.run_id, c.strategy_key, c.state, c.chunk_count, c.error
                    FROM documents d LEFT JOIN chunk_sets c ON c.document_id = d.id
                    WHERE d.id IN ({marks})""", part):
                    out[row["id"]] = dict(row)
        return out

    def qc_history(self, document_id: str, run_id: str, rule_version: str) -> list[dict[str, Any]]:
        """같은 실행의 다른 규칙 원장(지우지 않고 남겨 둔 것). 최근 것부터."""
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT rule_version, state, spots_total, high, completed_at FROM qc_runs "
                "WHERE document_id=? AND run_id=? AND rule_version != ? AND state='done' ORDER BY completed_at DESC",
                (document_id, run_id, rule_version))]

    def qc_all(self, document_id: str, run_id: str, rule_version: str) -> list[dict]:
        """판정 상태 계산용 요약(finding ID·심각도). 원문 조각은 읽지 않는다."""
        with self.connect() as conn:
            return [{"id": row[0], "severity": row[1]} for row in conn.execute(
                "SELECT finding_id, severity FROM qc_findings WHERE document_id=? AND run_id=? AND rule_version=?",
                (document_id, run_id, rule_version))]

    _IDS_PER_QUERY = 500   # SQLite 3.32 전의 바인딩 변수 상한(999) 아래

    def qc_patterns(self, rule_version: str, *, seed: int) -> dict:
        from app.qc_sample import patterns

        with self.connect() as conn:
            rows = conn.execute(f"""
                SELECT d.id, d.seq, d.format, q.run_id, q.spots_total, f.finding_id, f.kind, f.severity,
                       (SELECT r.status FROM review_requests r WHERE r.document_id=d.id AND r.run_id=q.run_id
                        AND r.finding_id=f.finding_id ORDER BY r.id DESC LIMIT 1) AS verdict
                FROM documents d JOIN qc_runs q ON q.document_id=d.id AND q.run_id={LATEST_RUN} AND q.rule_version=?
                LEFT JOIN qc_findings f ON f.document_id=d.id AND f.run_id=q.run_id AND f.rule_version=q.rule_version
                WHERE d.status='completed' AND d.result_file IS NOT NULL AND q.state='done'
                ORDER BY d.seq, f.rank""", (rule_version,))
            return patterns(rows, seed)

    def qc_sample(self, rule_version: str, *, mode: str, limit: int, seed: int) -> dict:
        from app.qc_sample import draw

        with self.connect() as conn:
            rows = conn.execute(f"""
                SELECT d.id, d.seq, d.name, d.format, q.run_id, q.spots_total, q.machine_state,
                       f.finding_id, f.kind, f.severity,
                       EXISTS(SELECT 1 FROM review_requests v WHERE v.document_id=d.id AND v.run_id=q.run_id) AS reviewed
                FROM documents d JOIN qc_runs q ON q.document_id=d.id AND q.run_id={LATEST_RUN} AND q.rule_version=?
                LEFT JOIN qc_findings f ON f.rowid=(
                    SELECT t.rowid FROM qc_findings t
                    WHERE t.document_id=d.id AND t.run_id=q.run_id AND t.rule_version=q.rule_version
                      AND NOT EXISTS(SELECT 1 FROM review_requests r
                                     WHERE r.document_id=d.id AND r.run_id=q.run_id
                                       AND r.finding_id=t.finding_id AND r.status!='open')
                    ORDER BY t.rank LIMIT 1)
                WHERE d.status='completed' AND d.result_file IS NOT NULL AND q.state='done'
                ORDER BY d.seq, d.id""", (rule_version,))
            unread = self._unread_files(conn, None)
            rows = [{**dict(row), "machine_state": "undetermined"} if row["id"] in unread and row["machine_state"] in ("no_findings", "pass_candidate") else row
                    for row in rows]
            return draw(rows, limit=limit, mode=mode, seed=seed)

    def qc_overview_all(self, rule_version: str) -> list[dict[str, Any]]:
        """모든 문서의 원장 상태와 검수 요청 수: 처리 깔때기용 전체 조회."""
        with self.connect() as conn:
            return self._qc_overview(conn, rule_version, None)

    def qc_overview_for(self, rule_version: str, ids: Iterable[str]) -> list[dict[str, Any]]:
        """주어진 문서만(문서함 한 쪽·ID 조회). 빈 목록은 0건이고, 두 집계 모두 이 문서들의 행만 읽는다."""
        wanted = list(dict.fromkeys(ids))
        rows: list[dict[str, Any]] = []
        with self.connect() as conn:
            for start in range(0, len(wanted), self._IDS_PER_QUERY):
                rows += self._qc_overview(conn, rule_version, wanted[start:start + self._IDS_PER_QUERY])
        return rows

    def _qc_overview(self, conn: sqlite3.Connection, rule_version: str, ids: list[str] | None) -> list[dict[str, Any]]:
        """문서마다 최신 성공 실행의 원장 상태(없으면 None)와 그 실행의 검수 요청 상태별 수. ids=None이면 전체 문서."""
        marks = ", ".join("?" * len(ids)) if ids is not None else ""
        doc_scope = f" WHERE d.id IN ({marks})" if ids is not None else ""
        review_scope = f" AND r.document_id IN ({marks})" if ids is not None else ""
        docs = conn.execute(f"""
            SELECT l.id, l.format, l.status, l.error_code, l.result_file, l.level,
                q.state AS qc_state, q.machine_state, q.settled, q.spots_total, q.blocking,
                EXISTS (SELECT 1 FROM qc_runs o WHERE o.document_id=l.id AND o.run_id=l.latest
                        AND o.rule_version != ? AND o.state='done') AS stale
            FROM (SELECT d.id, d.format, d.status, d.error_code, d.result_file, d.level, {LATEST_RUN} AS latest FROM documents d{doc_scope}) l
            LEFT JOIN qc_runs q ON q.document_id=l.id AND q.run_id=l.latest AND q.rule_version=?
        """, (rule_version, *(ids or ()), rule_version)).fetchall()
        reviews: dict[str, dict[str, int]] = {}
        resolved: dict[str, int] = {}
        # 해결로 세는 것: 지금 원장에 있는 의심점(finding ID)을 가리키는 '맞음'·'틀림'. 판정 상태(gate)와 같은 기준이다.
        # 검수 요청을 만든 때의 규칙 키로 거르면, 코드가 바뀌어 규칙 키가 달라진 뒤 같은 의심점의 판정이 해결로 안 세어진다.
        for document_id, status, linked, count in conn.execute(f"""
            SELECT r.document_id, r.status,
                r.finding_id IS NOT NULL AND EXISTS (SELECT 1 FROM qc_findings f WHERE f.document_id=r.document_id
                    AND f.run_id=r.run_id AND f.rule_version=? AND f.finding_id=r.finding_id),
                COUNT(*)
            FROM review_requests r JOIN documents d ON d.id=r.document_id
            WHERE r.run_id = {LATEST_RUN}{review_scope} GROUP BY 1, 2, 3""", (rule_version, *(ids or ()))):
            reviews.setdefault(document_id, {})[status] = reviews.get(document_id, {}).get(status, 0) + count
            if linked and status in ("correct", "wrong"):
                resolved[document_id] = resolved.get(document_id, 0) + count
        unread = self._unread_files(conn, ids)
        return [{**dict(row), "reviews": reviews.get(row["id"], {}), "resolved": resolved.get(row["id"], 0),
                 "unread_files": unread.get(row["id"], 0)} for row in docs]


def _encode_cursor(values: list) -> str:
    return base64.urlsafe_b64encode(json.dumps(values, ensure_ascii=False).encode("utf-8")).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str, size: int) -> list | None:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        values = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except (ValueError, UnicodeError):
        return None
    if not isinstance(values, list) or len(values) != size or not all(isinstance(v, (str, int)) for v in values):
        return None
    return values
