"""맡겨 두고 자리를 비우는 처리: 서버를 다시 켜도, 파서가 죽거나 멈춰도, 게이트웨이가 잠시 끊겨도 남은 파일은 계속 처리한다."""
import io
import os
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import ocr_model
from app.adapters.base import ParsedDocument, ParserError
from app.agent.client import ServerDown
from app.agent.ops import Ops
from app.agent.runner import ServiceApi
from app.config import Settings
from app.parse_worker import Crashed, ParseProcess, Stalled
from main import create_app
from tests.raw_upload import raw


def upload(client, name, content):
    return client.post("/api/live/documents", **raw(name, content)).json()["id"]


def wait_status(client, doc_id, status, seconds=30):
    deadline = time.monotonic() + seconds
    while True:
        doc = client.get(f"/api/live/documents/{doc_id}").json()
        if doc["status"] == status or time.monotonic() > deadline:
            assert doc["status"] == status, doc
            return doc
        time.sleep(0.05)


def history(client, doc_id):
    return " / ".join(event["message"] for event in client.get(f"/api/live/documents/{doc_id}/history").json()["history"])


def abandon(tmp_path, crashes_before=0):
    """처리 중에 죽은 서버가 남긴 상태: 대기열의 작업이 '처리 중'으로 남아 있다."""
    settings = Settings(runtime_dir=tmp_path)
    with TestClient(create_app(settings)) as client:
        doc_id = upload(client, "one.txt", b"example")
        service = client.app.state.documents
        service._stopping.set()
        service._wake.set()
        for worker in service._workers:
            worker.join(timeout=10)
        service.begin(doc_id, queue=True)
        assert service.repo.next_job(time.time())["document_id"] == doc_id
        with service.repo.connect() as conn:
            conn.execute("UPDATE parse_jobs SET crashes=?", (crashes_before,))
    return settings, doc_id


def test_a_document_in_progress_when_the_server_died_is_parsed_after_restart(tmp_path):
    settings, doc_id = abandon(tmp_path)
    with TestClient(create_app(settings)) as client:
        wait_status(client, doc_id, "completed")


def test_a_document_that_killed_the_server_twice_is_left_behind(tmp_path):
    settings, doc_id = abandon(tmp_path, crashes_before=1)
    with TestClient(create_app(settings)) as client:
        doc = wait_status(client, doc_id, "failed")
        assert doc["error_code"] == "worker_crashed"
        other = upload(client, "two.txt", b"next")
        client.post(f"/api/live/documents/{other}/process")
        wait_status(client, other, "completed")


def test_parsing_runs_in_a_separate_process(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path, isolate_parser=True))) as client:
        service = client.app.state.documents
        service.parsers.parse = lambda *_: pytest.fail("서버 프로세스에서 파싱했다")
        ids = [upload(client, "a.txt", "교정 주기는 12개월\n".encode()), upload(client, "b.csv", b"name,value\nA,1\n")]
        for doc_id in ids:
            client.post(f"/api/live/documents/{doc_id}/process")
        for doc_id in ids:
            wait_status(client, doc_id, "completed", 90)
        assert client.get(f"/api/live/documents/{ids[0]}/result").json()["markdown"] == "교정 주기는 12개월\n"
        deadline = time.monotonic() + 30
        while client.get("/api/live/documents", params={"limit": 5}).json()["documents"][0]["qc"]["state"] == "pending":
            assert time.monotonic() < deadline
            time.sleep(0.1)


def test_the_parser_process_uses_the_ocr_connection_and_reports_each_call(tmp_path, monkeypatch):
    """화면에서 저장한 OCR 연결(여기서는 환경변수)을 파서 프로세스도 읽고, 호출마다 살아 있다고 알린다."""
    from tests.fake_ocr import FakeOcr
    from tests.pdf_fixtures import raster_pdf
    from app.run_plan import policy_store, resolve

    fake = FakeOcr(lambda prompt, png: "PRESSURE 17 bar")
    fake.env(monkeypatch)
    settings = Settings(runtime_dir=tmp_path)
    source = tmp_path / "scan.pdf"
    source.write_bytes(raster_pdf())
    plan = resolve("PDF", None, policy_store(settings))
    worker = ParseProcess(settings, 60)
    try:
        done, transient = worker.call(("convert", source, "PDF", plan.options, plan.policies, tmp_path / "out.md"), threading.Event())
    finally:
        worker.close()
        fake.close()
    assert "PRESSURE 17 bar" in (tmp_path / "out.md").read_text(encoding="utf-8")
    assert done.ocr_enabled and not transient and fake.requests


def _die(conn, settings):
    conn.recv()
    os._exit(1)


def _hang(conn, settings):
    conn.recv()
    time.sleep(60)


@pytest.mark.parametrize("target, stall, error", [(_die, 60, Crashed), (_hang, 1, Stalled)])
def test_a_dead_or_stuck_parser_process_is_reported(tmp_path, target, stall, error):
    worker = ParseProcess(Settings(runtime_dir=tmp_path), stall, target=target)
    try:
        with pytest.raises(error):
            worker.call(("convert",), threading.Event())
        assert worker._process is None  # 다음 문서는 새 프로세스로 한다
    finally:
        worker.close()


class Dying:
    """'bad' 문서를 만나면 죽는 파서 프로세스."""

    def __init__(self, service):
        self.service, self.seen = service, []

    def call(self, task, stopping):
        if task[0] == "assess":
            return ("done", {"spots": [], "spots_total": 0, "reasons": []}), False
        self.seen.append(task[1].read_bytes())
        if task[1].read_bytes() == b"bad":
            raise Crashed()
        target = task[5]
        with open(target, "w", encoding="utf-8") as output:
            return self.service.engine.convert(task[1], task[2], task[3], task[4], output), False

    def close(self):
        pass


def test_a_file_that_kills_the_parser_is_retried_once_after_the_others(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as client:
        service = client.app.state.documents
        fake = Dying(service)
        service._processes = [fake]
        gate = threading.Event()
        original = service.process
        service.process = lambda *args: (gate.wait(10), original(*args))
        ids = [upload(client, f"{name}.txt", name.encode()) for name in ("bad", "good", "fine")]
        for doc_id in ids:
            client.post(f"/api/live/documents/{doc_id}/process")
        gate.set()
        assert wait_status(client, ids[0], "failed")["error_code"] == "worker_crashed"
        for doc_id in ids[1:]:
            wait_status(client, doc_id, "completed")
        assert fake.seen == [b"bad", b"good", b"fine", b"bad"]


def _gateway_down(service, monkeypatch):
    def parse(*_):
        ocr_model.transient_failures += 1
        raise ParserError("OCR 모델 호출에 실패했습니다(HTTP 503).")
    monkeypatch.setattr(service.parsers, "parse", parse)


def test_unattended_work_waits_for_the_gateway_but_an_interactive_request_fails_now(tmp_path, monkeypatch):
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as client:
        service = client.app.state.documents
        _gateway_down(service, monkeypatch)
        watched = upload(client, "a.txt", b"a")
        client.post(f"/api/live/documents/{watched}/process")
        wait_status(client, watched, "failed")

        left = upload(client, "b.txt", b"b")
        service.enqueue(left, unattended=True)
        deadline = time.monotonic() + 10
        while "1분 뒤" not in history(client, left):
            assert time.monotonic() < deadline
            time.sleep(0.05)
        assert client.get(f"/api/live/documents/{left}").json()["status"] == "processing"
        # 게이트웨이가 돌아오고 미룬 시각이 되면 끝낸다.
        monkeypatch.setattr(service.parsers, "parse", lambda *_: ParsedDocument("ok", "python-text", "test"))
        with service.repo.connect() as conn:
            conn.execute("UPDATE parse_jobs SET not_before=0")
        service._wake.set()
        wait_status(client, left, "completed")


def test_the_console_server_finishes_a_batch_after_the_agent_tool_is_gone(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    docs.mkdir()
    for index in range(30):
        (docs / f"{index:02}.txt").write_text(f"문서 {index}", encoding="utf-8")
    runtime = tmp_path / "runtime"
    monkeypatch.setattr("app.agent.ops.BACKGROUND_OVER", 10)
    monkeypatch.setattr("app.agent.ops.LARGE_BATCH", 10)
    with TestClient(create_app(Settings(runtime_dir=runtime, batch_runner=True))) as client:
        class Http:
            base = "http://127.0.0.1:8000"
            fixed = True

            def get(self, path, **params):
                return client.get(path, params={k: v for k, v in params.items() if v is not None}).json()

            def post(self, path, payload=None, timeout=None):
                return client.post(path, json=payload or {}).json()

        agent = Ops(runtime, api=Http(), roots=[docs], wait_seconds=0)
        assert agent.server_runs_batches()
        first = agent.parse(str(docs))
        assert "OpenCode를 닫거나 퇴근해도 계속됩니다" in first and "여기서 멈추세요" in first
        assert agent._pump_thread is None  # 등록은 서버가 한다
        agent.close()
        deadline = time.monotonic() + 30
        while "끝 — 30건" not in (text := Ops(runtime, api=Http(), roots=[docs], wait_seconds=0).wait("B1")):
            assert time.monotonic() < deadline, text
            time.sleep(0.2)
        assert "경고 없음 30" in text


def test_the_console_server_runs_the_folder_ledger_for_the_agent(tmp_path, monkeypatch):
    docs = tmp_path / "SYS_A"
    docs.mkdir()
    for index in range(30):
        (docs / f"{index:02}.txt").write_text(f"문서 {index}", encoding="utf-8")
    runtime = tmp_path / "runtime"
    monkeypatch.setenv("DOCOPS_AGENT_ROOTS", str(tmp_path))
    monkeypatch.setattr("app.agent.ops.BACKGROUND_OVER", 10)
    monkeypatch.setattr("app.agent.ops.LARGE_BATCH", 10)
    with TestClient(create_app(Settings(runtime_dir=runtime, batch_runner=True))) as client:
        class Http:
            base = "http://127.0.0.1:8000"
            fixed = True

            def get(self, path, **params):
                return client.get(path, params={k: v for k, v in params.items() if v is not None}).json()

            def post(self, path, payload=None, timeout=None):
                return client.post(path, json=payload or {}).json()

        agent = Ops(runtime, api=Http(), roots=[tmp_path], wait_seconds=0)
        agent.parse(str(docs))
        agent.close()
        deadline = time.monotonic() + 30
        while "끝 — 30건" not in (text := Ops(runtime, api=Http(), roots=[tmp_path], wait_seconds=0).wait("B1")):
            assert time.monotonic() < deadline, text
            time.sleep(0.2)
        assert "원천 장부: 'SYS_A' 비교 #1 — 추가 30" in text and "경고 없음 30" in text
        assert client.get("/api/live/sources").json()["sources"][0]["present"] == 30


def _batch(tmp_path, names):
    docs = tmp_path / "docs"
    docs.mkdir()
    for name in names:
        (docs / name).write_text(name, encoding="utf-8")
    settings = Settings(runtime_dir=tmp_path / "runtime")
    app = create_app(settings)
    return docs, settings, app


def _save_batch(ops, docs, names):
    items = [{"path": str(docs / name), "doc": None, "state": "file", "note": ""} for name in names]
    ops.store.save("batches", {"next": 2, "items": [{"n": 1, "target": "x", "reparse": False, "started": "", "finished": None,
                                                      "roots": [str(docs)], "skips": {}, "error": "", "items": items}]})


def test_a_lost_response_is_sent_again_without_a_second_document(tmp_path):
    docs, settings, app = _batch(tmp_path, ["a.txt"])
    with TestClient(app) as client:
        service = client.app.state.documents
        lost = []

        class Flaky(ServiceApi):
            def upload(self, path, name):
                doc = super().upload(path, name)
                if not lost:
                    lost.append(doc)
                    raise ServerDown("응답이 끊겼습니다.")
                return doc

        ops = Ops(settings.runtime_dir, api=Flaky(service), roots=[docs], server=True)
        _save_batch(ops, docs, ["a.txt"])
        ops.pump_once()
        ops.pump_once()
        item = ops.store.load("batches", {})["items"][0]["items"][0]
        assert (item["doc"], item["state"]) == (lost[0]["id"], "queued")
        assert len(service.repo.list_all()) == 1


def test_registration_pauses_while_the_disk_is_nearly_full(tmp_path, monkeypatch):
    docs, settings, app = _batch(tmp_path, ["a.txt"])
    with TestClient(app) as client:
        ops = Ops(settings.runtime_dir, api=ServiceApi(client.app.state.documents), roots=[docs], server=True)
        _save_batch(ops, docs, ["a.txt"])
        monkeypatch.setattr("app.agent.ops.shutil.disk_usage", lambda path: SimpleNamespace(free=10))
        assert ops.pump_once() == 60
        batch = ops.store.load("batches", {})["items"][0]
        assert batch["items"][0]["state"] == "file" and "남은 공간" in batch["error"]
        monkeypatch.setattr("app.agent.ops.shutil.disk_usage", lambda path: SimpleNamespace(free=10**12))
        ops.pump_once()
        batch = ops.store.load("batches", {})["items"][0]
        assert batch["items"][0]["state"] == "queued" and not batch["error"]


def test_a_very_long_document_is_still_chunked_for_search():
    from app import chunk_index
    from app.chunking import MAX_SOURCE_CHARS, ChunkingError, Source
    text = "\n\n".join(f"문단 {i} 점검 결과는 정상이다." for i in range(30_000))
    assert len(text) > MAX_SOURCE_CHARS
    assert len(chunk_index.build(text, [], chunk_index.DEFAULT_STRATEGY)) > 100
    with pytest.raises(ChunkingError):
        Source(text)  # 비교 화면의 상한은 그대로다
