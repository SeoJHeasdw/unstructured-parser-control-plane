"""같은 망의 다른 PC가 콘솔에 들어올 때의 관문: 데이터 표준 화면과 /api/standards만 열고 나머지는 닫는다.

이 PC(루프백)의 요청은 그대로 지나간다. 허용 IP, 다른 사이트에서 온 쓰기, 요청 크기를 본다. 인증을 대신하지 않는다."""
from __future__ import annotations

import ipaddress
from pathlib import Path
from urllib.parse import unquote, urlsplit

from starlette.responses import FileResponse, JSONResponse

READS = {"GET", "HEAD", "OPTIONS"}


def parse_allow(text: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """'10.20.30.0/24, 10.20.31.7' 같은 허용 목록. 비우면 모두 허용(빈 튜플). 틀린 항목은 ValueError."""
    networks = []
    for part in text.replace(";", ",").replace("\n", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            networks.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            raise ValueError(f"허용 목록의 '{part}'는 IP 주소나 대역(예: 10.20.30.0/24)이 아닙니다.") from None
    return tuple(networks)


def allowed(host: str, networks) -> bool:
    """허용 목록이 비었거나, 이 PC 자신(루프백)이거나, 목록 안이면 허용."""
    if not networks or loopback(host):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    return any(address in network for network in networks)


def same_origin(origin: str, host: str) -> bool:
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(host) and parsed.netloc.lower() == host.lower()


def loopback(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback


def _shared_path(path: str) -> bool:
    return path in ("/", "/api/standards") or path.startswith(("/assets/", "/api/standards/"))


class SharedGate:
    """다른 PC에는 데이터 표준만 연다. page는 그 PC가 '/'에서 받을 화면(standards.html)이다."""

    def __init__(self, app, page: Path | None = None, allow=(), max_body_bytes: int = 100 * 1024 * 1024):
        self.app = app
        self.page = page
        self.allow = tuple(allow)
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        client = scope.get("client")
        host = client[0] if client else ""
        if loopback(host):
            return await self.app(scope, receive, send)
        refuse = lambda status, detail: JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)
        if scope["type"] != "http":
            return await refuse(403, "이 PC에서만 쓸 수 있습니다.")
        if not allowed(host, self.allow):
            return await refuse(403, "이 PC는 데이터 표준 공유의 허용 목록에 없습니다.")
        path, method = scope["path"], scope["method"]
        if not _shared_path(path):
            return await refuse(404, "다른 PC에서는 데이터 표준만 쓸 수 있습니다.")
        if path == "/":
            if method not in ("GET", "HEAD") or self.page is None or not self.page.is_file():
                return await refuse(404, "데이터 표준 화면이 없습니다. 콘솔 PC에서 setup을 다시 실행하세요.")
            return await FileResponse(self.page, headers={"Cache-Control": "no-cache"})(scope, receive, send)
        if method in READS:
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        origin = headers.get(b"origin", b"").decode("latin-1")
        if origin and not same_origin(origin, unquote(headers.get(b"host", b"").decode("latin-1"))):
            return await refuse(403, "이 화면에서만 바꿀 수 있습니다.")
        length = headers.get(b"content-length")
        try:
            if length is not None and int(length) > self.max_body_bytes:
                return await refuse(413, "요청이 너무 큽니다.")
        except ValueError:
            return await refuse(400, "요청 크기를 확인할 수 없습니다.")
        total = 0

        async def limited():
            nonlocal total
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > self.max_body_bytes:
                    return {"type": "http.disconnect"}
            return message

        return await self.app(scope, limited, send)
