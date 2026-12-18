"""완료된 문서의 검수 표본. 한 문서는 한 번만 뽑고 미판정 지점이 있으면 그 자리로 연결한다."""
from collections import Counter, defaultdict
import random

from app.qc import SEVERITY_RANK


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
