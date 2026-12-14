"""업무 영역별로 구분하는 근거 자료와 출처 검색."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from fastapi import HTTPException

from app.standards.sheet_file import SheetFileError, read_file
from app.standards.table import TableError, read_rows
from app.standards.workflow import now


def pdf_text(data, page=None):
    try:
        result = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("pdf_text.py")),
                                 *([str(page)] if page else [])],
                                input=data, capture_output=True, timeout=40)
    except subprocess.TimeoutExpired:
        raise HTTPException(422, "PDF 읽기가 오래 걸립니다. 필요한 쪽만 올려 주세요.")
    if result.returncode == 2:
        raise HTTPException(422, "이 설치에는 PDF 리더가 없습니다. 추출한 TXT나 MD를 올려 주세요.")
    if result.returncode == 3:
        raise HTTPException(422, "PDF는 2천 쪽, 500만 자까지 읽습니다.")
    if result.returncode:
        raise HTTPException(422, "PDF를 읽지 못했습니다. 암호나 파일 형식을 확인해 주세요.")
    return result.stdout if page else json.loads(result.stdout)


def sections(title, data):
    suffix = Path(title).suffix.lower()
    if suffix == ".pdf":
        return [(f"{i}쪽", text) for i, text in enumerate(pdf_text(data), 1)]
    if suffix not in (".xlsx", ".xlsm", ".csv", ".tsv", ".txt", ".md"):
        raise HTTPException(422, "PDF, Excel, CSV, TSV, TXT, MD만 읽을 수 있습니다.")
    try:
        sheets = read_file("text.txt" if suffix == ".md" else title, data)
        parts = []
        for sheet, hidden, text in sheets:
            if hidden:
                continue
            if suffix in (".txt", ".md"):
                lines = text.splitlines()
                parts.extend((f"{i+1}~{min(i+8,len(lines))}줄", "\n".join(lines[i:i+8])) for i in range(0, len(lines), 8))
            else:
                rows = read_rows(text)
                for i in range(0, len(rows), 6):
                    block = "\n".join(" | ".join(row) for row in rows[i:i+6])
                    if i and block.strip(" |\n"):
                        block = " | ".join(rows[0])[:250] + "\n" + block
                    parts.append((f"{sheet} · {i+1}~{min(i+6,len(rows))}행", block))
        return parts
    except (SheetFileError, TableError, UnicodeError) as exc:
        raise HTTPException(422, str(exc))


def directory(folder):
    folder = folder.strip()
    if not folder:
        return ""
    parts = [part.strip() for part in folder.split("/")]
    if len(parts) > 12 or any(not part or len(part) > 100 or part.startswith(".") or
                             re.search(r'[\\:\x00-\x1f]', part) for part in parts):
        raise HTTPException(422, "업무 폴더에는 상대 이름을 /로 나눠 적어 주세요. 12단계까지 가능합니다.")
    return "/".join(parts)


def add_file(store, domain, title, data, folder, allow_scan=False):
    if re.search(r'[/\\:\x00-\x1f]', title) or title.startswith((".", "~$")):
        raise HTTPException(422, "파일 이름을 확인해 주세요.")
    title = title.strip()
    parts = sections(title, data)
    return register(store, domain, title, parts, folder=folder, data=data,
                    image_only=allow_scan and title.lower().endswith(".pdf") and bool(parts))


IDENTIFIER = re.compile(r"(?<![a-zA-Z0-9_])[A-Z][A-Z0-9_]{3,79}(?![a-zA-Z0-9_])")
COMMON = {"DATE", "NUMBER", "VARCHAR", "VARCHAR2", "NULL", "TRUE", "FALSE", "CHAR", "TIMESTAMP", "TEXT", "INTEGER", "DATETIME", "DECIMAL", "FLOAT", "BIGINT", "BOOLEAN"}


def index_keys(db, source):
    keys = {}
    for row in db.execute("SELECT id,body FROM passages WHERE source=? ORDER BY id", (source,)):
        for token in IDENTIFIER.findall(row["body"]):
            if token not in COMMON:
                keys.setdefault(token, row["id"])
        if len(keys) >= 20000:
            break
    db.executemany("INSERT OR IGNORE INTO source_keys VALUES(?,?,?)",
                   ((source, token, passage) for token, passage in keys.items()))


def register(store, domain, title, parts, *, folder="", data=None, image_only=False):
    domain, title = domain.strip(), title.strip()
    if not domain or not title:
        raise HTTPException(422, "업무 영역과 자료 이름을 적어 주세요.")
    snippets, size, empty = [], 0, 0
    for location, value in parts:
        text = value.strip()
        if not text:
            empty += 1
            continue
        size += len(text)
        if size > 5_000_000:
            raise HTTPException(422, "자료 한 건은 500만 자까지입니다. 파일을 나눠 주세요.")
        for start in range(0, len(text), 720):
            snippets.append((location, text[start:start+800]))
            if start + 800 >= len(text):
                break
    if not snippets and not image_only:
        raise HTTPException(422, "읽을 글자가 없습니다. 스캔 자료는 OCR로 추출한 텍스트를 올려 주세요.")
    folder = directory(folder)
    kind = Path(title).suffix.lower()[1:] if data is not None else "note"
    raw = data if data is not None else parts[0][1].encode()
    digest = hashlib.sha256(json.dumps([folder, kind], ensure_ascii=False).encode() + raw).hexdigest()
    with store.session(write=True) as db:
        legacy = hashlib.sha256(json.dumps(snippets, ensure_ascii=False).encode()).hexdigest()
        existing = db.execute("""SELECT id FROM sources WHERE domain=? AND title=?
            AND (digest=? OR (digest=? AND ?='' AND id NOT IN (SELECT source FROM source_assets)))""",
            (domain, title, digest, legacy, folder)).fetchone()
        if existing:
            source = existing["id"]
            if db.execute("SELECT 1 FROM source_assets WHERE source=?", (source,)).fetchone():
                return {"id": source, "duplicate": True, "size": size, "empty": empty}
            db.execute("UPDATE sources SET digest=? WHERE id=?", (digest, source))
        else:
            source = db.execute("INSERT INTO sources(domain,title,created,digest,size) VALUES(?,?,?,?,?)",
                                (domain, title, now(), digest, size)).lastrowid
            db.executemany("INSERT INTO passages(source,location,body) VALUES(?,?,?)",
                           ((source, loc, text) for loc, text in snippets))
        db.execute("INSERT INTO source_assets VALUES(?,?,?,?,?)",
                   (source, folder, kind, raw, len(parts) if kind == "pdf" else 0))
        index_keys(db, source)
    return {"id": source, "duplicate": False, "size": size, "empty": empty}


SOURCE = """SELECT s.id,s.domain,s.title,s.created,s.size,coalesce(a.folder,'') AS folder,
            coalesce(a.format,'excerpt') AS format,coalesce(a.pages,0) AS pages,
            (SELECT count(*) FROM source_links WHERE first=s.id OR second=s.id) AS links
            FROM sources s LEFT JOIN source_assets a ON s.id=a.source"""


def catalog(store):
    with store.session() as db:
        return [dict(row) for row in db.execute(SOURCE + " ORDER BY s.id DESC")]


def search(store, domain, query, source=None, limit=6):
    tokens = list(dict.fromkeys(t.casefold() for t in re.findall(r"[\w]+", query) if len(t) > 1))[:10]
    if not domain.strip() or (not tokens and (not source or query.strip())):
        return []
    scores = " + ".join("CASE WHEN instr(replace(lower(p.body),' ',''),?) THEN ? ELSE 0 END" for _ in tokens) or "1"
    params = [val for token in tokens for val in (token, min(len(token), 15))]
    condition = "s.domain=?"
    params.append(domain.strip())
    if source:
        condition += " AND s.id=?"
        params.append(source)
    with store.session() as db:
        rows = db.execute(f"""SELECT p.id,s.title,s.id AS source,p.location,p.body,{scores} AS score
          FROM sources s JOIN passages p ON p.source=s.id WHERE {condition} AND score>0
          ORDER BY score DESC,s.id DESC,p.id LIMIT ?""", (*params, limit))
        return [dict(row) for row in rows]
