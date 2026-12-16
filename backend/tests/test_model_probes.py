import json

import pytest
from fastapi.testclient import TestClient

from app import llm
from app.adapters.ocr import ModelOcr
from app.config import Settings
from main import create_app
from tests.test_chunk_index import _chunks, _parsed
from tests.test_chunk_work import _ver
from tests.test_embedding import clean_env


def _answer(content, finish="stop"):
    return 200, json.dumps({"choices": [{"message": {"content": content}, "finish_reason": finish}]})


@pytest.mark.parametrize("content", ["", " ", "<think>thinking...", "<think>reasoning</think>", None, []])
def test_empty_chat_is_not_a_success(monkeypatch, content):
    monkeypatch.setattr(llm, "_call", lambda *args: _answer(content, "length"))
    result = llm.check_chat(llm.ModelConnection("primary", "", "http://test.invalid", "", "model"))
    assert not result["ok"] and result["status"] == 200 and "추론" in result["error"]


def test_saved_chat_applies_to_check_chunk_and_standards_on_next_request(tmp_path, clean_env, monkeypatch):
    calls = []

    def gateway(conn, method, path, body):
        calls.append((conn.model_id, conn.api_key, body))
        if "chat_template_kwargs" not in body:
            return _answer("", "length")
        if len(body["messages"]) == 1:
            return _answer([{"type": "text", "text": "OK"}])
        if "약어" in body["messages"][0]["content"]:
            if "응답할 근거가 부족하면" in body["messages"][0]["content"]:
                return _answer("{}")
            return _answer('{"options":[{"english":"Number","abbr":"NO"}]}')
        return _answer("<think>reasoning</think>1")

    monkeypatch.setattr(llm, "_call", gateway)
    with TestClient(create_app(Settings(tmp_path))) as c:
        doc, _ = _parsed(c, "a.txt", b"First. Second.")
        data = {**_ver(_chunks(c, doc)), "allow_model": True, "connection": "primary", "text": "First. Second."}
        for model in ("one", "two"):
            c.put("/api/models/primary", json={"base_url": "http://test.invalid/v1", "model_id": model, "api_key": model+"-key"}).raise_for_status()
            assert c.get("/api/retrieval/config").json()["chats"][0]["model"] == model
            assert not calls
            assert c.post("/api/models/primary/test").json()["reply"] == "OK"
            assert c.post("/api/standards/ai/word", json={"name": "번호"}).json()["options"][0]["abbr"] == "NO"
            assert c.post(f"/api/retrieval/workspace/{doc}/suggest", json=data).json()["model"] == model
            assert [(m, key) for m, key, _ in calls] == [(model, model+"-key")] * 3
            calls.clear()
        c.delete("/api/models/primary/saved").raise_for_status()
        assert not c.get("/api/standards/ai/status").json()["configured"]


def test_ocr_listing_reports_prompt_used_for_full_image_without_layout(tmp_path, clean_env):
    settings = Settings(tmp_path)
    with TestClient(create_app(settings)) as c:
        for kind, field in (("document", "text_prompt"), ("general", "page_prompt")):
            payload = {"base_url": "http://test.invalid/v1", "model_id": "alias", "model_kind": kind}
            ocr = c.put("/api/models/ocr", json=payload).json()["ocr"]
            session = ModelOcr(settings)
            assert ocr["method"]["mode"] == "page"
            assert ocr["method"]["prompt_field"] == field
            assert session.conn.kind == kind and session.method.prompt == ocr[field]


@pytest.mark.parametrize("role,protocol,reply", [
    ("reranker", "rerank", {"results": [{"index": 1, "relevance_score": .9}, {"index": 0, "relevance_score": .1}]}),
    ("reranker", "ranking", {"rankings": [{"index": 1, "logit": 5}, {"index": 0, "logit": -4}]}),
    ("decision", "classify", {"data": [{"index": 0, "label": "A", "probs": [.6, .4]}]}),
    ("decision", "chat", {"choices": [{"message": {"content": "YES"}}]}),
])
def test_optional_role_is_independent_and_checked_only_on_request(tmp_path, clean_env, monkeypatch, role, protocol, reply):
    prefix = "RERANK" if role == "reranker" else "DECISION"
    monkeypatch.setenv(prefix+"_BASE_URL", "http://env.invalid")
    monkeypatch.setenv(prefix+"_ID", "from-env")
    monkeypatch.setenv(prefix+"_PROTOCOL", protocol)
    calls = []

    def gateway(conn, method, path, body=None):
        calls.append((conn.base_url, conn.api_key, method, path, body))
        return 200, json.dumps(reply if body else {"data": [{"id": "chosen"}]})

    monkeypatch.setattr(llm, "_call", gateway)
    url = "/api/models/" + role
    with TestClient(create_app(Settings(tmp_path))) as c:
        assert c.get("/api/models").json()[role]["model_id"] == "from-env"
        patch = {"base_url": "http://test.invalid/v1", "model_id": "chosen", "api_key": "secret", "protocol": protocol}
        assert c.put(url, json={**patch, "protocol": "bogus"}).status_code == 400
        draft = {**patch, "kind": role}
        assert c.post("/api/models/draft/models", json={**draft, "model_id": ""}).json()["models"] == ["chosen"]
        assert c.post("/api/models/draft/test", json=draft).json()["ok"]
        assert not c.get("/api/models").json()[role]["saved"]
        saved = c.put(url, json=patch)
        assert saved.json()[role]["protocol"] == protocol and "secret" not in saved.text
        assert not c.get("/api/retrieval/config").json()["chats"]
        assert not c.get("/api/standards/ai/status").json()["configured"]
        assert len(calls) == 2
        assert c.post(url+"/test").json()["ok"]
        assert calls[-1] == calls[1]
        base, key, method, path, body = calls[-1]
        assert base == patch["base_url"] and method == "POST" and key == "secret" and body["model"] == "chosen"
        assert path == ("/chat/completions" if protocol == "chat" else "/"+protocol)
        if role == "reranker":
            assert len(body["documents" if protocol == "rerank" else "passages"]) == 2
        assert c.post(url+"/models").json()["models"] == ["chosen"]
        bad = {"results": [{"index": 0, "relevance_score": 1}] * 2, "data": [{"probs": []}], "choices": [{"message": {"content": "maybe"}}]}
        monkeypatch.setattr(llm, "_call", lambda *args: (200, json.dumps(bad)))
        assert not c.post(url+"/test").json()["ok"]
        assert c.delete(url+"/saved").json()[role]["model_id"] == "from-env"


@pytest.mark.parametrize("number", ["112.5", "12.50", "-12.5"])
def test_ocr_probe_does_not_accept_a_different_value(monkeypatch, number):
    from app import ocr_model

    monkeypatch.setattr(ocr_model, "recognize", lambda *a, **kw: ocr_model.Reading("OCR TEST " + number + " mg/mL"))
    assert not ocr_model.check_ocr(ocr_model.OcrConnection("ocr", "http://test.invalid/v1", "", "alias"))["ok"]


def test_saved_probe_calls_use_the_specified_http_endpoint_and_own_key(tmp_path, clean_env):
    from http.server import ThreadingHTTPServer
    import threading

    from tests.test_models_and_portability import FakeGateway

    class Gateway(FakeGateway):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            key = self.headers.get("Authorization")
            if key != "Bearer key-" + body["model"]:
                self._send(401, {"error": key})
            elif self.path == "/v1/ranking" and body["query"]["text"] and len(body["passages"]) == 2:
                self._send(200, {"rankings": [{"index": 1, "logit": 4}, {"index": 0, "logit": -2}]})
            elif self.path == "/classify" and body["input"]:
                self._send(200, {"data": [{"probs": [0.2, 0.8]}]})
            else:
                self._send(404, {})

    with ThreadingHTTPServer(("127.0.0.1", 0), Gateway) as gateway, TestClient(create_app(Settings(tmp_path))) as c:
        threading.Thread(target=gateway.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{gateway.server_port}"
        try:
            for role, path, protocol in [("reranker", "/v1/ranking", "ranking"), ("decision", "", "classify")]:
                patch = {"base_url": base+path, "model_id": role, "api_key": "key-"+role, "protocol": protocol}
                saved = c.put("/api/models/"+role, json=patch)
                assert saved.is_success and patch["api_key"] not in saved.text
            assert c.post("/api/models/reranker/models").json()["models"] == ["model-a", "model-b"]
            for role in ("reranker", "decision"):
                assert c.post("/api/models/"+role+"/test").json()["ok"]
        finally:
            gateway.shutdown()
