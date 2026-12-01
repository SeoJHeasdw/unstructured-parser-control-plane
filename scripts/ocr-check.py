"""연결한 OCR 모델로 합성 확인 문서(samples/ocr-check)를 실제 파싱 경로 그대로 처리해, 있어야 할 글자를 센다.

  Windows:  backend\\.venv\\Scripts\\python scripts\\ocr-check.py [--scans]
  Mac:      backend/.venv/bin/python scripts/ocr-check.py [--scans]

콘솔 '모델 연결 > OCR 모델'에 저장한 값(없으면 .env의 OCR_*)을 읽어 쓴다. 문서함에는 아무것도 남기지 않는다(임시 폴더에서 처리).
--scans: 합성 스캔 5건(COA·교정성적서·현장일지·점검표·명판)의 숫자+단위까지 센다. OCR 모델 비교 보고서와 같은 정답이다.
--show:  읽은 글자 전체를 화면에 보인다.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
SCANS = ("COA-1S", "SCN-1", "SCN-2", "SCN-3", "SCN-4")


def squash(text: str) -> str:
    return "".join(text.split()).replace("℃", "°C").replace("º", "°").replace("μ", "µ").casefold()


def read(service, path: Path) -> tuple[str, list[str], str, float]:
    doc_id = service.store_local(path, "ocr-check")["id"]
    started = time.perf_counter()
    service.enqueue(doc_id)
    while (state := service.get(doc_id))["status"] not in ("completed", "failed", "unsupported"):
        time.sleep(0.2)
    seconds = time.perf_counter() - started
    if state["status"] != "completed":
        return "", [state.get("error") or state["status"]], "실패", seconds
    result = service.result(doc_id)
    return result["markdown"], result.get("warnings") or [], "완료", seconds


def report(service, path: Path, route: str, expect: list[str], show: bool) -> tuple[int, int]:
    text, warnings, state, seconds = read(service, path)
    flat = squash(text)
    missed = [value for value in expect if squash(value) not in flat]
    print(f"\n[{len(expect) - len(missed)}/{len(expect)}] {path.name} · {route} · {state} · {seconds:.1f}초", flush=True)
    if missed:
        print("  결과에 없음: " + " · ".join(missed))
    for warning in warnings:
        print("  경고: " + warning[:150])
    if show:
        print("  " + text.replace("\n", "\n  "))
    return len(expect) - len(missed), len(expect)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="연결한 OCR 모델이 경로마다 글자를 읽는지 확인한다.")
    parser.add_argument("--scans", action="store_true", help="합성 스캔 5건의 숫자+단위까지 센다")
    parser.add_argument("--show", action="store_true", help="읽은 글자 전체를 보인다")
    args = parser.parse_args()

    from app.config import Settings
    from app.connection_store import ConnectionStore
    from app.adapters.ocr import layout_ready
    from app.ocr_model import check_ocr, choose_method, load_ocr
    settings = Settings.from_env()
    for key, value in ConnectionStore(settings.runtime_dir).environ().items():
        if key.startswith("OCR_"):
            os.environ[key] = value
    conn = load_ocr(os.environ)
    if not conn.configured:
        print("OCR 모델이 연결되지 않았습니다. 콘솔 '모델 연결 > OCR 모델'에 저장한 뒤 다시 실행하세요.")
        return 2
    ready = layout_ready(settings)
    method = choose_method(conn, ready)
    print(f"모델 {conn.model_id} · 종류 {conn.kind} · 방식 {method.mode}({method.reason})")
    check = check_ocr(conn, ready)
    print(f"연결 확인: {'됨' if check['ok'] else '안 됨'} · {check['latency_ms']} ms · 답한 모델 {check['model']} · 읽은 글자: {check.get('reply', '')}")
    if check.get("note") or check.get("error"):
        print("  " + (check.get("note") or check["error"]))
    if not check["ok"]:
        return 1

    jobs = [(ROOT / "samples" / "ocr-check" / item["file"], item["route"], item["expect"])
            for item in json.loads((ROOT / "samples" / "ocr-check" / "answers.json").read_text(encoding="utf-8"))]
    if args.scans:
        truth = ROOT / "samples" / "generated" / "ground_truth"
        manifest = {item["file_id"]: item for item in json.loads((truth / "manifest.json").read_text(encoding="utf-8"))}
        for file_id in SCANS:
            gold = json.loads((truth / "gold" / f"{file_id}.json").read_text(encoding="utf-8"))
            jobs.append((ROOT / "samples" / "generated" / "corpus" / manifest[file_id]["path"], f"합성 스캔 {file_id} 숫자+단위", gold.get("numbers_with_units", [])))

    from app.service import DocumentService
    import dataclasses
    hit_total = total = 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        service = DocumentService(dataclasses.replace(settings, runtime_dir=Path(temp)))
        service.start()
        try:
            for path, route, expect in jobs:
                hit, count = report(service, path, route, expect, args.show)
                hit_total, total = hit_total + hit, total + count
        finally:
            service.stop()
    print(f"\n합계 {hit_total}/{total}. 글자가 있는지만 셉니다. 없는 값을 지어냈는지는 --show나 원문 대조로 봐야 합니다.")
    return 0 if hit_total == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
