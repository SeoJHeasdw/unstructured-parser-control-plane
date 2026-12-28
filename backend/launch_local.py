"""Start the local console for run.cmd and run.sh (via scripts/console.py run), or open its existing instance."""

import errno
from http.client import HTTPConnection, HTTPException
from importlib.util import find_spec
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser

import uvicorn

from app.code_version import code_version
from app.config import Settings
from app.docling_models import missing_files
from app.standards.folder import configured


HOST = "127.0.0.1"
LISTEN = "0.0.0.0"
RUNTIME_HEADER = "x-docops-runtime"
PORT_COUNT = 20
KEEP_ALIVE_SECONDS = 75  # 화면이 10초마다 확인하므로 그보다 길게 둔다. 짧으면 요청마다 연결을 새로 맺는다.
GRACEFUL_SECONDS = 5  # 열린 스트림(진행 상황 SSE)이 끝나기를 기다리는 시간. 넘기면 연결을 끊고 끈다.
CODE = code_version()


class QuietReads(logging.Filter):
    """Drop access lines for successful reads (GET/HEAD below 400): the screen checks for changes every few seconds.
    Requests that change data and every failure stay. DOCOPS_ACCESS_LOG=all shows everything."""

    def filter(self, record):
        # Uvicorn access records carry (client, method, path, http_version, status).
        if isinstance(record.args, tuple) and len(record.args) == 5:
            method, status = record.args[1], record.args[4]
            return not (method in {"GET", "HEAD"} and isinstance(status, int) and status < 400)
        return True


def quiet_access_log(environ=os.environ):
    if environ.get("DOCOPS_ACCESS_LOG", "").strip().lower() != "all":
        logging.getLogger("uvicorn.access").addFilter(QuietReads())


def legacy_port(lock_path):
    """Find older servers by the listener and lock file held by the same process."""
    def lsof(*args):
        return subprocess.run(
            ["lsof", *args], capture_output=True, text=True, timeout=2
        ).stdout.splitlines()

    try:
        owners = lsof("-t", "--", str(lock_path))
        if not owners:
            return None
        listeners = lsof("-nP", "-a", "-p", ",".join(owners), "-i4TCP", "-sTCP:LISTEN", "-Fn")
    except (OSError, subprocess.TimeoutExpired):
        return None
    for record in listeners:
        address, _, port = record.partition(":")
        if address in {f"n{HOST}", "n*"} and port.isdecimal():
            return int(port)
    return None


def running_port(runtime_dir, ports, runtime_id):
    """(포트, 그 콘솔이 시작할 때의 코드 지문). 응답 대신 리스너로 찾은 콘솔은 지문이 None이다."""
    lock_path = runtime_dir / "server.lock"
    if not lock_path.is_file():
        return None
    for port in ports:
        conn = HTTPConnection(HOST, port, timeout=0.25)
        try:
            conn.request("GET", "/api/health")
            with conn.getresponse() as response:
                if response.status == 200 and response.getheader(RUNTIME_HEADER) == runtime_id:
                    try:
                        code = json.loads(response.read(4096)).get("code", "")
                    except (ValueError, AttributeError):
                        code = ""
                    return port, code
        except (OSError, HTTPException):
            continue
        finally:
            conn.close()
    if sys.platform != "win32":
        port = legacy_port(lock_path)
        return (port, None) if port is not None else None
    return None


def loopback_taken(port):
    # macOS·Windows let a wildcard bind succeed beside a program already holding 127.0.0.1 on that port; the browser would reach it.
    with socket.socket() as probe:
        probe.settimeout(0.2)
        return probe.connect_ex((HOST, port)) == 0


def reserve_listener(ports, host=LISTEN):
    for port in ports:
        if host != HOST and loopback_taken(port):
            continue
        listener = socket.socket()
        try:
            # Exclusive binds on Windows. On POSIX, allow immediate restarts after shutdown.
            if sys.platform == "win32":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((host, port))
            listener.listen()
        except OSError as exc:
            listener.close()
            if exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) in {10013, 10048}:
                continue
            raise
        return listener, port
    raise OSError(f"{ports.start}~{ports[-1]}번 포트가 사용 중입니다. 다른 시작 포트를 지정해 주세요.")


def loop_name(platform=sys.platform) -> str:
    # Windows의 기본 루프(Proactor)는 접속하던 쪽이 accept 전에 끊기면(WinError 64) 듣는 소켓을 닫아, 그 뒤로 아무도 접속하지 못한다.
    return "asyncio:SelectorEventLoop" if platform == "win32" else "auto"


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


def share_banner(port, addresses, folders) -> str:
    lines = [f"  같은 망:    http://{address}:{port}/" for address in addresses] or ["  같은 망:    이 PC의 IPv4 주소를 찾지 못했습니다. ipconfig로 확인하세요."]
    lines += [f"  가져올 폴더: {path}" for path in folders]
    lines.append("  처음 실행할 때 Windows 방화벽 창이 뜨면 '액세스 허용'을 누르세요.")
    return "\n".join(lines)


def open_when_ready(server, url):
    for _ in range(100):
        if server.started:
            webbrowser.open(url)
            return
        time.sleep(0.25)


def launch(requested_port, browser):
    settings = Settings.from_env()
    runtime_dir, runtime_id = settings.runtime_dir, settings.runtime_id
    ports = range(requested_port, min(requested_port + PORT_COUNT, 65536))
    running = running_port(runtime_dir, ports, runtime_id)
    if running is not None:
        port, code = running
        url = f"http://{HOST}:{port}/"
        if code != CODE:
            reason = "이전 코드로 시작했습니다" if code else "코드 버전을 확인할 수 없습니다"
            print(f"[중지] 이미 실행 중인 콘솔({url})은 {reason}. 업데이트를 반영하려면 그 콘솔 창에서 Ctrl+C로 끄거나 "
                  "창을 닫은 뒤 run을 다시 실행하세요.", flush=True)
            return 1
        print(f"[ok] 이미 실행 중인 콘솔을 사용합니다. {url}", flush=True)
        if browser:
            webbrowser.open(url)
        return 0

    if find_spec("docling") is not None and missing_files(settings.docling_artifacts):
        # setup에서 모델을 받지 못한 채 쓰는 경우. 설치 기록이 아니라 지금 파일 상태를 본다.
        print("[안내] PDF 모델 없이 실행합니다: PDF는 글자 층만 읽습니다(표 구조 없음, 스캔 쪽은 OCR 모델 필요). "
              "모델을 넣으려면 huggingface.co 에 접속되는 PC에서 setup --fetch-models 를 실행하거나, "
              "다른 PC에서 만든 모델 ZIP을 setup --models <ZIP 경로> 로 설치하세요.", flush=True)
    listener, port = reserve_listener(ports)
    with listener:
        url = f"http://{HOST}:{port}/"
        if port != requested_port:
            print(f"[setup] {requested_port}번 포트가 사용 중이어서 {port}번 포트로 실행합니다.")
        print(f"\nUnstructured Data Console - {url} (서버 코드 {CODE})", flush=True)
        print(share_banner(port, discover_addresses(), configured(runtime_dir, files=settings.standards_files)), flush=True)
        print("Stop: Ctrl+C\n", flush=True)
        # 저장소 표식(x-docops-runtime)은 앱이 모든 응답에 붙인다(app.middleware.RuntimeHeader).
        config = uvicorn.Config("main:app", host=LISTEN, port=port, loop=loop_name(), timeout_graceful_shutdown=GRACEFUL_SECONDS,
                                timeout_keep_alive=KEEP_ALIVE_SECONDS)  # sets up Uvicorn's loggers, so filter after it
        quiet_access_log()
        server = uvicorn.Server(config)
        if browser:
            threading.Thread(target=open_when_ready, args=(server, url), daemon=True).start()
        # Give Uvicorn the same socket so another process cannot claim the selected port.
        server.run(sockets=[listener])
        return 0 if server.started else 1


if __name__ == "__main__":
    try:
        sys.exit(launch(int(sys.argv[1]), sys.argv[2] == "1"))
    except OSError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
