"""저장 청크의 키워드 검색. 외부 호출이 없고 임베딩 연결 없이 돈다.

한국어·한자는 글자 두 개 조각(색인에는 한 글자도), 영문·숫자는 낱말로 찾는다. 문서번호·소수·수치+단위는
'그대로 맞혀야 하는 조각'을 따로 두어 먼저 세고, 그다음 BM25로 줄 세운다. 같은 글의 청크는 순위를 매길 때 접는다.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import math
import re

from app import quantity
from app.embedding import fold_text, mean_metrics, phrase_in, rank_metrics

CANDIDATES = 300
MAX_RESULTS = 50
MAX_QUERY_TERMS = 64
_CJK = "\u1100-\u11ff\u3130-\u318f\uac00-\ud7af\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_RUN = re.compile(rf"[{_CJK}]+|[0-9a-z]+(?:[.\-_/][0-9a-z]+)*")
_AMOUNT = re.compile(r"\d+[a-zμ]*")
_DECIMAL = re.compile(r"\d+(?:[.,]\d+)*")
_SEP = re.compile(r"[.\-_/]")
_WORD = re.compile(rf"[{_CJK}0-9a-z]+(?:[.\-_/][{_CJK}0-9a-z]+)*")


def _fold(text: str) -> str:
    return quantity.plain(text).casefold()


def _canon(value: str) -> str:
    return value.replace(",", "").replace(".", "p").replace("-", "").replace("_", "").replace("/", "")


def terms(text: str, *, query: bool = False) -> list[tuple[str, bool]]:
    """(조각, 그대로 맞혀야 하는지). 수량은 부호·단위 접두어·분모까지 든 이름으로 맞히고, 후보를 찾는 데는 느슨한 이름도 쓴다. 조각은 FTS5 unicode61(tokenchars '_')이 다시 나누지 않는 글자만 쓴다."""
    folded = _fold(text)
    out: list[tuple[str, bool]] = []
    for match in _RUN.finditer(folded):
        run = match.group()
        if not run[0].isascii():
            if len(run) == 1:
                out.append((run, False))
            else:
                out.extend((run[i:i + 2], False) for i in range(len(run) - 1))
                if not query:
                    out.extend((ch, False) for ch in run)
            continue
        parts = [part for part in _SEP.split(run) if part]
        if len(parts) == 1:
            out.append((run, any(ch.isdigit() for ch in run) and not _AMOUNT.fullmatch(run)))
        else:
            out.extend((part, False) for part in parts)
            out.append(("c_" + _canon(run), not _DECIMAL.fullmatch(run)))
    for number, whole, loose in quantity.quantities(text):
        out.append((number, True))
        out.extend(((whole, True),) if whole else ())
        out.extend(((loose, False),) if loose else ())
    return out


def index_text(chunk: dict) -> str:
    """청크를 색인할 글: 제목 경로와 본문의 조각을 띄어 쓴 것."""
    return " ".join(term for term, _ in terms(" ".join(chunk.get("heading_path") or []) + "\n" + chunk.get("text", "")))


def text_key(text: str) -> str:
    """같은 글을 알아보는 열쇠(NFKC·대소문자·연속 공백을 맞춘 글과 수량 이름의 SHA-256 앞 16자)."""
    return hashlib.sha256((re.sub(r"\s+", " ", _fold(text)).strip() + "\0" + quantity.identity(text)).encode("utf-8")).hexdigest()[:16]


def query_terms(query: str) -> list[tuple[str, bool]]:
    seen: dict[str, bool] = {}
    for term, exact in terms(query, query=True):
        seen[term] = seen.get(term, False) or exact
    return list(seen.items())[:MAX_QUERY_TERMS]


def marks(query: str) -> list[str]:
    """화면이 칠할 글자: 질문의 낱말과, 세 글자 넘는 한글 낱말은 끝 한 글자(조사)를 뗀 것."""
    out: list[str] = []
    for word in _WORD.findall(_fold(query)):
        out.append(word)
        if len(word) >= 3 and not word[-1].isascii():
            out.append(word[:-1])
    return list(dict.fromkeys(word for word in out if word))


def _bm25(rows: list[dict], wanted: list[str]) -> list[tuple[dict, float]]:
    """FTS5가 없을 때: 모든 청크를 훑는 BM25(k1 1.2, b 0.75). 낮을수록 좋게(FTS5 bm25와 같은 방향) 돌려준다."""
    docs = [(row, Counter(term for term, _ in terms(" ".join(row["chunk"].get("heading_path") or []) + "\n" + row["chunk"]["text"])))
            for row in rows]
    if not docs:
        return []
    average = sum(sum(counts.values()) for _, counts in docs) / len(docs) or 1.0
    df = {term: sum(1 for _, counts in docs if term in counts) for term in wanted}
    out = []
    for row, counts in docs:
        length = sum(counts.values())
        score = 0.0
        for term in wanted:
            tf = counts.get(term, 0)
            if tf:
                idf = math.log(1 + (len(docs) - df[term] + 0.5) / (df[term] + 0.5))
                score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / average))
        if score > 0:
            out.append((row, -score))
    out.sort(key=lambda item: item[1])
    return candidates(out, CANDIDATES)


def candidates(scored, limit):
    """상위 후보의 중복 위치를 유지하고 서로 다른 본문이 한도에 찰 때까지 더 찾는다."""
    kept, seen = [], set()
    for row, score in scored:
        key = text_key(row["chunk"]["text"])
        if len(kept) < limit or key not in seen:
            kept.append((row, score))
            seen.add(key)
        if len(seen) >= limit:
            break
    return kept


def rank(repo, query: str) -> list[dict]:
    """질문에 맞는 청크 묶음(같은 글은 한 묶음) 순서. 묶음마다 대표 청크와 나머지(members)."""
    wanted = query_terms(query)
    if not wanted:
        return []
    names = [term for term, _ in wanted]
    exact = {term for term, is_exact in wanted if is_exact}
    if repo.fts:
        scored = repo.search_chunks(" OR ".join(f'"{term}"' for term in names), CANDIDATES)
    else:
        scored = _bm25(repo.all_chunks(), names)
    ranked = []
    for row, score in scored:
        present = {term for term, _ in terms(" ".join(row["chunk"].get("heading_path") or []) + "\n" + row["chunk"]["text"])}
        ranked.append((len(exact & present), score, row, sorted(term for term in names if term in present)))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    groups: dict[str, dict] = {}
    for hits, score, row, matched in ranked:
        key = text_key(row["chunk"]["text"])
        if key in groups:
            groups[key]["members"].append(row)
        else:
            groups[key] = {"row": row, "score": round(-score, 4), "exact": hits, "exact_total": len(exact), "matched": matched, "members": []}
    return list(groups.values())


def _place(row: dict) -> dict:
    chunk = row["chunk"]
    return {"doc_id": row["document_id"], "name": row["name"], "seq": row["seq"], "format": row["format"], "index": chunk["index"],
            "line": chunk.get("line"), "regions": chunk.get("regions") or [], "run_id": row["run_id"]}


def present(groups: list[dict], limit: int) -> list[dict]:
    """화면에 줄 결과: 대표 청크와 같은 글의 다른 자리(같은 원본 파일인지 함께)."""
    out = []
    for group in groups[:limit]:
        row = group["row"]
        source = row.get("source_sha256")
        same = [{**_place(member), "is_stale": member["status"] != "completed", "chunk": dict(member["chunk"]),
                 "same_file": bool(source) and member.get("source_sha256") == source} for member in group["members"]]
        out.append({**_place(row), "is_stale": row["status"] != "completed", "chunk": dict(row["chunk"]), "score": group["score"],
                    "exact": group["exact"], "exact_total": group["exact_total"], "matched": group["matched"], "same": same})
    return out


def evaluate(repo, questions: list[dict], known: set[str]) -> dict:
    """평가 질문으로 키워드 검색을 잰다. 임베딩 평가와 같은 잣대: 관련 = 정답 문서의 청크(문서 기준), 거기에 정답 문구까지
    든 청크(구절 기준). 정답 문구가 문서 어디에도 없으면 구절 기준 0점으로 센다. 같은 글로 접힌 묶음은 묶음 안에 정답 문서가
    있으면 맞힌 것으로 본다."""
    rows, skipped = [], {"no_document": 0, "not_indexed": 0}
    for question in questions:
        target = question.get("doc_id") or ""
        if not target or target.startswith("sample:") or target not in known:
            skipped["no_document"] += 1
            continue
        texts_of_target = [fold_text(text) for text in repo.chunk_texts(target)]
        if not texts_of_target:
            skipped["not_indexed"] += 1
            continue
        answer = question.get("answer") or ""
        groups = rank(repo, question["question"])[:10]
        docs = [{member["document_id"] for member in [group["row"], *group["members"]]} for group in groups]
        by_doc = rank_metrics([target in members for members in docs], len(texts_of_target))
        by_span, holders = None, 0
        if answer:
            holders = sum(1 for text in texts_of_target if phrase_in(answer, text))
            folded = [fold_text(group["row"]["chunk"]["text"]) for group in groups]
            by_span = rank_metrics([target in members and phrase_in(answer, text) for members, text in zip(docs, folded)], holders)
        top = groups[0]["row"] if groups else None
        rows.append({"id": question.get("id"), "question": question["question"], "doc_id": target, "answer": answer,
                     "kind": question.get("kind") or "text", "doc": by_doc, "span": by_span,
                     "phrase_found": bool(holders) if answer else None, "top": _place(top) if top else None})
    kinds: dict[str, list[dict]] = {}
    for row in rows:
        kinds.setdefault(row["kind"], []).append(row)
    return {"questions": rows, "skipped": skipped, "span_questions": sum(1 for row in rows if row["span"]),
            "phrase_missing": sum(1 for row in rows if row["phrase_found"] is False),
            "doc": mean_metrics([row["doc"] for row in rows]),
            "span": mean_metrics([row["span"] for row in rows if row["span"]]),
            "by_kind": {kind: {"questions": len(items), "doc": mean_metrics([row["doc"] for row in items]),
                               "span": mean_metrics([row["span"] for row in items if row["span"]])} for kind, items in kinds.items()}}
