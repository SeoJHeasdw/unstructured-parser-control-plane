"""글자가 저장된 실제 PDF의 쪽을 그림으로 바꿔 연결한 모델에 읽히고, 저장된 글자와 견줘 센다. 사람이 정답을 만들지 않아도 된다.

  Windows:  backend\\.venv\\Scripts\\python scripts\\ocr-real-check.py <PDF나 폴더> [--worn] [--limit 10] [--pages 2] [--out 폴더]
  Mac:      backend/.venv/bin/python scripts/ocr-real-check.py <PDF나 폴더> [--worn] [--limit 10] [--pages 2] [--out 폴더]

콘솔에 저장한 비전·OCR 모델로 실제 파싱 경로 그대로 읽는다. 문서 OCR 모델을 함께 연결했으면 '비전 모델만'과 '문서 OCR + 비전 모델'을 차례로 돌려 견준다.
틀린 자리마다 원본의 글귀와 모델이 읽은 글을 화면에 보인다(고객 문서의 내용이다). 문서함과 저장한 설정은 바꾸지 않는다(임시 폴더에서 처리).
고른 쪽의 그림은 연결한 게이트웨이로 보낸다.
--worn:  흐림·기울기·얼룩을 더해 스캔한 종이처럼 만든다.
--limit: 폴더에서 무작위로 고를 문서 수(기본 10). --pages는 문서마다 고를 쪽 수(기본 2). --seed로 같은 쪽을 다시 고른다.
--show:  쪽마다 보일 틀린 자리의 수(기본 8).
--out:   틀린 자리 전부와 두 글의 전문을 이 폴더에 둔다. 문서 내용이 들어 있으니 PC 밖으로 가져가지 않는다.
"""
from __future__ import annotations

import argparse
import dataclasses
import difflib
import hashlib
import html
import importlib.util
import os
from pathlib import Path
import random
import re
import sys
import tempfile
import time
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
FEWEST_CHARS, FEWEST_NUMBERS = 200, 5   # 이보다 글이 적은 쪽은 재지 않는다
PICTURE = 0.03                          # 쪽에서 이만큼 차지하는 그림에는 저장되지 않은 글이 있을 수 있다
NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")
_UNIT = (r"%|°C|°F|ppm|ppb|rpm|psi|bar|cfu|CFU|dB|pH|[cdkmnpuμMG]?(?:mol|Pa|Hz|IU|EU|Da|g|L|l|m|M|S|V|A|W|N|J)(?:/(?:[cdkmnμ]?(?:mol|L|l|g|m)[²³23]?|h|min|s|day|vial|dose))?|시간|분|초|일|개월|년|원|건|개|회|명")
MEASURE = re.compile(rf"(\d+(?:[.,]\d+)*)\s*({_UNIT})(?![A-Za-z])")
KOREAN, LATIN = re.compile(r"[가-힣]{2,}"), re.compile(r"[A-Za-z]{3,}")
COUNTS = (("number", "숫자"), ("measure", "숫자+단위"), ("korean", "한글 낱말"), ("latin", "영문 낱말"))


def plain(text: str) -> str:
    """서식 표시와 콘솔이 덧붙인 줄을 뺀 글. 위첨자·전각은 보통 글자로 맞춘다. 대소문자는 그대로 둔다."""
    from app.format_readers.shape_links import LINKS_LABEL
    lines = [line for line in text.split("\n") if not (line.startswith(">") and ("모델 생성" in line or "도식 연결:" in line or LINKS_LABEL in line))]
    text = re.sub(r"</?su[bp]>", "", "\n".join(lines), flags=re.I)
    text = html.unescape(re.sub(r"<!--.*?-->|</?[A-Za-z][^<>]*>", " ", text, flags=re.S))
    text = re.sub(r"\\(?:times|cdot)\b", "×", re.sub(r"\\(?:mathrm|text|mathbf)\{([^{}]*)\}", r"\1", text))
    return unicodedata.normalize("NFKC", re.sub(r"~~|[*`\\$^{}]", "", text)).replace("µ", "μ").replace("º", "°")


def score(truth: str, answer: str) -> dict:
    """저장된 글자(truth)와 모델이 읽은 글(answer). 같은 값이 되풀이되는 병합 칸 때문에 쪽마다 서로 다른 값만 센다."""
    truth, answer = plain(truth), plain(answer)
    flat = re.sub(r"\s", "", answer)
    values = lambda text: {"".join(found) for found in MEASURE.findall(text)}  # noqa: E731
    numbers, read = set(NUMBER.findall(truth)), set(NUMBER.findall(answer))
    missed = {"number": numbers - read, "measure": values(truth) - values(answer), **{name: {word for word in pattern.findall(truth) if word not in flat} for name, pattern in (("korean", KOREAN), ("latin", LATIN))}}
    total = {"number": len(numbers), "measure": len(values(truth)), "korean": len(set(KOREAN.findall(truth))), "latin": len(set(LATIN.findall(truth)))}
    return {"total": total, "missed": {name: sorted(found) for name, found in missed.items()}, "extra": sorted(read - numbers), "unread": not flat}


def around(text: str, value: str) -> str:
    """값이 처음 나온 자리의 글귀. 값은 [ ]로 묶는다."""
    text = " ".join(re.sub(r"[|]|-{3,}", " ", text).split())
    word = rf"(?<![\d.,:]){re.escape(value)}(?![\d]|[.,:]\d)" if value[0].isdigit() else re.escape(value)
    found = re.search(word, text)
    if found is None:
        return value
    left, right = max(0, found.start() - 18), found.end() + 18
    return ("…" if left else "") + text[left:found.start()] + f"[{found.group()}]" + text[found.end():right] + ("…" if right < len(text) else "")


def mistakes(truth: str, answer: str, got: dict) -> list[str]:
    """틀린 자리마다 '원본의 글귀 → 모델이 읽은 글'. 숫자가 먼저다."""
    truth, answer = plain(truth), plain(answer)
    ours, theirs = re.sub(r"[|]|-{3,}", " ", truth).split(), re.sub(r"[|]|-{3,}", " ", answer).split()
    instead: dict[str, str] = {}            # 원본의 낱말 → 같은 자리에서 모델이 읽은 낱말
    for kind, a, b, c, d in difflib.SequenceMatcher(None, ours, theirs, autojunk=False).get_opcodes():
        if kind == "replace" and max(b - a, d - c) <= 4:
            for at in range(a, b):
                instead.setdefault(ours[at], theirs[c + at - a] if b - a == d - c else " ".join(theirs[c:d]))
    known, left = set(ours), list(got["extra"])
    strangers = [word for word in dict.fromkeys(theirs) if word not in known]
    out, told = [], set()
    for name, label in COUNTS:
        for value in got["missed"][name]:
            if name == "latin" and any(value in measured for measured in got["missed"]["measure"]):
                continue
            if name == "measure":           # 숫자가 이미 틀렸다고 나온 값은 되풀이하지 않는다
                number = MEASURE.match(value).group(1)
                if number in told:
                    continue
                found = next((match.group() for match in MEASURE.finditer(truth) if "".join(match.groups()) == value), value)
                near = re.search(rf"(?<![\d.,]){re.escape(number)}\s*[^\s|]{{0,8}}", answer)
                read = near.group().strip() if near else ""
            else:
                found, holder = value, next((word for word in ours if value in word), value)
                pool = left if name == "number" else strangers
                read = instead.get(holder) or next(iter(difflib.get_close_matches(value if name == "number" else holder, pool, 1, 0.5)), "")
            if name == "number":
                told.add(value)
                left = [number for number in left if number not in NUMBER.findall(read)]
            out.append(f"{label}: {around(truth, found)} → {read[:40] or '(없음)'}")
    return out + [f"원본에 없는 숫자: 모델이 읽은 글 {around(answer, value)}" for value in left]


def choose(path: Path, count: int, chance: random.Random) -> list[int]:
    """저장된 글자가 화면에 보이는 글 전부인 쪽(0부터)."""
    import pypdfium2 as pdfium
    from app.pdf_layers import observe, picture_boxes
    found: list[int] = []
    with pdfium.PdfDocument(path) as pdf:
        order = list(range(len(pdf)))
        chance.shuffle(order)
        for index in order[:40]:
            page = pdf[index]
            textpage = page.get_textpage()
            try:
                text = textpage.get_text_range()
                width, height = page.get_size()
                if page.get_rotation() or len(re.sub(r"\s", "", text)) < FEWEST_CHARS or len(set(NUMBER.findall(text))) < FEWEST_NUMBERS:
                    continue
                if any((right - left) * (top - bottom) > PICTURE * width * height for left, bottom, right, top in picture_boxes(page)):
                    continue
                layers = observe(page, textpage)
                if layers.drawn or layers.regions:
                    continue
                found.append(index)
            finally:
                textpage.close()
                page.close()
            if len(found) == count:
                break
    return sorted(found)


def picture(image, worn: bool, chance: random.Random):
    """종이를 스캔한 것처럼: 조금 기울고 흐리고 얼룩이 있다."""
    from PIL import Image, ImageFilter
    image = image.convert("L")
    if not worn:
        return image
    image = image.rotate(chance.choice((-0.7, 0.7)), resample=Image.Resampling.BICUBIC, fillcolor=255).filter(ImageFilter.GaussianBlur(1.1))
    noise = Image.effect_noise(image.size, 28)
    return Image.blend(image.point([int(30 + value * 0.85) for value in range(256)]), noise, 0.12)


def prepare(path: Path, pages: list[int], folder: Path, worn: bool, chance: random.Random) -> tuple[Path, Path]:
    """(고른 쪽만 든 원본, 같은 쪽을 그림으로 바꾼 PDF)."""
    import pypdfium2 as pdfium
    dots = 150 if worn else 200
    stored, drawn = folder / "stored.pdf", folder / "drawn.pdf"
    with pdfium.PdfDocument(path) as pdf, pdfium.PdfDocument.new() as part:
        part.import_pages(pdf, pages)
        part.save(stored)
        images = []
        for index in pages:
            page = pdf[index]
            try:
                images.append(picture(page.render(scale=dots / 72).to_pil(), worn, chance))
            finally:
                page.close()
    images[0].save(drawn, "PDF", save_all=True, append_images=images[1:], resolution=dots, quality=60 if worn else 92)
    return stored, drawn


def texts(path: Path, settings, pages: int) -> tuple[list[str], dict]:
    """쪽마다 결과의 글, 판정 근거."""
    from app.adapters.pdf_text import parse_pdf_text
    parsed = parse_pdf_text(path, settings)
    lines, out = parsed.markdown.split("\n"), [""] * pages
    for place in parsed.locations:
        out[place.page - 1] = "\n".join(lines[place.start_line - 1:place.end_line])
    return out, parsed.evidence or {}


def without_models(run):
    """모델을 부르지 않고 실행한다."""
    kept = {key: os.environ.pop(key) for key in list(os.environ) if key.startswith(("OCR_", "DOC_OCR_"))}
    try:
        return run()
    finally:
        os.environ.update(kept)


def gather(target: Path, limit: int, count: int, seed: int, worn: bool, folder: Path, settings) -> tuple[list[dict], dict[str, int]]:
    """재 볼 문서(저장된 글자와 그림)와, 뺀 까닭마다 문서 수."""
    from app.adapters.base import ParserError
    found = [target] if target.is_file() else sorted(path for path in target.rglob("*") if path.is_file() and path.suffix.lower() == ".pdf")
    chance = random.Random(seed)
    chance.shuffle(found)
    out, skipped, seen = [], {"같은 파일": 0, "열 수 없음": 0, "잴 수 있는 쪽 없음(스캔·그림 위주)": 0}, set()
    for path in found:
        if len(out) == limit:
            break
        mark = hashlib.sha256(path.read_bytes()).digest()
        if mark in seen:
            skipped["같은 파일"] += 1
            continue
        seen.add(mark)
        place = folder / str(len(out) + 1)
        place.mkdir(exist_ok=True)
        try:
            pages = choose(path, count, chance)
            if pages:
                stored, drawn = prepare(path, pages, place, worn, chance)
                truth = without_models(lambda stored=stored, pages=pages: texts(stored, settings, len(pages))[0])
        except (ParserError, OSError, RuntimeError, ValueError):
            skipped["열 수 없음"] += 1
            continue
        if not pages:
            skipped["잴 수 있는 쪽 없음(스캔·그림 위주)"] += 1
            continue
        out.append({"path": path, "pages": [index + 1 for index in pages], "drawn": drawn, "truth": truth})
    return out, {reason: number for reason, number in skipped.items() if number}


def total(scores: list[dict]) -> dict:
    row = {name: (sum(each["total"][name] - len(each["missed"][name]) for each in scores), sum(each["total"][name] for each in scores)) for name, _ in COUNTS}
    return {**row, "extra": sum(len(each["extra"]) for each in scores), "unread": sum(each["unread"] for each in scores), "pages": len(scores)}


def shown(row: dict) -> str:
    return " · ".join([*(f"{label} {row[name][0]}/{row[name][1]}" for name, label in COUNTS), f"원본에 없는 숫자 {row['extra']}", f"못 읽은 쪽 {row['unread']}"])


def measure(documents: list[dict], settings, details: list[str], most: int) -> dict:
    from app.adapters.base import ParserError
    scores, seconds = [], 0.0
    for number, item in enumerate(documents, 1):
        started = time.perf_counter()
        note = ""
        try:
            answers, _ = texts(item["drawn"], settings, len(item["pages"]))
        except ParserError as exc:
            answers, note = [""] * len(item["pages"]), f" · 실패: {str(exc)[:120]}"
        spent = time.perf_counter() - started
        seconds += spent
        here = [score(truth, answer) for truth, answer in zip(item["truth"], answers)]
        scores += here
        print(f"\n[{number}/{len(documents)}] {item['path'].name} · {len(here)}쪽 · {shown(total(here))} · {spent:.0f}초{note}", flush=True)
        for page, each, truth, answer in zip(item["pages"], here, item["truth"], answers):
            wrong = [] if each["unread"] else mistakes(truth, answer, each)
            for line in [f"{page}쪽을 읽지 못함"] if each["unread"] else [f"{page}쪽 {line}" for line in wrong[:most]]:
                print("    " + line)
            if len(wrong) > most:
                print(f"    {page}쪽 그 밖에 {len(wrong) - most}곳", flush=True)
            details.append("\n".join([f"## [{number}] {item['path'].name} · {page}쪽", *(f"- {line}" for line in wrong or ["읽지 못함" if each["unread"] else "모두 같음"]), "", "### 저장된 글자", truth, "", "### 모델이 읽은 글", answer, ""]))
    return {**total(scores), "seconds": seconds}


def _compare_tool():
    """구성을 고르고 바꾸는 방법은 ocr-check와 같다."""
    spec = importlib.util.spec_from_file_location("ocr_check_script", Path(__file__).with_name("ocr-check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    given = dict(os.environ)
    try:
        return run(argv)
    finally:
        os.environ.clear()
        os.environ.update(given)


def run(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="실제 PDF의 쪽을 그림으로 바꿔 모델에 읽히고 저장된 글자와 견준다.")
    parser.add_argument("target", type=Path, help="PDF 파일이나 폴더")
    parser.add_argument("--worn", action="store_true", help="스캔한 종이처럼 흐리고 기울게 만든다")
    parser.add_argument("--limit", type=int, default=10, help="폴더에서 무작위로 고를 문서 수")
    parser.add_argument("--pages", type=int, default=2, help="문서마다 고를 쪽 수")
    parser.add_argument("--seed", type=int, default=0, help="같은 값이면 같은 쪽을 고른다")
    parser.add_argument("--models", default="", help="비전 모델 자리에 차례로 넣어 견줄 모델 ID(쉼표로 구분)")
    parser.add_argument("--show", type=int, default=8, help="쪽마다 화면에 보일 틀린 자리의 수")
    parser.add_argument("--out", type=Path, help="틀린 자리 전부와 두 글의 전문을 둘 폴더")
    args = parser.parse_args(argv)

    from app.config import Settings
    from app.connection_store import ConnectionStore
    from app.ocr_model import load_models
    tool = _compare_tool()
    settings = Settings.from_env()
    for key, value in ConnectionStore(settings.runtime_dir).environ().items():
        if key.startswith(("OCR_", "DOC_OCR_")):
            os.environ[key] = value
    main_conn, reader = load_models(os.environ)
    models = [name.strip() for name in args.models.split(",") if name.strip()]
    if not main_conn.base_url or not (models or main_conn.model_id):
        print("비전·OCR 모델이 연결되지 않았습니다. 콘솔 '모델 연결 > 비전·OCR 모델'에 저장한 뒤 다시 실행하세요.")
        return 2
    before, rows, details = dict(os.environ), [], []
    with tempfile.TemporaryDirectory(prefix="ocr-real-", ignore_cleanup_errors=True) as temp:
        folder = Path(temp)
        documents, skipped = gather(args.target, args.limit, max(1, args.pages), args.seed, args.worn, folder, dataclasses.replace(settings, runtime_dir=folder / "rt"))
        if not documents:
            print("글자가 저장된 PDF 쪽을 찾지 못했습니다." + "".join(f" {reason} {number}건." for reason, number in skipped.items()))
            return 2
        print(f"문서 {len(documents)}건 · {sum(len(item['pages']) for item in documents)}쪽 · {'스캔처럼 흐리게' if args.worn else '깨끗한 그림'}" + "".join(f" · {reason} {number}건 뺌" for reason, number in skipped.items()), flush=True)
        for at, (vision, extra) in enumerate(tool.combinations(main_conn, reader, models)):
            os.environ.clear()
            os.environ.update(before)
            tool.use(vision, extra)
            name = f"{extra.model_id} + {vision.model_id}" if extra else vision.model_id
            print(f"\n===== 모델 {name}", flush=True)
            details.append(f"# {name}\n")
            rows.append((name, measure(documents, dataclasses.replace(settings, runtime_dir=folder / f"rt{at}"), details, args.show)))
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / f"ocr-real{'-worn' if args.worn else ''}.md").write_text("\n".join(details), encoding="utf-8")
    print("\n옮겨 적을 줄")
    for name, row in rows:
        print(f"{name} | {row['pages']}쪽 | {shown(row)} | 쪽당 {row['seconds'] / row['pages']:.1f}초")
    print("\n'원본에 없는 숫자'에는 잘못 읽은 숫자와 지어낸 숫자가 함께 들어 있습니다." + (" 틀린 자리 전부는 --out 폴더의 파일에 있습니다." if args.out else " 틀린 자리를 모두 보려면 --out <폴더>를 붙입니다."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
