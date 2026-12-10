"""Real-process check for port fallback and reopening an existing console."""
from http.client import HTTPConnection, HTTPException
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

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
