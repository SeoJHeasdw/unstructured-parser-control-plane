"""메일의 첨부와 ZIP 속 파일을 꺼낸다. 꺼낸 파일은 서비스가 별도 문서로 등록해 파싱하고, 결과에 이어 붙이지 않는다.

끊는 자리: ZIP은 한 겹만 푼다(ZIP 속 ZIP, ZIP에서 나온 메일의 ZIP은 열지 않는다). 파일 수나 푼 크기가 한도를 넘는 ZIP은 일부만 풀지 않고
통째로 남긴다. 올린 파일에서 MAX_LEVEL단계 안쪽까지만 꺼낸다. 꺼내지 않은 파일은 이유(NOTES)와 함께 남아 판정을 막는다.
"""
from __future__ import annotations

from dataclasses import dataclass
import mimetypes
from pathlib import Path
import zipfile

from app.adapters.registry import PARSER_BY_EXTENSION
from app.format_readers.zip_list import entries
from app.formats import extension_of

CONTAINERS = frozenset({"EML", "MSG", "ZIP"})
MAX_LEVEL = 3

NOTES = {
    "setting": "파싱 설정이 ‘목록만’이라 읽지 않음",
    "unsupported": "처리 경로가 없는 형식",
    "encrypted": "암호가 걸린 압축",
    "nested-zip": "ZIP 안의 ZIP은 열지 않음",
    "too-many": "파일이 너무 많은 ZIP이라 풀지 않음",
    "too-big": "풀면 너무 큰 ZIP이라 풀지 않음",
    "too-deep": "여러 겹 안쪽이라 꺼내지 않음",
    "linked": "메일에 파일이 들어 있지 않음(링크·개체 첨부)",
    "broken": "꺼내지 못함(손상)",
    "failed": "꺼내는 중 오류",
    "no-space": "데이터 폴더의 공간이 모자라 꺼내지 못함",
    "older": "첨부를 읽기 전 판의 결과. 다시 파싱하면 읽음",
    "empty": "0바이트 파일",
}
ERRORS = {"encrypted": "암호가 걸린 문서", "drm_protected": "문서 보안이 걸린 파일", "drm_suspected": "문서 보안이 걸린 것으로 보임",
          "format_mismatch": "이름과 내용의 형식이 다름", "format_unrecognized": "형식을 알 수 없음(손상 가능)", "no_text": "글자를 찾지 못함",
          "parser_unavailable": "읽을 파서나 OCR 모델이 연결되지 않음"}
NOTHING_TO_READ = frozenset({"empty"})      # 읽을 것이 없어 판정을 막지 않는다


@dataclass(frozen=True)
class Limits:
    read: bool = True               # 파싱 설정 attached_files
    archives: bool = True           # ZIP을 열어도 되는 자리인지(ZIP에서 나온 문서면 False)
    deep: bool = False              # MAX_LEVEL을 넘는 자리인지
    zip_files: int = 200
    zip_bytes: int = 300 * 1024 * 1024


@dataclass
class Item:
    address: str                    # 메일의 MIME·MSG 위치 또는 ZIP 안 경로
    name: str
    size: int
    note: str | None = None         # 꺼내지 않은 이유(NOTES)
    file: str | None = None         # 꺼낸 폴더 안의 이름


def listed(evidence: dict | None) -> int:
    """그 실행의 결과에 목록만 있는 파일 수."""
    found = evidence or {}
    if found.get("kind") == "zip":
        return int(found.get("files") or 0)
    count = int(found.get("attachments") or 0)
    return max(0, count - int(found.get("nested") or 0)) if found.get("kind") == "msg" else count


def why(row: dict) -> str:
    """읽지 않은 이유. row: note, 등록한 문서의 status·error_code."""
    if row.get("note"):
        return NOTES.get(row["note"], row["note"])
    return {"uploaded": "아직 파싱하지 않음", "processing": "파싱하는 중", "unsupported": "처리 경로가 없는 형식"}.get(
        row["status"], ERRORS.get(row.get("error_code") or "", "파싱 실패"))


def _named(name: str, mime: str) -> str:
    """확장자가 없는 첨부 이름에 MIME 형식의 확장자를 붙인다."""
    if extension_of(name):
        return name
    return name + (mimetypes.guess_extension(mime) or "")


def _refusal(name: str, size: int, limits: Limits) -> str | None:
    fmt = extension_of(name)
    if not size:
        return "empty"
    if fmt not in PARSER_BY_EXTENSION:
        return "unsupported"
    if fmt == "ZIP" and not limits.archives:
        return "nested-zip"
    if not limits.read:
        return "setting"
    return "too-deep" if limits.deep else None


def unpack(path: Path, fmt: str, folder: Path, limits: Limits) -> list[Item]:
    """안에 든 파일을 folder에 번호 이름으로 꺼낸다. 읽지 않을 파일은 이유만 적는다."""
    return _unzip(path, folder, limits) if fmt == "ZIP" else _detach(path, fmt, folder, limits)


def _detach(path: Path, fmt: str, folder: Path, limits: Limits) -> list[Item]:
    if fmt == "EML":
        from app.adapters.eml import attached_files
    else:
        from app.adapters.msg import attached_files
    out = []
    for number, part in enumerate(attached_files(path)):
        item = Item(part.address, _named(part.name, part.mime), part.size, part.note)
        out.append(item)
        item.note = item.note or _refusal(item.name, item.size, limits)
        if item.note:
            continue
        (folder / str(number)).write_bytes(part.read())
        item.file = str(number)
    return out


def _unzip(path: Path, folder: Path, limits: Limits) -> list[Item]:
    with zipfile.ZipFile(path) as archive:
        files, _ = entries(archive)
        size = sum(entry.info.file_size for entry in files)
        note = "too-many" if len(files) > limits.zip_files else "too-big" if size > limits.zip_bytes else None
        if note:
            return [Item("", f"파일 {len(files):,}개", size, note)]
        out = []
        for number, entry in enumerate(files):
            item = Item(entry.name, entry.name.rsplit("/", 1)[-1], entry.info.file_size)
            out.append(item)
            item.note = _refusal(item.name, item.size, limits) or ("encrypted" if entry.encrypted else None)
            if item.note:
                continue
            target = folder / str(number)
            try:
                with archive.open(entry.info) as source, target.open("wb") as copy:
                    while chunk := source.read(1024 * 1024):
                        copy.write(chunk)
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, zipfile.zlib.error):
                target.unlink(missing_ok=True)
                item.note = "broken"
                continue
            item.file = str(number)
        return out
