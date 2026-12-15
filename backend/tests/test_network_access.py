"""같은 망의 다른 PC는 콘솔을 이 PC와 똑같이 쓴다. 막는 것은 다른 사이트가 브라우저를 빌려 보내는 요청뿐이다."""
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.middleware import own_origin
import launch_local
from main import create_app
from tests.raw_upload import raw

WORDS = "단어명\t영문약어명\n고객\tCUST\n번호\tNO\n"
OTHER_PC = ("10.20.30.9", 5000)
ADDRESS = "http://10.0.0.5:8000"


def app(tmp_path: Path):
    folder = tmp_path / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "standards.html").write_text("실습", encoding="utf-8")
    (folder / "index.html").write_text("콘솔", encoding="utf-8")
    return create_app(Settings(runtime_dir=tmp_path / "rt", static_dir=folder))


def test_another_pc_gets_the_whole_console(tmp_path):
    with TestClient(app(tmp_path), client=OTHER_PC, base_url=ADDRESS) as other:
        assert other.get("/").text == "콘솔"
        for path in ("/api/health", "/api/live/documents", "/api/models", "/api/standards/dictionary", "/api/vectordb/sources"):
            assert other.get(path, headers={"Origin": ADDRESS}).status_code == 200, path
        saved = other.post("/api/live/documents", **raw("원격.txt", b"x", headers={"Origin": ADDRESS}))
        assert saved.status_code == 201
        assert other.post("/api/standards/practice/start", headers={"Origin": ADDRESS}).status_code == 200


def test_writes_from_another_site_are_refused(publish_standard, tmp_path):
    with TestClient(app(tmp_path), client=OTHER_PC, base_url=ADDRESS) as other:
        for path in ("/api/standards/dictionary/words/proposals", "/api/live/documents", "/api/retrieval/chunk"):
            assert other.post(path, json={"text": WORDS}, headers={"Origin": "http://evil.example"}).status_code == 403, path
        mine = publish_standard(other, "words", WORDS, headers={"Origin": ADDRESS})
        assert mine["saved_by"] == "김표준" and mine["saved_from"] == "10.20.30.9"


def test_a_save_based_on_an_old_version_is_refused(publish_standard, tmp_path):
    with TestClient(app(tmp_path), client=OTHER_PC) as other:
        first = publish_standard(other, "words", WORDS)
        late = other.post("/api/standards/dictionary/words/proposals", json={"text": WORDS + "명\tNM\n", "base": None, "saved_by": "나"})
        assert late.status_code == 409 and first["fingerprint"] in late.json()["detail"] and "김표준" in late.json()["detail"]
        second = publish_standard(other, "words", WORDS + "명\tNM\n", base=first["fingerprint"])
        assert second["count"] == 3


def test_own_origin_accepts_the_address_the_page_was_opened_with():
    assert own_origin("http://10.0.0.5:8000", "10.0.0.5:8000")
    assert own_origin("http://127.0.0.1:5173", "127.0.0.1:8000")
    assert not own_origin("http://10.0.0.5:8001", "10.0.0.5:8000")
    assert not own_origin("http://evil.example", "10.0.0.5:8000")
    assert not own_origin("file://x", "x")


def test_the_launcher_listens_on_the_network_and_names_its_addresses(tmp_path, monkeypatch):
    assert launch_local.lan_addresses(["10.0.0.5", "127.0.0.1", "169.254.3.3", "10.0.0.5", "192.168.0.7", ""]) == ["10.0.0.5", "192.168.0.7"]
    text = launch_local.share_banner(8000, ["10.0.0.5"], [Path("rt") / "standards" / "inbox"])
    assert "http://10.0.0.5:8000/" in text and "inbox" in text
    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(tmp_path / "rt"))
    hosts = []

    def reserve(ports, host=launch_local.LISTEN):
        hosts.append(host)
        raise OSError("stop here")

    monkeypatch.setattr(launch_local, "reserve_listener", reserve)
    with pytest.raises(OSError):
        launch_local.launch(8000, False)
    assert hosts == ["0.0.0.0"]
