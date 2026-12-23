"""콘솔을 켜 둔 PC가 어디서 느린지 잰다: 메모리와 CPU, 작은 파일 쓰기, 업무 자료 폴더 훑기, 화면이 부르는 조회.

  Windows:  backend\\.venv\\Scripts\\python scripts\\speed-check.py [--port 8000]
  Mac:      backend/.venv/bin/python scripts/speed-check.py [--port 8000]

콘솔을 켜 둔 채 실행한다. 1분 안에 끝난다. 사전과 문서는 바꾸지 않고, 파일·용어 이름은 출력하지 않는다.
데이터 폴더에 작은 임시 파일을 만들었다가 지운다(백신이 파일 쓰기를 늦추는지 본다).
"""
from __future__ import annotations

import argparse
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
GIB = 1024 ** 3
SCAN_SECONDS = 20
REPEAT = 5
API = "/api/standards/"


def pc() -> dict:
    """코어 수, 메모리(GB), 켜 둔 날수, 1초 동안의 CPU 사용률. 알 수 없는 값은 None."""
    found = {"cores": os.cpu_count(), "memory": None, "free": None, "days": None, "cpu": None}
    if os.name != "nt":
        from app.capacity import total_memory
        memory = total_memory()
        found["memory"] = memory and memory / GIB
        found["cpu"] = min(100, 100 * os.getloadavg()[0] / (os.cpu_count() or 1))
        return found
    import ctypes
    from ctypes import wintypes

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), *((name, ctypes.c_ulonglong) for name in (
            "total", "free", "page_total", "page_free", "virtual_total", "virtual_free", "extended"))]

    kernel = ctypes.windll.kernel32
    status = Status(length=ctypes.sizeof(Status))
    if kernel.GlobalMemoryStatusEx(ctypes.byref(status)):
        found.update(memory=status.total / GIB, free=status.free / GIB)
    kernel.GetTickCount64.restype = ctypes.c_ulonglong
    found["days"] = kernel.GetTickCount64() / 86_400_000

    def times():
        parts = [wintypes.FILETIME() for _ in range(3)]
        kernel.GetSystemTimes(*(ctypes.byref(part) for part in parts))
        return [(part.dwHighDateTime << 32) + part.dwLowDateTime for part in parts]

    before = times()
    time.sleep(1)
    idle, system, user = (after - start for after, start in zip(times(), before))
    found["cpu"] = 100 * (1 - idle / (system + user)) if system + user else None
    return found


def write_ms(folder: Path, count=20) -> float:
    """작은 파일 하나를 쓰고 이름을 바꾸고 지우는 시간의 가운데 값(ms)."""
    spent = []
    with tempfile.TemporaryDirectory(prefix="speed-check-", dir=folder) as work:
        for number in range(count):
            path = Path(work) / f"{number}.tmp"
            began = time.perf_counter()
            with path.open("wb") as handle:
                handle.write(b"0" * 4096)
                handle.flush()
                os.fsync(handle.fileno())
            path.rename(path.with_suffix(".txt"))
            path.with_suffix(".txt").unlink()
            spent.append((time.perf_counter() - began) * 1000)
    return statistics.median(spent)


def folder_scan(base: Path) -> dict:
    """폴더와 파일 수, 훑는 데 걸린 초. SCAN_SECONDS를 넘으면 멈추고 partial을 참으로 둔다."""
    began, folders, files, waiting, partial = time.perf_counter(), 0, 0, [base], False
    while waiting:
        if time.perf_counter() - began > SCAN_SECONDS:
            partial = True
            break
        try:
            with os.scandir(waiting.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        folders += 1
                        waiting.append(entry.path)
                    else:
                        files += 1
                        entry.stat()
        except OSError:
            continue
    return {"folders": folders, "files": files, "seconds": time.perf_counter() - began, "partial": partial}


class Console:
    def __init__(self, port: int):
        self.port = port
        self.conn = HTTPConnection("127.0.0.1", port, timeout=60)

    def get(self, path: str):
        """(걸린 ms, 받은 값, 크기)"""
        began = time.perf_counter()
        self.conn.request("GET", path)
        with self.conn.getresponse() as response:
            body = response.read()
            if response.status >= 400:
                raise HTTPException(f"HTTP {response.status}")
        return (time.perf_counter() - began) * 1000, json.loads(body), len(body)

    def measure(self, path: str):
        """첫 응답과 이어지는 응답의 가운데 값(ms), 크기(KB)."""
        first, _, size = self.get(path)
        return first, statistics.median(self.get(path)[0] for _ in range(REPEAT)), size / 1024


def advice(machine: dict, write: float, scan: dict, slowest: float | None, working: list[str]) -> list[str]:
    out = []
    if machine["free"] is not None and machine["free"] < 2:
        out.append("남은 메모리가 2GB보다 적습니다. 안 쓰는 프로그램을 닫거나 PC를 다시 켜고, .env의 DOCOPS_PARSE_WORKERS를 1로 두세요.")
    if machine["days"] is not None and machine["days"] > 7:
        out.append(f"PC를 {machine['days']:.0f}일 동안 다시 켜지 않았습니다. 다시 켠 뒤 이 점검을 한 번 더 돌려 숫자를 비교하세요.")
    if machine["cpu"] is not None and machine["cpu"] > 70:
        out.append("CPU를 70% 넘게 쓰고 있습니다. 작업 관리자에서 콘솔(python) 때문인지 다른 프로그램 때문인지 보세요.")
    if working:
        out.append("콘솔이 뒤에서 일하는 중입니다(" + ", ".join(working) + "). 끝난 뒤 다시 재면 평소 속도입니다.")
    if write > 50:
        out.append("작은 파일 쓰기가 느립니다. 백신의 실시간 검사가 원인일 때가 많습니다. 보안 담당자에게 데이터 폴더의 예외를 문의하세요.")
    if scan["partial"] or scan["seconds"] > 2:
        out.append("업무 자료 폴더 훑기가 느립니다. 네트워크 드라이브라면 이 PC의 디스크로 옮기는 편이 좋습니다.")
    if slowest is not None and slowest > 500:
        out.append("0.5초를 넘는 조회가 있습니다. 위 표에서 느린 줄을 알려 주세요.")
    return out or ["이 PC와 서버에서는 느린 곳이 보이지 않습니다. 쓰는 사람의 PC와 네트워크를 확인하세요."]


def shown(value, unit, digits=0):
    return "알 수 없음" if value is None else f"{value:,.{digits}f}{unit}"


def main() -> int:
    parser = argparse.ArgumentParser(description="콘솔 속도 점검")
    parser.add_argument("--port", type=int, default=8000, help="콘솔 포트 (기본 8000)")
    args = parser.parse_args()
    from app.config import Settings
    settings = Settings.from_env()

    machine = pc()
    print("\n[PC]")
    print(f"  코어 {machine['cores']}개 · 메모리 {shown(machine['memory'], 'GB', 1)} · 남은 메모리 {shown(machine['free'], 'GB', 1)}")
    print(f"  CPU 사용 {shown(machine['cpu'], '%')} · 켜 둔 기간 {shown(machine['days'], '일', 1)} · 함께 파싱하는 문서 {settings.parse_workers}개")
    write = write_ms(settings.runtime_dir if settings.runtime_dir.is_dir() else Path(tempfile.gettempdir()))
    scan = folder_scan(settings.standards_files / "업무자료")
    print("\n[디스크]")
    print(f"  작은 파일 쓰기 {write:.1f}ms")
    print(f"  업무 자료: 폴더 {scan['folders']:,}개, 파일 {scan['files']:,}개, 훑기 {scan['seconds']:.2f}초{' (중간에 멈춤)' if scan['partial'] else ''}")

    console, slowest, working = Console(args.port), None, []
    print("\n[조회]  첫 응답 / 이어지는 응답")
    try:
        design = console.get(API + "designs")[1]
        paths = [("변경 확인", "updates"), ("사전 요약", "dictionary"), ("용어 사전 목록", "dictionary/terms/entries"),
                 ("단어 사전 목록", "dictionary/words/entries"), ("승인 대기", "batches"), ("업무 자료 목록", "sources?scan=false")]
        if design:
            number = design[0]["id"]
            paths += [("원천 매핑 현황", f"designs/{number}?limit=100"), ("신청 작업", f"designs/{number}/registrations")]
        slowest = 0
        for label, path in paths:
            try:
                first, usual, size = console.measure(API + path)
            except HTTPException as exc:
                print(f"  {label}: {exc}")
                console = Console(args.port)
                continue
            slowest = max(slowest, usual)
            print(f"  {label}: {first:.0f} / {usual:.0f}ms · {size:,.0f}KB")
        sync = console.get(API + "sources/progress")[1]
        if sync["running"]:
            working.append(f"업무 자료 읽기 {sync['done']:,}/{sync['total']:,}")
        checks = console.get("/api/live/qc-summary")[1].get("reverify", {})
        if checks.get("state") == "running":
            working.append(f"문서 다시 대조 {checks['done']:,}/{checks['total']:,}")
    except (OSError, HTTPException, ValueError, KeyError) as exc:
        print(f"  {args.port}번 포트의 콘솔에서 답을 받지 못했습니다({type(exc).__name__}). run을 실행하고 포트를 확인하세요.")

    print("\n[볼 것]")
    for line in advice(machine, write, scan, slowest, working):
        print("  - " + line)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
