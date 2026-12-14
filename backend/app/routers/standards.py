"""데이터 표준: 표준 사전 넣기·조회, 한글명 → 영문 약어, 컬럼명 → 한글 후보. 외부 호출 없이 규칙으로만 계산한다."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field as Body

from app.standards import naming
from app.standards.dictionary import ISSUES, KINDS, to_dict
from app.standards.store import StandardsStore, summary
from app.standards.table import Field, TableError, read_pasted

router = APIRouter(prefix="/api/standards", tags=["data standards"])
KIND_LABELS = {"words": "표준 단어 사전", "terms": "표준 용어 사전"}


class Pasted(BaseModel):
    text: str = ""
    has_header: bool | None = None
    columns: dict[str, int | None] | None = None


class SaveDictionary(Pasted):
    label: str = Body("", max_length=80)


class Abbreviate(Pasted):
    source: Literal["paste", "terms"] = "paste"
    max_length: int = Body(naming.DEFAULT_MAX_LENGTH, ge=1, le=128)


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
    return {"headers": pasted.headers, "has_header": pasted.has_header, "columns": pasted.columns, "fields": _fields(fields)}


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
    return _store(request).save(kind, items, issues, headers=pasted.headers, columns=pasted.columns, label=body.label.strip())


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
    return {**shape, "rows": rows, "counts": counts, "max_length": body.max_length, "code_labels": naming.CODES,
            "needs_person": list(naming.NEEDS_PERSON), "warnings": list(naming.WARNINGS), "dictionary": _versions(store)}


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
