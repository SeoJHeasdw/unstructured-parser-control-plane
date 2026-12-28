"""사내 프록시 환경에서 게이트웨이 호출이 프록시로 새지 않게 NO_PROXY를 맞춘다.

urllib은 NO_PROXY의 '*.도메인'을 글자 그대로 비교해 우회하지 않는다('.도메인'·'도메인'은 하위 도메인까지 우회한다).
다른 도구용으로 적어 둔 '*.도메인' 항목을 '.도메인'으로 바꿔 urllib이 해석하게 한다.
"""
from __future__ import annotations

from collections.abc import MutableMapping
import os
from urllib import parse, request

_NAMES = ("NO_PROXY", "no_proxy")


def normalize_no_proxy_value(value: str) -> str:
    entries = []
    for entry in value.split(","):
        entry = entry.strip()
        entries.append("." + entry[2:] if entry.startswith("*.") and len(entry) > 2 else entry)
    return ",".join(entries)


def normalize_no_proxy(environ: MutableMapping[str, str] | None = None) -> None:
    environ = os.environ if environ is None else environ
    for name in _NAMES:
        value = environ.get(name)
        if value and "*." in value:
            environ[name] = normalize_no_proxy_value(value)


def proxy_in_use(url: str) -> bool:
    """이 주소를 호출할 때 환경의 프록시를 거치는지."""
    parts = parse.urlsplit(url)
    if not parts.hostname:
        return False
    try:
        return bool(request.getproxies().get(parts.scheme)) and not request.proxy_bypass(parts.netloc)
    except (ValueError, OSError):
        return False


PROXY_HINT = ("콘솔 PC의 프록시를 거쳐 호출했습니다. 사내 게이트웨이는 프록시를 건너뛰어야 하니 .env(환경변수에 이미 있으면 그쪽)의 "
              "NO_PROXY에 게이트웨이 주소(예: auto-router.example.com 또는 .example.com)를 넣고 콘솔을 다시 시작하세요.")


def proxy_hint(url: str, status: int | None) -> str:
    """프록시 때문일 수 있는 실패(응답 없음, 403·407, 5xx)이고 그 호출이 프록시를 거쳤으면 안내, 아니면 빈 글."""
    return PROXY_HINT if (status is None or status >= 500 or status in (403, 407)) and proxy_in_use(url) else ""
