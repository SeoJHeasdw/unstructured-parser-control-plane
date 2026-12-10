"""원본 글자를 실행 기준으로 읽는다(E4). 검수 화면·작업 도구가 고른 실행을 만든 조건(파싱 설정)으로 원본을 찾고,
응답마다 어떤 조건으로 읽었는지(basis)를 준다. run을 주지 않은 호출(문서 기본 보기, 추천 기본값)은 전과 같다."""
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from main import create_app
from tests.test_parse_policy import _parse, _word_with_hidden_changes_and_comment


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as test_client:
        yield test_client


def _source(client, doc_id: str, run: str | None = None, **params):
    return client.get(f"/api/live/documents/{doc_id}/source-text", params={**params, **({"run": run} if run else {})})


def _hits(client, doc_id: str, text: str, run: str | None = None) -> int:
    response = _source(client, doc_id, run, find=text)
    assert response.status_code == 200, response.text
    return response.json()["total"]


def _reprocess(client, doc_id: str, options: dict) -> str:
    assert client.post(f"/api/live/documents/{doc_id}/process", json=options).status_code == 202
    for _ in range(300):
        if client.get(f"/api/live/documents/{doc_id}").json()["status"] != "processing":
            break
        time.sleep(0.05)
    return client.get(f"/api/live/documents/{doc_id}/runs").json()["runs"][0]["run_id"]


@pytest.fixture
def word_runs(client):
    """같은 Word 문서: A는 변경 전 글(original), B는 최종본(final)."""
    pytest.importorskip("docling.document_converter")
    stored, report = _parse(client, "검토본.docx", _word_with_hidden_changes_and_comment(), {"docx_changes": "original"})
    assert "OLD-DEL-8" in stored["markdown"] and "NEW-INS-9" not in stored["markdown"]
    run_b = _reprocess(client, report["id"], {"docx_changes": "final"})
    return report["id"], report["run_id"], run_b


def test_e4_each_run_finds_its_own_edit_state_and_the_document_view_is_unchanged(client, word_runs):
    doc_id, run_a, run_b = word_runs
    assert (_hits(client, doc_id, "OLD-DEL-8"), _hits(client, doc_id, "NEW-INS-9")) == (0, 1)   # 문서 기본 보기: 추천 기본값(최종본)
    for _ in range(2):   # 번갈아 물어도 다른 실행의 원본 글자가 섞이지 않는다(원본 글자 캐시)
        assert (_hits(client, doc_id, "OLD-DEL-8", run_a), _hits(client, doc_id, "NEW-INS-9", run_a)) == (1, 0)
        assert (_hits(client, doc_id, "OLD-DEL-8", run_b), _hits(client, doc_id, "NEW-INS-9", run_b)) == (0, 1)
    assert (_hits(client, doc_id, "OLD-DEL-8"), _hits(client, doc_id, "NEW-INS-9")) == (0, 1)


def test_every_source_text_response_names_its_basis(client, word_runs):
    doc_id, run_a, _ = word_runs
    index = _source(client, doc_id, run_a).json()
    basis = index["basis"]
    assert basis["run_id"] == run_a and basis["policies"]["docx_changes"] == "original" and basis["legacy"] == []
    unit = _source(client, doc_id, run_a, unit=index["units"][0]["key"]).json()
    assert unit["basis"] == basis and any("OLD-DEL-8" in line["text"] for line in unit["unit"]["lines"])
    assert _source(client, doc_id, run_a, find="OLD").json()["basis"] == basis
    document = _source(client, doc_id).json()["basis"]
    assert document["run_id"] is None and document["policies"]["docx_changes"] == "final" and document["legacy"] == []


def test_a_run_from_before_the_settings_is_read_with_the_legacy_behaviour_and_says_so(client, word_runs):
    doc_id, run_a, _ = word_runs
    with client.app.state.documents.repo.connect() as conn:   # 파싱 설정을 기록하기 전 실행처럼
        conn.execute("UPDATE parse_runs SET evidence=NULL WHERE run_id=?", (run_a,))
    basis = _source(client, doc_id, run_a).json()["basis"]
    assert basis["policies"]["docx_changes"] == "final" and "docx_changes" in basis["legacy"]
    assert (_hits(client, doc_id, "OLD-DEL-8", run_a), _hits(client, doc_id, "NEW-INS-9", run_a)) == (0, 1)


def test_an_unknown_or_foreign_run_is_not_found(client, word_runs):
    doc_id, run_a, _ = word_runs
    _, other = _parse(client, "메모.txt", "다른 문서".encode("utf-8"))
    other_run = other["run_id"]
    for run in ("0" * 32, other_run, "not-a-run"):
        for params in ({}, {"find": "OLD"}, {"unit": "body"}):
            response = _source(client, doc_id, run, **params)
            assert response.status_code == 404 and "실행" in response.json()["detail"], (run, params, response.text)
    assert _source(client, "f" * 32, run_a).status_code == 404


def test_text_runs_read_with_their_recorded_encoding(client):
    """CSV: 실행에 기록된 인코딩·구분자로 원본을 읽는다(문서 기본 보기는 추정값)."""
    data = "항목;값\n온도;-70\n".encode("cp949")
    stored, report = _parse(client, "표.csv", data, {"csv_delimiter": ";", "encoding": "cp949"})
    basis = _source(client, report["id"], report["run_id"]).json()["basis"]
    assert basis["run_id"] == report["run_id"] and basis["encoding"] == "cp949" and basis["delimiter"] == ";"
    assert _hits(client, report["id"], "온도", report["run_id"]) == 1
