import os

import pytest

from app.config import load_dotenv
from app.netenv import normalize_no_proxy, normalize_no_proxy_value, proxy_in_use

GATEWAY = "https://auto-router.sbiologics.com/v1/chat/completions"


@pytest.fixture
def proxied(monkeypatch):
    for name in ("NO_PROXY", "no_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    return monkeypatch


def test_value_turns_wildcard_domains_into_suffixes_and_keeps_everything_else():
    assert normalize_no_proxy_value("localhost, *.sbiologics.com ,10.0.0.0/8,*,.corp.local,*.a.b") == "localhost,.sbiologics.com,10.0.0.0/8,*,.corp.local,.a.b"
    assert normalize_no_proxy_value("*.") == "*."
    assert normalize_no_proxy_value("") == ""


def test_urllib_goes_through_the_proxy_for_a_wildcard_entry_until_it_is_normalized(proxied):
    proxied.setenv("NO_PROXY", "localhost,*.sbiologics.com")
    assert proxy_in_use(GATEWAY)
    normalize_no_proxy()
    assert not proxy_in_use(GATEWAY)
    assert not proxy_in_use("https://sbiologics.com/v1")
    assert proxy_in_use("https://api.other.example/v1")


def test_both_spellings_of_the_variable_are_normalized_and_an_unset_one_stays_unset(proxied):
    proxied.setenv("no_proxy", "*.sbiologics.com")
    normalize_no_proxy()
    assert not proxy_in_use(GATEWAY)
    assert os.environ["no_proxy"] == ".sbiologics.com"
    if os.name != "nt":         # Windows의 환경 변수는 대소문자를 가리지 않아 두 이름이 같은 변수다
        assert "NO_PROXY" not in os.environ or os.environ["NO_PROXY"] == ""


def test_dotenv_values_are_normalized_too_and_a_missing_env_file_is_fine(proxied, tmp_path):
    env = tmp_path / ".env"
    env.write_text('NO_PROXY="*.sbiologics.com"\n', encoding="utf-8")
    load_dotenv(env)
    assert not proxy_in_use(GATEWAY)
    load_dotenv(tmp_path / "absent.env")


def test_no_proxy_configured_means_no_proxy_used(monkeypatch):
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    assert not proxy_in_use(GATEWAY)


@pytest.fixture
def refusing_proxy(proxied):
    """CONNECT든 GET·POST든 502로 답하는 사내 프록시."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import threading

    class Refuse(BaseHTTPRequestHandler):
        def refuse(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_error(502)

        do_CONNECT = do_GET = do_POST = refuse

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Refuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name in ("HTTP_PROXY", "HTTPS_PROXY"):
        proxied.setenv(name, f"http://127.0.0.1:{server.server_port}")
    yield proxied
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_a_chat_model_failing_behind_the_proxy_tells_to_set_no_proxy(refusing_proxy, scheme):
    from app import llm
    conn = llm.ModelConnection("primary", "생성", f"{scheme}://gateway.invalid/v1", "secret-key", "m")
    for result in (llm.check_chat(conn), llm.list_models(conn)):
        assert not result["ok"] and "502" in result["error"] and "NO_PROXY" in result["error"], result
        assert "secret-key" not in result["error"]
    refusing_proxy.setenv("NO_PROXY", "gateway.invalid")
    result = llm.list_models(conn)
    assert not result["ok"] and "NO_PROXY" not in result["error"], result


def test_the_standards_screen_shows_the_same_proxy_hint(refusing_proxy, tmp_path):
    from fastapi import HTTPException
    from app.config import Settings
    from app.llm import ModelConnection
    from app.standards import assist
    from main import create_app
    conn = ModelConnection("primary", "생성", "https://gateway.invalid/v1", "secret-key", "m")
    app = create_app(Settings(runtime_dir=tmp_path / "rt", models=(conn,)))
    with pytest.raises(HTTPException) as caught:
        assist.ask(app.state.standards_chat(), "일", {})
    detail = caught.value.detail
    assert caught.value.status_code == 502 and "NO_PROXY" in detail and ".." not in detail, detail


@pytest.mark.parametrize("status, blamed", [(None, True), (403, True), (407, True), (502, True), (400, False), (401, False), (404, False), (429, False)])
def test_only_failures_a_proxy_can_cause_are_blamed_on_it(proxied, status, blamed):
    from app.netenv import proxy_hint
    assert bool(proxy_hint(GATEWAY, status)) is blamed
    proxied.setenv("NO_PROXY", ".sbiologics.com")
    assert proxy_hint(GATEWAY, status) == ""
