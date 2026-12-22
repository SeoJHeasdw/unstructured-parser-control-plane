"""파서 프로세스가 여럿이어도 게이트웨이로 동시에 나가는 OCR 요청은 연결의 동시 호출 수까지다.

자리는 작업 폴더의 잠금 파일이다. 프로세스가 죽으면 OS가 잠금을 풀어 자리가 새지 않는다.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import logging
from pathlib import Path
import threading
import time

from app.filelock import try_lock, unlock

logger = logging.getLogger(__name__)
POLL_SECONDS = 0.05
BEAT_SECONDS = 30
_turn = threading.Lock()  # 한 프로세스에서는 한 스레드만 자리를 찾는다


@contextmanager
def slot(folder: Path, width: int, waiting: Callable[[], None] | None = None) -> Iterator[None]:
    """요청 하나의 자리. waiting: 자리를 오래 기다리는 동안 살아 있다고 알릴 때 부른다."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        handles = [(folder / f"ocr-slot-{number}.lock").open("a+") for number in range(width)]
    except OSError as exc:
        logger.warning("Shared OCR slots unavailable (%s)", type(exc).__name__)
        yield
        return
    held = None
    try:
        beat = time.monotonic()
        with _turn:
            while held is None:
                for handle in handles:
                    try:
                        try_lock(handle)
                    except OSError:
                        continue
                    held = handle
                    break
                else:
                    if waiting and time.monotonic() - beat >= BEAT_SECONDS:
                        beat = time.monotonic()
                        waiting()
                    time.sleep(POLL_SECONDS)
        for handle in handles:
            if handle is not held:
                handle.close()
        yield
    finally:
        if held is not None:
            unlock(held)
        for handle in handles:
            handle.close()
