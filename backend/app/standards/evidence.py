"""업무 영역별로 구분하는 근거 자료와 출처 검색."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

from fastapi import HTTPException

from app.standards.sheet_file import SheetFileError, read_file, read_xlsx
from app.standards.table import TableError, read_rows


def pdf_text(data, page=None):
    try:
        result = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("pdf_text.py")),
                                 *([str(page)] if page else [])],
                                input=data, capture_output=True, timeout=600)
    except subprocess.TimeoutExpired:
        raise HTTPException(422, "PDF 글자를 10분 안에 읽지 못했습니다.")
    if result.returncode == 2:
        raise HTTPException(422, "이 설치에는 PDF 리더가 없습니다. 추출한 TXT나 MD를 올려 주세요.")
    if result.returncode:
        raise HTTPException(422, "PDF를 읽지 못했습니다. 암호나 파일 형식을 확인해 주세요.")
    return result.stdout if page else json.loads(result.stdout)


def sheet_sections(sheet, rows):
    if not rows:
        return
    header = " | ".join(rows[0])
    if len(rows) <= 2:
        block = "\n".join(" | ".join(row) for row in rows)
        if len(block) <= 800:
            yield f"{sheet} · 1~{len(rows)}행", block
            return
    for number, row in enumerate(rows, 1):
        if not any(row):
            continue
        location = f"{sheet} · {number}~{number}행"
        body = " | ".join(row)
        prefix = header[:250] + "\n" if number > 1 else ""
        if len(prefix) + len(body) <= 800:
            yield location, prefix + body
            continue
        keys = [cell for cell in row if 2 <= len(cell) <= 80 and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", cell)]
        anchor = " | ".join(keys)[:200]
        if anchor:
            prefix += anchor + "\n"
        width = 800 - len(prefix)
        for start in range(0, len(body), width - 80):
            yield location, prefix + body[start:start+width]
            if start + width >= len(body):
                break


def sections(title, data):
    suffix = Path(title).suffix.lower()
    if suffix == ".pdf":
        return [(f"{i}쪽", text) for i, text in enumerate(pdf_text(data), 1)]
    if suffix not in (".xlsx", ".xlsm", ".csv", ".tsv", ".txt", ".md"):
        raise HTTPException(422, "PDF, Excel, CSV, TSV, TXT, MD만 읽을 수 있습니다.")
    try:
        if suffix in (".xlsx", ".xlsm") and data.removeprefix(b"\xef\xbb\xbf").startswith(b"PK"):
            parts = []
            for sheet in read_xlsx(data.removeprefix(b"\xef\xbb\xbf")):
                if sheet.hidden:
                    continue
                for row in sheet.rows:
                    for i, cell in enumerate(row):
                        row[i] = unicodedata.normalize("NFC", cell.replace("\r\n", "\n").replace("\r", "\n"))
                parts.extend(sheet_sections(sheet.name, sheet.rows))
            return parts
        sheets = read_file("text.txt" if suffix == ".md" else title, data)
        parts = []
        for sheet, hidden, text in sheets:
            if hidden:
                continue
            if suffix in (".txt", ".md"):
                lines = text.splitlines()
                parts.extend((f"{i+1}~{min(i+8,len(lines))}줄", "\n".join(lines[i:i+8])) for i in range(0, len(lines), 8))
            else:
                parts.extend(sheet_sections(sheet, read_rows(text)))
        return parts
    except (SheetFileError, TableError, UnicodeError) as exc:
        raise HTTPException(422, str(exc))


def directory(folder):
    folder = folder.strip()
    if not folder:
        return ""
    parts = [part.strip() for part in folder.split("/")]
    if len(parts) > 12 or any(not part or len(part) > 100 or part.startswith(".") or part.endswith(".") or
                             re.search(r'[<>:"|?*\\\x00-\x1f]', part) for part in parts):
        raise HTTPException(422, "업무 폴더에는 상대 이름을 /로 나눠 적어 주세요. 12단계까지 가능합니다.")
    return "/".join(parts)


IDENTIFIER = re.compile(r"(?<![a-zA-Z0-9_])[A-Z][A-Z0-9_]{3,79}(?![a-zA-Z0-9_])")
COMMON = {"DATE", "NUMBER", "VARCHAR", "VARCHAR2", "NULL", "TRUE", "FALSE", "CHAR", "TIMESTAMP", "TEXT", "INTEGER", "DATETIME", "DECIMAL", "FLOAT", "BIGINT", "BOOLEAN"}


def index_keys(db, source, *, sheet=False):
    db.execute("DELETE FROM sheet_keys WHERE source=?", (source,))
    db.execute("DELETE FROM source_keys WHERE source=?", (source,))
    digest = hashlib.sha256()
    count = 0
    cursor = db.execute("SELECT id,location,body FROM passages WHERE source=? ORDER BY id", (source,))
    while batch := cursor.fetchmany(512):
        keys = []
        for record in batch:
            digest.update(json.dumps(list(record), ensure_ascii=False).encode())
            count += 1
            text = record["body"].upper() if sheet else record["body"]
            keys.extend((source, token, record["id"]) for token in set(IDENTIFIER.findall(text)) - COMMON)
        db.executemany("INSERT OR IGNORE INTO source_keys VALUES(?,?,?)", keys)
        if sheet:
            db.executemany("INSERT INTO sheet_keys VALUES(?,?,?)", keys)
    db.execute("INSERT OR REPLACE INTO passage_indexes VALUES(?,?,?,?)", (source, digest.hexdigest(), count, sheet))


def index_version(db, source):
    cached = db.execute("SELECT digest,count FROM passage_indexes WHERE source=?", (source,)).fetchone()
    if cached:
        return tuple(cached)
    digest = hashlib.sha256()
    count = 0
    for record in db.execute("SELECT id,location,body FROM passages WHERE source=? ORDER BY id", (source,)):
        digest.update(json.dumps(list(record), ensure_ascii=False).encode())
        count += 1
    return digest.hexdigest(), count


SOURCE = """SELECT s.id,s.domain,s.title,s.created,s.size,s.digest,coalesce(a.folder,'') AS folder,
            coalesce(a.format,'excerpt') AS format,coalesce(a.pages,0) AS pages,
            (SELECT count(*) FROM source_links WHERE first=s.id OR second=s.id) AS links,
            coalesce(f.bytes,0) AS bytes,coalesce(f.error,'') AS error
            FROM sources s LEFT JOIN source_assets a ON s.id=a.source LEFT JOIN source_files f ON f.source=s.id"""
IN_FOLDER = "s.id IN (SELECT source FROM source_files)"


def catalog(store):
    with store.session() as db:
        return [dict(row) for row in db.execute(SOURCE + " WHERE " + IN_FOLDER + " ORDER BY s.id DESC")]


def search(store, domain, query, source=None, limit=6, related_to=None):
    tokens = list(dict.fromkeys(t.casefold() for t in re.findall(r"[\w]+", query) if len(t) > 1))[:10]
    if not domain.strip() or (not tokens and (not source or query.strip())):
        return []
    scores = " + ".join("CASE WHEN instr(replace(lower(p.body),' ',''),?) THEN ? ELSE 0 END" for _ in tokens) or "1"
    params = [val for token in tokens for val in (token, min(len(token), 15))]
    condition = IN_FOLDER + " AND s.domain=?"
    params.append(domain.strip())
    if source:
        condition += " AND s.id=?"
        params.append(source)
    priority = ""
    if related_to:
        priority = """CASE WHEN s.id IN (SELECT second FROM source_links WHERE first=?
                       UNION ALL SELECT first FROM source_links WHERE second=?) THEN 0
                       WHEN s.id=? THEN 2 ELSE 1 END,"""
        params.extend([related_to] * 3)
    with store.session() as db:
        rows = db.execute(f"""SELECT p.id,s.title,s.id AS source,p.location,p.body,{scores} AS score
          FROM sources s JOIN passages p ON p.source=s.id WHERE {condition} AND score>0
          ORDER BY {priority} score DESC,s.id DESC,p.id LIMIT ?""", (*params, limit))
        return [dict(row) for row in rows]


def sheet_excerpts(db, source, sheet, first_row, count, *, after=0, limit=8):
    location = re.compile(re.escape(sheet) + r" · (\d+)~(\d+)행")
    found = []
    query = "SELECT id,location,body FROM passages WHERE source=? AND id>? ORDER BY id"
    for record in db.execute(query, (source, after)):
        span = location.fullmatch(record["location"])
        if span and int(span[1]) < first_row + count and int(span[2]) >= first_row:
            found.append({**dict(record), "unit": "passage"})
            if len(found) == limit:
                break
    return found


def _candidates(db, ids, column):
    sql = """SELECT p.id,p.source,p.location,p.body,s.title FROM passages p JOIN sources s ON s.id=p.source"""
    remaining = []
    for source in ids:
        if IDENTIFIER.fullmatch(column.upper()) and db.execute(
                "SELECT 1 FROM passage_indexes WHERE source=? AND sheet=1", (source,)).fetchone():
            matches = db.execute(sql + """ JOIN sheet_keys k ON k.passage=p.id AND k.source=p.source
                WHERE k.source=? AND k.token=? ORDER BY k.passage""", (source, column.upper()))
            if first := matches.fetchone():
                yield first
                yield from matches
                continue
        remaining.append(source)
    if remaining:
        yield from db.execute(sql + " WHERE p.source IN (SELECT value FROM json_each(?)) ORDER BY p.id",
                              (json.dumps(remaining),))


def ranked(db, ids, row, tokens, extra):
    """선택 자료에서 식별자 일치, 보조어 일치, 같은 파일의 반복 순으로 비교한다."""
    if not ids:
        return []
    column = row["column"].lower().replace(" ", "")
    table = row["table"].lower().replace(" ", "")
    words = list(dict.fromkeys([*tokens, *(w.lower().replace(" ", "") for w in extra if len(w) > 1)]))[:32]
    if not words:
        return []
    buckets = defaultdict(list)
    for record in _candidates(db, ids, column):
        text = record["body"].lower().replace(" ", "")
        matched = [w for w in words if w and w in text]
        if not matched:
            continue
        direct, related = bool(column and column in text), bool(table and table in text)
        reason = "컬럼·테이블" if direct and related else "컬럼" if direct else "테이블" if related else "보조어"
        score = 1000 * direct + 500 * related + sum(min(len(w), 12) for w in matched)
        best = buckets[record["source"]]
        if len(best) == 16 and score <= best[-1]["score"]:
            continue
        if any(h["body"] == record["body"] for h in best):
            continue
        best.append({**dict(record), "reason": reason, "score": score})
        best.sort(key=lambda h: -h["score"])
        del best[16:]
    hits = [hit for best in buckets.values() for hit in best]
    hits.sort(key=lambda h: -h["score"])
    chosen, repeats = [], []
    for hit in hits:
        same = [h for h in chosen + repeats if h["source"] == hit["source"]]
        if any(h["body"] == hit["body"] or (h["location"] == hit["location"] and
               (h["body"][-80:] == hit["body"][:80] or hit["body"][-80:] == h["body"][:80])) for h in same):
            continue
        if not same:
            chosen.append(hit)
        elif len(repeats) < 8:
            repeats.append(hit)
        if len(chosen) == 8:
            break
    return (chosen + repeats)[:8]
