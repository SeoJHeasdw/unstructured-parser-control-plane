"""승인된 변경 되돌리기. 이력은 지우지 않고 반대 방향의 변경을 새로 남긴다."""
import json

from fastapi import HTTPException

from app.standards import links, workflow
from app.standards.dictionary import comparable, identity, is_deleted, name_key
from app.standards.store import fingerprint
from app.standards.workflow import encode

SHOWN = 200
# 서로 맞아야 하는 칸. 한 칸이라도 그 뒤에 따로 바뀌었으면 나머지만 되돌리지 않는다.
TOGETHER = {"terms": {"name", "words", "abbr", "english"}, "domains": {"name", "domain", "format", "type", "length"}}
LABEL = "요청 #{} 되돌리기"
PAIRED = "서로 연결된 단어 변경이라 함께 되돌립니다."


class Blocked(Exception):
    """이 항목은 자동으로 되돌리지 않는다."""


def _picked(db, change, whole):
    """되돌릴 이력과 신청 묶음. 묶음에서 아직 되돌리지 않은 승인 건 가운데 고르고, 짝인 단어 변경은 함께 고른다."""
    row = db.execute("""SELECT c.status,c.batch,b.kind,b.label FROM changes c JOIN batches b ON b.id=c.batch
                        WHERE c.id=?""", (change,)).fetchone()
    if not row or row["status"] != "approved":
        raise HTTPException(409, "승인된 변경만 되돌릴 수 있습니다.")
    if origin := workflow.cascade_origin(row["label"]):
        raise HTTPException(409, f"다른 변경에 따라 함께 바뀐 항목입니다. 원래 변경(요청 #{origin})을 되돌리면 같이 돌아갑니다.")
    rows = db.execute("""SELECT c.* FROM changes c LEFT JOIN undone u ON u.change_id=c.id
                         WHERE c.batch=? AND c.status='approved' AND u.change_id IS NULL ORDER BY c.id""", (row["batch"],)).fetchall()
    if change not in {r["id"] for r in rows}:
        raise HTTPException(409, "이미 되돌린 변경입니다.")
    if whole:
        return row, rows, rows
    chosen, frontier = {change}, [change]
    pairs = [pair[:2] for group in workflow.word_links([(r["id"], r["prior"], r["proposed"]) for r in rows]) for pair in group] if row["kind"] == "words" else []
    while frontier:
        one = frontier.pop()
        new = {b if a == one else a for a, b in pairs if one in (a, b)} - chosen
        chosen |= new
        frontier.extend(new)
    return row, rows, [r for r in rows if r["id"] in chosen]


def _values(kind, entry):
    return {key: value for key, value in comparable(kind, entry).items() if key not in ("line", "id")}


def _label(kind, entry):
    return identity(kind, entry) if kind == "domains" else name_key(entry["name"])


class Reversal:
    """이력 한 건을 지금 사전에 맞춰 뒤집은 결과."""

    def __init__(self, store, db, kind, book):
        self.store, self.db, self.kind, self.book = store, db, kind, book
        entries = (store.read(kind, db, deleted=True) or {}).get("entries", [])
        self.existing = links.index(kind, {"entries": entries})
        self.by_line = {row["line"]: row for row in entries}
        self.by_name = {_label(kind, row): row for row in entries}
        self.waiting = {}
        for cid, batch, prior in db.execute("""SELECT c.id,c.batch,c.prior FROM changes c JOIN batches b ON b.id=c.batch
                                          WHERE b.kind=? AND c.status='pending'""", (kind,)):
            if before := json.loads(prior):
                self.waiting[before["line"]] = cid, batch

    def current(self, entry):
        """이력의 항목이 지금 사전의 어느 줄인지. 줄이 같아도 이름과 ID가 모두 다르면 다른 항목이다."""
        row = self.by_line.get(entry["line"])
        if row and (name_key(row["name"]) == name_key(entry["name"]) or entry.get("id") and entry["id"] == row.get("id")):
            return row
        return self.by_name.get(_label(self.kind, entry))

    def __call__(self, row):
        prior, proposed = json.loads(row["prior"]), json.loads(row["proposed"])
        now = self.current(proposed or prior)
        item = {"id": row["id"], "name": (now or proposed or prior)["name"], "action": "edit", "before": now, "after": None,
                "kept": [], "notes": [], "blocked": ""}
        try:
            if not now:
                raise Blocked("지금 사전에 없는 항목입니다.")
            if not proposed:
                item.update(action="restore", after=self.revive(now))
            elif not prior or is_deleted(prior):
                item.update(action="delete", after=self.withdraw(now, proposed))
            else:
                item["after"], item["kept"] = self.revert(now, prior, proposed)
        except Blocked as exc:
            item["blocked"] = str(exc)
            return item
        if now["line"] in self.waiting:
            item["notes"].append(f"승인 대기 중인 신청(요청 #{self.waiting[now['line']][1]})은 반려하고 다시 신청해야 합니다.")
        if self.kind == "terms" and item["after"]:
            old = self.book.describe(now, spelling=True)["checks"]
            item["notes"] += [note for note in self.book.describe(item["after"], spelling=True)["checks"] if note not in old]
        return item

    def revive(self, now):
        if not is_deleted(now):
            raise Blocked("이미 사전에 있습니다.")
        try:
            return workflow.revived(self.store, self.db, self.kind, now)
        except HTTPException as exc:
            raise Blocked(exc.detail) from exc

    def withdraw(self, now, proposed):
        if is_deleted(now):
            raise Blocked("이미 삭제된 항목입니다.")
        if _values(self.kind, now) != _values(self.kind, proposed):
            raise Blocked("추가한 뒤에 다른 변경이 있었습니다. 필요하면 사전에서 삭제를 신청하세요.")

    def revert(self, now, prior, proposed):
        if is_deleted(now):
            raise Blocked("지금은 삭제된 항목입니다. 먼저 복원하세요.")
        old, new, live = (_values(self.kind, entry) for entry in (prior, proposed, now))
        touched = [key for key in new if old[key] != new[key] and key != "sources"]
        undo = {key for key in touched if live[key] == new[key]}
        later = [key for key in touched if live[key] not in (old[key], new[key])]
        after = {**comparable(self.kind, now), **{key: old[key] for key in undo}}
        together = TOGETHER.get(self.kind, set())
        if self.kind == "terms" and undo & {"name", "words"}:
            for key in [key for key in later if key in ("abbr", "english")]:
                value = links.computed(self.book.words, self.book.parts(after), key)
                if value and live[key] == links.computed(self.book.words, self.book.parts(now), key):
                    after[key] = value
                    later.remove(key)
        if (self.kind == "domains" or undo & {"name", "words"}) and undo & together and together & set(later):
            raise Blocked("이름이나 규격의 일부가 그 뒤에 따로 바뀌어 함께 되돌릴 수 없습니다. 사전에서 직접 고치세요.")
        if self.kind == "terms":
            before, added, linked = (workflow.source_keys(entry) for entry in (prior, proposed, now))
            sources = {**{path: s for path, s in linked.items() if path in before or path not in added},
                       **{path: s for path, s in before.items() if path not in added}}
            if sources.keys() != linked.keys():
                undo.add("sources")
                after["sources"] = list(sources.values())
        if not undo:
            raise Blocked("같은 칸이 그 뒤에 다시 바뀌었습니다." if later else "이미 이전 값입니다.")
        return after, later


def _settle(work, items):
    """지금 사전과 부딪치는 항목을 까닭과 함께 뺀다. 남은 항목끼리 다시 부딪치지 않을 때까지 되풀이한다."""
    kind, db, store, existing = work.kind, work.db, work.store, work.existing
    if kind == "words":
        used, classes = {}, {name_key(row["name"]) for row in work.book.domains.values()}
        for term in (store.read("terms", db) or {}).get("entries", []):
            for key in set(map(name_key, work.book.parts(term))):
                used[key] = used.get(key, 0) + 1
    for item in items:
        if item["blocked"]:
            continue
        before, after = item["before"], item["after"]
        other = existing.get(identity(kind, after)) if after else None
        if other and other["line"] != before["line"]:
            item["blocked"] = f"‘{after['name']}’ 이름을 지금 다른 항목이 씁니다."
        if kind == "words":
            key = name_key(before["name"])
            if not after and key in used:
                item["blocked"] = f"용어 {used[key]:,}개가 쓰는 단어입니다. 연결된 용어부터 되돌리거나 단어 조합을 바꾸세요."
            elif key in classes and not is_deleted(before) and before.get("classifier") == "Y" and (after or {}).get("classifier") != "Y":
                item["blocked"] = "도메인이 쓰는 분류어입니다. 도메인을 먼저 정리하세요."
    while ready := [item for item in items if not item["blocked"]]:
        found = []
        if kind == "terms":
            own = {work.waiting[item["before"]["line"]][0] for item in ready if item["before"]["line"] in work.waiting}
            found = [(set(indexes), message) for indexes, message in workflow.term_conflicts(
                [(item["before"], item["after"]) for item in ready], existing.values(), workflow.pending_terms(db, own))]
            found += [({index}, message) for index, message in workflow.length_conflicts(db, [(item["before"], item["after"]) for item in ready], work.book)]
        elif kind == "words":
            final = {row["line"]: row for row in existing.values()}
            final.update((item["before"]["line"], item["after"] or {**item["before"], "deleted": "Y"}) for item in ready)
            keys = [name_key(item["after"]["name"]) if item["after"] else None for item in ready]
            found = [({at for at, key in enumerate(keys) if key in among}, message)
                     for among, message in workflow.word_conflicts(final.values(), set(keys) - {None})]
        for indexes, message in found:
            for at in indexes:
                ready[at]["blocked"] = ready[at]["blocked"] or message
        if not found:
            break
    if kind == "terms":
        edits = [(item["before"], item["after"]) for item in ready]
        for index, note in workflow.spelling_notes(edits, existing.values()):
            ready[index]["notes"].append(note)
    return ready


def _plan(store, db, change, whole):
    batch, rows, picked = _picked(db, change, whole)
    kind = batch["kind"]
    work = Reversal(store, db, kind, links.catalog(store, db))
    items = [work(row) for row in picked]
    if not whole and len(items) > 1:
        for item in items:
            item["notes"].append(PAIRED)
        if stuck := next((item for item in items if item["blocked"]), None):
            for item in items:
                item["blocked"] = item["blocked"] or f"짝인 ‘{stuck['name']}’ 변경을 되돌릴 수 없습니다."
    ready = _settle(work, items)
    edits = [(dict(item["before"]), item["after"] and dict(item["after"])) for item in ready]
    effects, impact, final, error = {}, links.impact({}, {}, {}), None, ""
    if ready:
        try:
            final = workflow.modified(store, db, kind, edits)
            # 되살린 항목은 새로 생긴 것처럼 본다. 단어 복원은 용어를 바꾸지 않는다.
            moved = [(None if is_deleted(before) else before, after) for before, after in edits
                     if not (kind == "words" and is_deleted(before))]
            effects, choices, groups = links.plan(store, db, kind, moved, final)
            if effects.get("terms"):
                workflow.validate_terms(effects["terms"], (store.read("terms", db) or {}).get("entries", []))
                workflow.validate_lengths(db, effects["terms"], links.catalog(store, db))
            impact = links.impact(effects, choices, groups)
            if effects.get("terms"):
                impact["cautions"] = workflow.cascade_cautions(store, db, effects["terms"])
        except HTTPException as exc:
            error = exc.detail
    version = fingerprint("undo", [{"impact": impact["version"], "kind": kind, "dictionary": (store.read(kind, db) or {}).get("fingerprint"),
                                    "items": [[item["id"], item["after"]] for item in ready], "held": [item["id"] for item in items if item["blocked"]]}])
    return {"batch": batch["batch"], "kind": kind, "whole": len(rows), "items": items, "ready": ready, "edits": edits,
            "effects": effects, "impact": impact, "final": final, "error": error, "version": version}


def preview(store, change, whole):
    with store.session() as db:
        plan = _plan(store, db, change, whole)
    held = [item for item in plan["items"] if item["blocked"]]
    return {**{key: plan[key] for key in ("batch", "kind", "whole", "impact", "error", "version")},
            "ready": 0 if plan["error"] else len(plan["ready"]), "held": len(held),
            "items": plan["ready"][:SHOWN], "blocked": held[:SHOWN]}


def apply(store, body, address):
    """미리 본 그대로 되돌린다. 승인과 같이 새 판을 내고, 함께 바뀌는 용어·도메인까지 이력에 남긴다."""
    if not body.reviewer.strip():
        raise HTTPException(422, "관리자 이름을 입력해 주세요.")
    with store.session(write=True) as db:
        plan = _plan(store, db, body.change, body.whole)
        if plan["error"]:
            raise HTTPException(409, plan["error"])
        if not plan["ready"]:
            raise HTTPException(409, plan["items"][0]["blocked"])
        if plan["version"] != body.version:
            raise HTTPException(409, "미리 본 뒤 사전이나 영향받는 항목이 바뀌었습니다. 바뀐 내용을 다시 확인하세요.")
        workflow.replace_domains(plan["impact"], body.replacements)
        workflow.validate_lengths(db, plan["effects"].get("terms", []), links.catalog(store, db))
        kind, items, edits = plan["kind"], plan["ready"], plan["edits"]
        records = [{"action": item["action"], "prior": encode(before), "proposed": encode(after)}
                   for item, (before, after) in zip(items, edits, strict=True)]
        base = (store.read(kind, db) or {}).get("fingerprint")
        if kind == "words":
            links.rebind(store, db)
        if kind == "terms":
            workflow.term_changes(store, db, records, plan["final"])
        decided, reviewer, note = workflow.now(), body.reviewer.strip(), body.note.strip()
        label = LABEL.format(plan["batch"])
        version = workflow.publish(db, kind, plan["final"], label, reviewer, address, decided)
        batch = {"id": None, "author": reviewer, "submitted": decided, "address": address}
        batch["id"] = db.execute("INSERT INTO batches(kind,label,author,submitted,address,base) VALUES(?,?,?,?,?,?)",
                                 (kind, label, reviewer, decided, address, base)).lastrowid
        for item, record in zip(items, records, strict=True):
            new = db.execute("""INSERT INTO changes(batch,action,name,prior,proposed,warnings,status,reviewer,decided,note,fingerprint)
                                VALUES(?,?,?,?,?,?,'approved',?,?,?,?)""",
                             (batch["id"], record["action"], (item["after"] or item["before"])["name"], record["prior"], record["proposed"],
                              encode(item["notes"]), reviewer, decided, note, version)).lastrowid
            # 되돌리기를 되돌리면 원래 변경이 다시 살아난다.
            db.execute("DELETE FROM undone WHERE by_change=?", (item["id"],))
            db.execute("INSERT INTO undone VALUES(?,?)", (item["id"], new))
        workflow.cascade(store, db, batch, plan["effects"], note, reviewer, address, decided)
    return {"batch": batch["id"], "count": len(items), "held": len(plan["items"]) - len(items),
            "terms": len(plan["impact"]["terms"]), "domains": len(plan["impact"]["domains"])}
