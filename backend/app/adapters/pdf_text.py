"""PDF 레이아웃·표 모델이 없을 때 쓰는 글자 층 파서(pypdfium2, 모델 없음).

PDF 글자 층을 글자 좌표로 읽는다(app/pdf_page.py). 괘선으로 그린 표와 글자가 놓인 자리로 열·행을 정할 수 있는 표(app/pdf_aligned.py)는 칸으로 읽는다.
여러 단 문서는 읽는 순서가 섞일 수 있어 늘 경고를 남긴다. 글자 층이 없는 쪽은 OCR 모델이 연결되어 있으면 그 모델로 읽는다.
"""
from dataclasses import replace
import importlib.metadata
from pathlib import Path
import re

from app.adapters.base import ParsedDocument, ParserError, struck_notes
from app.adapters.pdf_columns import numbered_columns
from app.adapters.docling import PICTURE_LABEL, _pdf_pages, ocr_pages, ocr_pictures
from app.adapters.ocr import (DESCRIPTION_UNAVAILABLE, MODEL_HELP, OCR_READ_WARNING, REPEAT_WARNING, TRUNCATED_WARNING, ModelOcr,
                              description_block, description_mode, wants_description)
from app.adapters.pdf_tables import Unsure, ask, look_again, unsure
from app.adapters.text import escape_cell
from app.config import Settings
from app.format_readers.shape_links import LINKS_LABEL
from app.models import ResultLocation
from app.notices import notice
from app.ocr_model import THINKING_ONLY
from app.parse_policy import chosen
from app.textnorm import MAIL_QUOTE

PARSER = "pdf-text"
FALLBACK_WARNING = notice("text-only", "PDF 레이아웃·표 모델 없이 글자 층만 읽었습니다(pdf-text). 표는 괘선과 글자가 놓인 자리로 칸을 나누고, "
                                        "정하지 못한 표는 자동 대조가 '표 구조' 의심점으로 알립니다. 여러 단·글상자가 있는 쪽은 읽는 순서가 섞일 수 있습니다. "
                                        "표·순서가 중요한 문서는 원본과 대조해 주세요.")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f￾￿]")
_GARBLED = re.compile(r"[-�]")
_MARK = re.compile(r"^(\s*)([#>|])")  # 줄 머리의 Markdown 기호는 글자로 남긴다(제목·인용·표로 오해하지 않게)
HIDDEN_LAYER_WARNING = "그림 위의 보이지 않는 글자 층에서 읽은 PDF 쪽: "


def clean(text: str, *, quoted: bool = False) -> str:
    """quoted: 메일 본문. 줄 머리의 >는 인용한 글이라 Markdown 인용으로 그대로 둔다."""
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    lines = [line if quoted and MAIL_QUOTE.match(line) else _MARK.sub(r"\1\\\2", line) for line in map(str.rstrip, text.split("\n"))]
    out: list[str] = []
    for line in lines:
        if not line.strip() and (not out or not out[-1].strip()):
            continue  # 빈 줄은 하나까지
        out.append(line)
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out)


def _table(rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(map(escape_cell, row)) + " |" for row in rows]
    lines.insert(1, "|" + " --- |" * len(rows[0]))
    return "\n".join(lines)


def garbled(text: str) -> bool:
    """글꼴에 유니코드 대응이 없어 글자 층이 사용자 정의 영역·대체 문자로 나온 쪽."""
    visible = [ch for ch in text if not ch.isspace()]
    return len(visible) >= 20 and len(_GARBLED.findall(text)) / len(visible) > 0.1


def parse_pdf_text(path: Path, settings: Settings, options: dict | None = None) -> ParsedDocument:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise ParserError("PDF를 읽을 구성 요소(pypdfium2)가 없습니다. setup을 --lite 없이 실행해 주세요.", code="parser_unavailable") from exc
    try:
        version = importlib.metadata.version("pypdfium2")
    except importlib.metadata.PackageNotFoundError:
        version = "unknown"
    ocr = ModelOcr(settings, options=options)
    count = _pdf_pages(path)
    from app.pdf_forms import form_lines
    from app.pdf_layers import big_pictures, blank_page, observe, removed_warning
    from app.pdf_links import page_links
    from app.pdf_model_grid import as_dict
    from app.pdf_page import READING, PageText, Table, continued_columns, read_page
    pages: dict[int, str] = {}
    blank: set[int] = set()  # 그려진 것이 없는 쪽: 놓친 글이 아니라 OCR에도 보내지 않는다
    reordered: list[int] = []
    linked: dict[int, str] = {}  # 쪽 → 상자와 화살표로 그린 도식의 연결
    tables: dict[int, list[Table]] = {}  # 쪽 → 칸으로 읽은 표
    read_tables = chosen(options, "pdf_tables") == "cells"
    aligned = chosen(options, "pdf_aligned_tables") == "cells"
    drawn: set[int] = set()  # 글의 일부가 글자가 아니라 그림으로 그려진 쪽
    asked: dict[int, list[Unsure]] = {}  # 쪽 → 글자가 놓인 자리로 칸을 정하지 못해 모델에 물을 표
    removed: dict[int, dict] = {}  # 쪽 → 화면에 보이지 않아 뺀 글자(CropBox 밖·가린 글자·투명하거나 바탕과 같은 색)
    pictures: dict[int, list[tuple[float, float, float, float]]] = {}  # 쪽 → 큰 그림 상자(왼쪽 위 기준, PDF 포인트)
    hidden: dict[int, list[dict]] = {}  # 쪽 → 그림 위의 보이지 않는 글자 묶음(화면 값으로 확인되지 않은 글자)
    bounds: dict[int, list[tuple[float, float, float, float]]] = {}  # 쪽 → 큰 그림의 PDF 좌표(왼쪽, 아래, 오른쪽, 위)
    picture_ocr: dict[int, list[dict]] = {}  # 쪽 → 그림마다 OCR 결과와 그 그림 상자(같은 그림의 숨은 층과 대조)

    def read_shown(page, textpage, layers, grids=None) -> tuple[PageText, bool]:
        columns = None if layers.regions else numbered_columns(page, textpage)
        shown = read_page(page, textpage, layers, keep_covered=chosen(options, "pdf_covered") == "include",
                          keep_outside=chosen(options, "pdf_cropped") == "include", keep_unseen=chosen(options, "pdf_unseen") == "include", tables=read_tables,
                          aligned=aligned, strikes=True, columns=columns, grids=grids, reading=READING)
        return shown, bool(columns and not shown.tables)

    def written(shown: PageText) -> str:
        return "\n\n".join(part for block in shown.blocks if (part := clean(block) if isinstance(block, str) else _table(block.rows)))

    try:
        with pdfium.PdfDocument(path) as pdf:
            for index in range(count):
                page = pdf[index]
                textpage = page.get_textpage()
                try:
                    layers = observe(page, textpage)
                    shown, moved = read_shown(page, textpage, layers)
                    if moved:
                        reordered.append(index + 1)
                    pages[index + 1] = written(shown)
                    if layers.drawn:
                        drawn.add(index + 1)
                    if ocr.configured and aligned and shown.doubts and not layers.drawn and not garbled(pages[index + 1]) and (found := unsure(page, shown)):
                        asked[index + 1] = found
                    if not pages[index + 1].strip() and blank_page(page):
                        blank.add(index + 1)
                    if found := page_links(shown):
                        linked[index + 1] = f"> {LINKS_LABEL} " + " / ".join(found)
                    if shown.tables:
                        tables[index + 1] = shown.tables
                    if shown.removed:
                        removed[index + 1] = shown.removed
                    if layers.regions:
                        hidden[index + 1] = [region.as_dict() for region in layers.regions]
                    width, height = page.get_size()
                    for left, bottom, right, top in big_pictures(page):
                        # 회전한 쪽은 렌더링 좌표와 맞지 않아 잘라 읽지 않는다(경고에는 센다).
                        box = (max(0, left), max(0, height - top), min(width, right), min(height, height - bottom))
                        pictures.setdefault(index + 1, []).append(box if not page.get_rotation() else (0, 0, 0, 0))
                        bounds.setdefault(index + 1, []).append((left, bottom, right, top))  # 같은 순서: PDF 좌표(숨은 층 묶음과 짝짓기)
                finally:
                    textpage.close()
                    page.close()
        modeled = {}  # 쪽 → 모델이 나눈 줄과 칸을 따른 표의 경계
        if grids := ask(ocr, path, asked) if asked else {}:
            with pdfium.PdfDocument(path) as pdf:
                for number in sorted(grids):
                    page = pdf[number - 1]
                    textpage = page.get_textpage()
                    try:
                        shown, _ = read_shown(page, textpage, observe(page, textpage), grids[number])
                    finally:
                        textpage.close()
                        page.close()
                    if used := [grid for grid in grids[number] if any(table.box == grid.box for table in shown.tables)]:
                        modeled[number], pages[number], tables[number] = used, written(shown), shown.tables
        looked = {}  # 쪽 → 확인하지 못한 표를 모델에 다시 물은 결과
        if ocr.configured and read_tables and aligned and chosen(options, "pdf_model_tables") == "ask":
            sure = [number for number in sorted(tables) if number not in drawn and number not in hidden and not garbled(pages[number])]
            again = look_again(ocr, path, sure, lambda page, textpage, grids: read_shown(page, textpage, observe(page, textpage), grids)[0], lambda table: _table(table.rows), modeled)
            looked = again.checks
            with pdfium.PdfDocument(path) as pdf:
                for number, grids in sorted(again.grids.items()):
                    page = pdf[number - 1]
                    textpage = page.get_textpage()
                    try:
                        modeled[number] = [*modeled.get(number, []), *grids]
                        shown, _ = read_shown(page, textpage, observe(page, textpage), modeled[number])
                        pages[number], tables[number] = written(shown), shown.tables
                    finally:
                        textpage.close()
                        page.close()
    except pdfium.PdfiumError as exc:
        raise ParserError("PDF의 글자 층을 읽을 수 없습니다.", code="format_unrecognized") from exc
    forms = form_lines(path)
    for number, lines_ in forms.items():  # 양식 입력값: 글자 층에는 이름표만 있고 값은 위젯에만 있다
        block = "\n".join(lines_)
        pages[number] = f"{pages.get(number, '').rstrip()}\n\n{block}" if (pages.get(number) or "").strip() else block
    broken = [number for number, text in pages.items() if text and (number in drawn or garbled(text))]
    empty = [number for number, text in pages.items() if not text.strip() and number not in blank]
    describe = wants_description(settings, options)
    read, repeated, truncated = {}, [], set()
    described: dict[int, str] = {}  # 쪽 → 글자가 없는 쪽의 그림 설명(모델 생성)
    if (empty or broken) and ocr.configured:
        read, found, repeated, truncated = ocr_pages(ocr, path, sorted({*empty, *broken}), describe)
        empty = [number for number in empty if number not in read]
        described = {number: description_block(summary) for number, summary in found.items()}
    garbled_read = [number for number in broken if number in read]
    broken = [number for number in broken if number not in read]
    # 글자가 있는 쪽의 큰 그림(현장 기록지·도장·도표 사진 등). 쪽 전체를 OCR한 쪽은 뺀다.
    pictures = {number: boxes for number, boxes in pictures.items() if number not in read and number not in empty}
    figures, skipped = {}, 0
    if pictures and ocr.configured:
        found, skipped = ocr_pictures(ocr, path, pictures, describe)
        texts: dict[int, list[str]] = {}
        for number, position, kind, value in found:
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
                picture_ocr.setdefault(number, []).append({"bbox": [round(v, 1) for v in bounds[number][position]], "text": value.text.strip()[:2000]})
            if value.links:
                texts.setdefault(number, []).append(description_block(value.links))
        figures = {number: "\n\n".join(parts) for number, parts in texts.items()}
    if not any(text.strip() for text in pages.values()) and not read and not described:
        if truncated:
            raise ParserError(THINKING_ONLY, code="parse_failed")
        if ocr.unread:
            raise ParserError(ocr.unread[-1][1], code="parse_failed")
        if any("unseen" in cut for cut in removed.values()):        # 스캔 그림이 빠지고 글자 층만 남은 파일일 수 있다
            kept = parse_pdf_text(path, settings, {**(options or {}), "pdf_unseen": "include"})
            return replace(kept, warnings=[notice("hidden-layer", "화면에 보이는 글자가 하나도 없는 PDF입니다. 저장된 글자는 모두 투명하거나 바탕과 같은 색이고, 다른 글이 없어 빼지 않고 넣었습니다. "
                                                  "원본 화면에서 확인할 수 없는 글이니 쓰기 전에 문서의 출처를 확인하세요."), *kept.warnings], evidence={**(kept.evidence or {}), "unseen_kept": True})
        raise ParserError("PDF에서 글자를 찾지 못했습니다(OCR 모델로도 읽지 못함)." if ocr.configured
                          else f"PDF 글자 층에서 글자를 찾지 못했습니다. {MODEL_HELP}", code="no_text")
    lines: list[str] = []
    locations: list[ResultLocation] = []
    for number in range(1, count + 1):
        text = read.get(number) or pages.get(number, "")
        if number in linked and number not in read:
            text = f"{text}\n\n{linked[number]}"
        if number in figures:
            text = f"{text}\n\n{figures[number]}" if text.strip() else figures[number]
        if number in described:
            text = f"{text}\n\n{described[number]}" if text.strip() else f"_(이 쪽에서 글자를 찾지 못함)_\n\n{described[number]}"
        if not text.strip():
            continue
        if lines:
            lines.append("")
        start = len(lines) + 1
        lines.extend(text.split("\n"))
        locations.append(ResultLocation(start_line=start, end_line=len(lines), page=number))
    warnings = [FALLBACK_WARNING]
    for number in sorted(tables):
        columns = continued_columns(tables[number - 1][-1], tables[number][0]) if number - 1 in tables else []
        if columns:
            warnings.append(notice("table-split", f"PDF {number}쪽 첫 표는 {number - 1}쪽 표에서 이어지는 표로 보이고, 첫 행의 "
                                   + ", ".join(f"'{name}'" if name else f"{at + 1}번째" for at, name in columns)
                                   + " 칸이 비어 있습니다. 앞 쪽에서 병합한 칸이 이어진 것일 수 있으니 원본에서 확인하세요."))
    if modeled:
        warnings.append(notice("table-model", "글자가 놓인 자리로 칸을 정할 수 없거나 쪽 그림과 맞지 않아 OCR 모델이 줄과 칸을 나눈 표가 있는 PDF 쪽: " + ", ".join(map(str, sorted(modeled)))
                               + f" (표 {sum(map(len, modeled.values()))}개, {ocr.judge_name}). 글자는 PDF에 저장된 것이고, 모델이 읽은 글과 칸마다 맞는 표만 따랐습니다."))
    if reordered:
        warnings.append(notice("other", "문단 번호와 글자 위치를 따라 왼쪽 단부터 읽은 PDF 쪽: " + ", ".join(map(str, reordered))))
    warnings += struck_notes("\n".join(text for number, text in pages.items() if number not in read))
    warnings += [*ocr.notes(), *ocr.unread_notes("PDF 쪽")]
    if read:
        warnings.append(notice("ocr-read", "OCR 모델로 읽은 PDF 쪽: " + ", ".join(map(str, sorted(read))) + f" ({ocr.name}). "
                        + (f"이 중 {', '.join(map(str, garbled_read))}쪽은 글자 층이 깨져 있어(글꼴에 글자 대응표가 없거나 글의 일부가 그림으로 그려짐) 쪽 그림을 읽은 글로 바꿨습니다. "
                           if garbled_read else "") + OCR_READ_WARNING.split(". ", 1)[1]))
    if describe and not ocr.configured:
        warnings.append(DESCRIPTION_UNAVAILABLE)
    if figures and any(PICTURE_LABEL in text for text in figures.values()):
        found = sum(text.count(PICTURE_LABEL) for text in figures.values())
        warnings.append(notice("ocr-read", "OCR 모델로 읽은 PDF 그림이 있는 쪽: " + ", ".join(map(str, sorted(figures)))
                        + f" (그림 {found}개, {ocr.name}). 쪽 끝에 '{PICTURE_LABEL}'로 덧붙였고 원본과 대조가 필요합니다."))
    if truncated:
        warnings.append(notice("ocr-cut", TRUNCATED_WARNING + "PDF 쪽 " + ", ".join(map(str, sorted(truncated)))))
    if skipped:
        warnings.append(notice("ocr-limit", f"회전한 쪽의 큰 그림 {skipped}개는 읽지 않았습니다."))
    if pictures and not ocr.configured:
        total = sum(len(boxes) for boxes in pictures.values())
        warnings.append(notice("pic-skip", "큰 그림이 있는 PDF 쪽: " + ", ".join(map(str, sorted(pictures)))
                        + f" (그림 {total}개). 그림 속 글자는 읽지 않았습니다(OCR 모델 미연결)."))
    if repeated:
        warnings.append(REPEAT_WARNING)
    if hidden:
        warnings.append(notice("hidden-layer", HIDDEN_LAYER_WARNING + ", ".join(map(str, sorted(hidden)))
                        + ". 이 글자는 화면에 그려지지 않는 층(스캔 + OCR 층으로 보임)에서 읽어, 보이는 값과 같은지 확인되지 않았습니다. 숫자·단위는 원본 그림과 대조해 주세요."))
    if missing := [number for number in broken if number in drawn]:
        warnings.append(notice("text-drawn", "글의 일부(숫자·영문이 흔함)가 글자가 아니라 그림으로 그려진 PDF 쪽: " + ", ".join(map(str, missing))
                        + " (글자 층에 없어 결과에서 빠졌습니다). OCR 모델을 연결해 다시 파싱하거나, 원본 문서에서 PDF로 바로 저장한 파일을 쓰세요."))
    if broken := [number for number in broken if number not in drawn]:
        warnings.append(notice("text-broken", "글자 층이 깨져 보이는 PDF 쪽: " + ", ".join(map(str, broken))
                        + " (글꼴에 글자 대응표가 없음). 원본과 대조하고, 필요하면 OCR 모델로 다시 읽어야 합니다."))
    if empty:
        warnings.append(notice("empty-pg", "본문 글자가 추출되지 않은 PDF 페이지: " + ", ".join(map(str, empty))))
    if forms:
        warnings.append(notice("other", "PDF 양식 입력값(글 상자 값·체크 상태)을 쪽 끝 '[양식 입력값]'에 넣었습니다: " + ", ".join(map(str, sorted(forms)))
                        + "쪽. 글자 층에는 이름표만 있고 값은 양식 위젯에만 있습니다. 이름표는 위젯 옆 글자로 잡았으니 원본과 대조해 주세요."))
    warnings += [removed_warning(number, cut) for number, cut in sorted(removed.items())]
    evidence = {"kind": "pdf", "reading": READING, "pages": count, "hidden_layer_pages": sorted(hidden), "reordered_pages": reordered,
                "removed": {str(page): cut for page, cut in removed.items()}, "form_pages": sorted(forms), **({"blank_pages": sorted(blank)} if blank else {}),
                "hidden_regions": {str(page): regions for page, regions in hidden.items()},
                "picture_ocr": {str(page): items for page, items in picture_ocr.items()}, "garbled_read": garbled_read,
                **({"tables": {str(page): len(found) for page, found in tables.items()}} if read_tables else {}),
                **({"model_tables": {str(page): [as_dict(grid) for grid in found] for page, found in modeled.items()}} if modeled else {}),
                **({"model_checks": {str(page): found for page, found in sorted(looked.items())}} if looked else {}),
                "image_description": description_mode(settings, options), **ocr.timing_evidence()}
    return ParsedDocument(markdown="\n".join(lines), parser=PARSER, parser_version=f"pypdfium2 {version}",
                          ocr_enabled=ocr.configured, locations=locations, warnings=warnings, evidence=evidence)
