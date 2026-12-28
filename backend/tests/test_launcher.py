"""Real-process check for port fallback and reopening an existing console."""
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

from app.code_version import code_version
from app.config import runtime_id


def test_launch_on_occupied_port_and_reuse(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    runtime = tmp_path / "콘솔 데이터"
    env = os.environ | {"DOCOPS_RUNTIME_DIR": str(runtime), "PYTHONUTF8": "1"}
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        start = occupied.getsockname()[1]
        args = [sys.executable, "launch_local.py", str(start), "0"]
        log_path = tmp_path / "console.log"
        log = log_path.open("w", encoding="utf-8")
        process = subprocess.Popen(args, cwd=backend, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 20
            while True:
                assert process.poll() is None, "console exited before startup"
                for port in range(start + 1, min(start + 20, 65536)):
                    conn = HTTPConnection("127.0.0.1", port, timeout=0.2)
                    try:
                        conn.request("GET", "/api/health")
                        response = conn.getresponse()
                        if response.status == 200 and response.getheader("x-docops-runtime") == runtime_id(runtime):
                            break
                    except (HTTPException, OSError):
                        pass
                    finally:
                        conn.close()
                else:
                    assert time.monotonic() < deadline, "console never became ready"
                    time.sleep(0.1)
                    continue
                break
            reopened = subprocess.run(args, env=env, cwd=backend, timeout=10, capture_output=True, encoding="utf-8")
            assert reopened.returncode == 0 and f"127.0.0.1:{port}/" in reopened.stdout
            assert process.poll() is None
            conn = HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                conn.request("GET", "/api/health")
                assert json.loads(conn.getresponse().read())["code"] == code_version()
            finally:
                conn.close()
            # 실행 중인 콘솔이 디스크와 다른 코드로 떠 있으면(업데이트 뒤 이전 창이 남은 경우) 재사용하지 않는다.
            stale = subprocess.run([sys.executable, "-c", "import sys, launch_local; launch_local.CODE = 'other';"
                                    f"sys.exit(launch_local.launch({start}, False))"],
                                   env=env, cwd=backend, timeout=10, capture_output=True, encoding="utf-8")
            assert stale.returncode == 1 and "이전 코드" in stale.stdout and f"127.0.0.1:{port}/" in stale.stdout
            assert process.poll() is None
            conn = HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                conn.request("GET", "/api/live/no-such-route")
                assert conn.getresponse().status == 404
            finally:
                conn.close()
        finally:
            process.terminate()
            process.wait(timeout=10)
            log.close()
        # 실행 창에는 실패한 요청만 남고, 화면이 몇 초마다 부르는 성공한 조회(여기서는 /api/health)는 찍지 않는다.
        printed = log_path.read_text(encoding="utf-8")
        assert '"GET /api/live/no-such-route HTTP/1.1" 404' in printed, printed
        assert "/api/health" not in printed, printed


def test_quiet_access_log_keeps_changes_and_failures():
    import logging
    from launch_local import QuietReads, quiet_access_log

    def line(method, status):
        record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                                   ("127.0.0.1:1", method, "/api/live/changes", "1.1", status), None)
        return QuietReads().filter(record)

    assert [line("GET", 200), line("HEAD", 304), line("GET", 404), line("GET", 500), line("POST", 202), line("DELETE", 200)] == [
        False, False, True, True, True, True]
    access = logging.getLogger("uvicorn.access")
    before = list(access.filters)
    try:
        quiet_access_log({"DOCOPS_ACCESS_LOG": "all"})
        assert access.filters == before
        quiet_access_log({})
        assert any(isinstance(item, QuietReads) for item in access.filters)
    finally:
        access.filters[:] = before


def test_only_matching_code_reopens_the_browser(monkeypatch, capsys):
    import launch_local

    opened = []
    monkeypatch.setattr(launch_local.webbrowser, "open", opened.append)
    for code in (None, "", "other", code_version()):
        monkeypatch.setattr(launch_local, "running_port", lambda *_: (8000, code))
        result = launch_local.launch(8000, True)
        message = capsys.readouterr().out
        if code == code_version():
            assert result == 0 and opened == ["http://127.0.0.1:8000/"]
        else:
            assert result == 1 and not opened
            assert ("이전 코드" if code else "확인할 수 없") in message


def test_windows_listener_survives_a_client_that_leaves_during_accept():
    """접속하던 PC가 Wi-Fi 끊김 등으로 사라지면 Windows의 accept가 WinError 64로 실패한다. 그 뒤의 접속도 받아야 한다."""
    import asyncio
    import uvicorn
    import launch_local

    class Listener(socket.socket):
        failures = 1

        def accept(self):
            if self.failures:
                self.failures -= 1
                gone = super().accept()[0]
                gone.close()
                raise OSError(64, "지정된 네트워크 이름을 더 이상 사용할 수 없습니다")
            return super().accept()

    async def check(listener):
        loop = asyncio.get_running_loop()
        reported = []
        loop.set_exception_handler(lambda _, context: reported.append(context))

        async def answer(reader, writer):
            writer.write(b"ok")
            await writer.drain()
            writer.close()

        async def ask():
            reader, writer = await asyncio.open_connection(*listener.getsockname())
            try:
                return await reader.read()
            except ConnectionError:
                return b""
            finally:
                writer.close()

        async with await asyncio.start_server(answer, sock=listener):
            answers = [await asyncio.wait_for(ask(), 5) for _ in range(3)]
        return answers, reported

    factory = uvicorn.Config("main:app", loop=launch_local.loop_name("win32")).get_loop_factory()
    assert issubclass(factory, asyncio.SelectorEventLoop)  # Windows의 기본 루프(Proactor)는 이 오류에 듣는 소켓을 닫는다
    listener = Listener()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.setblocking(False)
    with listener, asyncio.Runner(loop_factory=factory) as runner:
        answers, reported = runner.run(check(listener))
    assert answers == [b"", b"ok", b"ok"] and len(reported) == 1


def test_launch_hands_the_platform_loop_to_the_server(monkeypatch, tmp_path):
    import launch_local

    seen = {}

    class Server:
        started = True

        def __init__(self, config):
            seen["loop"] = config.loop

        def run(self, sockets):
            pass

    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(tmp_path / "rt"))
    monkeypatch.setattr(launch_local, "running_port", lambda *_: None)
    monkeypatch.setattr(launch_local, "reserve_listener", lambda ports: (socket.socket(), ports.start))
    monkeypatch.setattr(launch_local, "loop_name", lambda: "asyncio:SelectorEventLoop")
    monkeypatch.setattr(launch_local, "quiet_access_log", lambda: None)
    monkeypatch.setattr(launch_local.uvicorn, "Server", Server)
    assert launch_local.launch(8000, False) == 0
    assert seen["loop"] == "asyncio:SelectorEventLoop"
