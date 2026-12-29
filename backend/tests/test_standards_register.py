"""용어 등록 신청: 100행 한도, 연결 자료 기본 선택, 표준(인용 확인)·비표준(업무 표현) 추천, 사전으로 계산한 약어, 신청."""
import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from main import create_app

ROOT = "/api/standards"
KEY = {"X-Standards-Key": "synthetic-admin-key"}
COLUMNS = "시스템\t테이블\t컬럼\t기존 한글명\n"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", KEY["X-Standards-Key"])
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as session:
        yield session


def setup(client, publish_standard, text="MNT\tEQUIPMENT\tEQNO\t\nMNT\tEQUIPMENT\tMEMO_TXT\t", origin="LAB.DEVICE.EQ_ID"):
    publish_standard(client, "words", "단어\t약어\t영문\t분류어 여부\n설비\tEQUIP\tEquipment\tN\n자산\tAST\tAsset\tN\n번호\tNO\tNumber\tY")
    publish_standard(client, "domains", "도메인 그룹\t표준 도메인\n번호\tV25")
    publish_standard(client, "terms", "용어\t단어 조합\t영문 약어\t도메인\t원천 매핑 현황\n설비 번호\t설비+번호\tEQUIP_NO\t번호 V25\t" + origin)
    doc = client.post(ROOT + "/sources/note", json={"domain": "설비관리", "title": "정비 인터뷰", "folder": "인터뷰",
                                                    "text": "EQNO는 설비 자산을 식별하려고 순서대로 부여하는 번호다.\n점검표에도 같은 번호를 쓴다."}).json()["id"]
    other = client.post(ROOT + "/sources/note", json={"domain": "설비관리", "title": "무관한 메모", "text": "회의 일정"}).json()["id"]
    design = client.get(ROOT + "/designs/master").json()["design"]
    client.post(f"{ROOT}/designs/{design}/rows", params={"apply": True}, json={"text": COLUMNS + text})
    return design, doc, other


def test_handover_is_capped_at_one_hundred_rows(client):
    design = client.get(ROOT + "/designs/master").json()["design"]
    text = COLUMNS + "\n".join(f"S\tT\tC{i:03d}\t" for i in range(130))
    client.post(f"{ROOT}/designs/{design}/rows", params={"apply": True}, json={"text": text})
    url = f"{ROOT}/designs/{design}/registrations"
    assert client.post(url, json={"author": "모델링", "lines": list(range(1, 102))}).status_code == 422
    whole = client.post(url, json={"filters": {"empty": True}}).json()
    assert (whole["count"], whole["skipped"]) == (100, 30)
    work = client.get(f"{ROOT}/registrations/{whole['id']}").json()
    assert [r["line"] for r in work["rows"]][:3] == [1, 2, 3] and len(work["rows"]) == 100
    assert not work["author"]
    assert client.get(url).json()[0]["origin"] == "S.T.C000"
    assert client.get(ROOT + "/changes").json()["total"] == 0


def test_candidates_are_sorted_by_the_term_dictionary(client, publish_standard):
    design, doc, other = setup(client, publish_standard)
    work = client.post(f"{ROOT}/designs/{design}/registrations", json={"author": "모델링", "lines": [1, 2]}).json()
    view = client.get(f"{ROOT}/registrations/{work['id']}").json()
    assert view["documents"] == [doc] and view["linked"][0]["tokens"] == ["EQNO"] and view["linked"][0]["rows"] == 1
    calls = []

    def chat(prompt, data, **options):
        payload = json.loads(data)
        calls.append((prompt, payload))
        if "사전" in payload:
            hit = payload["근거"][0]["id"]
            return json.dumps({"terms": [
                {"name": "설비자산번호", "definition": "설비 자산을 식별하는 번호", "id": hit, "quote": "순서대로 부여하는 번호", "reason": "인터뷰"},
                {"name": "설비 관리 번호", "definition": "지어낸 근거", "id": hit, "quote": "자료에 없는 말", "reason": ""}]})
        return json.dumps({"terms": [{"name": "장비 고유 번호", "definition": "장비를 구별하는 번호", "reason": "EQ와 NO"},
                                     {"name": "설비번호", "definition": "이미 등록된 용어", "reason": "EQNO"},
                                     {"name": "자산번호", "definition": "새 조합"}, {"name": "자산 번호", "definition": "중복"}]})

    client.app.state.standards_chat = lambda: chat
    client.put(f"{ROOT}/registrations/{work['id']}", json={"prompt": "정비팀 표현을 우선한다", "documents": [doc, other]})
    proposal = client.post(f"{ROOT}/registrations/{work['id']}/rows/1/suggest").json()
    standard, nonstandard = proposal["standard"], proposal["nonstandard"]
    assert [c["name"] for c in standard] == ["설비 번호"] and "citation" not in standard[0]
    first = nonstandard[0]
    assert first["name"] == "설비 자산 번호"
    assert (first["abbr"], first["english"], first["words"], first["domain"]) == ("EQUIP_AST_NO", "Equipment Asset Number", "설비+자산+번호", "번호 V25")
    assert "순서대로 부여하는 번호" in first["citation"] and first["target"]["source"] == doc
    assert [(c["name"], c["abbr"], c["unknown"]) for c in nonstandard[1:]] == [("장비 고유 번호", "", ["장비", "고유"]), ("자산 번호", "AST_NO", [])]
    assert "미등록 단어" in calls[1][0] and "빈 배열" in calls[1][0]
    standard_prompt, standard_data = calls[0]
    assert "정비팀 표현을 우선한다" not in standard_prompt and standard_data["기본 지시"] == "정비팀 표현을 우선한다"
    assert all("정비 인터뷰" in h["자료"] for h in standard_data["근거"])
    blind_prompt, blind_data = calls[1]
    assert blind_data["근거"] == standard_data["근거"]
    assert "정비팀" not in blind_prompt and set(blind_data) == {"컬럼", "근거", "기본 지시"} and blind_data["컬럼"]["컬럼"] == "EQNO"
    stored = client.get(f"{ROOT}/registrations/{work['id']}").json()["rows"][0]["proposal"]
    assert stored["nonstandard"][0]["name"] == "설비 자산 번호"
    lonely = client.post(f"{ROOT}/registrations/{work['id']}/rows/2/suggest").json()
    assert [c["name"] for c in lonely["standard"]] == ["설비 번호"] and "찾지 못했습니다" in lonely["errors"]["standard"]


def test_a_chosen_candidate_is_written_to_the_mapping_row_and_submitted_for_approval(client, publish_standard):
    design, doc, _ = setup(client, publish_standard)
    work = client.post(f"{ROOT}/designs/{design}/registrations", json={"author": "모델링", "lines": [1, 2]}).json()["id"]
    row = client.get(f"{ROOT}/registrations/{work}").json()["rows"][0]
    passage = client.get(f"{ROOT}/evidence", params={"domain": "설비관리", "q": "EQNO"}).json()[0]["id"]
    chosen = client.post(f"{ROOT}/registrations/{work}/rows/1/choose", json={
        "line": 1, "version": row["version"], "name": "설비 자산 번호", "definition": "설비 자산을 식별하는 번호",
        "domain": "번호 V25", "english": "Equipment Asset Number", "origin": "nonstandard",
        "target": {"source": doc, "passage": passage, "quote": "순서대로 부여하는 번호"}}).json()
    assert (chosen["abbr"], chosen["basis"], chosen["state"]) == ("EQUIP_AST_NO", "AI 비표준 추천", "reviewed")
    assert "순서대로 부여하는 번호" in chosen["citation"]
    stale = client.post(f"{ROOT}/registrations/{work}/rows/1/choose", json={"line": 1, "version": row["version"], "name": "다른 이름"})
    assert stale.status_code == 409
    row2 = client.get(f"{ROOT}/registrations/{work}").json()["rows"][1]
    blind = client.post(f"{ROOT}/registrations/{work}/rows/2/choose", json={
        "line": 2, "version": row2["version"], "name": "메모 내용", "definition": "자유 메모", "origin": "nonstandard"}).json()
    assert (blind["abbr"], blind["state"], blind["basis"]) == ("", "missing", "AI 비표준 추천")
    receipt = client.post(f"{ROOT}/registrations/{work}/submit", json={"author": "모델링"}).json()
    assert receipt["count"] == 1
    pending = client.get(ROOT + "/changes", params={"kind": "terms"}).json()["items"]
    assert [(p["name"], p["after"]["english"], p["after"]["abbr"]) for p in pending] == [("설비 자산 번호", "Equipment Asset Number", "EQUIP_AST_NO")]
    assert any("순서대로 부여하는 번호" in w for w in pending[0]["warnings"])


def test_ai_drafts_fill_gaps_but_cannot_replace_dictionary_values_or_claim_a_quote(client, publish_standard):
    design, _, _ = setup(client, publish_standard)
    rid = client.post(f"{ROOT}/designs/{design}/registrations", json={"author": "모델링", "lines": [2]}).json()["id"]
    client.app.state.standards_chat = lambda: lambda *_, **options: json.dumps({"terms": [
        {"name": "자산 번호", "definition": "자산의 번호", "english": "Wrong", "abbr": "BAD", "domain": "번호 V9"},
        {"name": "장비 번호", "definition": "장비의 번호", "english": "Device Number", "abbr": "dev_no",
         "domain": "번호 V25", "comparison": "메모보다 식별자에 가깝다.", "citation": "위조"},
        {"name": "장비 내용", "definition": "장비의 메모", "abbr": "1 - X", "domain": "설명 V500"}]})
    known, partial, invalid = client.post(f"{ROOT}/registrations/{rid}/rows/2/suggest").json()["nonstandard"]
    assert (known["english"], known["abbr"], known["domain"]) == ("Asset Number", "AST_NO", "번호 V25")
    assert not partial["draft_fields"] and not partial["english"] and not partial["abbr"]
    assert [(p["text"], p["kind"]) for p in partial["pieces"]] == [("장비", "unknown"), ("번호", "word")]
    assert partial["comparison"] == "메모보다 식별자에 가깝다." and "citation" not in partial
    assert not invalid["draft_fields"] and not invalid["domain"]
    assert not client.get(f"{ROOT}/registrations/{rid}").json()["rows"][0]["name"]


def test_review_pages_and_registration_submission_use_only_reviewed_versions(client, publish_standard):
    design, _, _ = setup(client, publish_standard, "A\tORD\tMEMO\t\nA\tORD\tA1\t자산 번호\nA\tORD\tA2\t자산 번호\nB\tORD\tB1\t자산 번호")
    url = f"{ROOT}/designs/{design}"
    page = client.get(url, params={"system": "A", "ready_only": True, "limit": 1, "offset": 1}).json()
    assert page["matched"] == 2 and page["rows"][0]["line"] == 3
    rid = client.post(url + "/registrations", json={"author": "담당자", "lines": [2, 3]}).json()["id"]
    submit = f"{ROOT}/registrations/{rid}/submit"
    body = {"author": "담당자", "lines": [3], "versions": {"3": page["rows"][0]["version"]}}
    assert client.post(submit, json={**body, "versions": {"3": 999}}).status_code == 409
    assert client.post(submit, json=body).json()["count"] == 1
    assert [r["state"] for r in client.get(f"{ROOT}/registrations/{rid}").json()["rows"]] == ["ready", "pending"]


def test_mapping_review_keeps_only_the_selected_origin(client, publish_standard):
    design, _, _ = setup(client, publish_standard, "OPS\tEQUIP\tTAG_NO\t자산 번호\nOPS\tREPAIR\tEQ_NO\t자산 번호")
    url = f"{ROOT}/designs/{design}"
    rid = client.post(url + "/registrations", json={"lines": [1, 2]}).json()["id"]
    submit = f"{ROOT}/registrations/{rid}/submit"
    assert client.post(submit, json={"author": " "}).status_code == 422
    assert client.post(submit, json={"author": "확인자"}).status_code == 409
    receipt = client.post(submit, json={"author": "확인자", "lines": [1]}).json()
    assert receipt["count"] == 1
    changes = ROOT + "/changes"
    params = {"kind": "terms", "batch": receipt["batch"]}
    item = client.get(changes, params=params).json()["items"][0]
    assert item["author"] == "확인자"
    assert item["mapping"]["line"] == 1 and item["mapping"]["column"] == "TAG_NO"
    assert item["mapping"]["korean"] == "자산 번호" and len(item["after"]["sources"]) == 1
    assert client.get(changes, params={**params, "facet": "abbr"}).json()["values"] == ["AST_NO"]
    assert client.get(changes, params={**params, "facet": "system"}).json()["values"] == ["OPS"]


def test_agent_scope_search_review_and_verified_question(client, publish_standard):
    design, doc, other = setup(client, publish_standard)
    rid = client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": [1, 2]}).json()["id"]
    url = f"{ROOT}/registrations/{rid}"
    client.put(url, json={"documents": [doc], "prompt": "설비 기준"})
    calls = []

    def chat(prompt, data, **options):
        payload = json.loads(data)
        calls.append(payload)
        assert "회의 일정" not in data
        if "최근 대화" in payload:
            return json.dumps({"action": "suggest", "lines": [2], "search": [{"line": 2, "queries": ["설비"]}]})
        if "후보" in payload:
            return json.dumps({"note": "근거 확인", "standard": [{"name": "거짓", "definition": "거짓", "id": 1, "quote": "없는 구절"}],
                               "nonstandard": [{"name": "장비 번호", "definition": "번호 설명"}]})
        assert "설비 기준" not in prompt and payload["기본 지시"] == "설비 기준"
        hit = payload["근거"][0]
        return json.dumps({"terms": [{"name": "설비 번호", "definition": "식별 번호", "id": hit["id"], "quote": "순서대로 부여하는 번호"}]})

    client.app.state.standards_chat = lambda: chat
    request = {"lines": [1, 2], "message": "2행만 다시 추천해줘"}
    plan = client.post(url + "/agent", json=request).json()
    assert plan["lines"] == [2]
    row_url = url + "/rows/2/suggest"
    body = {"version": 1, "queries": plan["queries"]["2"]}
    result = client.post(row_url, json=body).json()
    assert result["hits"] and result["matches"] and result["review"] == "근거 확인"
    assert "검증 실패" in result["errors"]["review"]
    assert result["standard"][0]["name"] == "설비 번호"
    assert result["nonstandard"][0]["name"] == "장비 번호"
    assert "사전" not in calls[2] and calls[1]["근거"] == calls[2]["근거"]
    assert client.get(url).json()["rows"][1]["name"] == ""
    assert client.post(row_url, json={**body, "version": 9}).status_code == 409
    assert client.post(url + "/agent", json={**request, "lines": [1]}).status_code == 422
    assert client.post(url + "/agent", json={**request, "lines": [999]}).status_code == 422

    client.app.state.standards_chat = lambda: lambda *_: '{"action":"duplicates"}'
    assert client.post(url + "/agent", json=request).json()["lines"] == []
    for quote, status in (("설비 번호", 200), ("없는 내용", 422)):
        def answer(prompt, data):
            if "최근 대화" in json.loads(data):
                return '{"action":"answer","lines":[2]}'
            return json.dumps({"answer": "추천 이유", "id": 2, "quote": quote})
        client.app.state.standards_chat = lambda: answer
        response = client.post(url + "/agent", json={**request, "message": "2행의 근거는?"})
        assert response.status_code == status
        if status == 200:
            assert "AI 후보" in response.json()["citation"]


@pytest.mark.parametrize("message", ["승인된 용어와 겹치는 행만 보여 줘", "승인 용어와 중복되는 행만 찾아주세요.", "용어 사전과 겹치는 행 보여줘"])
def test_overlap_request_is_answered_without_the_model(client, publish_standard, message):
    design, _, _ = setup(client, publish_standard, "S\tT\tC1\t설비 번호\nS\tT\tC2\t\nS\tT\tC3\t자산 번호")
    rid = client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": [1, 2, 3]}).json()["id"]
    url = f"{ROOT}/registrations/{rid}"
    client.app.state.standards_chat = lambda: lambda *_, **options: json.dumps({"standard": [{"name": "설비 번호", "definition": "설비의 번호"}]})
    proposal = client.post(url + "/rows/2/suggest", json={"version": 1, "compact": True}).json()
    assert proposal["standard"][0]["compare"]

    def unused(*_, **options):
        raise AssertionError("모델을 불렀다")
    client.app.state.standards_chat = lambda: unused
    body = {"message": message, "lines": [1, 2, 3], "compact": True}
    plan = client.post(url + "/agent", json=body).json()
    assert (plan["action"], plan["lines"]) == ("filter", [1])
    assert "1개 행" in plan["message"]
    empty = client.post(url + "/agent", json={**body, "lines": [2, 3]}).json()
    assert empty["lines"] == [] and "없습니다" in empty["message"]


@pytest.mark.parametrize("message", ["3행이 승인된 용어와 겹치는 이유는?", "승인된 용어와 겹치지 않는 행만 보여 줘", "승인된 용어와 겹치는 행만 다시 추천해 줘"])
def test_other_overlap_questions_still_go_to_the_model(client, publish_standard, message):
    design, _, _ = setup(client, publish_standard)
    rid = client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": [1, 2]}).json()["id"]
    asked = []
    client.app.state.standards_chat = lambda: lambda *_, **options: asked.append(1) or '{"action":"filter","lines":[2]}'
    plan = client.post(f"{ROOT}/registrations/{rid}/agent", json={"message": message, "lines": [1, 2], "compact": True}).json()
    assert asked and plan["lines"] == [2]


def test_mapping_reports_origin_per_field_and_keeps_edits(client, publish_standard):
    design, _, _ = setup(client, publish_standard, "S\tT\tEQUIP_NO\t설비 번호\nS\tT\tAST_NO\t자산 번호")
    url = f"{ROOT}/designs/{design}"
    first, second = client.get(url).json()["rows"]
    assert first["origins"]["name"] == "term"
    assert second["origins"]["abbr"] == "words" and second["origins"]["domain"] == "domain"
    assert second["english"] == "Asset Number"
    assert client.patch(url, json={"edits": [{"line": 2, "version": 1, "values": {"definition": "확인한 설명"}}]}).is_success
    edited = client.get(url).json()["rows"][1]
    assert edited["origins"]["definition"] == "manual" and edited["origins"]["abbr"] == "words"


def test_registration_cell_edits_preserve_sources_and_check_version(client, publish_standard):
    design, doc, _ = setup(client, publish_standard)
    rid = client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": [1]}).json()["id"]
    url = f"{ROOT}/registrations/{rid}/rows/1"
    client.app.state.standards_chat = lambda: lambda *_, **kw: json.dumps({"terms": [
        {"name": "설비 자산 번호", "definition": "설비를 식별하는 번호", "id": 1, "quote": "순서대로 부여하는 번호"}]})
    proposed = client.post(url + "/suggest").json()
    candidate = proposed["nonstandard"][0]
    saved = client.post(url + "/choose", json={**candidate, "line": 1, "version": 1}).json()
    assert saved["target"]["source"] == doc

    def edit(field, value, version):
        return client.patch(url, json={"field": field, "version": version, "value": value})

    updated = edit("definition", "담당자가 수정한 설명", 2).json()
    assert updated["origins"]["definition"] == "manual" and updated["origins"]["english"] == "words"
    assert updated["target"] == saved["target"]
    assert edit("english", "Stale", 2).status_code == 409
    assert edit("abbr", "bad!", 3).status_code == 422
    assert edit("standard", "English", 3).status_code == 422
    renamed = edit("nonstandard", "자산 번호", 3).json()
    assert renamed["basis"] == "직접 수정" and not renamed["target"] and not renamed["citation"]
    assert renamed["english"] == "Asset Number" and renamed["abbr"] == "AST_NO"
    assert renamed["definition"] == "담당자가 수정한 설명"
    assert renamed["manual_column"] == "nonstandard"
    assert edit("abbr", "item_no", 4).json()["abbr"] == "ITEM_NO"
    view = client.get(f"{ROOT}/registrations/{rid}").json()["rows"][0]
    assert view["proposal"] == proposed and view["origins"]["abbr"] == "manual"
    assert client.patch(url[:-1]+"2", json={"field": "english", "value": "Not allowed", "version": 1}).status_code == 404


def test_registration_can_start_with_english_and_submit_it_for_existing_term(client, publish_standard):
    design, _, _ = setup(client, publish_standard, origin="")
    rid = client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": [2]}).json()["id"]
    url = f"{ROOT}/registrations/{rid}"
    path = url + "/rows/2"
    first = client.patch(path, json={"field": "english", "value": "Machine Number", "version": 1}).json()
    assert first["state"] == "missing" and first["origins"]["english"] == "manual"
    row = client.patch(path, json={"field": "standard", "value": "설비 번호", "version": 2}).json()
    assert row["english"] == "Machine Number" and row["abbr"] == "EQUIP_NO"
    client.post(url+"/submit", json={"author": "담당", "lines": [2], "versions": {"2": 3}}).raise_for_status()
    pending = client.get(ROOT+"/changes", params={"kind": "terms"}).json()["items"]
    assert pending[0]["after"]["english"] == "Machine Number"
    assert client.patch(path, json={"field": "english", "value": "Later", "version": 4}).status_code == 409


def test_registration_conflicting_english_is_not_silently_merged(client, publish_standard):
    design, _, _ = setup(client, publish_standard)
    rid = client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": [1, 2]}).json()["id"]
    url = f"{ROOT}/registrations/{rid}"
    for line, english in enumerate(["Equipment Code", "Machine Code"], 1):
        client.post(f"{url}/rows/{line}/choose", json={"line": line, "version": 1, "name": "자산 설비",
                                                       "abbr": "EQ_CD", "english": english}).raise_for_status()
    response = client.post(url+"/submit", json={"author": "담당", "lines": [1, 2]})
    assert response.status_code == 409 and "용어명" in response.json()["detail"]
    assert not client.get(ROOT+"/changes", params={"kind": "terms"}).json()["items"]


def test_recommendation_spacing_follows_registered_units_in_both_columns(client, publish_standard):
    from app.standards import register

    publish_standard(client, "words", "단어명\t약어\n지점\tBR\n사업\tBIZ\n장\tJ\n사업장\tSITE\nID\tID\nI\tI\nD\tD\n지시\tINST\n번호\tNO")
    finish = register.Finisher(client.app.state.standards)
    for origin in ("standard", "nonstandard"):
        for raw, expected, abbr in [("지점ID", "지점 ID", "BR_ID"), ("사업 장 I D", "사업장 ID", "SITE_ID"),
                                    ("사업장id", "사업장 ID", "SITE_ID"), ("미등록 표현ID", "미등록 표현 ID", ""),
                                    ("지점1ID", "지점1 ID", "BR1_ID")]:
            item = finish({"name": raw, "definition": "식별자", "citation": "사업장ID", "target": {"source": 1}}, origin)
            assert item["citation"] == "사업장ID"
            assert (item["name"], item["abbr"]) == (expected, abbr)
            if abbr == "SITE_ID":
                assert item["words"] == "사업장+ID"
    for raw, expected, unknown in [("정지 시간", "정지 시간", ["정지", "시간"]), ("작업 지시번호", "작업 지시 번호", ["작업"]),
                                   ("정지 시간번호", "정지 시간 번호", ["정지", "시간"])]:
        item = finish({"name": raw, "definition": "설명"}, "nonstandard")
        assert (item["name"], item["unknown"]) == (expected, unknown)
    assert register.Finisher(client.app.state.standards, respace=False)(
        {"name": "지점ID", "definition": "식별자"}, "nonstandard")["name"] == "지점ID"


def test_unregistered_syllable_stays_with_its_word_through_selection_and_review(client, publish_standard):
    from app.standards import register

    publish_standard(client, "words", "단어\t약어\t분류어 여부\n연속\tCONT\tN\n여부\tYN\tY\n수\tCNT\tY\n처리\tPROC\tN\nID\tID\tN")
    finish = register.Finisher(client.app.state.standards)
    for raw in ("연속성여부", "연속 성 여부", "연속성 여부"):
        item = finish({"name": raw, "definition": "설명"}, "nonstandard")
        assert (item["name"], item["words"], item["unknown"], item["abbr"]) == ("연속성 여부", "연속성+여부", ["연속성"], "")
        assert [(p["text"], p["kind"]) for p in item["pieces"]] == [("연속성", "unknown"), ("여부", "word")]
    for raw, expected in [("처리수", "처리 수"), ("처리중", "처리중"), ("미처리여부", "미처리 여부"),
                          ("처리1ID", "처리1 ID"), ("연속A", "연속 A")]:
        assert finish({"name": raw, "definition": "설명"}, "nonstandard")["name"] == expected

    design = client.get(ROOT + "/designs/master").json()["design"]
    url = f"{ROOT}/designs/{design}"
    client.post(url + "/rows?apply=true", json={"text": COLUMNS + "SYS\tT\tFLAG\t연속 성 여부"}).raise_for_status()
    rid = client.post(url + "/registrations", json={"lines": [1]}).json()["id"]
    base = f"{ROOT}/registrations/{rid}"
    row, = client.get(base).json()["rows"]
    assert (row["korean"], row["name"], row["state"]) == ("연속 성 여부", "연속성 여부", "missing")
    client.app.state.standards_chat = lambda: lambda *args, **kw: '{"standard":[],"nonstandard":[{"name":"연속성여부","definition":"설명"}]}'
    proposal = client.post(base + "/rows/1/suggest", json={"version": 1, "compact": True}).json()
    candidate, = proposal["nonstandard"]
    selected = client.post(base + "/rows/1/choose", json={**candidate, "line": 1, "version": 1, "context": proposal["context"]}).json()
    assert selected["words"] == "연속성+여부" and selected["pieces"] == candidate["pieces"]
    assert client.get(base).json()["rows"][0]["pieces"] == candidate["pieces"]
    blocked = client.post(base + "/rows/1/finalize", json={"version": selected["version"]})
    assert blocked.status_code == 409 and "연속성" in blocked.json()["detail"]


def test_registered_single_syllables_and_complete_words_override_guessing(client, publish_standard):
    from app.standards import register

    publish_standard(client, "words", "단어\t약어\n연속\tCONT\n성\tSNG\n지속\tDUR\n지속성\tPERSIST\n여부\tYN")
    finish = register.Finisher(client.app.state.standards)
    for raw, expected, abbr in [("연속성여부", "연속 성 여부", "CONT_SNG_YN"), ("지속 성여부", "지속성 여부", "PERSIST_YN")]:
        item = finish({"name": raw, "definition": "설명"}, "nonstandard")
        assert (item["name"], item["abbr"], item["unknown"]) == (expected, abbr, [])


def test_same_syllable_takes_its_boundary_from_source_tokens_or_dictionary():
    from app.standards import naming
    from app.standards.dictionary import Term, Word

    words = [Word("주문", "ORD", "Order"), Word("처리", "PROC", "Process")]
    lex = naming.Lexicon(words)
    for syllable in ("미", "별", "가", "힣"):
        text = "주문" + syllable + "처리"
        assert naming.spaced_name(text, lex, "ORD_X") == "주문 " + syllable + "처리"
        assert naming.spaced_name(text, lex, "X_PROCESS") == "주문" + syllable + " 처리"
        assert naming.spaced_name(text, lex) == text
        assert naming.nonstandard(text, lex)[0]["uncertain"]
        assert naming.spaced_name("주문 " + syllable + "처리", lex) == "주문 " + syllable + "처리"
        assert naming.spaced_name("주문" + syllable + " 처리", lex) == "주문" + syllable + " 처리"
        term = naming.Lexicon(words, [Term(syllable + "처리")])
        assert naming.spaced_name(text, term) == "주문 " + syllable + "처리"
        approved = naming.Lexicon([*words, Word(syllable, "S")])
        assert naming.spaced_name(text, approved, "ORD_X") == "주문 " + syllable + " 처리"
        assert not naming.nonstandard(text, approved)


def test_unregistered_names_keep_their_boundaries_when_read_back():
    from app.standards import naming

    lex = naming.Lexicon([])
    for raw, expected in [("조 회", "조회"), ("상 태 코드", "상태 코드"), ("관 리 자 번호", "관리자 번호"),
                          ("연속 성", "연속성"), ("문서 재 검토", "문서 재 검토")]:
        name = naming.spaced_name(raw, lex)
        assert name == expected and naming.spaced_name(name, lex) == expected
        assert all(len(piece["text"]) > 1 for piece in naming.nonstandard(name, lex))
    assert naming.nonstandard("문서 재 검토", lex)[0]["uncertain"]


def test_master_and_suggestion_use_the_same_source_boundary(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n주문\tORD\n처리\tPROC")
    design = client.get(ROOT + "/designs/master").json()["design"]
    url = f"{ROOT}/designs/{design}"
    data = COLUMNS + "SYS\tT\tORD_X\t주문미처리\nSYS\tT\tX_PROC\t주문별처리"
    client.post(url + "/rows?apply=true", json={"text": data}).raise_for_status()
    rid = client.post(url + "/registrations", json={"lines": [1, 2]}).json()["id"]
    base = f"{ROOT}/registrations/{rid}"

    def chat(prompt, data, **options):
        name = json.loads(data)["컬럼"]["기존 한글명"]
        return json.dumps({"standard": [], "nonstandard": [{"name": name, "definition": "설명"}]})

    client.app.state.standards_chat = lambda: chat
    for row, expected, unknown in zip(client.get(base).json()["rows"], ["주문 미처리", "주문별 처리"], ["미처리", "주문별"]):
        assert row["name"] == expected and not row["abbr"]
        proposal = client.post(f"{base}/rows/{row['line']}/suggest", json={"compact": True, "version": 1}).json()
        candidate, = proposal["nonstandard"]
        assert candidate["name"] == expected and candidate["unknown"] == [unknown] and candidate["pieces"] == row["pieces"]


def test_specific_business_names_precede_literal_options_without_forcing_suffixes(client, publish_standard):
    publish_standard(client, "words", "단어명\t약어\n배송\tDLV\n유형\tTYP\n코드\tCD\n번호\tNO\n구분\tCLS")
    design = client.get(ROOT + "/designs/master").json()["design"]
    url = f"{ROOT}/designs/{design}"
    text = "시스템\t테이블\t컬럼\t도메인\nSHOP\tORD\tDELIVERY_KIND\t코드 V10"
    assert client.post(url + "/rows?apply=true", json={"text": text}).is_success
    rid = client.post(url + "/registrations", json={"lines": [1]}).json()["id"]
    suggest = f"{ROOT}/registrations/{rid}/rows/1/suggest"
    prompts = []
    names = ["배송유형", "배송유형코드", "배송유형번호", "새벽 배차구분", "새벽 배차구분코드"]

    def chat(prompt, data, **options):
        prompts.append((prompt, json.loads(data)))
        if "후보" in prompts[-1][1]:
            return json.dumps({"note": "대조 완료"})
        return json.dumps({"terms": [{"name": name, "definition": "배송 분류 정보", "reason": "분류표 대조"} for name in names]})

    client.app.state.standards_chat = lambda: chat
    result = client.post(suggest, json={"version": 1}).json()
    assert len(prompts) == 2 and all("분류 코드" in p and "식별 번호" in p for p, _ in prompts)
    assert prompts[0][1]["컬럼"]["원천 도메인"] == "코드 V10"
    assert [c["name"] for c in result["nonstandard"]] == [
        "배송 유형 코드", "배송 유형 번호", "새벽 배차 구분 코드", "배송 유형", "새벽 배차 구분"]
    assert result["nonstandard"][2]["unknown"] == ["새벽", "배차"]
    names[:] = ["배송유형"]
    assert [c["name"] for c in client.post(suggest).json()["nonstandard"]] == ["배송 유형"]
    names.clear()
    empty = client.post(suggest).json()
    assert empty["nonstandard"] == [] and "nonstandard" not in empty["errors"]


def test_recent_work_counts_only_remaining_rows_before_limit_and_reopens_rejections(client, publish_standard):
    data = "\n".join(f"MNT\tT\tCOL_{line}\t자산{line} 번호" for line in range(1, 100))
    design, _, _ = setup(client, publish_standard, data + "\nMNT\tT\tLAST_COL\t자산 번호")
    recent = f"{ROOT}/designs/{design}/registrations"
    rid = client.post(recent, json={"lines": list(range(1, 101))}).json()["id"]
    base = f"{ROOT}/registrations/{rid}"
    for other in range(2, 23):
        client.post(recent, json={"lines": [1, other]}).raise_for_status()
    first = client.post(base+"/submit", json={"author": "신청자", "lines": list(range(1, 100))})
    first.raise_for_status()
    assert first.json()["count"] == 99
    remaining, = client.get(recent).json()
    assert remaining["id"] == rid and remaining["count"] == 1 and remaining["total"] == 100
    assert remaining["origin"] == "MNT.T.LAST_COL"
    last = client.post(base+"/submit", json={"author": "신청자", "lines": [100]})
    last.raise_for_status()
    assert client.get(recent).json() == []
    for receipt, decision in ((first, "approved"), (last, "rejected")):
        client.post(ROOT+"/review", headers=KEY, json={"batch": receipt.json()["batch"], "all_pending": receipt.json()["count"],
                    "decision": decision, "note": "다시 확인", "reviewer": "담당"}).raise_for_status()
    assert client.get(recent).json() == [{**remaining, "states": {"approved": 99, "rejected": 1}}]
    rows = client.get(base).json()["rows"]
    assert len(rows) == 100 and rows[0]["state"] == "approved" and rows[-1]["state"] == "rejected"


def test_explicitly_selected_mapped_rows_remain_visible(client, publish_standard):
    design, _, _ = setup(client, publish_standard, "LAB\tDEVICE\tEQ_ID\t\nMNT\tT\tLAST_COL\t자산 번호")
    recent = f"{ROOT}/designs/{design}/registrations"
    rid = client.post(recent, json={"lines": [1, 2]}).json()["id"]
    base = f"{ROOT}/registrations/{rid}"
    assert [r["state"] for r in client.get(base).json()["rows"]] == ["linked", "ready"]
    work, = client.get(recent).json()
    assert (work["count"], work["total"], work["origin"]) == (2, 2, "LAB.DEVICE.EQ_ID")
    client.post(base+"/submit", json={"author": "신청자", "lines": [2]}).raise_for_status()
    assert client.get(recent).json()[0]["count"] == 1


def test_handover_by_filter_spends_its_hundred_rows_on_rows_that_need_a_term(client, publish_standard):
    text = "\n".join(["LAB\tDEVICE\tEQ_ID\t"] + [f"MNT\tT\tC{i:03d}\t" for i in range(100)])
    design, _, _ = setup(client, publish_standard, text)
    page = client.get(f"{ROOT}/designs/{design}").json()
    assert (page["matched"], page["counts"]["linked"], page["available"]) == (101, 1, 100)
    url = f"{ROOT}/designs/{design}/registrations"
    whole = client.post(url, json={"filters": {}}).json()
    assert (whole["count"], whole["skipped"]) == (100, 0)
    rows = client.get(f"{ROOT}/registrations/{whole['id']}").json()["rows"]
    assert {r["state"] for r in rows} == {"missing"} and rows[-1]["line"] == 101
    assert client.post(url, json={"filters": {"state": "linked"}}).status_code == 422
    assert client.post(url, json={"lines": [1]}).json()["count"] == 1


def test_recent_works_tell_what_is_left_and_which_tables_they_cover(client, publish_standard):
    design, _, _ = setup(client, publish_standard, "MNT\tEQUIPMENT\tEQNO\t자산 번호\nMNT\tEQUIPMENT\tMEMO_TXT\t\nMNT\tREPAIR\tNOTE\t")
    url = f"{ROOT}/designs/{design}/registrations"
    work = client.post(url, json={"author": "모델링", "lines": [1, 2, 3]}).json()["id"]
    item = client.get(url).json()[0]
    assert (item["id"], item["count"], item["total"]) == (work, 3, 3)
    assert item["states"] == {"ready": 1, "missing": 2} and item["tables"] == ["MNT.EQUIPMENT", "MNT.REPAIR"]
    client.post(f"{ROOT}/registrations/{work}/submit", json={"author": "모델링", "lines": [1]}).raise_for_status()
    left = client.get(url).json()[0]
    assert left["count"] == 2 and left["states"] == {"pending": 1, "missing": 2}


def test_a_work_leaves_the_list_without_submitting_and_comes_back(client, publish_standard):
    design, _, _ = setup(client, publish_standard)
    url = f"{ROOT}/designs/{design}/registrations"
    work = client.post(url, json={"lines": [1, 2]}).json()["id"]
    before = client.get(f"{ROOT}/designs/{design}").json()["rows"]
    assert client.get(f"{ROOT}/registrations/{work}").json()["closed"] is False
    for _ in range(2):
        assert client.delete(f"{ROOT}/registrations/{work}").json() == {"id": work, "name": "", "closed": True}
    assert client.get(url).json() == []
    assert [w["id"] for w in client.get(url, params={"closed": True}).json()] == [work]
    assert client.get(f"{ROOT}/registrations/{work}").json()["closed"] is True
    assert client.get(f"{ROOT}/designs/{design}").json()["rows"] == before
    client.post(f"{ROOT}/registrations/{work}/restore").raise_for_status()
    assert [w["id"] for w in client.get(url).json()] == [work]
    assert client.get(url, params={"closed": True}).json() == []
    assert client.delete(f"{ROOT}/registrations/999").status_code == 404
    assert client.post(f"{ROOT}/registrations/999/restore").status_code == 404


def test_a_work_can_be_named_and_an_empty_name_removes_it(client, publish_standard):
    design, _, _ = setup(client, publish_standard)
    url = f"{ROOT}/designs/{design}/registrations"
    work = client.post(url, json={"lines": [1, 2]}).json()["id"]
    path = f"{ROOT}/registrations/{work}"
    assert client.get(url).json()[0]["name"] == ""
    assert client.patch(path, json={"name": "  정비  1차 "}).json() == {"id": work, "name": "정비 1차", "closed": False}
    assert client.get(url).json()[0]["name"] == client.get(path).json()["name"] == "정비 1차"
    client.delete(path).raise_for_status()
    assert client.get(url, params={"closed": True}).json()[0]["name"] == "정비 1차"
    client.post(path + "/restore").raise_for_status()
    assert client.get(url).json()[0]["name"] == "정비 1차"
    assert client.patch(path, json={"name": " "}).json()["name"] == ""
    assert client.patch(path, json={"name": "가" * 61}).status_code == 422
    assert client.patch(f"{ROOT}/registrations/999", json={"name": "없음"}).status_code == 404


def test_handing_over_the_same_rows_opens_the_work_that_is_already_there(client, publish_standard):
    design, _, _ = setup(client, publish_standard)
    url = f"{ROOT}/designs/{design}/registrations"
    first = client.post(url, json={"lines": [1, 2]}).json()
    assert first["reused"] is False
    again = client.post(url, json={"filters": {}}).json()
    assert (again["id"], again["reused"], again["count"]) == (first["id"], True, 2)
    assert client.post(url, json={"lines": [2]}).json()["id"] != first["id"]
    client.delete(f"{ROOT}/registrations/{first['id']}").raise_for_status()
    fresh = client.post(url, json={"lines": [1, 2]}).json()
    assert fresh["id"] != first["id"] and fresh["reused"] is False


def test_glance_shows_only_a_sentence_that_names_the_column():
    from app.standards.register import glance

    hit = {"id": 3, "title": "인터뷰.md", "location": "1~4줄", "source": 1,
           "body": "# 정비 기준\n- 대기 시간은 따로 적는다.\n- `DOWN_MIN`은 고장으로 멈춘 시간이다.\n- 정지시간은 분으로 적는다."}
    named = glance(hit, {"column": "DOWN_MIN", "korean": "정지 시간"})
    assert (named["text"], named["mark"]) == ("DOWN_MIN은 고장으로 멈춘 시간이다.", "DOWN_MIN")
    korean = glance(hit, {"column": "STOP_MM", "korean": "정지 시간"})
    assert (korean["text"], korean["mark"]) == ("정지시간은 분으로 적는다.", "정지시간")
    other = glance(hit, {"column": "OPER_MIN", "korean": "가동 시간", "table": "정비"})
    assert (other["text"], other["mark"], other["location"]) == ("", "", "1~4줄")
