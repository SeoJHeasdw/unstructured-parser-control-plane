"""넣은 표준 사전의 보관(`runtime/standards/<words|terms>.json`). 넣을 때마다 통째로 바꾼다."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import threading

from app.standards.dictionary import ISSUES, KINDS, Issue, Term, Word, from_dict, to_dict
from app.standards.naming import Lexicon

SCHEMA = 1
ISSUE_LIMIT = 500


def fingerprint(kind: str, entries: list[dict]) -> str:
    """같은 사전인지 PC끼리 맞춰 볼 짧은 지문. 줄 번호는 빼고 내용만 본다."""
    body = [{key: value for key, value in entry.items() if key != "line"} for entry in entries]
    digest = hashlib.sha256(json.dumps([kind, body], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    return digest[:12]


def summary(kind: str, items: list[Word | Term], issues: list[Issue], *, headers: list[str], columns: dict, label: str = "",
            saved_at: str | None = None) -> dict:
    entries = [to_dict(item) for item in items]
    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue.code] = counts.get(issue.code, 0) + 1
    return {
        "kind": kind, "label": label, "saved_at": saved_at, "count": len(entries), "fingerprint": fingerprint(kind, entries),
        "headers": headers, "columns": columns, "issue_counts": counts, "issue_labels": {code: ISSUES[code] for code in counts},
        "issues": [issue.__dict__ for issue in issues[:ISSUE_LIMIT]],
    }


class StandardsStore:
    def __init__(self, runtime_dir: Path):
        self.root = runtime_dir / "standards"
        self.lock = threading.Lock()
        self._cache: dict[str, tuple[tuple[int, int], dict]] = {}

    def _path(self, kind: str) -> Path:
        if kind not in KINDS:
            raise KeyError(kind)
        return self.root / f"{kind}.json"

    def read(self, kind: str) -> dict | None:
        path = self._path(kind)
        try:
            stat = path.stat()
        except OSError:
            return None
        stamp = (stat.st_mtime_ns, stat.st_size)
        cached = self._cache.get(kind)
        if cached and cached[0] == stamp:
            return cached[1]
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            return None
        self._cache[kind] = (stamp, data)
        return data

    def items(self, kind: str) -> list[Word | Term]:
        data = self.read(kind)
        return [from_dict(kind, entry) for entry in data["entries"]] if data else []

    def lexicon(self) -> Lexicon:
        return Lexicon(self.items("words"), self.items("terms"))

    def save(self, kind: str, items: list[Word | Term], issues: list[Issue], *, headers: list[str], columns: dict, label: str) -> dict:
        saved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        data = {"schema": SCHEMA, **summary(kind, items, issues, headers=headers, columns=columns, label=label, saved_at=saved_at),
                "entries": [to_dict(item) for item in items]}
        path = self._path(kind)
        with self.lock:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
            self._cache.pop(kind, None)
        return {key: value for key, value in data.items() if key not in ("entries", "schema")}

    def described(self, kind: str) -> dict | None:
        data = self.read(kind)
        return {key: value for key, value in data.items() if key not in ("entries", "schema")} if data else None
