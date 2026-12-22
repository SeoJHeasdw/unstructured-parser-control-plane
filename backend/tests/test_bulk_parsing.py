"""문서 수만 건을 맡길 때의 속도: 문서를 함께 파싱하고, 같은 그림을 다시 묻지 않고, 그림 하나의 실패가 문서와 대기열을 붙잡지 않는다."""
import io
import multiprocessing
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app import capacity, ocr_model
from app.adapters.base import ParserError
from app.adapters.ocr import ModelOcr, PictureUnread
from app.adapters.pdf_text import parse_pdf_text
from app.config import Settings
from app.ocr_model import OcrConnection, OcrError, recognize
from app.ocr_slots import slot
from app.repository import DocumentRepository
from main import create_app
from tests import edge_case_files as files
from tests.fake_ocr import FakeOcr, answer
from tests.pdf_fixtures import raster_pdf, sliced_picture_pdf
from tests.raw_upload import raw

pytest.importorskip("PIL.Image")


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr("app.ocr_model.time.sleep", lambda _: None)


def _wait(client, doc_id, seconds=30):
    deadline = time.monotonic() + seconds
    while (doc := client.get(f"/api/live/documents/{doc_id}").json())["status"] == "processing":
        assert time.monotonic() < deadline, doc
        time.sleep(0.05)
    return doc


def _upload(client, name, data):
    return client.post("/api/live/documents", **raw(name, data)).json()["id"]


# ---------------------------------------------------------------- 함께 파싱하기

class Together:
    """다른 문서가 함께 들어올 때까지 기다리는 파서 프로세스."""

    def __init__(self, engine, barrier):
        self.engine, self.barrier = engine, barrier

    def call(self, task, stopping):
        if task[0] == "assess":
            return ("done", {"spots": [], "spots_total": 0, "reasons": []}), ""
        self.barrier.wait(10)
        with open(task[5], "w", encoding="utf-8") as output:
            return self.engine.convert(*task[1:5], output), ""

    def close(self):
        pass


def test_documents_are_parsed_side_by_side(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path, isolate_parser=True, parse_workers=3))) as client:
        service = client.app.state.documents
        barrier = threading.Barrier(3)
        service._processes[:] = [Together(service.engine, barrier) for _ in range(3)]
        ids = [_upload(client, f"{n}.txt", f"문서 {n}".encode()) for n in range(6)]
        for doc_id in ids:
            client.post(f"/api/live/documents/{doc_id}/process")
        assert [_wait(client, doc_id)["status"] for doc_id in ids] == ["completed"] * 6


def test_more_documents_run_together_when_the_gateway_takes_more_requests(tmp_path, monkeypatch):
    """OCR 답을 기다리는 문서는 코어를 쓰지 않는다. 동시 호출 수를 넘겨 함께 돌리지는 않고, 설정을 바꾸면 바로 따른다."""
    with TestClient(create_app(Settings(runtime_dir=tmp_path, isolate_parser=True, parse_workers=1, waiting_workers=3))) as client:
        service = client.app.state.documents
        assert len(service._processes) == len(service._workers) == 3 and len(service._checkers) == 1
        assert [service._open_slot(at) for at in range(3)] == [True, False, False]  # OCR 모델이 없다
        saved = {"label": "OCR", "base_url": "http://127.0.0.1:9/v1", "model_id": "m", "model_kind": "general"}
        client.put("/api/models/ocr", json={**saved, "concurrency": 2})
        assert [service._open_slot(at) for at in range(3)] == [True, True, False]
        client.put("/api/models/ocr", json={**saved, "concurrency": 8})
        barrier = threading.Barrier(3)
        service._processes[:] = [Together(service.engine, barrier) for _ in range(3)]
        ids = [_upload(client, f"{n}.txt", f"문서 {n}".encode()) for n in range(3)]
        for doc_id in ids:
            client.post(f"/api/live/documents/{doc_id}/process")
        assert [_wait(client, doc_id)["status"] for doc_id in ids] == ["completed"] * 3


def _queue(tmp_path, sizes):
    repo = DocumentRepository(tmp_path / "documents.sqlite3")
    repo.initialize()
    for index, (fmt, size) in enumerate(sizes):
        repo.create(f"d{index}", f"{index}.{fmt.lower()}", fmt, size, f"d{index}")
        repo.claim(f"d{index}", f"r{index}", "docling", "{}")
    return repo


def test_two_workers_never_take_the_same_document(tmp_path):
    repo = _queue(tmp_path, [("TXT", 10)] * 40)
    taken, start = [], threading.Barrier(4)

    def work():
        start.wait(5)
        while job := repo.next_job(time.time()):
            taken.append(job["run_id"])

    threads = [threading.Thread(target=work) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert sorted(taken) == sorted(f"r{n}" for n in range(40))


def test_only_one_memory_heavy_document_runs_at_a_time(tmp_path):
    big = capacity.HEAVY_WORKBOOK_BYTES
    repo = _queue(tmp_path, [("XLSX", big), ("XLSX", big), ("PDF", big), ("PDF", capacity.HEAVY_BYTES)])
    assert [repo.next_job(time.time())["run_id"] for _ in range(2)] == ["r0", "r2"]  # 뒤의 가벼운 문서가 먼저 간다
    assert repo.next_job(time.time()) is None
    repo.drop_job("r0")
    assert repo.next_job(time.time())["run_id"] == "r1"
    repo.drop_job("r1")
    repo.defer_job("r2", 0, crashed=True, message="다시")
    assert repo.next_job(time.time())["run_id"] == "r2"  # 파서를 죽인 문서도 다른 큰 문서와 겹치지 않는다
    assert repo.next_job(time.time()) is None


@pytest.mark.parametrize("cores, memory, models, expected", [(8, 16, False, 4), (4, 16, False, 2), (8, 8, False, 2), (8, 6, False, 1), (16, 64, False, 4), (8, 16, True, 3)])
def test_the_number_of_parsers_follows_cores_and_memory(monkeypatch, cores, memory, models, expected):
    monkeypatch.setattr(capacity.os, "cpu_count", lambda: cores)
    monkeypatch.setattr(capacity, "total_memory", lambda: memory * capacity.GIB)
    assert capacity.parse_workers("", pdf_models=models) == expected
    assert capacity.parse_workers("6", pdf_models=models) == capacity.waiting_workers("6", pdf_models=models) == 6


@pytest.mark.parametrize("cores, memory, models, expected", [(8, 16, False, 8), (4, 16, False, 8), (8, 8, False, 2), (8, 6, False, 1), (16, 64, False, 8), (8, 16, True, 3)])
def test_documents_waiting_for_the_model_are_limited_by_memory(monkeypatch, cores, memory, models, expected):
    monkeypatch.setattr(capacity.os, "cpu_count", lambda: cores)
    monkeypatch.setattr(capacity, "total_memory", lambda: memory * capacity.GIB)
    assert capacity.waiting_workers("", pdf_models=models) == expected >= capacity.parse_workers("", pdf_models=models)


# ---------------------------------------------------------------- 프로세스 사이의 동시 호출 수

def _hold(folder, width, seconds, spans):
    def one():
        with slot(folder, width):
            started = time.time()
            time.sleep(seconds)
            spans.put((started, time.time()))
    threads = [threading.Thread(target=one) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def _take_and_die(folder, ready):
    with slot(folder, 1):
        ready.set()
        time.sleep(0.2)
        os._exit(1)


def test_parser_processes_share_the_gateway_limit(tmp_path):
    context = multiprocessing.get_context("spawn")
    spans = context.Queue()
    workers = [context.Process(target=_hold, args=(tmp_path / "work", 2, 0.15, spans)) for _ in range(3)]
    for worker in workers:
        worker.start()
    found = [spans.get(timeout=30) for _ in range(9)]
    for worker in workers:
        worker.join(10)
    assert max(sum(start <= at < end for start, end in found) for at, _ in found) == 2


def test_a_dead_parser_gives_its_place_back(tmp_path):
    context = multiprocessing.get_context("spawn")
    ready = context.Event()
    worker = context.Process(target=_take_and_die, args=(tmp_path / "work", ready))
    worker.start()
    assert ready.wait(20)
    started = time.monotonic()
    with slot(tmp_path / "work", 1):
        assert time.monotonic() - started < 10
    worker.join(10)


# ---------------------------------------------------------------- 같은 그림은 다시 묻지 않기

def test_the_same_picture_in_another_document_is_not_asked_again(tmp_path, monkeypatch):
    fake = FakeOcr(lambda prompt, png: f"도장 {len(fake.requests)}")
    fake.env(monkeypatch)
    try:
        with TestClient(create_app(Settings(runtime_dir=tmp_path))) as client:
            service = client.app.state.documents
            first, second = _upload(client, "가.png", files.png(40, 30)), _upload(client, "나.png", files.png(40, 30))
            for doc_id in (first, second):
                service.enqueue(doc_id, unattended=True)
                assert _wait(client, doc_id)["status"] == "completed"
            text = lambda doc_id: client.get(f"/api/live/documents/{doc_id}/result").json()["markdown"]
            assert len(fake.requests) == 1 and text(first) == text(second) == "도장 1"
            service.enqueue(second, unattended=True)  # 폴더 전체를 다시 파싱하는 묶음
            _wait(client, second)
            assert len(fake.requests) == 1
            client.post(f"/api/live/documents/{second}/process")  # 사람이 결과를 보고 다시 누른 처리
            _wait(client, second)
            assert len(fake.requests) == 2 and text(second) == "도장 2"
            monkeypatch.setenv("OCR_MODEL", "other-model")
            service.enqueue(first, unattended=True)
            _wait(client, first)
            assert len(fake.requests) == 3 and text(first) == "도장 3"
    finally:
        fake.close()


def test_a_reading_cut_at_the_output_limit_is_asked_again(tmp_path, monkeypatch):
    fake = FakeOcr(lambda prompt, png: answer("앞부분", "length"))
    fake.env(monkeypatch)
    try:
        for _ in range(2):
            assert ModelOcr(Settings(tmp_path)).read(_picture()).truncated
        assert len(fake.requests) == 2
        monkeypatch.setattr(fake, "reply", lambda prompt, png: "끝까지")
        assert [ModelOcr(Settings(tmp_path, ocr_reuse=False)).read(_picture()).text for _ in range(2)] == ["끝까지"] * 2
        assert len(fake.requests) == 4
    finally:
        fake.close()


def _picture(width=40):
    from PIL import Image
    return Image.open(io.BytesIO(files.png(width, 30)))


def test_a_pdf_page_read_before_is_counted_but_not_sent(tmp_path, monkeypatch):
    fake = FakeOcr(lambda prompt, png: "PRESSURE 17 bar")
    fake.env(monkeypatch)
    path = tmp_path / "scan.pdf"
    path.write_bytes(raster_pdf())
    try:
        timings = [parse_pdf_text(path, Settings(tmp_path)).evidence["ocr_timing"] for _ in range(2)]
    finally:
        fake.close()
    assert timings[0]["calls"] == 1 and "reused" not in timings[0] and timings[1] == {"calls": 0, "reused": 1}
    from app.repository import ocr_counts
    assert [ocr_counts({"ocr_timing": timing})["ocr_calls"] for timing in timings] == [1, 1]


# ---------------------------------------------------------------- 그림 하나의 실패

def _broken_picture(prompt, png):
    from PIL import Image
    return (504, {"error": "upstream timeout"}) if Image.open(io.BytesIO(png)).size[0] > 600 else "연결 확인"


def test_one_unreadable_picture_does_not_fail_a_pdf_that_has_text(tmp_path, monkeypatch, quick):
    from app.notices import codes_of
    fake = FakeOcr(_broken_picture)
    fake.env(monkeypatch)
    path = tmp_path / "sop.pdf"
    path.write_bytes(sliced_picture_pdf(1, text="SOP-104 limit 12.5 mg/mL"))
    try:
        parsed = parse_pdf_text(path, Settings(tmp_path))
    finally:
        fake.close()
    assert "SOP-104 limit 12.5 mg/mL" in parsed.markdown
    assert "ocr-fail" in codes_of(parsed.warnings) and any("HTTP 504" in w and ": 1 " in w for w in parsed.warnings)


def test_a_gateway_that_is_down_still_fails_the_document_without_asking_every_page(tmp_path, monkeypatch, quick):
    pdfium = pytest.importorskip("pypdfium2")
    fake = FakeOcr(lambda prompt, png: (503, {"error": "down"}))
    fake.env(monkeypatch)
    monkeypatch.setenv("OCR_CONCURRENCY", "2")
    path = tmp_path / "scan.pdf"
    with pdfium.PdfDocument.new() as pdf:
        for number in range(30):
            with pdfium.PdfDocument(raster_pdf(f"PAGE {number}")) as page:
                pdf.import_pages(page)
        pdf.save(path)
    try:
        with pytest.raises(ParserError, match="HTTP 503") as caught:
            parse_pdf_text(path, Settings(tmp_path))
    finally:
        fake.close()
    assert not isinstance(caught.value, PictureUnread) and len(fake.requests) < 15


def test_a_picture_that_keeps_failing_delays_its_document_only_once(tmp_path, monkeypatch, quick):
    fake = FakeOcr(_broken_picture)
    fake.env(monkeypatch)
    try:
        with TestClient(create_app(Settings(runtime_dir=tmp_path))) as client:
            service = client.app.state.documents
            doc_id = _upload(client, "sop.pdf", sliced_picture_pdf(1, text="SOP-104 limit 12.5 mg/mL"))
            service.enqueue(doc_id, unattended=True)
            messages = lambda: " / ".join(e["message"] for e in client.get(f"/api/live/documents/{doc_id}/history").json()["history"])
            deadline = time.monotonic() + 20
            while "1분 뒤" not in messages():
                assert time.monotonic() < deadline, messages()
                time.sleep(0.05)
            assert "일부 그림을 읽지 못해" in messages()
            with service.repo.connect() as conn:
                conn.execute("UPDATE parse_jobs SET not_before=0")
            service._wake.set()
            assert _wait(client, doc_id)["status"] == "completed"
    finally:
        fake.close()


def test_a_request_that_timed_out_is_repeated_once_with_a_shorter_answer(monkeypatch, quick):
    fake = FakeOcr(lambda prompt, png: (504, {"error": "timeout"}) if fake.requests[-1]["body"]["max_tokens"] > 2048 else answer("앞부분만", "length"))
    try:
        conn = OcrConnection("t", fake.url, "", "m", kind="general")
        reading = recognize(conn, files.png(40, 30), "p")
        assert reading.text == "앞부분만" and reading.truncated
        assert [request["body"]["max_tokens"] for request in fake.requests] == [8192, 2048]
        monkeypatch.setattr(fake, "reply", lambda prompt, png: (504, {"error": "timeout"}))
        fake.requests.clear()
        with pytest.raises(OcrError):
            recognize(conn, files.png(40, 30), "p")
        assert len(fake.requests) == 2
    finally:
        fake.close()


def test_failures_are_told_apart():
    mark = ocr_model.failure_mark()
    assert ocr_model.failed_since(mark) == ""
    ocr_model.transient_failures += 1
    assert ocr_model.failed_since(mark) == "gateway"
    ocr_model.blame_picture()
    assert ocr_model.failed_since(mark) == "picture"


# ---------------------------------------------------------------- 다시 대조

def test_rule_changes_are_rechecked_side_by_side(tmp_path, monkeypatch):
    from app.service import DocumentService
    service = DocumentService(Settings(runtime_dir=tmp_path, isolate_parser=True, parse_workers=3))
    monkeypatch.setattr(service.repo, "qc_needed", lambda key: [(f"d{n}", f"r{n}", False) for n in range(6)])
    monkeypatch.setattr(service, "_parsing_pending", lambda: False)
    barrier, done = threading.Barrier(3), []

    def ensure(doc_id, run_id, process):
        barrier.wait(10)
        done.append(doc_id)

    monkeypatch.setattr(service, "ensure_qc", ensure)
    service._reverify()
    assert sorted(done) == [f"d{n}" for n in range(6)]
    assert (service.reverify_state["state"], service.reverify_state["done"], service.reverify_state["failed"]) == ("done", 6, 0)
