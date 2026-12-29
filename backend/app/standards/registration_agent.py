"""등록 작업 안에서 검색할 용어와 대상 행을 정하고, 후속 질문에는 확인한 근거를 붙인다."""
import re

from fastapi import HTTPException

from app.standards import registration_stream
from app.standards import registration_metrics as metrics
from app.standards import assist, register, registration_prompts as prompts

PLAN = """원천 용어 등록 작업을 돕는다. 각 행의 line은 원천 행 번호다. 담당자의 마지막 요청에 맞는 행과
업무 자료·사전에서 검색할 한글 단어 또는 식별자를 고른다. 숫자로 행을 지목하면 line을 사용한다.
질문은 answer, 중복 조회는 duplicates, 일부만 보기 요청은 filter, 명시적인 추천·수정 요청은 suggest다.
전 행 대상일 때만 all을 true로 한다. 특정 대상이 없으면 lines를 비운다. 검색어는 행별 최대 5개다.
출력 한도 때문에 search에는 추가 검색이 필요한 최대 12행만 넣고, 나머지 행은 원천 식별자로 검색한다.
instruction에는 이전 지시를 고려한 이번 추천 기준만 쓴다. 처리 완료를 주장하지 않는다.
{"action":"answer","all":false,"lines":[1],"search":[{"line":1,"queries":["설비","관리번호"]}],"instruction":""}"""

OPENING = """
JSON의 첫 필드로 say를 넣는다. 지금부터 무엇을 확인할지 담당자에게 알리는 60자 이내 한 문장이며 '~겠습니다'로 끝낸다.
요청에 나온 행·컬럼·기준을 짚어 쓰고, 결과나 사실은 쓰지 않는다. 예: "say":"3행과 5행의 뜻이 같은지 업무 자료에서 찾아보겠습니다."
"""

ANSWER = """담당자의 질문에 답한다. 추천 근거와 차이를 간결하게 설명한다. 입력에 없는 사실은 추측하지 않는다.
반드시 답을 뒷받침하는 근거의 id와 그 안의 연속된 원문을 인용한다. 근거가 없으면 {}로 답한다. 답이 있으면 answer를 첫 필드로 쓴다.
{"answer":"설명","id":1,"quote":"원문"}"""


OVERLAP = re.compile(r"(?:승인(?:된|한)?용어|(?:표준|기존)용어|(?:승인된|표준)?(?:용어)?사전(?:의용어)?)(?:와|과|이랑|랑|하고)"
                     r"(?:겹치는|겹친|중복되는|중복된|중복인)(?:행|컬럼)(?:만|들만)?(?:보여|찾아|골라|표시해)(?:줘|주세요|줄래)?[.!?]?")


def candidates(row):
    proposal = row.get("proposal") or {}
    return [*proposal.get("standard", []), *proposal.get("dictionary", []), *proposal.get("nonstandard", [])]


def overlapping(rows):
    """저장한 용어나 새로 제안한 이름이 승인 용어와 용어명·영문명·약어가 같은 행. 추천된 승인 용어는 자신과 같을 뿐이라 세지 않는다."""
    return [r["line"] for r in rows if r.get("compare") or any(
        c.get("compare") for c in candidates(r) if c.get("origin") != "standard" and c.get("basis") != "용어 사전")]


def overlap_plan(lines):
    return {"action": "filter", "lines": lines, "queries": {}, "instruction": "",
            "message": f"승인된 용어와 용어명·영문명·약어 중 하나가 같은 {len(lines)}개 행을 찾았습니다." if lines else "승인된 용어와 용어명·영문명·약어 중 하나가 같은 행이 없습니다."}


def answer(store, documents, rows, queries, question, chat, instruction):
    if len(rows) > 10:
        raise HTTPException(422, "질문할 원천을 10행 이내로 좁혀 주세요.")
    registration_stream.stage("search")
    facts, cited = [], []
    with store.session() as db:
        for row in rows:
            line = row["line"]
            values = [row, *candidates(row)]
            for item in values:
                values_text = " · ".join(str(item.get(k) or item.get("draft_fields", {}).get(k) or "")
                                         for k in ("name", "definition", "english", "abbr", "domain", "reason", "comparison"))
                if item.get("compare"):
                    values_text += " · 사전 대조 " + ", ".join(d["name"] + " " + d["relation"] for d in item["compare"])
                facts.append({"title": f'{line}행 {row["column"]}', "body": f'{row["column"]} · {values_text}',
                              "location": "저장값" if item is row else "사전 후보" if item.get("origin") == "dictionary" else "AI 후보", "source": 0})
            for hit in register._context(db, documents, row, 3, queries.get(line, [])):
                facts.append({**hit, "passage": hit["id"]})
                cited.append(register.glance(hit, row, queries.get(line, [])))
    registration_stream.found("evidence", len(cited), cited)
    hits = [{**fact, "id": n} for n, fact in enumerate(facts, 1)]
    evidence = [{"id": f["id"], "출처": f["title"] + " " + f["location"], "text": f["body"]} for f in hits]
    sent = set()
    result = metrics.ask("question", chat, ANSWER, {"기본 지시": instruction, "담당자 요청": question, "근거": evidence}, sent=sent)
    proof = metrics.citation(result, [h for h in hits if h["id"] in sent])
    text = assist.string(result.get("answer"), 1600)
    if not text or "<think>" in text or "</think>" in text:
        raise HTTPException(422, assist.UNSUPPORTED)
    source = hits[proof["id"] - 1]
    target = {"source": source["source"], "passage": source["passage"], "quote": proof["quote"]} if source["source"] else None
    return {"message": text, "citation": f'{proof["title"]} · {proof["location"]} “{proof["quote"]}”', "target": target}


def plan(store, rid, body, chat):
    registration_stream.stage("load")
    work = register.view(store, rid)
    if body.context and body.context != work["context"]:
        raise HTTPException(409, "선택한 자료·지시·사전이 바뀌었습니다. 작업표를 새로고침하세요.")
    scope = set(body.lines)
    rows = [r for r in work["rows"] if r["line"] in scope]
    if not rows or len(rows) != len(scope):
        raise HTTPException(422, "등록 작업에 포함된 행을 선택하세요.")
    if body.compact and (body.initial or re.fullmatch(
            r"(?:전체)?(?:용어(?:를)?)?(?:다시|재)?추천(?:해(?:줘|주세요)|부탁(?:해요|합니다)?)?[.!]?",
            "".join(body.message.split()))):
        return {"action": "suggest", "lines": [r["line"] for r in rows], "queries": {},
                "instruction": "", "message": f"{len(rows)}개 행을 찾았습니다."}
    overlap = overlapping(rows)
    if body.compact and OVERLAP.fullmatch("".join(body.message.split())):
        return overlap_plan(overlap)
    for row in rows:
        if (row.get("proposal") or {}).get("context", work["context"]) != work["context"]:
            row["proposal"] = None
    summary = [{"line": r["line"], "원천": [r.get(k, "") for k in ("system", "table", "column", "korean", "name")],
                "후보": [i["name"] for i in candidates(r)]} for r in rows]
    task = PLAN + (OPENING if registration_stream.live() else "")
    if body.initial:
        task += "\n이번 요청은 입력한 모든 행에 대한 추천이다. all은 true, lines는 빈 배열로 반환한다."
    payload = {"기본 지시": work["prompt"], "최근 대화": body.history, "담당자 요청": body.message,
               "선택 자료": [work["names"].get(str(i)) for i in work["documents"]], "원천": summary}
    result = metrics.ask("plan", chat, task, payload, whole=body.compact)
    registration_stream.say(result.get("say"))
    action = "suggest" if body.initial else result.get("action")
    if action not in ("suggest", "answer", "duplicates", "filter"):
        raise HTTPException(422, "요청을 구분하지 못했습니다. 원천 행 번호와 함께 다시 말씀해 주세요.")
    if action == "duplicates":
        return overlap_plan(overlap)
    if not body.initial and result.get("all") is not True:
        wanted = result.get("lines")
        if not isinstance(wanted, list) or not wanted or any(type(n) is not int or n not in scope for n in wanted):
            raise HTTPException(422, "대상 행을 찾지 못했습니다. 표시된 행 번호를 확인하세요.")
        rows = [r for r in rows if r["line"] in wanted]
    queries = {}
    for item in assist.objects(result, "search", register.LIMIT):
        n, words = item.get("line"), item.get("queries")
        if type(n) is int and n in scope and isinstance(words, list):
            queries[n] = [q for w in words[:5] if (q := assist.string(w, 60))]
    instruction = assist.string(result.get("instruction"), 800)
    response = {"action": action, "lines": [r["line"] for r in rows], "queries": queries,
                "instruction": instruction, "message": f"{len(rows)}개 행을 찾았습니다."}
    if action == "answer":
        response.update(answer(store, work["documents"], rows, queries, body.message, chat, work["prompt"]))
    return response


def plan_row(row):
    return {"line": row["line"], "원천": [row[k] for k in ("system", "schema", "table", "column", "korean", "name")]}


def group_plan(context, chat):
    summary = [plan_row(r) for r in context.rows.values()]
    data = {"기본 지시": context.prompt, "원천": summary, "선택 자료": context.list_folders()}
    plan = metrics.ask("plan", chat, prompts.GROUP_PLAN, data)
    queries = {}
    for item in assist.objects(plan, "search", 12):
        line, words = item.get("line"), item.get("queries")
        if type(line) is int and line in context.rows and line not in queries and isinstance(words, list):
            queries[line] = list(dict.fromkeys(q for w in words[:5] if (q := assist.string(w, 60))))
    return queries
