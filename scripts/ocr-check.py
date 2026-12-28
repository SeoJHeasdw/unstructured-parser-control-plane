"""연결한 OCR 모델로 합성 확인 문서(samples/ocr-check)를 실제 파싱 경로 그대로 처리해, 있어야 할 글자와 도식의 연결을 센다.

  Windows:  backend\\.venv\\Scripts\\python scripts\\ocr-check.py [--scans] [--models A,B] [--load]
  Mac:      backend/.venv/bin/python scripts/ocr-check.py [--scans] [--models A,B] [--load]

콘솔 '모델 연결 > 비전·OCR 모델'에 저장한 값(없으면 .env의 OCR_*·DOC_OCR_*)을 읽어 쓴다.
문서 OCR 모델을 함께 연결했으면 '비전 모델만'과 '문서 OCR + 비전 모델'을 차례로 돌려 견준다. 문서함에는 아무것도 남기지 않는다(임시 폴더에서 처리).
--scans:  합성 스캔 5건(COA·교정성적서·현장일지·점검표·명판)의 숫자+단위까지 센다. OCR 모델 비교 보고서와 같은 정답이다.
--models: 비전 모델 자리에 같은 게이트웨이의 여러 모델을 차례로 넣어 문서 OCR 모델 없이 견준다. 저장한 연결은 바꾸지 않는다.
--load:   같은 크기의 그림을 1·2·4·8건씩 동시에 보내 분당 처리 장수를 잰다. 다른 사람이 쓰는 시간에는 돌리지 않는다.
--show:   읽은 글자 전체를 화면에 보인다.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import dataclasses
import io
import json
import os
from pathlib import Path
import re
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
SCANS = ("COA-1S", "SCN-1", "SCN-2", "SCN-3", "SCN-4")
LEVELS = (1, 2, 4, 8, 16)
NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
ARROW = re.compile(r"\s*(?:→|->)\s*")
LINKS_LINE = re.compile(r"^(?:>|-) .*?도식 연결:\s*(.*)$", re.M)  # PDF·그림 파일은 인용문, Office는 보충 추출 목록
PLACE = re.compile(r"^- \[[^\]]*\]", re.M)                          # 보충 추출의 위치 표시('슬라이드 1 그림')


def squash(text: str) -> str:
    return "".join(text.split()).replace("℃", "°C").replace("º", "°").replace("μ", "µ").casefold()


def drawn_links(markdown: str) -> list[tuple[str, str]]:
    """결과의 '도식 연결:' 줄 → (시작, 끝). 선 위의 글 '(예)'는 뺀다."""
    pairs = []
    for line in LINKS_LINE.findall(markdown):
        for part in line.split(" / "):
            ends = [squash(end) for end in ARROW.split(part)]
            ends = ends[:1] + [re.sub(r"^\([^()]*\)(?=.)", "", end) for end in ends[1:]]
            pairs += [pair for pair in zip(ends, ends[1:]) if pair not in pairs]
    return pairs


_ALIKE = str.maketrans({"o": "0", "–": "-", "_": "-", "×": "x"})


def as_written(text: str) -> str:
    """띄어쓰기와 결과의 표시 기호만 빼고, 눈으로 같은 글자(℃와 °C)만 맞춘 글. 대소문자·위첨자·부호는 그대로 둔다."""
    text = re.sub(r"[\s*`\\]", "", text)
    for char, same in (("μ", "µ"), ("℃", "°C"), ("º", "°"), ("～", "~"), ("−", "-"), ("＜", "<"), ("&lt;", "<")):
        text = text.replace(char, same)
    return text


def loose(text: str) -> str:
    """고쳐 쓴 값을 찾는 느슨한 글: 단위 기호·위첨자·부호·닮은 글자의 차이를 접는다."""
    import unicodedata
    return re.sub(r"[^0-9a-z가-힣.,<]", "", unicodedata.normalize("NFKC", as_written(text)).casefold().translate(_ALIKE))


def respelled(values: list[str], markdown: str) -> tuple[list[str], list[str]]:
    """적힌 그대로 옮겨야 하는 글 가운데 (고쳐 쓴 것 '원문 → 결과', 아예 없는 것)."""
    import difflib
    flat, changed, gone = as_written(markdown), [], []
    pieces = [piece.strip() for piece in re.split(r"[|\n]", markdown) if piece.strip()]
    for value in values:
        if as_written(value) in flat:
            continue
        near = max(pieces, key=lambda piece: difflib.SequenceMatcher(None, loose(piece), loose(value)).ratio(), default="")
        if near and difflib.SequenceMatcher(None, loose(near), loose(value)).ratio() >= 0.6:
            changed.append(f"{value} → {near[:40]}")
        else:
            gone.append(value)
    return changed, gone


def score(item: dict, markdown: str) -> dict:
    """글자·연결은 있어야 할 것 중 있는 수, 숫자는 원본에 없는데 결과에 있는 것."""
    flat = squash(markdown)
    links = [(squash(start), squash(end)) for start, end in item.get("links", [])]
    found = drawn_links(markdown)
    body = PLACE.sub("", re.sub(r"<!--.*?-->", "", LINKS_LINE.sub("", markdown), flags=re.S))
    changed, gone = respelled(item.get("exact", []), markdown)
    return {"missed": [*(value for value in item["expect"] if squash(value) not in flat), *gone], "expect": len(item["expect"]) + len(item.get("exact", [])) - len(changed),
            "exact": len(item.get("exact", [])), "respelled": changed,
            "links": len(links), "links_missed": [f"{a} → {b}" for a, b in links if (a, b) not in found],
            "links_extra": [f"{a} → {b}" for a, b in found if links and (a, b) not in links],
            "invented": sorted(set(NUMBER.findall(body)) - set(item["numbers"])) if "numbers" in item else []}


def read(service, path: Path) -> tuple[str, list[str], str, float, dict]:
    doc_id = service.store_local(path, "ocr-check")["id"]
    started = time.perf_counter()
    service.enqueue(doc_id)
    while (state := service.get(doc_id))["status"] not in ("completed", "failed", "unsupported"):
        time.sleep(0.2)
    seconds = time.perf_counter() - started
    if state["status"] != "completed":
        return "", [state.get("error") or state["status"]], "실패", seconds, {}
    result = service.result(doc_id)
    return result["markdown"], result.get("warnings") or [], "완료", seconds, result.get("ocr_timing") or {}


def verdict(row: dict) -> str:
    """비교표의 한 줄을 사람이 할 일로."""
    found = [text for count, text in ((row["failed"], f"처리하지 못한 문서 {row['failed']}건"), (row["invented"], f"원본에 없는 숫자 {row['invented']}개"), (row["respelled"], f"고쳐 쓴 값 {row['respelled']}개"),
                                      (row["expect"] - row["hit"], f"빠지거나 틀린 글자 {row['expect'] - row['hit']}개")) if count]
    if found:
        return "틀린 것이 있습니다: " + " · ".join(found) + ". 위에서 해당 문서의 줄을 보세요."
    return "글자와 숫자를 모두 맞게 읽었습니다. 다음은 실제 스캔본 몇 건을 원본과 비교하세요."


def report(service, item: dict, show: bool) -> dict:
    from app.adapters.ocr import GENERAL_WARNING
    text, warnings, state, seconds, timing = read(service, item["path"])
    got = score(item, text)
    linked = f" · 연결 {got['links'] - len(got['links_missed'])}/{got['links']}" if got["links"] else ""
    print(f"\n[{got['expect'] - len(got['missed'])}/{got['expect']}]{linked} {item['path'].name} · {item['route']} · {state} · {seconds:.1f}초", flush=True)
    for label, values in (("고쳐 쓴 값", got["respelled"]), ("결과에 없음", got["missed"]), ("빠진 연결", got["links_missed"]), ("원본에 없는 연결", got["links_extra"]), ("원본에 없는 숫자", got["invented"])):
        if values:
            print(f"  {label}: " + " · ".join(values))
    for warning in warnings:
        if str(warning) == str(GENERAL_WARNING):      # 범용 모델이면 문서마다 붙는다. 모델 종류는 머리에 적었다
            continue
        print("  경고: " + warning[:150])
    if show:
        print("  " + text.replace("\n", "\n  "))
    return {**got, "failed": state != "완료", "seconds": seconds, "median_ms": timing.get("median_ms")}


def combinations(main, reader, models: list[str]) -> list[tuple]:
    """견줄 (비전 모델, 문서 OCR 모델 또는 None)."""
    if models:
        return [(dataclasses.replace(main, model_id=name), None) for name in models]
    if reader is main:
        return [(main, None)]
    return ([(main, None)] if main.key == "ocr" else []) + [(main, reader)]


def use(main, reader) -> None:
    """파싱은 환경변수의 연결을 읽는다: 이번 구성만 남긴다."""
    if main.key == "ocr":
        os.environ["OCR_MODEL"] = main.model_id
        os.environ["DOC_OCR_BASE_URL"] = reader.base_url if reader else ""
    else:  # 문서 OCR 모델만 연결
        os.environ["DOC_OCR_MODEL"] = main.model_id


def check_model(settings, main, reader, jobs: list[dict], show: bool) -> dict | None:
    """한 구성으로 확인 문서를 모두 처리한다. 연결이 안 되면 None."""
    from app.adapters.ocr import layout_ready
    from app.ocr_model import check_ocr, choose_method
    from app.service import DocumentService
    ready = layout_ready(settings)
    conn = reader or main  # 글자를 읽는 모델
    name = f"{reader.model_id} + {main.model_id}" if reader and reader is not main else conn.model_id
    method = choose_method(conn, ready)
    print(f"\n===== 모델 {name} · 글자 읽기 종류 {conn.kind} · 방식 {method.mode}({method.reason})")
    for each in dict.fromkeys((conn, main)):
        check = check_ocr(each, ready)
        print(f"연결 확인 {each.model_id}: {'됨' if check['ok'] else '안 됨'} · {check['latency_ms']} ms · 답한 모델 {check['model']} · 읽은 글자: {check.get('reply', '')}")
        if check.get("note") or check.get("error"):
            print("  " + (check.get("note") or check["error"]))
        if not check["ok"]:
            return None
    use(main, reader)
    rows = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        service = DocumentService(dataclasses.replace(settings, runtime_dir=Path(temp), parse_workers=1))
        service.start()
        try:
            for item in jobs:
                rows.append(report(service, item, show))
        finally:
            service.stop()
    medians = [row["median_ms"] for row in rows if row["median_ms"]]
    return {"model": name, "hit": sum(row["expect"] - len(row["missed"]) for row in rows), "expect": sum(row["expect"] for row in rows),
            "links": sum(row["links"] - len(row["links_missed"]) for row in rows), "links_expect": sum(row["links"] for row in rows),
            "links_extra": sum(len(row["links_extra"]) for row in rows), "invented": sum(len(row["invented"]) for row in rows),
            "respelled": sum(len(row["respelled"]) for row in rows), "exact": sum(row["exact"] for row in rows),
            "failed": sum(row["failed"] for row in rows), "seconds": sum(row["seconds"] for row in rows),
            "median": statistics.median(medians) / 1000 if medians else 0.0}


def load_pictures(count: int) -> list[bytes]:
    """같은 크기의 서로 다른 그림. 같은 그림이면 서버가 앞의 답이나 계산을 다시 쓸 수 있다."""
    from PIL import Image, ImageDraw
    with Image.open(ROOT / "samples" / "ocr-check" / "01_그림파일.png") as base:
        page = base.convert("RGB")
    out = []
    for number in range(count):
        picture = page.copy()
        ImageDraw.Draw(picture).rectangle((4 + number * 7, 4, 8 + number * 7, 8), fill="black")
        buffer = io.BytesIO()
        picture.save(buffer, "PNG")
        out.append(buffer.getvalue())
    return out


def measure_load(conn, top: int) -> list[dict]:
    """동시 요청 수마다 분당 처리 장수. 실패가 나오면 더 올리지 않는다."""
    from app.ocr_model import OcrError, recognize
    levels = [level for level in LEVELS if level <= top]
    pictures = iter(load_pictures(sum(max(4, 2 * level) for level in levels)))

    def ask(png: bytes) -> tuple[float, bool]:
        started = time.perf_counter()
        try:
            recognize(conn, png, conn.page_prompt, attempts=1)
        except OcrError as exc:
            print("  실패: " + str(exc)[:150])
            return time.perf_counter() - started, False
        return time.perf_counter() - started, True

    print(f"\n동시 요청별 처리량 · {conn.model_id}")
    rows = []
    for level in levels:
        batch = [next(pictures) for _ in range(max(4, 2 * level))]
        started = time.perf_counter()
        with ThreadPoolExecutor(level) as pool:
            done = list(pool.map(ask, batch))
        wall = time.perf_counter() - started
        ok = sum(1 for _, good in done if good)
        rows.append({"level": level, "per_minute": ok / wall * 60, "median": statistics.median(seconds for seconds, _ in done), "failed": len(done) - ok})
        print(f"  동시 {level:>2}건: 분당 {rows[-1]['per_minute']:.1f}장 · 한 장 중앙값 {rows[-1]['median']:.1f}초 · 실패 {rows[-1]['failed']}건", flush=True)
        if rows[-1]["failed"]:
            break
    return rows


def best_level(rows: list[dict]) -> dict | None:
    """처리량이 10% 넘게 늘어난 마지막 단계. 실패가 난 단계는 고르지 않는다."""
    best = None
    for row in rows:
        if not row["failed"] and (best is None or row["per_minute"] > best["per_minute"] * 1.1):
            best = row
    return best


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="연결한 OCR 모델이 경로마다 글자와 도식을 읽는지 확인한다.")
    parser.add_argument("--scans", action="store_true", help="합성 스캔 5건의 숫자+단위까지 센다")
    parser.add_argument("--models", default="", help="같은 게이트웨이에서 견줄 모델 ID(쉼표로 구분). 비우면 연결에 저장한 모델")
    parser.add_argument("--load", nargs="?", type=int, const=8, default=0, metavar="최대", help="동시 요청 수를 올리며 분당 처리 장수를 잰다(기본 8건까지)")
    parser.add_argument("--show", action="store_true", help="읽은 글자 전체를 보인다")
    args = parser.parse_args()

    from app.config import Settings
    from app.connection_store import ConnectionStore
    from app.ocr_model import load_models
    settings = Settings.from_env()
    for key, value in ConnectionStore(settings.runtime_dir).environ().items():
        if key.startswith(("OCR_", "DOC_OCR_")):
            os.environ[key] = value
    main_conn, reader = load_models(os.environ)
    models = [name.strip() for name in args.models.split(",") if name.strip()]
    if not main_conn.base_url or not (models or main_conn.model_id):
        print("OCR 모델이 연결되지 않았습니다. 콘솔 '모델 연결 > 비전·OCR 모델'에 저장한 뒤 다시 실행하세요.")
        return 2

    folder = ROOT / "samples" / "ocr-check"
    jobs = [{**item, "path": folder / item["file"]} for item in json.loads((folder / "answers.json").read_text(encoding="utf-8"))]
    if args.scans:
        truth = ROOT / "samples" / "generated" / "ground_truth"
        manifest = {item["file_id"]: item for item in json.loads((truth / "manifest.json").read_text(encoding="utf-8"))}
        for file_id in SCANS:
            gold = json.loads((truth / "gold" / f"{file_id}.json").read_text(encoding="utf-8"))
            jobs.append({"path": ROOT / "samples" / "generated" / "corpus" / manifest[file_id]["path"], "route": f"합성 스캔 {file_id} 숫자+단위",
                         "expect": gold.get("numbers_with_units", [])})

    rows, loads = [], {}
    planned = combinations(main_conn, reader, models)
    before = dict(os.environ)
    for main, extra in planned:
        os.environ.clear()
        os.environ.update(before)
        if (row := check_model(settings, main, extra, jobs, args.show)) is not None:
            rows.append(row)
            if args.load:
                loads[row["model"]] = best_level(measure_load(extra or main, args.load))

    print("\n모델 | 글자 | 고쳐 쓴 값 | 도식 연결(없는 연결) | 원본에 없는 숫자 | 실패 문서 | 문서 합계 | 요청 한 번 중앙값")
    for row in rows:
        print(f"{row['model']} | {row['hit']}/{row['expect']} | {row['respelled']}/{row['exact']} | {row['links']}/{row['links_expect']}({row['links_extra']}) | {row['invented']}개 | "
              f"{row['failed']}건 | {row['seconds']:.0f}초 | {row['median']:.1f}초")
        if best := loads.get(row["model"]):
            print(f"  동시 호출 수는 {best['level']}건을 권합니다(분당 {best['per_minute']:.0f}장). 이 크기의 그림 1만 장이면 약 {10000 / best['per_minute'] / 60:.1f}시간입니다.")
    for row in rows:
        print(f"\n결론 · {row['model']}: {verdict(row)}")
    print("\n합성 문서로 잰 값입니다. 실제 문서는 숫자와 단위를 원문 대조에서 다시 확인하세요. 읽은 글자 전체는 --show로 봅니다.")
    if any(row["respelled"] for row in rows):
        print("고쳐 쓴 값이 있는 모델은 그림에서 읽은 숫자·단위·문서번호를 원본과 대조하기 전에 쓰지 마세요.")
    good = len(rows) == len(planned) and all(row["hit"] == row["expect"] and not row["invented"] and not row["respelled"] for row in rows)
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
