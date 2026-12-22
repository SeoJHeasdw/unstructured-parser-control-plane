"""원천 장부를 문서별 한 행의 JSON Lines로 변환한다."""
from collections.abc import Iterable, Iterator
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
from sqlite3 import Row

from app.repository import RESULT_NAME, result_name
from app.source_ledger import source_format

SCHEMA_VERSION = "docops.document_set.v1"


def _content(results: Path, row: Row) -> tuple[str | None, str | None]:
    key = result_name(row["document_id"], row["parse_run_id"])
    if not RESULT_NAME.fullmatch(key) or row["result_key"] not in (None, key) or row["result_file"] != key:
        return None, None
    try:
        content = (results / key).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None, None
    return content, sha256(content.encode("utf-8")).hexdigest()


def records(source: dict, rows: list[Row], results: Path) -> Iterator[dict]:
    first: dict[str, str] = {}
    for row in rows:
        if row["state"] == "present" and row["last_scan_id"] == source["last_scan_id"] and row["sha256"]:
            digest = row["sha256"]
            if digest not in first or row["key"] < first[digest]:
                first[digest] = row["key"]

    cached_run = None
    cached = (None, None)
    for row in rows:
        path, digest = row["key"], row["sha256"]
        fmt = source_format(path)
        confirmed = row["state"] == "present" and row["last_scan_id"] == source["last_scan_id"]
        linked = bool(digest and row["doc_sha"] == digest and row["doc_format"] == fmt and row["doc_size"] == row["size"])
        duplicate = first.get(digest) if confirmed else None
        run = row["parse_run_id"] if linked else None
        status = row["parse_status"] if linked else None
        content = content_hash = None
        if row["state"] == "deleted":
            reason = "deleted"
        elif not confirmed:
            reason = "unconfirmed"
        elif not row["document_id"]:
            reason = "left_out"
        elif not linked:
            reason = "link_mismatch"
        elif status != "completed":
            reason = "not_completed"
        elif not run or not row["parser"] or not row["parser_version"]:
            reason = "result_unavailable"
        else:
            if cached_run != (row["document_id"], run):
                cached_run = row["document_id"], run
                cached = _content(results, row)
            content, content_hash = cached
            reason = "ready" if content is not None else "result_unavailable"

        yield {
            "schema_version": SCHEMA_VERSION,
            "id": sha256(f"{source['id']}\0{path}".encode("utf-8")).hexdigest(),
            "source_id": source["id"], "source_name": source["name"], "scan_id": source["last_scan_id"],
            "file_path": path, "file_name": PurePosixPath(path).name, "format": fmt,
            "size_bytes": row["size"], "last_modified": row["mtime"], "source_sha256": digest,
            "state": row["state"], "last_seen_scan_id": row["last_scan_id"], "moved_to": row["moved_to"],
            "duplicate_of": duplicate if duplicate != path else None,
            "parse_status": status, "error_code": row["error_code"] if linked else None,
            "parse_run_id": run, "is_stale": bool(run and status != "completed"),
            "parser": row["parser"] if run else None, "parser_version": row["parser_version"] if run else None,
            "warnings_json": row["warnings"] if run else None, "warning_codes_json": row["warning_codes"] if run else None,
            "content_status": reason, "content": content, "content_sha256": content_hash,
        }


def json_lines(items: Iterable[dict]) -> Iterator[bytes]:
    buffer = bytearray()
    for row in items:
        line = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        if len(line) >= 256 * 1024:
            if buffer:
                yield bytes(buffer)
                buffer.clear()
            yield line
        else:
            buffer.extend(line)
            if len(buffer) >= 256 * 1024:
                yield bytes(buffer)
                buffer.clear()
    if buffer:
        yield bytes(buffer)
