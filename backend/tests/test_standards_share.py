"""데이터 표준 공유: 콘솔 하나가 같은 망의 다른 PC에 데이터 표준 화면과 API만 열고, 문서 처리는 이 PC에서만 쓴다."""
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.standards.guard import allowed, parse_allow, same_origin
import launch_local
from main import create_app

WORDS = "단어명\t영문약어명\n고객\tCUST\n번호\tNO\n"
OTHER_PC = ("10.20.30.9", 5000)


def static(tmp_path: Path) -> Path:
    folder = tmp_path / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "standards.html").write_text('<div id="root"></div><script src="/assets/s.js"></script>', encoding="utf-8")
    (folder / "index.html").write_text("콘솔", encoding="utf-8")
    (folder / "assets" / "s.js").write_text("", encoding="utf-8")
    return folder


def shared_app(tmp_path, monkeypatch, allow="", **settings):
    return create_app(Settings(runtime_dir=tmp_path / "rt", static_dir=static(tmp_path), standards_share=True,
                               standards_allow=allow, **settings))


def test_another_pc_gets_only_the_standards_page_and_api(tmp_path, monkeypatch):
    with TestClient(shared_app(tmp_path, monkeypatch), client=OTHER_PC) as other:
        page = other.get("/")
        assert page.status_code == 200 and "root" in page.text and "콘솔" not in page.text
        assert other.get("/assets/s.js").status_code == 200
        assert other.get("/api/standards/dictionary").status_code == 200
        assert other.get("/api/standards/folder").status_code == 200
        upload = other.post("/api/standards/file", params={"filename": "단어.csv"}, content=WORDS.encode(),
                            headers={"Content-Type": "application/octet-stream", "Origin": "http://testserver"})
        assert upload.json()["sheets"][0]["lines"] == 3
        for path in ("/api/health", "/api/live/documents", "/api/models", "/api/search?q=a", "/api/agent/requests",
                     "/api/folder-import/folders", "/index.html", "/docs", "/openapi.json"):
            assert other.get(path).status_code == 404, path
        assert other.post("/api/live/documents", files={"file": ("a.txt", b"x")}).status_code == 404
        assert other.post("/").status_code == 404


def test_this_pc_keeps_the_whole_console(tmp_path, monkeypatch):
    with TestClient(shared_app(tmp_path, monkeypatch, allow="10.99.0.0/16"), client=("127.0.0.1", 5000)) as here:
        assert here.get("/").text == "콘솔"
        assert here.get("/api/health").json()["mode"] == "local"
        assert here.get("/api/live/documents").status_code == 200


def test_sharing_is_on_by_default_and_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(tmp_path / "rt"))
    for value, expected in ((None, True), (" Off ", False), ("0", False), ("1", True)):
        if value is None:
            monkeypatch.delenv("DOCOPS_STANDARDS_SHARE", raising=False)
        else:
            monkeypatch.setenv("DOCOPS_STANDARDS_SHARE", value)
        assert Settings.from_env().standards_share is expected, value
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt", static_dir=static(tmp_path)))) as client:
        assert client.get("/").text == "콘솔"


def test_writes_from_another_site_are_refused_but_the_shared_page_can_write(tmp_path, monkeypatch):
    with TestClient(shared_app(tmp_path, monkeypatch), client=OTHER_PC, base_url="http://10.0.0.5:8000") as other:
        evil = other.put("/api/standards/dictionary/words", json={"text": WORDS}, headers={"Origin": "http://evil.example"})
        assert evil.status_code == 403
        mine = other.put("/api/standards/dictionary/words", json={"text": WORDS, "saved_by": "김표준"},
                         headers={"Origin": "http://10.0.0.5:8000"})
        assert mine.status_code == 200 and mine.json()["saved_by"] == "김표준" and mine.json()["saved_from"] == "10.20.30.9"
        assert other.get("/api/standards/dictionary", headers={"Origin": "http://evil.example"}).status_code == 200


def test_a_save_based_on_an_old_version_is_refused(tmp_path, monkeypatch):
    with TestClient(shared_app(tmp_path, monkeypatch), client=OTHER_PC) as other:
        first = other.put("/api/standards/dictionary/words", json={"text": WORDS, "base": None, "saved_by": "가"}).json()
        late = other.put("/api/standards/dictionary/words", json={"text": WORDS + "명\tNM\n", "base": None, "saved_by": "나"})
        assert late.status_code == 409 and first["fingerprint"] in late.json()["detail"] and "가" in late.json()["detail"]
        second = other.put("/api/standards/dictionary/words", json={"text": WORDS + "명\tNM\n", "base": first["fingerprint"]})
        assert second.status_code == 200 and second.json()["count"] == 3


def test_allow_list_lets_in_listed_pcs_and_this_pc_only(tmp_path, monkeypatch):
    networks = parse_allow("10.20.30.0/24; 10.20.31.7")
    assert [allowed(host, networks) for host in ("10.20.30.9", "10.20.31.7", "10.20.31.8", "127.0.0.1", "::ffff:10.20.30.4", "testclient")] == [
        True, True, False, True, True, False]
    assert allowed("10.9.9.9", ())
    with pytest.raises(ValueError, match="10.20.300.1"):
        parse_allow("10.20.300.1")
    app = shared_app(tmp_path, monkeypatch, allow="10.20.30.0/24")
    with TestClient(app, client=("10.20.31.8", 5000)) as blocked:
        assert blocked.get("/").status_code == 403
    with TestClient(app, client=OTHER_PC) as listed:
        assert listed.get("/").status_code == 200


def test_oversized_requests_from_another_pc_are_refused(tmp_path, monkeypatch):
    with TestClient(shared_app(tmp_path, monkeypatch, max_upload_bytes=100), client=OTHER_PC) as other:
        assert other.post("/api/standards/interpret", json={"text": "A" * 500}).status_code == 413


def test_same_origin_compares_scheme_host_and_port():
    assert same_origin("http://10.0.0.5:8000", "10.0.0.5:8000")
    assert not same_origin("http://10.0.0.5:8001", "10.0.0.5:8000")
    assert not same_origin("file://x", "x")


def test_the_banner_names_lan_addresses_allow_list_and_folders():
    assert launch_local.lan_addresses(["10.0.0.5", "127.0.0.1", "169.254.3.3", "10.0.0.5", "192.168.0.7", ""]) == ["10.0.0.5", "192.168.0.7"]
    text = launch_local.share_banner(8000, "0.0.0.0", ["10.0.0.5"], (), [Path("rt") / "standards" / "inbox"])
    assert "http://10.0.0.5:8000/" in text and "문서 처리" in text and "같은 망 전체" in text and "inbox" in text
    narrowed = launch_local.share_banner(8000, "10.0.0.5", [], parse_allow("10.0.0.0/24"), [])
    assert "http://10.0.0.5:8000/" in narrowed and "10.0.0.0/24" in narrowed


def test_sharing_listens_on_the_network_and_a_bad_allow_list_stops_before_listening(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(tmp_path / "rt"))
    monkeypatch.delenv("DOCOPS_STANDARDS_SHARE", raising=False)
    monkeypatch.delenv("DOCOPS_STANDARDS_HOST", raising=False)
    monkeypatch.setenv("DOCOPS_STANDARDS_ALLOW", "10.20.300.1")
    monkeypatch.setattr(launch_local, "reserve_listener", lambda *args: pytest.fail("must not listen"))
    assert launch_local.launch(8000, False) == 1
    assert "DOCOPS_STANDARDS_ALLOW" in capsys.readouterr().err

    hosts = []

    def reserve(ports, host):
        hosts.append(host)
        raise OSError("stop here")

    monkeypatch.setattr(launch_local, "reserve_listener", reserve)
    monkeypatch.setenv("DOCOPS_STANDARDS_ALLOW", "")
    with pytest.raises(OSError):
        launch_local.launch(8000, False)
    monkeypatch.setenv("DOCOPS_STANDARDS_SHARE", "0")
    with pytest.raises(OSError):
        launch_local.launch(8000, False)
    assert hosts == ["0.0.0.0", "127.0.0.1"]
