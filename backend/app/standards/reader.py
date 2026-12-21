"""공유 자료의 원문, 인용 위치와 같은 업무 영역의 연결."""
from fastapi import HTTPException

from app.standards import library
from app.standards.evidence import IN_FOLDER, SOURCE, pdf_text
from app.standards.sheet_file import SheetFileError, read_file
from app.standards.table import TableError, read_rows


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
        path = library.file_of(store, db, source)
        raw = None if path else db.execute("SELECT content FROM source_assets WHERE source=?", (source,)).fetchone()[0]
    if path:
        try:
            raw = path.read_bytes()
        except OSError:
            raise HTTPException(404, "기준 폴더에서 파일을 찾지 못했습니다. 목록을 새로 읽어 주세요.")
    title = item["title"] + (".txt" if item["format"] == "note" else "")
    return title, pdf_text(raw, page) if page else raw


def file(store, source, formats):
    """원본 보기로 그릴 기준 폴더의 파일. formats에 없는 형식은 409."""
    with store.session() as db:
        item = metadata(db, source)
        path = library.file_of(store, db, source)
    if item["format"] not in formats:
        raise HTTPException(409, "이 형식은 원본 보기로 그리지 않습니다.")
    if not path or not path.is_file():
        raise HTTPException(404, "기준 폴더에서 파일을 찾지 못했습니다. 목록을 새로 읽어 주세요.")
    return path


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
    recovered = False
    if item["error"]:
        library.retry_failed(store, source)
        with store.session() as db:
            item = metadata(db, source)
        if item["error"]:
            return {"item": item, "focus": focus, "sheets": []}
        recovered = True
    if kind not in ("pdf", "excerpt") and "." + kind not in library.KEPT:
        title, raw = original(store, source)
        if kind == "note":
            sheets.append({"name": "메모", "rows": [[line] for line in raw.decode().splitlines()]})
        else:
            try:
                for name, hidden, text in read_file("text.txt" if kind == "md" else title, raw):
                    if not hidden:
                        rows = [[line] for line in text.splitlines()] if kind in ("md", "txt") else read_rows(text)
                        sheets.append({"name": name, "rows": rows})
            except (SheetFileError, TableError) as exc:
                raise HTTPException(422, "서버가 현재 파일의 글자를 읽을 수 없습니다. 열람 권한과 형식을 확인해 주세요.") from exc
    return {"item": item, "focus": focus, "sheets": sheets, "recovered": recovered}


def links(store, source, focus=""):
    with store.session() as db:
        item = metadata(db, source)
        saved = {row[0] for row in db.execute("""SELECT second FROM source_links WHERE first=?
            UNION ALL SELECT first FROM source_links WHERE second=?""", (source, source))}
        related = {}
        for row in db.execute("""SELECT k.source AS target,k.token,k.passage,p.location,base.location AS origin_location
                FROM source_keys a JOIN source_keys k ON k.token=a.token
                JOIN sources s ON s.id=k.source JOIN passages p ON p.id=k.passage
                JOIN passages base ON base.id=a.passage
                WHERE a.source=? AND k.source!=? AND s.domain=?
                ORDER BY k.token=? DESC, instr(k.token,'_')>0 DESC, a.passage, instr(base.body,k.token), length(k.token) DESC, k.token LIMIT 5000""",
                (source, source, item["domain"], focus.upper())):
            matches = related.setdefault(row["target"], [])
            if len(matches) < 6:
                matches.append(dict(row))
        result = [{**dict(row), "saved": row["id"] in saved, "matches": related.get(row["id"], [])}
                  for row in db.execute(SOURCE + " WHERE " + IN_FOLDER + " AND s.domain=? AND s.id!=? ORDER BY s.id DESC",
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
