"""데이터 표준: 표준 사전 넣기·조회, 용어 사전 점검, 한글명 → 영문 약어, 컬럼명 → 한글 후보. 업무 근거 검색과 컬럼 제안."""
from collections import Counter
from datetime import date
import re
import secrets
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path as Segment, Query, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field as Body, PositiveInt

from app.standards import naming, term_check, workflow, evidence, columns, reader, assist, library, links, import_sheet
from app.standards import practice, relations, designs, column_filters, usage, register, registration_agent, similar, rules
from app.standards import recommendation_board, recommendation_jobs, recommendation_metrics, recommendation_review
from app.standards import recommendations, registration_metrics, registration_stream, undo, works
from app.standards.dictionary import ISSUES, KINDS, build_words, comparable, is_deleted, read_items, to_dict, source_path, domain_label, name_key
from app.standards.folder import FolderError, listing, resolve
from app.standards.sheet_file import SheetFileError, read_file
from app.standards.store import StandardsStore, summary
from app.standards.table import Field, TableError, read_pasted, read_rows
from app.standards.xlsx import workbook

router = APIRouter(tags=["data standards"])
KIND_LABELS = {"words": "표준 단어 사전", "terms": "표준 용어 사전", "domains": "도메인 사전"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_XLSX_ROWS = 200_000
ENTRY_COLUMNS = {
    "words": (("line", "줄"), ("id", "단어 ID"), ("name", "단어명"), ("classifier", "분류어 여부"), ("description", "단어 정의"),
              ("english", "영문"), ("abbr", "영문 약어"), ("synonyms", "동의어"), ("similar", "유의어"), ("forbidden", "금칙어"),
              ("note", "비고"), ("systems", "관련 시스템"), ("usage", "용어 연결 현황"), ("deleted", "DEL_YN")),
    "terms": (("line", "줄"), ("id", "용어 ID"), ("name", "용어"), ("english", "영문명"), ("abbr", "영문 약어"), ("description", "용어 설명"),
              ("note", "비고"), ("systems", "관련 시스템"), ("sources", "원천 매핑 현황"), ("words", "단어 조합"), ("domain", "도메인"),
              ("deleted", "DEL_YN")),
    "domains": (("name", "도메인 그룹"), ("domain", "표준 도메인"), ("format", "형식"), ("type", "TYPE"), ("length", "LENGTH"),
                ("note", "비고"), ("deleted", "DEL_YN")),
}


class Pasted(BaseModel):
    text: str = ""
    has_header: bool | None = None
    columns: dict[str, int | None] | None = None


class CellEdit(BaseModel):
    line: int = Body(..., ge=1)
    values: dict[str, str] = Body(..., min_length=1)


class Proposal(Pasted):
    edits: list[CellEdit] = Body(default_factory=list)
    label: str = Body("", max_length=120)
    saved_by: str = Body(..., min_length=1, max_length=40)
    base: str | None
    mode: Literal["add", "edit", "delete", "merge", "replace", "cells"] = "merge"
    prefixes: dict[int, str] = Body(default_factory=dict)
    reasons: dict[int, Annotated[str, Body(max_length=1000)]] = Body(default_factory=dict)
    original_line: int | None = Body(None, ge=1)
    original: str = Body("", max_length=1000)


class ReviewSelection(BaseModel):
    corrections: dict[PositiveInt, dict[str, str]] = Body(default_factory=dict, max_length=500)
    ids: list[int] = Body(default_factory=list, max_length=500)
    all_pending: int | None = Body(None, ge=1)
    batch: int = Body(..., ge=1)


class Review(ReviewSelection):
    impact: str = ""
    replacements: dict[int, str] = Body(default_factory=dict)
    reviewer: str = Body(..., min_length=1, max_length=40)
    decision: Literal["approved", "rejected"]
    note: str = Body("", max_length=500)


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
        raise HTTPException(404, "words, terms, domains만 있습니다.")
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


def _sheets(filename: str, data: bytes, progress=None) -> dict:
    try:
        sheets = read_file(filename, data, progress)
        out = [{"name": name, "hidden": hidden, "lines": len(read_rows(text)), "text": text} for name, hidden, text in sheets]
    except (SheetFileError, TableError) as exc:
        raise HTTPException(422, str(exc))
    selected = next((index for index, sheet in enumerate(out) if not sheet["hidden"] and sheet["text"].strip()), 0)
    return {"filename": filename, "sheets": out, "selected": selected}


@router.post("/file")
async def read_sheet_file(request: Request, filename: str = Query(..., min_length=1, max_length=255),
                          transfer: str = Query("", max_length=64)):
    """본문의 파일 바이트(application/octet-stream)를 시트마다 붙여넣기와 같은 글로 돌려준다. 저장하지 않는다."""
    transfers = _store(request).transfers

    def progress(stage, done, total):
        transfers[transfer] = {"stage": stage, "percent": int(100 * done / total) if total else None}

    try:
        return await run_in_threadpool(_sheets, filename, await _raw_file(request), progress if transfer else None)
    finally:
        transfers.pop(transfer, None)


@router.get("/file/progress")
def upload_progress(request: Request, transfer: str = Query(..., min_length=1, max_length=64)):
    return _store(request).transfers.get(transfer, {})


async def _raw_file(request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/octet-stream":
        raise HTTPException(415, "파일 내용을 그대로(application/octet-stream) 보내 주세요.")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
    return bytes(data)


class FolderFile(BaseModel):
    folder: int = Body(..., ge=0)
    path: str = Body(..., min_length=1, max_length=1000)


@router.get("/folder")
def folder_files(request: Request):
    """서버 PC의 가져올 폴더에 있는 표 파일. 브라우저 파일 전송이 막힌 PC는 여기에 넣은 파일을 고른다."""
    store = _store(request)
    for folder in (store.files, store.default_folder):
        if folder in store.folders:
            folder.mkdir(parents=True, exist_ok=True)
    files, truncated = listing(store.folders)
    return {"folders": [{"index": index, "path": str(path), "exists": path.is_dir()} for index, path in enumerate(store.folders)],
            "files": files, "truncated": truncated}


@router.post("/folder/read")
def read_folder_file(request: Request, body: FolderFile):
    """가져올 폴더의 파일 하나를 시트마다 글로 돌려준다(/file과 같은 모양). 파일은 바꾸지 않는다."""
    try:
        path = resolve(_store(request).folders, body.folder, body.path)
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
        "practice_available": not isinstance(store, practice.PracticeStore) and practice.available(),
        "fields": {kind: _fields(KINDS[kind][0]) for kind in KINDS}, "labels": KIND_LABELS, "issue_labels": ISSUES}


@router.get("/dictionary/compose")
def compose(request: Request, name: str = Query("", max_length=300), words: str = Query("", max_length=600)):
    store = _store(request)
    with store.session() as db:
        book = links.catalog(store, db)
        parts = book.parts({"name": name, "words": words})
        last = name_key(parts[-1]) if parts else ""
        return {"words": "+".join(parts), "name": " ".join(parts),
                "abbr": links.computed(book.words, parts, "abbr"), "english": links.computed(book.words, parts, "english"),
                "unknown": [p for p in parts if name_key(p) not in book.words and not p.isdigit()],
                "classifier": book.words.get(last, {}).get("classifier") == "Y",
                "domains": [domain_label(d) for d in book.domains.values() if last == name_key(d["name"])]}


def _entry_value(field, entry):
    values = entry.get(field, "")
    if field == "sources":
        return ", ".join(map(source_path, values))
    return ", ".join(values) if isinstance(values, list) else "" if values is None else str(values)


def _with_values(kind, entries, words):
    """화면·내려받기에 보일 줄: 도메인은 빈 형식을 채우고, 계산 열(관련 시스템·용어 연결 현황)을 붙인다."""
    rows = []
    for entry in entries:
        row = dict(entry)
        if kind == "domains":
            filled = comparable(kind, entry)
            row.update((key, filled[key]) for key in ("format", "type", "length"))
        elif kind == "terms":
            row["systems"] = usage.term_systems(entry)
        elif words is not None:
            row["systems"], row["usage"] = words.get(name_key(entry["name"]), ("", 0))
        rows.append(row)
    return rows


def _entry_index(store, db, kind, data):
    words = usage.word_values(db) if kind == "words" else None
    cached = store.entry_indexes.get(kind)
    if cached and cached[0] is data and cached[1] == words:
        return cached[2]
    rows = []
    systems = {False: Counter(), True: Counter()}
    missing = Counter()
    removed = 0
    for entry in _with_values(kind, data["entries"], words):
        gone = is_deleted(entry)
        removed += gone
        names = None
        pending = False
        if kind == "terms":
            names = {name_key(row["system"]) for row in entry.get("sources", [])}
            pending = not names or "" in names
            systems[gone].update(names - {""})
            missing[gone] += pending
        text = " ".join(" ".join(map(source_path, v)) if k == "sources" else str(v)
                        for k, v in entry.items() if k != "line").lower()
        rows.append((entry, gone, names, pending, text))
    result = rows, removed, systems, missing
    store.entry_indexes[kind] = (data, words, result)
    return result


@router.get("/dictionary/{kind}/entries")
def entries(request: Request, kind: str, q: str = Query("", max_length=200), offset: int = Query(0, ge=0),
            limit: int = Query(200, ge=1, le=1000), system: str = Query("", max_length=200), incomplete: bool = False,
            column_filter: str = "", facet: str = "", value_q: str = Query("", max_length=200),
            deleted: Literal["", "include", "only"] = ""):
    """승인본 목록. 삭제(DEL_YN=Y)한 항목은 deleted가 include·only일 때만 보인다."""
    fields = {field: lambda row, field=field: _entry_value(field, row) for field, _ in ENTRY_COLUMNS[_kind(kind)]}
    criteria = column_filters.read(column_filter, fields, facet)
    criteria.pop(facet, None)
    store = _store(request)
    with store.session() as db:
        data = store.read(kind, db, deleted=True)
        if not data:
            return {"values": [], "partial": False} if facet else {"total": 0, "matched": 0, "entries": [], "deleted": 0}
        rows, removed, counts, missing = _entry_index(store, db, kind, data)
        terms = q.lower().split()
        wanted = name_key(system)
        only = deleted == "only"
        matched = []
        for entry, gone, names, pending, text in rows:
            if deleted != "include" and gone != only:
                continue
            if names is not None and ((wanted and wanted not in names) or (incomplete and not pending)):
                continue
            if terms and not all(term in text for term in terms):
                continue
            if not criteria or column_filters.matches(entry, fields, criteria):
                matched.append(entry)
        if facet:
            return column_filters.options((fields[facet](row) for row in matched), value_q)
        page = matched[offset:offset + limit]
        if kind == "terms" and page:
            book = links.catalog(store, db)
            page = [{**entry, **book.describe(entry, spelling=True)} for entry in page]
        if kind == "words" and page:
            waiting = similar.requested(db, "pending")
            page = [{**entry, "usage_terms": usage.word_terms(db, entry["name"]),
                     "similar_pending": waiting.get(name_key(entry["name"]), [])} for entry in page]
        result = {"total": len(data["entries"]) - removed, "matched": len(matched), "entries": page, "deleted": removed}
        if kind == "terms":
            result.update(systems=counts[False] + counts[True] if deleted == "include" else counts[only],
                          incomplete=sum(missing.values()) if deleted == "include" else missing[only])
        if kind == "words":
            result["sync"] = usage.state(store, db)
        return result


@router.get("/dictionary/sync")
def sync_state(request: Request):
    store = _store(request)
    with store.session() as db:
        return usage.state(store, db)


@router.post("/dictionary/sync")
def sync_usage(request: Request, by: str = Query("", max_length=40)):
    """단어 ID와 단어·용어 연결, 원천 마스터의 매핑 상태를 승인된 사전에 맞춘다."""
    return usage.sync(_store(request), by)


class Restore(BaseModel):
    lines: list[int] = Body(..., min_length=1, max_length=500)
    reviewer: str = Body(..., min_length=1, max_length=40)
    note: str = Body("", max_length=500)


@router.post("/dictionary/{kind}/restore")
def restore(request: Request, kind: str, body: Restore):
    store = _store(request)
    _admin(request, store)
    return workflow.restore(store, _kind(kind), body.lines, body.reviewer, body.note, request.client.host if request.client else "")


class Undo(BaseModel):
    change: int = Body(..., ge=1)
    whole: bool = False


class UndoApply(Undo):
    version: str = Body(..., min_length=1, max_length=64)
    replacements: dict[int, str] = Body(default_factory=dict)
    reviewer: str = Body(..., min_length=1, max_length=40)
    note: str = Body("", max_length=500)


@router.post("/undo/preview")
def undo_preview(request: Request, body: Undo):
    """승인된 변경 한 건(또는 그 신청 묶음 전체)을 되돌리면 바뀌는 것. 저장하지 않는다."""
    return undo.preview(_store(request), body.change, body.whole)


@router.post("/undo")
def undo_apply(request: Request, body: UndoApply):
    store = _store(request)
    _admin(request, store)
    return undo.apply(store, body, request.client.host if request.client else "")


@router.post("/dictionary/{kind}/preview")
def preview(request: Request, kind: str, body: Pasted):
    """붙여 넣은 사전을 저장하지 않고 읽어 본다."""
    fields = KINDS[_kind(kind)][0]
    pasted, info = import_sheet.prepare(kind, _read(body, fields))
    items, issues = read_items(kind, pasted)
    blocked = workflow.blocking_error(issues)
    if kind == "terms" and items and not blocked:
        blocked = workflow.preview_terms(_store(request), parsed=(items, issues))[0] or None
    return {**_shape(pasted, fields), **summary(kind, items, issues, headers=pasted.headers, columns=pasted.columns),
            "sample": [to_dict(item) for item in items[:20]], "blocking_error": blocked, **info}


class EntryCheck(Pasted):
    edits: list[CellEdit] = Body(default_factory=list)
    base: str | None = None
    original_line: int | None = None


@router.post("/dictionary/terms/check")
def check_term(request: Request, body: EntryCheck):
    pasted = None if body.edits else _read(body, KINDS["terms"][0])
    conflict, notes = workflow.preview_terms(_store(request), pasted=pasted, check=body)
    return {"conflict": conflict, "notice": " / ".join(notes)}


@router.post("/dictionary/words/check")
def check_word(request: Request, body: EntryCheck):
    if body.edits:
        current = _store(request).read("words") or {}
        if body.base != current.get("fingerprint"):
            return {"conflict": "단어 사전이 변경됐습니다. 최신 승인본을 확인하세요."}
        try:
            existing = links.index("words", current)
            changes = workflow.cell_changes("words", existing, body.edits, None)
            workflow.validate_word_changes(existing, changes)
        except HTTPException as exc:
            return {"conflict": exc.detail}
        return {"conflict": ""}
    words, _ = build_words(_read(body, KINDS["words"][0]))
    if len(words) != 1:
        raise HTTPException(422, "단어 하나를 입력하세요.")
    item = to_dict(words[0])
    current = (_store(request).read("words") or {}).get("entries", [])
    existing = {entry["line"]: entry for entry in current if entry["line"] != body.original_line}
    key = name_key(item["name"])
    if any(name_key(entry["name"]) == key for entry in existing.values()):
        return {"conflict": "이미 등록한 단어입니다. 단어 사전에서 수정하세요."}
    promoted = []
    try:
        if body.original_line is None:
            promoted = workflow.released(list(existing.values()), item)
            existing.update((after["line"], after) for _, _, _, after, _ in promoted)
        workflow.check_words([*existing.values(), item], {key})
    except HTTPException as exc:
        return {"conflict": exc.detail}
    owners = ", ".join(f"‘{name}’" for _, name, *_ in promoted)
    return {"conflict": "", "notice": owners and f"{owners}의 동의어로 등록된 말입니다. 승인되면 동의어에서 빼고 표준 단어로 등록합니다."}


@router.post("/dictionary/{kind}/proposals")
def propose(request: Request, kind: str, body: Proposal):
    fields = KINDS[_kind(kind)][0]
    pasted = None if body.mode in ("delete", "cells") else _read(body, fields)
    return workflow.propose(_store(request), kind, body, pasted, request.client.host if request.client else "")


@router.get("/batches")
def batches(request: Request):
    return workflow.batches(_store(request))


@router.get("/batches/{batch}/pending")
def pending_items(request: Request, batch: int):
    with _store(request).session() as db:
        return [dict(row) for row in db.execute(
            "SELECT id,name FROM changes WHERE batch=? AND status='pending' ORDER BY id", (batch,))]


@router.get("/changes")
def changes(request: Request, status: Literal["pending", "history"] = "pending", batch: int | None = None,
            q: str = Query("", max_length=200), offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500),
            action: Literal["", "add", "edit", "delete", "restore", "warning"] = "", kind: Literal["", "terms", "words", "domains"] = "",
            column_filter: str = "", facet: str = "", value_q: str = Query("", max_length=200)):
    return workflow.change_list(_store(request), status, batch, q, offset, limit, action, kind, column_filter, facet, value_q)


@router.post("/dictionary/{kind}/inspect")
def inspect_sheet(request: Request, kind: str, body: Pasted, offset: int = Query(0, ge=0)):
    pasted, _ = import_sheet.prepare(kind, _read(body, KINDS[_kind(kind)][0]))
    return import_sheet.inspect(pasted, request.app.state.standards_chat(), offset)


@router.post("/review/impact")
def impact(request: Request, body: ReviewSelection):
    return workflow.preview_review(_store(request), body)


def _admin(request: Request, store: StandardsStore):
    key = request.headers.get("X-Standards-Key", "")
    if not key or not secrets.compare_digest(key.encode(), store.admin_key().encode()):
        raise HTTPException(403, "관리자 키가 맞지 않습니다.")


@router.post("/review")
def review(request: Request, body: Review):
    store = _store(request)
    _admin(request, store)
    return workflow.review(store, body, request.client.host if request.client else "")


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
    pasted, _ = import_sheet.prepare("terms", _read(body, term_check.CHECK_FIELDS))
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
    return _download(request, workbook(sheets), body.filename)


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


def _download(request: Request, data: bytes, filename: str) -> Response:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", filename).strip(" .") or "데이터표준"
    name = name if name.lower().endswith(".xlsx") else name + ".xlsx"
    ascii_name = "".join(char if char.isascii() and (char.isalnum() or char in "-_.") else "_" for char in name)
    headers = {"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
               "Access-Control-Expose-Headers": "X-Standards-Saved"}
    try:
        headers["X-Standards-Saved"] = quote(library.save_result(_store(request), name, data))
    except (OSError, HTTPException):
        pass
    return Response(data, media_type=XLSX, headers=headers)


@router.post("/xlsx")
def to_xlsx(request: Request, body: Workbook):
    """화면이 만든 표(시트·머리글·행)를 Excel 통합문서로 돌려준다. 기준 폴더의 결과에도 저장한다."""
    if sum(len(sheet.rows) for sheet in body.sheets) > MAX_XLSX_ROWS:
        raise HTTPException(422, f"한 번에 {MAX_XLSX_ROWS:,}행까지 내려받을 수 있습니다.")
    return _download(request, workbook([(sheet.name, sheet.headers, sheet.rows) for sheet in body.sheets]), body.filename)


def _dictionary_sheet(store, db, kind, data, title):
    words = usage.word_values(db) if kind == "words" else None
    rows = _with_values(kind, data["entries"] if data else [], words)
    columns = [(key, label) for key, label in ENTRY_COLUMNS[kind] if key != "line"]
    if kind == "terms":
        book = links.catalog(store, db)
        columns.insert(-2, ("word_ids", "구성 단어 ID"))
        for row in rows:
            row["word_ids"] = usage.word_ids(book, row)
    return (title, [label for _, label in columns],
            [[_entry_value(key, row) or ("N" if key == "deleted" else "") for key, _ in columns] for row in rows])


@router.get("/dictionary/xlsx")
def combined_dictionary_xlsx(request: Request):
    store = _store(request)
    with store.session() as db:
        sheets = [_dictionary_sheet(store, db, kind, store.read(kind, db, deleted=True), title)
                  for kind, title in (("terms", "용어사전"), ("words", "단어사전"), ("domains", "도메인사전"))]
    return _download(request, workbook(sheets), f"통합사전(용어,단어,도메인)_{date.today():%Y%m%d}.xlsx")


@router.get("/dictionary/{kind}/xlsx")
def dictionary_xlsx(request: Request, kind: str):
    """저장한 사전 전체(삭제한 항목은 DEL_YN=Y)와 사전 자체 점검을 Excel로. 계산 열은 마지막 동기화 값이다."""
    store = _store(request)
    with store.session() as db:
        data = store.read(_kind(kind), db, deleted=True)
        if not data:
            raise HTTPException(404, "저장한 사전이 없습니다.")
        sheets = [_dictionary_sheet(store, db, kind, data, KIND_LABELS[kind])]
        connected = db.execute("SELECT word,name FROM word_terms ORDER BY word,term").fetchall() if kind == "words" else []
    if connected:
        words = {name_key(row["name"]): row for row in data["entries"] if not is_deleted(row)}
        sheets.append(("용어 연결", ["단어 ID", "단어명", "용어"],
                       [[words[row["word"]].get("id", ""), words[row["word"]]["name"], row["name"]] for row in connected if row["word"] in words]))
    if data["issues"]:
        sheets.append(("사전 자체 점검", ["줄", "이름", "문제", "내용"],
                       [[issue["line"], issue["name"], ISSUES.get(issue["code"], issue["code"]), issue["detail"]] for issue in data["issues"]]))
    suffix = f"_{data['label']}" if data.get("label") else ""
    return _download(request, workbook(sheets), f"{KIND_LABELS[kind].replace(' ', '')}{suffix}_{date.today():%Y%m%d}.xlsx")


class Note(BaseModel):
    folder: str = Body("", max_length=500)
    title: str = Body(..., min_length=1, max_length=255)
    domain: str = Body(..., min_length=1, max_length=80)
    text: str = Body(..., min_length=1, max_length=200_000)


class Advice(BaseModel):
    source: int | None = None
    system: str = Body("", max_length=200)
    column: str = Body(..., min_length=1, max_length=200)
    table: str = Body("", max_length=500)
    domain: str = Body("", max_length=80)
    sample: str = Body("", max_length=1000)
    datatype: str = Body("", max_length=200)
    hint: str = Body("", max_length=200)
    korean: str = Body("", max_length=200)
    generate: bool = False
    allow_inference: bool = False
    allow_name: bool = False


class FolderNote(BaseModel):
    domain: str = Body(..., min_length=1, max_length=80)
    path: str = Body("", max_length=500)
    note: str | None = Body("", max_length=300)


class FolderTrash(BaseModel):
    domain: str = Body(..., min_length=1, max_length=80)
    path: str = Body("", max_length=500)
    sources: list[PositiveInt]


class SourceMove(BaseModel):
    domain: str = Body(..., min_length=1, max_length=80)
    folder: str = Body("", max_length=500)


class FolderMove(BaseModel):
    domain: str = Body(..., min_length=1, max_length=80)
    path: str = Body("", max_length=500)
    to_domain: str = Body(..., min_length=1, max_length=80)
    to_path: str = Body("", max_length=500)


class TermEvidence(BaseModel):
    line: int = Body(..., ge=1)
    version: str = Body(..., min_length=1)
    source: int = Body(..., ge=1)
    digest: str = Body(..., min_length=1)
    passage: int = Body(..., ge=1)
    quote: str = Body(..., min_length=1)
    enabled: bool


@router.get("/relations")
def explore(request: Request, kind: Literal["terms", "domains", "words", "origin", "source"],
            line: int = 0, path: str = "", version: str = ""):
    return relations.explore(_store(request), kind, line, path, version)


@router.post("/relations/evidence")
def pin_evidence(request: Request, body: TermEvidence):
    return relations.pin(_store(request), body)


@router.get("/sources")
def sources(request: Request, retry_errors: bool = False, scan: bool = True):
    """업무 자료 목록. 폴더 확인이 길어지면 지금 색인으로 먼저 답하고 sync.running을 참으로 준다. scan이 거짓이면 색인만 읽는다."""
    store = _store(request)
    state = library.refresh(store, retry_errors=retry_errors) if scan or retry_errors else store.syncer.state()
    return {"sources": evidence.catalog(store), "folders": library.folders(store), "root": str(store.library),
            "connected": bool(request.app.state.standards_chat()), "sync": state}


@router.get("/sources/progress")
def sources_progress(request: Request):
    """업무 자료를 읽는 작업의 진행. 폴더나 DB를 읽지 않는다."""
    return _store(request).syncer.state()


@router.post("/folders")
def save_folder(request: Request, body: FolderNote):
    return library.save_folder(_store(request), body.domain, body.path, body.note)


@router.delete("/folders")
def remove_folder(request: Request, domain: str = Query(..., min_length=1, max_length=80), path: str = Query("", max_length=500)):
    return library.remove_folder(_store(request), domain, path)


@router.post("/folders/trash")
def trash_folder(request: Request, body: FolderTrash):
    return library.trash_folder(_store(request), body.domain, body.path, body.sources)


@router.post("/folders/move")
def move_folder(request: Request, body: FolderMove):
    return library.move_folder(_store(request), body.domain, body.path, body.to_domain, body.to_path)


@router.post("/sources/note")
def add_note(request: Request, body: Note):
    return library.save_note(_store(request), body.domain, body.folder, body.title, body.text)


@router.post("/sources/file")
async def add_file(request: Request, filename: str = Query(..., min_length=1, max_length=255),
                   domain: str = Query(..., min_length=1, max_length=80), folder: str = Query("", max_length=500)):
    data = await _raw_file(request)
    return await run_in_threadpool(lambda: library.save(_store(request), domain, folder, filename, data))


@router.post("/sources/{source}/move")
def move_source(request: Request, source: int, body: SourceMove):
    return library.move_file(_store(request), source, body.domain, body.folder)


@router.post("/sources/{source}/copy")
def copy_source(request: Request, source: int, body: SourceMove):
    return library.copy_file(_store(request), source, body.domain, body.folder)


@router.delete("/sources/{source}")
def remove_source(request: Request, source: int, digest: str = ""):
    return library.remove_file(_store(request), source, digest)


@router.get("/sources/{source}/reader")
def source_reader(request: Request, source: int, passage: int | None = Query(None, ge=1)):
    return reader.preview(_store(request), source, passage)


@router.get("/sources/{source}/original")
def source_file(request: Request, source: int, inline: bool = Query(False)):
    title, data = reader.original(_store(request), source)
    pdf = inline and title.lower().endswith(".pdf")
    image = next((media for suffix, media in library.IMAGES.items() if title.lower().endswith(suffix)), None) if inline else None
    headers = {"Content-Disposition": ("inline" if pdf or image else "attachment") + "; filename*=UTF-8''" + quote(title, safe=""),
               "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
    if pdf:
        headers["Content-Security-Policy"] = "frame-ancestors 'self'"
    elif image:
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return Response(data, media_type="application/pdf" if pdf else image or "application/octet-stream", headers=headers)


@router.get("/sources/{source}/pages/{page}")
def source_page(request: Request, source: int, page: int):
    _, image = reader.original(_store(request), source, page)
    return Response(image, media_type="image/png", headers={"Cache-Control": "no-store"})


def _viewer(request: Request):
    viewer = getattr(request.app.state, "standards_viewer", None)
    if viewer is None:
        raise HTTPException(404, "이 서버에서는 원본 보기를 쓸 수 없습니다.")
    return viewer


def _drawn(call):
    try:
        return call()
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/sources/{source}/sheet")
def source_sheet(request: Request, source: int, sheet: str | None = Query(None, max_length=31),
                 cell: str = Query("A1", max_length=10)):
    viewer = _viewer(request)
    path = reader.file(_store(request), source, ("xlsx", "xlsm"))
    return _drawn(lambda: viewer.sheet(path, sheet, cell))


@router.get("/sources/{source}/media")
def source_media(request: Request, source: int, part: str = Query(..., min_length=4, max_length=300)):
    viewer = _viewer(request)
    path = reader.file(_store(request), source, ("xlsx", "xlsm"))
    data, kind = _drawn(lambda: viewer.media(path, part))
    return Response(data, media_type=kind, headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff",
                                                    "Cross-Origin-Resource-Policy": "same-origin"})


@router.get("/sources/{source}/pages/{page}/find")
def source_page_find(request: Request, source: int, page: int = Segment(..., ge=1, le=100_000),
                     text: str = Query(..., max_length=200), ignore_spaces: bool = Query(False)):
    viewer = _viewer(request)
    path = reader.file(_store(request), source, ("pdf",))
    return _drawn(lambda: viewer.find(path, page, text, ignore_spaces))


@router.get("/sources/{source}/links")
def linked_sources(request: Request, source: int, focus: str = Query("", max_length=200)):
    return reader.links(_store(request), source, focus)


class SourceLink(BaseModel):
    target: int = Body(..., ge=1)
    enabled: bool


@router.post("/sources/{source}/links")
def link_sources(request: Request, source: int, body: SourceLink):
    return reader.connect(_store(request), source, body.target, body.enabled)


@router.get("/sources/{source}/sheet-excerpts")
def sheet_excerpts(request: Request, source: int, sheet: str = Query(..., min_length=1, max_length=255),
                   first: int = Query(..., ge=1, le=1048576), count: int = Query(1, ge=1, le=12),
                   after: int = Query(0, ge=0, le=2**63-1)):
    with _store(request).session() as db:
        if reader.metadata(db, source)["format"] not in ("xlsx", "xlsm", "csv", "tsv"):
            raise HTTPException(422, "표 자료를 선택하세요.")
        hits = evidence.sheet_excerpts(db, source, sheet, first, count, after=after, limit=13)
    return {"items": hits[:12], "next": hits[11]["id"] if len(hits) > 12 else None}


@router.get("/evidence")
def search_evidence(request: Request, domain: str = Query(..., min_length=1, max_length=80),
                    q: str = Query("", max_length=250), source: int | None = None):
    return evidence.search(_store(request), domain, q, source, limit=20)


@router.get("/updates")
def updates(request: Request):
    with _store(request).session() as db:
        return dict(db.execute("SELECT topic,version FROM updates"))


class ColumnInput(Pasted):
    shared: bool = False
    label: str = Body("", max_length=300)
    system: str = Body("", max_length=200)
    source: int | None = None
    area: str = Body("", max_length=80)
    samples: bool = False
    table: str = Body("", max_length=200)


@router.post("/columns/shape")
def column_shape(body: Pasted):
    return _shape(_read(body, columns.FIELDS), columns.FIELDS)


@router.post("/columns")
def map_columns(request: Request, body: ColumnInput):
    if body.samples:
        try:
            rows = columns.from_samples(_store(request), read_rows(body.text), body.table)
        except TableError as exc:
            raise HTTPException(422, str(exc))
        shape = {"headers": None, "columns": None, "fields": [], "has_header": True, "header_line": 1}
    else:
        pasted = _read(body, columns.FIELDS)
        shape = _shape(pasted, columns.FIELDS)
        rows = columns.mapping(_store(request), pasted)
    if body.shared:
        return {**shape, **designs.create(_store(request), body, rows)}
    return {**shape, "rows": rows}


class Filters(BaseModel):
    column_filter: str = ""
    q: str = Body("", max_length=200)
    state: Literal["", "ready", "missing", "ai", "reviewed", "linked", "pending", "approved", "rejected", "deleted"] = ""
    system: str = ""
    table: str = ""
    empty: bool = False


class RowVersion(BaseModel):
    line: int
    version: int


class OriginQuote(BaseModel):
    source: int
    passage: int
    quote: str = Body("", max_length=2000)


class RowEdit(RowVersion):
    target: OriginQuote | None = None
    inference: Literal["", "AI 표본 추정", "AI 컬럼명 추정"] = ""
    clear_target: bool = False
    values: dict[str, str] = Body(default_factory=dict)
    accept: bool = False


class EditRows(BaseModel):
    edits: list[RowEdit] = Body(..., min_length=1, max_length=200)


class DraftInput(RowVersion):
    allow_inference: bool = False
    allow_name: bool = False
    sample: str = Body("", max_length=1000)


class Requested(BaseModel):
    """신청할 행. lines로 고르거나 filters에 걸린 행 전체(count로 그 수를 확인한다)."""
    revision: int
    lines: list[int] = Body(default_factory=list, max_length=500)
    filters: Filters | None = None
    count: int | None = None


class Application(Requested):
    author: str = Body(..., max_length=40)
    note: str = Body("", max_length=120)
    held: int | None = Body(None, ge=0)
    held_lines: list[int] | None = None
    dictionary_version: int | None = None


@router.get("/designs")
def designs_list(request: Request):
    return designs.listing(_store(request))


@router.get("/designs/template")
def design_template(request: Request, mode: Literal["add", "remove"] = "add"):
    """원천 행을 더하거나 지울 Excel 양식. 열은 고정이고 머리글 한 줄만 있다."""
    headers = list(designs.TEMPLATE[mode])
    guide = [[name, "필수" if name in ("원천 테이블", "원천 컬럼") else "", RULE_HINTS.get(name, "")] for name in headers]
    name = "원천행_추가양식.xlsx" if mode == "add" else "원천행_삭제양식.xlsx"
    return _download(request, workbook([("원천 행", headers, []), ("작성 안내", ["열", "필수", "적는 것"], guide)]), name)


RULE_HINTS = {"원천 시스템": "시스템 약칭. 예: MNT",
              "원천 테이블": "물리 테이블 이름", "원천 컬럼": "물리 컬럼 이름. 점이 들어 있어도 그대로",
              "자료형": "DBMS에 적힌 그대로. 예: VARCHAR2(20)", "기존 한글명": "원천에 있던 한글 컬럼명",
              "기존 설명": "원천에 있던 컬럼 설명"}


@router.get("/rules")
def standard_rules(request: Request):
    """표준 규칙: 합의한 사전 항목의 뜻, 이름 규칙, 원천 매핑 상태와 지금 사전의 분류어·도메인 그룹."""
    return rules.catalog(_store(request))


@router.get("/designs/master")
def design_master(request: Request):
    """원천 마스터 목록의 번호. 처음 부르면 목록을 만들고 기존 작업표의 행을 모은다."""
    return {"design": designs.master(_store(request))}


def _column_rows(request: Request, body: ColumnInput):
    try:
        if body.samples:
            return columns.from_samples(_store(request), read_rows(body.text), body.table)
        return columns.mapping(_store(request), _read(body, columns.FIELDS))
    except TableError as exc:
        raise HTTPException(422, str(exc))


@router.post("/designs/{design}/rows")
def design_rows_add(request: Request, design: int, body: ColumnInput, apply: bool = False):
    """원천 컬럼 행 더하기. apply가 거짓이면 새 행·이미 있는 행·삭제된 행·빠진 칸 수만 센다."""
    return designs.add_rows(_store(request), design, body, _column_rows(request, body), apply)


@router.post("/designs/{design}/rows/remove")
def design_rows_remove_listed(request: Request, design: int, body: ColumnInput, apply: bool = False,
                              author: str = Query("", max_length=40), preview: str = ""):
    """Excel·붙여넣기로 받은 원천 목록의 행을 DEL_YN=Y로. apply가 거짓이면 찾은 행 수만 센다."""
    if apply and not author.strip():
        raise HTTPException(422, "요청자 이름을 입력해 주세요.")
    rows = _column_rows(request, body)
    for row in rows:
        row["system"] = row.get("system") or body.system.strip()
        row["table"] = row.get("table") or body.table.strip()
    return designs.remove_listed(_store(request), design, rows, author, apply, preview)


@router.post("/designs/{design}/remove")
def design_rows_remove(request: Request, design: int, body: Application):
    return designs.remove(_store(request), design, body)


class RecommendationFilters(Filters, extra="forbid"):
    pass


class ModelChoice(BaseModel):
    connection: Literal["", "primary", "secondary"] = ""
    effort: Literal["", "auto", "template", "low", "medium", "high"] = ""


def _revision(request, body):
    model = request.app.state.standards_model_revision
    if not body or not (body.connection or body.effort):
        return model

    def selected():
        if not request.app.state.standards_connections:
            raise HTTPException(409, "실습 사전에서는 모델을 실행할 수 없습니다.")
        value = model(body.connection, body.effort)
        if not value:
            raise HTTPException(409, "선택한 생성 모델 연결을 확인하세요.")
        return value
    return selected


def _selected_chat(request, body):
    chat = request.app.state.standards_chat
    return chat(_revision(request, body)()) if body and (body.connection or body.effort) else chat()


class RecommendationScope(ModelChoice, extra="forbid"):
    compact: bool = False
    group_documents: dict[PositiveInt, list[PositiveInt]] = Body(default_factory=dict)
    revision: PositiveInt
    lines: list[PositiveInt] | None = None
    filters: RecommendationFilters | None = None
    exclude_lines: list[PositiveInt] = Body(default_factory=list)
    include_linked: bool = False
    documents: list[PositiveInt] | None = None
    prompt: str = Body("", max_length=2000)


class RecommendationDraft(RecommendationScope):
    author: str = Body("", max_length=40)
    scope_digest: str = Body(pattern="^[0-9a-f]{64}$")
    request_key: str = Body(min_length=1, max_length=128, pattern=r"\S")
    budget: dict[Literal["attempts", "request_bytes", "seconds"], PositiveInt] = Body(default_factory=dict)


@router.post("/designs/{design}/recommendations/preview")
def recommendation_preview(request: Request, design: int, body: RecommendationScope):
    return recommendations.preview(_store(request), design, body, _revision(request, body))


@router.post("/designs/{design}/recommendations")
def recommendation_create(request: Request, design: int, body: RecommendationDraft):
    return recommendations.create(_store(request), design, body, _revision(request, body))


@router.get("/designs/{design}/recommendations")
def recommendation_recent(request: Request, design: int, closed: bool = False):
    return recommendations.recent(_store(request), design, closed)


class WorkName(BaseModel):
    name: str = Body("", max_length=60)


@router.patch("/recommendations/{job}")
def recommendation_rename(request: Request, job: int, body: WorkName):
    return works.rename(_store(request), "recommendation", job, body.name)


@router.delete("/recommendations/{job}")
def recommendation_close(request: Request, job: int):
    """목록에서만 뺀다. 초안과 저장한 용어는 남는다."""
    return works.close(_store(request), "recommendation", job)


@router.post("/recommendations/{job}/restore")
def recommendation_restore(request: Request, job: int):
    return works.restore(_store(request), "recommendation", job)


@router.get("/recommendations/{job}")
def recommendation_view(request: Request, job: int):
    return recommendation_jobs.summary(_store(request), job)


class RecommendationCommand(BaseModel, extra="forbid"):
    job_revision: PositiveInt
    request_key: str = Body(min_length=1, max_length=128, pattern=r"\S")
    budget: dict[Literal["attempts", "request_bytes", "seconds"], PositiveInt] = Body(default_factory=dict)


class RecommendationRetry(RecommendationCommand):
    group_id: PositiveInt
    line: int = Body(ge=0)
    stage: Literal["plan", "standard", "nonstandard", "review", "reconcile"]
    conflict: str | None = None
    confirm_delivery_risk: bool = False


def _runner(request):
    runner = getattr(request.app.state, "recommendation_runner", None)
    if not runner or runner.stopping.is_set():
        raise HTTPException(409, "대량 추천 실행기가 연결되지 않았습니다.")
    return runner


def _control(request, job, action, body):
    return recommendation_jobs.control(_runner(request), job, action, body)


@router.post("/recommendations/{job}/conflicts/{conflict}/review", status_code=202)
def recommendation_reconcile(request: Request, job: int, conflict: str, body: RecommendationCommand):
    return recommendation_review.schedule(_runner(request), job, conflict, body)


@router.post("/recommendations/{job}/retry", status_code=202)
def recommendation_retry(request: Request, job: int, body: RecommendationRetry):
    return _control(request, job, "retry", body)


class CandidateEdits(BaseModel, extra="forbid"):
    name: str | None = Body(None, max_length=80)
    english: str | None = Body(None, max_length=200)
    abbr: str | None = Body(None, max_length=128)
    definition: str | None = Body(None, max_length=4000)
    domain: str | None = Body(None, max_length=200)


class CandidateChoice(BaseModel, extra="forbid"):
    request_key: str = Body(min_length=1, max_length=128, pattern=r"\S")
    version: PositiveInt
    candidate_revision: str = Body(pattern="^[0-9a-f]{64}$")
    origin: Literal["standard", "nonstandard", "dictionary"]
    number: PositiveInt
    values: CandidateEdits = Body(default_factory=CandidateEdits)
    accept_estimates: bool = False
    confirm_replace: bool = False


class RecommendationSubmit(BaseModel, extra="forbid"):
    request_key: str = Body(min_length=1, max_length=128, pattern=r"\S")
    author: str = Body(min_length=1, max_length=40)
    note: str = Body("", max_length=120)
    lines: list[PositiveInt] = Body(min_length=1)
    versions: dict[PositiveInt, PositiveInt]
    merge_groups: list[list[PositiveInt]] = Body(default_factory=list)
    existing_terms: dict[PositiveInt, PositiveInt] = Body(default_factory=dict)


@router.get("/recommendations/{job}/conflicts")
def recommendation_conflicts(request: Request, job: int, offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100)):
    return recommendation_review.report(_store(request), job, offset, limit)


@router.post("/recommendations/{job}/rows/{line}/choose")
def recommendation_choose(request: Request, job: int, line: int, body: CandidateChoice):
    return recommendation_review.choose(_store(request), job, line, body)


@router.post("/recommendations/{job}/submit")
def recommendation_submit(request: Request, job: int, body: RecommendationSubmit):
    return recommendation_review.submit(_store(request), job, body, request.client.host if request.client else "")


class RecommendationMessage(BaseModel, extra="forbid"):
    message: str = Body(min_length=1, max_length=2000)
    lines: list[PositiveInt] = Body(default_factory=list)


class RecommendationAgain(RecommendationCommand, RecommendationMessage):
    lines: list[PositiveInt] = Body(min_length=1)
    scope_digest: str = Body(pattern="^[0-9a-f]{64}$")


@router.get("/recommendations/{job}/metrics")
def recommendation_metrics_view(request: Request, job: int):
    return recommendation_metrics.measure(_store(request), job)


@router.get("/recommendations/{job}/board")
def recommendation_board_page(request: Request, job: int, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100),
                              filter: Literal["all", "completed", "unsupported", "duplicate", "stale", "failed", "applied"] = "all"):
    return recommendation_board.board(_store(request), job, filter, offset, limit)


@router.post("/recommendations/{job}/messages")
def recommendation_message(request: Request, job: int, body: RecommendationMessage):
    return recommendation_board.message(_store(request), job, body)


@router.post("/recommendations/{job}/resuggest", status_code=202)
def recommendation_again(request: Request, job: int, body: RecommendationAgain):
    return recommendation_board.resuggest(_runner(request), job, body)


@router.post("/recommendations/{job}/{action}", status_code=202)
def recommendation_command(request: Request, job: int, action: Literal["start", "pause", "resume", "cancel"],
                           body: RecommendationCommand):
    return _control(request, job, action, body)


@router.get("/recommendations/{job}/stream")
def recommendation_stream(request: Request, job: int, after: int = Query(0, ge=0)):
    store = _store(request)
    with store.session() as db:
        recommendation_jobs.get(db, job)
    return registration_stream.response(registration_stream.bulk(store, job, after))


@router.get("/recommendations/{job}/events")
def recommendation_events(request: Request, job: int, after: int = Query(0, ge=0)):
    return recommendation_jobs.events(_store(request), job, after)


@router.get("/recommendations/{job}/rows/{line}")
def recommendation_detail(request: Request, job: int, line: int):
    return recommendation_jobs.detail(_store(request), job, line)


@router.get("/recommendations/{job}/rows")
def recommendation_rows(request: Request, job: int, after_line: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100)):
    return recommendations.page(_store(request), job, after_line, limit)


class Handover(BaseModel):
    author: str = Body("", max_length=40)
    lines: list[int] = Body(default_factory=list, max_length=500)
    filters: Filters | None = None


@router.post("/designs/{design}/registrations")
def registration_start(request: Request, design: int, body: Handover):
    """원천 마스터에서 고른 행(또는 필터 결과의 앞 100행)을 용어 등록 신청으로 넘긴다."""
    return register.start(_store(request), design, body)


@router.get("/designs/{design}/registrations")
def registration_list(request: Request, design: int, closed: bool = False):
    return register.recent(_store(request), design, closed)


@router.patch("/registrations/{rid}")
def registration_rename(request: Request, rid: int, body: WorkName):
    """작업 이름을 붙인다. 비우면 화면이 원천 테이블 이름을 쓴다."""
    return works.rename(_store(request), "registration", rid, body.name)


@router.delete("/registrations/{rid}")
def registration_close(request: Request, rid: int):
    """목록에서만 뺀다. 원천 행과 저장한 용어는 남는다."""
    return works.close(_store(request), "registration", rid)


@router.post("/registrations/{rid}/restore")
def registration_restore(request: Request, rid: int):
    return works.restore(_store(request), "registration", rid)


@router.get("/registrations/{rid}")
def registration_view(request: Request, rid: int):
    return register.view(_store(request), rid)


class RegistrationContext(BaseModel):
    context: str | None = None
    prompt: str = Body("", max_length=2000)
    documents: list[int] = Body(default_factory=list, max_length=register.DOCUMENTS)


@router.put("/registrations/{rid}")
def registration_configure(request: Request, rid: int, body: RegistrationContext):
    return register.configure(_store(request), rid, body)


class StreamRequest(ModelChoice):
    context: str | None = None
    compact: bool = False
    stream_key: str | None = Body(None, pattern="^[a-f0-9]{32}$")


class AgentRequest(StreamRequest):
    message: str = Body(min_length=1, max_length=2000)
    history: str = Body("", max_length=4000)
    lines: list[int] = Body(min_length=1, max_length=register.LIMIT)
    initial: bool = False


async def _registration(request, rid, body, line=None, action=register.suggest):
    store = _store(request)
    state = request.app.state

    def execute():
        with registration_metrics.collect(getattr(state, "registration_observer", None), rid, line):
            chat = _selected_chat(request, body)
            if line is None:
                return registration_agent.plan(store, rid, body, chat)
            return action(store, rid, line, chat, body)

    if body and body.stream_key:
        return state.registration_streams.start(rid, body.stream_key, execute)
    return await run_in_threadpool(execute)


@router.get("/registrations/{rid}/streams/{key}")
async def registration_resume(request: Request, rid: int, key: str, after: int = Query(0, ge=0)):
    return request.app.state.registration_streams.resume(rid, key, after)


@router.delete("/registrations/{rid}/streams/{key}", status_code=204)
async def registration_cancel(request: Request, rid: int, key: str):
    request.app.state.registration_streams.cancel(rid, key)


@router.post("/registrations/{rid}/agent")
async def registration_plan(request: Request, rid: int, body: AgentRequest):
    return await _registration(request, rid, body)


class RecommendationRequest(StreamRequest):
    version: int
    instruction: str = Body("", max_length=3000)
    queries: list[str] = Body(default_factory=list, max_length=5)


@router.post("/registrations/{rid}/rows/{line}/suggest")
async def registration_suggest(request: Request, rid: int, line: int, body: RecommendationRequest | None = None):
    if body and any(len(q) > 60 for q in body.queries):
        raise HTTPException(422, "검색어는 60자까지입니다.")
    return await _registration(request, rid, body, line)


class RegistrationCell(BaseModel, extra="forbid"):
    version: PositiveInt
    field: Literal["standard", "nonstandard", "name", "english", "abbr", "definition", "domain"]
    value: str = Body(max_length=4000)


@router.patch("/registrations/{rid}/rows/{line}")
def registration_edit(request: Request, rid: int, line: int, body: RegistrationCell):
    return register.edit_cell(_store(request), rid, line, body)


class Choice(RowVersion):
    confirm_replace: bool = False
    name: str = Body(..., max_length=80)
    english: str = Body("", max_length=200)
    abbr: str = Body("", max_length=128)
    definition: str = Body("", max_length=4000)
    domain: str = Body("", max_length=200)
    origin: Literal["standard", "nonstandard", "dictionary", "manual"] = "manual"
    context: str | None = None
    target: OriginQuote | None = None


class FinalTerm(StreamRequest):
    version: PositiveInt


@router.post("/registrations/{rid}/rows/{line}/finalize")
async def registration_finalize(request: Request, rid: int, line: int, body: FinalTerm):
    """신청 검토를 열 때 확정 용어의 영문명·영문 약어·도메인·용어 설명을 채운다. 표준 단어가 아닌 말이 있으면 거절한다."""
    return await _registration(request, rid, body, line, register.finalize)


@router.post("/registrations/{rid}/rows/{line}/choose")
def registration_choose(request: Request, rid: int, line: int, body: Choice):
    return register.choose(_store(request), rid, line, body)


class RegistrationSubmit(BaseModel):
    context: str | None = None
    author: str = Body(..., min_length=1, max_length=40)
    note: str = Body("", max_length=120)
    lines: list[int] = Body(default_factory=list, max_length=register.LIMIT)
    versions: dict[int, int] | None = None


@router.post("/registrations/{rid}/submit")
def registration_submit(request: Request, rid: int, body: RegistrationSubmit):
    return register.submit(_store(request), rid, body, request.client.host if request.client else "")


class RowLines(BaseModel):
    lines: list[int] = Body(..., min_length=1, max_length=500)


@router.post("/designs/{design}/restore")
def design_rows_restore(request: Request, design: int, body: RowLines):
    store = _store(request)
    _admin(request, store)
    return designs.restore(store, design, body.lines)


@router.get("/designs/{design}")
def design_page(request: Request, design: int, ready_only: bool = False, filters: Filters = Depends(), offset: int = Query(0, ge=0),
                limit: int = Query(designs.PAGE, ge=1, le=200), facet: str = "", value_q: str = Query("", max_length=200)):
    return designs.page(_store(request), design, offset, limit, ready_only=ready_only, facet=facet, value_q=value_q, **filters.model_dump())


@router.patch("/designs/{design}")
def design_edit(request: Request, design: int, body: EditRows):
    return designs.edit(_store(request), design, body.edits)


@router.get("/designs/{design}/targets")
def design_targets(request: Request, design: int, filters: Filters = Depends()):
    return designs.targets(_store(request), design, **filters.model_dump())


@router.post("/designs/{design}/suggest")
def design_suggest(request: Request, design: int, body: DraftInput):
    return designs.suggest(_store(request), design, body, request.app.state.standards_chat())


@router.post("/designs/{design}/requests/check")
def design_request_check(request: Request, design: int, body: Requested):
    return designs.check_request(_store(request), design, body)


@router.post("/designs/{design}/requests")
def design_request(request: Request, design: int, body: Application):
    return designs.requests(_store(request), design, body, request.client.host if request.client else "")


@router.get("/designs/{design}/xlsx")
def design_export(request: Request, design: int):
    label, sheets = designs.export_rows(_store(request), design)
    return _download(request, workbook(sheets), f"원천매핑_{design}_{label[:60]}.xlsx")


@router.post("/advice")
def advice(request: Request, body: Advice):
    return columns.advise(_store(request), body, request.app.state.standards_chat() if body.generate else None)


class Definition(BaseModel):
    domain: str = Body(..., min_length=1, max_length=80)
    name: str = Body(..., min_length=1, max_length=200)
    abbr: str = Body("", max_length=200)


@router.post("/definition")
def definition(request: Request, body: Definition):
    return columns.definition(_store(request), body, request.app.state.standards_chat())


class Question(BaseModel):
    domain: str = Body(..., min_length=1, max_length=80)
    question: str = Body(..., min_length=1, max_length=500)
    source: int | None = Body(None, ge=1)


class WordIdea(BaseModel):
    name: str = Body(..., min_length=1, max_length=200)
    definition: str = Body("", max_length=1000)


class Inspection(ModelChoice):
    ids: list[int] = Body(..., min_length=1, max_length=5)


@router.get("/ai/status")
def ai_status(request: Request):
    connections = request.app.state.standards_connections
    models = connections() if connections else []
    return {"configured": bool(request.app.state.standards_chat()), **({"connections": models} if models else {})}


@router.post("/ai/question")
def ask_question(request: Request, body: Question):
    return assist.question(_store(request), body, request.app.state.standards_chat())


@router.post("/sources/{source}/analysis")
def analyze_document(request: Request, source: int, offset: int = Query(0, ge=0, le=5_000_000)):
    return assist.document(_store(request), source, offset, request.app.state.standards_chat())


@router.post("/sources/{source}/relations")
def related_documents(request: Request, source: int, offset: int = Query(0, ge=0, le=5_000_000)):
    return assist.relations(_store(request), source, offset, request.app.state.standards_chat())


@router.post("/ai/word")
def word_ideas(request: Request, body: WordIdea):
    return assist.abbreviation(_store(request), body, request.app.state.standards_chat())


class SimilarInput(BaseModel):
    lines: list[int] = Body(..., min_length=1, max_length=5)


@router.post("/ai/similar")
def similar_words(request: Request, body: SimilarInput):
    """단어마다 뜻이 가까운 다른 표준 단어(유의어) 추천. 화면이 단어 수정 신청으로 올리고 관리자가 승인해 확정한다."""
    return similar.suggest(_store(request), body.lines, request.app.state.standards_chat())


@router.post("/ai/review")
def inspect_changes(request: Request, body: Inspection):
    return assist.review(_store(request), body.ids, _selected_chat(request, body))


def mount_practice(app: FastAPI, runtime, viewer):
    store = practice.PracticeStore(runtime)

    def ready():
        if not store.database.is_file():
            raise HTTPException(409, "표준 사전에서 실습 사전 열기를 먼저 눌러 주세요.")

    session = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    session.state.standards = store
    session.state.standards_viewer = viewer
    session.state.registration_streams = registration_stream.Streams()
    session.state.standards_connections = None
    session.state.standards_chat = lambda: None
    session.state.standards_model_revision = lambda: None

    @session.post("/start")
    def start():
        practice.prepare(store)
        return {"ready": True}

    session.include_router(router, dependencies=[Depends(ready)])
    app.mount("/api/standards/practice", session)
