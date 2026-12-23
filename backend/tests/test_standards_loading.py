"""업무 자료를 오래 읽는 동안에도 화면이 멈추지 않는다."""
import os
import threading
import time
import warnings

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.standards import library
from app.standards.store import StandardsStore
from main import create_app


@pytest.fixture
def store(tmp_path):
    store = StandardsStore(tmp_path / "runtime", tmp_path / "files")
    area = store.library / "설비" / "점검"
    area.mkdir(parents=True)
    for number in range(4):
        (area / f"자료{number}.txt").write_text(f"본문 EQP_NO{number}", encoding="utf-8")
    return store


@pytest.fixture
def slow(monkeypatch):
    """gate를 열 때까지 두 번째 파일에서 멈춘다."""
    gate, reading, original = threading.Event(), threading.Event(), library._read
    calls = []

    def read(rel, data):
        calls.append(rel)
        if len(calls) == 2:
            reading.set()
            gate.wait(20)
        return original(rel, data)

    monkeypatch.setattr(library, "_read", read)
    yield gate, reading, calls
    gate.set()


def titles(store):
    with store.session() as db:
        return [row[0] for row in db.execute("SELECT title FROM sources ORDER BY title")]


def test_listing_answers_while_files_are_read_and_joins_one_job(store, slow):
    gate, reading, calls = slow
    state = library.refresh(store, wait=0.01)
    assert reading.wait(10)
    began = time.monotonic()
    waiting = [threading.Thread(target=library.refresh, args=(store,), kwargs={"wait": 0.05}) for _ in range(8)]
    for thread in waiting:
        thread.start()
    for thread in waiting:
        thread.join()
    assert state["running"] and time.monotonic() - began < 5
    assert store.syncer.state() == {"running": True, "stage": "파일 읽기", "done": 1, "total": 4}
    assert titles(store) == ["자료0.txt"]
    gate.set()
    library.sync(store)
    assert len(titles(store)) == 4 and len(calls) == 4
    assert not store.syncer.state()["running"]


def test_upload_and_move_do_not_wait_for_a_long_read(store, slow):
    gate, reading, _ = slow
    library.refresh(store, wait=0.01)
    assert reading.wait(10)
    saved = {}
    writer = threading.Thread(target=lambda: saved.update(library.save(store, "설비", "점검", "새 자료.txt", "새 본문".encode())))
    writer.start()
    writer.join(5)
    assert saved["path"] == "설비/점검/새 자료.txt"
    (store.library / "설비/점검/자료1.txt").unlink()
    gate.set()
    library.sync(store)
    assert titles(store) == ["새 자료.txt", "자료0.txt", "자료2.txt", "자료3.txt"]


def test_failed_job_reports_and_next_one_starts_again(store, monkeypatch):
    original = library.scan
    monkeypatch.setattr(library, "scan", lambda _: (_ for _ in ()).throw(RuntimeError("폴더")))
    with pytest.raises(RuntimeError):
        library.sync(store)
    monkeypatch.setattr(library, "scan", original)
    library.sync(store)
    assert len(titles(store)) == 4


def test_only_changed_files_are_read_again(store, monkeypatch):
    library.sync(store)
    calls, original = [], library._read
    monkeypatch.setattr(library, "_read", lambda rel, data: calls.append(rel) or original(rel, data))
    library.sync(store)
    target = store.library / "설비/점검/자료2.txt"
    target.write_text("바뀐 본문", encoding="utf-8")
    os.utime(target, (1, 1))
    library.sync(store)
    assert calls == ["설비/점검/자료2.txt"]


def test_sources_api_reports_progress_and_can_skip_the_folder_scan(tmp_path, monkeypatch):
    assets = tmp_path / "dist" / "assets"
    assets.mkdir(parents=True)
    (tmp_path / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")
    (assets / "index-abc.js").write_text("1", encoding="utf-8")
    settings = Settings(runtime_dir=tmp_path / "runtime", static_dir=tmp_path / "dist", standards_files=tmp_path / "files")
    folder = tmp_path / "files" / "업무자료" / "설비"
    folder.mkdir(parents=True)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        assert client.get("/api/standards/sources").json()["sync"]["running"] is False
        (folder / "메모.txt").write_text("본문", encoding="utf-8")
        assert client.get("/api/standards/sources?scan=false").json()["sources"] == []
        assert [s["title"] for s in client.get("/api/standards/sources").json()["sources"]] == ["메모.txt"]
        assert client.get("/api/standards/sources/progress").json() == {"running": False, "stage": "파일 읽기", "done": 1, "total": 1}
        assert "immutable" in client.get("/assets/index-abc.js").headers["cache-control"]
        assert client.get("/").headers["cache-control"] == "no-cache"


def test_openpyxl_extension_notice_is_silent_but_other_warnings_stay():
    module = "openpyxl.worksheet._reader"
    with warnings.catch_warnings(record=True) as seen:
        warnings.resetwarnings()
        import importlib
        import app
        importlib.reload(app)
        for text in ("Data Validation extension is not supported and will be removed", "Cell A1 is marked as a date but is out of range"):
            warnings.warn_explicit(text, UserWarning, "_reader.py", 1, module=module, registry={})
    assert [str(item.message) for item in seen] == ["Cell A1 is marked as a date but is out of range"]
