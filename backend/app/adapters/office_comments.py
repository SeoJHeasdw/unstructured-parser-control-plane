"""슬라이드 댓글, 통합문서 셀 메모(노트·스레드 댓글)를 원본 패키지에서 읽는다. Docling은 둘 다 읽지 않는다.

파서 결과(파싱 설정 pptx_comments·xlsx_comments)와 원본 글자가 같은 함수를 쓴다."""
from __future__ import annotations

import zipfile

from app.adapters.pptx_notes import _rels, _xml
from app.format_readers.drawing_text import body_lines
from app.format_readers.ooxml import main_part, q, rich_text
from app.pptx_layers import slide_parts
from app.xlsx_layout import cell_ref, sheet_parts

_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_P188 = "{http://schemas.microsoft.com/office/powerpoint/2018/8/main}"
_TC = "{http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments}"
Comment = tuple[str, str]  # (작성자, 글)


def _flat(text: str | None) -> str:
    return " ".join((text or "").split())


def slide_comments(path) -> dict[int, list[Comment]]:
    """{슬라이드 표시 번호: 댓글}. 옛 댓글(p:cm)과 새 댓글·답글(p188:cm·reply)."""
    found: dict[int, list[Comment]] = {}
    with zipfile.ZipFile(path) as archive:
        main = main_part(archive, set(archive.namelist())) or "ppt/presentation.xml"
        people: dict[str, str] = {}
        for target, kind in _rels(archive, main).values():
            root = _xml(archive, target) if kind in ("commentAuthors", "authors") else None
            for person in root if root is not None else ():
                people[person.get("id") or ""] = _flat(person.get("name"))
        for number, part, _ in slide_parts(archive):
            for target, kind in _rels(archive, part).values() if part else ():
                root = _xml(archive, target) if kind == "comments" else None
                for item in root.iter() if root is not None else ():
                    if item.tag == f"{_P}cm":
                        text = _flat(item.findtext(f"{_P}text"))
                    elif item.tag in (f"{_P188}cm", f"{_P188}reply"):
                        text = "\n".join(line for line in map(_flat, body_lines(item.find(f"{_P188}txBody"))) if line)
                    else:
                        continue
                    if text:
                        found.setdefault(number, []).append((people.get(item.get("authorId") or "", ""), text))
    return found


def sheet_comments(path) -> dict[str, dict[tuple[int, int], list[Comment]]]:
    """{시트: {(행, 열): 메모}}. 스레드 댓글이 있는 칸은 옛 프로그램용으로 함께 저장된 안내 글 대신 댓글과 답글을 읽는다."""
    found: dict[str, dict[tuple[int, int], list[Comment]]] = {}
    with zipfile.ZipFile(path) as archive:
        people = {}
        for target, kind in _rels(archive, "xl/workbook.xml").values():
            root = _xml(archive, target) if kind == "person" else None
            for person in root if root is not None else ():
                people[person.get("id") or ""] = _flat(person.get("displayName"))
        for title, part in sheet_parts(archive):
            links = list(_rels(archive, part).values()) if part else []
            threads: dict[tuple[int, int], list[Comment]] = {}
            for target in (target for target, kind in links if kind == "threadedComment"):
                root = _xml(archive, target)
                for item in root.iter(f"{_TC}threadedComment") if root is not None else ():
                    place, text = cell_ref(item.get("ref") or ""), _lines(item.findtext(f"{_TC}text") or "")
                    if place and text:
                        threads.setdefault(place, []).append((people.get(item.get("personId") or "", ""), text))
            for target in (target for target, kind in links if kind == "comments"):
                root = _xml(archive, target)
                authors = [_flat(author.text) for author in root.iter(q("x", "author"))] if root is not None else []
                for item in root.iter(q("x", "comment")) if root is not None else ():
                    place, body = cell_ref(item.get("ref") or ""), item.find(q("x", "text"))
                    if place is None or body is None or place in threads:
                        continue
                    number = item.get("authorId") or ""
                    author = authors[int(number)] if number.isdigit() and int(number) < len(authors) else ""
                    author = "" if author.startswith("tc={") else author
                    text = _lines(rich_text(body, "x")[0])
                    if author and text.startswith(f"{author}:"):  # Excel은 새 메모의 첫 줄에 작성자 이름을 적어 둔다
                        text = text[len(author) + 1:].strip()
                    if text:
                        threads.setdefault(place, []).append((author, text))
            if threads:
                found[title] = dict(sorted(threads.items()))
    return found


def visible_comments(found: dict, layouts: dict, policy: str, screened: str, concealed: set[str]) -> dict:
    """파서가 결과에 넣는 시트·행·열의 메모만 남긴다."""
    out = {}
    for sheet, cells in found.items():
        rows, columns = layouts[sheet].excluded(policy, screened) if sheet in layouts else (set(), set())
        left = {place: items for place, items in cells.items() if place[0] not in rows and place[1] not in columns}
        if left and sheet not in concealed:
            out[sheet] = left
    return out


def _lines(text: str) -> str:
    return "\n".join(line for line in map(_flat, text.splitlines()) if line)


def comment_block(label: str, author: str, text: str) -> list[str]:
    """인용 블록 한 덩어리: '> 라벨(작성자): 글'."""
    rows = text.splitlines()
    name = f"{label[:-1]}, {author})" if author and label.endswith(")") else f"{label}({author})" if author else label
    return [f"> {name}: {rows[0]}", *[f"> {line}" for line in rows[1:]]]
