"""승인 대기 행과 변경 전후 비교."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from types import SimpleNamespace
import json
import re
import uuid

from fastapi import HTTPException

from app.standards import column_filters, columns, links, naming, relations
from app.standards.dictionary import (KINDS, ISSUES, comparable, name_key, to_dict, identity, is_deleted, source_path, from_dict,
                                      ID_PREFIX, differing, domain_code, domain_label, exceeds, merge_sources, number_entries, read_items, valid_id)
from app.standards.import_sheet import prepare
from app.standards.store import SCHEMA, fingerprint, summary
from app.standards.table import Pasted


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False)


def blocking_error(issues):
    for issue in issues:
        if issue.code in ("invalid_source", "invalid_classifier", "duplicate_term", "missing_domain"):
            return " · ".join(filter(None, (f"{issue.line}줄 {issue.name}".strip(), ISSUES[issue.code], issue.detail)))
    return None


def content(kind, entry):
    """업무 내용 비교에서 자동으로 부여하는 ID는 뺀다."""
    value = comparable(kind, entry)
    return {**value, "id": ""} if value and kind in ID_PREFIX else value


def imported_term(existing, names, item, mode):
    matches = names.get(name_key(item.name), ())
    if len(matches) > 1:
        raise HTTPException(409, f"{item.line}행 · ‘{item.name}’과 같은 승인 용어가 여러 개입니다. 사전에서 먼저 정리하세요.")
    if not matches:
        return None
    key = matches[0]
    matched = existing[key]
    if is_deleted(matched):
        return key
    if mode == "add":
        raise HTTPException(409, f"{item.line}행 · 승인 용어명 중복 · {item.name} · 원천을 더하려면 그 용어를 수정하세요.")
    if valid_id("terms", item.id) and valid_id("terms", matched.get("id")) and item.id != matched["id"]:
        raise HTTPException(409, f"{item.line}행 · 승인 용어명 중복 · {item.name} · 승인된 용어 ID는 {matched['id']}입니다. 표의 {item.id}를 확인하세요.")
    return key


def source_keys(entry):
    return {name_key(source_path(source)): source for source in (entry or {}).get("sources", [])}


def joined_sources(before, after, mode):
    """승인된 용어에 표의 원천을 얹는다. 합치기는 더하기만 하고, 그 밖에는 표에 적은 대로 둔다."""
    prior, given = source_keys(before), source_keys(after)
    if mode == "merge" and given.keys() - prior.keys():
        after["name"] = before["name"]
    if mode == "merge" or prior.keys() == given.keys():
        after["sources"] = merge_sources(before["sources"], after["sources"])
    if mode != "edit" and given.keys() - prior.keys() and (labels := differing(before, after)):
        return [f"원천을 더하면서 {', '.join(labels)}도 바뀜 · 같은 뜻의 용어인지 확인"]
    return []


def compare(kind, existing, pasted, body, book, *, parsed=None):
    mode, original = body.mode, body.original
    if pasted:
        pasted, _ = prepare(kind, pasted, body.prefixes)
    fields = KINDS[kind][0]
    items, issues = parsed if parsed is not None else (read_items(kind, pasted) if pasted else ([], []))
    if error := blocking_error(issues):
        raise HTTPException(422, error)
    if mode != "delete" and not items:
        raise HTTPException(422, "등록할 이름이 없습니다. 이름 열을 확인해 주세요.")
    if mode in ("edit", "add") and len(items) != 1:
        raise HTTPException(422, "한 번에 한 항목만 편집할 수 있습니다.")
    if mode == "replace" and any(i.code in ("missing_name", "duplicate_name", "repeated") for i in issues):
        raise HTTPException(422, "전체 교체 전에 이름이 없거나 중복된 줄을 정리해 주세요.")
    prior_key = None
    if mode in ("edit", "delete"):
        matches = [key for key, row in existing.items() if name_key(row["name"]) == name_key(original)
                   and (body.original_line is None or row["line"] == body.original_line) and not is_deleted(row)]
        if len(matches) == 1:
            prior_key = matches[0]
    if mode in ("edit", "delete") and prior_key not in existing:
        raise HTTPException(409, "원래 항목을 찾지 못했습니다. 삭제된 항목이면 관리자가 복원한 뒤 수정하세요.")
    warnings = defaultdict(list)
    for issue in issues:
        if issue.code not in ("same_english", "same_abbr", "shared_source"):
            warnings[issue.line].append(ISSUES[issue.code])
    changes, seen = [], set()
    names = defaultdict(list)
    if kind == "terms":
        for key, entry in existing.items():
            names[name_key(entry["name"])].append(key)
    used_ids = {entry.get("id") for entry in existing.values()} if kind in ID_PREFIX else set()
    for item in items:
        after = to_dict(item)
        matched = imported_term(existing, names, item, mode) if kind == "terms" and mode != "edit" else None
        if kind in ID_PREFIX:
            if mode == "edit" or matched is not None:
                after["id"] = existing[prior_key if mode == "edit" else matched].get("id", "")
            elif after["id"] in used_ids or not valid_id(kind, after["id"]):
                after["id"] = ""
            used_ids.add(after["id"])
        key = matched if matched is not None else identity(kind, after)
        if key in existing and not is_deleted(existing[key]) and (mode == "add" or (mode == "edit" and key != prior_key)):
            raise HTTPException(409, "같은 항목이 이미 있습니다. 해당 항목의 수정을 선택해 주세요.")
        if mode == "edit" and key != prior_key and key in existing:
            raise HTTPException(409, "같은 이름의 삭제된 항목이 있습니다. 관리자가 복원한 뒤 수정하세요.")
        before = comparable(kind, existing.get(prior_key if mode == "edit" else key))
        seen.add(key)
        if kind in ID_PREFIX and before:
            after["id"] = before["id"]
        if before:
            after["line"] = before["line"]
            if mode == "merge":
                for field in fields:
                    if field.key in after and not after[field.key] and field.key in before:
                        after[field.key] = before[field.key]
            if mode == "add":
                after["deleted"] = ""
            if kind == "terms" and not is_deleted(before):
                warnings[item.line] += joined_sources(before, after, mode)
        if after.get("deleted") == "N":
            after["deleted"] = ""
        if before and after == before:
            continue
        if before and not is_deleted(before) and is_deleted(after):
            changes.append(("delete", before["name"], before, None, warnings[item.line]))
            continue
        notes = warnings[item.line]
        if kind == "terms":
            if not before:
                parts = book.parts(after)
                if parts and name_key("".join(parts)) == name_key(after["name"]):
                    after["words"] = after["words"] or "+".join(parts)
                    for field in ("abbr", "english"):
                        after[field] = after[field] or links.computed(book.words, parts, field)
            checks = book.describe(after)["checks"] + naming.cautions(book.parts(after), book.lexicon)
            notes.extend(note for note in checks if note not in notes)
        if kind == "domains" and book.words.get(name_key(item.name), {}).get("classifier") != "Y":
            notes.append("분류어로 승인된 단어인지 확인하세요")
        if item.line in body.prefixes:
            notes.append("제외한 검토 메모 · " + body.prefixes[item.line])
        if after.get("abbr") and ISSUES["missing_abbr"] in notes:
            notes.remove(ISSUES["missing_abbr"])
        changes.append(("edit" if before else "add", item.name, before, after, notes))
    if mode in ("delete", "replace"):
        keys = [prior_key] if mode == "delete" else [key for key in existing
                                                     if key not in seen and not is_deleted(existing[key])]
        for key in keys:
            before = comparable(kind, existing[key])
            changes.append(("delete", before["name"], before, None, []))
    return changes


def check_words(entries, changed):
    for _, message in word_conflicts(entries, changed):
        raise HTTPException(409, message)


def word_conflicts(entries, changed):
    """바꾼 단어(changed)가 다른 단어와 부딪치는 곳: (관련 단어들, 까닭)."""
    names = {name_key(entry["name"]): entry for entry in entries if not is_deleted(entry)}
    for field, label in (("english", "영문명이"), ("abbr", "영문 약어가")):
        seen = {}
        for key, item in names.items():
            value = name_key(item.get(field, ""))
            if not value:
                continue
            other = seen.setdefault(value, key)
            if other != key and (other in changed or key in changed):
                yield {other, key}, f"‘{names[other]['name']}’과 ‘{item['name']}’의 {label} 같습니다 · {item[field]}"
    for key, item in names.items():
        for alias in item.get("synonyms", []):
            other = name_key(alias)
            if other in names and (key in changed or other in changed):
                yield {other, key}, f"‘{alias}’은 ‘{item['name']}’의 동의어입니다. {PROMOTE}"
        if key in changed and key in map(name_key, item.get("forbidden", [])):
            yield {key}, f"‘{item['name']}’의 금칙어에 자기 이름이 있습니다."


PROMOTE = "표준 단어로 쓰려면 뜻이 다른 단어 정의를 적어 단어 추가로 신청하세요."


def released(entries, word):
    """동의어를 표준 단어로 올릴 때 원래 단어의 동의어에서 빼는 변경. 정의가 없거나 같으면 표준 단어가 될 수 없다."""
    key, edits = name_key(word["name"]), []
    for owner in entries:
        if is_deleted(owner) or key not in map(name_key, owner.get("synonyms", [])):
            continue
        meaning = name_key(word.get("description") or "")
        if not meaning or meaning == name_key(owner.get("description") or ""):
            raise HTTPException(409, f"‘{word['name']}’은 ‘{owner['name']}’의 동의어입니다. {PROMOTE}")
        before = comparable("words", owner)
        after = {**before, "synonyms": [alias for alias in before["synonyms"] if name_key(alias) != key]}
        edits.append(("edit", owner["name"], before, after, [f"‘{word['name']}’을 표준 단어로 올려 동의어에서 뺌"]))
    return edits


def validate_word_changes(existing, changes):
    final = dict(existing)
    for _, _, before, after, _ in changes:
        if before:
            final.pop(name_key(before["name"]), None)
        if after:
            final[name_key(after["name"])] = after
    check_words(final.values(), {name_key(item[3]["name"]) for item in changes if item[3]})


def pending_terms(db, exclude=()):
    rows = db.execute("""SELECT c.id,c.proposed FROM changes c JOIN batches b ON b.id=c.batch
                         WHERE b.kind='terms' AND c.status='pending' AND c.action!='delete'""")
    return [json.loads(payload) for cid, payload in rows if cid not in exclude]


def live(entry):
    return entry if entry and not is_deleted(entry) else None


def term_conflicts(edits, approved, pending=()):
    """용어명과 영문 약어는 각각 하나뿐이고 원천 컬럼 하나는 한 용어에만 잇는다.
    새로 쓰는 값만 보므로 기존 자료끼리의 겹침은 다른 칸의 정리를 막지 않는다."""
    moving = {before["line"] for before, _ in edits if before}

    def values(term):
        """(칸, 비교할 값, 보여 줄 값). 원천은 여러 개다."""
        found = [("용어명", name_key(term["name"]), term["name"]), ("영문 약어", name_key(term.get("abbr", "")), term.get("abbr", ""))]
        return {(label, key): shown for label, key, shown in found if key} | {("원천", path): source_path(source) for path, source in source_keys(term).items()}

    owners, submitted = defaultdict(list), defaultdict(list)
    for state, terms in (("승인 대기", pending), ("승인", [term for term in approved if term["line"] not in moving])):
        for term in filter(live, terms):
            for key in values(term):
                owners[key].append((state, term))
    for index, (before, after) in enumerate(edits):
        if not live(after):
            continue
        prior = values(before) if live(before) else {}
        name = "용어명", name_key(after["name"])
        for key, shown in values(after).items():
            submitted[key].append((index, key in prior))
            state, other = owners[key][0] if key in owners else ("", None)
            if other and (key not in prior or key == name and state == "승인 대기"):
                yield [index], f"‘{after['name']}’ {key[0]} 중복 · {shown} · {state} 용어 ‘{other['name']}’({other['line']}행)에서 사용 중"
    for (label, value), found in submitted.items():
        newcomers = [index for index, kept in found if not kept]
        if len(found) > 1 and newcomers and not renamed_together(label, [edits[index] for index, _ in found]):
            yield newcomers, f"신청한 용어끼리 {label} 중복 · {value}"


def renamed_together(label, edits):
    """전부터 이름이나 약어가 같던 용어들이 단어 변경으로 함께 바뀐 것인지."""
    field = {"용어명": "name", "영문 약어": "abbr"}.get(label)
    return bool(field) and all(live(before) for before, _ in edits) and len({name_key(before.get(field, "")) for before, _ in edits}) == 1


def spelling_notes(edits, approved, pending=()):
    """영문명을 새로 적었는데 다른 용어와 같은 곳: (변경 순번, 확인할 말). 막지 않는다."""
    moving = {before["line"] for before, _ in edits if before}
    owners = defaultdict(dict)
    for term in filter(live, [*(term for term in approved if term["line"] not in moving), *pending, *(after for _, after in edits)]):
        if value := name_key(term.get("english", "")):
            owners[value].setdefault(name_key(term["name"]), term["name"])
    for index, (before, after) in enumerate(edits):
        value = name_key(after.get("english", "")) if live(after) else ""
        if not value or live(before) and name_key(before.get("english", "")) == value:
            continue
        if others := [name for key, name in owners[value].items() if key != name_key(after["name"])]:
            yield index, f"영문명이 다른 용어와 같음 · {after['english']} · {', '.join(others[:3])}" + (f" 외 {len(others) - 3}개" if len(others) > 3 else "")


def too_long(book, term, columns):
    """도메인에 다 들어가지 않는 원천 (이름, 자료형)이 있으면 그 사실과 추천. 추천 도메인은 같은 분류어에서 모두 담는 가장 작은 규격이다."""
    over = [(where, datatype) for where, datatype in columns if exceeds(datatype, term["domain"])]
    if not over:
        return ""
    resolved = book.resolve(term, book.parts(term))
    code = domain_code(resolved) if resolved else None
    wide = [item for item in book.domains.values() if code and name_key(item["name"]) == name_key(resolved["name"]) and (domain_code(item) or ("",))[0] == code[0]
            and domain_code(item)[1] and not any(exceeds(datatype, domain_label(item)) for _, datatype in over)]
    target = domain_label(min(wide, key=lambda item: [int(n) for n in domain_code(item)[1].split(",")])) if wide else ""
    where, datatype = over[0]
    others = f" 외 {len(over) - 1}개" if len(over) > 1 else ""
    return (f"원천 자료형 {datatype}이 도메인 {term['domain']}보다 깁니다({where}{others}). "
            + (f"추천 · 도메인이 {target}인 다른 용어를 만들어 연결하세요. 한 용어로 쓰려면 ‘{term['name']}’의 도메인을 넓히세요({target})." if target
               else f"추천 · 더 큰 도메인을 먼저 신청하고 그 도메인으로 다른 용어를 만들어 연결하세요. 한 용어로 쓰려면 ‘{term['name']}’의 도메인을 넓히세요."))


def length_conflicts(db, edits, book):
    """새로 이은 원천이나 새로 정한 도메인에서 원천 마스터의 자료형이 도메인보다 긴 용어: (변경 순번, 까닭)."""
    wanted, found = defaultdict(list), defaultdict(list)
    for index, (before, after) in enumerate(edits):
        if live(after) and after.get("domain"):
            same = live(before) and before.get("domain") and not differing({"domain": before["domain"]}, {"domain": after["domain"]})
            for path in source_keys(after).keys() - (source_keys(before).keys() if same else set()):
                wanted[path].append(index)
    if not wanted:
        return
    for *cells, datatype in db.execute("""SELECT r.system,r.tbl,json_extract(r.payload,'$.column'),json_extract(r.payload,'$.datatype')
                                          FROM design_rows r JOIN mapping_master m ON m.design=r.design WHERE r.state!='deleted'"""):
        path = source_path(dict(zip(("system", "table", "column"), (cell or "" for cell in cells))))
        for index in wanted.get(name_key(path), ()):
            found[index].append((path, datatype))
    for index in sorted(found):
        if message := too_long(book, edits[index][1], found[index]):
            yield index, f"‘{edits[index][1]['name']}’ {message}"


def validate_lengths(db, edits, book):
    if found := list(length_conflicts(db, edits, book)):
        raise HTTPException(409, found[0][1] + (f" 같은 문제가 있는 용어가 {len(found) - 1}건 더 있습니다." if len(found) > 1 else ""))


def cascade_cautions(store, db, edits):
    found = spelling_notes(edits, (store.read("terms", db) or {}).get("entries", []))
    return [f"‘{edits[index][1]['name']}’ {note}" for index, note in found][:20]


def validate_terms(edits, approved, pending=()):
    for _, message in term_conflicts(edits, approved, pending):
        raise HTTPException(409, message)


def preview_terms(store, *, parsed=None, pasted=None, check=None):
    """(신청을 막는 까닭, 신청은 되지만 확인할 말)."""
    with store.session() as db:
        current = store.read("terms", db, deleted=True) or {}
        if check and check.base != current.get("fingerprint"):
            return "용어 사전이 변경됐습니다. 최신 승인본을 확인하세요.", []
        try:
            existing = links.index("terms", current)
            book = links.catalog(store, db)
            if check and check.edits:
                changes = cell_changes("terms", existing, check.edits, book)
            else:
                line = check.original_line if check else None
                original = next((e["name"] for e in existing.values() if e["line"] == line), "") if line else ""
                mode = "merge" if not check else "edit" if line else "add"
                body = SimpleNamespace(mode=mode, original=original, original_line=line, prefixes={})
                changes = compare("terms", existing, pasted, body, book, parsed=parsed)
            edits, waiting = [change[2:4] for change in changes], pending_terms(db)
            validate_terms(edits, existing.values(), waiting)
            validate_lengths(db, edits, book)
            return "", list(dict.fromkeys(note for _, note in spelling_notes(edits, existing.values(), waiting)))[:20]
        except HTTPException as exc:
            return exc.detail, []


def propose(store, kind, body, pasted, address):
    if not body.saved_by.strip():
        raise HTTPException(422, "요청자 이름을 입력해 주세요.")
    with store.session(write=True) as db:
        current = store.read(kind, db, deleted=True) or {}
        if current.get("fingerprint") != body.base:
            raise HTTPException(409, f"다른 사람이 먼저 사전을 바꿨습니다. 현재 판 {current.get('fingerprint')} · {current.get('saved_by')}. 다시 확인해 주세요.")
        book = links.catalog(store, db) if kind != "words" else None
        existing = links.index(kind, current)
        changes = (cell_changes(kind, existing, body.edits, book) if body.mode == "cells"
                   else compare(kind, existing, pasted, body, book))
        if not changes:
            raise HTTPException(422, "승인된 사전과 비교해 달라진 항목이 없습니다.")
        if kind == "words":
            if body.mode == "add":
                changes += released(existing.values(), changes[0][3])
            validate_word_changes(existing, changes)
            reasons = getattr(body, "reasons", {})
            for _, _, before, _, notes in changes:
                if before and (reason := reasons.get(before["line"])):
                    notes.append(reason)
        return enqueue(store, db, kind, body, address, changes, book)


def enqueue(store, db, kind, body, address, changes, book):
    if kind == "terms":
        approved = (store.read(kind, db) or {}).get("entries", [])
        edits, waiting = [change[2:4] for change in changes], pending_terms(db)
        validate_terms(edits, approved, waiting)
        validate_lengths(db, edits, book)
        for index, note in spelling_notes(edits, approved, waiting):
            changes[index][4].append(note)
    batch = db.execute("INSERT INTO batches(kind,label,author,submitted,address,base) VALUES(?,?,?,?,?,?)",
                       (kind, body.label.strip(), body.saved_by.strip(), now(), address, body.base)).lastrowid
    db.executemany("INSERT INTO changes(batch,action,name,prior,proposed,warnings) VALUES(?,?,?,?,?,?)",
                   ((batch, action, name, encode(before), encode(after), encode(warnings))
                    for action, name, before, after, warnings in changes))
    if book:
        db.executemany("INSERT INTO bindings(change_id,signature) VALUES(?,?)",
                       ((row["id"], links.binding(book, kind, json.loads(row["proposed"])))
                        for row in db.execute("SELECT id,proposed FROM changes WHERE batch=? AND action!='delete'", (batch,))))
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


CHANGE_COLUMNS = {
    "action": "c.action", "kind": "b.kind", "name": "c.name", "author": "b.author", "label": "b.label",
    "batch": "b.id", "reviewer": "coalesce(c.reviewer,'')", "status": "c.status",
    "content": "c.prior || ' ' || c.proposed",
}


TERM_ENTRY = "(CASE WHEN c.action='delete' THEN c.prior ELSE c.proposed END)"
TERM_COLUMNS = {
    **CHANGE_COLUMNS,
    **{key: f"json_extract({TERM_ENTRY},'$.{key}')" for key in ("description", "abbr", "domain", "english", "words")},
    **{key: f"coalesce(json_extract(m.payload,'$.{key}'),json_extract({TERM_ENTRY},'$.sources[0].{key}'))"
       for key in ("column", "system", "table")},
    **{key: f"json_extract(m.payload,'$.{key}')" for key in ("datatype", "korean")},
}


def change_list(store, status, batch, q, offset, limit, action, kind="", column_filter="", facet="", value_q=""):
    fields = TERM_COLUMNS if kind == "terms" else CHANGE_COLUMNS
    criteria = column_filters.read(column_filter, fields, facet)
    criteria.pop(facet, None)
    condition = ["c.status='pending'" if status == "pending" else "c.status!='pending'"]
    params = []
    if batch:
        condition.append("b.id=?")
        params.append(batch)
    if kind:
        condition.append("b.kind=?")
        params.append(kind)
    if action == "warning":
        condition.append("c.warnings!='[]'")
    elif action:
        condition.append("c.action=?")
        params.append(action)
    if q.strip():
        condition.append("instr(lower(c.name || ' ' || b.label || ' ' || b.author || ' ' || coalesce(c.reviewer,'') || ' ' || c.prior || ' ' || c.proposed),lower(?))>0")
        params.append(q.strip())
    parts, values = column_filters.conditions(criteria, fields)
    source = " FROM changes c JOIN batches b ON c.batch=b.id"
    select = "SELECT c.*,b.kind,b.author,b.submitted,b.label"
    if status != "pending":
        source += " LEFT JOIN review_originals o ON o.change_id=c.id"
        source += " LEFT JOIN undone u ON u.change_id=c.id LEFT JOIN changes v ON v.id=u.by_change"
        select += ",o.proposed AS submitted_entry,o.warnings AS submitted_warnings,v.batch AS undone"
    if kind == "terms":
        source += """ LEFT JOIN design_rows m ON m.rowid=(
            SELECT r.rowid FROM design_rows r WHERE r.change_id=c.id ORDER BY r.line LIMIT 1)"""
        select += ",m.payload AS mapping"
    source += " WHERE " + " AND ".join(condition + parts)
    params += values
    order = "c.id" if status == "pending" else "c.decided DESC,c.id DESC"
    with store.session() as db:
        if facet:
            return column_filters.sql_options(db, fields[facet], source, params, value_q)
        total = db.execute("SELECT count(*)" + source, params).fetchone()[0]
        rows = db.execute(select + source + f" ORDER BY {order} LIMIT ? OFFSET ?",
                          (*params, limit, offset))
        items = []
        for row in rows:
            entry = dict(row)
            if original := entry.pop("submitted_entry", None):
                entry["submitted_entry"] = json.loads(original)
                entry["submitted_warnings"] = json.loads(entry["submitted_warnings"])
            else:
                entry.pop("submitted_warnings", None)
            if payload := entry.pop("mapping", None):
                mapping = json.loads(payload)
                entry["mapping"] = {key: mapping.get(key, "") for key in
                                    ("line", "column", "system", "table", "datatype", "korean", "basis")}
            for key, target in (("prior", "before"), ("proposed", "after"), ("warnings", "warnings")):
                entry[target] = json.loads(entry.pop(key))
            entry["cascade"] = cascade_origin(entry["label"])
            items.append(entry)
        terms = [row for row in items if row["kind"] == "terms" and row["after"]]
        if terms:
            lexicon = store.lexicon()
            for row in terms:
                row["compare"] = naming.similar_terms(lexicon, row["after"]["name"], row["after"].get("abbr", ""),
                                                      (row["before"] or {}).get("line"), english=row["after"].get("english", ""))
        if status == "pending":
            linked = [row for row in items if row["before"] and row["kind"] in ("words", "domains")]
            if linked:
                book = links.catalog(store, db)
                counts = Counter()
                for term in (store.read("terms", db) or {}).get("entries", []):
                    parts = book.parts(term)
                    counts.update(("words", key) for key in set(map(name_key, parts)))
                    domain = book.resolve(term, parts)
                    if domain:
                        counts["domains", identity("domains", domain)] += 1
                for row in linked:
                    row["linked_terms"] = counts[row["kind"], identity(row["kind"], row["before"])]
        return {"total": total, "items": items}


def word_links(rows):
    """한 묶음에서 서로 기대는 단어 변경: 동의어 승격(원래 단어, 새 단어)과 양방향 유의어."""
    added, removed, similar = {}, [], {}
    for cid, prior, proposed in rows:
        before, after = json.loads(prior), json.loads(proposed)
        if not after or is_deleted(after):
            continue
        key = name_key(after["name"])
        if not before or is_deleted(before):
            added[key] = cid
            continue
        for alias in set(map(name_key, before.get("synonyms", []))) - set(map(name_key, after.get("synonyms", []))):
            removed.append((cid, alias, before))
        for other in set(map(name_key, after.get("similar", []))) - set(map(name_key, before.get("similar", []))):
            similar[key, other] = cid
    return ([(owner, added[alias], alias, before) for owner, alias, before in removed if alias in added],
            [(a, similar[other, key], key, other) for (key, other), a in similar.items() if (other, key) in similar])


def paired_words(db, batch, selected, corrections):
    promoted, mutual = word_links(db.execute("SELECT id,prior,proposed FROM changes WHERE batch=? AND status='pending'", (batch,)))

    def together(a, b):
        if (a in selected) != (b in selected):
            raise HTTPException(409, "서로 연결된 단어 변경입니다. 같은 묶음에서 두 항목을 함께 선택해 처리하세요.")
        return a in selected

    for owner, promotion, alias, before in promoted:
        if not together(owner, promotion) or corrections is None:
            continue
        new = corrections[promotion]
        meaning = name_key(new.get("description", ""))
        if name_key(new["name"]) != alias or not meaning or meaning in (
                name_key(before.get("description", "")), name_key(corrections[owner].get("description", ""))):
            raise HTTPException(409, f"동의어에서 승격하는 단어의 이름을 유지하고 ‘{before['name']}’와 다른 정의를 입력하세요.")
    for a, b, key, other in mutual:
        if together(a, b) and corrections is not None:
            after = corrections[a]
            if name_key(after["name"]) != key or other not in map(name_key, after.get("similar", [])):
                raise HTTPException(409, "한 쌍의 유의어는 양쪽 이름과 연결을 유지하세요. 관계를 바꾸려면 함께 반려하세요.")


def selection(db, body):
    if bool(body.ids) == bool(body.all_pending):
        raise HTTPException(422, "선택한 후보 또는 묶음 전체 중 하나를 지정해 주세요.")
    if not body.corrections.keys() <= set(body.ids):
        raise HTTPException(422, "선택한 항목만 수정할 수 있습니다.")
    batch = db.execute("SELECT * FROM batches WHERE id=?", (body.batch,)).fetchone()
    sql = "SELECT c.*,s.signature FROM changes c LEFT JOIN bindings s ON c.id=s.change_id WHERE batch=? AND status='pending'"
    if body.ids:
        sql += " AND c.id IN (" + ",".join("?" for _ in body.ids) + ")"
    rows = db.execute(sql + " ORDER BY c.id", (body.batch, *body.ids)).fetchall()
    if not batch or not rows or len(rows) != (body.all_pending or len(body.ids)):
        raise HTTPException(409, "다른 관리자가 먼저 처리했습니다. 대기 목록을 새로 읽어 주세요.")
    if batch["kind"] == "words" and body.ids:
        paired_words(db, batch["id"], {r["id"] for r in rows}, None)
    return batch, rows


def modified(store, db, kind, edits):
    """승인할 변경을 승인본에 얹는다. 삭제는 줄을 지우지 않고 DEL_YN=Y로 남긴다."""
    existing = links.index(kind, store.read(kind, db, deleted=True))
    next_line = max((row["line"] for row in existing.values()), default=0)
    by_line = {row["line"]: row for row in existing.values()}
    for before, after in edits:
        if kind in ID_PREFIX and before and (current := by_line.get(before["line"])):
            if content(kind, current) == content(kind, before):
                before["id"] = current.get("id", "")
                if after:
                    after["id"] = before["id"]
        if kind == "terms" and not before and after["id"] and identity(kind, after) in existing:
            after["id"] = ""
        key = identity(kind, before or after)
        target = identity(kind, after or before)
        if content(kind, existing.get(key)) != content(kind, before) or (target != key and target in existing):
            raise HTTPException(409, f"‘{(before or after)['name']}’ 항목이 이미 바뀌었거나 겹칩니다. 반려하고 다시 요청해 주세요.")
        if not after:
            existing[key] = {**existing[key], "deleted": "Y"}
            continue
        if key != target:
            del existing[key]
        if after:
            if not before:
                next_line = max(next_line + 1, after["line"])
                after["line"] = next_line
            existing[target] = after
    return existing


def correct_entry(kind, proposed, patch, book):
    if not proposed or is_deleted(proposed):
        raise HTTPException(422, "삭제 요청은 수정할 수 없습니다.")
    values = comparable(kind, proposed)
    if not patch or not patch.keys() <= values.keys() - {"line", "id", "sources", "deleted"}:
        raise HTTPException(422, "수정할 수 없는 열입니다. ID·원천 매핑·삭제 여부는 신청값을 유지하세요.")
    values.update({key: value.strip() for key, value in patch.items()})
    if not values["name"]:
        raise HTTPException(422, "이름을 입력하세요.")
    if kind == "terms" and name_key(values["name"]) != name_key(proposed["name"]) and "words" not in patch:
        values["words"] = ""
        values["words"] = "+".join(book.parts(values))
    if kind == "domains" and "domain" in patch:
        for key in ("format", "type", "length"):
            if key not in patch:
                values[key] = ""
    items, issues = KINDS[kind][1](entry_sheet(kind, [values]))
    if error := blocking_error(issues):
        raise HTTPException(422, error)
    if not items:
        raise HTTPException(422, "이름과 필수 항목을 확인하세요.")
    after = to_dict(items[0])
    if after == comparable(kind, proposed):
        raise HTTPException(422, "신청 원안과 같은 값입니다. 다른 값을 입력하거나 수정 되돌리기를 누르세요.")
    if kind == "terms" and after["sources"] != proposed.get("sources", []):
        raise HTTPException(422, "신청 원천이 바뀌었습니다. 원천을 확인하세요.")
    warnings = [ISSUES[i.code] for i in issues]
    if kind == "terms":
        warnings.extend(book.describe(after)["checks"] + naming.cautions(book.parts(after), book.lexicon))
        expected = links.computed(book.words, book.parts(after), "abbr")
        if expected and expected != after["abbr"]:
            warnings.append("단어 사전 약어와 다름 · " + expected)
    if kind == "domains" and book.words.get(name_key(after["name"]), {}).get("classifier") != "Y":
        warnings.append("분류어로 승인된 단어인지 확인하세요")
    return {"after": after, "warnings": list(dict.fromkeys(warnings))}


def preview_changes(store, db, batch, rows, corrections):
    kind = batch["kind"]
    edits = [(json.loads(r["prior"]), json.loads(r["proposed"])) for r in rows]
    book = links.catalog(store, db) if kind != "words" else None
    for before, after in edits:
        if before and not is_deleted(before) and after and is_deleted(after):
            raise HTTPException(409, "삭제 표시가 수정으로 신청됐습니다. 반려한 뒤 삭제로 다시 신청하세요.")
    if book:
        for row, (_, after) in zip(rows, edits):
            if not row["signature"] or row["signature"] == links.binding(book, kind, after):
                continue
            if kind == "domains":
                if book.words.get(name_key(after["name"]), {}).get("classifier") == "Y":
                    continue
                raise HTTPException(409, f"‘{after['name']}’ 단어의 분류어 여부를 Y로 승인한 뒤 도메인을 다시 검토하세요.")
            raise HTTPException(409, f"‘{row['name']}’의 구성 단어나 도메인이 바뀌었습니다. 반려 후 다시 요청하세요.")
    corrected, signatures = {}, {}
    for index, row in enumerate(rows):
        cid = row["id"]
        if cid not in corrections:
            continue
        before, proposed = edits[index]
        result = correct_entry(kind, proposed, corrections[cid], book)
        after = result["after"]
        if before and content(kind, before) == content(kind, after):
            raise HTTPException(422, "수정한 값이 기존 승인본과 같습니다. 신청 내용을 확인하세요.")
        corrected[cid] = result
        edits[index] = (before, after)
        if kind != "words":
            signatures[cid] = links.binding(book, kind, after)
    final = modified(store, db, kind, edits)
    if kind == "terms":
        approved, waiting = (store.read("terms", db) or {}).get("entries", []), pending_terms(db, {row["id"] for row in rows}) if corrected else ()
        validate_terms(edits, approved, waiting)
        validate_lengths(db, edits, book)
        for index, note in spelling_notes(edits, approved, waiting) if corrected else ():
            if rows[index]["id"] in corrected:
                corrected[rows[index]["id"]]["warnings"].append(note)
    if kind == "words":
        proposed = {r["id"]: after for r, (_, after) in zip(rows, edits)}
        paired_words(db, batch["id"], proposed.keys(), proposed)
        check_words(final.values(), {name_key(after["name"]) for _, after in edits if after})
    effects, choices, groups = links.plan(store, db, kind, edits, final)
    if effects.get("terms"):
        validate_terms(effects["terms"], (store.read("terms", db) or {}).get("entries", []))
        validate_lengths(db, effects["terms"], links.catalog(store, db))
    impact = links.impact(effects, choices, groups)
    if effects.get("terms"):
        impact["cautions"] = cascade_cautions(store, db, effects["terms"])
    if corrected:
        impact["corrected"] = corrected
        impact["version"] = fingerprint("review", [impact, signatures, {"ids": [r["id"] for r in rows]}])
    return final, effects, impact, edits


def preview_review(store, body):
    with store.session() as db:
        batch, rows = selection(db, body)
        result = preview_changes(store, db, batch, rows, body.corrections)[2]
        result["versions"] = {kind: (store.read(kind, db) or {}).get("fingerprint") for kind in {batch["kind"], "terms"}}
        return result


def entry_sheet(kind, entries):
    fields = KINDS[kind][0]
    columns = {f.key: i for i, f in enumerate(fields)}
    headers = [f.label for f in fields]

    def cell(key, value):
        if key == "sources":
            return ", ".join(map(source_path, value))
        return ", ".join(value) if isinstance(value, list) else value

    return Pasted(headers, True, columns, [(e["line"], [cell(f.key, e.get(f.key, "")) for f in fields]) for e in entries])


def numbered(db, kind, entries, batch=None):
    reserved = (json.loads(row[0]).get("id") for row in db.execute(
        "SELECT proposed FROM changes WHERE batch=? AND status='pending' AND action='add'", (batch,))) if batch else ()
    try:
        return number_entries(kind, entries, reserved)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def publish(db, kind, existing, label, reviewer, address, decided, *, batch=None):
    entries = list(existing.values())
    if kind in ID_PREFIX:
        assigned = numbered(db, kind, entries, batch)
        if kind == "terms":
            relations.follow_ids(db, entries, assigned)
        entries = assigned
        by_line = {entry["line"]: entry for entry in entries}
        for key, entry in existing.items():
            existing[key] = by_line[entry["line"]]
    sheet = entry_sheet(kind, entries)
    items, issues = KINDS[kind][1](sheet)
    if len(items) != len(existing) or any(i.code == "invalid_source" for i in issues):
        raise HTTPException(409, "변경 후 항목이 겹치거나 원천을 읽을 수 없습니다.")
    result = summary(kind, items, issues, headers=sheet.headers, columns=sheet.columns, label=label,
                     saved_at=decided, saved_by=reviewer, saved_from=address)
    payload = {"schema": SCHEMA, **result, "entries": [to_dict(i) for i in items]}
    db.execute("INSERT OR REPLACE INTO published VALUES(?,?,?)", (kind, uuid.uuid4().hex, encode(payload)))
    return result["fingerprint"]


def save_correction(db, cid, result, kind):
    after = result["after"]
    db.execute("INSERT INTO review_originals SELECT id,proposed,warnings FROM changes WHERE id=?", (cid,))
    db.execute("UPDATE changes SET name=?,proposed=?,warnings=? WHERE id=?",
               (after["name"], encode(after), encode(result["warnings"]), cid))
    if kind != "terms":
        return
    rows = db.execute("SELECT design,line,payload FROM design_rows WHERE state='pending' AND change_id=?", (cid,)).fetchall()
    for design, line, payload in rows:
        row = json.loads(payload)
        for key in ("name", "abbr", "english", "words", "domain", "definition"):
            value = after["description" if key == "definition" else key]
            if row.get(key) != value:
                row[key] = value
                row.setdefault("origins", {})[key] = "manual"
        row.update(basis="관리자 수정 승인", citation="", target=None, reviewed=True)
        row.pop("manual_column", None)
        row.pop("manual", None)
        db.execute("UPDATE design_rows SET payload=?,search=? WHERE design=? AND line=?",
                   (encode(row), columns.search_text(row), design, line))


def term_changes(store, db, rows, final):
    book = links.catalog(store, db)
    for row in rows:
        before = json.loads(row["prior"])
        if not before:
            continue
        if row["action"] == "delete":
            parts = book.parts(before)
            derived = [key for key in ("abbr", "english")
                       if before.get(key) and before[key] == links.computed(book.words, parts, key)]
            db.execute("INSERT OR REPLACE INTO removed_term_fields VALUES(?,?)", (relations._key(before), encode(derived)))
        elif not before.get("id"):
            after = final.get(identity("terms", json.loads(row["proposed"])))
            if after and not after.get("id") and name_key(before["name"]) == name_key(after["name"]):
                relations.follow_sources(db, before, after)


def replace_domains(impact, replacements):
    """지워지는 도메인을 쓰던 용어에 고른 대체 도메인을 넣는다."""
    for row in impact["terms"]:
        if row["group"]:
            replacement = replacements.get(row["before"]["line"])
            if replacement not in impact["choices"][row["group"]]:
                raise HTTPException(409, "연결된 용어마다 같은 분류어의 대체 도메인을 선택하세요.")
            row["after"]["domain"] = replacement


CASCADE = "요청 #{} 연쇄 반영"


def cascade_origin(label):
    """단어·도메인 변경에 따라 함께 바뀐 묶음이면 그 변경의 요청 번호."""
    found = re.fullmatch(re.escape(CASCADE).replace(r"\{\}", r"(\d+)"), label or "")
    return int(found[1]) if found else None


def cascade(store, db, batch, effects, note, reviewer, address, decided):
    """단어·도메인 변경에 따라 바뀌는 용어와 도메인을 승인본에 반영하고 이력에 남긴다."""
    for kind, edits in effects.items():
        updated = modified(store, db, kind, edits)
        label = CASCADE.format(batch["id"])
        revision = publish(db, kind, updated, label, reviewer, address, decided)
        linked = db.execute("INSERT INTO batches(kind,label,author,submitted,address,base) VALUES(?,?,?,?,?,?)",
                            (kind, label, batch["author"], batch["submitted"], batch["address"], None)).lastrowid
        db.executemany("""INSERT INTO changes(batch,action,name,prior,proposed,warnings,status,reviewer,decided,note,fingerprint)
                          VALUES(?,'edit',?,?,?,'[]','approved',?,?,?,?)""",
                       ((linked, after["name"], encode(before), encode(after), reviewer, decided, note, revision)
                        for before, after in edits))


def approve(store, db, batch, rows, body, reviewer, address, decided):
    final, effects, impact, selected = preview_changes(store, db, batch, rows, body.corrections)
    if (body.corrections or body.impact) and body.impact != impact["version"]:
        raise HTTPException(409, "영향받는 항목이 달라졌습니다. 승인 창을 다시 열어 주세요.")
    replace_domains(impact, body.replacements if body.impact else {})
    if effects.get("terms"):
        validate_lengths(db, effects["terms"], links.catalog(store, db))
    for cid, result in impact.get("corrected", {}).items():
        save_correction(db, cid, result, batch["kind"])
    if batch["kind"] == "words":
        links.rebind(store, db)
    if batch["kind"] == "terms":
        term_changes(store, db, rows, final)
    version = publish(db, batch["kind"], final, batch["label"], reviewer, address, decided, batch=batch["id"])
    if batch["kind"] in ID_PREFIX:
        for row, (_, approved) in zip(rows, selected, strict=True):
            if not approved:
                continue
            proposed = impact.get("corrected", {}).get(row["id"], {}).get("after") or json.loads(row["proposed"])
            actual = final[identity(batch["kind"], approved)]
            if proposed.get("id") != actual.get("id"):
                db.execute("UPDATE changes SET proposed=? WHERE id=?", (encode({**proposed, "id": actual["id"]}), row["id"]))
    cascade(store, db, batch, effects, body.note.strip(), reviewer, address, decided)
    return version


def review(store, body, address):
    if body.corrections and body.decision != "approved":
        raise HTTPException(422, "반려할 때는 수정한 값을 반영할 수 없습니다.")
    if not body.reviewer.strip() or (body.decision == "rejected" and not body.note.strip()):
        raise HTTPException(422, "관리자 이름과 반려 시 사유를 입력해 주세요.")
    with store.session(write=True) as db:
        batch, rows = selection(db, body)
        decided, reviewer = now(), body.reviewer.strip()
        version = approve(store, db, batch, rows, body, reviewer, address, decided) if body.decision == "approved" else None
        db.executemany("UPDATE changes SET status=?,reviewer=?,decided=?,note=?,fingerprint=? WHERE id=?",
                       ((body.decision, reviewer, decided, body.note.strip(), version, row["id"]) for row in rows))
        db.execute("""UPDATE designs SET revision=revision+1 WHERE id IN (
            SELECT design FROM design_rows r JOIN changes c ON c.id=r.change_id
            WHERE c.batch=? AND r.state='pending' AND c.status!='pending')""", (body.batch,))
        db.execute("""UPDATE design_rows SET state=?,version=version+1 WHERE state='pending'
            AND change_id IN (SELECT id FROM changes WHERE batch=? AND status=?)""", (body.decision, body.batch, body.decision))
        return {"count": len(rows), "fingerprint": version}


def cell_changes(kind, existing, edits, book):
    by_line = {row["line"]: (key, row) for key, row in existing.items()}
    if len(by_line) != len(existing) or len({edit.line for edit in edits}) != len(edits):
        raise HTTPException(409, "수정할 행을 구별할 수 없습니다. 사전을 다시 확인해 주세요.")
    changes, targets = [], set()
    for edit in edits:
        if edit.line not in by_line:
            raise HTTPException(409, f"{edit.line}행의 승인본이 없습니다. 사전을 다시 확인해 주세요.")
        key, before = by_line[edit.line]
        if is_deleted(before):
            raise HTTPException(409, f"{edit.line}행은 삭제된 항목입니다. 관리자가 복원한 뒤 수정하세요.")
        values = to_dict(from_dict(kind, before))
        values.pop("line")
        if not edit.values.keys() <= values.keys() - {"id", "deleted"}:
            raise HTTPException(422, "수정 가능한 열을 확인하세요. ID는 자동으로 부여합니다. 삭제는 삭제 요청으로 신청하세요.")
        if "sources" in values:
            values["sources"] = ", ".join(map(source_path, values["sources"]))
        for field in ("synonyms", "forbidden", "similar"):
            if field in values:
                values[field] = ", ".join(values[field])
        values.update(edit.values)
        pasted = Pasted(list(values), False, {k: i for i, k in enumerate(values)}, [(edit.line, list(values.values()))])
        body = SimpleNamespace(mode="edit", original=before["name"], original_line=edit.line, prefixes={})
        for change in compare(kind, {key: before}, pasted, body, book):
            target = identity(kind, change[3])
            if target in targets or (key != target and target in existing):
                raise HTTPException(409, f"{edit.line}행 · 이미 같은 항목이 있습니다.")
            targets.add(target)
            changes.append(change)
    return changes


def revived(store, db, kind, row):
    """삭제를 푼 항목. 사전에서 계산했던 약어·영문명은 지금 단어 사전으로 다시 맞춘다."""
    after = {**row, "deleted": ""}
    archived = kind == "terms" and db.execute("SELECT fields FROM removed_term_fields WHERE term=?", (relations._key(row),)).fetchone()
    if archived:
        book = links.catalog(store, db)
        parts = book.parts(after)
        for key in json.loads(archived[0]):
            value = links.computed(book.words, parts, key)
            if not value:
                raise HTTPException(409, "용어를 복원하기 전에 현재 구성 단어와 영문 표기를 확인하세요.")
            after[key] = value
    return after


def restore(store, kind, lines, reviewer, note, address):
    """관리자가 삭제(DEL_YN=Y)한 항목을 되살린다. 승인과 같이 새 판을 내고 이력에 '복원'으로 남긴다."""
    if not reviewer.strip() or not lines:
        raise HTTPException(422, "관리자 이름과 복원할 행을 입력해 주세요.")
    with store.session(write=True) as db:
        current = store.read(kind, db, deleted=True) or {}
        existing = links.index(kind, current)
        by_line = {row["line"]: key for key, row in existing.items()}
        edits = []
        for line in dict.fromkeys(lines):
            row = existing.get(by_line.get(line))
            if not row or not is_deleted(row):
                raise HTTPException(409, f"{line}행은 삭제된 항목이 아닙니다. 사전을 새로 읽어 주세요.")
            after = existing[by_line[line]] = revived(store, db, kind, row)
            edits.append((row, after))
        if kind == "words":
            check_words(existing.values(), {name_key(after["name"]) for _, after in edits})
            links.rebind(store, db)
        decided, reviewer = now(), reviewer.strip()
        if kind == "domains":
            links.plan(store, db, kind, [(None, after) for _, after in edits], existing)
        if kind == "terms":
            validate_terms(edits, current.get("entries", []), pending_terms(db))
            validate_lengths(db, edits, links.catalog(store, db))
        version = publish(db, kind, existing, "삭제 복원", reviewer, address, decided)
        batch = db.execute("INSERT INTO batches(kind,label,author,submitted,address,base) VALUES(?,?,?,?,?,?)",
                           (kind, "삭제 복원", reviewer, decided, address, current.get("fingerprint"))).lastrowid
        db.executemany("""INSERT INTO changes(batch,action,name,prior,proposed,warnings,status,reviewer,decided,note,fingerprint)
                          VALUES(?,'restore',?,?,?,'[]','approved',?,?,?,?)""",
                       ((batch, after["name"], encode(before), encode(after), reviewer, decided, note.strip(), version)
                        for before, after in edits))
        return {"count": len(edits), "fingerprint": version}
