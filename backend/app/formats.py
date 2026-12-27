"""Extensions with native text and raster parsing routes."""
from pathlib import PurePosixPath
import re

TEXT_FORMATS = {"TXT", "CSV", "MD", "LOG"}
IMAGE_FORMATS = {"PNG": "PNG", "JPG": "JPEG", "JPEG": "JPEG", "BMP": "BMP", "TIFF": "TIFF",
                 "TIF": "TIFF", "WEBP": "WEBP", "GIF": "GIF"}
# 구형 Office 형식 → 같은 뜻의 사본을 만들어 읽는 형식(app/legacy_office.py)
MODERN = {"DOC": "DOCX", "RTF": "DOCX", "XLS": "XLSX", "PPT": "PPTX"}


def raster_format(head: bytes) -> str | None:
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if head.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "GIF"
    if head.startswith((b"II*\0", b"MM\0*", b"II+\0", b"MM\0+")):
        return "TIFF"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "WEBP"
    if head.startswith(b"BM") and len(head) >= 18 and int.from_bytes(head[14:18], "little") in (12, 40, 52, 56, 64, 108, 124):
        return "BMP"
    return None


SYSTEM_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}


def hidden(name: str) -> bool:
    """숨김·잠금·운영체제가 만든 파일이나 폴더의 이름인지."""
    return name.startswith((".", "$", "~$")) or name == "__MACOSX" or name.lower() in SYSTEM_NAMES


_EXTENSION = re.compile(r"^[A-Za-z0-9]{1,20}$")


def extension_of(name: str) -> str:
    """파일 이름의 형식(확장자 대문자). 확장자가 없거나 쓸 수 없는 글자면 ''."""
    suffix = PurePosixPath(name).suffix[1:]
    return suffix.upper() if _EXTENSION.fullmatch(suffix) else ""
