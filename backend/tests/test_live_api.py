from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import io
import sqlite3
import threading
import time

from app.adapters.base import ParsedDocument, ParserError
from app.code_version import code_version
from app.parsing import PDF_OCR_WARNING
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.service import Conflict
from main import create_app
from tests.raw_upload import raw

@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as instance:
        yield instance

def upload(client, name, content):
    return client.post('/api/live/documents', **raw(name, content))

def wait_status(client, doc_id, expected, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        doc = client.get(f'/api/live/documents/{doc_id}').json()
        if doc['status'] == expected:
            return doc
        time.sleep(0.01)
    raise AssertionError(f"Expected {expected}, last document: {doc}")

def test_parser_catalog_reports_local_routing_without_running_a_job(client):
    catalog = client.get('/api/live/parsers').json()
    assert catalog["routes"]["XLSX"] == catalog["routes"]["XLSM"] == "docling"
    assert catalog["routes"]["PDF"] == "pdf-text"  # PDF 모델이 없으면 글자 층 파서
    assert catalog["routes"]["JPEG"] == "ocr-model"
    assert catalog["routes"]["SVG"] == "python-svg"
    assert catalog["routes"]["CSV"] == "python-csv"
    assert catalog["routes"]["TXT"] == "python-text"
    assert catalog["routes"]["ZIP"] == "python-zip" and "HWP" not in catalog["routes"]
    assert isinstance(catalog["ocr_models_found"], bool)
    assert client.get('/api/live/documents').json() == {"documents": []}


def test_text_upload_requires_explicit_processing_and_returns_real_result(client):
    assert client.get('/api/health').json() == {'status': 'ok', 'mode': 'local', 'live_processing': 'available', 'code': code_version()}
    assert client.get('/api/live/documents').json() == {'documents': []}
    uploaded = upload(client, '기록.txt', '안녕하세요\n두 번째 줄'.encode())
    assert uploaded.status_code == 201
    document = uploaded.json()
    assert document['status'] == 'uploaded' and document['format'] == 'TXT'
    assert 'source_file' not in document and 'result_file' not in document
    doc_id = document['id']
    assert client.get(f'/api/live/documents/{doc_id}/result').status_code == 409
    started = client.post(f'/api/live/documents/{doc_id}/process')
    assert started.status_code == 202 and started.json()['status'] == 'processing'
    wait_status(client, doc_id, 'completed')
    result = client.get(f'/api/live/documents/{doc_id}/result').json()
    assert result['markdown'] == '안녕하세요\n두 번째 줄'
    assert result['parser'] == 'python-text' and result['parser_version'].startswith('stdlib-')
    assert result['is_stale'] is False and result['warnings'] == []
    assert [event['status'] for event in client.get(f'/api/live/documents/{doc_id}/history').json()['history']] == ['uploaded', 'processing', 'completed']

def test_csv_cp949_and_unsupported_format_are_not_faked(client):
    document = upload(client, '데이터.csv', '항목,결과\n농도,정상'.encode('cp949')).json()
    client.post(f"/api/live/documents/{document['id']}/process")
    wait_status(client, document['id'], 'completed')
    result = client.get(f"/api/live/documents/{document['id']}/result").json()
    assert '| 항목 | 결과 |' in result['markdown'] and '| 농도 | 정상 |' in result['markdown']
    assert result['parser'] == 'python-csv'
    other = upload(client, 'unknown.heic', b'example').json()
    client.post(f"/api/live/documents/{other['id']}/process")
    wait_status(client, other['id'], 'unsupported')
    final = client.get(f"/api/live/documents/{other['id']}").json()
    assert final['status'] == 'unsupported' and final['error']
    assert client.get(f"/api/live/documents/{other['id']}/result").status_code == 409

def test_upload_path_is_generated(tmp_path):
    settings = Settings(runtime_dir=tmp_path)
    with TestClient(create_app(settings)) as client:
        response = upload(client, '../../somewhere.txt', b'safe')
        assert response.status_code == 201
        assert response.json()['name'] == 'somewhere.txt'
        assert [p.name for p in settings.uploads.iterdir()] == [response.json()['id'] + '.txt']
        assert not (tmp_path.parent / 'somewhere.txt').exists()

def test_a_request_from_another_site_is_rejected(client):
    response = client.post('/api/live/documents',  **raw('demo.txt', b'no', headers={'Origin':'https://untrusted.example'}))
    assert response.status_code == 403
    assert client.get('/api/live/documents').json() == {'documents': []}

def test_repeated_processing_is_atomic(client):
    doc_id = upload(client, 'one.txt', b'example').json()['id']
    service = client.app.state.documents
    def attempt(_):
        try:
            return service.begin(doc_id)[1]
        except Conflict:
            return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(attempt, range(8)))
    assert len([result for result in results if result]) == 1
    assert client.post(f'/api/live/documents/{doc_id}/process').status_code == 409

def test_restart_recovers_interrupted_processing(tmp_path):
    settings = Settings(runtime_dir=tmp_path)
    with TestClient(create_app(settings)) as client:
        doc_id = upload(client, 'one.txt', b'example').json()['id']
        client.app.state.documents.begin(doc_id)
    with TestClient(create_app(settings)) as client:
        doc = client.get(f'/api/live/documents/{doc_id}').json()
        assert doc['status'] == 'failed' and '중단' in doc['error']
        assert client.get(f'/api/live/documents/{doc_id}/history').json()['history'][-1]['status'] == 'failed'
        client.post(f'/api/live/documents/{doc_id}/process')
        wait_status(client, doc_id, 'completed')

def test_bad_text_and_missing_documents_are_clear(client):
    doc_id = upload(client, 'binary.txt', b'a\x00b').json()['id']
    client.post(f'/api/live/documents/{doc_id}/process')
    wait_status(client, doc_id, 'failed')
    doc = client.get(f'/api/live/documents/{doc_id}').json()
    assert doc['status'] == 'failed' and '텍스트' in doc['error']
    assert client.get(f'/api/live/documents/{doc_id}/result').status_code == 409
    assert client.get('/api/live/documents/not-an-id').status_code == 404


def test_previous_success_is_available_during_and_after_failed_retry(client, monkeypatch):
    doc_id = upload(client, 'retry.txt', b'last good result').json()['id']
    client.post(f'/api/live/documents/{doc_id}/process')
    wait_status(client, doc_id, 'completed')
    original = client.get(f'/api/live/documents/{doc_id}/result').json()
    service = client.app.state.documents
    doc, run = service.begin(doc_id)
    assert doc['status'] == 'processing'
    during = client.get(f'/api/live/documents/{doc_id}/result').json()
    assert during['is_stale'] is True
    assert during['markdown'] == original['markdown']
    assert during['parser'] == original['parser']
    assert during['parser_version'] == original['parser_version']
    def fail(*args):
        raise ParserError('실패 예시')
    monkeypatch.setattr(service.parsers, 'parse', fail)
    service.process(doc_id, run)
    assert client.get(f'/api/live/documents/{doc_id}').json()['status'] == 'failed'
    after = client.get(f'/api/live/documents/{doc_id}/result').json()
    assert after['is_stale'] is True
    assert after['markdown'] == original['markdown']
    assert after['parser_version'] == original['parser_version']
    monkeypatch.setattr(service.parsers, 'parse', lambda *_: ParsedDocument(markdown='new result', parser='test-parser', parser_version='new-version'))
    assert client.post(f'/api/live/documents/{doc_id}/process').status_code == 202
    wait_status(client, doc_id, 'completed')
    replaced = client.get(f'/api/live/documents/{doc_id}/result').json()
    assert replaced['markdown'] == 'new result' and replaced['parser_version'] == 'new-version'
    assert replaced['parser'] == 'test-parser' and replaced['is_stale'] is False
    runs = client.get(f'/api/live/documents/{doc_id}/runs').json()['runs']
    assert [run['is_latest'] for run in runs] == [True, False]
    assert all(isinstance(run['duration_ms'], int) and run['duration_ms'] >= 0 for run in runs)
    stored = [client.get(f"/api/live/documents/{doc_id}/runs/{run['run_id']}").json() for run in runs]
    assert [run['markdown'] for run in stored] == ['new result', original['markdown']]
    assert [run['parser_version'] for run in stored] == ['new-version', original['parser_version']]
    assert client.get(f'/api/live/documents/{doc_id}/source-preview').json() == {
        'kind': 'text', 'text': 'last good result', 'truncated': False,
    }
    source = client.get(f'/api/live/documents/{doc_id}/source')
    assert source.content == b'last good result' and 'attachment' in source.headers['content-disposition']
    other = upload(client, 'other.txt', b'other').json()['id']
    assert client.get(f"/api/live/documents/{other}/runs/{runs[0]['run_id']}").status_code == 404


def test_pdf_warning_contract_without_real_pdf(client, monkeypatch):
    doc_id = upload(client, 'example.pdf', b'%PDF-1.7\nfake-only-for-adapter-test').json()['id']
    service = client.app.state.documents
    monkeypatch.setattr(service.parsers, 'parse', lambda *_: ParsedDocument(markdown='example', parser='docling', parser_version='test'))
    assert client.post(f'/api/live/documents/{doc_id}/process').status_code == 202
    wait_status(client, doc_id, 'completed')
    result = client.get(f'/api/live/documents/{doc_id}/result').json()
    assert result['is_stale'] is False and result['warnings'] == [PDF_OCR_WARNING]
    assert result['ocr_timing'] is None


def test_pdf_result_shows_the_saved_ocr_timing_for_hidden_layers(client, monkeypatch):
    pytest.importorskip("pypdfium2")
    pytest.importorskip("PIL")
    from tests.fake_ocr import FakeOcr
    from tests.pdf_fixtures import raster_pdf

    fake = FakeOcr(lambda prompt, png: (429, {}) if len(fake.requests) == 1 else "17 bar")
    fake.env(monkeypatch)
    try:
        doc_id = upload(client, "scan.pdf", raster_pdf(hidden="71 bar")).json()["id"]
        base = f"/api/live/documents/{doc_id}"
        client.post(base + "/process", json={"image_description": "on"})
        wait_status(client, doc_id, "completed", timeout=10)
        result = client.get(base + "/result").json()
        stored = client.get(base + "/runs/" + result["run_id"]).json()
        summary = client.get(base).json()
        history = client.get(base + "/runs").json()["runs"][0]
    finally:
        fake.close()
    timing = result["ocr_timing"]
    assert timing == stored["evidence"]["ocr_timing"] and "evidence" not in result
    assert result["duration_ms"] == stored["duration_ms"] >= timing["active_ms"] >= 1500
    assert timing["calls"] == 2 and timing["page_calls"] == 0
    assert timing["picture_calls"] == timing["description_calls"] == timing["retries"] == timing["rate_limited"] == 1
    for row in (summary, history, stored):
        assert row["ocr_calls"] == row["ocr_descriptions"] == row["ocr_retries"] == 1
    assert "evidence" not in history


def test_pdf_ocr_counts_survive_upgrade_and_follow_the_successful_run(tmp_path, monkeypatch):
    pytest.importorskip("pypdfium2")
    from tests.test_parser_structure import text_pdf

    settings = Settings(runtime_dir=tmp_path)
    monkeypatch.setenv("OCR_MODEL", "fake")
    monkeypatch.setenv("OCR_BASE_URL", "http://127.0.0.1:1")
    with TestClient(create_app(settings)) as client:
        item = upload(client, "digital.pdf", text_pdf([["TEXT"]])).json()
        base = "/api/live/documents/" + item["id"]
        assert item["ocr_calls"] is None
        client.post(base + "/process")
        assert wait_status(client, item["id"], "completed")["ocr_calls"] == 0
    with sqlite3.connect(settings.database) as conn:
        for column in ("ocr_calls", "ocr_descriptions", "ocr_retries"):
            conn.execute(f"ALTER TABLE documents DROP COLUMN {column}")
    with TestClient(create_app(settings)) as client:
        for query in ("", "?limit=20", "?ids=" + item["id"]):
            row = client.get("/api/live/documents" + query).json()["documents"][0]
            assert row["ocr_calls"] == row["ocr_descriptions"] == row["ocr_retries"] == 0
        monkeypatch.delenv("OCR_MODEL")
        client.post(base + "/process")
        ready = wait_status(client, item["id"], "completed")
        assert ready["ocr_calls"] is None and ready["ocr_retries"] is None
        assert [run["ocr_calls"] for run in client.get(base + "/runs").json()["runs"]] == [None, 0]


def test_pdf_summary_includes_blank_pages_and_success_time_after_upgrade(tmp_path):
    pytest.importorskip("pypdfium2")
    from tests.test_parser_structure import text_pdf

    settings = Settings(runtime_dir=tmp_path)
    pdf = text_pdf([["A"], ["B"], None])
    with TestClient(create_app(settings)) as client:
        item = upload(client, "pages.pdf", pdf).json()
        assert item["pdf_pages"] is None and item["last_duration_ms"] is None
        base = "/api/live/documents/" + item["id"]
        client.post(base + "/process")
        ready = wait_status(client, item["id"], "completed")
        result = client.get(base + "/result").json()
        assert ready["pdf_pages"] == 3 and ready["last_duration_ms"] == result["duration_ms"]
        assert result["ocr_timing"] is None
    with sqlite3.connect(settings.database) as conn:
        conn.execute("ALTER TABLE documents DROP COLUMN pdf_pages")
        conn.execute("ALTER TABLE documents DROP COLUMN last_duration_ms")
    with TestClient(create_app(settings)) as client:
        for query in ("", "?limit=20", "?ids=" + item["id"]):
            row = client.get("/api/live/documents" + query).json()["documents"][0]
            assert row["size_bytes"] == len(pdf) and row["pdf_pages"] == 3
            assert row["last_duration_ms"] == result["duration_ms"]
        client.app.state.documents.begin(item["id"])
        previous = client.get(base).json()
        assert previous["pdf_pages"] == 3 and previous["last_duration_ms"] == result["duration_ms"]


def test_existing_database_migrates_without_losing_result(tmp_path):
    settings = Settings(runtime_dir=tmp_path)
    settings.uploads.mkdir()
    settings.results.mkdir()
    doc_id = 'a' * 32
    result_name = doc_id + '-' + 'b' * 32 + '.md'
    (settings.results / result_name).write_text('previous result', encoding='utf-8')
    with sqlite3.connect(settings.database) as conn:
        conn.executescript("""CREATE TABLE documents (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, format TEXT NOT NULL,
            size_bytes INTEGER NOT NULL, status TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            parser TEXT, parser_version TEXT, error TEXT,
            source_file TEXT NOT NULL, result_file TEXT, run_id TEXT
        );""")
        conn.execute('INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     (doc_id, 'old.pdf', 'PDF', 1, 'completed', '2026-01-01', '2026-01-01', 'docling', '2.150.0', None, doc_id+'.pdf', result_name, None))
    with TestClient(create_app(settings)) as client:
        result = client.get(f'/api/live/documents/{doc_id}/result').json()
        assert result['markdown'] == 'previous result'
        assert result['parser'] == 'docling' and result['parser_version'] == '2.150.0'
        assert result['warnings'] == [PDF_OCR_WARNING] and result['is_stale'] is False
        runs = client.get(f'/api/live/documents/{doc_id}/runs').json()['runs']
        assert [run['run_id'] for run in runs] == ['b' * 32]
        legacy = client.get(f"/api/live/documents/{doc_id}/runs/{runs[0]['run_id']}").json()
        assert legacy['markdown'] == 'previous result' and legacy['ocr_enabled'] is None and legacy['locations'] == []
        client.app.state.documents.begin(doc_id)
    with TestClient(create_app(settings)) as client:
        result = client.get(f'/api/live/documents/{doc_id}/result').json()
        assert result['is_stale'] is True and result['markdown'] == 'previous result'
        assert client.get(f'/api/live/documents/{doc_id}').json()['status'] == 'failed'


def test_many_documents_can_wait_in_the_queue(tmp_path, monkeypatch):
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as client:
        release = threading.Event()
        def blocked_parser(path, extension, options=None):
            assert release.wait(30)
            return ParsedDocument(markdown='ok', parser='python-text', parser_version='test')
        monkeypatch.setattr(client.app.state.documents.parsers, 'parse', blocked_parser)
        ids = [upload(client, f'{i}.txt', b'test').json()['id'] for i in range(80)]
        try:
            assert {client.post(f'/api/live/documents/{doc}/process').status_code for doc in ids} == {202}
            begin = time.monotonic()
            assert len(client.get('/api/live/documents').json()['documents']) == 80 and time.monotonic() - begin < 3
        finally:
            release.set()
        for doc in ids:
            wait_status(client, doc, 'completed', 30)

def test_shutdown_keeps_queued_requests_and_the_next_start_finishes_them(tmp_path, monkeypatch):
    settings = Settings(runtime_dir=tmp_path)
    with TestClient(create_app(settings)) as client:
        previous_id = upload(client, 'previous.txt', b'earlier result').json()['id']
        client.post(f'/api/live/documents/{previous_id}/process')
        wait_status(client, previous_id, 'completed')
        blocker_id = upload(client, 'blocking.txt', b'blocking').json()['id']
        started = threading.Event()
        release = threading.Event()
        def blocked_parser(path, extension, options=None):
            started.set()
            assert release.wait(5)
            return ParsedDocument(markdown='blocker finished', parser='python-text', parser_version='test')
        service = client.app.state.documents
        monkeypatch.setattr(service.parsers, 'parse', blocked_parser)
        assert client.post(f'/api/live/documents/{blocker_id}/process').status_code == 202
        assert started.wait(3)
        assert client.post(f'/api/live/documents/{previous_id}/process').status_code == 202
        stopper = threading.Thread(target=service.stop)
        stopper.start()
        try:
            assert client.get(f'/api/live/documents/{previous_id}').json()['status'] == 'processing'
            result = client.get(f'/api/live/documents/{previous_id}/result').json()
            assert result['markdown'] == 'earlier result' and result['is_stale'] is True
        finally:
            release.set()
            stopper.join(timeout=15)
        assert not stopper.is_alive()
    with TestClient(create_app(settings)) as client:
        wait_status(client, previous_id, 'completed')
        assert len(client.get(f'/api/live/documents/{previous_id}/runs').json()['runs']) == 2


def test_document_numbers_follow_upload_order_and_survive_upgrade(tmp_path):
    """문서 번호(seq): 번호 열이 없던 DB를 올리면 올린 순서대로 매기고, 새 문서는 다음 번호를 받는다."""
    import sqlite3
    from app.repository import DocumentRepository
    database = tmp_path / "documents.sqlite3"
    with sqlite3.connect(database) as conn:
        conn.execute("""CREATE TABLE documents (id TEXT PRIMARY KEY, name TEXT NOT NULL, format TEXT NOT NULL,
            size_bytes INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            parser TEXT, parser_version TEXT, error TEXT, source_file TEXT NOT NULL, result_file TEXT, run_id TEXT)""")
        conn.execute("INSERT INTO documents VALUES ('b','나중.txt','TXT',1,'uploaded','2026-01-02T00:00:00+00:00','2026-01-02T00:00:00+00:00',NULL,NULL,NULL,'b.txt',NULL,NULL)")
        conn.execute("INSERT INTO documents VALUES ('a','먼저.txt','TXT',1,'uploaded','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00',NULL,NULL,NULL,'a.txt',NULL,NULL)")
    repo = DocumentRepository(database)
    repo.initialize()
    assert (repo.get("a")["seq"], repo.get("b")["seq"]) == (1, 2)
    repo.initialize()  # 다시 올려도 번호는 그대로
    assert repo.create("c", "새.txt", "TXT", 1, "c.txt")["seq"] == 3


def test_pdf_model_catalog_reports_incomplete_installation(tmp_path):
    from app.docling_models import PDF_FILES
    models = tmp_path / "모델"
    models.mkdir()
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "runtime", docling_artifacts=models))) as instance:
        for name in PDF_FILES:
            (models / name).parent.mkdir(parents=True, exist_ok=True)
            (models / name).write_bytes(b"present")
        (models / PDF_FILES[-1]).write_bytes(b"")
        partial = instance.get("/api/live/parsers").json()
        assert partial["pdf_model_directory"] and not partial["pdf_models_ready"]
        assert partial["pdf_missing_files"] == [PDF_FILES[-1].as_posix()] and partial["routes"]["PDF"] == "pdf-text"
        (models / PDF_FILES[-1]).write_bytes(b"present")
        ready = instance.get("/api/live/parsers").json()
        assert ready["pdf_models_ready"] and ready["pdf_missing_files"] == [] and ready["routes"]["PDF"] == "docling"


def test_worksheet_preview_keeps_long_cells_line_breaks_and_column_widths(client, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    from openpyxl.styles import Alignment
    from app import source_preview
    monkeypatch.setattr(source_preview, "CELL_LIMIT", 1000)  # openpyxl은 Excel 한도(32,767자)를 넘는 칸을 저장하지 않는다
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "점검 기록"
    for column, width in (("A", 2.7), ("B", 60), ("C", 14)):
        sheet.column_dimensions[column].width = width
    sheet.column_dimensions["E"].hidden = True
    long = "냉동고 온도 기록계가 허용 범위를 벗어났다. " * 20 + "끝 문장."  # 예전 500자 한도를 넘는 길이
    sheet["B2"], sheet["B3"], sheet["C2"] = long, "첫째 줄\n둘째 줄", "x" * 1010
    sheet["B2"].alignment = Alignment(wrap_text=True)
    data = io.BytesIO()
    book.save(data)
    doc_id = upload(client, "합성 점검표.xlsx", data.getvalue()).json()["id"]
    preview = client.get(f"/api/live/documents/{doc_id}/source-preview", params={"sheet": "점검 기록", "cell": "B2"}).json()
    assert preview["columns"][:6] == ["A", "B", "C", "D", "E", "F"]
    assert len(preview["columns"]) > 6  # 줄 바꿈 없는 C2의 긴 글은 Excel처럼 빈 오른쪽 칸 위로 넘쳐 보이므로 열을 더 그린다
    assert preview["rows"][1][1] == long and len(long) > 500
    assert preview["rows"][2][1] == "첫째 줄\n둘째 줄"
    assert preview["widths"][:6] == [19, 420, 98, 64, 91, 64] and preview["hidden"][:6] == [False, False, False, False, True, False]
    assert preview["cut"] == [[1, 2, 1010]] and len(preview["rows"][1][2]) == 1000


def test_worksheet_preview_without_column_widths_still_reads_cells(client, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    from app import source_preview
    book = openpyxl.Workbook()
    book.active["A1"] = "값"
    data = io.BytesIO()
    book.save(data)
    doc_id = upload(client, "합성.xlsx", data.getvalue()).json()["id"]
    from app import xlsx_layout
    monkeypatch.setattr(xlsx_layout, "read_layouts", lambda path, sheets=None: (_ for _ in ()).throw(OSError("읽기 실패")))
    preview = client.get(f"/api/live/documents/{doc_id}/source-preview").json()
    assert preview["rows"][0][0] == "값" and preview["widths"] is None and preview["hidden"] is None
