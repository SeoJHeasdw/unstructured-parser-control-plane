"""등록 도우미의 시스템 지시와 사용자 JSON을 합친 UTF-8 크기를 제한한다."""
import json
import os

from fastapi import HTTPException


class ContextLimit(HTTPException):
    def __init__(self):
        super().__init__(422, "필수 지시와 원천·인용 구간이 모델 입력 한도를 넘습니다. 대상을 나눠 다시 시도하세요.")


def input_bytes():
    try:
        value = int(os.getenv("DOCOPS_STANDARDS_INPUT_BYTES", "32768"))
    except ValueError:
        return 32768
    return value if value > 0 else 32768


def size(value):
    return len(json.dumps(value, ensure_ascii=False).encode())


def folders(items, limit):
    if size(items) <= limit:
        return items
    compact = []
    for item in items:
        row = {**item, "자료": item["자료"].rsplit("/", 1)[-1]}
        if "폴더 설명" in row:
            row["폴더 설명"] = row["폴더 설명"][:48] + "…"
        compact.append(row)
    if size(compact) <= limit:
        return compact
    return [{"id": i["id"], "상태": i["상태"], "자료": i["자료"][-48:]} for i in compact]


def fit(prompt, data):
    limit = input_bytes() - len(prompt.encode())
    if size(data) <= limit:
        return data
    data = data.copy()
    if "원천" in data:
        files = data["선택 자료"]
        if files and isinstance(files[0], dict):
            data["선택 자료"] = folders(files, max(0, limit // 3))
        else:
            data["선택 자료"] = [str(f).rsplit("/", 1)[-1] for f in files]
        if size(data) > limit and files and isinstance(files[0], dict):
            data["선택 자료"] = [{"id": f["id"], "상태": f["상태"]} for f in files]
        if size(data) > limit and "최근 대화" in data:
            data["최근 대화"] = data["최근 대화"][-500:]
        if size(data) > limit:
            data["원천"] = [{"line": r["line"], "원천": r["원천"][:-2]} for r in data["원천"]]
    if "컬럼" in data:
        data["컬럼"] = {k: v for k, v in data["컬럼"].items() if k != "관련 열"}
        if "사전" in data:
            data["사전"] = {k: v[:4] for k, v in data["사전"].items()}
            data["도메인 후보"] = data["도메인 후보"][:10]
        if "후보" in data:
            fields = ("name", "definition", "abbr", "domain", "target", "unknown", "compare", "draft_fields")
            data["후보"] = {kind: [{k: c[k] for k in fields if k in c} for c in candidates]
                          for kind, candidates in data["후보"].items()}
    if size(data) <= limit:
        return data
    if "근거" not in data:
        raise ContextLimit()
    evidence = [{k: v for k, v in hit.items() if k != "폴더 설명"} for hit in data["근거"]]
    protected = {c["target"]["passage"] for kind in ("standard", "nonstandard") for c in data.get("후보", {}).get(kind, []) if "target" in c}
    if evidence:
        protected.add(evidence[0]["id"])
    data["근거"] = [h for h in evidence if h["id"] in protected]
    if size(data) > limit:
        raise ContextLimit()
    remaining = limit - size(data)
    for hit in evidence:
        cost = size(hit) + 2
        if hit["id"] not in protected and cost <= remaining:
            remaining -= cost
            data["근거"].append(hit)
    return data
