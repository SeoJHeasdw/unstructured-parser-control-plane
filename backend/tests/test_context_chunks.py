import json
from array import array

import pytest

from app import embedding, llm
from app.chunk_index import clean_strategy
from app.chunking import ChunkingError
from tests.test_chunk_index import _chunks, _client, _parsed

CONN = llm.ModelConnection("primary", "시험", "http://fake.invalid", "secret", "test-chat")
TEXT = "Keep this vial cold. Unless it is open. Check the seal. Record the result. Archive the report."
ROUTE = "/api/retrieval/chunk"


def _payload(doc, kind="context", size=400):
    return {"source": {"doc_id": doc}, "strategies": [{"kind": kind, "params": {
        "chat": "primary", "size": size, "connection": "embed", "model": "test"}}]}


def test_context_preview_only_on_request_and_apply_without_generation(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "suggest_boundary", lambda *args, **kw: calls.append(args) or "[2]")
    with _client(tmp_path, models=(CONN,)) as client:
        doc, run = _parsed(client, "steps.txt", TEXT.encode())
        payload = _payload(doc)
        saved = _chunks(client, doc)
        data = client.post(ROUTE, json={**payload, "embed": True}).json()["results"][0]
        assert data["pending"]["generation"] and not calls
        preview = client.post(ROUTE, json={**payload, "generate": True}).json()["results"][0]
        chunks = preview["chunks"]
        assert len(chunks) == 2 and chunks[0]["text"].endswith("open.")
        assert preview["stats"]["coverage"] == 1 and len(calls) == 1
        body = {"run_id": run, "revision": saved["revision"], "strategy": payload["strategies"][0],
                "items": [{"refs": [i], "text": c["text"]} for i, c in enumerate(chunks)], "preview_hash": preview["preview_hash"]}
        url = f"/api/retrieval/workspace/{doc}/apply"
        assert client.post(url, json={**body, "preview_hash": "other"}).status_code == 409
        result = client.post(url, json=body)
        assert result.status_code == 200, result.text
        assert len(calls) == 1 and result.json()["strategy"]["kind"] == "context"
        assert client.post(url, json=body).status_code == 409


@pytest.mark.parametrize("reply", ["[2,1]", "[0]", "[5]", "[1,1]", "[true]", "[] changed text", "{}"])
def test_malformed_boundaries_do_not_change_document(tmp_path, monkeypatch, reply):
    monkeypatch.setattr(llm, "suggest_boundary", lambda *a, **kw: reply)
    with _client(tmp_path, models=(CONN,)) as client:
        doc, _ = _parsed(client, "steps.txt", TEXT.encode())
        saved = _chunks(client, doc)
        result = client.post(ROUTE, json={**_payload(doc), "generate": True}).json()["results"][0]
        assert "경계" in result["error"] and not result["chunks"]
        assert _chunks(client, doc)["revision"] == saved["revision"]


def test_hybrid_refines_only_long_context_groups(tmp_path, monkeypatch):
    monkeypatch.setenv("EMBED_BASE_URL", "http://fake.invalid")
    monkeypatch.setenv("EMBED_MODELS", "test")
    calls = []
    monkeypatch.setattr(llm, "suggest_boundary", lambda *a, **kw: "[2]")

    def embed(conn, texts):
        calls.extend(texts)
        return embedding.EmbedResponse([array("f", [1, 0] if "seal" in t else [0, 1]) for t in texts], 1, .1)

    monkeypatch.setattr(embedding, "embed_batch", embed)
    with _client(tmp_path, models=(CONN,)) as client:
        doc, _ = _parsed(client, "steps.txt", TEXT.encode())
        short = client.post(ROUTE, json={**_payload(doc, "hybrid"), "generate": True, "embed": True}).json()["results"][0]
        assert len(short["chunks"]) == 2 and not calls
        payload = _payload(doc, "hybrid", 50)
        waiting = client.post(ROUTE, json={**payload, "generate": True}).json()["results"][0]
        assert waiting["pending"] and not calls
        result = client.post(ROUTE, json={**payload, "embed": True}).json()["results"][0]
        assert len(calls) == 3 and "vial" not in str(calls) and "open" not in str(calls)
        assert result["stats"]["coverage"] == 1 and len(result["chunks"]) == 3
        assert result["chunks"][1]["text"] == "Check the seal."
        assert result["context"]["refined"] == 1
        assert max(c["chars"] for c in result["chunks"]) <= 50


def test_context_windows_cover_long_document_without_rewriting_tables(tmp_path, monkeypatch):
    batches = []
    monkeypatch.setattr(llm, "suggest_boundary", lambda conn, prompt, data, **kw: batches.append(json.loads(data)) or "[]")
    text = " ".join(f"Sentence {i}." for i in range(180)) + "\n\n| Row | Key |\n|---|---|\n| 3 | A |"
    with _client(tmp_path, models=(CONN,)) as client:
        doc, _ = _parsed(client, "steps.md", text.encode())
        r = client.post(ROUTE, json={**_payload(doc), "generate": True}).json()["results"][0]
        assert r["stats"]["coverage"] == 1 and len(batches) >= 3
        assert r["by_kind"]["table"] == {"whole": 1}
        assert batches[0][-1]["text"] == batches[1][0]["text"] and batches[1][0]["n"] == 1
        assert "Row" not in str(batches)


@pytest.mark.parametrize("kind", ["context", "hybrid"])
def test_generation_never_in_background(kind):
    with pytest.raises(ChunkingError, match="청크 작업"):
        clean_strategy({"kind": kind})


def test_evaluation_uses_a_single_context_plan_and_no_generation_on_open(tmp_path, monkeypatch):
    from tests.test_chunk_index import _wait
    monkeypatch.setenv("EMBED_BASE_URL", "http://fake.invalid")
    monkeypatch.setenv("EMBED_MODELS", "test")
    generated = []
    monkeypatch.setattr(llm, "suggest_boundary", lambda *a, **kw: generated.append(a) or "[2]")
    monkeypatch.setattr(embedding, "embed_batch", lambda conn, texts:
                        embedding.EmbedResponse([array("f", (1, 0)) for _ in texts], 1, .1))
    with _client(tmp_path, models=(CONN,)) as client:
        doc, _ = _parsed(client, "steps.txt", TEXT.encode())
        questions = [{"question": "What is cold?", "doc_id": doc, "answer": "vial"}]
        assert client.put("/api/retrieval/questions", json={"questions": questions}).status_code == 200
        kinds = ("context", "hybrid", "semantic")
        presets = [_payload(doc, k, 50)["strategies"][0] for k in kinds]
        body = {"doc_ids": [doc], "top_k": 10, "presets": presets,
                "candidates": [{"id": "c", "connection": "embed", "model": "test"}]}
        request = {"doc_ids": [doc], "models": ["test"], "preset": presets[0]}
        assert client.post("/api/retrieval/plan", json=request).json()["errors"]
        assert client.post("/api/retrieval/runs", json=body).status_code == 400 and not generated
        start = client.post("/api/retrieval/runs", json={**body, "generate": True})
        assert start.status_code == 202, start.text
        run = _wait(lambda: client.get("/api/retrieval/runs/current").json()["run"],
                    lambda r: r["status"] != "running")
        assert run["status"] == "completed" and len(run["results"]) == 3
        assert not client.post("/api/retrieval/plan", json=request).json()["errors"]
        assert len(generated) == 1


def test_parallel_context_and_hybrid_share_numbered_boundaries(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setenv("EMBED_BASE_URL", "http://fake.invalid")
    monkeypatch.setenv("EMBED_MODELS", "test")
    def generate(conn, prompt, data, **kwargs):
        calls.append(json.loads(data))
        return "[2]"
    monkeypatch.setattr(llm, "suggest_boundary", generate)
    with _client(tmp_path, models=(CONN,)) as client:
        doc, _ = _parsed(client, "parallel.txt", TEXT.encode())
        body = _payload(doc)
        body["strategies"].extend(_payload(doc, "hybrid")["strategies"])
        body.update(parallelism=2, generate=True, embed=True)
        assert client.post(ROUTE, json={**body, "summary_only": True}).status_code == 200 and not calls
        results = client.post(ROUTE, json=body).json()["results"]
        assert results[0]["preview_hash"] == results[1]["preview_hash"]
        assert len(calls) == 1 and [p["n"] for p in calls[0]] == [1, 2, 3, 4, 5]
