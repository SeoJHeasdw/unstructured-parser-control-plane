"""유의어 후보: 정의가 겹치는 단어로 후보를 좁히고, 모델이 고른 것 가운데 후보에 있는 단어만 쌍으로 돌려준다."""
import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from main import create_app

ROOT = "/api/standards"
WORDS = ("단어\t약어\t정의\t유의어\t동의어\n"
         "접수\tRCPT\t신청 서류를 받아 처리 대기에 올림\t\t수령\n"
         "등록\tREG\t신청 서류를 받아 대장에 올림\t\t\n"
         "상차\tLOAD\t화물을 차에 실음\t적재\t\n"
         "적재\tSTOW\t화물을 차에 실어 쌓음\t상차\t\n"
         "번호\tNO\t차례를 나타내는 수\t\t")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", "synthetic-admin-key")
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as session:
        yield session


def test_similar_pairs_come_only_from_the_narrowed_pool(client, publish_standard):
    publish_standard(client, "words", WORDS)
    lines = {w["name"]: w["line"] for w in client.get(ROOT + "/dictionary/words/entries").json()["entries"]}
    asked = []

    def chat(prompt, data):
        payload = json.loads(data)["단어"]
        asked.append(payload)
        return json.dumps({"pairs": [{"id": lines["접수"], "name": "등록", "reason": "서류를 받아 올림"},
                                     {"id": lines["접수"], "name": "번호", "reason": "지어냄"},
                                     {"id": lines["등록"], "name": "접수", "reason": "같은 쌍"},
                                     {"id": lines["상차"], "name": "적재", "reason": "이미 유의어"}]})

    client.app.state.standards_chat = lambda: chat
    result = client.post(ROOT + "/ai/similar", json={"lines": [lines["접수"], lines["등록"], lines["상차"]]}).json()
    assert [(p["word"], p["other"]) for p in result["pairs"]] == [("접수", "등록")]
    pools = {item["단어"]: [c["단어"] for c in item["후보"]] for item in asked[0]}
    assert pools["접수"][0] == "등록" and "수령" not in pools["접수"]
    assert "적재" not in pools.get("상차", [])
    assert client.post(ROOT + "/ai/similar", json={"lines": list(range(1, 7))}).status_code == 422
