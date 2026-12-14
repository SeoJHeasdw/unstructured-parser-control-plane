"""데이터 표준 공유 서버: 표준 API와 화면만 열고, 허용 IP·다른 사이트의 쓰기·크기를 막고, 먼저 바뀐 판을 덮어쓰지 않는다."""
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.standards.guard import allowed, parse_allow, same_origin
import standards_server

WORDS = "단어명\t영문약어명\n고객\tCUST\n번호\tNO\n"


def static(tmp_path: Path) -> Path:
    folder = tmp_path / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "standards.html").write_text('<div id="root"></div><script src="/assets/s.js"></script>', encoding="utf-8")
    (folder / "index.html").write_text("콘솔", encoding="utf-8")
    (folder / "assets" / "s.js").write_text("", encoding="utf-8")
    return folder


@pytest.fixture
def server(tmp_path):
    app = standards_server.create_standards_app(Settings(runtime_dir=tmp_path / "rt", static_dir=static(tmp_path)))
    with TestClient(app) as client:
        yield client


def test_only_the_standards_page_and_api_are_served(server):
    page = server.get("/")
    assert page.status_code == 200 and "root" in page.text and "콘솔" not in page.text
    assert server.get("/assets/s.js").status_code == 200
    assert server.get("/api/health").json() == {"status": "ok", "mode": "standards"}
    assert server.get("/api/standards/dictionary").status_code == 200
    for path in ("/api/live/documents", "/api/models", "/api/search?q=a", "/api/agent/requests", "/index.html"):
        assert server.get(path).status_code == 404, path


def test_writes_from_another_site_are_refused_but_this_page_can_write(server):
    other = server.put("/api/standards/dictionary/words", json={"text": WORDS}, headers={"Origin": "http://evil.example"})
    assert other.status_code == 403
    mine = server.put("/api/standards/dictionary/words", json={"text": WORDS, "saved_by": "김표준"}, headers={"Origin": "http://testserver"})
    assert mine.status_code == 200 and mine.json()["saved_by"] == "김표준" and mine.json()["saved_from"] == "testclient"
    assert server.get("/api/standards/dictionary", headers={"Origin": "http://evil.example"}).status_code == 200  # 읽기는 막지 않는다


def test_a_save_based_on_an_old_version_is_refused(server):
    first = server.put("/api/standards/dictionary/words", json={"text": WORDS, "base": None, "saved_by": "가"}).json()
    late = server.put("/api/standards/dictionary/words", json={"text": WORDS + "명\tNM\n", "base": None, "saved_by": "나"})
    assert late.status_code == 409 and first["fingerprint"] in late.json()["detail"] and "가" in late.json()["detail"]
    second = server.put("/api/standards/dictionary/words", json={"text": WORDS + "명\tNM\n", "base": first["fingerprint"], "saved_by": "나"})
    assert second.status_code == 200 and second.json()["count"] == 3
    unchecked = server.put("/api/standards/dictionary/words", json={"text": WORDS})
    assert unchecked.status_code == 200 and unchecked.json()["count"] == 2


def test_allow_list_lets_in_listed_pcs_and_this_pc_only(tmp_path):
    networks = parse_allow("10.20.30.0/24; 10.20.31.7")
    assert [allowed(host, networks) for host in ("10.20.30.9", "10.20.31.7", "10.20.31.8", "127.0.0.1", "::ffff:10.20.30.4", "testclient")] == [
        True, True, False, True, True, False]
    assert allowed("10.9.9.9", ())
    with pytest.raises(ValueError, match="10.20.300.1"):
        parse_allow("10.20.300.1")
    settings = Settings(runtime_dir=tmp_path / "rt", static_dir=static(tmp_path))
    with TestClient(standards_server.create_standards_app(settings, networks), client=("10.20.31.8", 5000)) as blocked:
        assert blocked.get("/").status_code == 403
    with TestClient(standards_server.create_standards_app(settings, networks), client=("10.20.30.9", 5000)) as listed:
        assert listed.get("/").status_code == 200


def test_oversized_requests_are_refused(tmp_path):
    settings = Settings(runtime_dir=tmp_path / "rt", static_dir=static(tmp_path), max_upload_bytes=100)
    with TestClient(standards_server.create_standards_app(settings)) as client:
        assert client.post("/api/standards/interpret", json={"text": "A" * 500}).status_code == 413


def test_same_origin_compares_scheme_host_and_port():
    assert same_origin("http://10.0.0.5:8800", "10.0.0.5:8800")
    assert not same_origin("http://10.0.0.5:8801", "10.0.0.5:8800")
    assert not same_origin("file://x", "x")


def test_addresses_to_share_are_lan_ipv4_only():
    assert standards_server.lan_addresses(["10.0.0.5", "127.0.0.1", "169.254.3.3", "10.0.0.5", "192.168.0.7", ""]) == ["10.0.0.5", "192.168.0.7"]
    text = standards_server.banner(8800, "0.0.0.0", ["10.0.0.5"], (), Path("rt"))
    assert "http://10.0.0.5:8800/" in text and "문서 처리" in text


def test_a_busy_port_names_the_next_one():
    first = standards_server.bind("127.0.0.1", 0)
    try:
        port = first.getsockname()[1]
        with pytest.raises(OSError, match=f"run --standards {port + 1}"):
            standards_server.bind("127.0.0.1", port)
    finally:
        first.close()


def test_a_second_server_on_the_same_data_folder_stops_and_setup_sees_it(tmp_path, monkeypatch, capsys):
    import importlib.util
    from app.filelock import try_lock, unlock
    spec = importlib.util.spec_from_file_location("console_for_lock", Path(__file__).resolve().parents[2] / "scripts" / "console.py")
    console = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(console)
    assert console.STANDARDS_LOCK == standards_server.LOCK

    runtime = tmp_path / "rt"
    runtime.mkdir()
    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("DOCOPS_STATIC_DIR", str(static(tmp_path)))
    monkeypatch.delenv(standards_server.ALLOW_ENV, raising=False)
    monkeypatch.setattr(standards_server, "serve", lambda *args: pytest.fail("must not start a second server"))
    with (runtime / standards_server.LOCK).open("a+") as held:
        try_lock(held)
        try:
            assert console.data_folder_in_use() == runtime.resolve()
            assert standards_server.main(["standards_server.py", "0"]) == 1
        finally:
            unlock(held)
    assert "이미 실행 중" in capsys.readouterr().err
    assert console.data_folder_in_use() is None
