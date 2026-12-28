"""승인된 구성 단어, 도메인과 용어 사이의 연결."""
from collections import defaultdict
import json
import re

from fastapi import HTTPException

from app.standards.dictionary import domain_label, from_dict, identity, is_deleted, name_key
from app.standards.naming import Lexicon, abbreviate_one
from app.standards.store import fingerprint


def index(kind, data):
    entries = (data or {}).get("entries", [])
    result = {identity(kind, row): row for row in entries}
    if len(entries) != len(result):
        raise HTTPException(409, "항목을 구별할 수 없습니다. 용어 ID와 원천 또는 분류어와 규격이 겹치는지 확인하세요.")
    return result


class Catalog:
    def __init__(self, words, domains):
        self.words = {key: row for key, row in words.items() if not is_deleted(row)}
        self.domains = {key: row for key, row in domains.items() if not is_deleted(row)}
        self.lexicon = Lexicon([from_dict("words", word) for word in self.words.values()])

    def parts(self, term):
        if term.get("words"):
            return [s.strip() for s in re.split(r"[+＋]", term["words"]) if s.strip()]
        if not self.words or len(term["name"]) > 300:
            return []
        result = abbreviate_one(term["name"], self.lexicon)
        if set(result["codes"]) & {"unknown_word", "ambiguous", "synonym", "forbidden"}:
            return []
        return [piece["name"] or piece["text"] for piece in result["pieces"]]

    def resolve(self, term, parts):
        raw = name_key(term.get("domain", ""))
        return self.domains.get(raw) or (self.domains.get(name_key(parts[-1]) + raw) if parts and raw else None)

    def describe(self, term, *, spelling=False):
        parts = self.parts(term)
        words = [self.words.get(name_key(p)) for p in parts]
        domain = self.resolve(term, parts)
        checks = []
        if not parts or any(not word and not p.isdigit() for p, word in zip(parts, words)):
            checks.append("구성 단어 확인 필요")
        if parts and name_key("".join(parts)) != name_key(term["name"]):
            checks.append("단어 조합과 용어명이 다릅니다")
        if spelling:
            for key, label in (("abbr", "약어와"), ("english", "영문명과")):
                expected = computed(self.words, parts, key)
                if expected and term.get(key) and expected != term[key]:
                    checks.append(f"단어 사전 {label} 다름 · {expected}")
        if not term.get("sources"):
            checks.append("원천 미연결")
        if any(not s["system"] for s in term.get("sources", [])):
            checks.append("원천 시스템 확인 필요")
        if not domain:
            checks.append("도메인 미등록" if term.get("domain") else "도메인 미지정")
        elif parts and name_key(domain["name"]) != name_key(parts[-1]):
            checks.append("마지막 단어와 분류어가 다릅니다")
        elif words and (words[-1] or {}).get("classifier") != "Y":
            checks.append("마지막 단어의 분류어 여부 확인 필요")
        return {"parts": [w or {"name": p} for p, w in zip(parts, words)], "standard": domain, "checks": checks}


def catalog(store, db):
    """승인된 단어·도메인 색인. 읽기만 한다: 같은 판이면 요청끼리 함께 쓴다."""
    data = store.read("words", db), store.read("domains", db)
    cached = store.catalog
    if cached and all(old is new for old, new in zip(cached[0], data)):
        return cached[1]
    value = Catalog(index("words", data[0]), index("domains", data[1]))
    store.catalog = (data, value)
    return value


def computed(words, parts, field):
    result = []
    for part in parts:
        if part.isdigit() and result:
            result[-1] += part
            continue
        value = words.get(name_key(part), {}).get(field)
        if not value:
            return ""
        result.append(value)
    return ("_" if field == "abbr" else " ").join(result)


def update_term(term, parts, changed, words, final):
    new = dict(term)
    updated = [(changed.get(name_key(part)) or {}).get("name", part) for part in parts]
    if updated != parts:
        if name_key("".join(parts)) != name_key(term["name"]):
            raise HTTPException(409, f"‘{term['name']}’의 단어 조합과 이름을 먼저 맞춰 주세요.")
        joiner = " " if " " in term["name"] else ""
        new["name"] = joiner.join(updated)
        new["words"] = "+".join(updated)
    for field in ("abbr", "english"):
        if any(name_key(p) in changed and changed[name_key(p)].get(field) != words.get(name_key(p), {}).get(field)
               and (name_key(p) in words or not term.get(field)) for p in parts):
            value = computed(final, updated, field)
            if value or all(name_key(p) in final or p.isdigit() for p in updated):
                new[field] = value
    return new


def plan(store, db, kind, edits, final):
    effects = defaultdict(list)
    choices, groups = {}, {}
    if kind == "terms":
        return effects, choices, groups
    book = catalog(store, db)
    changed_domains = {}
    changed_words = {}
    new_book = None
    if kind == "words":
        changed_words = {name_key((before or after)["name"]): after for before, after in edits}
        if any(not before for before, _ in edits):
            new_book = Catalog(final, book.domains)
        for key, domain in book.domains.items():
            word = name_key(domain["name"])
            if word not in changed_words:
                continue
            target = changed_words[word]
            if not target or target.get("classifier") == "N" or (book.words.get(word, {}).get("classifier") == "Y" and not target.get("classifier")):
                raise HTTPException(409, f"‘{domain_label(domain)}’이 사용하는 분류어입니다. 도메인을 먼저 정리하세요.")
            if target["name"] != domain["name"]:
                value = domain["domain"]
                if value.startswith(domain["name"]):
                    value = target["name"] + value[len(domain["name"]):]
                updated = dict(domain, name=target["name"], domain=value)
                effects["domains"].append((domain, updated))
                changed_domains[key] = updated
    else:
        for before, after in edits:
            if after and book.words.get(name_key(after["name"]), {}).get("classifier") == "N":
                raise HTTPException(409, f"‘{after['name']}’의 분류어 여부를 먼저 Y로 변경하세요.")
            if before:
                changed_domains[identity("domains", before)] = after
    if not changed_words and not changed_domains:
        return effects, choices, groups
    for term in (store.read("terms", db) or {}).get("entries", []):
        parts = book.parts(term)
        if not parts and new_book:
            parts = new_book.parts(term)
        used = set(map(name_key, parts)) & changed_words.keys()
        domain = book.resolve(term, parts)
        domain_key = identity("domains", domain) if domain else None
        if not used and domain_key not in changed_domains:
            continue
        if any(not changed_words[key] for key in used):
            raise HTTPException(409, f"‘{term['name']}’에 사용 중인 단어입니다. 연결된 용어의 단어 조합을 먼저 바꾸세요.")
        updated = update_term(term, parts, changed_words, book.words, final) if used else dict(term)
        if domain_key in changed_domains:
            target = changed_domains[domain_key]
            if not target:
                group = domain_label(domain)
                if group not in choices:
                    choices[group] = [domain_label(v) for v in final.values()
                                      if name_key(v["name"]) == name_key(domain["name"]) and not is_deleted(v)]
                groups[term["line"]] = group
                updated["domain"] = ""
            else:
                if kind == "domains" and name_key(target["name"]) != name_key(domain["name"]):
                    raise HTTPException(409, "연결된 용어가 있어 분류어를 바꿀 수 없습니다. 분류어 이름은 단어 사전에서 바꾸세요.")
                updated["domain"] = domain_label(target)
        if updated != term:
            effects["terms"].append((term, updated))
    return effects, choices, groups


def impact(effects, choices, groups):
    result = {"choices": choices, "terms": [], "domains": []}
    for kind, changes in effects.items():
        for before, after in changes:
            group = groups.get(before["line"], "") if kind == "terms" else ""
            result[kind].append({"before": before, "after": after, "group": group})
    result["version"] = fingerprint("impact", [result])
    return result


def binding(book, kind, entry):
    """신청이 기대는 단어·도메인의 지문. 단어 ID는 사전이 바뀔 때마다 다시 매기고 유의어는 용어를 바꾸지 않아 뺀다."""
    if kind == "domains":
        word = book.words.get(name_key(entry["name"]), {})
        return fingerprint(kind, [{"classifier": word.get("classifier")}])
    found = book.describe(entry)
    parts = [{key: value for key, value in part.items() if key not in ("id", "similar")} for part in found["parts"]]
    return fingerprint(kind, [{**found, "parts": parts}])


def rebind(store, db):
    """단어 ID까지 지문에 넣던 때의 용어 신청을 지금 지문으로 옮긴다. ID를 다시 매기기 전에 부른다."""
    book = catalog(store, db)
    for row in db.execute("""SELECT c.id,c.proposed,s.signature FROM changes c JOIN bindings s ON s.change_id=c.id
                             JOIN batches b ON b.id=c.batch WHERE b.kind='terms' AND c.status='pending'""").fetchall():
        entry = json.loads(row["proposed"])
        if row["signature"] == fingerprint("terms", [book.describe(entry)]):
            db.execute("UPDATE bindings SET signature=? WHERE change_id=?", (binding(book, "terms", entry), row["id"]))
