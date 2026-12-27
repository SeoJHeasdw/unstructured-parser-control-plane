"""일반 ZIP의 목차. 파서·원본 글자·구조 분석·꺼내기가 같은 이름과 차례를 쓴다."""
from __future__ import annotations

from dataclasses import dataclass
import zipfile

from app.formats import hidden

ENCRYPTED = 0x1
UTF8_NAME = 0x800


@dataclass(frozen=True)
class Entry:
    info: zipfile.ZipInfo
    name: str                       # ZIP 안 경로(구분자는 /)

    @property
    def encrypted(self) -> bool:
        return bool(self.info.flag_bits & ENCRYPTED)


def entry_name(info: zipfile.ZipInfo) -> str:
    """UTF-8 표시가 없는 이름: macOS는 표시 없이 UTF-8로, 한국어 Windows는 CP949로 저장한다."""
    if info.flag_bits & UTF8_NAME:
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for encoding in ("utf-8", "cp949"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return info.filename


def entries(archive: zipfile.ZipFile) -> tuple[list[Entry], int]:
    """(파일 목록, 뺀 숨김·시스템 파일 수). 폴더는 세지 않는다."""
    kept, skipped = [], 0
    for info in archive.infolist():
        if info.is_dir():
            continue
        name = entry_name(info).replace("\\", "/")
        if any(hidden(part) for part in name.split("/") if part not in ("", ".", "..")):
            skipped += 1
        else:
            kept.append(Entry(info, name))
    return kept, skipped
