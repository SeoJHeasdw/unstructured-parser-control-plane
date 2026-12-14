"""데이터 표준만 같은 망에 여는 서버(run --standards). 문서 처리 API·화면은 싣지 않는다.

    python standards_server.py [port] [open_browser 0|1]

DOCOPS_STANDARDS_HOST(기본 0.0.0.0)에서 듣고, DOCOPS_STANDARDS_ALLOW(쉼표로 IP·대역)를 주면 그 PC만 받는다.
사전은 콘솔과 같은 데이터 폴더의 standards/에 둔다.
"""
from __future__ import annotations

import errno
import os
import socket
import sys
import threading
import time
import webbrowser

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

from app.config import Settings
from app.filelock import try_lock, unlock
from app.routers.standards import router
from app.standards.guard import StandardsGuard, parse_allow
from app.standards.store import StandardsStore
from launch_local import quiet_access_log

DEFAULT_PORT = 8800
HOST_ENV = "DOCOPS_STANDARDS_HOST"
ALLOW_ENV = "DOCOPS_STANDARDS_ALLOW"
PAGE = "standards.html"
# 켜져 있는 동안 데이터 폴더에서 잡는다. setup(scripts/console.py)이 이 잠금을 보고 멈춘다.
LOCK = "standards-server.lock"


def create_standards_app(settings: Settings | None = None, allow=()) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="Data Standards", version="0.1.0")
    app.state.standards = StandardsStore(settings.runtime_dir)
    app.add_middleware(StandardsGuard, allow=allow, max_body_bytes=settings.max_upload_bytes)
    app.include_router(router)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "mode": "standards"}

    page = settings.static_dir / PAGE if settings.static_dir else None
    if page is not None and page.is_file():
        app.mount("/assets", StaticFiles(directory=settings.static_dir / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        def home():
            return FileResponse(page, headers={"Cache-Control": "no-cache"})
    return app


def lan_addresses(candidates) -> list[str]:
    """다른 PC가 칠 주소 후보: IPv4만, 루프백·자동 사설(169.254)은 빼고 처음 나온 순서."""
    out: list[str] = []
    for address in candidates:
        if address and address not in out and not address.startswith(("127.", "169.254.", "0.")):
            out.append(address)
    return out


def discover_addresses() -> list[str]:
    found: list[str] = []
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # UDP connect는 패킷을 보내지 않고, 밖으로 나갈 때 쓸 자기 주소만 정한다.
        probe.connect(("10.255.255.255", 1))
        found.append(probe.getsockname()[0])
    except OSError:
        pass
    finally:
        probe.close()
    try:
        found += [info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return lan_addresses(found)


def bind(host: str, port: int) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((host, port))
        listener.listen()
    except OSError as exc:
        listener.close()
        if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) in {10013, 10048}:
            raise OSError(f"{port}번 포트를 이미 쓰고 있습니다. 다른 번호로 실행하세요(예: run --standards {port + 1}).") from None
        raise
    return listener


def banner(port: int, host: str, addresses: list[str], allow, runtime_dir) -> str:
    lines = ["", "데이터 표준 서버 (문서 처리 화면·API는 열지 않음)", f"  이 PC:      http://127.0.0.1:{port}/"]
    if host in {"0.0.0.0", ""}:
        lines += [f"  같은 망:    http://{address}:{port}/" for address in addresses] or ["  같은 망:    이 PC의 IPv4 주소를 찾지 못했습니다. ipconfig로 확인하세요."]
    else:
        lines.append(f"  듣는 주소:  http://{host}:{port}/")
    lines.append("  허용 PC:    " + (", ".join(str(network) for network in allow) if allow else f"같은 망 전체 ({ALLOW_ENV}로 줄일 수 있음)"))
    lines.append(f"  사전 위치:  {runtime_dir / 'standards'}")
    lines += ["  처음 실행할 때 Windows 방화벽 창이 뜨면 '액세스 허용'을 누르세요.", "  끄기: Ctrl+C", ""]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    port = int(argv[1]) if len(argv) > 1 else DEFAULT_PORT
    browser = len(argv) > 2 and argv[2] == "1"
    settings = Settings.from_env()
    try:
        allow = parse_allow(os.environ.get(ALLOW_ENV, ""))
    except ValueError as exc:
        print(f"[error] {ALLOW_ENV}: {exc}", file=sys.stderr)
        return 1
    if not (settings.static_dir and (settings.static_dir / PAGE).is_file()):
        print("[error] 화면 빌드에 데이터 표준 화면이 없습니다. setup 을 다시 실행하세요.", file=sys.stderr)
        return 1
    host = os.environ.get(HOST_ENV, "0.0.0.0").strip() or "0.0.0.0"
    settings.runtime_dir.mkdir(parents=True, exist_ok=True)
    with (settings.runtime_dir / LOCK).open("a+") as held:
        try:
            try_lock(held)
        except OSError:
            print("[error] 이 데이터 폴더로 데이터 표준 서버가 이미 실행 중입니다. 그 실행 창에 나온 주소를 쓰세요.", file=sys.stderr)
            return 1
        try:
            return serve(settings, host, port, allow, browser)
        finally:
            unlock(held)


def serve(settings: Settings, host: str, port: int, allow, browser: bool) -> int:
    with bind(host, port) as listener:
        print(banner(port, host, discover_addresses(), allow, settings.runtime_dir), flush=True)
        config = uvicorn.Config(create_standards_app(settings, allow), host=host, port=port)
        quiet_access_log()
        server = uvicorn.Server(config)
        if browser:
            def open_when_ready():
                for _ in range(100):
                    if server.started:
                        webbrowser.open(f"http://127.0.0.1:{port}/")
                        return
                    time.sleep(0.25)
            threading.Thread(target=open_when_ready, daemon=True).start()
        server.run(sockets=[listener])
        return 0 if server.started else 1

if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except OSError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
