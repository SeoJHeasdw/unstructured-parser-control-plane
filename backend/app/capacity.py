"""이 PC에서 문서를 몇 개까지 함께 파싱할지."""
from __future__ import annotations

import errno
import os

GIB = 1024 ** 3
MIN_FREE_BYTES = 2 * GIB       # 데이터 폴더의 남은 공간이 이보다 적으면 원본을 더 복사하지 않는다
MAX_WORKERS = 16
AUTO_WORKERS = 4
WAITING_WORKERS = 8           # OCR 답을 기다리는 문서까지 함께 둘 때
RESERVED = 4 * GIB             # 운영체제·브라우저·콘솔 서버 몫
PER_WORKER = 1.5 * GIB         # 파서 프로세스 하나의 넉넉한 몫(합성 문서에서 보통 0.3GB, 16만 칸 통합문서 0.9GB)
PER_MODEL_WORKER = 4 * GIB     # PDF 레이아웃·표 모델을 올린 프로세스
HEAVY_BYTES = 30 * 1024 ** 2
HEAVY_WORKBOOK_BYTES = 2 * 1024 ** 2  # 통합문서는 압축을 풀면 커진다: 합성 1.7MB 파일의 최고 메모리 0.9GB, 3.3MB 파일 1.5GB


class DiskFull(Exception):
    """데이터 폴더의 공간이 모자라 원본을 복사하지 않았다. 공간이 생기면 이어서 할 수 있다."""


def size_text(value: float) -> str:
    return f"{value / GIB:.1f}GB" if value >= GIB else f"{value / 1024 ** 2:.0f}MB"


def require_space(free: int, size: int) -> None:
    if free < size + MIN_FREE_BYTES:
        raise DiskFull(f"데이터 폴더의 남은 공간이 {size_text(free)}라 새 파일 등록을 멈췄습니다. 공간이 생기면 이어서 등록합니다.")


def disk_full(exc: OSError) -> bool:
    return exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", None))


def total_memory() -> int | None:
    """물리 메모리(바이트). 알 수 없으면 None."""
    if os.name == "nt":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                        *((name, ctypes.c_ulonglong) for name in ("total", "free", "page_total", "page_free", "virtual_total", "virtual_free", "extended"))]

        status = Status(length=ctypes.sizeof(Status))
        return status.total if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError, AttributeError):
        return None


def parse_workers(setting: str | None = "", *, pdf_models: bool = False) -> int:
    """setting(DOCOPS_PARSE_WORKERS)이 숫자면 그 값, 아니면 코어 절반과 메모리로 정한다(최대 AUTO_WORKERS)."""
    return _fixed(setting) or max(1, min(AUTO_WORKERS, (os.cpu_count() or 2) // 2, _by_memory(pdf_models)))


def waiting_workers(setting: str | None = "", *, pdf_models: bool = False) -> int:
    """OCR 모델의 동시 호출 수가 parse_workers보다 클 때 그 수에 맞춰 늘릴 수 있는 상한. 답을 기다리는 동안은 코어를 쓰지 않아 메모리로만 정한다."""
    return _fixed(setting) or max(parse_workers(pdf_models=pdf_models), min(WAITING_WORKERS, _by_memory(pdf_models)))


def _fixed(setting: str | None) -> int:
    text = (setting or "").strip()
    return min(MAX_WORKERS, int(text)) if text.isdecimal() else 0


def _by_memory(pdf_models: bool) -> int:
    memory = total_memory()
    return int((memory - RESERVED) // (PER_MODEL_WORKER if pdf_models else PER_WORKER)) if memory else 2


def lower_priority() -> None:
    """파서 프로세스가 화면과 사용자의 다른 작업보다 뒤에 돌게 한다."""
    try:
        if os.name == "nt":
            import ctypes
            kernel = ctypes.windll.kernel32
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            kernel.SetPriorityClass.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
            kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
        else:
            os.nice(5)
    except (OSError, AttributeError):
        pass
