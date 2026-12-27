"""원본 파일의 글자를 파서와 별개로 직접 읽는다(원문 대조·자동 대조·작업 에이전트의 원본 읽기).

파싱 결과가 원본과 맞는지 보려면 파서를 거치지 않은 두 번째 증인이 필요하다.
- PDF: 쪽마다 글자 층(pypdfium2). 글자 층이 없는 쪽(스캔·그림)은 사람이 봐야 한다.
- DOCX: 본문 순서의 문단·표 행·글상자, 머리말·꼬리말, 각주·미주(word/*.xml 직접). 기호 글꼴·첨자는
  사본 보정(fidelity/prepare.py)과 같은 기준으로 유니코드로 읽고, 숨김 서식 글자는 뺀다(화면에 보이는 글자).
- PPTX: 슬라이드 순서(숨긴 슬라이드 포함)마다 도형 순서의 글자·표 행, 발표자 메모.
- XLSX·XLSM: 시트마다 저장된 셀 값(수식은 마지막 계산 값)과 셀 주소. 표기 후보(정수·백분율·날짜)를 함께 둔다.
- TXT·MD·LOG: 같은 인코딩 판별로 읽은 원본 줄. CSV: 행마다 칸.
- HTM·HTML·MHT: 표준 라이브러리 HTML 해석으로 화면에 보이는 글자(블록·표 행). 숨긴 요소(hidden·인라인 display:none)는 뺀다.
- ZIP: 안에 든 파일의 이름과 크기.
- EML·MSG: 주요 헤더, 글 본문, 첨부 이름. MSG는 파서와 같은 속성 스트림을 읽는다.
- 이미지·SVG와 그 밖의 형식: 읽을 글자 층이 없다 → 사람이 원문 대조 화면에서 본다.
한계: 화면 배치(여러 단·글상자 위치)와 그림 속 글자는 알 수 없다. 스타일에서 상속한 글자색은 보지 않는다.
"""
from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, time
from html.parser import HTMLParser
import io
from pathlib import Path
import re
import tempfile
import zipfile

from app.adapters.base import ParserError
from app.adapters.office_comments import sheet_comments, slide_comments
from app.fidelity.probe import Inventory, _Docx
from app.format_readers.drawing_text import diagram_reader, paragraph_text
from app.format_readers.html_flow import HIDDEN_STYLE, open_markup
from app.format_readers.ooxml import main_part, q, read_part, read_rels, typed_target
from app.format_readers.slide_flow import open_slide
from app.format_readers.word_flow import RunStyles, cell_merge, read_flow, read_styles, row_cells, table_rows
from app.formats import IMAGE_FORMATS, MODERN, TEXT_FORMATS
from app.legacy_office import modern_copy
from app.parse_policy import chosen as policy_value
from app.pptx_layers import chart_lines, covered_shapes, not_drawn
from app.textnorm import MAIL_QUOTE, without_page_number
from app.xlsx_layout import DEFAULT_HIDDEN_POLICY

MAX_CHARS = 4_000_000      # 한 문서에서 읽는 원본 글자 상한(넘으면 truncated)
MAX_PAGES = 5000
MAX_ROWS = 200_000          # 통합문서 전체 행 상한
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f￾￿]")
_CUT = {"covered": "가린 글자", "unseen": "투명하거나 바탕과 같은 색"}
_GARBLED = re.compile("[-�]")


class SourceUnavailable(Exception):
    """원본 글자를 읽을 수 없거나(구성 요소 없음·손상) 읽을 글자 층이 없는 형식."""


@dataclass
class SourceLine:
    text: str
    ref: str                      # 사람이 읽는 위치: '3쪽 12줄', '문단 4', '표 2 · 3행', '5행', '메모'
    row: int | None = None        # XLSX·CSV 원본 행 번호
    cells: list[dict] | None = None  # XLSX·CSV: [{'cell': 'B5', 'value': '0.5', 'alts': ['50%']}]
    furniture: bool | None = None  # 파서가 본문에서 빼는 줄(PPTX 꼬리말·날짜·슬라이드 번호 자리표시자)
    columns: list[str] | None = None  # 글 문서의 표 행(DOCX·PPTX·HTML 표, 메일 헤더·첨부 목록): 칸마다 글. text는 ' | '로 이은 것
    list_columns: dict[int, list[tuple[bool, str]]] | None = None


@dataclass
class SourceUnit:
    key: str                      # 'p3'(PDF 쪽·PPTX 슬라이드), 'sheet:<이름>', 'body', 'headers', 'notes'
    label: str
    page: int | None = None       # PDF 쪽·PPTX 슬라이드 번호(파싱 결과 위치의 page와 같은 뜻)
    sheet: str | None = None
    kind: str = "text"            # text | scan(글자 층 없음) | garbled(글자 층 깨짐) | empty | hidden | hidden_text(그림 위 숨은 글자 층)
    note: str = ""
    lines: list[SourceLine] = field(default_factory=list)
    # PDF: 그림 위의 보이지 않는 글자 묶음(pdf_layers.HiddenRegion.as_dict). 화면에 보이는 값으로 확인되지 않은 글자다.
    regions: list[dict] = field(default_factory=list)
    # PDF: 표로 보이지만 칸을 정하지 못한 자리(pdf_aligned.Doubt). bbox는 글이 놓인 방향의 쪽 좌표(왼쪽, 위, 오른쪽, 아래).
    layout: list[dict] = field(default_factory=list)
    # XLSX·XLSM 차트(kind='chart'): 계열마다 참조 셀의 저장 값과 차트에 저장된 표시값(numCache). 대조는 verify가 한다.
    chart: dict | None = None
    # XLSX·XLSM: 실행 정책으로 결과에서 뺀 숨긴 열(1부터). 결과 표의 칸 위치는 이 열들만큼 앞당겨진다.
    skipped_cols: list[int] = field(default_factory=list)
    # PDF: 글자가 아니라 작은 그림·도형으로 그려 넣은 글의 수(pdf_layers). 글자 층에 없어 결과에서도 빠진다.
    drawn: int = 0
    # PDF: 쪽 넓이의 10% 이상인 그림 수(파서가 OCR 대상으로 고르는 기준과 같음). 그림 속 글자는 글자 층에 없다.
    pictures: int = 0
    # XLSX·XLSM: 칸 안 그림이 든 칸 주소. 저장된 #VALUE! 대신 그림만 보이는 칸이라 글자로는 대조하지 않는다.
    cell_pictures: list[str] = field(default_factory=list)

    @property
    def chars(self) -> int:
        return sum(len(line.text) for line in self.lines)


@dataclass
class SourceText:
    format: str
    method: str
    units: list[SourceUnit]
    notes: list[str] = field(default_factory=list)
    truncated: bool = False
    # CSV: 원본 레코드의 모든 칸(빈 칸 포함, 줄바꿈 그대로)과 읽은 계약(인코딩·구분자). 주소별 양방향 대조에 쓴다.
    records: list[list[str]] | None = None
    dialect: dict | None = None
    # 대조 기준의 계통(source_layer): pdf_text_layer · ooxml_xml · xlsx_values · text · csv_records · html_dom · msg_properties
    layer: str = ""
    # 원본에 있지만 대조 기준으로 읽지 못한 부분(예: 압축 RTF로만 저장된 메일 본문). 있으면 판정 불가.
    unread: list[str] = field(default_factory=list)
    # 원본 파일. 다른 근거로 다시 보는 검증기(app/witness)가 연다.
    origin: Path | None = None

    def unit(self, key: str) -> SourceUnit | None:
        return next((unit for unit in self.units if unit.key == key), None)

    def index(self) -> dict:
        return {"format": self.format, "method": self.method, "notes": self.notes, "truncated": self.truncated,
                "units": [{"key": u.key, "label": u.label, "page": u.page, "sheet": u.sheet, "kind": u.kind, "note": u.note,
                           "chars": u.chars, "lines": len(u.lines)} for u in self.units]}

    def unit_dict(self, unit: SourceUnit) -> dict:
        return {"key": unit.key, "label": unit.label, "page": unit.page, "sheet": unit.sheet, "kind": unit.kind,
                "note": unit.note, "chars": unit.chars, "lines": [_line_dict(line) for line in unit.lines],
                **({"hidden_regions": unit.regions} if unit.regions else {}), **({"chart": unit.chart} if unit.chart else {})}

    def find(self, needle: str, limit: int = 50) -> list[dict]:
        key = _fold(needle).casefold()
        hits = []
        if not key.strip():
            return hits
        for unit in self.units:
            for line in unit.lines:
                if key in _fold(line.text).casefold():
                    hits.append({"unit": unit.key, "label": unit.label, "page": unit.page, "sheet": unit.sheet,
                                 "ref": line.ref, "row": line.row, "text": line.text})
                    if len(hits) >= limit:
                        return hits
        return hits


def _line_dict(line: SourceLine) -> dict:
    data = asdict(line)
    data.pop("list_columns", None)
    return {key: value for key, value in data.items() if value is not None}


_FOLD = str.maketrans({" ": " ", "　": " ", " ": " ", " ": " "})


def _fold(text: str) -> str:
    return text.translate(_FOLD)


def _clean(text: str) -> str:
    return _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


class _Budget:
    def __init__(self):
        self.chars = 0
        self.truncated = False

    def take(self, text: str) -> bool:
        if self.truncated:
            return False
        self.chars += len(text)
        if self.chars > MAX_CHARS:
            self.truncated = True
            return False
        return True


# ---------------------------------------------------------------- PDF

def _pdf(path, budget: _Budget, policies: dict | None = None, modeled: dict | None = None, reading: int = 1) -> SourceText:
    """modeled: 그 실행에서 모델이 줄과 칸을 나눈 표의 경계(쪽 → pdf_model_grid.as_dict). 파서와 같은 경계로 읽는다."""
    policies, modeled = policies or {}, modeled or {}
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise SourceUnavailable("PDF 글자 층을 읽을 구성 요소(pypdfium2)가 없습니다. setup을 --lite 없이 실행해 주세요.") from exc
    from app.pdf_forms import form_lines
    from app.pdf_layers import PDFIUM, big_pictures, blank_page, observe
    from app.pdf_model_grid import from_dict
    from app.pdf_page import read_page
    units: list[SourceUnit] = []
    notes: list[str] = []
    try:
        with PDFIUM:
            forms = form_lines(path)
        with PDFIUM, pdfium.PdfDocument(path) as pdf:
            count = len(pdf)
            if count > MAX_PAGES:
                notes.append(f"쪽이 {count:,}개라 앞 {MAX_PAGES:,}쪽만 읽었습니다.")
                budget.truncated = True
            for index in range(min(count, MAX_PAGES)):
                page = pdf[index]
                textpage = page.get_textpage()
                try:
                    layers = observe(page, textpage)
                    shown = read_page(page, textpage, layers, keep_covered=policies.get("pdf_covered") == "include",
                                      keep_outside=policies.get("pdf_cropped") == "include", keep_unseen=policies.get("pdf_unseen") == "include",
                                      tables=policies.get("pdf_tables", "cells") == "cells",
                                      aligned=policies.get("pdf_aligned_tables", "cells") == "cells",  # 파서와 같은 기준
                                      grids=[grid for item in modeled.get(str(index + 1)) or [] if (grid := from_dict(item))],
                                      reading=reading)
                    cut, text = shown.removed, _clean(shown.text)
                    big = len(big_pictures(page))
                    blank = not text.strip() and blank_page(page)
                finally:
                    textpage.close()
                    page.close()
                number = index + 1
                unit = SourceUnit(key=f"p{number}", label=f"{number}쪽", page=number, pictures=big)
                if cut:
                    unit.note = "화면에 보이지 않는 글자(" + ", ".join(
                        f"{_CUT.get(reason, 'CropBox 밖')} '{value[:40]}'" for reason, value in cut.items()) + ")는 대조에서 뺌"
                unit.regions = [region.as_dict() for region in layers.regions]
                if layers.all_unseen and not unit.regions and policies.get("pdf_unseen") == "include" and layers.unseen_objects:
                    unit.regions = [layers.unseen_region().as_dict()]
                unit.layout = [{"kind": doubt.kind, "text": _clean(doubt.text), "rows": doubt.rows, "ready": doubt.ready,
                                "bbox": [round(value, 1) for value in doubt.box]} for doubt in shown.doubts]
                visible = [ch for ch in text if not ch.isspace()]
                if not visible and blank:
                    unit.note = "그려진 것이 없는 빈 쪽"
                elif not visible:
                    unit.kind, unit.note = "scan", "글자 층 없음(스캔·그림 쪽): 결과 글자가 있다면 OCR 모델이 읽은 것이라 사람이 원본과 대조해야 합니다."
                elif len(visible) >= 20 and len(_GARBLED.findall(text)) / len(visible) > 0.1:
                    unit.kind, unit.note = "garbled", "글자 층이 깨져 있음(글꼴의 유니코드 대응 없음): 자동 대조를 믿을 수 없어 사람이 봐야 합니다."
                elif layers.drawn:
                    unit.kind, unit.drawn, unit.note = "garbled", layers.drawn, "숫자·영문 등 일부 글이 글자가 아니라 그림으로 그려져 글자 층에 없음: 사람이 봐야 합니다."
                elif layers.all_unseen and unit.regions and not layers.regions:
                    unit.kind, unit.note = "hidden_text", "화면에 보이는 글자가 하나도 없는 쪽: 투명하거나 바탕과 같은 색으로 저장된 글자만 있어 화면으로 확인되지 않습니다."
                elif layers.hidden_page:
                    unit.kind, unit.note = "hidden_text", ("그림 위의 보이지 않는 글자 층(스캔 + OCR 층으로 보임): 파서와 대조가 같은 숨은 층을 읽어 "
                                                           "화면에 보이는 값과 같은지 확인되지 않습니다.")
                if unit.kind != "scan":
                    line_no = table_no = 0
                    for block in shown.blocks:
                        if isinstance(block, str):
                            for line in _clean(block).split("\n"):
                                line_no += 1
                                if line.strip() and budget.take(line):
                                    unit.lines.append(SourceLine(text=line.rstrip(), ref=f"{number}쪽 {line_no}줄"))
                            continue
                        table_no += 1
                        for row_no, row in enumerate(block.rows, 1):
                            columns = [_clean(cell) for cell in row]
                            if any(columns) and budget.take("".join(columns)):
                                unit.lines.append(SourceLine(text=" | ".join(columns), ref=f"{number}쪽 표 {table_no} · {row_no}행", columns=columns))
                for line in forms.get(number, [])[1:]:  # 양식 입력값(파서와 같은 읽기)
                    if budget.take(line):
                        unit.lines.append(SourceLine(text=line, ref=f"{number}쪽 양식"))
                if forms.get(number) and unit.kind == "scan":
                    unit.kind, unit.note = "text", "글자 층 없음 · 양식 입력값만 대조"
                units.append(unit)
                if budget.truncated:
                    break
    except pdfium.PdfiumError as exc:
        raise SourceUnavailable("PDF의 글자 층을 열 수 없습니다(암호·손상).") from exc
    return SourceText("PDF", "PDF 글자 층(pypdfium2)", units, notes, budget.truncated, layer="pdf_text_layer")


# ---------------------------------------------------------------- DOCX

class _DocxLines(_Docx):
    """fidelity 인벤토리의 DOCX 읽기(기호 글꼴·첨자 변환, 숨김 글자 제외)를 그대로 쓰고 문단·표 행을 줄로 남긴다."""

    def __init__(self, archive: zipfile.ZipFile, part: str, lines: list[SourceLine], budget: _Budget, styles: RunStyles, prefix: str = "",
                 policies: dict | None = None):
        super().__init__(archive, Inventory("DOCX"), part)
        self.lines, self.budget, self.prefix = lines, budget, prefix
        self.keep_hidden = (policies or {}).get("docx_hidden_text") == "include"
        self.styles = styles

    def emit(self, text: str, ref: str, columns: list[str] | None = None, lists: dict[int, list[tuple[bool, str]]] | None = None) -> None:
        text = _clean(text).strip("\n")
        if text.strip() and self.budget.take(text):
            self.lines.append(SourceLine(text=text, ref=ref, columns=[_clean(c) for c in columns] if columns is not None else None,
                                         list_columns=lists or None))

    def paragraph(self, el, st):
        if st.get("inside"):
            return super().paragraph(el, st)
        out: list[str] = []
        super().paragraph(el, {**st, "out": out, "prefix": self.prefix})
        self.emit("".join(out), f"{self.prefix}문단 {self.paragraphs}")

    def table(self, el, st):
        if st.get("inside"):
            # 표 안의 표: 바깥 칸 글자에 이어 붙인다.
            for tr in table_rows(el):
                for _, _, tc in row_cells(tr):
                    for child in tc:
                        self.walk(child, st)
            return
        self.tables += 1
        name = f"{self.prefix}표 {self.tables}"
        above: dict[int, str] = {}  # 격자 열 → 세로 병합을 시작한 칸의 글(파서처럼 이어지는 행마다 반복)
        for row_index, tr in enumerate(table_rows(el), start=1):
            cells = []
            lists = {}
            for column, _, tc in row_cells(tr):
                merge = cell_merge(tc)
                out: list[str] = []
                for child in tc:
                    self.walk(child, {**st, "inside": True, "loc": f"{name} {row_index}행", "out": out})
                value = " ".join(t.strip() for t in out if t.strip())
                listed = [self.styles.numbered(p) for p in tc.findall(q("w", "p"))]
                if len(out) == len(listed) and any(listed):
                    lists[len(cells)] = [(number, _clean(t)) for number, t in zip(listed, out)]
                if merge == "continue" and not value:
                    value = above.get(column, "")
                elif merge:
                    above[column] = value
                else:
                    above.pop(column, None)
                cells.append(value)
            if any(cells):
                self.emit(" | ".join(cells), f"{name} · {row_index}행", cells, lists)

    def textbox(self, el, st):
        loc = f"{st.get('loc') or self.prefix + '본문'} 글상자"
        out: list[str] = []
        for child in el:
            self.walk(child, {**st, "inside": True, "textbox": True, "loc": loc, "out": out, "para": None})
        for text in out:
            self.emit(text, loc)

    def blip(self, el, st):  # 그림 속 글자는 원본 글자 층이 아니다(OCR 대상)
        return None

    def vml_image(self, el, st):
        return None


def _docx(path, budget: _Budget, policies: dict | None = None) -> SourceText:
    """policies: 그 실행의 숨김 글자·변경 추적·메모 설정(파서와 같은 값)."""
    policies = policies or {}
    units: list[SourceUnit] = []
    with zipfile.ZipFile(path) as archive:
        part = main_part(archive, set(archive.namelist())) or "word/document.xml"
        styles, tracked = read_styles(archive), policy_value(policies, "docx_changes")

        def flow(name: str | None):
            return read_flow(archive, name, styles, tracked=tracked)[0] if name else None

        root = flow(part)
        body = root.find(q("w", "body")) if root is not None else None
        if body is None:
            raise SourceUnavailable("DOCX 본문(word/document.xml)을 읽을 수 없습니다.")
        main = SourceUnit(key="body", label="본문")
        reader = _DocxLines(archive, part, main.lines, budget, styles, policies=policies)
        reader.walk(body, {})
        units.append(main)
        sections = SourceUnit(key="headers", label="머리말·꼬리말")
        seen: set[str] = set()
        for tag, label in (("headerReference", "머리말"), ("footerReference", "꼬리말")):
            for ref in body.iter(q("w", tag)):
                target = reader.rels.get(ref.get(q("r", "id")))
                if not target or target in seen:
                    continue
                seen.add(target)
                section = flow(target)
                if section is not None:
                    _DocxLines(archive, target, sections.lines, budget, styles, prefix=f"{label} ", policies=policies).walk(section, {})
        # 머리말은 쪽마다 같은 글이 여럿(첫 쪽·짝수 쪽) 있을 수 있다. 같은 글은 한 번만.
        unique: dict[str, SourceLine] = {}
        for line in sections.lines:
            if text := without_page_number(line.text):
                unique.setdefault(text, replace(line, text=text))
        sections.lines = list(unique.values())
        if sections.lines:
            units.append(sections)
        notes = SourceUnit(key="notes", label="각주·미주")
        for kind, label in (("footnote", "각주"), ("endnote", "미주")):
            numbers: dict[str, int] = {}
            for ref in body.iter(q("w", f"{kind}Reference")):
                numbers.setdefault(ref.get(q("w", "id")) or "", len(numbers) + 1)
            target = typed_target(archive, part, f"{kind}s")
            holder = flow(target) if numbers else None
            for note in holder.findall(q("w", kind)) if holder is not None else ():
                number = numbers.get(note.get(q("w", "id")) or "")
                if number is None or note.get(q("w", "type")) in ("separator", "continuationSeparator", "continuationNotice"):
                    continue
                _DocxLines(archive, target, notes.lines, budget, styles, prefix=f"{label} {number} ", policies=policies).walk(note, {})
        if notes.lines:
            units.append(notes)
        comments = SourceUnit(key="comments", label="Word 메모")
        target = typed_target(archive, part, "comments")
        holder = flow(target) if policies.get("docx_comments", "include") == "include" else None
        for number, comment in enumerate(holder.findall(q("w", "comment")) if holder is not None else (), 1):
            _DocxLines(archive, target, comments.lines, budget, styles, prefix=f"메모 {number} ", policies=policies).walk(comment, {})
        if comments.lines:
            units.append(comments)
    return SourceText("DOCX", "Office XML 직접 읽기(파서와 별개)", units, [], budget.truncated, layer="ooxml_xml")


# ---------------------------------------------------------------- PPTX

def _text_body(body) -> list[str]:
    return [paragraph_text(p) for p in body.findall(q("a", "p"))] if body is not None else []


# Docling PPTX는 이 자리표시자를 본문이 아닌 장식 층(furniture)에 둔다.
_FURNITURE_PLACEHOLDERS = {"ftr", "dt", "sldNum"}


def _shapes(tree, lines: list[SourceLine], prefix: str, budget: _Budget, counter: list[int], skip: frozenset = frozenset(),
            hidden: bool = False) -> None:
    """skip: 화면에서 가려진 도형 id. hidden: 숨긴 도형도 읽는다(기본은 파서처럼 뺀다)."""
    for el in tree:
        tag = el.tag
        if tag == q("mc", "AlternateContent"):
            branch = el.find(q("mc", "Choice"))
            branch = branch if branch is not None else el.find(q("mc", "Fallback"))
            if branch is not None:
                _shapes(branch, lines, prefix, budget, counter, skip, hidden)
        elif tag == q("p", "grpSp"):
            if hidden or not not_drawn(el):
                _shapes(el, lines, prefix, budget, counter, skip, hidden)
        elif not_drawn(el) and not hidden:
            continue
        elif tag == q("p", "sp"):
            info = el.find(f"{q('p', 'nvSpPr')}/{q('p', 'cNvPr')}")
            if info is not None and info.get("id") in skip:
                continue
            name = (info.get("name") if info is not None else None) or "도형"
            text = "\n".join(t for t in _text_body(el.find(q("p", "txBody"))) if t.strip())
            text = _clean(text)
            placeholder = el.find(f"{q('p', 'nvSpPr')}/{q('p', 'nvPr')}/{q('p', 'ph')}")
            furniture = True if placeholder is not None and placeholder.get("type") in _FURNITURE_PLACEHOLDERS else None
            if text.strip() and budget.take(text):
                for part in text.split("\n"):
                    if part.strip():
                        lines.append(SourceLine(text=part, ref=f"{prefix} · {name}", furniture=furniture))
        elif tag == q("p", "graphicFrame"):
            table = el.find(f".//{q('a', 'tbl')}")
            if table is None:
                continue
            counter[0] += 1
            above: dict[int, str] = {}  # 열 → 세로 병합을 시작한 칸의 글(파서처럼 이어지는 행마다 반복)
            for row_index, tr in enumerate(table.findall(q("a", "tr")), start=1):
                cells = []
                for column, tc in enumerate(tr.findall(q("a", "tc"))):
                    value = " ".join(" ".join(_text_body(tc.find(q("a", "txBody")))).split())
                    if tc.get("vMerge") in ("1", "true") and not value:
                        value = above.get(column, "")
                    else:
                        above[column] = value
                    cells.append(value)
                text = _clean(" | ".join(cells))
                if any(cells) and budget.take(text):
                    lines.append(SourceLine(text=text, ref=f"{prefix} · 표 {counter[0]} {row_index}행", columns=[_clean(c) for c in cells]))


def _pptx(path, budget: _Budget, policies: dict | None = None) -> SourceText:
    """policies: 그 실행의 발표자 메모·숨긴 슬라이드·가린 글자 설정(파서와 같은 값)."""
    policies = policies or {}
    with_notes = policies.get("pptx_notes") != "exclude"
    keep_hidden, keep_covered = policies.get("pptx_hidden_slides") == "include", policies.get("pptx_covered") == "include"
    units: list[SourceUnit] = []
    notes_out: list[str] = []
    remarks = slide_comments(path) if policies.get("pptx_comments") != "exclude" else {}
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        main = main_part(archive, names) or "ppt/presentation.xml"
        presentation = read_part(archive, main)
        rels = read_rels(archive, main)
        ordered = presentation.find(q("p", "sldIdLst")) if presentation is not None else None
        if ordered is not None:
            slides = [rels.get(slide.get(q("r", "id"))) for slide in ordered.findall(q("p", "sldId"))]
        else:
            slides = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                            key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        for number, slide in enumerate(slides, start=1):
            unit = SourceUnit(key=f"p{number}", label=f"슬라이드 {number}", page=number)
            units.append(unit)
            root = read_part(archive, slide) if slide else None
            if root is None:
                unit.kind, unit.note = "empty", "슬라이드 원본을 읽을 수 없습니다."
                continue
            if root.get("show") in ("0", "false"):
                unit.kind, unit.note = ("text", "숨긴 슬라이드(파싱 설정에 따라 결과에 넣음)") if keep_hidden else ("hidden", "숨긴 슬라이드")
            open_slide(root, diagram_reader(archive, slide))  # 파서 사본과 같이 편다: 감싼 도형·SmartArt·수식
            tree = root.find(f"{q('p', 'cSld')}/{q('p', 'spTree')}")
            covered = [] if keep_covered else covered_shapes(root, archive, slide)
            if covered:
                unit.note = ((unit.note + " · ") if unit.note else "") + "가려진 도형 글자는 대조에서 뺌: " + ", ".join(
                    f"'{' '.join(shape['text'])[:40]}'" for shape in covered[:3])
            if tree is not None:
                _shapes(tree, unit.lines, f"슬라이드 {number}", budget, [0], frozenset(shape["id"] for shape in covered), keep_covered)
            for line, columns in chart_lines(archive, slide):  # 차트 숫자는 차트 부분의 캐시에 있다(파서도 차트 표로 읽는다)
                if budget.take(line):
                    unit.lines.append(SourceLine(text=line, ref=f"슬라이드 {number} · 차트", columns=columns))
            slide_rels = read_rels(archive, slide)
            notes_part = next((target for target in slide_rels.values() if "notesSlide" in target), None)
            notes = read_part(archive, notes_part) if notes_part else None
            if notes is not None:
                open_slide(notes)
            for shape in notes.iter(q("p", "sp")) if notes is not None and with_notes else ():
                placeholder = shape.find(f"{q('p', 'nvSpPr')}/{q('p', 'nvPr')}/{q('p', 'ph')}")
                if placeholder is None or placeholder.get("type") != "body":
                    continue
                for text in _text_body(shape.find(q("p", "txBody"))):
                    text = _clean(text)
                    if text.strip() and budget.take(text):
                        unit.lines.append(SourceLine(text=text, ref=f"슬라이드 {number} · 메모"))
            for author, text in ((author, line) for author, text in remarks.get(number, ()) for line in text.splitlines()):
                if budget.take(text):
                    unit.lines.append(SourceLine(text=text, ref=f"슬라이드 {number} · 댓글" + (f"({author})" if author else "")))
            if not unit.lines and unit.kind == "text":
                unit.kind, unit.note = "empty", "글자 없는 슬라이드(그림·도형만 있을 수 있음)"
            if budget.truncated:
                break
    return SourceText("PPTX", "Office XML 직접 읽기(파서와 별개)", units, notes_out, budget.truncated, layer="ooxml_xml")


# ---------------------------------------------------------------- XLSX·XLSM

_DECIMALS = re.compile(r"0\.(0+)")


def cell_texts(value, number_format: str | None) -> list[str]:
    """저장된 셀 값의 표기 후보. 첫째가 기본 표기(str(value))이고, 나머지는 서식에 따라 화면에 보일 수 있는 표기."""
    if value is None:
        return []
    if isinstance(value, bool):
        return [str(value), "TRUE" if value else "FALSE"]
    if isinstance(value, str):
        return [value]
    out = [str(value)]
    fmt = (number_format or "").lower()
    if isinstance(value, (int, float)):
        if isinstance(value, float) and value.is_integer():
            out.append(str(int(value)))
        match = _DECIMALS.search(fmt)
        decimals = len(match.group(1)) if match else 0
        if "%" in fmt:
            out.append(f"{value * 100:.{decimals}f}%")
        if decimals:
            out.append(f"{value:.{decimals}f}")
        if "#,##" in fmt or "," in fmt:
            out.append(f"{value:,.{decimals}f}")
        if isinstance(value, float) and abs(value) < 1e15:
            out.append(f"{value:.15g}")
    elif isinstance(value, datetime):
        if value.time() == time(0, 0):
            out.insert(0, value.date().isoformat())  # 자정이면 날짜만 보이는 것이 보통이다(기본 표기 str(value)는 후보로 둔다)
        out += [value.date().isoformat(), value.strftime("%Y.%m.%d"), value.strftime("%Y/%m/%d"),
                value.strftime("%Y-%m-%d %H:%M"), value.isoformat(sep=" ")]
    elif isinstance(value, date):
        out += [value.isoformat(), value.strftime("%Y.%m.%d"), value.strftime("%Y/%m/%d")]
    elif isinstance(value, time):
        out += [value.strftime("%H:%M"), value.strftime("%H:%M:%S")]
    return list(dict.fromkeys(out))


def _under_merges(merges: list[tuple[int, int, int, int]]) -> dict[int, list[tuple[int, int, int]]]:
    """시트 행 → 그 행을 지나는 병합 칸의 (맨 위 행, 왼쪽 열, 오른쪽 열). 시트 전체 높이의 병합은 행마다 펼치지 않는다."""
    out: dict[int, list[tuple[int, int, int]]] = {}
    for top, left, bottom, right in merges:
        for row in range(top, min(bottom, top + 2000) + 1):
            out.setdefault(row, []).append((top, left, right))
    return out


def _xlsx(path, fmt: str, budget: _Budget, hidden: str = DEFAULT_HIDDEN_POLICY, policies: dict | None = None) -> SourceText:
    """hidden: 그 실행의 숨긴 행·열 정책. exclude면 직접 숨긴 행·열 칸은 파서 결과처럼 대조에서 뺀다.
    policies: 필터·그룹 접기로 가려진 행·열(xlsx_screened)과 숨긴 시트(xlsx_hidden_sheets) 설정."""
    policies = policies or {}
    screened = policies.get("xlsx_screened") or "include"
    keep_hidden_sheets = policies.get("xlsx_hidden_sheets") == "include"
    try:
        from openpyxl import load_workbook
        from openpyxl.worksheet._read_only import ReadOnlyWorksheet
    except ImportError as exc:
        raise SourceUnavailable("통합문서를 읽을 구성 요소(openpyxl)가 없습니다. setup을 --lite 없이 실행해 주세요.") from exc
    try:  # Docling이 설치돼 있으면 같은 서식 규칙(통화·백분율·날짜)의 표기도 허용한다
        from docling.backend.msexcel_backend import _format_excel_value as _display
    except Exception:
        _display = None
    units: list[SourceUnit] = []
    notes: list[str] = []
    rows_total = 0
    from app.xlsx_charts import read_charts
    try:
        charts = read_charts(path)
    except Exception:  # noqa: BLE001 — 차트는 보조 근거다. 읽지 못하면 판정 불가로 남긴다
        charts = []
        notes.append("차트 정의를 읽지 못해 차트 표시값 대조를 하지 않았습니다.")
    wanted: dict[str, set[str]] = {}
    for chart in charts:
        for series in chart["series"]:
            for ref in (series["ref"], series["categories"], series.get("name_ref")):
                if ref:
                    wanted.setdefault(ref[0], set()).update(ref[1])
    found: dict[tuple[str, str], object] = {}
    from app.xlsx_controls import cell_checkboxes, column_letters, control_texts, read_controls, read_text_boxes
    from app.fidelity.prepare import symbol_view, workbook_run_cells
    from app.xlsx_format import display as _shown
    from app.xlsx_numfmt import format_id
    from app.xlsx_layout import describe_ranges, print_texts, read_layouts, sheet_parts
    layouts = read_layouts(path)
    try:
        controls, _ = read_controls(path, layouts)
        boxes = read_text_boxes(path, layouts)
    except Exception:  # noqa: BLE001 — 체크박스·글상자는 보조 글자다
        controls, boxes = {}, {}
        notes.append("체크박스·옵션 단추·글상자를 읽지 못해 그 칸의 선택 상태와 글상자는 대조하지 않았습니다.")
    in_cell = cell_checkboxes(layouts)
    try:
        remarks = sheet_comments(path) if policies.get("xlsx_comments") != "exclude" else {}
    except Exception:  # noqa: BLE001 — 메모는 보조 글자다
        remarks = {}
        notes.append("셀 메모를 읽지 못해 메모는 대조하지 않았습니다.")
    try:
        run_texts = workbook_run_cells(path)
    except Exception:  # noqa: BLE001 — 기호 글꼴·첨자 표기는 보조 후보다
        run_texts = {}
    try:
        book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    except Exception as exc:  # noqa: BLE001 — 손상·암호 통합문서
        raise SourceUnavailable("통합문서 원본을 열 수 없습니다(암호·손상).") from exc
    epoch_1904 = getattr(getattr(book, "epoch", None), "year", 1900) == 1904
    try:
        for sheet in book.worksheets:
            title = sheet.title
            unit = SourceUnit(key=f"sheet:{title}", label=f"시트 {title}", sheet=title)
            units.append(unit)
            if not isinstance(sheet, ReadOnlyWorksheet):
                unit.kind, unit.note = "empty", "차트 시트(셀 없음)"
                continue
            if getattr(sheet, "sheet_state", "visible") != "visible":
                unit.kind, unit.note = ("text", "숨긴 시트(파싱 설정에 따라 결과에 넣음)") if keep_hidden_sheets else ("hidden", "숨긴 시트")
            sheet.reset_dimensions()  # 잘못 저장된 크기 정보(dimension) 때문에 행을 놓치지 않게 끝까지 읽는다
            # 셀 위에 떠 있는 체크박스·옵션 단추('☑ Yes ☐ No')와 글상자: 파서 결과와 같은 글자를 그 칸 값에 붙인다.
            pending = control_texts(controls.get(title, []))
            for cell, text in (boxes.get(title) or {}).items():
                pending[cell] = f"{pending[cell]} {text}" if cell in pending else text
            layout = layouts.get(title)
            skip_rows, skip_cols = layout.excluded(hidden, screened) if layout else (set(), set())
            unit.skipped_cols = sorted(skip_cols)
            if skip_rows or skip_cols:
                pending = {cell: mark for cell, mark in pending.items() if cell[0] not in skip_rows and cell[1] not in skip_cols}
                unit.note = ((unit.note + " · ") if unit.note else "") + "숨긴 " + " · ".join(
                    part for part in (f"열 {describe_ranges(skip_cols, letters=True)}" if skip_cols else "",
                                      f"행 {describe_ranges(skip_rows)}" if skip_rows else "") if part) + ": 대조에서 뺌(실행 정책)"
            boxed = in_cell.get(title) or {}
            under = _under_merges(layout.merges) if layout else {}
            for row in sheet.iter_rows():
                cells = []
                row_number = None
                here = next((cell.row for cell in row if getattr(cell, "row", None)), None)
                need = wanted.get(title)
                for cell in row:
                    value = getattr(cell, "value", None)
                    if need:
                        coordinate = getattr(cell, "coordinate", None)
                        if coordinate in need:
                            found[(title, coordinate)] = value
                    if value is None or (isinstance(value, str) and not value.strip()):
                        continue
                    if cell.row in skip_rows or cell.column in skip_cols:
                        continue
                    if any(left <= cell.column <= right and (cell.row, cell.column) != (top, left) for top, left, right in under.get(cell.row, ())):
                        continue        # 병합한 칸에 가려 화면에 보이지 않는 값
                    if layout and (cell.row, cell.column) in layout.pictures:
                        unit.cell_pictures.append(cell.coordinate)
                        continue  # 저장된 #VALUE!는 옛 프로그램용 값이고 화면에는 그림만 있다
                    row_number = cell.row
                    texts = cell_texts(value, getattr(cell, "number_format", None))
                    if isinstance(value, str):
                        try:
                            font = cell.font.name
                        except Exception:  # noqa: BLE001 — 서식 정보가 없는 칸
                            font = None
                        seen = symbol_view(value, font, run_texts.get(title, {}).get((cell.row, cell.column)))
                        if seen != value:
                            texts = [seen, *texts]  # 화면 글자(기호 글꼴·첨자)를 먼저, 저장된 글자는 후보로
                    shown = _shown(value, getattr(cell, "number_format", None), number_id=format_id(cell), epoch_1904=epoch_1904)
                    if shown is not None:
                        texts = [shown, *(text for text in texts if text != shown)]  # 화면 표기(00047·0.00 bar)를 먼저
                    mark = boxed.get((cell.row, cell.column)) if isinstance(value, bool) else None
                    if mark:
                        texts = [mark, *texts]
                    if _display is not None:
                        try:
                            shown = _display(value, getattr(cell, "number_format", "") or "")
                            if shown and shown not in texts:
                                texts.append(shown)  # 파서가 서식을 적용해 보이는 표기(값 자체는 같다)
                        except Exception:  # noqa: BLE001 — 표기 후보일 뿐이다
                            pass
                    mark = pending.pop((cell.row, cell.column), None)
                    if mark:
                        texts = [f"{text} {mark}" for text in texts]
                    if not _clean(texts[0]):            # 표시 형식이 비워 둔 값(0;-0;;@의 0)은 화면에 빈 칸이다
                        continue
                    cells.append({"cell": cell.coordinate, "value": _clean(texts[0]), "alts": [_clean(t) for t in texts[1:]], "_col": cell.column})
                marks = sorted((column, mark) for (number, column), mark in pending.items() if number == here)
                for column, mark in marks:
                    del pending[(here, column)]
                    cells.append({"cell": f"{column_letters(column)}{here}", "value": mark, "alts": [], "_col": column})
                    row_number = here
                if marks:
                    cells.sort(key=lambda item: item["_col"])
                for item in cells:
                    del item["_col"]
                if not cells:
                    continue
                rows_total += 1
                text = " · ".join(f"{c['cell']} {c['value']}" for c in cells)
                if rows_total > MAX_ROWS or not budget.take(text):
                    budget.truncated = True
                    notes.append(f"행이 많아 앞 {rows_total - 1:,}행까지만 읽었습니다.")
                    break
                unit.lines.append(SourceLine(text=text, ref=f"{row_number}행", row=row_number, cells=cells))
            if pending and not budget.truncated:  # 값도 서식도 없어 행 자체가 저장되지 않은 칸의 체크박스
                for (number, column), mark in sorted(pending.items()):
                    unit.lines.append(SourceLine(text=f"{column_letters(column)}{number} {mark}", ref=f"{number}행", row=number,
                                                 cells=[{"cell": f"{column_letters(column)}{number}", "value": mark, "alts": []}]))
                unit.lines.sort(key=lambda line: line.row or 0)
            for (number, column), items in remarks.get(title, {}).items() if not budget.truncated else ():
                if number in skip_rows or column in skip_cols:
                    continue
                place = f"{column_letters(column)}{number}"
                for text in (line for _, text in items for line in text.splitlines()):
                    if budget.take(text):
                        unit.lines.append(SourceLine(text=text, ref=f"{place} 메모", row=number, cells=[{"cell": place, "value": text, "alts": []}]))
            if unit.kind == "text" and not unit.lines:
                unit.kind, unit.note = "empty", "값이 있는 셀이 없는 시트"
            if budget.truncated:
                break
    finally:
        book.close()
    sheet_names = {unit.sheet for unit in units}
    printed = SourceUnit(key="headers", label="인쇄용 머리글·바닥글")
    with zipfile.ZipFile(path) as archive:
        shown = {unit.sheet for unit in units if unit.kind != "hidden"}
        for title, part in sheet_parts(archive):
            for text in print_texts(read_part(archive, part)) if part and title in shown else ():
                if budget.take(text):
                    printed.lines.append(SourceLine(text=text, ref=f"{title} 인쇄용 머리글·바닥글"))
    if printed.lines:
        units.append(printed)
    for number, chart in enumerate(charts, start=1):
        title = chart["title"] or f"{number}"
        unit = SourceUnit(key=f"chart:{chart['part']}", label=f"차트 '{title}'" if chart["title"] else f"차트 {number}",
                          sheet=chart["host"] or None, kind="chart",
                          note="차트에 저장된 표시값(numCache)과 참조한 셀 값을 대조합니다. 실제 Excel이 다시 계산한 화면 값은 확인하지 않습니다.")
        series_out = []
        for series in chart["series"]:
            ref, cats = series["ref"], series["categories"]
            name_ref = series.get("name_ref")
            name = series["name"]
            if name_ref and found.get((name_ref[0], name_ref[1][0])) not in (None, ""):
                name = str(found[(name_ref[0], name_ref[1][0])])  # 계열 이름이 셀 참조뿐이면 그 셀 값
            # 범주는 두 표현을 따로 둔다: 참조한 셀 값(category_cells)과 차트에 저장된 범주 이름(category_cache).
            # 값만 맞고 범주가 뒤바뀐 차트(LOT-1·LOT-2 맞바꿈)를 찾으려면 (범주, 값)을 한 쌍으로 대조해야 한다.
            item = {"name": name, "formula": series["formula"], "literal": series["literal"], "cache": series["cache"],
                    "cache_count": series["cache_count"], "sheet": ref[0] if ref else None, "cells": ref[1] if ref else [],
                    "points_total": series.get("ref_size") or (len(ref[1]) if ref else 0),
                    "resolved": bool(ref) and ref[0] in sheet_names and not budget.truncated,
                    "values": [_json_value(found.get((ref[0], cell))) for cell in ref[1]] if ref else [],
                    "category_cells": [_json_value(found.get((cats[0], cell))) for cell in cats[1]] if cats else [],
                    "category_cache": series["category_cache"], "category_count": series.get("category_count"),
                    "categories": ([_json_value(found.get((cats[0], cell))) for cell in cats[1]] if cats
                                   else [series["category_cache"].get(i) for i in range(len(ref[1]))] if series["category_cache"] and ref else [])}
            series_out.append(item)
        unit.chart = {"part": chart["part"], "title": chart["title"], "host": chart["host"], "series": series_out}
        units.append(unit)
    return SourceText(fmt, "저장된 셀 값(openpyxl, 수식은 마지막 계산 값)", units, notes, budget.truncated, layer="xlsx_values")


def _json_value(value):
    """셀 값 → JSON에 담을 수 있는 값(날짜·시각은 ISO 글자)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value)


# ---------------------------------------------------------------- 텍스트·CSV

def _text(path, fmt: str, settings, budget: _Budget, dialect: dict | None = None) -> SourceText:
    """dialect: 그 실행의 파서가 쓴 계약(인코딩·구분자, parse_runs.evidence). 없으면 파서와 같은 규칙으로 고른다."""
    from app.adapters.text import TextAdapter, sniff_csv
    adapter = TextAdapter(settings)
    dialect = dialect or {}
    encoding = dialect.get("encoding") or adapter.encoding_info(path)["encoding"]
    try:
        text = adapter.read_source(path, limit=MAX_CHARS + 1, encoding=encoding)
    except (UnicodeDecodeError, LookupError) as exc:
        raise SourceUnavailable(f"원본을 기록된 인코딩({encoding})으로 다시 읽을 수 없습니다.") from exc
    if len(text) > MAX_CHARS:
        text, budget.truncated = text[:MAX_CHARS], True
        if "\n" in text:
            text = text[:text.rfind("\n") + 1]  # 다른 형식처럼 온전한 줄까지만(줄 중간에서 자른 글은 대조 기준이 아니다)
    unit = SourceUnit(key="body", label="본문")
    records = None
    used = None
    if fmt == "CSV":
        delimiter = dialect.get("delimiter") or sniff_csv(text[:32_768])["delimiter"]
        used = {"encoding": encoding, "delimiter": delimiter, "from_run": bool(dialect.get("delimiter"))}
        records = []
        try:
            for number, row in enumerate(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True), start=1):
                records.append(row)
                values = [_clean(value) for value in row]
                if not any(v.strip() for v in values):
                    continue
                cells = [{"cell": f"{number}행 {index}열", "value": value, "alts": []} for index, value in enumerate(values, 1) if value.strip()]
                unit.lines.append(SourceLine(text=" | ".join(values), ref=f"{number}행", row=number, cells=cells))
        except csv.Error as exc:
            if budget.truncated:
                pass  # 잘린 끝의 따옴표: 앞부분만 대조한다(truncated)
            else:
                raise SourceUnavailable("CSV 원본의 따옴표·구분자를 읽을 수 없습니다.") from exc
    else:
        table_row = re.compile(r"^\s*\|.*\|\s*$")
        for number, line in enumerate(_clean(text).split("\n"), start=1):
            if line.strip():
                columns = None
                if fmt == "MD" and table_row.match(line) and not re.fullmatch(r"[\s|:\-]+", line):
                    columns = [part.strip() for part in re.split(r"(?<!\\)\|", line.strip())[1:-1]]  # Markdown 표 행의 칸
                unit.lines.append(SourceLine(text=line.rstrip(), ref=f"{number}줄", columns=columns))
    method = "원본 텍스트(파서와 같은 인코딩 판별)" + (", CSV 칸" if fmt == "CSV" else "")
    if fmt == "CSV":
        method = f"원본 CSV 레코드({encoding}, 구분자 {_delimiter_name(used['delimiter'])}" + (", 실행에 기록된 계약" if used["from_run"] else "") + ")"
    return SourceText(fmt, method, [unit], [], budget.truncated, records=records, dialect=used,
                      layer="csv_records" if fmt == "CSV" else "text")


def _eml(path, budget: _Budget, preference: str = "auto") -> SourceText:
    """메일: 주요 헤더, 파서가 고른 대체 본문(텍스트 또는 HTML), 첨부 이름. HTML은 파서의 HTML→글 변환과 따로 읽는다."""
    import email
    import email.policy
    message = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    from app.adapters.eml import (_HEADERS, MAX_DEPTH, _attached_mail, _human, _referenced,  # 결과의 헤더·첨부 표와 같은 표기·분류로 대조한다
                                  choose_alternative, html_part)
    headers = SourceUnit(key="headers", label="메일 헤더")
    body = SourceUnit(key="body", label="본문")
    files = SourceUnit(key="attachments", label="첨부 목록")
    alternative, plain_only = _alternative_units()

    def row(columns: list[str], ref: str) -> SourceLine | None:
        columns = [_clean(" ".join(str(value).split())) for value in columns]
        text = " | ".join(columns)
        return SourceLine(text=text, ref=ref, columns=columns) if budget.take(text) else None

    def header_lines(part, address: str) -> None:
        where = "" if address == "1" else f"첨부 메일 {address} "
        if part.get("subject"):
            value = _clean(" ".join(str(part.get("subject")).split()))
            if budget.take(value):
                headers.lines.append(SourceLine(text=value, ref=f"{where}subject"))
        for key, label in _HEADERS:
            if part.get(key):
                line = row([label, str(part.get(key))], f"{where}{key}")
                if line:
                    headers.lines.append(line)

    header_lines(message, "1")

    def text_of(part) -> str:
        try:
            value = part.get_content()
        except (LookupError, ValueError, AssertionError):
            value = (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace")
        return value if isinstance(value, str) else ""

    unread: list[str] = []
    hidden_html: list[tuple[str, str, str]] = []  # (위치, 표시하지 않은 HTML 글, 대신 표시한 텍스트 본문)
    hidden_plain: list[tuple[str, str, str]] = []  # (위치, 표시하지 않은 텍스트 본문, 대신 표시한 HTML 글)

    def nested(inner, address: str, depth: int) -> None:
        files.lines.append(SourceLine(text=f"첨부 메일 (위치 {address}): {' '.join(str(inner.get('subject') or '(제목 없음)').split())}",
                                      ref=f"첨부 메일 {address}"))
        if depth >= MAX_DEPTH:  # 파서와 같은 깊이에서 멈춘다: 그 아래는 결과에 없고 경고로만 남는다
            unread.append(f"깊이 한도({MAX_DEPTH}단계)로 펼치지 않은 첨부 메일 위치 {address}")
            return
        header_lines(inner, address)
        walk(inner, address, referenced=_referenced(inner), depth=depth)

    def walk(part, address: str, shown: bool = True, referenced: frozenset | set = frozenset(), depth: int = 0):
        ctype = part.get_content_type()
        if ctype == "message/rfc822":
            payload = part.get_payload()
            inner = payload[0] if isinstance(payload, list) and payload else payload
            if inner is not None and hasattr(inner, "get_content_type"):
                nested(inner, address, depth + 1)
            return
        if part.is_multipart():
            children = list(part.iter_parts())
            chosen = None
            if ctype == "multipart/alternative":
                chosen = choose_alternative(children, preference)  # 파서와 같은 표현을 본문으로 읽는다(고르는 규칙만 같고 읽기는 따로)
                if shown and chosen is not None and chosen.get_content_type() == "text/plain":
                    for index, child in enumerate(children, start=1):
                        if html_part(child) is not None:
                            hidden_html.append((f"{address}.{index}", text_of(html_part(child)), text_of(chosen)))
                elif shown and chosen is not None and html_part(chosen) is not None:
                    for index, child in enumerate(children, start=1):
                        if child.get_content_type() == "text/plain" and text_of(child).strip():
                            hidden_plain.append((f"{address}.{index}", text_of(child), text_of(html_part(chosen))))
            for index, child in enumerate(children, start=1):
                # 대표 본문이 아닌 표현도 그림·첨부는 센다(글은 읽지 않는다)
                walk(child, f"{address}.{index}", shown if chosen is None else shown and child is chosen, referenced, depth)
            return
        cid = (part.get("content-id") or "").strip().strip("<>")
        if part.get_filename() or part.get_content_disposition() == "attachment" or ctype == "application/octet-stream":
            inner = _attached_mail(part, part.get_filename())
            if inner is not None:  # octet-stream 등으로 붙은 메일
                nested(inner, address, depth + 1)
                return
        if (part.get_filename() or part.get_content_disposition() == "attachment") and not (
                ctype.startswith("image/") and cid and cid.lower() in referenced):  # 본문이 cid:로 참조한 그림은 본문 그림
            payload = part.get_payload(decode=True)
            size = len(payload) if isinstance(payload, (bytes, bytearray)) else 0
            line = row([part.get_filename() or f"이름 없는 첨부 {address}", ctype, _human(size), address], f"첨부 {address}")
            if line:
                files.lines.append(line)
            return
        if ctype.startswith("image/"):
            payload = part.get_payload(decode=True)
            size = len(payload) if isinstance(payload, (bytes, bytearray)) else 0
            link = f"cid:{cid}" if cid else "—"
            if cid and cid.lower() in referenced and part.get_filename():
                link += f" · 이름 {part.get_filename()}"
            if cid and cid.lower() not in referenced:
                link += " · 본문에서 참조 안 함"
            line = row([address, ctype, _human(size), link, "표시한 본문" if shown else "표시하지 않은 대체 본문(HTML 등)"], f"본문 그림 {address}")
            if line:
                files.lines.append(line)
            return
        if ctype in ("text/plain", "text/html") and not shown:
            return
        if ctype == "text/html":
            for line in _mail_html(text_of(part), budget):
                body.lines.append(SourceLine(text=line.text, ref=f"본문 {address} {line.ref}", columns=line.columns))
            return
        if ctype == "text/plain":
            text = text_of(part)
            for number, line in enumerate(_clean(text).split("\n"), start=1):
                line = " ".join(MAIL_QUOTE.sub("", line).split())
                if line and budget.take(line):
                    body.lines.append(SourceLine(text=line, ref=f"본문 {address} {number}줄"))

    walk(message, "1", referenced=_referenced(message))
    for address, html_body, plain_body in hidden_html:
        _unshown_body("plain", plain_body, html_body, address, alternative, budget)
    for address, plain_body, html_body in hidden_plain:
        _unshown_body("html", plain_body, html_body, address, plain_only, budget)
    units = [unit for unit in (headers, body, files, alternative, plain_only) if unit.lines] or [body]
    return SourceText("EML", "메일 MIME 직접 읽기(헤더·글 본문·첨부 이름, 파서의 HTML 변환과 별개)", units, [], budget.truncated, layer="mime_parts",
                      unread=unread)


# ---------------------------------------------------------------- HTM·HTML·MHT



def _alternative_units() -> tuple[SourceUnit, SourceUnit]:
    """결과로 내지 않은 본문에만 있는 글을 둘 단위: (HTML 본문, 텍스트 본문)."""
    return (SourceUnit(key="alternative", label="표시하지 않은 HTML 본문", kind="alternative",
                       note="텍스트 본문을 결과로 냈을 때 같은 메일의 HTML 본문에만 있는 글(메일 프로그램은 보통 HTML을 보여 줌)"),
            SourceUnit(key="plain-alternative", label="텍스트 대체 본문(메일 프로그램이 보여 주지 않음)", kind="hidden",
                       note="HTML 본문을 결과로 냈을 때 같은 메일의 텍스트 본문에만 있는 글"))


def _unshown_body(shown: str, plain: str, markup: str, address: str, unit: SourceUnit, budget: _Budget) -> None:
    """결과로 낸 본문(shown)에 없고 다른 표현에만 있는 줄을 unit에 넣는다."""
    from app.adapters.eml import _NOT_WORD
    if shown == "plain":
        known = _NOT_WORD.sub("", re.sub(r"(?m)^[ \t>]+", "", plain)).casefold()
        for line in _mail_html(markup, budget):
            key = _NOT_WORD.sub("", line.text).casefold()
            if len(key) >= 2 and key not in known:
                unit.lines.append(SourceLine(text=line.text, ref=f"HTML 본문 {address} {line.ref}", columns=line.columns))
        return
    known = _NOT_WORD.sub("", " ".join(line.text for line in _mail_html(markup, budget))).casefold()
    for number, line in enumerate(_clean(plain).split("\n"), start=1):
        text = " ".join(re.sub(r"^[ \t>]+", "", line).split())
        key = _NOT_WORD.sub("", text).casefold()
        if len(key) >= 2 and key not in known and budget.take(text):
            unit.lines.append(SourceLine(text=text, ref=f"텍스트 본문 {address} {number}줄"))


def _mail_html(markup: str, budget: _Budget) -> list[SourceLine]:
    """메일 HTML 본문의 줄. 메일 프로그램은 그림을 보여 주고 대체 글은 보이지 않는다(파서도 뺀다)."""
    lines: list[SourceLine] = []
    reader = _HtmlLines(lines, budget, alt=False)
    reader.feed(open_markup(markup)[0])
    reader.close()
    return lines


def _span(value) -> int:
    try:
        return min(max(int(str(value).strip()), 1), 1000)
    except (TypeError, ValueError):
        return 1


class _HtmlLines(HTMLParser):
    """화면에 보이는 글자를 블록·표 행 단위 줄로. 파서(Docling·BeautifulSoup)와 별개인 표준 라이브러리 읽기."""
    _SKIP = {"script", "style", "head", "title", "template", "noscript"}
    _VOID = {"br", "img", "hr", "meta", "link", "input", "wbr", "area", "base", "col", "embed", "param", "source", "track"}
    _BLOCK = {"p", "div", "li", "dt", "dd", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "hr", "section", "article",
              "header", "footer", "nav", "aside", "main", "figure", "figcaption", "address", "ul", "ol", "dl", "form",
              "fieldset", "legend", "caption", "center", "body", "html", "details", "summary"}

    def __init__(self, lines: list[SourceLine], budget: _Budget, alt: bool = True, fold: bool = False):
        super().__init__(convert_charrefs=True)
        self.lines, self.budget, self.alt, self.fold = lines, budget, alt, fold
        self.details: list[list] = []  # 열린 <details>마다 [닫혀 있음, 요약 줄 안 깊이]
        self.folded = 0
        self.block: list[str] = []
        self.paragraphs = 0
        self.hide: tuple[str, int] | None = None
        self.hidden = 0
        self.pre = 0
        self.depth = 0          # 표 깊이
        self.tables = 0
        self.row: list[str] | None = None
        self.cell: list[str] | None = None
        self.row_number = 0
        self.column = 0
        self.span = (1, 1)
        self.carry: dict[int, list] = {}  # 세로 병합: 열 → [남은 행, 글, 가로 칸 수]

    def _flush(self) -> None:
        text = "".join(self.block)
        self.block = []
        rows = text.split("\n") if self.pre else [" ".join(part.split()) for part in text.split("\n")]
        rows = [row.rstrip() for row in rows if row.strip()]
        if rows:
            self.paragraphs += 1
        for row in rows:
            row = _clean(row)
            if self.budget.take(row):
                self.lines.append(SourceLine(text=row, ref=f"문단 {self.paragraphs}"))

    def _carried(self, row_end: bool) -> None:
        """위 행에서 내려온 세로 병합 칸을 파서처럼 이 행에도 되풀이한다."""
        while True:
            while self.column in self.carry:
                left, text, width = self.carry[self.column]
                self.row.append(text)
                if left > 1:
                    self.carry[self.column][0] = left - 1
                else:
                    del self.carry[self.column]
                self.column += width
            later = [column for column in self.carry if column > self.column] if row_end else []
            if not later:
                return
            self.column = min(later)

    def _close_cell(self) -> None:
        if self.cell is not None and self.row is not None:
            self._carried(False)
            text = " ".join("".join(self.cell).split())
            self.row.append(text)
            rows, width = self.span
            if rows > 1:
                self.carry[self.column] = [rows - 1, text, width]
            self.column += width
        self.cell = None

    def _close_row(self) -> None:
        self._close_cell()
        if self.row is not None:
            self._carried(True)
        if self.row is not None and any(self.row):
            text = _clean(" | ".join(self.row))
            if self.budget.take(text):
                self.lines.append(SourceLine(text=text, ref=f"표 {self.tables} · {self.row_number}행", columns=[_clean(c) for c in self.row]))
        self.row = None

    def handle_starttag(self, tag, attrs):
        if self.hide:
            if tag == self.hide[0] and tag not in self._VOID:
                self.hide = (tag, self.hide[1] + 1)
            return
        values = dict(attrs)
        if tag in self._SKIP or "hidden" in values or HIDDEN_STYLE.search(values.get("style") or ""):
            if tag not in self._VOID:
                self.hide = (tag, 1)
                self.hidden += tag not in self._SKIP
            return
        if tag == "details":
            closed = self.fold and "open" not in values
            self.folded += closed and not self._hidden_fold()
            self.details.append([closed, 0])
        elif tag == "summary" and self.details:
            self.details[-1][1] += 1
        if tag == "img":
            if self._hidden_fold():
                return
            alt = " ".join((values.get("alt") or "").split()) if self.alt else ""
            if alt:
                (self.cell if self.cell is not None else self.block).append(" " + alt + " ")
            return
        if tag == "table":
            if self.depth == 0:
                self._flush()
                self.tables += 1
                self.row_number = 0
                self.carry = {}
            self.depth += 1
            return
        if self.depth == 1 and tag == "tr":
            self._close_row()
            self.row, self.row_number, self.column = [], self.row_number + 1, 0
            return
        if self.depth == 1 and tag in ("td", "th"):
            self._close_cell()
            if self.row is None:
                self.row, self.row_number, self.column = [], self.row_number + 1, 0
            self.cell = []
            self.span = (_span(values.get("rowspan")), _span(values.get("colspan")))
            return
        if self.depth:
            if self.cell is not None and (tag in ("br", "td", "th", "tr") or tag in self._BLOCK):  # 안쪽 표의 칸·행도 띄운다
                self.cell.append(" ")
            return
        if tag == "br":
            self.block.append("\n")
        elif tag in self._BLOCK:
            self._flush()
            self.pre += tag == "pre"

    def _hidden_fold(self) -> bool:
        """닫힌 <details>(파싱 설정 html_details=drop) 안이면서 그 요약 줄 밖."""
        return any(closed and not summary for closed, summary in self.details)

    def handle_endtag(self, tag):
        if self.hide:
            if tag == self.hide[0]:
                self.hide = (tag, self.hide[1] - 1) if self.hide[1] > 1 else None
            return
        if tag == "summary" and self.details and self.details[-1][1]:
            self.details[-1][1] -= 1
        elif tag == "details" and self.details:
            self._flush()
            self.details.pop()
        if tag == "table" and self.depth:
            self.depth -= 1
            if self.depth == 0:
                self._close_row()
            return
        if self.depth == 1 and tag in ("td", "th"):
            self._close_cell()
        elif self.depth == 1 and tag == "tr":
            self._close_row()
        elif not self.depth and tag in self._BLOCK:
            self._flush()
            if tag == "pre" and self.pre:
                self.pre -= 1

    def handle_data(self, data):
        if self.hide or self._hidden_fold():
            return
        if self.cell is not None:
            self.cell.append(data)
        elif not self.depth:
            self.block.append(data)

    def close(self):
        super().close()
        if self.depth:
            self.depth = 0
            self._close_row()
        self._flush()


_BASIS = {"bom": "BOM", "declared": "MIME 선언", "meta": "meta 선언", "utf-8": "UTF-8로 읽힘", "guess": "추정", "recorded": "파싱 때 기록"}


def _html(path, fmt: str, budget: _Budget, dialect: dict | None) -> SourceText:
    from app.adapters.base import ParserError
    from app.adapters.html import MHT_FORMATS, read_markup
    try:
        markup, evidence = read_markup(path, fmt, (dialect or {}).get("encoding"))
    except ParserError as exc:
        raise SourceUnavailable(str(exc)) from exc
    markup, _ = open_markup(markup)
    unit = SourceUnit(key="body", label="본문")
    reader = _HtmlLines(unit.lines, budget, fold=((dialect or {}).get("policies") or {}).get("html_details") == "drop")
    reader.feed(markup)
    reader.close()
    notes = [f"인코딩 {evidence['encoding']}({_BASIS.get(evidence.get('encoding_basis') or '', '')})로 읽었습니다."]
    if reader.hidden:
        notes.append(f"화면에 보이지 않는 요소(hidden·display:none·visibility:hidden) {reader.hidden}개의 글은 원본 글자에서 뺐습니다.")
    if reader.folded:
        notes.append(f"닫힌 상세 영역(<details>) {reader.folded}곳의 본문은 파싱 설정에 따라 원본 글자에서 뺐습니다(요약 줄만).")
    label = "MHT 대표 HTML" if fmt in MHT_FORMATS else "HTML"
    return SourceText(fmt, f"{label} 직접 읽기(표준 라이브러리, 파서의 Docling 변환과 별개)", [unit], notes, budget.truncated, layer="html_dom")


# ---------------------------------------------------------------- MSG

def _msg(path, budget: _Budget, preference: str = "auto") -> SourceText:
    from app.adapters.eml import _human, choose_body  # 결과의 첨부 목록과 같은 글자로 대조한다
    from app.msg import ATT_EMBEDDED_MSG, MsgError, MsgReader
    try:
        message = MsgReader(path.read_bytes()).message()
    except MsgError as exc:
        raise SourceUnavailable(str(exc)) from exc
    headers = SourceUnit(key="headers", label="메일 헤더")
    body = SourceUnit(key="body", label="본문")
    files = SourceUnit(key="attachments", label="첨부 목록")
    alternative, plain_only = _alternative_units()
    unread: list[str] = []

    def add(unit: SourceUnit, text: str, ref: str) -> None:
        text = _clean(text)
        if text.strip() and budget.take(text):
            unit.lines.append(SourceLine(text=text, ref=ref))

    def walk(item, address: str) -> None:
        prefix = "" if address == "1" else f"첨부 메일 {address} "
        for value, key in ((item.subject, "subject"), (item.sender, "from"), (item.to, "to"), (item.cc, "cc"), (item.date, "date")):
            add(headers, " ".join(value.split()), prefix + key)
        picked = choose_body(item.body, item.html, preference)
        if picked == "html":
            body.lines.extend(SourceLine(text=line.text, ref=f"본문 {address} {line.ref}", columns=line.columns) for line in _mail_html(item.html, budget))
        else:
            for number, line in enumerate(_clean(item.body).split("\n"), start=1):
                add(body, " ".join(MAIL_QUOTE.sub("", line).split()), f"본문 {address} {number}줄")
        if item.body.strip() and item.html.strip():
            _unshown_body(picked, item.body, item.html, address, alternative if picked == "plain" else plain_only, budget)
        if item.rtf_only:
            unread.append(f"손상되어 읽지 못한 압축 RTF 본문(위치 {address})")
        for attachment in item.attachments:
            name = attachment.name or f"이름 없는 첨부 {attachment.address}"
            if attachment.inline_image and attachment.method != ATT_EMBEDDED_MSG:
                add(files, f"{attachment.address} {attachment.mime} {_human(attachment.size)} cid:{attachment.content_id}", f"본문 그림 {attachment.address}")
                continue
            add(files, f"{name} {attachment.mime} {_human(attachment.size)} {attachment.address}", f"첨부 {attachment.address}")
            if attachment.method == ATT_EMBEDDED_MSG and attachment.message is not None:
                add(files, f"첨부 메일 (위치 {attachment.address}): {' '.join(attachment.message.subject.split()) or '(제목 없음)'}",
                    f"첨부 메일 {attachment.address}")
                walk(attachment.message, attachment.address)

    walk(message, "1")
    units = [unit for unit in (headers, body, files, alternative, plain_only) if unit.lines] or [body]
    return SourceText("MSG", "Outlook MSG 속성 직접 읽기(파서와 같은 속성 스트림)", units, [], budget.truncated, layer="msg_properties",
                      unread=unread)


def _zip(path, budget: _Budget) -> SourceText:
    from app.adapters.eml import _human  # 결과의 목록과 같은 표기로 대조한다
    from app.adapters.zip_list import LIST_ROWS
    from app.format_readers.zip_list import entries
    try:
        with zipfile.ZipFile(path) as archive:
            files, skipped = entries(archive)
    except (zipfile.BadZipFile, OSError, NotImplementedError) as exc:
        raise SourceUnavailable("ZIP 목차를 읽을 수 없습니다.") from exc
    size = _human(sum(entry.info.file_size for entry in files))
    unit = SourceUnit(key="files", label="파일 목록", lines=[SourceLine(text=f"파일 {len(files):,}개, 풀면 {size}", ref="전체")])
    for number, entry in enumerate(files[:LIST_ROWS], start=1):
        columns = [_clean(" ".join(entry.name.split())), _human(entry.info.file_size)]
        text = " | ".join(columns)
        if not budget.take(text):
            break
        unit.lines.append(SourceLine(text=text, ref=f"파일 {number}", columns=columns))
    notes = [f"숨김·시스템 파일 {skipped}개는 목록에서 뺌"] if skipped else []
    return SourceText("ZIP", "ZIP 목차 읽기(파서와 같은 목차)", [unit], notes, budget.truncated or len(files) > LIST_ROWS, layer="zip_directory")


def _delimiter_name(delimiter: str) -> str:
    from app.adapters.text import DELIMITERS
    return DELIMITERS.get(delimiter, repr(delimiter))


def read_source(path, fmt: str, settings, dialect: dict | None = None) -> SourceText:
    """원본 글자. 읽을 수 없는 형식·손상 파일은 SourceUnavailable. dialect는 그 실행의 인코딩·구분자·숨긴 칸·파싱 설정(policies).
    파싱 설정 symbol_forms가 unify면 결과처럼 같은 뜻 다른 모양 글자를 통일해 읽는다."""
    source = _read_source(path, fmt, settings, dialect)
    source.origin = Path(path)
    if ((dialect or {}).get("policies") or {}).get("symbol_forms") == "unify":
        _unify(source)
    return source


def _unify(source: SourceText) -> None:
    from app.textnorm import unify_forms
    for unit in source.units:
        for line in unit.lines:
            line.text = unify_forms(line.text)
            if line.columns:
                line.columns = [unify_forms(text) for text in line.columns]
            if line.list_columns:
                line.list_columns = {i: [(listed, unify_forms(t)) for listed, t in parts] for i, parts in line.list_columns.items()}
            for cell in line.cells or []:
                cell["value"] = unify_forms(cell["value"])
                cell["alts"] = list(dict.fromkeys(unify_forms(text) for text in cell.get("alts") or []))
        for spot in [*unit.regions, *unit.layout]:
            if isinstance(spot.get("text"), str):
                spot["text"] = unify_forms(spot["text"])
    if source.records is not None:
        source.records = [[unify_forms(text) for text in record] for record in source.records]


def _legacy(path, fmt: str, settings, dialect: dict | None) -> SourceText:
    """구형 Office: 파서와 같은 새 형식 사본(app/legacy_office.py)의 글자."""
    with tempfile.TemporaryDirectory(prefix="docops-prep-", dir=getattr(settings, "work", None), ignore_cleanup_errors=True) as workdir:
        try:
            copy = modern_copy(Path(path), fmt, Path(workdir))
        except ParserError as exc:
            raise SourceUnavailable(str(exc)) from exc
        source = _read_source(copy.path, copy.format, settings, dialect)
    source.method = f"새 형식 사본({copy.format})을 직접 읽기(파서도 같은 사본을 읽음)"
    return source


def _without_unseen(path, fmt: str, settings, dialect: dict | None) -> SourceText | None:
    """바탕과 같은 색의 글을 지운 사본(파서가 읽은 것과 같은 사본)의 글자. 지울 글이 없으면 None."""
    import tempfile
    from pathlib import Path
    from app.unseen_office import unseen_copy
    with tempfile.TemporaryDirectory(prefix="docops-prep-", ignore_cleanup_errors=True) as workdir:
        copy = Path(workdir) / f"seen.{fmt.lower()}"
        try:
            found = unseen_copy(Path(path), copy, fmt)
        except Exception:  # noqa: BLE001 — 서식을 읽지 못하면 파서처럼 원본 그대로 읽는다
            return None
        if not found:
            return None
        kept = {**(dialect or {}), "policies": {**((dialect or {}).get("policies") or {}), "office_unseen": "include"}}
        source = _read_source(copy, fmt, settings, kept)
    source.notes.append("글자색이 바탕과 같아 화면에 보이지 않는 글 " + str(len(found)) + "곳은 대조에서 뺌: " + ", ".join(f"'{item['text'][:40]}'" for item in found[:3]))
    return source


def _read_source(path, fmt: str, settings, dialect: dict | None = None) -> SourceText:
    fmt = (fmt or "").upper()
    budget = _Budget()
    if fmt in MODERN:
        return _legacy(path, fmt, settings, dialect)
    policies = (dialect or {}).get("policies") or {}  # 그 실행이 쓴 파싱 설정(app/parse_policy.py), 없으면 추천 기본값
    if fmt == "PDF":
        return _pdf(path, budget, policies, (dialect or {}).get("model_tables"), (dialect or {}).get("reading") or 1)
    if fmt in ("DOCX", "DOCM", "PPTX", "PPTM", "XLSX", "XLSM"):
        if policies.get("office_unseen") != "include":
            seen = _without_unseen(path, fmt, settings, dialect)
            if seen is not None:
                return seen
        try:
            if fmt in ("DOCX", "DOCM"):
                return _docx(path, budget, policies)
            if fmt in ("PPTX", "PPTM"):
                return _pptx(path, budget, policies)
        except (zipfile.BadZipFile, KeyError, OSError, ValueError) as exc:
            raise SourceUnavailable("Office 원본을 열 수 없습니다(암호·손상·형식 불일치).") from exc
        return _xlsx(path, fmt, budget, (dialect or {}).get("hidden") or DEFAULT_HIDDEN_POLICY, policies)
    if fmt in TEXT_FORMATS:
        return _text(path, fmt, settings, budget, dialect)
    if fmt == "EML":
        return _eml(path, budget, policies.get("mail_body") or "auto")
    if fmt in ("HTM", "HTML", "MHT", "MHTML"):
        return _html(path, fmt, budget, dialect)
    if fmt == "MSG":
        return _msg(path, budget, policies.get("mail_body") or "auto")
    if fmt == "ZIP":
        return _zip(path, budget)
    if fmt in IMAGE_FORMATS or fmt == "SVG":
        raise SourceUnavailable("이미지 원본에는 읽을 글자 층이 없습니다. 원문 대조 화면에서 사람이 원본 그림과 결과를 대조해야 합니다.")
    raise SourceUnavailable("이 형식은 원본 글자를 직접 읽는 방법이 없습니다. 원본 파일을 열어 확인해 주세요.")
