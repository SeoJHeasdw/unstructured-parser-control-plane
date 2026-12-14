"""승인 대기 행과 변경 전후 비교."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import uuid

from fastapi import HTTPException

from app.standards.dictionary import KINDS, ISSUES, name_key, to_dict
from app.standards.store import SCHEMA, summary
from app.standards.table import Pasted


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False)


def index(data):
    return {name_key(row["name"]): row for row in (data or {}).get("entries", [])}


def compare(kind, existing, pasted, mode, original):
    fields, build, _ = KINDS[kind]
    items, issues = build(pasted) if pasted else ([], [])
    if mode != "delete" and not items:
        raise HTTPException(422, "등록할 이름이 없습니다. 이름 열을 확인해 주세요.")
    if mode in ("edit", "add") and len(items) != 1:
        raise HTTPException(422, "한 번에 한 항목만 편집할 수 있습니다.")
    if mode == "replace" and any(i.code in ("missing_name", "duplicate_name", "repeated") for i in issues):
        raise HTTPException(422, "전체 교체 전에 이름이 없거나 중복된 줄을 정리해 주세요.")
    prior_key = name_key(original)
    if mode in ("edit", "delete") and prior_key not in existing:
        raise HTTPException(409, "원래 항목을 찾지 못했습니다. 사전을 새로 읽어 주세요.")
    warnings = defaultdict(list)
    for issue in issues:
        warnings[issue.line].append(ISSUES[issue.code])
    abbrs = defaultdict(set)
    for key, entry in existing.items():
        if entry["abbr"]:
            abbrs[entry["abbr"]].add(key)
    changes, seen = [], set()
    for item in items:
        key = name_key(item.name)
        if key in existing and (mode == "add" or (mode == "edit" and key != prior_key)):
            raise HTTPException(409, "같은 이름이 이미 있습니다. 해당 항목의 수정을 선택해 주세요.")
        before = existing.get(prior_key if mode == "edit" else key)
        after = to_dict(item)
        seen.add(key)
        if before:
            after["line"] = before["line"]
            if mode == "merge":
                for field in fields:
                    if not after[field.key] and field.key in before:
                        after[field.key] = before[field.key]
            if after == before:
                continue
        notes = warnings[item.line]
        if after["abbr"] and any(k not in (key, prior_key) for k in abbrs[after["abbr"]]):
            notes.append("사전의 다른 이름과 약어가 같습니다")
        if not item.abbr and after["abbr"]:
            notes.remove(ISSUES["missing_abbr"])
        changes.append(("edit" if before else "add", item.name, before, after, notes))
    if mode in ("delete", "replace"):
        keys = [prior_key] if mode == "delete" else [key for key in existing if key not in seen]
        for key in keys:
            before = existing[key]
            changes.append(("delete", before["name"], before, None, []))
    return changes


def propose(store, kind, body, pasted, address):
    if not body.saved_by.strip():
        raise HTTPException(422, "요청자 이름을 입력해 주세요.")
    with store.session(write=True) as db:
        current = store.read(kind, db) or {}
        if current.get("fingerprint") != body.base:
            raise HTTPException(409, f"다른 사람이 먼저 사전을 바꿨습니다. 현재 판 {current.get('fingerprint')} · {current.get('saved_by')}. 다시 확인해 주세요.")
        changes = compare(kind, index(current), pasted, body.mode, body.original)
        if not changes:
            raise HTTPException(422, "승인된 사전과 비교해 달라진 항목이 없습니다.")
        batch = db.execute("INSERT INTO batches(kind,label,author,submitted,address,base) VALUES(?,?,?,?,?,?)",
                           (kind, body.label.strip(), body.saved_by.strip(), now(), address, body.base)).lastrowid
        db.executemany("INSERT INTO changes(batch,action,name,prior,proposed,warnings) VALUES(?,?,?,?,?,?)",
                       ((batch, action, name, encode(before), encode(after), encode(warnings))
                        for action, name, before, after, warnings in changes))
        store.admin_key()
    return {"batch": batch, "count": len(changes), "counts": Counter(row[0] for row in changes)}


def batches(store):
    with store.session() as db:
        rows = db.execute("""
            SELECT b.id,b.kind,b.author,b.label,b.submitted,count(*) AS count,
                sum(c.action='add') AS additions,sum(c.action='edit') AS edits,sum(c.action='delete') AS deletions,
                sum(c.warnings!='[]') AS warnings
            FROM batches b JOIN changes c ON b.id=c.batch
            WHERE c.status='pending' GROUP BY b.id ORDER BY b.id DESC""")
        return [dict(row) for row in rows]


def change_list(store, status, batch, q, offset, limit, action):
    condition = ["c.status='pending'" if status == "pending" else "c.status!='pending'"]
    params = []
    if batch:
        condition.append("b.id=?")
        params.append(batch)
    if action == "warning":
        condition.append("c.warnings!='[]'")
    elif action:
        condition.append("c.action=?")
        params.append(action)
    if q.strip():
        condition.append("instr(lower(c.name || ' ' || b.author || ' ' || coalesce(c.reviewer,'') || ' ' || c.prior || ' ' || c.proposed),lower(?))>0")
        params.append(q.strip())
    source = " FROM changes c JOIN batches b ON c.batch=b.id WHERE " + " AND ".join(condition)
    order = "c.id" if status == "pending" else "c.decided DESC,c.id DESC"
    with store.session() as db:
        total = db.execute("SELECT count(*)" + source, params).fetchone()[0]
        rows = db.execute("SELECT c.*,b.kind,b.author,b.submitted,b.label" + source + f" ORDER BY {order} LIMIT ? OFFSET ?",
                          (*params, limit, offset))
        items = []
        for row in rows:
            entry = dict(row)
            for key, target in (("prior", "before"), ("proposed", "after"), ("warnings", "warnings")):
                entry[target] = json.loads(entry.pop(key))
            items.append(entry)
        return {"total": total, "items": items}


def publish(store, db, batch, rows, reviewer, address, decided):
    kind = batch["kind"]
    existing = index(store.read(kind, db))
    next_line = max((row["line"] for row in existing.values()), default=0)
    for row in rows:
        before, after = json.loads(row["prior"]), json.loads(row["proposed"])
        key = name_key((before or after)["name"])
        target = name_key((after or before)["name"])
        if existing.get(key) != before or (target != key and target in existing):
            raise HTTPException(409, f"‘{row['name']}’ 항목이 이미 바뀌었습니다. 이번 선택은 반영되지 않았습니다. 충돌 건을 반려하고 다시 요청해 주세요.")
        if not after or key != target:
            del existing[key]
        if after:
            if not before:
                next_line = max(next_line + 1, after["line"])
                after["line"] = next_line
            existing[target] = after
    fields, build, _ = KINDS[kind]
    columns = {f.key: i for i, f in enumerate(fields)}
    headers = [f.label for f in fields]

    def cell(value):
        return ", ".join(value) if isinstance(value, list) else value

    sheet = Pasted(headers, True, columns, [(e["line"], [cell(e.get(f.key, "")) for f in fields]) for e in existing.values()])
    items, issues = build(sheet)
    result = summary(kind, items, issues, headers=headers, columns=columns, label=batch["label"],
                     saved_at=decided, saved_by=reviewer, saved_from=address)
    payload = {"schema": SCHEMA, **result, "entries": [to_dict(i) for i in items]}
    db.execute("INSERT OR REPLACE INTO published VALUES(?,?,?)", (kind, uuid.uuid4().hex, encode(payload)))
    return result["fingerprint"]


def review(store, body, address):
    if not body.reviewer.strip() or (body.decision == "rejected" and not body.note.strip()):
        raise HTTPException(422, "관리자 이름과 반려 시 사유를 입력해 주세요.")
    if bool(body.ids) == bool(body.all_pending):
        raise HTTPException(422, "선택한 후보 또는 묶음 전체 중 하나를 지정해 주세요.")
    with store.session(write=True) as db:
        batch = db.execute("SELECT * FROM batches WHERE id=?", (body.batch,)).fetchone()
        sql = "SELECT * FROM changes WHERE batch=? AND status='pending'"
        if body.ids:
            sql += " AND id IN (" + ",".join("?" for _ in body.ids) + ")"
        rows = db.execute(sql + " ORDER BY id", (body.batch, *body.ids)).fetchall()
        if not batch or not rows or len(rows) != (body.all_pending or len(body.ids)):
            raise HTTPException(409, "다른 관리자가 먼저 처리했습니다. 대기 목록을 새로 읽어 주세요.")
        decided, reviewer = now(), body.reviewer.strip()
        version = publish(store, db, batch, rows, reviewer, address, decided) if body.decision == "approved" else None
        db.executemany("UPDATE changes SET status=?,reviewer=?,decided=?,note=?,fingerprint=? WHERE id=?",
                       ((body.decision, reviewer, decided, body.note.strip(), version, row["id"]) for row in rows))
        return {"count": len(rows), "fingerprint": version}
