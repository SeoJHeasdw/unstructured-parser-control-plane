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
