"""한 컬렉션의 같은 저장 청크로 키워드·의미·결합 순위를 비교한다."""
from time import perf_counter

from app import chunk_vectors, search
from app.chunking import ChunkingError

DEPTH = 100
RRF_K = 60


class KeywordScope:
    def __init__(self, repo, docs):
        self.repo = repo
        self.fts = repo.fts
        self.ids = [doc["id"] for doc in docs]

    def search_chunks(self, match, limit):
        return self.repo.search_chunks(match, limit, self.ids)

    def all_chunks(self):
        return self.repo.all_chunks(self.ids)


def _group(row, wanted):
    chunk = row["chunk"]
    present = {word for word, _ in search.terms(" ".join(chunk.get("heading_path") or []) + "\n" + chunk["text"])}
    matched = [term for term, _ in wanted if term in present]
    exact = [term for term, strict in wanted if strict]
    return dict(row=row, members=[], matched=matched, exact=sum(t in present for t in exact), exact_total=len(exact), score=0)


def _merge(repo, query, keywords, matches, limit):
    groups = {}
    ranks = {}
    similarity = {}
    seen = set()

    for rank, group in enumerate(keywords[:DEPTH], 1):
        key = search.text_key(group["row"]["chunk"]["text"])
        groups[key] = group
        ranks[key] = {"keyword": rank}
        seen.update((row["document_id"], row["idx"]) for row in [group["row"], *group["members"]])
    wanted = search.query_terms(query)
    for row, hit in zip(repo.search_places(matches), matches):
        key = search.text_key(row["chunk"]["text"])
        identity = row["document_id"], row["idx"]
        if key not in groups:
            groups[key] = _group(row, wanted)
            ranks[key] = {}
        elif identity not in seen:
            groups[key]["members"].append(row)
        seen.add(identity)
        if key not in similarity:
            similarity[key] = hit["score"]
            ranks[key]["semantic"] = len(similarity)
    for key, places in ranks.items():
        groups[key]["score"] = sum(1 / (RRF_K + rank) for rank in places.values())
    ordered = sorted(groups, key=lambda key: (-groups[key]["exact"], -groups[key]["score"]))
    for rank, key in enumerate(ordered, 1):
        ranks[key]["hybrid"] = rank
    keep = [key for key in ordered if min(ranks[key].values()) <= limit]
    results = search.present([groups[key] for key in keep], len(keep))
    for key, item in zip(keep, results):
        item.update(ranks=ranks[key], similarity=similarity.get(key))
    return results


def compare(service, body, environ, cache):
    repo = service.repo
    limit = body.get("limit", 10)
    if type(limit) is not int or not 1 <= limit <= search.MAX_RESULTS:
        raise ChunkingError("결과 수는 1~50으로 입력하세요.")
    start = perf_counter()
    docs, matches = chunk_vectors.retrieve(repo, body, environ, cache, DEPTH)
    semantic = perf_counter()
    query = body["question"].strip()
    keywords = search.rank(KeywordScope(repo, docs), query)
    keyword = perf_counter()
    results = _merge(repo, query, keywords, matches, limit)
    response = service.search_response(query, results)
    chunk_vectors.check_scope(repo, docs, body.get("doc_id"))
    return {**response, "limit": limit, "documents": len(docs), "chunks": sum(d["chunk_count"] for d in docs),
            "timing_ms": {"semantic": round((semantic - start) * 1000), "keyword": round((keyword - semantic) * 1000),
                          "total": round((perf_counter() - start) * 1000)}}
