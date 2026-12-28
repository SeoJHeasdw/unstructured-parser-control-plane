"""실제 PDF에서 '확인하지 못한 PDF 표'를 연결한 OCR 모델에 묻는 설정(pdf_model_tables)이 도움이 되는지 잰다.

  Windows:  backend\\.venv\\Scripts\\python scripts\\table-check.py <PDF나 폴더> [--limit 30] [--out 폴더]
  Mac:      backend/.venv/bin/python scripts/table-check.py <PDF나 폴더> [--limit 30] [--out 폴더]

문서마다 묻지 않은 결과와 물은 결과를 만들어, 물은 표 가운데 같게 읽은 것·모델대로 바꾼 것·다르지만 두고 알린 것·답을 쓸 수 없는 것을 센다.
바꾼 표와 다른 표가 나온 쪽은 사람이 원본과 비교한다. 문서함과 저장한 설정은 바꾸지 않는다(임시 폴더에서 처리).
--limit: 폴더에서 무작위로 고를 문서 수(기본 30). --seed로 같은 문서를 다시 고른다.
--out:   바뀐 문서의 전후 결과(Markdown)를 이 폴더에 둔다. 문서 내용이 들어 있으니 PC 밖으로 가져가지 않는다.
"""
from __future__ import annotations

import argparse
import dataclasses
import os
from pathlib import Path
import random
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
STATES = (("same", "같게 읽음"), ("used", "모델대로 바꿈"), ("differs", "다름(알림)"), ("unread", "답 못 씀"), ("large", "너무 커서 묻지 않음"))


def pick(target: Path, limit: int, seed: int) -> list[Path]:
    if target.is_file():
        return [target]
    found = sorted(path for path in target.rglob("*") if path.is_file() and path.suffix.lower() == ".pdf")
    return sorted(random.Random(seed).sample(found, min(limit, len(found))))


def measure(path: Path, settings) -> dict:
    """문서 하나의 전후. 파싱하지 못하면 error만 있다."""
    from app.adapters.base import ParserError
    from app.adapters.pdf_text import parse_pdf_text
    try:
        before = parse_pdf_text(path, settings, {"pdf_model_tables": "leave"})
        started = time.perf_counter()
        after = parse_pdf_text(path, settings, {"pdf_model_tables": "ask"})
    except ParserError as exc:
        return {"path": path, "error": str(exc)}
    checks = (after.evidence or {}).get("model_checks") or {}
    counts = {state: sum(found.get(state, 0) for found in checks.values()) for state, _ in STATES}
    return {"path": path, "seconds": time.perf_counter() - started, "tables": sum(map(int, ((after.evidence or {}).get("tables") or {}).values())), **counts,
            "pages": {state: [int(page) for page, found in checks.items() if found.get(state)] for state in ("used", "differs")}, "before": before.markdown, "after": after.markdown}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="확인하지 못한 PDF 표를 OCR 모델에 묻는 설정이 도움이 되는지 잰다.")
    parser.add_argument("target", type=Path, help="PDF 파일이나 폴더")
    parser.add_argument("--limit", type=int, default=30, help="폴더에서 무작위로 고를 문서 수")
    parser.add_argument("--seed", type=int, default=0, help="같은 값이면 같은 문서를 고른다")
    parser.add_argument("--out", type=Path, help="바뀐 문서의 전후 결과를 둘 폴더")
    args = parser.parse_args(argv)

    from app.config import Settings
    from app.connection_store import ConnectionStore
    from app.ocr_model import load_models
    settings = Settings.from_env()
    for key, value in ConnectionStore(settings.runtime_dir).environ().items():
        if key.startswith(("OCR_", "DOC_OCR_")):
            os.environ[key] = value
    conn = load_models(os.environ)[0]  # 표의 칸은 비전 모델에 묻는다
    if not conn.configured:
        print("OCR 모델이 연결되지 않았습니다. 콘솔 '모델 연결 > OCR 모델'에 저장한 뒤 다시 실행하세요.")
        return 2
    paths = pick(args.target, args.limit, args.seed)
    if not paths:
        print("PDF를 찾지 못했습니다.")
        return 2
    print(f"모델 {conn.model_id} · 문서 {len(paths)}건", flush=True)
    rows = []
    with tempfile.TemporaryDirectory(prefix="table-check-") as folder:
        local = dataclasses.replace(settings, runtime_dir=Path(folder))
        for number, path in enumerate(paths, 1):
            row = measure(path, local)
            rows.append(row)
            if "error" in row:
                print(f"[{number}] {path.name} · 파싱 실패: {row['error'][:120]}", flush=True)
                continue
            asked = sum(row[state] for state, _ in STATES if state != "large")
            print(f"[{number}] {path.name} · 표 {row['tables']} · 물은 표 {asked} · " + " · ".join(f"{label} {row[state]}" for state, label in STATES) + f" · {row['seconds']:.0f}초", flush=True)
            for state, label in STATES:
                if pages := row["pages"].get(state):
                    print(f"    {label}: " + ", ".join(f"{page}쪽" for page in sorted(pages)))
            if args.out and row["before"] != row["after"]:
                args.out.mkdir(parents=True, exist_ok=True)
                for name in ("before", "after"):
                    (args.out / f"{number:03d}_{path.stem}.{name}.md").write_text(row[name], encoding="utf-8")
    good = [row for row in rows if "error" not in row]
    total = {state: sum(row[state] for row in good) for state, _ in STATES}
    print(f"\n합계: 문서 {len(good)}건 · 표 {sum(row['tables'] for row in good)} · 물은 표 {sum(total.values()) - total["large"]} · " + " · ".join(f"{label} {total[state]}" for state, label in STATES))
    print("'모델대로 바꿈'과 '다름'이 나온 쪽을 원본과 비교해, 바꾼 것이 맞는지와 알린 것이 정말 틀린 표였는지 세어 보세요.")
    print("바꾼 표가 틀렸으면 설정 > 파싱 설정의 '확인하지 못한 PDF 표'를 '그대로 두기'로 바꾸고, 표의 모양을 적어 오세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
