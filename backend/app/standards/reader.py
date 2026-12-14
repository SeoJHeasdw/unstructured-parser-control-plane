"""공유 자료의 원문, 인용 위치와 같은 업무 영역의 연결."""
from fastapi import HTTPException

from app.standards.evidence import SOURCE, pdf_text
from app.standards.sheet_file import read_file
from app.standards.table import read_rows


def metadata(db, source):
    row = db.execute(SOURCE + " WHERE s.id=?", (source,)).fetchone()
    if not row:
        raise HTTPException(404, "자료를 찾을 수 없습니다.")
    return dict(row)


def original(store, source, page=None):
    with store.session() as db:
        item = metadata(db, source)
        if item["format"] == "excerpt":
            raise HTTPException(404, "추출한 글만 남은 자료입니다.")
        if page is not None and not 1 <= page <= item["pages"]:
            raise HTTPException(404, "해당 PDF 쪽을 찾을 수 없습니다.")
        raw = db.execute("SELECT content FROM source_assets WHERE source=?", (source,)).fetchone()[0]
    title = item["title"] + (".txt" if item["format"] == "note" else "")
    return title, pdf_text(raw, page) if page else raw


def preview(store, source, passage):
    with store.session() as db:
        item = metadata(db, source)
        focus = None
        if passage:
            row = db.execute("SELECT location,body FROM passages WHERE source=? AND id=?", (source, passage)).fetchone()
            if not row:
                raise HTTPException(404, "이 자료의 인용 위치가 아닙니다.")
            focus = dict(row)
        sheets = []
        kind = item["format"]
        if kind == "excerpt":
            rows = [[row["location"], row["body"]] for row in db.execute(
                "SELECT location,body FROM passages WHERE source=? ORDER BY id", (source,))]
            sheets.append({"name": "추출 구간", "rows": rows})
    if kind not in ("pdf", "excerpt"):
        title, raw = original(store, source)
        if kind == "note":
            sheets.append({"name": "메모", "rows": [[line] for line in raw.decode().splitlines()]})
        else:
            for name, hidden, text in read_file("text.txt" if kind == "md" else title, raw):
                if not hidden:
                    rows = [[line] for line in text.splitlines()] if kind in ("md", "txt") else read_rows(text)
                    sheets.append({"name": name, "rows": rows})
    return {"item": item, "focus": focus, "sheets": sheets}


def links(store, source, focus=""):
    with store.session() as db:
        item = metadata(db, source)
        saved = {row[0] for row in db.execute("""SELECT second FROM source_links WHERE first=?
            UNION ALL SELECT first FROM source_links WHERE second=?""", (source, source))}
        related = {}
        for row in db.execute("""SELECT k.source AS target,k.token,k.passage,p.location
                FROM source_keys a JOIN source_keys k ON k.token=a.token
                JOIN sources s ON s.id=k.source JOIN passages p ON p.id=k.passage
                WHERE a.source=? AND k.source!=? AND s.domain=?
                ORDER BY k.token=? DESC, instr(k.token,'_')>0 DESC, length(k.token) DESC, k.token LIMIT 5000""",
                (source, source, item["domain"], focus.upper())):
            matches = related.setdefault(row["target"], [])
            if len(matches) < 6:
                matches.append(dict(row))
        result = [{**dict(row), "saved": row["id"] in saved, "matches": related.get(row["id"], [])}
                  for row in db.execute(SOURCE + " WHERE s.domain=? AND s.id!=? ORDER BY s.id DESC",
                                        (item["domain"], source))]
    return sorted(result, key=lambda r: (r["saved"], len(r["matches"])), reverse=True)


def connect(store, source, target, enabled):
    pair = sorted([source, target])
    with store.session(write=True) as db:
        if source == target or metadata(db, source)["domain"] != metadata(db, target)["domain"]:
            raise HTTPException(422, "같은 업무 영역의 다른 자료를 골라 주세요.")
        if enabled:
            db.execute("INSERT OR IGNORE INTO source_links VALUES(?,?)", pair)
        else:
            db.execute("DELETE FROM source_links WHERE first=? AND second=?", pair)
    return {"saved": enabled}
