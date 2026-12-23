"""공통 준비: 개발자 .env의 OCR 연결이 테스트에 섞이지 않게 한다."""
import os

import pytest


@pytest.fixture(autouse=True)
def _no_ocr_connection(monkeypatch):
    for name in list(os.environ):
        if name.startswith("OCR_"):
            monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _no_learned_gateway():
    """게이트웨이가 받아들인 방식은 모듈에 남는다. 앞 시험이 배운 것을 다음 시험에 넘기지 않는다."""
    from app import llm
    for learned in (llm._accepted, llm._unstreamed, llm._doubts, llm._reasoners, llm._ceilings):
        learned.clear()


@pytest.fixture
def publish_standard(monkeypatch):
    key = "synthetic-admin-key"
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", key)

    def publish(client, kind, text, label="", base=None, headers=None):
        root = "/api/standards"
        proposal = client.post(f"{root}/dictionary/{kind}/proposals", headers=headers,
                               json={"text": text, "label": label, "saved_by": "작성자", "base": base})
        assert proposal.status_code == 200, proposal.text
        batch = proposal.json()
        response = client.post(root + "/review", headers={"X-Standards-Key": key, **(headers or {})},
                               json={"batch": batch["batch"], "all_pending": batch["count"], "decision": "approved", "reviewer": "김표준"})
        assert response.status_code == 200, response.text
        return client.get(root + "/dictionary").json()[kind]
    return publish
