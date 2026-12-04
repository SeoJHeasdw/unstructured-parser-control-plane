"""레이아웃 모델 없이 쪽을 띠·단·표로 나눠(ocr_split.py) 영역마다 OCR 모델을 부른다. mode=page면 쪽 전체 한 번.

사용: backend/.venv/bin/python scripts/ocr-bench/band_ocr.py bench-data/koocr ENGINE BASE_URL MODEL band|page [TEXT_PROMPT] [TABLE_PROMPT]
고객사 PC처럼 PDF·레이아웃 모델을 설치할 수 없는 조건에서 문서 OCR 모델(게이트웨이)만으로 낼 수 있는 품질을 잰다.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sys
import time
from pathlib import Path

BACKEND_DIR = os.environ.get("BACKEND_DIR", str(Path(__file__).resolve().parents[2] / "backend"))
sys.path.insert(0, BACKEND_DIR)
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import Image  # noqa: E402
from ocr_split import split_page  # noqa: E402
from region_ocr import call  # noqa: E402


def main() -> None:
    bench, engine, base_url, model, mode = Path(sys.argv[1]), *sys.argv[2:6]
    text_prompt = sys.argv[6] if len(sys.argv) > 6 else "OCR:"
    table_prompt = sys.argv[7] if len(sys.argv) > 7 else "Table Recognition:"
    rows = {json.loads(line)["id"]: json.loads(line) for line in open(bench / "manifest.jsonl", encoding="utf-8")}
    ids = (bench / "sample_ids.txt").read_text(encoding="utf-8").split()
    out = bench / "pred" / f"{engine}.jsonl"
    done = {json.loads(line)["id"] for line in out.open(encoding="utf-8")} if out.is_file() else set()
    with out.open("a", encoding="utf-8") as handle, ThreadPoolExecutor(4) as pool:
        for index, page_id in enumerate(ids, 1):
            if page_id in done:
                continue
            started = time.perf_counter()
            image = Image.open(bench / rows[page_id]["image"]).convert("RGB")
            if mode == "page":
                jobs = [pool.submit(call, base_url, model, text_prompt, image)]
                kinds = ["page"]
            else:
                regions = split_page(image)
                kinds = [region.kind for region in regions]
                jobs = [pool.submit(call, base_url, model, table_prompt if region.kind == "table" else text_prompt, image.crop(region.box))
                        for region in regions]
            parts = [job.result().strip() for job in jobs]
            text = "\n\n".join(part for part in parts if part)
            seconds = round(time.perf_counter() - started, 1)
            handle.write(json.dumps({"id": page_id, "text": text, "sec": seconds, "regions": len(jobs),
                                     "tables": kinds.count("table")}, ensure_ascii=False) + "\n")
            handle.flush()
            print(f"[{engine}] {index}/{len(ids)} {page_id} {seconds}s regions={len(jobs)} tables={kinds.count('table')} {len(text)}chars", flush=True)


if __name__ == "__main__":
    main()
