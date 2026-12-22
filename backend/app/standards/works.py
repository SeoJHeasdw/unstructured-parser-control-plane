"""신청 작업 목록의 이름과 지움 표시. 작업 기록, 원천 행, 저장한 용어는 지우지 않는다."""
import re

from fastapi import HTTPException

from app.standards.workflow import now

KINDS = {
    "registration": ("registrations", "용어 등록 신청을 찾지 못했습니다."),
    "recommendation": ("recommend_jobs", "대량 추천 작업을 찾지 못했습니다."),
}
RUNNING = ("queued", "running", "pausing")
CLOSED = "SELECT work FROM work_marks WHERE closed IS NOT NULL AND kind="


def _find(db, kind, work):
    table, missing = KINDS[kind]
    item = db.execute(f"SELECT * FROM {table} WHERE id=?", (work,)).fetchone()
    if not item:
        raise HTTPException(404, missing)
    return item


def mark(db, kind, work):
    """붙인 이름(없으면 빈 글)과 목록에서 지웠는지."""
    item = db.execute("SELECT name,closed FROM work_marks WHERE kind=? AND work=?", (kind, work)).fetchone()
    return {"name": item["name"] if item else "", "closed": bool(item and item["closed"])}


def names(db, kind):
    return dict(db.execute("SELECT work,name FROM work_marks WHERE kind=? AND name!=''", (kind,)).fetchall())


def _set(db, kind, work, **value):
    (field, content), = value.items()
    db.execute(f"""INSERT INTO work_marks(kind,work,{field}) VALUES(?,?,?)
                   ON CONFLICT(kind,work) DO UPDATE SET {field}=excluded.{field}""", (kind, work, content))
    return {"id": work, **mark(db, kind, work)}


def rename(store, kind, work, name):
    with store.session(write=True) as db:
        _find(db, kind, work)
        return _set(db, kind, work, name=re.sub(r"\s+", " ", name).strip())


def close(store, kind, work):
    with store.session(write=True) as db:
        item = _find(db, kind, work)
        if kind == "recommendation" and item["status"] in RUNNING:
            raise HTTPException(409, "진행 중인 대량 추천입니다. 작업을 열어 일시 정지한 뒤 지우세요.")
        return _set(db, kind, work, closed=now())


def restore(store, kind, work):
    with store.session(write=True) as db:
        _find(db, kind, work)
        return _set(db, kind, work, closed=None)
