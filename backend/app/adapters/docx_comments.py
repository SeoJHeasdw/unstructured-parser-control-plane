"""Word 메모(댓글)를 원본 패키지에서 읽는다. Docling은 메모를 읽지 않는다(파싱 설정 docx_comments)."""
import zipfile

from app.adapters.pptx_notes import _rels, _xml
from app.format_readers.ooxml import main_part

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_COMMENTS = 2000


def docx_comments(path) -> list[tuple[str, str]]:
    """[(작성자, 글)] 본문에 붙은 순서(메모 부분의 순서). 답글도 메모 하나로 센다."""
    found: list[tuple[str, str]] = []
    with zipfile.ZipFile(path) as archive:
        main = main_part(archive, set(archive.namelist())) or "word/document.xml"
        target = next((part for part, kind in _rels(archive, main).values() if kind == "comments"), None)
        root = _xml(archive, target) if target else None
        for comment in root.findall(f"{W}comment")[:MAX_COMMENTS] if root is not None else ():
            paragraphs = ["".join(t.text or "" for t in p.iter(f"{W}t")).strip() for p in comment.iter(f"{W}p")]
            text = "\n".join(line for line in paragraphs if line)
            if text:
                found.append((" ".join((comment.get(f"{W}author") or "").split()), text))
    return found


def comment_lines(number: int, author: str, text: str) -> list[str]:
    """인용 블록 한 덩어리. 첫 줄에 몇 번째 메모이고 누가 남겼는지 밝힌다."""
    rows = [line.rstrip() for line in text.splitlines()]
    label = f"메모 {number}({author})" if author else f"메모 {number}"
    return [f"> {label}: {rows[0]}", *[f"> {line}" if line else ">" for line in rows[1:]]]
