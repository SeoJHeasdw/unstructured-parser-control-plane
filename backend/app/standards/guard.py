"""데이터 표준 공유 서버의 요청 보호: 허용 IP, 다른 사이트에서 온 쓰기, 요청 크기. 인증을 대신하지 않는다."""
from __future__ import annotations

import ipaddress
from urllib.parse import unquote, urlsplit

from starlette.responses import JSONResponse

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
    if not networks:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_loopback or any(address in network for network in networks)


def same_origin(origin: str, host: str) -> bool:
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(host) and parsed.netloc.lower() == host.lower()


class StandardsGuard:
    def __init__(self, app, allow=(), max_body_bytes: int = 100 * 1024 * 1024):
        self.app = app
        self.allow = tuple(allow)
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        client = scope.get("client")
        if not allowed(client[0] if client else "", self.allow):
            return await JSONResponse({"detail": "이 PC는 데이터 표준 서버의 허용 목록에 없습니다."}, status_code=403)(scope, receive, send)
        if scope["method"] in READS:
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        origin = headers.get(b"origin", b"").decode("latin-1")
        if origin and not same_origin(origin, unquote(headers.get(b"host", b"").decode("latin-1"))):
            return await JSONResponse({"detail": "이 서버의 화면에서만 바꿀 수 있습니다."}, status_code=403)(scope, receive, send)
        length = headers.get(b"content-length")
        try:
            if length is not None and int(length) > self.max_body_bytes:
                return await JSONResponse({"detail": "요청이 너무 큽니다."}, status_code=413)(scope, receive, send)
        except ValueError:
            return await JSONResponse({"detail": "요청 크기를 확인할 수 없습니다."}, status_code=400)(scope, receive, send)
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
