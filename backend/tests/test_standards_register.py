"""용어 등록 신청: 100행 한도, 연결 자료 기본 선택, 표준(인용 확인)·비표준(맥락 없음) 추천, 사전으로 계산한 약어, 신청."""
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


def setup(client, publish_standard, text="MNT\tEQUIPMENT\tEQNO\t\nMNT\tEQUIPMENT\tMEMO_TXT\t"):
    publish_standard(client, "words", "단어\t약어\t영문\t분류어 여부\n설비\tEQUIP\tEquipment\tN\n자산\tAST\tAsset\tN\n번호\tNO\tNumber\tY")
    publish_standard(client, "domains", "도메인 그룹\t표준 도메인\n번호\tV25")
    publish_standard(client, "terms", "용어\t단어 조합\t영문 약어\t도메인\t원천 매핑 현황\n설비 번호\t설비+번호\tEQUIP_NO\t번호 V25\tLAB.DEVICE.EQ_ID")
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
    whole = client.post(url, json={"author": "모델링", "filters": {"empty": True}}).json()
    assert (whole["count"], whole["skipped"]) == (100, 30)
    work = client.get(f"{ROOT}/registrations/{whole['id']}").json()
    assert [r["line"] for r in work["rows"]][:3] == [1, 2, 3] and len(work["rows"]) == 100
    assert [r["id"] for r in client.get(url).json()] == [whole["id"]]


def test_standard_choices_quote_chosen_documents_and_nonstandard_ones_see_only_the_column(client, publish_standard):
    design, doc, other = setup(client, publish_standard)
    work = client.post(f"{ROOT}/designs/{design}/registrations", json={"author": "모델링", "lines": [1, 2]}).json()
    view = client.get(f"{ROOT}/registrations/{work['id']}").json()
    assert view["documents"] == [doc] and view["linked"][0]["tokens"] == ["EQNO"] and view["linked"][0]["rows"] == 1
    calls = []

    def chat(prompt, data):
        payload = json.loads(data)
        calls.append((prompt, payload))
        if "근거" in payload:
            hit = payload["근거"][0]["id"]
            return json.dumps({"terms": [
                {"name": "설비 자산 번호", "definition": "설비 자산을 식별하는 번호", "id": hit, "quote": "순서대로 부여하는 번호", "reason": "인터뷰"},
                {"name": "설비 관리 번호", "definition": "지어낸 근거", "id": hit, "quote": "자료에 없는 말", "reason": ""}]})
        return json.dumps({"terms": [{"name": "장비 고유 번호", "definition": "장비를 구별하는 번호", "reason": "EQ와 NO"},
                                     {"name": "설비 번호", "definition": "설비 번호", "reason": "EQNO"}]})

    client.app.state.standards_chat = lambda: chat
    client.put(f"{ROOT}/registrations/{work['id']}", json={"prompt": "정비팀 표현을 우선한다", "documents": [doc, other]})
    proposal = client.post(f"{ROOT}/registrations/{work['id']}/rows/1/suggest").json()
    standard, nonstandard = proposal["standard"], proposal["nonstandard"]
    assert [c["name"] for c in standard] == ["설비 자산 번호"]
    first = standard[0]
    assert (first["abbr"], first["english"], first["words"], first["domain"]) == ("EQUIP_AST_NO", "Equipment Asset Number", "설비+자산+번호", "번호 V25")
    assert "순서대로 부여하는 번호" in first["citation"] and first["target"]["source"] == doc
    assert [(c["name"], c["abbr"], c["unknown"]) for c in nonstandard] == [("장비 고유 번호", "", ["장비", "고유"]), ("설비 번호", "EQUIP_NO", [])]
    assert nonstandard[1]["compare"][0]["relation"] == "같은 이름" and nonstandard[1]["compare"][0]["sources"] == 1
    standard_prompt, standard_data = calls[0]
    assert "정비팀 표현을 우선한다" in standard_prompt and all("정비 인터뷰" in h["자료"] for h in standard_data["근거"])
    blind_prompt, blind_data = calls[1]
    assert "정비팀" not in blind_prompt and set(blind_data) == {"컬럼"} and blind_data["컬럼"]["컬럼"] == "EQNO"
    stored = client.get(f"{ROOT}/registrations/{work['id']}").json()["rows"][0]["proposal"]
    assert stored["standard"][0]["name"] == "설비 자산 번호"
    lonely = client.post(f"{ROOT}/registrations/{work['id']}/rows/2/suggest").json()
    assert lonely["standard"] == [] and "찾지 못했습니다" in lonely["errors"]["standard"]


def test_a_chosen_candidate_is_written_to_the_mapping_row_and_submitted_for_approval(client, publish_standard):
    design, doc, _ = setup(client, publish_standard)
    work = client.post(f"{ROOT}/designs/{design}/registrations", json={"author": "모델링", "lines": [1, 2]}).json()["id"]
    row = client.get(f"{ROOT}/registrations/{work}").json()["rows"][0]
    passage = client.get(f"{ROOT}/evidence", params={"domain": "설비관리", "q": "EQNO"}).json()[0]["id"]
    chosen = client.post(f"{ROOT}/registrations/{work}/rows/1/choose", json={
        "line": 1, "version": row["version"], "name": "설비 자산 번호", "definition": "설비 자산을 식별하는 번호",
        "domain": "번호 V25", "english": "Equipment Asset Number", "origin": "standard",
        "target": {"source": doc, "passage": passage, "quote": "순서대로 부여하는 번호"}}).json()
    assert (chosen["abbr"], chosen["basis"], chosen["state"]) == ("EQUIP_AST_NO", "AI 원문 인용", "reviewed")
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
