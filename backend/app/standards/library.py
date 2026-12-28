"""업무 자료의 기준 폴더. 디스크의 파일이 원본이고 SQLite는 검색·인용용 색인이다.

기준 폴더의 업무자료/<영역>/<폴더>/<파일>을 읽는다. 폴더 설명은 그 폴더의 .설명.txt에 둔다.
"""
from __future__ import annotations

from datetime import datetime, timezone
from functools import partial
import hashlib
import os
from pathlib import Path
import re
import shutil
import threading
from uuid import uuid4
from contextlib import nullcontext

from fastapi import HTTPException

from app.standards.evidence import directory, index_keys, sections

NOTE = ".설명.txt"
READ = (".xlsx", ".xlsm", ".pdf", ".txt", ".md", ".csv", ".tsv")
# 글자를 읽지 않고 원본만 보관하는 형식(검색·AI에서는 빠진다).
KEPT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".docx", ".doc", ".pptx", ".ppt", ".xls", ".hwp", ".hwpx")
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}
SUFFIXES = READ + KEPT
# 폴더를 지울 때 함께 지워도 되는 것: 설명과 운영체제가 남기는 표식 파일.
DISPOSABLE = {NOTE, ".DS_Store", "Thumbs.db", "desktop.ini"}
MAX_FILES = 5000
MAX_DEPTH = 13
_syncing = threading.Lock()
# 화면이 목록을 기다리는 시간. 이보다 오래 걸리면 지금 색인으로 답하고 나머지는 뒤에서 읽는다.
LISTING_WAIT = 0.7


def _visible(name: str) -> bool:
    return not name.startswith((".", "~$"))


def area(domain: str) -> str:
    name = directory(domain)
    if not name or "/" in name:
        raise HTTPException(422, "최상위 폴더 이름을 확인해 주세요.")
    return name


def place(store, domain: str, path: str = "") -> Path:
    target = store.library.joinpath(area(domain), *filter(None, directory(path).split("/")))
    base = store.library.resolve()
    if target.resolve() != base and base not in target.resolve().parents:
        raise HTTPException(422, "업무 자료 폴더 밖에는 쓸 수 없습니다.")
    return target


def file_name(name: str) -> str:
    name = name.strip()
    if not name or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.startswith((".", "~$")) or name.endswith((".", " ")):
        raise HTTPException(422, "파일 이름을 확인해 주세요.")
    return name


class Listing(dict):
    """폴더에서 본 파일(경로 → 크기·시각)과, 끝까지 읽은 폴더. 읽지 못한 곳의 파일은 사라졌다고 말할 수 없다."""

    def __init__(self):
        super().__init__()
        self.folders: dict[str, set[str]] = {}
        self.unread: list[str] = []
        self.full = False

    def gone(self, path: str) -> bool:
        """이 파일이 지워졌다고 확인됐는지. 위 폴더부터 내려가며 목록에 없는 이름이 나올 때만 참이다."""
        if path in self:
            return False
        at = ""
        for name in path.split("/"):
            if at not in self.folders:
                return False
            if name not in self.folders[at]:
                return True
            at += name + "/"
        return False


def scan(store) -> Listing:
    found = Listing()

    def visit(folder: Path, rel: str, depth: int) -> bool:
        listed = _entries(folder)
        if listed is None:
            found.unread.append(rel.rstrip("/"))
            return True
        names, files, held = listed
        for name, stat in files if rel else ():
            if len(found) >= MAX_FILES:
                found.full = True
                return False
            found[rel + name] = (stat.st_size, stat.st_mtime)
        found.folders[rel] = {*names, *held, *(name for name, _ in files)}
        return depth >= MAX_DEPTH or all(visit(folder / name, rel + name + "/", depth + 1) for name in names)

    visit(store.library, "", 0)
    return found


def _entries(folder: Path):
    """폴더의 (하위 폴더, 자료 파일과 크기·시각, 상태를 읽지 못한 이름). 폴더를 열지 못하면 None.
    Windows의 scandir은 목록과 함께 받은 값을 줘 파일을 하나씩 열지 않는다."""
    names, files, held = [], [], []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not _visible(entry.name):
                    continue
                try:
                    if entry.is_dir():
                        if not entry.is_symlink() and not getattr(entry, "is_junction", lambda: False)():
                            names.append(entry.name)
                    elif os.path.splitext(entry.name)[1].lower() in SUFFIXES:
                        files.append((entry.name, entry.stat()))
                except OSError:
                    held.append(entry.name)
    except OSError:
        return None
    return sorted(names), sorted(files, key=lambda item: item[0]), held


def _snippets(parts):
    snippets, size, empty = [], 0, 0
    for location, value in parts:
        text = value.strip()
        if not text:
            empty += 1
            continue
        size += len(text)
        for start in range(0, len(text), 720):
            snippets.append((location, text[start:start+800]))
            if start + 800 >= len(text):
                break
    return snippets, size, empty


def _read(rel: str, data: bytes):
    title = rel.rsplit("/", 1)[-1]
    suffix = Path(title).suffix.lower()
    if suffix in KEPT:
        return [], ""
    try:
        parts = sections(title, data)
    except HTTPException as exc:
        if suffix in (".xlsx", ".xlsm") and data and not data.removeprefix(b"\xef\xbb\xbf").startswith(b"PK"):
            return [], "서버가 Excel 셀 값을 확인하지 못했습니다. 사전 PC의 파일 열람 권한을 확인하고 자료 새로고침을 눌러 주세요."
        return [], str(exc.detail)
    snippets, _, _ = _snippets(parts)
    return parts, "" if snippets or title.lower().endswith(".pdf") else "읽을 글자가 없습니다."


def _forget(db, sources):
    for source in sources:
        for sql in ("DELETE FROM sheet_keys WHERE source=?", "DELETE FROM passage_indexes WHERE source=?",
                    "DELETE FROM source_keys WHERE source=?", "DELETE FROM passages WHERE source=?",
                    "DELETE FROM source_links WHERE first=? OR second=?", "DELETE FROM source_assets WHERE source=?",
                    "DELETE FROM source_files WHERE source=?", "DELETE FROM sources WHERE id=?"):
            db.execute(sql, (source,) * sql.count("?"))


def _index(store, rel: str, data: bytes, mtime: float, parts, error: str, *, file_size: int) -> int:
    segments = rel.split("/")
    domain, folder, title = segments[0], "/".join(segments[1:-1]), segments[-1]
    kind = Path(title).suffix.lower()[1:]
    snippets, size, _ = _snippets(parts)
    digest = hashlib.sha256(rel.encode() + b"\0" + data).hexdigest()
    changed = datetime.fromtimestamp(mtime, timezone.utc).isoformat(timespec="seconds")
    pages = len(parts) if kind == "pdf" else 0
    with store.session(write=True) as db:
        row = db.execute("SELECT source FROM source_files WHERE path=?", (rel,)).fetchone()
        if row:
            source = row[0]
            db.execute("DELETE FROM source_keys WHERE source=?", (source,))
            db.execute("DELETE FROM passages WHERE source=?", (source,))
            db.execute("UPDATE sources SET domain=?,title=?,created=?,digest=?,size=? WHERE id=?",
                       (domain, title, changed, digest, size, source))
            db.execute("UPDATE source_assets SET folder=?,format=?,pages=? WHERE source=?", (folder, kind, pages, source))
            db.execute("UPDATE source_files SET bytes=?,mtime=?,error=? WHERE source=?", (file_size, mtime, error, source))
        else:
            # 지운 자료의 번호를 다시 쓰면 예전 선택과 연결이 새 자료를 가리킨다.
            source = db.execute("""INSERT INTO sources(id,domain,title,created,digest,size)
                                   VALUES((SELECT max(last,(SELECT coalesce(max(id),0) FROM sources))+1 FROM source_ids),?,?,?,?,?)""",
                                (domain, title, changed, digest, size)).lastrowid
            db.execute("INSERT INTO source_assets VALUES(?,?,?,?,?)", (source, folder, kind, b"", pages))
            db.execute("INSERT INTO source_files(source,path,bytes,mtime,error) VALUES(?,?,?,?,?)",
                       (source, rel, file_size, mtime, error))
        db.executemany("INSERT INTO passages(source,location,body) VALUES(?,?,?)",
                       ((source, loc, text) for loc, text in snippets))
        index_keys(db, source, sheet=kind in ("xlsx", "xlsm", "csv", "tsv"))
    return source


def refresh_changed(store, paths):
    """내용 지문이 달라진 자료만 크기·수정 시각에 관계없이 다시 읽는다."""
    with _syncing:
        for rel in paths:
            target = store.library / rel
            try:
                if not target.resolve().is_relative_to(store.library.resolve()):
                    continue
                stat = target.stat()
                data = target.read_bytes()
            except OSError:
                continue
            with store.session() as db:
                row = db.execute("SELECT s.digest FROM source_files f JOIN sources s ON f.source=s.id WHERE f.path=?",
                                 (rel,)).fetchone()
            if row and row[0] != hashlib.sha256(rel.encode() + b"\0" + data).hexdigest():
                parts, error = _read(rel, data)
                _index(store, rel, data, stat.st_mtime, parts, error, file_size=stat.st_size)


def retry_failed(store, source):
    with _syncing:
        with store.session() as db:
            row = db.execute("SELECT path FROM source_files WHERE source=? AND error!=''", (source,)).fetchone()
        if not row:
            return
        rel = row["path"]
        target = store.library / rel
        try:
            if not target.resolve().is_relative_to(store.library.resolve()):
                return
            stat = target.stat()
            data = target.read_bytes()
        except OSError:
            return
        parts, error = _read(rel, data)
        if not error:
            _index(store, rel, data, stat.st_mtime, parts, error, file_size=stat.st_size)


def refresh(store, *, retry_errors=False, wait=LISTING_WAIT) -> dict:
    """폴더 확인을 시작하고 wait초까지만 기다린다. 끝나지 않았으면 running이 참인 진행 상황을 준다."""
    syncer = store.syncer
    if syncer.begin(partial(_sync, store), retry_errors).wait(wait) and syncer.error:
        raise syncer.error
    return syncer.state()


def sync(store, *, retry_errors=False) -> None:
    """색인이 지금 폴더와 같아질 때까지 기다린다."""
    syncer = store.syncer
    syncer.begin(partial(_sync, store), retry_errors, fresh=True).wait()
    if syncer.error:
        raise syncer.error


def _sync(store, retry_errors, progress) -> None:
    with _syncing:
        found = scan(store)
        with store.session() as db:
            known = {r["path"]: r for r in db.execute("SELECT * FROM source_files")}
            pending = {r[0] for r in db.execute("""SELECT source FROM source_files
                        WHERE source NOT IN (SELECT source FROM passage_indexes)""")}
        gone = [row["source"] for path, row in known.items() if found.gone(path)]
        progress.unread, progress.full = (found.unread if known else []), found.full
        if gone:
            with store.session(write=True) as db:
                _forget(db, gone)
    work = [rel for rel, version in found.items() if (row := known.get(rel)) is None or (row["bytes"], row["mtime"]) != version
            or row["source"] in pending or (retry_errors and row["error"])]
    progress.stage, progress.total = "파일 읽기", len(work)
    for rel in work:
        _catch_up(store, rel, retry_errors)
        progress.done += 1


def _catch_up(store, rel, retry_errors):
    """파일 하나의 색인을 맞춘다. 내용은 잠그지 않고 읽어, 긴 작업 중에도 올리기·옮기기가 끼어들 수 있다."""
    target = store.library / rel
    sheet = target.suffix.lower() in (".xlsx", ".xlsm", ".csv", ".tsv")

    def current(db):
        return db.execute("""SELECT f.*,i.source IS NULL AS pending FROM source_files f
                             LEFT JOIN passage_indexes i ON i.source=f.source WHERE f.path=?""", (rel,)).fetchone()

    try:
        stat = target.stat()
        with store.session() as db:
            row = current(db)
        unchanged = row is not None and (row["bytes"], row["mtime"]) == (stat.st_size, stat.st_mtime)
        if unchanged and not (retry_errors and row["error"]):
            if row["pending"]:
                with store.session(write=True) as db:
                    if (again := current(db)) and again["pending"]:
                        index_keys(db, again["source"], sheet=sheet)
            return
        data = target.read_bytes()
    except OSError:
        return
    parts, error = _read(rel, data)
    if unchanged and error == row["error"]:
        return
    with _syncing:
        try:
            after = target.stat()
        except OSError:
            return
        # 읽는 사이 바뀐 파일은 다음 확인에서 읽는다.
        if (after.st_size, after.st_mtime) == (stat.st_size, stat.st_mtime):
            _index(store, rel, data, stat.st_mtime, parts, error, file_size=stat.st_size)


def file_of(store, db, source: int) -> Path | None:
    row = db.execute("SELECT path FROM source_files WHERE source=?", (source,)).fetchone()
    return store.library / row[0] if row else None


def _unique(folder: Path, name: str, data: bytes) -> tuple[Path, bool]:
    target = folder / name
    stem, suffix = Path(name).stem, Path(name).suffix
    count = 1
    while target.exists():
        if target.is_file() and target.read_bytes() == data:
            return target, True
        count += 1
        target = folder / f"{stem} ({count}){suffix}"
    return target, False


def _write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(".~" + target.name)
    temp.write_bytes(data)
    os.replace(temp, target)


def save(store, domain: str, folder: str, title: str, data: bytes) -> dict:
    """글자를 못 읽는 파일(DRM·암호·빈 시트·스캔)도 원본은 저장하고 이유를 error로 남긴다."""
    title = file_name(title)
    if Path(title).suffix.lower() not in SUFFIXES:
        raise HTTPException(422, "PDF, Excel, CSV, TSV, TXT, MD와 원본 보관용 Word·PowerPoint·한글·이미지만 올릴 수 있습니다.")
    parts, error = _read(title, data)
    with _syncing:
        target, duplicate = _unique(place(store, domain, folder), title, data)
        if not duplicate:
            _write(target, data)
        rel = target.relative_to(store.library).as_posix()
        if error and not duplicate and target.suffix.lower() in (".xlsx", ".xlsm"):
            try:
                saved = target.read_bytes()
            except OSError:
                saved = data
            if saved != data:
                data = saved
                parts, error = _read(rel, data)
        with store.session() as db:
            row = db.execute("SELECT source,error FROM source_files WHERE path=?", (rel,)).fetchone()
        if duplicate and row and (not row["error"] or error):
            source = row["source"]
        else:
            stat = target.stat()
            source = _index(store, rel, data, stat.st_mtime, parts, error, file_size=stat.st_size)
    _, size, empty = _snippets(parts)
    return {"id": source, "duplicate": duplicate, "size": size, "empty": empty, "path": rel, "error": error}


def save_note(store, domain: str, folder: str, title: str, text: str) -> dict:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title.strip()).strip(" .") or "메모"
    return save(store, domain, folder, name if name.lower().endswith((".txt", ".md")) else name + ".txt",
                text.replace("\r\n", "\n").encode("utf-8"))


def _note(folder: Path) -> str:
    try:
        return " ".join((folder / NOTE).read_text(encoding="utf-8-sig").split())[:300]
    except (OSError, UnicodeError):
        return ""


def folders(store) -> list[dict]:
    out = []
    base = store.library
    if not base.is_dir():
        return out
    for folder, names, files in os.walk(base):
        rel = Path(folder).relative_to(base)
        names[:] = sorted(n for n in names if _visible(n)) if len(rel.parts) < MAX_DEPTH else []
        if rel.parts:
            out.append({"domain": rel.parts[0], "path": "/".join(rel.parts[1:]), "note": _note(Path(folder)) if NOTE in files else ""})
    return out


def save_folder(store, domain: str, path: str, note: str | None) -> dict:
    target = place(store, domain, path)
    with _syncing:
        target.mkdir(parents=True, exist_ok=True)
        if note is None:
            note = _note(target)
        else:
            note = " ".join(note.split())
            if note:
                (target / NOTE).write_text(note + "\n", encoding="utf-8")
            else:
                (target / NOTE).unlink(missing_ok=True)
    return {"domain": area(domain), "path": directory(path), "note": note}


def trash_folder(store, domain: str, path: str, sources: list[int]) -> dict:
    target = place(store, domain, path)
    rel = target.relative_to(store.library)
    trash = store.library / ".휴지통"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:10]
    dest = trash / stamp / rel
    with _syncing:
        if not target.is_dir():
            raise HTTPException(404, "폴더가 없습니다.")
        base = store.library.resolve()
        if target.resolve() != base / rel or trash.resolve() != base / trash.name:
            raise HTTPException(409, "연결된 폴더는 휴지통으로 옮길 수 없습니다.")
        prefix = rel.as_posix() + "/"
        with store.session() as db:
            rows = db.execute("SELECT f.source,f.path,f.bytes,f.mtime,s.digest FROM source_files f "
                              "JOIN sources s ON s.id=f.source WHERE substr(f.path,1,?)=?",
                              (len(prefix), prefix)).fetchall()
        known = {r["path"]: (r["bytes"], r["mtime"]) for r in rows}
        changed = HTTPException(409, "폴더 내용이 바뀌었거나 목록에 없는 파일이 있습니다. 새로고침 후 확인해 주세요.")
        if sorted(sources) != sorted(r["source"] for r in rows):
            raise changed

        def unreadable(exc):
            raise changed from exc

        try:
            for root, dirs, files in os.walk(target, onerror=unreadable):
                for name in dirs + files:
                    item = Path(root) / name
                    if item.is_symlink() or getattr(item, "is_junction", lambda: False)():
                        raise changed
                for name in files:
                    if name in DISPOSABLE:
                        continue
                    item = Path(root) / name
                    stat = item.stat()
                    if known.pop(item.relative_to(store.library).as_posix(), None) != (stat.st_size, stat.st_mtime):
                        raise changed
            if known:
                raise changed
            dest.parent.mkdir(parents=True)
            target.rename(dest)
        except OSError as exc:
            raise HTTPException(409, "폴더를 휴지통으로 옮기지 못했습니다. 열려 있는 파일을 확인해 주세요.") from exc
        try:
            with store.session(write=True) as db:
                db.executemany("DELETE FROM term_evidence WHERE digest=?", ((r["digest"],) for r in rows))
                _forget(db, sources)
        except Exception:
            dest.rename(target)
            raise
    return {"removed": len(sources), "trash": dest.relative_to(store.library).as_posix()}


def remove_folder(store, domain: str, path: str) -> dict:
    target = place(store, domain, path)
    if not target.is_dir():
        raise HTTPException(404, "폴더가 없습니다.")
    for _, _, files in os.walk(target):
        if any(name not in DISPOSABLE for name in files):
            raise HTTPException(409, "파일이 들어 있는 폴더는 지울 수 없습니다. 빈 폴더만 지웁니다.")
    removed = sum(1 for _ in os.walk(target))
    shutil.rmtree(target)
    return {"removed": removed}


def _row(db, source: int):
    row = db.execute("SELECT f.path,s.digest FROM source_files f JOIN sources s ON s.id=f.source WHERE f.source=?", (source,)).fetchone()
    if not row:
        raise HTTPException(404, "자료를 찾지 못했습니다. 목록을 새로 읽어 주세요.")
    return row


def _rekey(store, db, old: str, new: str) -> None:
    """디스크에서 old 경로(파일 또는 폴더)를 new로 옮긴 뒤 색인의 경로·영역·digest와 고정한 근거를 맞춘다."""
    rows = db.execute("SELECT f.source,f.path,s.digest FROM source_files f JOIN sources s ON s.id=f.source "
                      "WHERE f.path=? OR substr(f.path,1,?)=?", (old, len(old) + 1, old + "/")).fetchall()
    for row in rows:
        rel = new + row["path"][len(old):]
        parts = rel.split("/")
        digest = hashlib.sha256(rel.encode() + b"\0" + (store.library / rel).read_bytes()).hexdigest()
        db.execute("UPDATE sources SET domain=?,digest=? WHERE id=?", (parts[0], digest, row["source"]))
        db.execute("UPDATE source_assets SET folder=? WHERE source=?", ("/".join(parts[1:-1]), row["source"]))
        db.execute("UPDATE source_files SET path=? WHERE source=?", (rel, row["source"]))
        db.execute("UPDATE OR IGNORE term_evidence SET digest=? WHERE digest=?", (digest, row["digest"]))


def _relocate(store, old: Path, target: Path) -> None:
    try:
        os.replace(old, target)
    except OSError as exc:
        raise HTTPException(409, "다른 프로그램이 쓰고 있어 옮기지 못했습니다. 닫은 뒤 다시 시도해 주세요.") from exc
    try:
        with store.session(write=True) as db:
            _rekey(store, db, old.relative_to(store.library).as_posix(), target.relative_to(store.library).as_posix())
    except Exception:
        os.replace(target, old)
        raise


def move_file(store, source: int, domain: str, folder: str) -> dict:
    """파일을 다른 폴더로 옮긴다. 자료 번호는 그대로라 문서 연결과 고정한 근거가 유지된다."""
    with _syncing:
        with store.session() as db:
            row = _row(db, source)
        old = store.library / row["path"]
        target_dir = place(store, domain, folder)
        if not old.is_file():
            raise HTTPException(404, "원본 파일이 없습니다. 목록을 새로 읽어 주세요.")
        if not target_dir.is_dir():
            raise HTTPException(404, "옮길 폴더가 없습니다.")
        target = target_dir / old.name
        rel = target.relative_to(store.library).as_posix()
        if target == old:
            return {"id": source, "path": rel, "moved": False}
        if target.exists():
            raise HTTPException(409, "그 폴더에 같은 이름의 파일이 이미 있습니다.")
        _relocate(store, old, target)
    return {"id": source, "path": rel, "moved": True}


def copy_file(store, source: int, domain: str, folder: str) -> dict:
    """파일을 다른 폴더(같은 폴더도 가능)에 복사한다. 같은 이름이 있으면 `이름 (2)`로 쓴다."""
    with _syncing:
        with store.session() as db:
            row = _row(db, source)
        old = store.library / row["path"]
        target_dir = place(store, domain, folder)
        if not old.is_file():
            raise HTTPException(404, "원본 파일이 없습니다. 목록을 새로 읽어 주세요.")
        if not target_dir.is_dir():
            raise HTTPException(404, "복사할 폴더가 없습니다.")
        data = old.read_bytes()
        target, count = target_dir / old.name, 1
        while target.exists():
            count += 1
            target = target_dir / f"{old.stem} ({count}){old.suffix}"
        _write(target, data)
        rel = target.relative_to(store.library).as_posix()
        parts, error = _read(rel, data)
        stat = target.stat()
        created = _index(store, rel, data, stat.st_mtime, parts, error, file_size=stat.st_size)
    return {"id": created, "path": rel}


def move_folder(store, domain: str, path: str, to_domain: str, to_path: str) -> dict:
    """폴더(또는 업무 영역)를 새 경로로 옮기거나 이름을 바꾼다. 안의 파일은 자료 번호를 유지한다."""
    with _syncing:
        old, target = place(store, domain, path), place(store, to_domain, to_path)
        if not old.is_dir():
            raise HTTPException(404, "폴더가 없습니다.")
        if target == old:
            return {"domain": area(to_domain), "path": directory(to_path), "moved": False}
        if old in target.parents:
            raise HTTPException(422, "폴더를 자기 아래로 옮길 수 없습니다.")
        if not target.parent.is_dir():
            raise HTTPException(404, "옮길 위치의 폴더가 없습니다.")
        if target.exists():
            raise HTTPException(409, "그 위치에 같은 이름의 폴더가 이미 있습니다.")
        depth = len(target.relative_to(store.library).parts) - len(old.relative_to(store.library).parts)
        deepest = max((len(Path(root).relative_to(old).parts) for root, _, _ in os.walk(old)), default=0)
        if len(old.relative_to(store.library).parts) + deepest + depth > MAX_DEPTH:
            raise HTTPException(422, "폴더가 너무 깊어집니다. 12단계까지 가능합니다.")
        _relocate(store, old, target)
    return {"domain": area(to_domain), "path": directory(to_path), "moved": True}


def remove_file(store, source: int, digest: str) -> dict:
    with _syncing:
        with store.session() as db:
            row = _row(db, source)
        changed = HTTPException(409, "자료의 위치나 내용이 바뀌었습니다. 새로고침한 뒤 삭제할 파일을 다시 확인하세요.")
        original = store.library / row["path"]
        trash = store.library / ".휴지통"
        if (digest != row["digest"] or original.resolve() != store.library.resolve() / row["path"]
                or trash.resolve() != store.library.resolve() / trash.name or not original.is_file()):
            raise changed
        dest = trash / uuid4().hex / row["path"]
        try:
            dest.parent.mkdir(parents=True)
            original.rename(dest)
            try:
                content = hashlib.sha256(row["path"].encode() + b"\0")
                with dest.open("rb") as handle:
                    while block := handle.read(1024 * 1024):
                        content.update(block)
                if content.hexdigest() != digest:
                    raise changed
                with store.session(write=True) as db:
                    db.execute("DELETE FROM term_evidence WHERE digest=?", (digest,))
                    _forget(db, [source])
            except Exception:
                if not original.exists():
                    dest.rename(original)
                raise
        except OSError as exc:
            raise HTTPException(409, "파일을 휴지통으로 옮기지 못했습니다. 파일과 폴더를 확인하세요.") from exc
    return {"removed": 1}


def save_result(store, filename: str, data: bytes) -> str:
    target, duplicate = _unique(store.results, file_name(filename), data)
    if not duplicate:
        _write(target, data)
    return target.relative_to(store.files).as_posix()


def places(store, sources, db=None) -> dict:
    """자료마다 폴더/파일 경로와, 영역부터 그 폴더까지 적어 둔 설명."""
    ids = sorted(set(sources))
    if not ids:
        return {}
    with (store.session() if db is None else nullcontext(db)) as db:
        rows = db.execute(f"""SELECT s.id,s.domain,s.title,coalesce(a.folder,'') AS folder FROM sources s
                    LEFT JOIN source_assets a ON a.source=s.id WHERE s.id IN ({",".join("?" * len(ids))})""", ids).fetchall()
    notes = {}
    out = {}
    for row in rows:
        parts = row["folder"].split("/") if row["folder"] else []
        chain = [("", row["domain"]), *(("/".join(parts[:i+1]), parts[i]) for i in range(len(parts)))]
        described = []
        for path, name in chain:
            key = row["domain"], path
            if key not in notes:
                notes[key] = _note(place(store, *key))
            if notes[key]:
                described.append(f"{name}: {notes[key]}")
        out[row["id"]] = {"자료": "/".join([*parts, row["title"]]), **({"폴더 설명": " > ".join(described)[:400]} if described else {})}
    return out


def area_map(store, domain: str, limit: int = 40) -> list[str]:
    """한 업무 영역의 폴더 지도: 폴더마다 자료 수와 설명."""
    with store.session() as db:
        used = db.execute("""SELECT coalesce(a.folder,'') AS folder, count(*) AS n FROM sources s
                    JOIN source_files f ON f.source=s.id LEFT JOIN source_assets a ON a.source=s.id
                    WHERE s.domain=? GROUP BY 1""", (domain,)).fetchall()
    notes = {f["path"]: f["note"] for f in folders(store) if f["domain"] == domain}
    counts = {"": 0}
    for row in used:
        parts = row["folder"].split("/") if row["folder"] else []
        for i in range(len(parts) + 1):
            key = "/".join(parts[:i])
            counts[key] = counts.get(key, 0) + row["n"]
    paths = sorted(set(counts) | set(notes))
    return [f"{path or domain} · {counts.get(path, 0)}건" + (f" · {notes[path]}" if notes.get(path) else "") for path in paths][:limit]

