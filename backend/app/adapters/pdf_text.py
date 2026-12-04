"""PDF 레이아웃·표 모델이 없을 때 쓰는 글자 층 파서(pypdfium2, 모델 없음).

고객사 PC(i5 10세대 · 16GB)에는 Docling PDF 모델을 넣지 않기로 했다(2026-11-25 보류). 그래도 디지털 PDF의 글자는 읽어야 하므로
PDF 글자 층을 쪽마다 줄 단위로 꺼낸다. 표는 칸 구조 없이 줄 글자로 나오고, 여러 단 문서는 읽는 순서가 섞일 수 있다.
이 한계는 항상 경고로 남긴다(파싱 성공이 품질 보증이 아니다). 글자 층이 없는 쪽은 OCR 모델이 연결되어 있으면 그 모델로 읽는다.
모델 파일이 준비되면 레지스트리가 Docling 경로로 돌아간다.
"""
import importlib.metadata
from pathlib import Path
import re

from app.adapters.base import ParsedDocument, ParserError
from app.adapters.docling import MAX_PICTURES, PICTURE_LABEL, PICTURE_SHARE, RENDER_SCALE, _pdf_pages, _render
from app.adapters.ocr import (DESCRIPTION_UNAVAILABLE, MODEL_HELP, OCR_READ_WARNING, REPEAT_WARNING, TRUNCATED_WARNING, ModelOcr,
                              description_block, wants_description)
from app.config import Settings
from app.models import ResultLocation
from app.ocr_model import THINKING_ONLY

PARSER = "pdf-text"
FALLBACK_WARNING = ("PDF 레이아웃·표 모델 없이 글자 층만 읽었습니다(pdf-text). 표는 칸 구조 없이 줄 글자로 나오고, "
                    "여러 단·글상자가 있는 쪽은 읽는 순서가 섞일 수 있습니다. 표·순서가 중요한 문서는 원본과 대조해 주세요.")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f￾￿]")
_GARBLED = re.compile(r"[-�]")
_MARK = re.compile(r"^(\s*)([#>|])")  # 줄 머리의 Markdown 기호는 글자로 남긴다(제목·인용·표로 오해하지 않게)
HIDDEN_LAYER_WARNING = "그림 위의 보이지 않는 글자 층에서 읽은 PDF 쪽: "


def clean(text: str) -> str:
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    lines = [_MARK.sub(r"\1\\\2", line.rstrip()) for line in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if not line.strip() and (not out or not out[-1].strip()):
            continue  # 빈 줄은 하나까지
        out.append(line)
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out)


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
    ocr = ModelOcr(settings)
    count = _pdf_pages(path, RENDER_SCALE if ocr.configured else 1.0)
    import pypdfium2.raw as pdfium_raw
    from app.pdf_forms import form_lines
    from app.pdf_layers import observe, visible_text
    pages: dict[int, str] = {}
    removed: dict[int, dict] = {}  # 쪽 → 화면에 보이지 않아 뺀 글자(CropBox 밖·가린 글자)
    pictures: dict[int, list[tuple[float, float, float, float]]] = {}  # 쪽 → 큰 그림 상자(왼쪽 위 기준, PDF 포인트)
    hidden: dict[int, list[dict]] = {}  # 쪽 → 그림 위의 보이지 않는 글자 묶음(화면 값으로 확인되지 않은 글자)
    bounds: dict[int, list[tuple[float, float, float, float]]] = {}  # 쪽 → 큰 그림의 PDF 좌표(왼쪽, 아래, 오른쪽, 위)
    picture_ocr: dict[int, list[dict]] = {}  # 쪽 → 그림마다 OCR 결과와 그 그림 상자(같은 그림의 숨은 층과 대조)
    try:
        with pdfium.PdfDocument(path) as pdf:
            for index in range(count):
                page = pdf[index]
                textpage = page.get_textpage()
                try:
                    layers = observe(page, textpage)
                    text, cut = visible_text(page, textpage, layers)
                    pages[index + 1] = clean(text)
                    if cut:
                        removed[index + 1] = cut
                    if layers.regions:
                        hidden[index + 1] = [region.as_dict() for region in layers.regions]
                    width, height = page.get_size()
                    for image in page.get_objects(filter=[pdfium_raw.FPDF_PAGEOBJ_IMAGE], max_depth=4):
                        left, bottom, right, top = image.get_bounds()
                        if (right - left) * (top - bottom) >= PICTURE_SHARE * width * height:
                            # 회전한 쪽은 렌더링 좌표와 맞지 않아 잘라 읽지 않는다(경고에는 센다).
                            box = (max(0, left), max(0, height - top), min(width, right), min(height, height - bottom))
                            pictures.setdefault(index + 1, []).append(box if not page.get_rotation() else (0, 0, 0, 0))
                            bounds.setdefault(index + 1, []).append((left, bottom, right, top))  # 같은 순서: PDF 좌표(숨은 층 묶음과 짝짓기)
                finally:
                    textpage.close()
                    page.close()
    except pdfium.PdfiumError as exc:
        raise ParserError("PDF의 글자 층을 읽을 수 없습니다.", code="format_unrecognized") from exc
    forms = form_lines(path)
    for number, lines_ in forms.items():  # 양식 입력값: 글자 층에는 이름표만 있고 값은 위젯에만 있다
        block = "\n".join(lines_)
        pages[number] = f"{pages.get(number, '').rstrip()}\n\n{block}" if (pages.get(number) or "").strip() else block
    broken = [number for number, text in pages.items() if text and garbled(text)]
    empty = [number for number, text in pages.items() if not text.strip()]
    read, repeated, truncated = {}, [], set()
    if empty and ocr.configured:
        for number, image in _render(path, empty):
            result = ocr.read(image)
            if result.repeated:
                repeated.append(number)
            if result.truncated:
                truncated.add(number)
            if result.text.strip():
                read[number] = result.text.strip()
        empty = [number for number in empty if number not in read]
    describe = wants_description(settings, options)
    described: dict[int, str] = {}  # 쪽 → 글자가 없는 쪽의 그림 설명(모델 생성)
    if describe and empty and ocr.configured:
        for number, image in _render(path, empty):
            summary = ocr.describe(image)
            if summary:
                described[number] = description_block(summary)
    # 글자가 있는 쪽의 큰 그림(현장 기록지·도장·도표 사진 등). 쪽 전체를 OCR한 쪽은 뺀다.
    pictures = {number: boxes for number, boxes in pictures.items() if number not in read and number not in empty}
    figures, skipped = {}, 0
    if pictures and ocr.configured:
        budget = MAX_PICTURES
        for number, image in _render(path, sorted(pictures)):
            texts = []
            for position, (left, top, right, bottom) in enumerate(pictures[number]):
                if budget <= 0 or right <= left:
                    skipped += 1
                    continue
                budget -= 1
                crop = image.crop((int(left * RENDER_SCALE), int(top * RENDER_SCALE), int(right * RENDER_SCALE), int(bottom * RENDER_SCALE)))
                result = ocr.read(crop)
                if result.repeated:
                    repeated.append(number)
                if result.truncated:
                    truncated.add(number)
                if result.text.strip():
                    texts.append(f"{PICTURE_LABEL}\n{result.text.strip()}")
                    picture_ocr.setdefault(number, []).append({"bbox": [round(v, 1) for v in bounds[number][position]], "text": result.text.strip()[:2000]})
                summary = ocr.describe(crop) if describe else ""
                if summary:
                    texts.append(description_block(summary))
            if texts:
                figures[number] = "\n\n".join(texts)
    if not any(text.strip() for text in pages.values()) and not read and not described:
        if truncated:
            raise ParserError(THINKING_ONLY, code="parse_failed")
        raise ParserError("PDF에서 글자를 찾지 못했습니다(OCR 모델로도 읽지 못함)." if ocr.configured
                          else f"PDF 글자 층에서 글자를 찾지 못했습니다. {MODEL_HELP}", code="no_text")
    lines: list[str] = []
    locations: list[ResultLocation] = []
    for number in range(1, count + 1):
        text = read.get(number) or pages.get(number, "")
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
    warnings += ocr.notes()
    if read:
        warnings.append("OCR 모델로 읽은 PDF 쪽: " + ", ".join(map(str, sorted(read))) + f" ({ocr.name}). "
                        + OCR_READ_WARNING.split(". ", 1)[1])
    if describe and not ocr.configured:
        warnings.append(DESCRIPTION_UNAVAILABLE)
    if figures and any(PICTURE_LABEL in text for text in figures.values()):
        found = sum(text.count(PICTURE_LABEL) for text in figures.values())
        warnings.append("OCR 모델로 읽은 PDF 그림이 있는 쪽: " + ", ".join(map(str, sorted(figures)))
                        + f" (그림 {found}개, {ocr.name}). 쪽 끝에 '{PICTURE_LABEL}'로 덧붙였고 원본과 대조가 필요합니다.")
    if truncated:
        warnings.append(TRUNCATED_WARNING + "PDF 쪽 " + ", ".join(map(str, sorted(truncated))))
    if skipped:
        warnings.append(f"큰 그림 {skipped}개는 OCR 한도({MAX_PICTURES}개)를 넘었거나 회전한 쪽에 있어 읽지 않았습니다.")
    if pictures and not ocr.configured:
        total = sum(len(boxes) for boxes in pictures.values())
        warnings.append("큰 그림이 있는 PDF 쪽: " + ", ".join(map(str, sorted(pictures)))
                        + f" (그림 {total}개). 그림 속 글자는 읽지 않았습니다(OCR 모델 미연결).")
    if repeated:
        warnings.append(REPEAT_WARNING)
    if hidden:
        warnings.append(HIDDEN_LAYER_WARNING + ", ".join(map(str, sorted(hidden)))
                        + ". 이 글자는 화면에 그려지지 않는 층(스캔 + OCR 층으로 보임)에서 읽어, 보이는 값과 같은지 확인되지 않았습니다. 숫자·단위는 원본 그림과 대조해 주세요.")
    if broken:
        warnings.append("글자 층이 깨져 보이는 PDF 쪽: " + ", ".join(map(str, broken))
                        + " (글꼴에 글자 대응표가 없음). 원본과 대조하고, 필요하면 OCR 모델로 다시 읽어야 합니다.")
    if empty:
        warnings.append("본문 글자가 추출되지 않은 PDF 페이지: " + ", ".join(map(str, empty)))
    if forms:
        warnings.append("PDF 양식 입력값(글 상자 값·체크 상태)을 쪽 끝 '[양식 입력값]'에 넣었습니다: " + ", ".join(map(str, sorted(forms)))
                        + "쪽. 글자 층에는 이름표만 있고 값은 양식 위젯에만 있습니다. 이름표는 위젯 옆 글자로 잡았으니 원본과 대조해 주세요.")
    for number, cut in sorted(removed.items()):
        parts = []
        if cut.get("covered"):
            parts.append(f"뒤에 그린 도형·그림에 가린 글자 '{cut['covered'][:80]}'")
        if cut.get("outside"):
            parts.append(f"쪽의 보이는 범위(CropBox) 밖 글자 '{cut['outside'][:80]}'")
        warnings.append(f"PDF {number}쪽: 화면에 보이지 않는 " + " · ".join(parts) + "을(를) 결과에서 뺐습니다(초안·가림 처리일 수 있음). 원본에서 확인하세요.")
    evidence = {"kind": "pdf", "pages": count, "hidden_layer_pages": sorted(hidden),
                "removed": {str(page): cut for page, cut in removed.items()}, "form_pages": sorted(forms),
                "hidden_regions": {str(page): regions for page, regions in hidden.items()},
                "picture_ocr": {str(page): items for page, items in picture_ocr.items()},
                "image_description": "on" if describe else "off"}
    return ParsedDocument(markdown="\n".join(lines), parser=PARSER, parser_version=f"pypdfium2 {version}",
                          ocr_enabled=ocr.configured, locations=locations, warnings=warnings, evidence=evidence)
