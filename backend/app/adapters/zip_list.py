"""ZIP 파서: 안에 든 파일의 목록을 결과로 낸다. 파일의 내용은 app/contained.py가 꺼내 별도 문서로 읽는다."""
from __future__ import annotations

from pathlib import Path
import platform
import zipfile

from app.adapters.base import ParsedDocument, ParserError
from app.adapters.eml import _cell, _human
from app.format_readers.zip_list import entries

PARSER = "python-zip"
VERSION = f"zip-list-{platform.python_version()}"
LIST_ROWS = 2000        # 목록에 적는 파일 수. 넘으면 나머지 수만 적는다


def parse_zip(path: Path) -> ParsedDocument:
    try:
        with zipfile.ZipFile(path) as archive:
            files, skipped = entries(archive)
    except (zipfile.BadZipFile, OSError, NotImplementedError) as exc:
        raise ParserError("ZIP 목차를 읽을 수 없습니다. 파일이 손상되었을 수 있습니다.", code="format_unrecognized") from exc
    size = sum(entry.info.file_size for entry in files)
    lines = ["# 압축 파일 목록", "", f"파일 {len(files):,}개, 풀면 {_human(size)}", ""]
    if files:
        lines += ["| 이름 | 크기 |", "|---|---|"]
        lines += [f"| {_cell(' '.join(entry.name.split()))} | {_human(entry.info.file_size)} |" for entry in files[:LIST_ROWS]]
    if len(files) > LIST_ROWS:
        lines += ["", f"_(이 밖에 {len(files) - LIST_ROWS:,}개는 목록에서 줄임)_"]
    evidence = {"kind": "zip", "files": len(files), "bytes": size, "skipped": skipped}
    return ParsedDocument("\n".join(lines), PARSER, VERSION, evidence=evidence)
