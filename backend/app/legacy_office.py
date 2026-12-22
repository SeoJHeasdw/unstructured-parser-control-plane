"""구형 Office 파일(.doc·.xls·.ppt)과 RTF를 같은 뜻의 새 형식 사본으로 바꾼다. 파서·원본 대조·원본 보기가 모두 이 사본을 읽는다.

업무 시스템이 확장자만 .xls·.doc로 내려 준 HTML 표·RTF·탭 구분 글·XML 스프레드시트·새 형식 파일은 실제 내용에 맞는 경로로 읽고 경고에 남긴다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import shutil
import struct

from app.adapters.base import ParserError
from app.format_gate import LABEL, legacy_content
from app.format_readers.doc_binary import LegacyError
from app.formats import MODERN
from app.notices import notice

_READERS = frozenset({"doc", "rtf", "xls", "ppt", "xml"})
_CODES = {"encrypted": "encrypted", "parser_unavailable": "parser_unavailable"}
_NAMES = {"HTML": "HTML", "MHT": "웹 보관 파일(MHT)", "CSV": "구분자로 나눈 글", "TXT": "일반 글", "DOCX": "Word(DOCX)", "XLSX": "Excel(XLSX)", "PPTX": "PowerPoint(PPTX)"}


@dataclass
class ModernCopy:
    path: Path
    format: str
    notes: list[str] = field(default_factory=list)


def modern_copy(path: Path, fmt: str, workdir: Path) -> ModernCopy:
    """사본을 workdir에 만든다. 암호·손상·지원하지 않는 옛 판은 ParserError."""
    actual, kind = legacy_content(path, fmt)
    if actual is None:
        raise ParserError(f"확장자는 {fmt}이지만 실제 내용은 {LABEL.get(kind, kind)}입니다.", code="format_mismatch")
    target = workdir / f"modern.{actual.lower()}"
    notes: list[str] = []
    if kind in _READERS:
        try:
            data, lost = _convert(path.read_bytes(), kind)
        except LegacyError as exc:
            raise ParserError(str(exc), code=_CODES.get(exc.code, "format_unrecognized")) from exc
        except (ValueError, LookupError, ArithmeticError, struct.error) as exc:  # 형식 규격에 어긋난 값이 든 손상 파일
            raise ParserError(f"구형 Office 파일({LABEL.get(kind, kind)})의 구조가 손상되어 읽을 수 없습니다.", code="format_unrecognized") from exc
        target.write_bytes(data)
        if lost:
            notes.append(notice("legacy-loss", "구형 Office 파일에서 새 형식 사본으로 옮기지 못한 부분: " + ", ".join(lost) + ". 원본에서 확인하세요."))
    else:
        shutil.copyfile(path, target)
    if kind != fmt.lower():
        shown = "XML 스프레드시트" if kind == "xml" else LABEL[kind] if kind in _READERS else _NAMES[actual]
        notes.append(notice("legacy-content", f"확장자는 {fmt}이지만 실제 내용은 {shown}입니다. 실제 내용에 맞춰 읽었습니다."))
    return ModernCopy(target, actual, notes)


def _convert(data: bytes, kind: str) -> tuple[bytes, list[str]]:
    """(사본, 옮기지 못한 부분)."""
    if kind == "doc":
        from app.format_readers.doc_to_docx import convert
        copy, done = convert(data)
        lost = [f"그림 {done.missing_pictures}개"] if done.missing_pictures else []
        lost += [f"옛 방식 자동 번호 {done.old_numbers}곳"] if done.old_numbers else []
        return copy, lost + [f"손상된 {name} 정보" for name in done.file.skipped]
    if kind == "rtf":
        from app.format_readers.rtf_to_docx import convert
        copy, done = convert(data)
        return copy, [f"그림 {done.missing_pictures}개"] if done.missing_pictures else []
    if kind == "ppt":
        from app.format_readers.ppt_to_pptx import convert
        copy, done = convert(data)
        lost = [f"슬라이드 {done.missing_slides}장"] if done.missing_slides else []
        return copy, lost + ([f"그림·차트·개체 {done.missing_pictures}개"] if done.missing_pictures else [])
    if kind == "xml":
        from app.format_readers.xls_to_xlsx import from_xml
        return from_xml(data), []
    from app.format_readers.xls_to_xlsx import convert
    copy, sheets = convert(data)
    missing = sum(1 for sheet in sheets for item in sheet.drawn if item.kind == "picture" and item.picture is None)
    return copy, [f"그림 {missing}개"] if missing else []


def reading_format(fmt: str, evidence: dict | None) -> str:
    """그 실행이 실제로 읽은 형식(구형 파일은 사본의 형식)."""
    fmt = (fmt or "").upper()
    return (evidence or {}).get("read_as") or MODERN.get(fmt, fmt)
