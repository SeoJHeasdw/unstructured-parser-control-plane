"""저장 청크의 키워드 검색: 외부 호출 없이 돌고, 수치·문서번호는 그대로 맞힌 청크가 먼저, 같은 글은 한 결과로 접는다."""
import time

from fastapi.testclient import TestClient

from app import search
from app.config import Settings
from main import create_app
from tests.raw_upload import raw

PUMP = "# 세척 절차\n\nSOP-QC-0040에 따라 배관 압력은 0.19 bar로 유지한다.\n"
OTHER = "# 세척 절차\n\nSOP-QC-0041에 따라 배관 압력은 10.19 bar로 유지한다. 세척 절차를 지킨다.\n"
NOTICE = "# 공통 주의\n\n보호구를 착용하고 작업 구역에 들어간다.\n"


def _client(tmp_path, **settings):
    return TestClient(create_app(Settings(runtime_dir=tmp_path / "rt", **settings)))


def _wait(fetch, done) -> dict:
    for _ in range(400):
        body = fetch()
        if done(body):
            return body
        time.sleep(0.05)
    raise AssertionError(f"기다린 상태가 되지 않았습니다: {body}")


def _indexed(client, name: str, text: str) -> str:
    doc = client.post("/api/live/documents", **raw(name, text.encode("utf-8"))).json()
    assert client.post(f"/api/live/documents/{doc['id']}/process", json=None).status_code == 202
    _wait(lambda: client.get(f"/api/live/documents/{doc['id']}/chunks").json(), lambda body: body["state"] == "ready")
    return doc["id"]


def _search(client, query: str) -> dict:
    response = client.get("/api/search", params={"q": query})
    assert response.status_code == 200, response.text
    return response.json()


def test_numbers_codes_and_units_are_whole_terms():
    terms = dict(search.query_terms("SOP-QC-0040 세척 절차 0.19 bar -70 ℃ 40%"))
    assert terms["c_sopqc0040"] and terms["s_0p19"] and terms["q_0p19bar"] and terms["q_n70deg_c"] and terms["q_40pct"]
    assert "세척" in terms and terms["세척"] is False
    other = {term for term, _ in search.terms("10.19 bar SOP-QC-00401")}
    assert not other & {"s_0p19", "q_0p19bar", "u_0p19bar", "c_sopqc0040"}
    assert search.marks("세척 절차를") == ["세척", "절차를", "절차"]


def test_the_chunk_with_the_exact_number_comes_first(tmp_path):
    with _client(tmp_path) as client:
        other = _indexed(client, "다른 배관.md", OTHER)
        pump = _indexed(client, "배관.md", PUMP)
        body = _search(client, "압력 0.19 bar")
        assert body["engine"] == "fts5" and "u_0p19bar" in body["terms"]
        first, second = body["results"][:2]
        assert first["doc_id"] == pump and first["exact"] == first["exact_total"] == 2
        assert second["doc_id"] == other and second["exact"] == 0
        assert first["seq"] and first["name"] == "배관.md" and first["line"] and first["is_stale"] is False
        assert _search(client, "SOP-QC-0041")["results"][0]["doc_id"] == other
        assert _search(client, "세척 절차를 지킨다")["results"][0]["doc_id"] == other


def test_the_same_text_in_several_documents_is_one_result(tmp_path):
    with _client(tmp_path) as client:
        first = _indexed(client, "공통 주의.md", NOTICE)
        copy = _indexed(client, "공통 주의 사본.md", NOTICE)
        moved = _indexed(client, "다른 판.md", NOTICE + "\n")
        _indexed(client, "배관.md", PUMP)
        results = _search(client, "보호구 착용")["results"]
        assert len(results) == 1
        hit = results[0]
        places = {hit["doc_id"], *(same["doc_id"] for same in hit["same"])}
        assert places == {first, copy, moved}
        same_file = {same["doc_id"]: same["same_file"] for same in hit["same"]}
        if hit["doc_id"] == moved:
            assert set(same_file.values()) == {False}
        else:
            assert same_file[moved] is False and same_file[copy if hit["doc_id"] == first else first] is True


def test_results_carry_the_review_badges_of_their_chunk(tmp_path):
    with _client(tmp_path) as client:
        doc_id = _indexed(client, "배관.md", PUMP)
        run_id = client.get(f"/api/live/documents/{doc_id}/runs").json()["runs"][0]["run_id"]
        hit = _search(client, "0.19 bar")["results"][0]
        review = client.post("/api/live/reviews", json={"document_id": doc_id, "run_id": run_id, "line": hit["line"], "note": "압력 틀림"})
        assert review.status_code in (200, 201), review.text
        assert client.patch(f"/api/live/reviews/{review.json()['id']}", json={"status": "wrong"}).status_code == 200
        chunk = _search(client, "0.19 bar")["results"][0]["chunk"]
        assert chunk["qc_counts"]["wrong"] == 1 and "confirmed-wrong" in chunk["flags"]


def test_the_scan_without_fts5_ranks_the_same_way(tmp_path):
    with _client(tmp_path) as client:
        other = _indexed(client, "다른 배관.md", OTHER)
        pump = _indexed(client, "배관.md", PUMP)
        client.app.state.documents.repo.fts = False
        body = _search(client, "압력 0.19 bar")
        assert body["engine"] == "scan"
        assert [hit["doc_id"] for hit in body["results"][:2]] == [pump, other]
        assert client.get("/api/search/status").json()["engine"] == "scan"


def test_status_and_bad_queries(tmp_path):
    with _client(tmp_path) as client:
        _indexed(client, "배관.md", PUMP)
        status = client.get("/api/search/status").json()
        assert status["documents"] == 1 and status["chunks"] >= 1 and status["pending"] == 0 and status["failed"] == 0
        assert client.get("/api/search", params={"q": "  "}).status_code == 400
        assert client.get("/api/search", params={"q": "x", "limit": search.MAX_RESULTS + 1}).status_code == 422
        assert _search(client, "없는말")["results"] == []
        assert _search(client, "!!!")["results"] == []


def test_evaluation_uses_the_embedding_questions(tmp_path):
    with _client(tmp_path) as client:
        other = _indexed(client, "다른 배관.md", OTHER)
        pump = _indexed(client, "배관.md", PUMP)
        questions = [
            {"question": "배관 압력 0.19 bar", "doc_id": pump, "answer": "0.19 bar"},
            {"question": "SOP-QC-0041 압력", "doc_id": other, "answer": "없는 문구"},
            {"question": "예시 질문", "doc_id": "sample:a", "answer": ""},
        ]
        assert client.put("/api/retrieval/questions", json={"questions": questions}).status_code == 200
        body = client.post("/api/search/evaluate").json()
        assert body["total"] == 3 and body["skipped"] == {"no_document": 1, "not_indexed": 0}
        assert body["doc"]["hit@1"] == 1.0 and body["doc"]["hit@5"] == 1.0
        assert body["span_questions"] == 2 and body["phrase_missing"] == 1 and body["span"]["hit@1"] == 0.5
        first = body["questions"][0]
        assert first["doc"]["rank"] == 1 and first["span"]["rank"] == 1 and first["top"]["doc_id"] == pump
        assert body["questions"][1]["phrase_found"] is False and body["by_kind"]
