"""파서를 콘솔 서버와 다른 프로세스에서 돌린다: 한 문서가 파서를 죽이거나 멈춰도 서버와 대기열은 남는다.

자식 프로세스는 원본을 읽어 결과 파일과 대조 결과를 만들 뿐이고, DB는 서버만 쓴다. 자식은 OCR 호출이 오갈 때마다 살아 있다고 알린다.
"""
from __future__ import annotations

import multiprocessing
import os
import signal
import threading
import time
from pathlib import Path

from app import capacity, ocr_model
from app.adapters.base import ParserError, UnsupportedFormat
from app.config import Settings
from app.contained import unpack
from app.fidelity import OOXML_FORMATS
from app.format_readers.ooxml import check_archive
from app.parsing import ParseEngine
from app.run_plan import source_dialect
from app.source_text import SourceUnavailable, read_source
from app.verify import verify as verify_result

STOP_GRACE_SECONDS = 5  # 콘솔을 끌 때 하던 문서가 끝나기를 기다리는 시간
RECYCLE_AFTER = 300     # 이만큼 처리하면 자식을 새로 띄운다(파서 라이브러리의 메모리가 쌓이지 않게)


class Crashed(Exception):
    """파서 프로세스가 답 없이 끝났다(메모리 부족, 네이티브 라이브러리 충돌)."""


class Stalled(Exception):
    """정해 둔 시간 동안 진행이 없어 파서 프로세스를 끝냈다."""


class Interrupted(Exception):
    """콘솔이 꺼지는 중이라 하던 작업을 버렸다(다음 시작 때 다시 한다)."""


def assess(settings: Settings, path: Path, fmt: str, markdown: str, locations: list, parser: str, evidence: dict) -> tuple[str, object]:
    """원본 글자를 읽어 결과와 대조한다. ("done", 대조 결과) 또는 ("unavailable", 원본을 읽지 못한 이유)."""
    try:
        if fmt in OOXML_FORMATS:
            check_archive(path)
        source = read_source(path, fmt, settings, source_dialect(fmt, evidence))
    except (SourceUnavailable, ParserError) as exc:
        return "unavailable", str(exc)
    except OSError:
        return "unavailable", "저장된 원본을 읽을 수 없습니다."
    return "done", verify_result(source, markdown, locations, parser, fmt, evidence)


def _serve(conn, settings: Settings) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # 콘솔 창의 Ctrl+C는 서버가 받아 정리한다
    capacity.lower_priority()
    lock = threading.Lock()

    def send(message) -> None:
        with lock:
            try:
                conn.send(message)
            except OSError:
                pass  # 서버가 먼저 끝났다: 다음 recv에서 조용히 끝난다

    ocr_model.on_attempt = lambda: send(("beat",))
    engine = ParseEngine(settings)
    while True:
        try:
            task = conn.recv()
        except (EOFError, OSError):
            return
        before = ocr_model.failure_mark()
        try:
            if task[0] == "convert":
                path, fmt, options, policies, target = task[1:]
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as output:
                    value = engine.convert(path, fmt, options, policies, output)
            elif task[0] == "unpack":
                value = unpack(*task[1:])
            else:
                value = assess(settings, *task[1:])
            send(("ok", value, ocr_model.failed_since(before)))
        except ParserError as exc:
            send(("refused", isinstance(exc, UnsupportedFormat), str(exc), exc.code, ocr_model.failed_since(before)))
        except MemoryError:
            return  # 남은 메모리를 믿을 수 없다: 끝내면 서버가 새 프로세스를 띄운다
        except Exception as exc:  # noqa: BLE001 — 예외 문구에는 문서 내용이 섞일 수 있어 종류만 보낸다
            send(("error", type(exc).__name__))


class ParseProcess:
    """파서 프로세스 하나. 한 스레드만 부른다."""

    def __init__(self, settings: Settings, stall_seconds: float, recycle: int = RECYCLE_AFTER, target=_serve):
        self.settings = settings
        self.stall_seconds = stall_seconds
        self.recycle = recycle
        self.target = target
        self._process = None
        self._conn = None
        self._done = 0

    def _start(self) -> None:
        context = multiprocessing.get_context("spawn")
        self._conn, child = context.Pipe()
        self._process = context.Process(target=self.target, args=(child, self.settings), name="docops-parser", daemon=True)
        self._process.start()
        child.close()
        self._done = 0

    def close(self) -> None:
        if self._process is None:
            return
        self._conn.close()
        self._process.join(timeout=1)
        if self._process.is_alive():
            self._process.kill()
            self._process.join(timeout=5)
        self._process = self._conn = None

    def _abort(self) -> None:
        if self._process is not None:
            self._process.kill()
        self.close()

    def call(self, task: tuple, stopping: threading.Event) -> tuple[object, str]:
        """(결과, 잠시 뒤에는 될 수 있는 OCR 실패 'gateway'·'picture'·''). 파서가 거절하면 ParserError·UnsupportedFormat, 그 밖에는 Crashed·Stalled·Interrupted."""
        if self._process is None or not self._process.is_alive():
            self.close()
            self._start()
        try:
            self._conn.send(task)
        except (OSError, ValueError):
            self._abort()
            raise Crashed() from None
        last = time.monotonic()
        stopped_at = None
        while True:
            try:
                if self._conn.poll(0.2):
                    reply = self._conn.recv()
                    if reply[0] == "beat":
                        last = time.monotonic()
                        continue
                    break
            except (EOFError, OSError):
                self._abort()
                raise Crashed() from None
            now = time.monotonic()
            if not self._process.is_alive() and not self._conn.poll(0):
                self._abort()
                raise Crashed()
            if stopping.is_set():
                stopped_at = stopped_at or now
                if now - stopped_at >= STOP_GRACE_SECONDS:
                    self._abort()
                    raise Interrupted()
            if self.stall_seconds and now - last >= self.stall_seconds:
                self._abort()
                raise Stalled()
        self._done += 1
        if self._done >= self.recycle:
            self.close()
        if reply[0] == "ok":
            return reply[1], reply[2]
        if reply[0] == "refused":
            _, unsupported, message, code, transient = reply
            error = (UnsupportedFormat if unsupported else ParserError)(message, code=code)
            error.transient = transient
            raise error
        raise RuntimeError(reply[1])
