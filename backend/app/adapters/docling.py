"""Optional local Docling adapter. It never configures remote services or downloads models."""
import importlib.metadata
import logging
import math
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
import zipfile

from app.adapters.base import ParsedDocument, ParserError
from app.config import Settings
from app.docling_models import missing_files
from app.adapters.ocr import (DESCRIPTION_UNAVAILABLE, MAX_FRAME_PIXELS, MODEL_HELP, OCR_READ_WARNING, REPEAT_WARNING, TRUNCATED_WARNING,
                              ModelOcr, description_block, ordered_map, wants_description)
from app.models import ResultLocation
from app.ocr_model import THINKING_ONLY
from app.adapters.docling_locations import markdown_locations, markdown_parts, sheet_of
from app.adapters.markdown_edit import insert_lines, lift_title_rows, table_gaps
from app.adapters.table_spans import blank_column_spans, drop_hidden, leading_titles, place_cell_texts, replace_cell_texts
from app.xlsx_controls import PICTURE_MARKS, cell_checkboxes, column_letters, control_texts, read_controls, read_text_boxes
from app.xlsx_layout import DEFAULT_HIDDEN_POLICY, HIDDEN_POLICIES, concealed_sheets, describe_ranges, read_layouts
from app.adapters.docx_comments import comment_lines, docx_comments
from app.adapters.pptx_notes import MAX_SLIDES, note_lines, pptx_notes
from app.pdf_layers import _overlap, covered_runs, removed_warning
from app.pptx_layers import covered_by_slide, slide_parts

logger = logging.getLogger(__name__)

MAX_PDF_PAGES = 500
RENDER_SCALE = 200 / 72  # 글자 층이 없는 쪽을 OCR 모델에 보낼 때의 렌더링 배율(200 dpi)
PICTURE_SHARE = 0.10  # 디지털 쪽에서 이 비율 이상을 차지하는 그림만 OCR한다(로고·아이콘 제외)
MAX_PICTURES = 40     # 문서 하나에서 OCR할 그림 수 상한(처리 시간)
PICTURE_LABEL = "[그림 속 글자]"
MAX_OFFICE_ENTRIES = 10_000
# 워크시트 형식. XLSM(매크로 사용 통합문서)도 본문은 XLSX와 같은 SpreadsheetML이라 같은 Docling 경로로 읽는다.
WORKBOOKS = {"XLSX", "XLSM"}
CONTROLS_NOTE = "체크박스·옵션 단추 {count}개의 선택 상태를 칸 글자로 넣었습니다(☑ 선택 · ☐ 선택 안 함, 옵션 단추는 ◉ · ○). 파서 결과에는 없던 글자입니다."
CONTROLS_UNREAD = "읽지 못한 체크박스·옵션 단추 {count}개(ActiveX 등): 선택 상태는 원본에서 확인하세요."
BOXES_NOTE = "셀 위 글상자·도형 {count}개의 글을 도형 왼쪽 위가 놓인 칸에 넣었습니다(표 밖이면 시트 끝에 칸 주소와 함께). 파서 결과에는 없던 글자입니다."
PICTURES_NOTE = ("셀 위 그림 {count}개는 그림이 놓인 칸(병합이면 범위 첫 칸)에 '[그림 칸 주소]'로 표시했습니다(같은 칸의 글상자와 위→아래, 왼쪽→오른쪽 순서). "
                 "그림 OCR을 적용하면 그 자리에 '[그림 OCR] 읽은 글'을 넣습니다.")
CELL_CHECKS_NOTE = "칸 안 체크박스 {count}개의 TRUE/FALSE 값을 ☑ · ☐로 적었습니다."
OFFICE = {"DOCX", "DOCM", "PPTX", *WORKBOOKS}
LOCATED = {"PDF", "PPTX", *WORKBOOKS}  # 원문 위치를 남기는 형식: PDF 쪽, PPTX 슬라이드, 워크시트 행
# python-docx(Docling Word 처리기)는 매크로 사용 문서의 본문 형식을 받지 않는다. 내용 형식만 DOCX로 바꾼 사본을 읽는다.
_MACRO_WORD = b"application/vnd.ms-word.document.macroEnabled.main+xml"
_PLAIN_WORD = b"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"


def _word_source(path: Path):
    """매크로 사용 Word 문서면 내용 형식만 DOCX로 바꾼 메모리 사본(DocumentStream), 아니면 원래 경로."""
    import io
    with zipfile.ZipFile(path) as archive:
        try:
            types = archive.read("[Content_Types].xml")
        except KeyError:
            return path
        if _MACRO_WORD not in types:
            return path
        from docling.datamodel.base_models import DocumentStream
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out:
            for item in archive.infolist():
                out.writestr(item, types.replace(_MACRO_WORD, _PLAIN_WORD) if item.filename == "[Content_Types].xml" else archive.read(item))
    buffer.seek(0)
    return DocumentStream(name="document.docx", stream=buffer)


def _pdf_pages(path: Path, scale: float) -> int:
    import pypdfium2 as pdfium
    from pypdfium2.raw import FPDF_ERR_PASSWORD
    try:
        with pdfium.PdfDocument(path) as pdf:
            count = len(pdf)
            if count > MAX_PDF_PAGES:
                raise ParserError(f"PDF가 {MAX_PDF_PAGES}페이지를 초과했습니다.", code="limit_exceeded")
            for index in range(count):
                w, h = pdf.get_page_size(index)
                if not all(math.isfinite(v) and v > 0 for v in (w, h)):
                    raise ParserError(f"PDF {index+1}쪽의 크기를 읽을 수 없습니다.", code="format_unrecognized")
                if math.ceil(w * scale) * math.ceil(h * scale) > MAX_FRAME_PIXELS:
                    raise ParserError(f"PDF {index+1}쪽의 렌더링 픽셀 수가 한도를 초과했습니다.", code="limit_exceeded")
            return count
    except pdfium.PdfiumError as exc:
        if exc.err_code == FPDF_ERR_PASSWORD:
            raise ParserError("암호가 걸린 PDF입니다. 암호를 해제한 사본이 필요합니다.", code="encrypted") from exc
        raise ParserError("PDF의 페이지 정보를 읽을 수 없습니다.", code="format_unrecognized") from exc


def _render(path: Path, pages: list[int]):
    """쪽 번호(1부터) → PIL 그림. 쪽의 회전(/Rotate)은 pdfium이 적용한다.
    pdfium 비트맵과 떨어진 사본을 낸다: 다른 스레드가 OCR하는 동안 다음 쪽을 렌더링하고 문서를 닫는다."""
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(path) as pdf:
        for number in pages:
            page = pdf[number - 1]
            try:
                bitmap = page.render(scale=RENDER_SCALE)
                image = bitmap.to_pil().copy()
                bitmap.close()
            finally:
                page.close()
            yield number, image


def ocr_pages(ocr: ModelOcr, path: Path, pages: list[int], describe: bool):
    """글자가 없는 쪽을 OCR 모델로 읽는다. 쪽마다 한 번만 렌더링하고 모델 호출은 OCR 연결의 동시 호출 수까지 동시에 보낸다.
    그림 설명은 OCR로도 글자를 찾지 못한 쪽에만 만든다. → (읽은 쪽 {번호: 글}, 설명 {번호: 설명}, 되풀이 쪽, 끊긴 쪽)"""
    def job(item):
        _, image = item
        result = ocr.read(image)
        return result, (ocr.describe(image) if describe and not result.text.strip() else "")

    read, described, repeated, truncated = {}, {}, [], set()
    for (number, _), (result, summary) in ordered_map(job, _render(path, pages), ocr.width):
        if result.repeated:
            repeated.append(number)
        if result.truncated:
            truncated.add(number)
        if result.text.strip():
            read[number] = result.text.strip()
        if summary:
            described[number] = summary
    return read, described, repeated, truncated


def ocr_pictures(ocr: ModelOcr, path: Path, boxes: dict[int, list], describe: bool, limit: int = MAX_PICTURES):
    """쪽 속 큰 그림 상자(왼쪽 위 기준 PDF 포인트)를 잘라 OCR 모델로 읽는다(그림 설명을 켜면 설명도 따로 동시에 묻는다).
    → (결과 목록 [(쪽, 상자 순번, 'read'|'describe', OcrText|설명)], 읽지 않은 그림 수). 순서는 쪽·상자 순서 그대로."""
    skipped = 0

    def crops():
        nonlocal skipped
        budget = limit
        for number, image in _render(path, sorted(boxes)):
            for position, (left, top, right, bottom) in enumerate(boxes[number]):
                if budget <= 0 or right <= left:
                    skipped += 1
                    continue
                budget -= 1
                crop = image.crop((int(left * RENDER_SCALE), int(top * RENDER_SCALE), int(right * RENDER_SCALE), int(bottom * RENDER_SCALE)))
                yield number, position, "read", crop
                if describe:
                    yield number, position, "describe", crop

    def job(item):
        _, _, kind, crop = item
        return ocr.read(crop) if kind == "read" else ocr.describe(crop)

    results = [(number, position, kind, value) for (number, position, kind, _), value in ordered_map(job, crops(), ocr.width)]
    return results, skipped


def _insert_pages(markdown: str, locations: list[ResultLocation], pages: dict[int, str]):
    """OCR로 읽은 쪽 글을 쪽 순서 자리에 끼운다. 뒤따르는 원래 위치 정보의 줄 번호는 그만큼 민다."""
    lines = markdown.split("\n") if markdown.strip() else []

    def anchor(page: int) -> int:
        starts = [loc.start_line for loc in locations if loc.page and loc.page > page]
        return min(starts) if starts else len(lines) + 1

    inserts = sorted((anchor(page), page, text) for page, text in pages.items())
    out: list[str] = []
    added: list[ResultLocation] = []
    moved: dict[int, int] = {}
    index = 0
    for line_no in range(1, len(lines) + 2):
        while index < len(inserts) and inserts[index][0] == line_no:
            _, page, text = inserts[index]
            if out and out[-1].strip():
                out.append("")
            start = len(out) + 1
            out.extend(text.split("\n"))
            added.append(ResultLocation(start_line=start, end_line=len(out), page=page))
            out.append("")
            index += 1
        if line_no <= len(lines):
            moved[line_no] = len(out) + 1
            out.append(lines[line_no - 1])
    for loc in locations:
        if loc.start_line in moved and loc.end_line in moved:
            added.append(loc.model_copy(update={"start_line": moved[loc.start_line], "end_line": moved[loc.end_line]}))
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out), sorted(added, key=lambda loc: (loc.start_line, loc.end_line))


def _big_pictures(document, skip: set[int]) -> dict[int, list[tuple[float, float, float, float]]]:
    """쪽 번호 → 큰 그림 상자(왼쪽 위 기준, PDF 포인트). 이미 쪽 전체를 OCR한 쪽은 뺀다."""
    found: dict[int, list] = {}
    for picture in getattr(document, "pictures", []):
        for prov in picture.prov:
            page = document.pages.get(prov.page_no)
            if page is None or prov.page_no in skip:
                continue
            box = prov.bbox.to_top_left_origin(page.size.height)
            if box.width * box.height >= PICTURE_SHARE * page.size.width * page.size.height:
                found.setdefault(prov.page_no, []).append((box.l, box.t, box.r, box.b))
    return found


def _pages_with_content(document):
    pages = set()
    for item, _ in document.iterate_items():
        if getattr(item, "text", "").strip() or getattr(getattr(item, "data", None), "table_cells", None):
            pages.update(p.page_no for p in item.prov)
    return pages


_SAME_PLACE_EMU = 12700  # 1pt: 파서가 남긴 도형 위치와 원본 xfrm의 반올림 차이


def _same_place(frame, bbox) -> bool:
    if frame is None or bbox is None:
        return False
    top, bottom = min(bbox.t, bbox.b), max(bbox.t, bbox.b)
    return max(abs(frame[0] - bbox.l), abs(frame[1] - top), abs(frame[2] - bbox.r), abs(frame[3] - bottom)) <= _SAME_PLACE_EMU


def _drop_covered(document, covered: dict[int, list[dict]]) -> list[tuple[int, str]]:
    """가려진 도형의 글 항목을 지운다: 같은 슬라이드에서 위치 상자가 그 도형과 같은 항목만(같은 글의 보이는 도형은 남는다).
    위치로 찾지 못하면 그 글이 슬라이드에 하나뿐일 때만 지운다. [(슬라이드, 글)]."""
    if not covered:
        return []
    entries = [(item, prov.page_no, prov.bbox, " ".join((getattr(item, "text", "") or "").split()))
               for item in getattr(document, "texts", None) or [] for prov in getattr(item, "prov", None) or []]
    doomed, removed = [], []
    for number, shapes in sorted(covered.items()):
        here = [(item, bbox, key) for item, page, bbox, key in entries if page == number]
        for shape in shapes:
            texts = [" ".join(text.split()) for text in shape["text"]]
            hits = [(item, key) for item, bbox, key in here if key in texts and _same_place(shape.get("frame"), bbox)]
            if not hits:
                for text in texts:
                    same = [item for item, _, key in here if key == text]
                    hits += [(same[0], text)] if len(same) == 1 else []
            for item, key in hits:
                if not any(item is seen for seen in doomed):
                    doomed.append(item)
                    removed.append((number, key))
    if doomed:
        document.delete_items(node_items=doomed)
    return removed


def _drop_pdf_covered(document, runs: dict[int, list[tuple[tuple[float, float, float, float], str]]]) -> dict[int, list[str]]:
    """가린 글자 객체의 글을 같은 쪽에서 상자가 겹치는 글 항목·표 칸에서 한 번 뺀다(덮개 뒤에 같은 자리에 쓴 새 글은 남는다). {쪽: [뺀 글]}."""
    if not runs:
        return {}

    def box(bbox, page_no):
        page = (getattr(document, "pages", None) or {}).get(page_no)
        if bbox is None or page is None:
            return None
        found = bbox.to_bottom_left_origin(page.size.height)
        return (found.l, min(found.b, found.t), found.r, max(found.b, found.t))

    holders = []  # (쪽, 상자, 글을 가진 항목·칸)
    for item in getattr(document, "texts", None) or []:
        holders += [(prov.page_no, box(prov.bbox, prov.page_no), item) for prov in getattr(item, "prov", None) or []]
    for table in getattr(document, "tables", None) or []:
        pages = [prov.page_no for prov in getattr(table, "prov", None) or []]
        for cell in getattr(getattr(table, "data", None), "table_cells", None) or []:
            holders += [(page, box(getattr(cell, "bbox", None), page), cell) for page in pages[:1]]
    removed: dict[int, list[str]] = {}
    for page_no, items in sorted(runs.items()):
        for cover, text in items:
            key = " ".join(text.split())
            best, share = None, 0.0
            for page, place, holder in holders:
                if page != page_no or place is None or key not in " ".join((holder.text or "").split()):
                    continue
                area = _overlap(cover, place)
                if area > share:
                    best, share = holder, area
            if best is None:
                continue
            left = " ".join(" ".join(best.text.split()).replace(key, " ", 1).split())
            best.text = left
            if hasattr(best, "orig"):
                best.orig = left
            removed.setdefault(page_no, []).append(key)
    doomed = [item for item in getattr(document, "texts", None) or [] if not (item.text or "").strip()
              and any(prov.page_no in removed for prov in getattr(item, "prov", None) or [])]
    if doomed:
        document.delete_items(node_items=doomed)
    return removed


class DoclingAdapter:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._pdf_converter = None
        self._pdf_models = None

    def check_office_archive(self, path: Path) -> None:
        # Modern Office documents are ZIP containers. Avoid feeding obviously unsafe
        # or oversized archives to a parser. This is not an antivirus scanner.
        try:
            with zipfile.ZipFile(path) as archive:
                entries = archive.infolist()
                if len(entries) > MAX_OFFICE_ENTRIES or sum(e.file_size for e in entries) > 250 * 1024 * 1024:
                    raise ParserError("문서 내부 항목 또는 압축 해제 크기가 제한을 초과했습니다.", code="limit_exceeded")
                seen = set()
                for entry in entries:
                    name = entry.filename.replace("\\", "/")
                    parts = PurePosixPath(name)
                    if parts in seen or PureWindowsPath(name).drive or parts.is_absolute() or ".." in parts.parts or entry.flag_bits & 1:
                        raise ParserError("암호화되었거나 안전하지 않은 내부 경로가 있어 처리할 수 없습니다.", code="unsafe_archive")
                    seen.add(parts)
                    if entry.file_size > 5_000_000 and entry.file_size > max(1, entry.compress_size) * 1000:
                        raise ParserError("문서 내부 압축 비율이 제한을 초과했습니다.", code="limit_exceeded")
        except (zipfile.BadZipFile, OSError) as exc:
            raise ParserError("Office 문서 형식을 확인할 수 없거나 파일이 손상되었습니다.", code="format_unrecognized") from exc

    def _convert(self, converter, path, extension):
        # Docling counts each Excel sheet and each slide as a page. Each is already an Office ZIP part.
        page_limit = MAX_OFFICE_ENTRIES if extension in WORKBOOKS else MAX_SLIDES if extension == "PPTX" else MAX_PDF_PAGES
        if extension == "PPTX":
            with zipfile.ZipFile(path) as archive:
                count = len(slide_parts(archive))
            if count > MAX_SLIDES:
                raise ParserError(f"슬라이드가 {count:,}장으로 처리 한도({MAX_SLIDES:,}장)를 넘었습니다.", code="limit_exceeded")
        result = converter.convert(path, max_file_size=self.settings.max_upload_bytes, max_num_pages=page_limit)
        if getattr(result.status, "value", str(result.status)) != "success":
            raise ParserError("Docling이 문서를 완전히 변환하지 못했습니다. 원본 상태를 확인해 주세요.")
        return result

    def _pdf(self):
        """PDF 글자 층·레이아웃·표만 읽는다. Docling 안의 OCR(라이브러리 OCR)은 쓰지 않는다(2026-11-24 결정).
        글자 층이 없는 쪽은 parse()에서 OCR 모델로 따로 읽는다."""
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
        model_key = self.settings.docling_artifacts
        if self._pdf_converter is not None and self._pdf_models == model_key:
            return self._pdf_converter
        options = PdfPipelineOptions(artifacts_path=self.settings.docling_artifacts, do_ocr=False,
                                     enable_remote_services=False, allow_external_plugins=False)
        self._pdf_converter = DocumentConverter(allowed_formats=[InputFormat.PDF], format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
        self._pdf_models = model_key
        return self._pdf_converter

    def _structure(self, path: Path, extension: str, document, markdown: str, locations: list, parts, loose=None, notes_policy: str = "include",
                   comments_policy: str = "include"):
        """파서 결과에 빠진 구조를 보탠다: 시트 제목, 발표자 메모(파싱 설정 pptx_notes), Word 메모(docx_comments), 목록 바로 뒤 표 앞의
        빈 줄. 기존 줄은 바꾸지 않는다."""
        inserts, notes = [], []
        if extension in WORKBOOKS and parts:
            seen = set()
            for start, _, _, items in parts:
                sheet = next((name for name in (sheet_of(document, item) for item in items) if name), None)
                if sheet and sheet not in seen:
                    seen.add(sheet)
                    inserts.append((start, [f"## 시트: {sheet}", ""], None))
        # 어느 표에도 들지 않은 칸의 체크박스·글상자: 그 시트 내용 끝(시트 내용이 없으면 문서 끝)에 칸 주소와 함께.
        line_count = markdown.count("\n") + 1 if markdown else 0
        for sheet, cells in (loose or {}).items():
            ends = [end for _, end, _, items in parts or [] if any(sheet_of(document, item) == sheet for item in items)]
            at = max(ends) + 1 if ends else line_count + 1
            inserts.append((at, [""] if ends else ([""] if markdown else []) + [f"## 시트: {sheet}", ""], None))
            for (row, column), (label, text) in sorted(cells.items()):
                line = text if not PICTURE_MARKS.sub("", text).strip() else f"{label} {column_letters(column)}{row}: {text}"
                inserts.append((at, [line], {"sheet": sheet, "row": row, "column": column, "columns": 1}))
        if extension == "PPTX":
            try:
                slides = pptx_notes(path)
                with zipfile.ZipFile(path) as archive:
                    hidden = [number for number, _, flag in slide_parts(archive) if flag]
            except Exception as exc:
                logger.warning("Speaker notes could not be read (%s)", type(exc).__name__)
                slides, hidden, notes = {}, [], ["발표자 메모를 읽지 못했습니다. 메모는 원본에서 확인해 주세요."]
            if hidden:
                # 숨긴 슬라이드는 파서가 본문을 빼므로 메모도 뺀다(본문 없이 메모만 남으면 다른 값으로 보인다).
                slides = {number: text for number, text in slides.items() if number not in hidden}
                notes.append("숨긴 슬라이드 " + ", ".join(map(str, hidden)) + "의 본문과 발표자 메모는 결과에 넣지 않았습니다(발표 화면에 나오지 않음).")
            if slides and notes_policy == "exclude":
                notes.append(f"발표자 메모 {len(slides)}개는 파싱 설정(발표자 메모: 빼기)에 따라 넣지 않았습니다.")
                slides = {}
            line_count = markdown.count("\n") + 1
            for number, text in sorted(slides.items()):
                pages = [(start, end, {prov.page_no for item in items for prov in item.prov}) for start, end, _, items in parts or []]
                own = [end for _, end, seen_pages in pages if seen_pages == {number}]
                later = [start for start, _, seen_pages in pages if seen_pages and min(seen_pages) > number]
                if own:
                    inserts.append((max(own) + 1, ["", *note_lines(number, text)], {"page": number}))
                elif later:
                    inserts.append((min(later), [*note_lines(number, text), ""], {"page": number}))
                else:
                    inserts.append((line_count + 1, ["", *note_lines(number, text)], {"page": number}))
            if slides:
                notes.append(f"발표자 메모 {len(slides)}개를 슬라이드 내용 끝에 '> 발표자 메모(슬라이드 N)'으로 붙였습니다(파서 결과에는 없던 글자).")
        if extension in ("DOCX", "DOCM"):
            try:
                comments = docx_comments(path)
            except Exception as exc:
                logger.warning("Word comments could not be read (%s)", type(exc).__name__)
                comments, notes = [], [*notes, "Word 메모(댓글)를 읽지 못했습니다. 메모는 원본에서 확인해 주세요."]
            if comments and comments_policy == "exclude":
                notes.append(f"Word 메모 {len(comments)}개는 파싱 설정(Word 메모: 빼기)에 따라 넣지 않았습니다.")
            elif comments:
                block = ["", f"## Word 메모 {len(comments)}개", ""]
                for number, (author, text) in enumerate(comments, start=1):
                    block += comment_lines(number, author, text)
                inserts.append((markdown.count("\n") + 2, block, None))
                notes.append(f"Word 메모 {len(comments)}개를 본문 뒤 '> 메모 N(작성자)'로 붙였습니다(붙은 글의 위치는 원본에서 확인).")
        inserts += table_gaps(markdown)
        if inserts:
            markdown, locations = insert_lines(markdown, locations, inserts)
        markdown, locations, lifted = lift_title_rows(markdown, locations, leading_titles(document))
        if lifted:
            notes.append(f"표 맨 위의 전체 너비 병합 행 {lifted}개(제목·안내 문구)를 표 위 문단으로 옮겼습니다(칸마다 반복하지 않음).")
        return markdown, locations, notes

    def _workbook(self, path: Path, document, policy: str, screened: str = "include"):
        """통합문서 칸 보정: 칸 안 체크박스, 셀 위 체크박스·글상자, 가로 병합, 숨긴 행·열. (표 밖 글, 행 대응표, 경고, 판정 근거)"""
        layouts = read_layouts(path)
        controls, unread = read_controls(path, layouts)
        boxes = read_text_boxes(path, layouts, pictures=True)
        checks = cell_checkboxes(layouts)
        # Docling은 파서 입력에서 숨긴 시트를 내지 않는다('넣기'면 사본에서 이미 숨김을 풀었다). 그 시트 위 개체도 내지 않는다.
        concealed = concealed_sheets(path)
        if concealed:
            controls = {sheet: items for sheet, items in controls.items() if sheet not in concealed}
            boxes = {sheet: cells for sheet, cells in boxes.items() if sheet not in concealed}
            checks = {sheet: cells for sheet, cells in checks.items() if sheet not in concealed}
        notes = []
        blank_column_spans(document)
        if checks and replace_cell_texts(document, checks):
            notes.append(CELL_CHECKS_NOTE.format(count=sum(len(cells) for cells in checks.values())))
        loose: dict[str, dict[tuple[int, int], tuple[str, str]]] = {}
        for label, texts in (("체크박스", {sheet: control_texts(items) for sheet, items in controls.items()}), ("글상자", boxes)):
            if not texts:
                continue
            for sheet, cells in place_cell_texts(document, texts).items():
                for cell, text in cells.items():
                    old = loose.setdefault(sheet, {}).get(cell)
                    loose[sheet][cell] = (old[0], f"{old[1]} {text}") if old else (label, text)
        if controls:
            notes.append(CONTROLS_NOTE.format(count=sum(len(items) for items in controls.values())))
        if unread:
            notes.append(CONTROLS_UNREAD.format(count=unread))
        texts = sum(1 for cells in boxes.values() for text in cells.values() if PICTURE_MARKS.sub("", text).strip())
        pictures = sum(len(PICTURE_MARKS.findall(text)) for cells in boxes.values() for text in cells.values())
        if texts:
            notes.append(BOXES_NOTE.format(count=texts))
        if pictures:
            notes.append(PICTURES_NOTE.format(count=pictures))
        excluded = {sheet: layout.excluded(policy, screened) for sheet, layout in layouts.items() if any(layout.excluded(policy, screened))}
        maps, dropped = {}, 0
        if excluded:
            loose = {sheet: {cell: value for cell, value in cells.items()
                             if sheet not in excluded or (cell[0] not in excluded[sheet][0] and cell[1] not in excluded[sheet][1])}
                     for sheet, cells in loose.items()}
            loose = {sheet: cells for sheet, cells in loose.items() if cells}
            maps, dropped, _ = drop_hidden(document, excluded)
        hidden_summary = {}
        for sheet, layout in layouts.items():
            parts = []
            if layout.hidden_cols:
                parts.append(f"열 {describe_ranges(layout.hidden_cols, letters=True)}")
            if layout.hidden_rows:
                parts.append(f"행 {describe_ranges(layout.hidden_rows)}")
            if parts:
                hidden_summary[sheet] = " · ".join(parts)
        if hidden_summary:
            places = "; ".join(f"'{sheet}' {where}" for sheet, where in list(hidden_summary.items())[:5]) + (" 외" if len(hidden_summary) > 5 else "")
            if policy == "exclude":
                notes.append(f"숨긴 행·열을 결과에서 뺐습니다({places}, 값이 있던 칸 {dropped}개). 원문 대조의 원본 보기에서 볼 수 있고, "
                             "파싱 옵션 '숨긴 행·열: 포함'으로 다시 파싱하면 결과에 넣습니다.")
            else:
                notes.append(f"숨긴 행·열이 결과에 들어 있습니다({places}). 결과 표에는 숨김 표시가 없습니다.")
        folded = {sheet: len(layout.filtered_rows | layout.folded_rows) + len(layout.folded_cols)
                    for sheet, layout in layouts.items() if layout.filtered_rows or layout.folded_rows or layout.folded_cols}
        if folded and screened == "exclude":
            notes.append(f"필터·그룹 접기로 가려진 행·열 {sum(folded.values())}개는 파싱 설정(가려진 행·열: 빼기)에 따라 결과에서 뺐습니다.")
        elif folded:
            notes.append(f"필터·그룹 접기로 가려진 행·열 {sum(folded.values())}개는 저장할 때의 화면 상태라 데이터로 보고 결과에 넣었습니다.")
        evidence = {"kind": "xlsx", "hidden": policy, "hidden_sheets": hidden_summary, "hidden_dropped_cells": dropped}
        return loose, maps, notes, evidence

    def parse(self, path: Path, extension: str, options: dict | None = None) -> ParsedDocument:
        """options: xlsx_hidden(exclude·include) — 통합문서의 숨긴 행·열 정책."""
        # Set these before importing model libraries so their first initialization is offline.
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        try:
            from docling.datamodel.base_models import InputFormat
            from docling.document_converter import DocumentConverter
        except (ImportError, ModuleNotFoundError) as exc:
            raise ParserError("Docling이 설치되어 있지 않습니다. 선택 의존성을 설치한 뒤 다시 시도해 주세요.", code="parser_unavailable") from exc
        try:
            version = importlib.metadata.version("docling")
        except importlib.metadata.PackageNotFoundError:
            version = "unknown"
        if extension in OFFICE:
            self.check_office_archive(path)
        if extension == "PDF":
            if not self.settings.docling_artifacts or not self.settings.docling_artifacts.is_dir():
                raise ParserError("오프라인 Docling 모델 경로가 없습니다. 미리 준비된 모델 경로를 설정해 주세요.", code="parser_unavailable")
            ocr = ModelOcr(self.settings)
            count = _pdf_pages(path, RENDER_SCALE if ocr.configured else 1.0)
            missing = missing_files(self.settings.docling_artifacts)
            if missing:
                raise ParserError("PDF 모델 파일이 빠져 있거나 비어 있습니다: " + ", ".join(missing) +
                                  ". setup을 다시 실행해 주세요. huggingface.co가 막힌 PC는 다른 PC에서 만든 모델 ZIP을 setup --models <ZIP 경로> 로 설치합니다.", code="parser_unavailable")
            converter = self._pdf()
        else:
            fmt = {"DOCX": InputFormat.DOCX, "DOCM": InputFormat.DOCX, "PPTX": InputFormat.PPTX, "XLSX": InputFormat.XLSX, "XLSM": InputFormat.XLSX}[extension]
            format_options = {}
            if fmt == InputFormat.DOCX:
                from app.adapters.word_numbering import word_format_option
                format_options[fmt] = word_format_option()
            converter = DocumentConverter(allowed_formats=[fmt], format_options=format_options)
            if extension in WORKBOOKS:
                from app.xlsx_format import install_docling_display
                install_docling_display()
        policy = (options or {}).get("xlsx_hidden") or self.settings.xlsx_hidden
        policy = policy if policy in HIDDEN_POLICIES else DEFAULT_HIDDEN_POLICY
        warnings = []
        try:
            result = self._convert(converter, _word_source(path) if extension in ("DOCX", "DOCM") else path, extension)
            loose, maps, evidence = {}, None, None
            if extension in WORKBOOKS:
                loose, maps, notes, evidence = self._workbook(path, result.document, policy, (options or {}).get("xlsx_screened") or "include")
                warnings.extend(notes)
            else:
                blank_column_spans(result.document)
            if extension == "PPTX" and (options or {}).get("pptx_covered") != "include":
                removed = _drop_covered(result.document, covered_by_slide(path))
                if removed:
                    warnings.append("뒤에 그린 도형·그림에 가려 화면에 보이지 않는 글자를 결과에서 뺐습니다: " + "; ".join(
                        f"슬라이드 {number} '{text[:60]}'" for number, text in removed[:5]) + (" 외" if len(removed) > 5 else "")
                        + ". 예전 값·초안일 수 있으니 원본에서 확인하세요.")
                    evidence = {"kind": "pptx", "covered": [{"slide": number, "text": text} for number, text in removed]}
            if extension == "PDF" and (options or {}).get("pdf_covered") != "include":
                dropped = _drop_pdf_covered(result.document, covered_runs(path))
                warnings += [removed_warning(number, {"covered": "; ".join(texts)}) for number, texts in sorted(dropped.items())]
                if dropped:
                    evidence = {"kind": "pdf", "removed": {str(number): {"covered": "; ".join(texts)} for number, texts in dropped.items()}}
            markdown = result.document.export_to_markdown()
            # Image-only PDF exports may contain a placeholder comment but no text.
            visible_text = re.sub(r"<!--.*?-->|!\[[^\]]*\]\([^)]*\)", "", markdown, flags=re.DOTALL)
            if not visible_text.strip():
                # 글자 층이 없는 PDF(전체 스캔)와 그림만 있는 Office 문서. PDF는 아래에서 OCR 모델로 읽는다.
                markdown = ""
            locations, parts = [], None
            if markdown and extension in LOCATED:
                try:
                    parts = markdown_parts(result.document, markdown)
                    locations = markdown_locations(result.document, markdown, extension, parts, maps)
                except Exception as exc:
                    logger.warning("Source locations could not be exported (%s)", type(exc).__name__)
            if markdown or loose:
                markdown, locations, notes = self._structure(path, extension, result.document, markdown, locations, parts, loose,
                                                             (options or {}).get("pptx_notes") or "include",
                                                             (options or {}).get("docx_comments") or "include")
                warnings.extend(notes)
            if extension == "PDF":
                empty = sorted(set(range(1, count + 1)) - _pages_with_content(result.document))
                describe = wants_description(self.settings, options)
                read, described, repeated, truncated = {}, {}, [], set()
                if empty and ocr.configured:
                    read, found, repeated, truncated = ocr_pages(ocr, path, empty, describe)
                    empty = [number for number in empty if number not in read]
                    # 글자가 없는 쪽의 그림 설명(모델 생성)
                    described = {number: f"_(이 쪽에서 글자를 찾지 못함)_\n\n{description_block(summary)}" for number, summary in found.items()}
                figures, skipped = {}, 0
                if ocr.configured and markdown:
                    pictures = _big_pictures(result.document, set(read) | set(empty))
                    found, skipped = ocr_pictures(ocr, path, pictures, describe)
                    texts: dict[int, list[str]] = {}
                    for number, _, kind, value in found:
                        if kind == "describe":
                            if value:
                                texts.setdefault(number, []).append(description_block(value))
                            continue
                        if value.repeated:
                            repeated.append(number)
                        if value.truncated:
                            truncated.add(number)
                        if value.text.strip():
                            texts.setdefault(number, []).append(f"{PICTURE_LABEL}\n{value.text.strip()}")
                    figures = {number: "\n\n".join(parts) for number, parts in texts.items()}
                if not markdown and not read and not described:
                    if truncated:
                        raise ParserError(THINKING_ONLY, code="parse_failed")
                    message = ("PDF에서 글자를 찾지 못했습니다(OCR 모델로도 읽지 못함)." if ocr.configured
                               else f"PDF 텍스트 층에서 글자를 찾지 못했습니다. {MODEL_HELP}")
                    raise ParserError(message, code="no_text")
                from app.pdf_forms import form_lines
                forms = form_lines(path)
                extra = {**read, **described, **figures}
                for number, lines_ in forms.items():  # 양식 입력값: 값은 위젯에만 있다
                    block = "\n".join(lines_)
                    extra[number] = f"{extra[number]}\n\n{block}" if number in extra else block
                if forms:
                    warnings.append("PDF 양식 입력값(글 상자 값·체크 상태)을 쪽 끝 '[양식 입력값]'에 넣었습니다: "
                                    + ", ".join(map(str, sorted(forms))) + "쪽. 이름표는 위젯 옆 글자로 잡았으니 원본과 대조해 주세요.")
                if extra:
                    markdown, locations = _insert_pages(markdown, locations, extra)
                warnings += ocr.notes()
                if describe and not ocr.configured:
                    warnings.append(DESCRIPTION_UNAVAILABLE)
                if read:
                    warnings.append("OCR 모델로 읽은 PDF 쪽: " + ", ".join(map(str, sorted(read))) + f" ({ocr.name}). "
                                    + OCR_READ_WARNING.split(". ", 1)[1])
                if figures:
                    count = sum(text.count(PICTURE_LABEL) for text in figures.values())
                    warnings.append("OCR 모델로 읽은 PDF 그림이 있는 쪽: " + ", ".join(map(str, sorted(figures)))
                                    + f" (그림 {count}개, {ocr.name}). 쪽 끝에 '{PICTURE_LABEL}'로 덧붙였고 원본과 대조가 필요합니다.")
                if truncated:
                    warnings.append(TRUNCATED_WARNING + "PDF 쪽 " + ", ".join(map(str, sorted(truncated))))
                if skipped:
                    warnings.append(f"큰 그림 {skipped}개는 OCR 한도({MAX_PICTURES}개)를 넘어 읽지 않았습니다.")
                if repeated:
                    warnings.append(REPEAT_WARNING)  # 같은 쪽이 여러 번 들어가도 경고는 한 번
                if empty:
                    warnings.append("본문 글자나 표가 추출되지 않은 PDF 페이지: " + ", ".join(map(str, empty)))
            return ParsedDocument(markdown=markdown, parser="docling", parser_version=version,
                                  ocr_enabled=ocr.configured if extension == "PDF" else None,
                                  locations=locations, warnings=warnings, evidence=evidence)
        except ParserError:
            raise
        except Exception as exc:
            raise ParserError("Docling 처리에 실패했습니다. 파일과 오프라인 모델 준비 상태를 확인해 주세요.") from exc
