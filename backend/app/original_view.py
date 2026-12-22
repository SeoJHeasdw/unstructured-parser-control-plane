"""원문 대조의 원본 보기를 파일 경로만으로 그린다. 데이터 표준의 업무 자료도 main.py를 거쳐 같은 그림을 쓴다."""
from __future__ import annotations

import io
import posixpath
import zipfile
from pathlib import Path

from app.adapters.base import ParserError
from app.format_readers.ooxml import check_archive
from app.pdf_find import PageOutOfRange, find_on_page, locate_on_page, render_page
from app.source_preview import worksheet_preview
from app.xlsx_view import MAX_MEDIA_BYTES, MEDIA_TYPES


class ViewError(ValueError):
    """그리지 못한 이유. 문구는 화면에 그대로 보인다."""


def sheet(path: Path, name: str | None, cell: str) -> dict:
    """통합문서 한 시트의 cell 둘레(서식·병합·도형·차트 포함). 원문 대조의 source-preview와 같은 모양이다."""
    try:
        check_archive(path)
        return worksheet_preview(path, name, cell)
    except ImportError as exc:
        raise ViewError("워크시트 미리보기에 필요한 선택 의존성이 설치되어 있지 않습니다.") from exc
    except (ParserError, OSError) as exc:
        raise ViewError(str(exc) if isinstance(exc, ParserError) else "저장된 원본을 읽을 수 없습니다.") from exc


def media(path: Path, part: str) -> tuple[bytes, str]:
    """통합문서 안 그림 한 장(셀 위 그림·칸 안 그림): (바이트, 형식). TIFF는 브라우저가 그리도록 PNG로 바꾼다."""
    kind = MEDIA_TYPES.get(posixpath.splitext(part)[1].lstrip(".").lower())
    if kind is None or not part.startswith("xl/") or ".." in part.split("/"):
        raise ViewError("화면에 그릴 수 있는 그림 형식이 아닙니다.")
    try:
        check_archive(path)
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo(part)
            if info.file_size > MAX_MEDIA_BYTES:
                raise ViewError("그림이 화면에 그리는 크기 한도를 넘습니다. 원본 다운로드로 확인하세요.")
            data = archive.read(info)
    except KeyError as exc:
        raise ViewError("통합문서에 그 그림이 없습니다.") from exc
    except (ParserError, OSError, zipfile.BadZipFile) as exc:
        raise ViewError("저장된 원본을 읽을 수 없습니다.") from exc
    if kind != "image/tiff":
        return data, kind
    from app.adapters.ocr import RENDER_PIXELS, _png, fit_pixels
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data), formats=["TIFF"]) as image:
            return _png(fit_pixels(image.copy(), RENDER_PIXELS)), "image/png"
    except ViewError:
        raise
    except Exception as exc:  # noqa: BLE001 — 손상된 그림
        raise ViewError("그림을 읽을 수 없습니다.") from exc


def page(path: Path, number: int) -> tuple[bytes, int]:
    """PDF 한 쪽(1부터)을 PNG로. (PNG, 쪽 수)"""
    try:
        return render_page(path, number)
    except PageOutOfRange as exc:
        raise ViewError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — 암호·손상 PDF, pypdfium2 없음
        raise ViewError("PDF 원본 쪽을 그릴 수 없습니다(암호·손상).") from exc


def find(path: Path, number: int, needle: str, ignore_spaces: bool = False) -> dict:
    """PDF 한 쪽에서 찾은 글자의 상자(page가 그린 그림에 대한 비율)."""
    try:
        return find_on_page(path, number, needle, ignore_spaces)
    except PageOutOfRange as exc:
        raise ViewError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — 암호·손상 PDF, pypdfium2 없음
        raise ViewError("PDF 원본 쪽의 글자 층을 읽을 수 없습니다(암호·손상).") from exc


def locate(path: Path, number: int, text: str, near: list[str], nth: int, box: tuple[float, float, float, float] | None) -> dict:
    """결과의 글(또는 자동 대조가 남긴 상자)이 PDF 한 쪽의 어디인지. find와 같은 모양."""
    try:
        return locate_on_page(path, number, text, near, nth, box)
    except PageOutOfRange as exc:
        raise ViewError(str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — 암호·손상 PDF, pypdfium2 없음
        raise ViewError("PDF 원본 쪽의 글자 층을 읽을 수 없습니다(암호·손상).") from exc
