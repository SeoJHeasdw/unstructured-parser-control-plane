"""유의어 추천: 표준 단어끼리 뜻이 가까운 쌍(접수-등록, 상차-적재)을 생성 모델이 고르고 관리자가 승인해 확정한다.

모든 쌍을 모델에 물을 수 없어 단어마다 이름·정의의 두 글자 조각이 겹치는 단어로 후보를 먼저 좁힌다.
"""
from collections import Counter, defaultdict
import json
import re

from fastapi import HTTPException

from app.standards import assist
from app.standards.dictionary import name_key

POOL = 20
BATCH = 5
PICKS = 3
TASK = """각 단어마다 후보 가운데 업무에서 뜻이 가깝거나 같은 일을 가리키는 다른 표준 단어를 0~3개 고른다(예: 접수-등록, 상차-적재).
반대말, 위아래 관계(상위어·하위어), 글자만 비슷한 단어는 고르지 않는다. 후보에 없는 단어는 쓰지 않는다. 확실하지 않으면 고르지 않는다.
{"pairs":[{"id":단어번호,"name":"고른 후보 단어","reason":"뜻이 가까운 이유"}]}"""


def _grams(word):
    text = re.sub(r"[^가-힣]", "", word["name"] + (word.get("description") or ""))
    return Counter(text[i:i + 2] for i in range(len(text) - 1))


def requested(db, status):
    """그 상태의 단어 수정 신청이 더하려던 유의어. 이름 → 유의어 이름들."""
    found = defaultdict(list)
    for row in db.execute("""SELECT c.prior,c.proposed FROM changes c JOIN batches b ON b.id=c.batch
                             WHERE b.kind='words' AND c.action='edit' AND c.status=? ORDER BY c.id""", (status,)):
        before, after = json.loads(row["prior"]), json.loads(row["proposed"])
        prior = set(map(name_key, before.get("similar", [])))
        names = found[name_key(before["name"])]
        names.extend(v for v in after.get("similar", []) if name_key(v) not in prior and v not in names)
    return {key: names for key, names in found.items() if names}


def pool(word, words, grams, skip=()):
    """이름·정의의 두 글자 조각이 많이 겹치는 단어부터 POOL개. 이미 유의어이거나 동의어·금칙어인 말, 신청 중이거나 반려된 짝은 뺀다."""
    mine = grams[word["line"]]
    taken = {name_key(v) for v in (*word.get("similar", []), *word.get("synonyms", []), *word.get("forbidden", []), *skip)}
    scored = []
    for other in words:
        if other["line"] == word["line"] or name_key(other["name"]) in taken:
            continue
        overlap = sum((mine & grams[other["line"]]).values())
        if overlap:
            scored.append((-overlap, other["line"], other))
    return [item for *_, item in sorted(scored)[:POOL]]


def suggest(store, lines, chat):
    """lines의 단어마다 유의어 후보. 한 번에 다섯 단어까지 묻는다."""
    if not 1 <= len(lines) <= BATCH:
        raise HTTPException(422, f"한 번에 단어 {BATCH}개까지 물을 수 있습니다.")
    with store.session() as db:
        words = (store.read("words", db) or {}).get("entries", [])
        waiting, refused = requested(db, "pending"), requested(db, "rejected")
    by_line = {w["line"]: w for w in words}
    if any(line not in by_line for line in lines):
        raise HTTPException(409, "단어 사전이 바뀌었습니다. 목록을 새로 읽어 주세요.")
    grams = {w["line"]: _grams(w) for w in words}
    pools = {}
    for line in lines:
        key = name_key(by_line[line]["name"])
        pools[line] = pool(by_line[line], words, grams, (*waiting.get(key, ()), *refused.get(key, ())))
    asked = [{"id": line, "단어": by_line[line]["name"], "정의": (by_line[line].get("description") or "")[:200],
              "후보": [{"단어": o["name"], "정의": (o.get("description") or "")[:120]} for o in pools[line]]}
             for line in lines if pools[line]]
    pairs, skipped = [], [by_line[line]["name"] for line in lines if not pools[line]]
    if asked:
        obj = assist.ask(chat, TASK, {"단어": asked}, policy=assist.INSTRUCTIONS)
        seen, counts = set(), Counter()
        for item in assist.objects(obj, "pairs", BATCH * PICKS):
            line = item.get("id")
            line = int(line) if isinstance(line, (int, str)) and str(line).isdigit() else None
            name = item.get("name")
            other = next((o for o in pools.get(line, []) if isinstance(name, str) and name_key(o["name"]) == name_key(name)), None)
            if other is None or counts[line] >= PICKS or frozenset((line, other["line"])) in seen:
                continue
            seen.add(frozenset((line, other["line"])))
            counts[line] += 1
            word = by_line[line]
            pairs.append({"line": line, "word": word["name"], "similar": word.get("similar", []),
                          "other_line": other["line"], "other": other["name"], "other_similar": other.get("similar", []),
                          "reason": assist.string(item.get("reason"))})
    return {"pairs": pairs, "skipped": skipped, "fingerprint": (store.read("words") or {}).get("fingerprint")}
