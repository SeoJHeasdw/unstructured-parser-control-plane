"""파싱 설정이 '넣기'인 숨긴 내용을 Docling이 읽도록 사본에서 드러낸다(원본 파일은 그대로).

Docling은 숨긴 시트·숨긴 슬라이드·Word 숨김 글자를 읽지 않고 변경 추적은 최종본으로 읽는다. 설정이 다르면 그 표시만 지운
사본을 만들어 파서에 넘긴다. 원본 글자(source_text.py)는 원본을 따로 읽으면서 같은 설정을 따른다.
"""
from __future__ import annotations

from copy import copy
from pathlib import Path
import re
import shutil
import zipfile

from app.notices import notice

MAX_PART = 64 * 1024 * 1024

_SHEET_STATE = re.compile(r'(<(?:\w+:)?sheet\b[^>]*?)\s+state\s*=\s*"(?:hidden|veryHidden)"')
_SLIDE_SHOW = re.compile(r'(<p:sld\b[^>]*?)\s+show\s*=\s*"(?:0|false)"')
_VANISH = re.compile(r"<w:vanish\b(?:(?!/>)[^>])*/>")
_INSERTED = re.compile(r"<w:(ins|moveTo)\b(?:[^>]*[^/])?>.*?</w:\1>", re.S)
_DELETED = re.compile(r"<w:(del|moveFrom)\b(?:[^>]*[^/])?>(.*?)</w:\1>", re.S)
_DELETED_TEXT = re.compile(r"<(/?)w:del(Text|InstrText)\b")
_WORD_PART = re.compile(r"word/[^/]+\.xml")


def _original(text: str) -> tuple[str, int]:
    """변경 전 글: 삽입(이동해 온 곳 포함)은 지우고 삭제(이동해 간 옛 자리 포함)는 보통 글로 되살린다."""
    text, inserted = _INSERTED.subn("", text)
    text, deleted = _DELETED.subn(lambda m: _DELETED_TEXT.sub(lambda t: f"<{t.group(1)}w:{'t' if t.group(2) == 'Text' else 'instrText'}", m.group(2)), text)
    return text, inserted + deleted


def reveal_copy(source: Path, target: Path, extension: str, options: dict) -> list[str]:
    """바꿀 것이 있으면 target에 사본을 쓰고 결과 경고를 돌려준다. 없으면 []이고 사본을 만들지 않는다."""
    extension = extension.upper()
    sheets = extension in ("XLSX", "XLSM") and options.get("xlsx_hidden_sheets") == "include"
    slides = extension == "PPTX" and options.get("pptx_hidden_slides") == "include"
    hidden_text = extension in ("DOCX", "DOCM") and options.get("docx_hidden_text") == "include"
    original = extension in ("DOCX", "DOCM") and options.get("docx_changes") == "original"
    if not (sheets or slides or hidden_text or original):
        return []
    counts = {"sheets": 0, "slides": 0, "hidden": 0, "changes": 0}
    changed: dict[str, bytes] = {}
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            name = info.filename
            wanted = ((sheets and name == "xl/workbook.xml") or (slides and re.fullmatch(r"ppt/slides/slide\d+\.xml", name))
                      or ((hidden_text or original) and _WORD_PART.fullmatch(name)))
            if not wanted or info.file_size > MAX_PART or info.flag_bits & 1:
                continue
            try:
                text = archive.read(info).decode("utf-8")
            except UnicodeDecodeError:
                continue
            before = text
            if sheets:
                text, n = _SHEET_STATE.subn(r"\1", text)
                counts["sheets"] += n
            if slides:
                text, n = _SLIDE_SHOW.subn(r"\1", text)
                counts["slides"] += n
            if hidden_text:
                text, n = _VANISH.subn("", text)
                counts["hidden"] += n
            if original:
                text, n = _original(text)
                counts["changes"] += n
            if text != before:
                changed[name] = text.encode("utf-8")
        if not changed:
            return []
        with zipfile.ZipFile(target, "w") as out:
            for info in archive.infolist():
                if info.filename in changed:
                    out.writestr(copy(info), changed[info.filename])
                else:
                    with archive.open(info) as original_part, out.open(copy(info), "w") as destination:
                        shutil.copyfileobj(original_part, destination, length=256 * 1024)
    notes = []
    if counts["sheets"]:
        notes.append(notice("other", f"숨긴 시트 {counts['sheets']}개를 파싱 설정(숨긴 시트: 넣기)에 따라 결과에 넣었습니다."))
    if counts["slides"]:
        notes.append(notice("other", f"숨긴 슬라이드 {counts['slides']}장을 파싱 설정(숨긴 슬라이드: 넣기)에 따라 결과에 넣었습니다(발표 화면에는 나오지 않음)."))
    if counts["hidden"]:
        notes.append(notice("other", f"Word 숨김 서식 글자 {counts['hidden']}곳을 파싱 설정(숨김 글자: 넣기)에 따라 결과에 넣었습니다(인쇄본에는 없음)."))
    if counts["changes"]:
        notes.append(notice("other", f"Word 변경 추적 {counts['changes']}곳을 파싱 설정(변경 추적: 원본)에 따라 변경 전 글로 읽었습니다(최종본과 다름)."))
    return notes
