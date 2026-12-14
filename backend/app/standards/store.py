"""넣은 표준 사전의 보관(`runtime/standards/<words|terms>.json`). 넣을 때마다 통째로 바꾼다."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import threading
import time

from app.filelock import try_lock, unlock
from app.standards.dictionary import ISSUES, KINDS, Issue, Term, Word, from_dict, to_dict
from app.standards.folder import configured, default_folder
from app.standards.naming import Lexicon

SCHEMA = 1
ISSUE_LIMIT = 500
LOCK_WAIT_SECONDS = 10
UNCHECKED = object()


class Conflict(Exception):
    """저장하려던 판(base)이 지금 판이 아니다. 다른 사람이 먼저 바꿨다."""

    def __init__(self, current: dict | None):
        super().__init__("conflict")
        self.current = current


class Busy(Exception):
    """다른 프로세스의 저장이 끝나지 않았다."""


def saved_at_text(value: str | None) -> str:
    """저장 시각(UTC ISO)을 이 PC 시각 'YYYY-MM-DD HH:MM'으로."""
    if not value:
        return ""
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return value


def fingerprint(kind: str, entries: list[dict]) -> str:
    """같은 사전인지 PC끼리 맞춰 볼 짧은 지문. 줄 번호와 빈 값은 빼고 내용만 본다(읽는 열이 늘어도 같은 사전이면 같다)."""
    body = [{key: value for key, value in entry.items() if key != "line" and value not in ("", [], None)} for entry in entries]
    digest = hashlib.sha256(json.dumps([kind, body], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    return digest[:12]


def summary(kind: str, items: list[Word | Term], issues: list[Issue], *, headers: list[str], columns: dict, label: str = "",
            saved_at: str | None = None, saved_by: str = "", saved_from: str = "") -> dict:
    entries = [to_dict(item) for item in items]
    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue.code] = counts.get(issue.code, 0) + 1
    return {
        "kind": kind, "label": label, "saved_at": saved_at, "saved_by": saved_by, "saved_from": saved_from,
        "count": len(entries), "fingerprint": fingerprint(kind, entries),
        "headers": headers, "columns": columns, "issue_counts": counts, "issue_labels": {code: ISSUES[code] for code in counts},
        "issues": [issue.__dict__ for issue in issues[:ISSUE_LIMIT]],
    }


def _replace(source: Path, target: Path) -> None:
    # Windows는 다른 프로세스가 대상 파일을 읽는 동안 바꾸기를 PermissionError로 거절한다.
    for attempt in range(20):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


class StandardsStore:
    def __init__(self, runtime_dir: Path):
        self.root = runtime_dir / "standards"
        self.folders = configured(runtime_dir)
        self.default_folder = default_folder(runtime_dir)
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

    @contextmanager
    def _exclusive(self):
        """같은 runtime을 쓰는 콘솔과 공유 서버가 함께 떠 있어도 저장은 하나씩."""
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.lock, open(self.root / "save.lock", "a+b") as handle:
            deadline = time.monotonic() + LOCK_WAIT_SECONDS
            while True:
                try:
                    try_lock(handle)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise Busy() from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                unlock(handle)

    def save(self, kind: str, items: list[Word | Term], issues: list[Issue], *, headers: list[str], columns: dict, label: str,
             saved_by: str = "", saved_from: str = "", base=UNCHECKED) -> dict:
        """base를 주면 그것이 지금 판의 지문(없으면 None)일 때만 바꾼다. 아니면 Conflict."""
        path = self._path(kind)
        with self._exclusive():
            if base is not UNCHECKED:
                current = self.described(kind)
                if (current or {}).get("fingerprint") != base:
                    raise Conflict(current)
            saved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            data = {"schema": SCHEMA, **summary(kind, items, issues, headers=headers, columns=columns, label=label, saved_at=saved_at,
                                                saved_by=saved_by, saved_from=saved_from),
                    "entries": [to_dict(item) for item in items]}
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            _replace(tmp, path)
            self._cache.pop(kind, None)
        return {key: value for key, value in data.items() if key not in ("entries", "schema")}

    def described(self, kind: str) -> dict | None:
        data = self.read(kind)
        return {key: value for key, value in data.items() if key not in ("entries", "schema")} if data else None
