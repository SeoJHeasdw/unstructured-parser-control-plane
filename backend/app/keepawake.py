"""처리할 문서가 남아 있는 동안 Windows가 절전으로 들어가지 않게 한다. 다른 OS에서는 아무것도 하지 않는다."""
import os

_CONTINUOUS = 0x80000000
_SYSTEM_REQUIRED = 0x00000001


def hold(active: bool) -> None:
    """요청은 부른 스레드에 묶인다: 같은 스레드에서 켜고 끈다."""
    if os.name != "nt":
        return
    import ctypes
    ctypes.windll.kernel32.SetThreadExecutionState(_CONTINUOUS | (_SYSTEM_REQUIRED if active else 0))
