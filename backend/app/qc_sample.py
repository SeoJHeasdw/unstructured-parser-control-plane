"""완료된 문서의 검수 표본. 한 문서는 한 번만 뽑고 미판정 지점이 있으면 그 자리로 연결한다."""
from collections import Counter, defaultdict
from itertools import groupby
import random

from app.qc import SEVERITY_RANK


def patterns(rows, seed: int) -> dict:
    """문서 순으로 읽어 유형·판정별 지점 수와 중복 없는 문서 표본을 모은다."""
    rng = random.Random(seed)
    groups = {}
    documents = affected = spots = omitted = 0
    counts = Counter()
    for _, entries in groupby(rows, key=lambda row: row["id"]):
        documents += 1
        seen, sampled = set(), set()
        stored = 0
        for row in entries:
            total = row["spots_total"] or 0
            if not row["finding_id"]:
                continue
            stored += 1
            key = row["format"], row["severity"], row["kind"]
            if key not in groups:
                groups[key] = {"format": row["format"], "severity": row["severity"], "kind": row["kind"],
                               "documents": 0, "open_documents": 0, "open": 0, "correct": 0, "wrong": 0, "unclear": 0,
                               "examples": {}}
            group = groups[key]
            if key not in seen:
                group["documents"] += 1
                seen.add(key)
            status = row["verdict"] or "open"
            group[status] += 1
            bucket = key, status
            if bucket in sampled:
                continue
            sampled.add(bucket)
            counts[bucket] += 1
            if status == "open":
                group["open_documents"] += 1
            pool = group["examples"].setdefault(status, [])
            index = len(pool) if len(pool) < 5 else rng.randrange(counts[bucket])
            if index < 5:
                item = {"id": row["id"], "seq": row["seq"], "run_id": row["run_id"], "check": row["finding_id"]}
                if index == len(pool):
                    pool.append(item)
                else:
                    pool[index] = item
        affected += bool(total or stored)
        spots += stored
        omitted += max(0, total - stored)
    ordered = sorted(groups.values(), key=lambda g: (-g["open_documents"], -g["wrong"], -g["open"], g["format"], g["kind"]))
    return {"documents": documents, "affected": affected, "spots": spots, "omitted": omitted, "groups": ordered}


def draw(rows, *, limit: int, mode: str, seed: int) -> dict:
    rng = random.Random(seed)
    sizes = Counter()
    pools = defaultdict(list)
    population = 0
    for row in rows:
        if mode == "priority" and not row["finding_id"] and (row["spots_total"] or row["reviewed"]):
            continue
        population += 1
        kind = row["kind"] or row["machine_state"] or "undetermined"
        group = (row["format"], row["severity"], kind)
        sizes[group] += 1
        pool = pools[group if mode == "priority" else None]
        # 저수지 표본 추출로 각 집단에서 최대 limit개만 보관한다.
        index = len(pool) if len(pool) < limit else rng.randrange(sizes[group] if mode == "priority" else population)
        if index >= limit:
            continue
        item = {"id": row["id"], "name": row["name"], "seq": row["seq"], "format": row["format"],
                "run_id": row["run_id"], "check": row["finding_id"], "kind": kind, "severity": row["severity"]}
        if index == len(pool):
            pool.append(item)
        else:
            pool[index] = item

    for pool in pools.values():
        rng.shuffle(pool)
    if mode == "random":
        items = pools[None]
    else:
        def rounds(groups):
            rng.shuffle(groups)
            groups.sort(key=lambda g: SEVERITY_RANK.get(g[1], 3))
            while groups:
                for group in groups:
                    yield pools[group].pop()
                groups = [group for group in groups if pools[group]]

        risks = rounds([group for group in pools if group[1]])
        controls = rounds([group for group in pools if not group[1]])
        items = []
        for index in range(min(limit, population)):
            first, fallback = (controls, risks) if index % 5 == 4 else (risks, controls)
            items.append(next(first, None) or next(fallback))
    for item in items:
        item["group_size"] = sizes[item["format"], item["severity"], item["kind"]]
    high = sum(n for (_, severity, _), n in sizes.items() if severity == "high")
    return {"mode": mode, "seed": seed, "population": population, "high": high, "items": items}
