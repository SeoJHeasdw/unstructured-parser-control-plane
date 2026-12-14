"""데이터 표준: 표준 사전 넣기·조회, 용어 사전 점검, 한글명 → 영문 약어, 컬럼명 → 한글 후보. 외부 호출 없이 규칙으로만 계산한다."""
import re
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field as Body

from app.standards import naming, term_check
from app.standards.dictionary import ISSUES, KINDS, to_dict
from app.standards.folder import FolderError, listing, resolve
from app.standards.sheet_file import MAX_FILE_BYTES, SheetFileError, read_file
from app.standards.store import Busy, Conflict, StandardsStore, saved_at_text, summary
from app.standards.table import Field, TableError, read_pasted, read_rows
from app.standards.xlsx import workbook

router = APIRouter(prefix="/api/standards", tags=["data standards"])
KIND_LABELS = {"words": "표준 단어 사전", "terms": "표준 용어 사전"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_XLSX_ROWS = 200_000
ENTRY_COLUMNS = {
    "words": (("line", "줄"), ("id", "단어 ID"), ("name", "표준단어명"), ("abbr", "영문약어명"), ("english", "영문명"), ("synonyms", "이음동의어"),
              ("forbidden", "금칙어"), ("description", "단어 정의")),
    "terms": (("line", "줄"), ("id", "용어 ID"), ("name", "표준용어명"), ("words", "단어 조합"), ("abbr", "영문약어명"), ("english", "영문명"),
              ("domain", "도메인명"), ("description", "설명")),
}


class Pasted(BaseModel):
    text: str = ""
    has_header: bool | None = None
    columns: dict[str, int | None] | None = None


class SaveDictionary(Pasted):
    label: str = Body("", max_length=80)
    saved_by: str = Body("", max_length=40)
    base: str | None = None
    """화면이 보고 있던 지금 판의 지문(없으면 null). 주면 그 판일 때만 바꾼다."""


class Sheet(BaseModel):
    name: str = Body(..., max_length=100)
    headers: list[str] = Body(..., max_length=100)
    rows: list[list[str | int | None]]


class Workbook(BaseModel):
    sheets: list[Sheet] = Body(..., min_length=1, max_length=10)
    filename: str = Body("데이터표준.xlsx", max_length=120)


class Abbreviate(Pasted):
    source: Literal["paste", "terms"] = "paste"
    max_length: int = Body(naming.DEFAULT_MAX_LENGTH, ge=1, le=128)


class TermCheck(Pasted):
    max_length: int = Body(naming.DEFAULT_MAX_LENGTH, ge=1, le=128)
    filename: str = Body("용어점검.xlsx", max_length=120)


def _store(request: Request) -> StandardsStore:
    return request.app.state.standards


def _kind(kind: str) -> str:
    if kind not in KINDS:
        raise HTTPException(404, "words 또는 terms만 있습니다.")
    return kind


def _fields(fields: tuple[Field, ...]) -> list[dict]:
    return [{"key": item.key, "label": item.label, "required": item.required} for item in fields]


def _read(body: Pasted, fields: tuple[Field, ...]):
    try:
        return read_pasted(body.text, fields, has_header=body.has_header, columns=body.columns)
    except TableError as exc:
        raise HTTPException(422, str(exc))


def _shape(pasted, fields) -> dict:
    return {"headers": pasted.headers, "has_header": pasted.has_header, "header_line": pasted.header_line, "columns": pasted.columns,
            "fields": _fields(fields)}


def _sheets(filename: str, data: bytes) -> dict:
    try:
        sheets = read_file(filename, data)
        out = [{"name": name, "hidden": hidden, "lines": len(read_rows(text)), "text": text} for name, hidden, text in sheets]
    except (SheetFileError, TableError) as exc:
        raise HTTPException(422, str(exc))
    selected = next((index for index, sheet in enumerate(out) if not sheet["hidden"] and sheet["text"].strip()), 0)
    return {"filename": filename, "sheets": out, "selected": selected}


@router.post("/file")
async def read_sheet_file(request: Request, filename: str = Query(..., min_length=1, max_length=255)):
    """본문의 파일 바이트(application/octet-stream)를 시트마다 붙여넣기와 같은 글로 돌려준다. 저장하지 않는다."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
        raise HTTPException(415, "파일 내용을 그대로(application/octet-stream) 보내 주세요.")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_FILE_BYTES:
            raise HTTPException(422, f"파일이 너무 큽니다({MAX_FILE_BYTES // 1024 // 1024}MB까지).")
    return _sheets(filename, bytes(data))


class FolderFile(BaseModel):
    folder: int = Body(..., ge=0)
    path: str = Body(..., min_length=1, max_length=1000)


@router.get("/folder")
def folder_files(request: Request):
    """서버 PC의 가져올 폴더에 있는 표 파일. 브라우저 파일 전송이 막힌 PC는 여기에 넣은 파일을 고른다."""
    store = _store(request)
    if store.default_folder in store.folders:
        store.default_folder.mkdir(parents=True, exist_ok=True)
    files, truncated = listing(store.folders)
    return {"folders": [{"index": index, "path": str(path), "exists": path.is_dir()} for index, path in enumerate(store.folders)],
            "files": files, "truncated": truncated}


@router.post("/folder/read")
def read_folder_file(request: Request, body: FolderFile):
    """가져올 폴더의 파일 하나를 시트마다 글로 돌려준다(/file과 같은 모양). 파일은 바꾸지 않는다."""
    try:
        path = resolve(_store(request).folders, body.folder, body.path)
        if path.stat().st_size > MAX_FILE_BYTES:
            raise HTTPException(422, f"파일이 너무 큽니다({MAX_FILE_BYTES // 1024 // 1024}MB까지).")
        data = path.read_bytes()
    except FolderError as exc:
        raise HTTPException(404, str(exc))
    except PermissionError:
        raise HTTPException(409, "파일을 열 수 없습니다. 다른 프로그램이 잠갔는지 확인해 주세요.")
    return _sheets(path.name, data)


@router.get("/dictionary")
def dictionary(request: Request):
    """넣은 사전의 요약(건수·지문·사전 자체의 문제)과 사전마다 고를 열."""
    store = _store(request)
    return {kind: store.described(kind) for kind in KINDS} | {
        "fields": {kind: _fields(KINDS[kind][0]) for kind in KINDS}, "labels": KIND_LABELS, "issue_labels": ISSUES}


@router.get("/dictionary/{kind}/entries")
def entries(request: Request, kind: str, q: str = Query("", max_length=200), offset: int = Query(0, ge=0), limit: int = Query(200, ge=1, le=1000)):
    data = _store(request).read(_kind(kind))
    if not data:
        return {"total": 0, "matched": 0, "entries": []}
    terms = q.lower().split()
    def text(entry: dict) -> str:
        return " ".join(str(value) if not isinstance(value, list) else " ".join(value) for key, value in entry.items() if key != "line").lower()
    matched = [entry for entry in data["entries"] if all(term in text(entry) for term in terms)] if terms else data["entries"]
    return {"total": len(data["entries"]), "matched": len(matched), "entries": matched[offset:offset + limit]}


@router.post("/dictionary/{kind}/preview")
def preview(kind: str, body: Pasted):
    """붙여 넣은 사전을 저장하지 않고 읽어 본다."""
    fields, build, _ = KINDS[_kind(kind)]
    pasted = _read(body, fields)
    items, issues = build(pasted)
    return {**_shape(pasted, fields), **summary(kind, items, issues, headers=pasted.headers, columns=pasted.columns),
            "sample": [to_dict(item) for item in items[:20]]}


@router.put("/dictionary/{kind}")
def save(request: Request, kind: str, body: SaveDictionary):
    """붙여 넣은 사전으로 지금 사전을 통째로 바꾼다."""
    fields, build, _ = KINDS[_kind(kind)]
    pasted = _read(body, fields)
    items, issues = build(pasted)
    if not items:
        raise HTTPException(422, "저장할 항목이 없습니다. 이름 열을 확인해 주세요.")
    checked = {"base": body.base} if "base" in body.model_fields_set else {}
    try:
        return _store(request).save(kind, items, issues, headers=pasted.headers, columns=pasted.columns, label=body.label.strip(),
                                    saved_by=body.saved_by.strip(), saved_from=request.client.host if request.client else "", **checked)
    except Conflict as exc:
        current = exc.current or {}
        who = ", ".join(part for part in (current.get("saved_by"), saved_at_text(current.get("saved_at"))) if part)
        raise HTTPException(409, f"다른 사람이 먼저 {KIND_LABELS[kind]}을 바꿨습니다(판 {current.get('fingerprint') or '없음'}"
                                 f"{', ' + who if who else ''}). 화면을 새로 읽은 뒤 다시 저장해 주세요.")
    except Busy:
        raise HTTPException(503, "다른 저장이 아직 끝나지 않았습니다. 잠시 뒤 다시 저장해 주세요.")


def _versions(store: StandardsStore) -> dict:
    return {kind: (data or {}).get("fingerprint") for kind, data in ((kind, store.described(kind)) for kind in KINDS)}


@router.post("/abbreviate")
def abbreviate(request: Request, body: Abbreviate):
    """한글명마다 표준단어로 나눈 결과와 영문 약어. 줄은 붙여 넣은 순서 그대로(빈 줄 포함) 돌려준다."""
    store = _store(request)
    if not store.read("words"):
        raise HTTPException(409, "표준 단어 사전을 먼저 넣어 주세요.")
    lexicon = store.lexicon()
    if body.source == "terms":
        terms = store.items("terms")
        if not terms:
            raise HTTPException(409, "저장한 표준 용어 사전이 없습니다.")
        shape = {"headers": None, "has_header": None, "columns": None, "fields": _fields(naming.NAME_FIELDS)}
        inputs = [(term.line, term.name, term.abbr) for term in terms]
    else:
        pasted = _read(body, naming.NAME_FIELDS)
        shape = _shape(pasted, naming.NAME_FIELDS)
        inputs = [(line, pasted.cell(row, "name"), pasted.cell(row, "given")) for line, row in pasted.rows]
    rows = []
    for line, name, given in inputs:
        row = naming.abbreviate_one(name, lexicon, given=given, max_length=body.max_length)
        row["line"] = line
        rows.append(row)
    naming.mark_duplicates(rows)
    counts = {"total": 0, "ok": 0, "person": 0, "warn": 0}
    for row in rows:
        if "empty" in row["codes"]:
            continue
        counts["total"] += 1
        for code in row["codes"]:
            counts[code] = counts.get(code, 0) + 1
        if any(code in naming.NEEDS_PERSON for code in row["codes"]):
            counts["person"] += 1
        elif any(code in naming.WARNINGS for code in row["codes"]):
            counts["warn"] += 1
        else:
            counts["ok"] += 1
    return {**shape, "rows": rows, "counts": counts, "new_words": naming.new_words(rows), "max_length": body.max_length, "code_labels": naming.CODES,
            "needs_person": list(naming.NEEDS_PERSON), "warnings": list(naming.WARNINGS), "dictionary": _versions(store)}


def _check_terms(request: Request, body: TermCheck):
    store = _store(request)
    if not store.read("words"):
        raise HTTPException(409, "표준 단어 사전을 먼저 넣어 주세요.")
    pasted = _read(body, term_check.CHECK_FIELDS)
    return store, pasted, term_check.check(pasted, store.lexicon(), body.max_length)


@router.post("/terms/check")
def check_terms(request: Request, body: TermCheck):
    """붙여 넣은 용어 사전 시트를 단어 사전과 맞춰 본다. 줄마다 점검 내용과 빈 칸에 채울 값."""
    store, pasted, rows = _check_terms(request, body)
    return {**_shape(pasted, term_check.CHECK_FIELDS), "rows": rows, "counts": term_check.counts(rows), "new_words": naming.new_words(rows),
            "code_labels": term_check.CODES, "needs_person": list(term_check.NEEDS_PERSON), "warnings": list(term_check.WARNINGS),
            "fills": list(term_check.FILLS), "max_length": body.max_length, "dictionary": _versions(store)}


@router.post("/terms/check/xlsx")
def check_terms_xlsx(request: Request, body: TermCheck):
    """붙여 넣은 시트 그대로에 빈 칸만 채우고 점검 열을 더한 Excel. 신규 단어 후보 시트를 함께 담는다."""
    _, pasted, rows = _check_terms(request, body)
    headers, values = term_check.sheet(pasted, rows)
    sheets = [("용어 점검", headers, values)]
    found = naming.new_words(rows)
    if found:
        sheets.append(("신규 단어 후보", ["사전에 없는 말", "나온 줄 수", "예시 용어", "나온 줄"],
                       [[item["text"], item["count"], ", ".join(item["names"]), ", ".join(map(str, item["lines"])) + (" …" if item["count"] > len(item["lines"]) else "")]
                        for item in found]))
    return _download(workbook(sheets), body.filename)


@router.post("/interpret")
def interpret(request: Request, body: Pasted):
    """컬럼명마다 약어로 나눈 결과, 한글 후보, 맞는 표준 용어(약어가 같음·한글명이 같음)."""
    store = _store(request)
    if not store.read("words"):
        raise HTTPException(409, "표준 단어 사전을 먼저 넣어 주세요.")
    lexicon = store.lexicon()
    pasted = _read(body, naming.COLUMN_FIELDS)
    rows, counts = [], {"total": 0}
    for line, row in pasted.rows:
        result = naming.interpret_one(pasted.cell(row, "column"), lexicon)
        result["line"] = line
        rows.append(result)
        if result["status"] != "empty":
            counts["total"] += 1
            counts[result["status"]] = counts.get(result["status"], 0) + 1
    return {**_shape(pasted, naming.COLUMN_FIELDS), "rows": rows, "counts": counts, "code_labels": naming.CODES,
            "dictionary": _versions(store)}


def _download(data: bytes, filename: str) -> Response:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", filename).strip() or "데이터표준"
    name = name if name.lower().endswith(".xlsx") else name + ".xlsx"
    ascii_name = "".join(char if char.isascii() and (char.isalnum() or char in "-_.") else "_" for char in name)
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"})


@router.post("/xlsx")
def to_xlsx(body: Workbook):
    """화면이 만든 표(시트·머리글·행)를 Excel 통합문서로 돌려준다. 저장하지 않는다."""
    if sum(len(sheet.rows) for sheet in body.sheets) > MAX_XLSX_ROWS:
        raise HTTPException(422, f"한 번에 {MAX_XLSX_ROWS:,}행까지 내려받을 수 있습니다.")
    return _download(workbook([(sheet.name, sheet.headers, sheet.rows) for sheet in body.sheets]), body.filename)


@router.get("/dictionary/{kind}/xlsx")
def dictionary_xlsx(request: Request, kind: str):
    """저장한 사전 전체와 사전 자체 점검을 Excel로."""
    data = _store(request).read(_kind(kind))
    if not data:
        raise HTTPException(404, "저장한 사전이 없습니다.")
    def value(entry: dict, key: str):
        item = entry.get(key, "")
        return ", ".join(item) if isinstance(item, list) else item
    columns = [(key, label) for key, label in ENTRY_COLUMNS[kind]
               if key in ("line", "name", "abbr") or any(value(entry, key) not in ("", None) for entry in data["entries"])]
    sheets = [(KIND_LABELS[kind], [label for _, label in columns], [[value(entry, key) for key, _ in columns] for entry in data["entries"]])]
    if data["issues"]:
        sheets.append(("사전 자체 점검", ["줄", "이름", "문제", "내용"],
                       [[issue["line"], issue["name"], ISSUES.get(issue["code"], issue["code"]), issue["detail"]] for issue in data["issues"]]))
    suffix = f"_{data['label']}" if data.get("label") else ""
    return _download(workbook(sheets), f"{KIND_LABELS[kind].replace(' ', '')}{suffix}_{data['fingerprint']}.xlsx")
