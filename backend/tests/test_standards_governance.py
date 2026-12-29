"""거버넌스·모델링팀이 합의한 용어 규칙: 단어 ID, 동의어·금칙어·유의어, 원천 마스터 동기화, 비표준 단어가 든 용어."""
from io import BytesIO
import json

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.standards import links
from app.standards.store import fingerprint
from main import create_app

ROOT = "/api/standards"
KEY = {"X-Standards-Key": "synthetic-admin-key"}
WORDS = ("단어 ID\t단어\t약어\t영문\t분류어 여부\t동의어\t금칙어\t단어 정의\n"
         "W0007\t설비\tEQUIP\tEquipment\tN\t장비\t\t제조에 쓰는 기계\n"
         "\t자산\tAST\tAsset\tN\t\t\t소유하고 관리하는 것\n"
         "\t식별자\tIDF\tIdentifier\tY\t\tID, 아이디\t대상을 하나로 가리키는 값\n"
         "\tID\tID\tID\tY\t\t\t로그인할 때 쓰는 계정 이름\n"
         "\t번호\tNO\tNumber\tY\t\t\t차례로 매긴 수")
TERMS = ("용어 ID\t용어\t단어 조합\t영문 약어\t원천 매핑 현황\t용어 설명\n"
         "T1\t설비 번호\t설비+번호\tEQUIP_NO\tMNT.EQUIPMENT.EQNO\t설비마다 매긴 번호\n"
         "T2\t자산 번호\t자산+번호\tAST_NO\tERP.ASSET.AST_NO\t")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", KEY["X-Standards-Key"])
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as session:
        yield session


def entries(client, kind="words", **params):
    return client.get(f"{ROOT}/dictionary/{kind}/entries", params=params).json()["entries"]


def propose(client, kind="words", **body):
    base = (client.get(ROOT + "/dictionary").json()[kind] or {}).get("fingerprint")
    return client.post(f"{ROOT}/dictionary/{kind}/proposals", json={"saved_by": "작성자", "base": base, **body})


def decide(client, receipt, decision="approved"):
    response = client.post(ROOT + "/review", headers=KEY, json={"batch": receipt["batch"], "all_pending": receipt["count"],
                                                                "decision": decision, "reviewer": "관리자", "note": "확인"})
    assert response.status_code == 200, response.text


def sheets(client, kind):
    book = openpyxl.load_workbook(BytesIO(client.get(f"{ROOT}/dictionary/{kind}/xlsx").content))
    return {sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)] for sheet in book}


def test_word_ids_survive_deletion_and_terms_follow_them(client, publish_standard):
    publish_standard(client, "words", WORDS)
    publish_standard(client, "terms", TERMS)
    assert [(w["id"], w["name"]) for w in entries(client)] == [
        ("W0007", "설비"), ("W0008", "자산"), ("W0009", "식별자"), ("W0010", "ID"), ("W0011", "번호")]
    pending = propose(client, mode="cells", edits=[{"line": 6, "values": {"note": "비고"}}]).json()
    receipt = propose(client, mode="delete", original="ID").json()
    decide(client, receipt)
    assert [(w["id"], w["name"]) for w in entries(client)] == [
        ("W0007", "설비"), ("W0008", "자산"), ("W0009", "식별자"), ("W0011", "번호")]
    assert entries(client, deleted="only")[0]["id"] == "W0010"
    decide(client, pending)
    assert entries(client)[-1]["note"] == "비고"
    assert client.get(ROOT + "/dictionary/sync").json()["stale"]
    client.post(ROOT + "/dictionary/sync").raise_for_status()
    number = entries(client)[-1]
    assert number["usage"] == 2 and number["usage_terms"] == ["설비 번호", "자산 번호"]
    words, terms = sheets(client, "words"), sheets(client, "terms")
    assert ["W0011", "번호", "자산 번호"] in words["용어 연결"]
    column = terms["표준 용어 사전"][0].index("구성 단어 ID")
    assert [row[column] for row in terms["표준 용어 사전"][1:]] == ["W0007, W0011", "W0008, W0011"]
    same = client.post(f"{ROOT}/dictionary/words/proposals", json={
        "saved_by": "작성자", "base": client.get(ROOT + "/dictionary").json()["words"]["fingerprint"],
        "text": "\n".join("\t".join("" if v is None else str(v) for v in row) for row in words["표준 단어 사전"])})
    assert same.status_code == 422 and "달라진 항목이 없습니다" in same.json()["detail"]


def test_sync_numbers_a_dictionary_saved_before_ids_were_assigned(client, publish_standard):
    publish_standard(client, "words", WORDS)
    store = client.app.state.standards
    with store.session(write=True) as db:
        data = json.loads(db.execute("SELECT payload FROM published WHERE kind='words'").fetchone()[0])
        for entry in data["entries"]:
            entry["id"] = ""
        db.execute("UPDATE published SET revision='old',payload=? WHERE kind='words'", (json.dumps(data),))
    before = client.get(ROOT + "/dictionary").json()["words"]
    client.post(ROOT + "/dictionary/sync").raise_for_status()
    assert [w["id"] for w in entries(client)] == [f"W000{n}" for n in range(1, 6)]
    after = client.get(ROOT + "/dictionary").json()["words"]
    assert (after["fingerprint"], after["saved_by"]) == (before["fingerprint"], before["saved_by"])


@pytest.mark.parametrize("older", [False, True])
def test_pending_terms_survive_renumbering(client, publish_standard, older):
    """단어 ID가 다시 매겨져도 승인 대기 용어는 그대로 승인할 수 있다. ID를 지문에 넣던 때의 신청도 옮긴다."""
    publish_standard(client, "words", WORDS)
    term = propose(client, "terms", text="용어\t단어 조합\n설비 번호\t설비+번호").json()
    store = client.app.state.standards
    if older:
        with store.session(write=True) as db:
            row = db.execute("SELECT proposed FROM changes WHERE batch=?", (term["batch"],)).fetchone()
            book = links.catalog(store, db)
            db.execute("UPDATE bindings SET signature=?", (fingerprint("terms", [book.describe(json.loads(row[0]))]),))
    decide(client, propose(client, mode="delete", original="자산").json())
    assert entries(client)[-1]["id"] == "W0011"
    decide(client, term)
    assert entries(client, "terms")[0]["abbr"] == "EQUIP_NO"
    changed = propose(client, "terms", text="용어\t단어 조합\n설비 식별자\t설비+식별자").json()
    decide(client, propose(client, mode="cells", edits=[{"line": 2, "values": {"abbr": "EQP"}}]).json())
    response = client.post(ROOT + "/review", headers=KEY, json={"batch": changed["batch"], "all_pending": 1, "decision": "approved", "reviewer": "관리자"})
    assert response.status_code == 409


def test_a_synonym_becomes_a_standard_word_only_with_its_own_meaning(client, publish_standard):
    publish_standard(client, "words", WORDS)
    head = "단어\t약어\t영문\t단어 정의\n"
    check = lambda text: client.post(ROOT + "/dictionary/words/check", json={"text": text}).json()["conflict"]
    for meaning in ("", "제조에 쓰는 기계"):
        text = head + f"장비\tDEV\tDevice\t{meaning}"
        assert "의 동의어" in check(text) and "뜻이 다른" in check(text)
        assert propose(client, mode="add", text=text).status_code == 409
    text = head + "장비\tDEV\tDevice\t사람이 들고 다니는 측정 도구"
    assert check(text) == ""
    notice = client.post(ROOT + "/dictionary/words/check", json={"text": text}).json()["notice"]
    assert "‘설비’의 동의어" in notice and "표준 단어로 등록" in notice
    receipt = propose(client, mode="add", text=text).json()
    assert receipt["counts"] == {"add": 1, "edit": 1}
    items = client.get(ROOT + "/changes", params={"kind": "words"}).json()["items"]
    alone = {"batch": receipt["batch"], "ids": [items[0]["id"]], "decision": "approved", "reviewer": "관리자"}
    assert client.post(ROOT + "/review", headers=KEY, json=alone).status_code == 409
    decide(client, receipt)
    words = {w["name"]: w for w in entries(client)}
    assert words["설비"]["synonyms"] == [] and words["장비"]["abbr"] == "DEV"


def test_forbidden_words_can_be_standard_words_and_are_flagged_in_terms(client, publish_standard):
    summary = publish_standard(client, "words", WORDS)
    assert "alias_is_word" not in summary["issue_counts"]
    receipt = propose(client, "terms", text="용어\n설비 ID\n설비 식별자").json()
    items = client.get(ROOT + "/changes", params={"kind": "terms", "batch": receipt["batch"]}).json()["items"]
    warnings = {item["name"]: " ".join(item["warnings"]) for item in items}
    assert "‘식별자’의 뜻이면 ‘ID’ 대신 ‘식별자’" in warnings["설비 ID"] and "금칙어" not in warnings["설비 식별자"]
    rows = client.post(ROOT + "/abbreviate", json={"text": "한글명\n설비 ID\n설비 아이디"}).json()["rows"]
    assert rows[0]["abbr"] == "EQUIP_ID" and "forbidden" not in rows[0]["codes"]
    assert rows[1]["abbr"] == "EQUIP_IDF" and "forbidden" in rows[1]["codes"]
    own = propose(client, mode="cells", edits=[{"line": 2, "values": {"forbidden": "설비"}}])
    assert own.status_code == 409 and "자기 이름" in own.json()["detail"]


def register(client, text, documents=()):
    design = client.get(ROOT + "/designs/master").json()["design"]
    client.post(f"{ROOT}/designs/{design}/rows", params={"apply": True},
                json={"text": "시스템\t테이블\t컬럼\t기존 한글명\n" + text}).raise_for_status()
    lines = [r["line"] for r in client.get(f"{ROOT}/designs/{design}").json()["rows"]]
    rid = client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": lines}).json()["id"]
    url = f"{ROOT}/registrations/{rid}"
    client.put(url, json={"documents": list(documents)}).raise_for_status()
    return design, url


def test_word_relations_reach_the_model(client, publish_standard):
    publish_standard(client, "words", WORDS)
    _, url = register(client, "MNT\tUSER\tUSER_ID\t")
    seen = []

    def chat(prompt, data, **options):
        seen.append((prompt, json.loads(data)))
        if "구성 단어" in seen[-1][1]:
            return '{"definition":"설비를 하나로 가리키는 값"}'
        return '{"standard":[],"nonstandard":[{"name":"설비 ID","definition":"설명"}],"note":""}'

    client.app.state.standards_chat = lambda: chat
    proposal = client.post(url + "/rows/1/suggest", json={"version": 1, "compact": True}).json()
    prompt, payload = seen[0]
    assert payload["단어 관계"] == [{"단어": "식별자", "뜻": "대상을 하나로 가리키는 값", "금칙어": ["ID", "아이디"]}]
    assert "금칙어는 그 단어의 뜻으로 쓰지 않는다" in prompt
    assert "식별자" in proposal["nonstandard"][0]["cautions"][0]
    client.patch(url + "/rows/1", json={"field": "name", "value": "설비 식별자", "version": 1}).raise_for_status()
    client.post(url + "/rows/1/finalize", json={"version": 2}).raise_for_status()
    assert seen[1][1]["단어 관계"][0]["금칙어"] == ["ID", "아이디"]


def test_rows_with_the_same_final_term_share_one_description(client, publish_standard):
    publish_standard(client, "words", WORDS)
    design, url = register(client, "MNT\tEQUIPMENT\tASSET_NO\t\nERP\tASSET\tASSET_ID\t")
    asked = []

    def chat(prompt, data, **options):
        asked.append(json.loads(data)["컬럼"]["컬럼"])
        return json.dumps({"definition": f"{len(asked)}번째 설명"})

    client.app.state.standards_chat = lambda: chat
    rows = []
    for line in (1, 2):
        client.patch(f"{url}/rows/{line}", json={"field": "name", "value": "자산 번호", "version": 1}).raise_for_status()
        rows.append(client.post(f"{url}/rows/{line}/finalize", json={"version": 2}).json())
    assert asked == ["ASSET_NO"] and [r["definition"] for r in rows] == ["1번째 설명"] * 2
    sent = client.post(url + "/submit", json={"author": "모델링", "lines": [1, 2], "versions": {r["line"]: r["version"] for r in rows}})
    assert sent.status_code == 409 and "용어명" in sent.json()["detail"]


def test_suggested_similar_words_wait_in_the_column_until_the_admin_decides(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\t정의\n접수\tRCPT\t신청 서류를 받아 처리 대기에 올림\n"
                                      "등록\tREG\t신청 서류를 받아 대장에 올림\n신고\tRPT\t신청 서류를 받아 관청에 올림")
    pools = []

    def chat(prompt, data):
        payload = json.loads(data)["단어"]
        pools.append({item["단어"]: [c["단어"] for c in item["후보"]] for item in payload})
        return json.dumps({"pairs": [{"id": payload[0]["id"], "name": "등록", "reason": "서류를 받아 올림"}]})

    client.app.state.standards_chat = lambda: chat
    pair, = client.post(ROOT + "/ai/similar", json={"lines": [2]}).json()["pairs"]
    edits = [{"line": pair["line"], "values": {"similar": pair["other"]}}, {"line": pair["other_line"], "values": {"similar": pair["word"]}}]
    reasons = {str(line): "AI 유의어 추천 · 접수 ↔ 등록 · 서류를 받아 올림" for line in (2, 3)}
    receipt = propose(client, mode="cells", edits=edits, reasons=reasons).json()
    items = client.get(ROOT + "/changes", params={"kind": "words"}).json()["items"]
    assert all("서류를 받아 올림" in item["warnings"][-1] for item in items)
    waiting = {w["name"]: (w["similar"], w["similar_pending"]) for w in entries(client)}
    assert waiting["접수"] == ([], ["등록"]) and waiting["등록"] == ([], ["접수"]) and waiting["신고"] == ([], [])
    client.post(ROOT + "/ai/similar", json={"lines": [2]})
    assert pools[-1]["접수"] == ["신고"]
    decide(client, receipt, "rejected")
    assert entries(client)[0]["similar_pending"] == []
    client.post(ROOT + "/ai/similar", json={"lines": [2]})
    assert pools[-1]["접수"] == ["신고"]
    decide(client, propose(client, mode="cells", edits=edits).json())
    assert entries(client)[0]["similar"] == ["등록"]


def test_terms_with_unregistered_words_wait_for_the_word(client, publish_standard):
    publish_standard(client, "words", WORDS)
    publish_standard(client, "terms", "용어\t영문 약어\n현장 점검\tFLD_CHK")
    design, url = register(client, "MNT\tEQ\tUNIQ_NO\t\nMNT\tEQ\tFLD_CHK\t")
    row = client.post(url + "/rows/1/choose", json={"line": 1, "version": 1, "name": "설비 고유 번호", "abbr": "EQUIP_UNQ_NO",
                                                    "origin": "nonstandard"}).json()
    assert [(p["text"], p["kind"]) for p in row["pieces"]] == [("설비", "word"), ("고유", "unknown"), ("번호", "word")]
    blocked = client.post(url + "/submit", json={"author": "모델링", "lines": [1]})
    assert blocked.status_code == 409 and "고유" in blocked.json()["detail"]
    old = client.post(url + "/rows/2/choose", json={"line": 2, "version": 1, "name": "현장 점검", "abbr": "FLD_CHK", "origin": "standard"}).json()
    assert old["pieces"] == [] and client.post(url + "/submit", json={"author": "모델링", "lines": [2]}).status_code == 200
    word = propose(client, mode="add", text="단어\t약어\t영문\t단어 정의\n고유\tUNQ\tUnique\t하나뿐임").json()
    assert client.get(url).json()["pending_words"] == ["고유"]
    decide(client, word)
    view = client.get(url).json()
    assert view["pending_words"] == [] and view["rows"][0]["pieces"][1]["kind"] == "word"
    assert client.post(url + "/submit", json={"author": "모델링", "lines": [1]}).json()["count"] == 1


def test_sync_refreshes_the_source_master(client, publish_standard):
    publish_standard(client, "words", WORDS)
    publish_standard(client, "terms", TERMS)
    design = client.get(ROOT + "/designs/master").json()["design"]
    url = f"{ROOT}/designs/{design}"
    rows = ["MNT\tEQUIPMENT\tEQNO\t", "MNT\tCHECK\tCHK_NO\t점검 번호", "ERP\tASSET\tAST_NO\t", "MNT\tEQ\tFLD_NO\t현장 번호", "MNT\tEQ\tX\t"]
    client.post(url + "/rows", params={"apply": True}, json={"text": "시스템\t테이블\t컬럼\t기존 한글명\n" + "\n".join(rows)}).raise_for_status()
    state = lambda: {r["column"]: (r["state"], r["name"], r["abbr"]) for r in client.get(url).json()["rows"]}
    assert state()["EQNO"][0] == "linked" and state()["CHK_NO"] == ("missing", "점검 번호", "")
    client.patch(url, json={"edits": [{"line": 5, "version": 1, "values": {"name": "담당자 이름"}},
                                      {"line": 4, "version": 1, "values": {"name": "현장 번호", "definition": "직접 쓴 설명"}}]}).raise_for_status()
    decide(client, propose(client, text="단어\t약어\n점검\tCHK\n현장\tFLD").json())
    decide(client, propose(client, "terms", mode="delete", original="자산 번호").json())
    decide(client, propose(client, "terms", text="용어 ID\t용어\t단어 조합\t원천 매핑 현황\nT3\t점검 번호\t점검+번호\tMNT.CHECK.CHK_NO").json())
    assert client.get(ROOT + "/dictionary/sync").json()["stale"]
    result = client.post(ROOT + "/dictionary/sync").json()
    assert {k: result["master"][k] for k in ("linked", "unlinked", "filled")} == {"linked": 1, "unlinked": 1, "filled": 1}
    now = state()
    assert now["CHK_NO"] == ("linked", "점검 번호", "CHK_NO")
    assert now["AST_NO"] == ("ready", "자산 번호", "AST_NO")
    assert now["FLD_NO"] == ("reviewed", "현장 번호", "FLD_NO") and now["X"] == ("missing", "담당자 이름", "")
    assert next(r for r in client.get(url).json()["rows"] if r["column"] == "FLD_NO")["definition"] == "직접 쓴 설명"
    revision = client.get(url).json()["design"]["revision"]
    assert client.post(ROOT + "/dictionary/sync").json()["master"]["changed"] == 0
    assert client.get(url).json()["design"]["revision"] == revision
