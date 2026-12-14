"""서버 PC의 가져올 폴더에서 표 파일을 고른다. 브라우저의 파일 전송을 보안 프로그램이 막는 PC용이다.

폴더 밖, 숨김·Excel 잠금 파일(~$), 표 파일이 아닌 것은 목록에 넣지도 읽지도 않는다.
"""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path

ENV = "DOCOPS_STANDARDS_FOLDERS"
SUFFIXES = (".xlsx", ".xlsm", ".csv", ".tsv", ".txt")
MAX_FILES = 500
# 공유 폴더 전체를 훑지 않게 하위 폴더는 두 단계까지만 본다.
MAX_DEPTH = 2


class FolderError(ValueError):
    """폴더 밖이거나 없는 파일."""


def default_folder(runtime_dir: Path) -> Path:
    return runtime_dir / "standards" / "inbox"


def configured(runtime_dir: Path, setting: str | None = None, *, files: Path | None = None) -> list[Path]:
    """DOCOPS_STANDARDS_FOLDERS(; 로 구분)가 있으면 그 폴더들, 없으면 표준 기준 폴더와 데이터 폴더의 standards/inbox."""
    raw = os.environ.get(ENV, "") if setting is None else setting
    paths = [Path(part.strip().strip('"')).expanduser() for part in raw.split(";") if part.strip()]
    return paths or [*([files] if files else []), default_folder(runtime_dir)]


def _visible(name: str) -> bool:
    return not name.startswith((".", "~$"))


def listing(roots: list[Path]) -> tuple[list[dict], bool]:
    files: list[dict] = []
    for index, root in enumerate(roots):
        if not root.is_dir():
            continue
        base = root.resolve()
        for folder, names, found in os.walk(base):
            depth = len(Path(folder).relative_to(base).parts)
            names[:] = sorted(name for name in names if _visible(name)) if depth < MAX_DEPTH else []
            for name in sorted(found):
                path = Path(folder) / name
                if not (_visible(name) and path.suffix.lower() in SUFFIXES):
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                files.append({"folder": index, "path": path.relative_to(base).as_posix(), "name": name, "size": stat.st_size,
                              "modified": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds")})
                if len(files) >= MAX_FILES:
                    return files, True
    return files, False


def resolve(roots: list[Path], folder: int, relative: str) -> Path:
    if not 0 <= folder < len(roots):
        raise FolderError("가져올 폴더 번호가 없습니다.")
    base = roots[folder].resolve()
    target = (base / relative).resolve()
    if target != base and base not in target.parents:
        raise FolderError("가져올 폴더 밖의 파일은 읽지 않습니다.")
    parts = target.relative_to(base).parts
    if not parts or not all(_visible(part) for part in parts) or target.suffix.lower() not in SUFFIXES or not target.is_file():
        raise FolderError("가져올 폴더에 그 표 파일이 없습니다. 목록을 새로 읽어 주세요.")
    return target
