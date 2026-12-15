"""최신 성공 실행 포인터(documents.latest_success_run_id)와 실행별 결과 키(parse_runs.result_key).

성공은 소유권을 확인하는 같은 트랜잭션에서 결과 이름·실행 이력·포인터를 함께 쓴다. 실행 중·실패·재시작·늦게 끝난 구 실행은 포인터를 바꾸지 못한다.
서버 시작 때 포인터를 결과 파일 이름·성공 이력·실제 파일과 대조해 채우고(시각으로 추측하지 않음), 예전 코드가 쓴 성공도 맞춘다.
확인하지 못한 문서는 전처럼 결과 파일 이름으로 읽는다. 그래서 포인터로 읽은 값과 이름으로 읽은 값이 언제나 같다."""
import sqlite3
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import qc
from app.config import Settings
from app.repository import LATEST_RUN, _NAMED_RUN, DocumentRepository, now
from app.service import Conflict
from main import create_app
from tests.raw_upload import raw

T = now()


def _start(settings: Settings) -> TestClient:
    return TestClient(create_app(settings))


def _upload_and_parse(client, text: str = "첫 판 LOT-1\n") -> tuple[str, str]:
    doc = client.post("/api/live/documents", **raw("메모.txt", text.encode("utf-8"))).json()
    assert client.post(f"/api/live/documents/{doc['id']}/process").status_code == 202
    _wait(client, doc["id"])
    return doc["id"], client.get(f"/api/live/documents/{doc['id']}/runs").json()["runs"][0]["run_id"]


def _wait(client, doc_id: str) -> None:
    for _ in range(300):
        if client.get(f"/api/live/documents/{doc_id}").json()["status"] != "processing":
            return
        time.sleep(0.05)
    raise AssertionError("처리가 끝나지 않았다")


def _pointer(repo: DocumentRepository, doc_id: str) -> str | None:
    with repo.connect() as conn:
        return conn.execute("SELECT latest_success_run_id FROM documents WHERE id=?", (doc_id,)).fetchone()[0]


def _disagreements(repo: DocumentRepository) -> int:
    """포인터로 읽은 최신 실행과 결과 파일 이름으로 읽은 최신 실행이 다른 문서 수."""
    with repo.connect() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM documents d WHERE ({LATEST_RUN}) IS NOT ({_NAMED_RUN})").fetchone()[0]


@pytest.fixture
def settings(tmp_path):
    return Settings(runtime_dir=tmp_path / "rt")


# ---------------------------------------------------------------- 쓰기: 성공만 포인터를 옮긴다

def test_a_success_writes_the_pointer_and_the_run_key_together(settings):
    with _start(settings) as client:
        repo = client.app.state.documents.repo
        doc_id, run_id = _upload_and_parse(client)
        assert _pointer(repo, doc_id) == run_id
        with repo.connect() as conn:
            key = conn.execute("SELECT result_key FROM parse_runs WHERE document_id=? AND run_id=?", (doc_id, run_id)).fetchone()[0]
        assert key == f"{doc_id}-{run_id}.md" and (settings.results / key).is_file()
        result = client.get(f"/api/live/documents/{doc_id}/result").json()
        assert result["run_id"] == run_id and result["is_stale"] is False and "첫 판" in result["markdown"]
        stored = client.get(f"/api/live/documents/{doc_id}/runs/{run_id}").json()
        assert stored["is_latest"] is True and "result_key" not in stored   # 저장 위치는 API로 나가지 않는다


def test_running_failing_and_restarting_keep_the_last_success(settings):
    with _start(settings) as client:
        service = client.app.state.documents
        repo = service.repo
        doc_id, first = _upload_and_parse(client)
        second = uuid4().hex
        assert repo.claim(doc_id, second, "python-text")                      # 재처리 중
        result = service.result(doc_id)
        assert (result["run_id"], result["is_stale"]) == (first, True)
        assert repo.finish(doc_id, second, status="failed", parser="python-text", parser_version=None, result_file=None,
                           error="합성 실패", error_code="parse_failed")
        assert _pointer(repo, doc_id) == first and service.result(doc_id)["is_stale"] is True
        third = uuid4().hex
        assert repo.claim(doc_id, third, "python-text")                       # 처리 중에 서버가 꺼진다
    with _start(settings) as client:
        service = client.app.state.documents
        assert service.get(doc_id)["status"] == "failed"
        result = service.result(doc_id)
        assert (result["run_id"], result["is_stale"], _pointer(service.repo, doc_id)) == (first, True, first)
        assert [run["is_latest"] for run in service.parse_runs(doc_id)] == [1]


def test_a_late_old_run_cannot_move_the_pointer_and_cleans_only_its_own_file(settings):
    with _start(settings) as client:
        service = client.app.state.documents
        repo = service.repo
        doc_id, first = _upload_and_parse(client)
        old, new = uuid4().hex, uuid4().hex
        assert repo.claim(doc_id, old, "python-text")
        repo.recover_interrupted()                                            # old는 중단 처리됨
        assert repo.claim(doc_id, new, "python-text")
        service.process(doc_id, old)                                          # 늦게 끝난 old
        assert _pointer(repo, doc_id) == first and not (settings.results / f"{doc_id}-{old}.md").exists()
        assert (settings.results / f"{doc_id}-{first}.md").is_file()
        service.process(doc_id, new)
        assert _pointer(repo, doc_id) == new and service.result(doc_id)["run_id"] == new


# ---------------------------------------------------------------- 포인터는 그 문서의 성공 실행만

def test_the_pointer_can_only_name_a_successful_run_of_the_same_document(settings):
    with _start(settings) as client:
        repo = client.app.state.documents.repo
        doc_a, run_a = _upload_and_parse(client)
        doc_b, run_b = _upload_and_parse(client, "다른 문서\n")
        with pytest.raises(sqlite3.IntegrityError):
            with repo.connect() as conn:
                conn.execute("UPDATE documents SET latest_success_run_id=? WHERE id=?", (run_b, doc_a))   # 다른 문서의 실행
        with pytest.raises(sqlite3.IntegrityError):
            with repo.connect() as conn:
                conn.execute("UPDATE documents SET latest_success_run_id=? WHERE id=?", (uuid4().hex, doc_a))   # 없는 실행
        with pytest.raises(sqlite3.IntegrityError):
            with repo.connect() as conn:
                conn.execute("INSERT INTO documents (id,name,format,size_bytes,status,created_at,updated_at,source_file,latest_success_run_id) "
                             "VALUES (?,?,?,?,?,?,?,?,?)", (uuid4().hex, "새.txt", "TXT", 1, "uploaded", T, T, "x", run_a))
        assert (_pointer(repo, doc_a), _pointer(repo, doc_b)) == (run_a, run_b)


# ---------------------------------------------------------------- 시작 때 역산: 맞는 행만, 시각으로 추측하지 않는다

def _legacy_doc(conn, results, *, status="completed", runs=(), result_run=None, name=None, files=None) -> str:
    """포인터·결과 키가 없던 때의 문서. runs는 (실행 ID, 완료 시각) 목록."""
    doc_id = uuid4().hex
    result_file = name if name is not None else (f"{doc_id}-{result_run}.md" if result_run else None)
    conn.execute("INSERT INTO documents (id,name,format,size_bytes,status,created_at,updated_at,source_file,result_file,result_parser,"
                 "result_parser_version,result_warnings,seq) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,(SELECT COALESCE(MAX(seq), 0) + 1 FROM documents))",
                 (doc_id, "예전.txt", "TXT", 1, status, T, T, f"{doc_id}.txt", result_file, "python-text", "1", "[]"))
    for run_id, completed in runs:
        conn.execute("INSERT INTO parse_runs (document_id, run_id, completed_at, parser, parser_version, warnings, locations) "
                     "VALUES (?,?,?,?,?,?,?)", (doc_id, run_id, completed, "python-text", "1", "[]", "[]"))
    for run_id in (files if files is not None else [run for run, _ in runs]):
        (results / f"{doc_id}-{run_id}.md").write_text(f"결과 {run_id[:6]}", encoding="utf-8")
    return doc_id


def test_backfill_fills_only_verified_rows_and_counts_the_rest(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    repo = DocumentRepository(tmp_path / "documents.sqlite3")
    repo.initialize()
    r = [uuid4().hex for _ in range(8)]
    with repo.connect() as conn:
        docs = {
            "ok": _legacy_doc(conn, results, runs=[(r[0], "2026-12-01")], result_run=r[0]),
            # 여러 번 성공한 뒤 실패: 결과 이름이 가리키는 r2가 기준이다(시각이 더 늦은 r1을 고르지 않는다)
            "failed_after_two": _legacy_doc(conn, results, status="failed", runs=[(r[1], "2026-12-09"), (r[2], "2026-12-05")], result_run=r[2]),
            "missing_file": _legacy_doc(conn, results, runs=[(r[3], "2026-12-01")], result_run=r[3], files=[]),
            "legacy_name": _legacy_doc(conn, results, runs=[(r[4], "2026-12-01")], name="old-result.md"),
            "foreign_run": _legacy_doc(conn, results, runs=[(r[5], "2026-12-01")], name=f"{uuid4().hex}-{r[5]}.md"),
            "no_run": _legacy_doc(conn, results, runs=[], result_run=r[6], files=[r[6]]),
            "never_parsed": _legacy_doc(conn, results, status="uploaded"),
        }
    counts = repo.reconcile_latest(results)
    assert counts == {"result_keys": 5, "filled": 2, "previous_success": 1, "missing_file": 1, "legacy_name": 1, "foreign_run": 1, "no_run": 1}
    assert _pointer(repo, docs["ok"]) == r[0] and _pointer(repo, docs["failed_after_two"]) == r[2]
    for name in ("missing_file", "legacy_name", "foreign_run", "no_run", "never_parsed"):
        assert _pointer(repo, docs[name]) is None, name
    assert _disagreements(repo) == 0
    again = repo.reconcile_latest(results)                     # 다시 해도 쓰지 않는다(확인 못 한 행만 다시 센다)
    assert not {"result_keys", "filled", "corrected", "cleared"} & set(again)
    (results / f"{docs['missing_file']}-{r[3]}.md").write_text("되찾은 결과", encoding="utf-8")   # 백업에서 되살림
    assert repo.reconcile_latest(results)["filled"] == 1 and _pointer(repo, docs["missing_file"]) == r[3]


def test_unverified_documents_read_exactly_as_before(settings):
    """포인터를 채우지 못한 문서는 결과 파일 이름으로 읽는다: 같은 결과, 같은 409."""
    settings.results.mkdir(parents=True)
    with _start(settings) as client:
        repo = client.app.state.documents.repo
        r = [uuid4().hex for _ in range(3)]
        with repo.connect() as conn:
            missing = _legacy_doc(conn, settings.results, runs=[(r[0], T)], result_run=r[0], files=[])
            legacy = _legacy_doc(conn, settings.results, runs=[(r[1], T)], name="old-result.md")
            foreign = _legacy_doc(conn, settings.results, runs=[(r[2], T)], name=f"{uuid4().hex}-{r[2]}.md")
    with _start(settings) as client:   # 다시 켜면 역산한다
        service = client.app.state.documents
        with pytest.raises(Conflict, match="결과 파일을 찾을 수 없습니다"):
            service.result(missing)
        for doc_id in (legacy, foreign):
            with pytest.raises(Conflict, match="저장된 결과를 확인할 수 없습니다"):
                service.result(doc_id)
        assert [run["is_latest"] for run in service.parse_runs(missing)] == [1]
        assert [run["is_latest"] for run in service.parse_runs(legacy)] == [0]
        assert _disagreements(service.repo) == 0


# ---------------------------------------------------------------- 예전 실행 파일로 잠시 돌아갔다가 다시 올라온 경우

def _old_writer_success(repo: DocumentRepository, results, doc_id: str, *, write_file: bool = True) -> str:
    """포인터를 모르는 예전 코드의 성공 기록: 결과 이름과 실행 이력만 쓴다."""
    run_id = uuid4().hex
    assert repo.claim(doc_id, run_id, "python-text")
    if write_file:
        (results / f"{doc_id}-{run_id}.md").write_text("예전 코드가 만든 결과", encoding="utf-8")
    with repo.connect() as conn:
        assert conn.execute("UPDATE documents SET status='completed', updated_at=?, result_file=?, run_id=NULL WHERE id=? AND run_id=?",
                            (T, f"{doc_id}-{run_id}.md", doc_id, run_id)).rowcount
        conn.execute("INSERT INTO parse_runs (document_id, run_id, completed_at, parser, parser_version, warnings, locations) "
                     "VALUES (?,?,?,?,?,?,?)", (doc_id, run_id, "2026-12-11", "python-text", "1", "[]", "[]"))
    return run_id


def test_a_success_written_by_the_old_code_is_adopted_on_the_next_start(settings):
    with _start(settings) as client:
        doc_id, first = _upload_and_parse(client)
        kept_id, kept_first = _upload_and_parse(client, "둘째 문서\n")
        repo = client.app.state.documents.repo
    old_run = _old_writer_success(repo, settings.results, doc_id)          # 예전 코드로 돌아가 다시 파싱
    lost_run = _old_writer_success(repo, settings.results, kept_id, write_file=False)
    assert _pointer(repo, doc_id) == first and _disagreements(repo) == 2
    with _start(settings) as client:                                      # 새 코드로 다시 올라옴
        service = client.app.state.documents
        assert _pointer(service.repo, doc_id) == old_run and service.result(doc_id)["markdown"] == "예전 코드가 만든 결과"
        assert _pointer(service.repo, kept_id) is None                    # 결과 파일이 없는 성공: 포인터를 비우고 이름으로 읽는다
        with pytest.raises(Conflict, match="결과 파일을 찾을 수 없습니다"):
            service.result(kept_id)
        assert lost_run != kept_first and _disagreements(service.repo) == 0
        with service.repo.connect() as conn:
            assert conn.execute("SELECT result_key FROM parse_runs WHERE run_id=?", (old_run,)).fetchone()[0] == f"{doc_id}-{old_run}.md"


def test_the_qc_ledger_and_reviews_follow_the_same_latest_run(settings):
    """원장·검수 요청이 붙는 최신 실행: 목록 판정·검수 요청의 is_latest_run·다시 대조 대상이 포인터와 같은 실행을 본다."""
    with _start(settings) as client:
        service = client.app.state.documents
        doc_id, first = _upload_and_parse(client)
        review = client.post("/api/live/reviews", json={"document_id": doc_id, "line": 1, "note": "첫 판 확인"}).json()
        assert review["run_id"] == first and review["is_latest_run"] is True
        assert client.post(f"/api/live/documents/{doc_id}/process").status_code == 202
        _wait(client, doc_id)
        second = service.parse_runs(doc_id)[0]["run_id"]
        assert second != first and _pointer(service.repo, doc_id) == second
        assert [item["is_latest_run"] for item in client.get("/api/live/reviews", params={"doc": doc_id}).json()["reviews"]] == [False]
        overview = service.repo.qc_overview_for(qc.rule_key(), [doc_id])[0]
        assert overview["reviews"] == {} and overview["qc_state"] == "done"         # 첫 판의 검수 요청은 지금 결과의 것이 아니다
        assert service.repo.qc_needed("바뀐 규칙") == [(doc_id, second, True)]      # 다시 대조할 실행도 지금 결과, 이전 원장이 있음
