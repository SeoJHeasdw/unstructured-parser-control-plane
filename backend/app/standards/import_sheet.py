"""사전 입력 행의 제외 규칙과 검토 메모 후보."""
from dataclasses import replace
import re

from fastapi import HTTPException

from app.standards import assist
from app.standards.dictionary import name_key
from app.standards.table import header_key

MEMO = re.compile(r"^[([](?=[^)\]\n]{0,90}(?:검토\s*요청|정의\s*수정|수정\s*요청|변경\s*요청|검토\s*완료))[^)\]\n]{2,100}[)\]]")


def suggestion(line, text, prefix):
    if not prefix or not text.startswith(prefix) or not text[len(prefix):].strip():
        return None
    return {"line": line, "before": text, "prefix": prefix, "after": text[len(prefix):].strip()}


def prepare(kind, pasted, prefixes=None):
    rows, excluded, protected, cleanups = [], 0, set(), []
    abbr = pasted.columns.get("abbr")
    if (kind == "terms" and pasted.columns.get("table") is not None and pasted.columns.get("column") is None
            and abbr is not None and header_key(pasted.headers[abbr]) == "컬럼명"):
        pasted = replace(pasted, columns={**pasted.columns, "abbr": None, "column": abbr})
    deletion = kind == "words" and pasted.has_header and header_key(pasted.headers[0]) == "삭제여부"
    pending = dict(prefixes or {})
    for line, row in pasted.rows:
        if deletion and row and row[0].strip().upper() == "Y":
            excluded += 1
            protected.add(name_key(pasted.cell(row, "name")))
            continue
        text = pasted.cell(row, "description")
        if line in pending:
            prefix = pending.pop(line)
            edit = suggestion(line, text, prefix)
            if not edit:
                raise HTTPException(422, f"{line}줄의 원문과 제거할 앞부분이 다릅니다.")
            row = row.copy()
            row[pasted.columns["description"]] = edit["after"]
        elif text and (match := MEMO.match(text)):
            if edit := suggestion(line, text, match.group()):
                cleanups.append(edit)
        rows.append((line, row))
    if pending:
        raise HTTPException(422, "정리할 행을 다시 확인하세요.")
    return replace(pasted, rows=rows), protected, {"excluded": excluded, "cleanups": cleanups}


def inspect(pasted, chat, offset):
    cells = [(line, pasted.cell(row, "description")) for line, row in pasted.rows if line > offset and pasted.cell(row, "description")]
    window = cells[:10]
    if not window:
        return {"cleanups": [], "next": None}
    obj = assist.ask(chat, """각 행의 text를 앞부분의 편집 메모와 뒷부분의 업무 정의로 구분한다. 검토·수정 요청 문구와 그 지시 내용은 편집 메모다.
업무 정의, 약어 풀이, 예시, 단위, 유효 날짜는 보존한다. 문장을 고치지 않는다.
편집 이력으로 명확한 앞부분만 첫 글자부터 3~160자를 연속 인용한다. 행번호는 입력 id다. 없으면 memos는 빈 배열이다.
"(수정 요청) 접수한 날짜"에서 메모는 "(수정 요청)"이다.
"작성자 검토 요청: 주문 식별자"에서 메모는 "작성자 검토 요청:"이다.
"수정 요청: 단어 통일 필요. 최초 등록한 날짜"에서 메모는 "수정 요청: 단어 통일 필요."이다.
정의 본문까지 포함한 인용은 무효다. 다음 형식으로 답한다.
{"memos":[{"id":행번호,"quote":"검토 메모 원문"}]}""",
                     {"정의": [{"id": line, "text": text[:500]} for line, text in window]}, policy=assist.INSTRUCTIONS)
    edits = {}
    for memo in assist.objects(obj, "memos", 10):
        prefix = assist.string(memo.get("quote"), 160)
        for line, text in window:
            if str(memo.get("id")) == str(line) and len(prefix) >= 3 and (edit := suggestion(line, text, prefix)):
                edits[line] = edit
    return {"cleanups": list(edits.values()), "next": window[-1][0] if len(cells) > len(window) else None}
