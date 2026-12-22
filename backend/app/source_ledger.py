"""원천 장부의 판정: 원천 폴더의 파일을 모두 읽어 지난 장부와 비교해 추가·변경·이동·그대로·사라짐을 가린다.

SQLite·웹 계층 없이 돈다. 문서 키는 원천 폴더 기준 상대 경로를 정규화한 값이고, 내용은 원본 바이트의 SHA-256이다.
추가·변경·삭제는 문서 키로, 중복·이동은 해시로 가린다.
"""
from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
from stat import S_ISREG
import unicodedata

from app.folder_import import hidden
from app.formats import extension_of
from app.run_plan import file_name

VERDICTS = ("added", "modified", "moved", "unchanged", "missing", "unreadable")
PRESENT = ("added", "modified", "moved", "unchanged")
# 사라진 문서가 지난 장부의 이 비율을 넘으면 덜 받은 덤프일 수 있어 삭제 기록을 기본으로 끈다. 현장 삭제 비율을 보고 고친다.
MISSING_ALERT = 0.10
_BLOCK = 1024 * 1024


class Interrupted(Exception):
    """서버가 멈추라고 했다."""


class InvalidKey(ValueError):
    pass


def source_format(path: str) -> str:
    return extension_of(file_name(path))


def source_key(relative: str) -> str:
    """원천 폴더 기준 상대 경로 → 문서 키. 유니코드 NFC, '/' 구분, 빈·'.' 조각 제거. 대소문자는 그대로 둔다."""
    text = unicodedata.normalize("NFC", (relative or "").replace("\\", "/"))
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        raise InvalidKey(f"문서 키로 쓸 수 없는 경로: {relative!r}")
    return "/".join(parts)


@dataclass
class Found:
    """폴더에서 찾은 파일 하나. path는 디스크의 상대 경로(정규화 전), key는 문서 키."""
    key: str
    path: str
    size: int
    mtime: str
    sha256: str | None = None
    error: str | None = None


def _modified(stat: os.stat_result) -> str:
    return datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="microseconds")


def walk(folder: Path) -> Iterator[Found]:
    """폴더 아래 파일을 문서 키 순서로 낸다. 정규화 충돌은 해당 키 하나를 읽기 실패로 둔다."""
    found: dict[str, Found] = {}
    pending = [(str(folder), "")]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                if hidden(entry.name) or entry.is_symlink():
                    continue
                relative = prefix + entry.name
                if entry.is_dir(follow_symlinks=False):
                    if not (os.name == "nt" and os.path.isjunction(entry.path)):
                        pending.append((entry.path, relative + "/"))
                    continue
                key = source_key(relative)
                if key in found:
                    first = found[key]
                    names = ", ".join(sorted((first.path, relative)))
                    first.error = f"정규화하면 같은 경로가 됩니다. 이름 확인 필요 — {names}"
                    first.size, first.mtime = 0, ""
                    continue
                try:
                    stat = entry.stat(follow_symlinks=False)
                except OSError as exc:
                    found[key] = Found(key, relative, 0, "", error=f"파일 정보를 읽을 수 없음: {exc.strerror or exc}")
                else:
                    if S_ISREG(stat.st_mode):
                        found[key] = Found(key, relative, stat.st_size, _modified(stat))
    for key in sorted(found):
        yield found[key]


def digest(path: Path, progress: Callable[[int], None] | None = None, stop: Callable[[], bool] | None = None) -> str:
    """원본 바이트의 SHA-256. progress에 읽은 바이트 수를 알린다. stop이 참이면 Interrupted."""
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(_BLOCK):
            if stop and stop():
                raise Interrupted
            sha.update(block)
            if progress:
                progress(len(block))
    return sha.hexdigest()


def still_matches(path: Path, row: dict, stop: Callable[[], bool]) -> bool:
    stat = path.stat()
    if stat.st_size != row["size"]:
        return False
    return _modified(stat) == row["mtime"] or digest(path, stop=stop) == row["sha256"]


def classify(previous: dict[str, str | None], found: list[Found]) -> list[dict]:
    """previous: 지난 장부에서 있는 것으로 기록된 {문서 키: 원본 해시}. 행마다 key·path·size·mtime·sha256·verdict·prev_sha256·moved_from·duplicate_of·note.
    읽지 못한 파일은 사라짐이 아니다(unreadable). 새 키의 해시가 이번에 사라진 키의 해시와 같으면 이동이고, 사라진 키 하나는 한 번만 이동의 출발점이 된다."""
    keys = {item.key for item in found}
    vanished = sorted(key for key in previous if key not in keys)
    gone: dict[str, deque[str]] = defaultdict(deque)
    for key in vanished:
        if previous[key]:
            gone[previous[key]].append(key)
    rows: list[dict] = []
    first: dict[str, str] = {}
    moved: set[str] = set()
    for item in found:
        row = {"key": item.key, "path": item.path, "size": item.size, "mtime": item.mtime, "sha256": item.sha256,
               "prev_sha256": previous.get(item.key), "moved_from": None, "duplicate_of": None, "note": item.error}
        if item.error or not item.sha256:
            row["verdict"] = "unreadable"
        elif item.key in previous:
            row["verdict"] = "unchanged" if previous[item.key] == item.sha256 else "modified"
        elif gone.get(item.sha256):
            row["verdict"], row["moved_from"] = "moved", gone[item.sha256].popleft()
            moved.add(row["moved_from"])
            row["prev_sha256"] = item.sha256
        else:
            row["verdict"] = "added"
        if row["verdict"] in PRESENT:
            holder = first.setdefault(item.sha256, item.key)
            if holder != item.key:
                row["duplicate_of"] = holder
        rows.append(row)
    for key in vanished:
        if key not in moved:
            rows.append({"key": key, "path": None, "size": None, "mtime": None, "sha256": None, "verdict": "missing",
                         "prev_sha256": previous[key], "moved_from": None, "duplicate_of": None, "note": None})
    return rows


def counts(rows: list[dict]) -> dict[str, int]:
    out = {verdict: 0 for verdict in VERDICTS}
    for row in rows:
        out[row["verdict"]] += 1
    out["duplicates"] = sum(1 for row in rows if row["duplicate_of"])
    return out


def missing_alert(previous_present: int, missing: int) -> bool:
    """사라진 수가 평소 삭제로 보기에는 많은가(덜 받은 덤프일 수 있다)."""
    return previous_present > 0 and missing > 0 and missing / previous_present > MISSING_ALERT
