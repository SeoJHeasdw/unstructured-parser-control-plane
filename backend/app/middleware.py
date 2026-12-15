"""Cross-site request protection and the runtime marker header."""
from urllib.parse import urlsplit
from starlette.responses import JSONResponse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def own_origin(origin: str, host: str) -> bool:
    """이 콘솔을 연 화면에서 온 요청인가. 어느 주소로 접속했든 그 주소의 화면은 통과한다."""
    try:
        parsed = urlsplit(origin)
        if parsed.scheme not in {"http", "https"}:
            return False
        return parsed.hostname in LOCAL_HOSTS or (bool(host) and parsed.netloc.lower() == host.lower())
    except ValueError:
        return False


class OriginGuard:
    """다른 사이트가 사용자의 브라우저를 빌려 API를 부르지 못하게 한다. 접속한 PC는 가리지 않는다."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/api/"):
            headers = dict(scope.get("headers", []))
            origin = headers.get(b"origin", b"").decode("latin-1")
            if origin and not own_origin(origin, headers.get(b"host", b"").decode("latin-1")):
                return await JSONResponse({"detail": "콘솔 화면에서만 사용할 수 있습니다."}, status_code=403)(scope, receive, send)
        return await self.app(scope, receive, send)


RUNTIME_HEADER = b"x-docops-runtime"


class RuntimeHeader:
    """모든 응답에 저장소 표식(x-docops-runtime)을 붙인다."""

    def __init__(self, app, runtime_id: str):
        self.app = app
        self.header = (RUNTIME_HEADER, runtime_id.encode("ascii"))

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_header(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), self.header]}
            await send(message)

        return await self.app(scope, receive, send_with_header)
