"""PDF 양식(AcroForm) 입력값: 글 상자 값과 체크박스·옵션 단추 상태.

양식 PDF는 글자 층에 이름표('Equipment serial', 'Approved')만 두고, 입력값과 선택 상태는 위젯(주석)에만 둔다.
글자 층만 읽으면 값이 통째로 빠지고 선택지 이름만 남는다. 이름표는 위젯 옆(글 상자는 왼쪽, 체크박스는 오른쪽)에 인쇄된 글자로 잡는다.
"""
from __future__ import annotations

import ctypes
import logging

logger = logging.getLogger(__name__)

FORM_LABEL = "[양식 입력값]"
_ROW_TOLERANCE = 6.0    # 같은 줄로 보는 위젯 가운데 높이 차(pt)
_LABEL_REACH = 160.0    # 체크박스 오른쪽 이름표를 찾는 폭(pt)
_HIDDEN_FLAG = 2        # 주석 플래그 Hidden


def _wide(function, *args) -> str:
    import pypdfium2.raw as raw
    size = function(*args, None, 0)
    if size <= 2:
        return ""
    buffer = ctypes.create_string_buffer(size)
    function(*args, ctypes.cast(buffer, ctypes.POINTER(raw.FPDF_WCHAR)), size)
    return buffer.raw[:size - 2].decode("utf-16-le", "replace")


def _label(textpage, left: float, bottom: float, right: float, top: float) -> str:
    if right <= left:
        return ""
    text = textpage.get_text_bounded(left=left, bottom=bottom, right=right, top=top)
    return " ".join(text.split())


def form_lines(path) -> dict[int, list[str]]:
    """{쪽: ['[양식 입력값]', 'Equipment serial: 000-8Q17', '☐ Approved · ☑ Hold', …]}. 양식이 없으면 {}."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw
    pages: dict[int, list[str]] = {}
    try:
        pdf = pdfium.PdfDocument(path)
    except pdfium.PdfiumError:
        return {}
    try:
        if not raw.FPDF_GetFormType(pdf.raw) and not _has_widgets(pdf):
            return {}
        pdf.init_forms()
        form = pdf.formenv.raw
        for index in range(len(pdf)):
            page = pdf[index]
            widgets = []
            try:
                for position in range(raw.FPDFPage_GetAnnotCount(page.raw)):
                    annot = raw.FPDFPage_GetAnnot(page.raw, position)
                    try:
                        if raw.FPDFAnnot_GetSubtype(annot) != raw.FPDF_ANNOT_WIDGET or raw.FPDFAnnot_GetFlags(annot) & _HIDDEN_FLAG:
                            continue
                        kind = raw.FPDFAnnot_GetFormFieldType(form, annot)
                        rect = raw.FS_RECTF()
                        if not raw.FPDFAnnot_GetRect(annot, rect):
                            continue
                        widgets.append({
                            "kind": kind, "name": _wide(raw.FPDFAnnot_GetFormFieldName, form, annot),
                            "value": _wide(raw.FPDFAnnot_GetFormFieldValue, form, annot),
                            "checked": bool(raw.FPDFAnnot_IsChecked(form, annot)),
                            "box": (min(rect.left, rect.right), min(rect.bottom, rect.top), max(rect.left, rect.right), max(rect.bottom, rect.top))})
                    finally:
                        raw.FPDFPage_CloseAnnot(annot)
                if widgets:
                    textpage = page.get_textpage()
                    try:
                        lines = _lines(widgets, textpage)
                    finally:
                        textpage.close()
                    if lines:
                        pages[index + 1] = [FORM_LABEL, *lines]
            finally:
                page.close()
    except Exception as exc:  # noqa: BLE001 — 양식 값은 보조 글자다. 못 읽으면 글자 층 결과만 남긴다
        logger.info("PDF form fields skipped (%s)", type(exc).__name__)
        return {}
    finally:
        pdf.close()
    return pages


def _has_widgets(pdf) -> bool:
    import pypdfium2.raw as raw
    for index in range(min(len(pdf), 50)):
        page = pdf[index]
        try:
            for position in range(raw.FPDFPage_GetAnnotCount(page.raw)):
                annot = raw.FPDFPage_GetAnnot(page.raw, position)
                try:
                    if raw.FPDFAnnot_GetSubtype(annot) == raw.FPDF_ANNOT_WIDGET:
                        return True
                finally:
                    raw.FPDFPage_CloseAnnot(annot)
        finally:
            page.close()
    return False


def _lines(widgets: list[dict], textpage) -> list[str]:
    import pypdfium2.raw as raw
    widgets.sort(key=lambda item: (-(item["box"][1] + item["box"][3]) / 2, item["box"][0]))
    rows: list[list[dict]] = []
    for widget in widgets:
        middle = (widget["box"][1] + widget["box"][3]) / 2
        if rows and abs((rows[-1][0]["box"][1] + rows[-1][0]["box"][3]) / 2 - middle) <= _ROW_TOLERANCE:
            rows[-1].append(widget)
        else:
            rows.append([widget])
    lines = []
    for row in rows:
        row.sort(key=lambda item: item["box"][0])
        marks, texts = [], []
        for position, widget in enumerate(row):
            left, bottom, right, top = widget["box"]
            if widget["kind"] in (raw.FPDF_FORMFIELD_CHECKBOX, raw.FPDF_FORMFIELD_RADIOBUTTON):
                reach = row[position + 1]["box"][0] - 1 if position + 1 < len(row) else right + _LABEL_REACH
                name = _label(textpage, right + 0.5, bottom - 2, min(reach, right + _LABEL_REACH), top + 2) or widget["name"]
                if widget["kind"] == raw.FPDF_FORMFIELD_CHECKBOX:
                    marks.append(f"{'☑' if widget['checked'] else '☐'} {name}")
                else:
                    marks.append(f"{'◉' if widget['checked'] else '○'} {name}")
            elif widget["kind"] in (raw.FPDF_FORMFIELD_TEXTFIELD, raw.FPDF_FORMFIELD_COMBOBOX, raw.FPDF_FORMFIELD_LISTBOX):
                before = row[position - 1]["box"][2] + 1 if position else 0
                name = _label(textpage, before, bottom - 2, left - 0.5, top + 2) or widget["name"]
                value = widget["value"].strip()
                texts.append(f"{name}: {value}" if value else f"{name}: (빈 칸)")
        if marks:
            lines.append(" · ".join(marks))
        lines.extend(texts)
    return lines
