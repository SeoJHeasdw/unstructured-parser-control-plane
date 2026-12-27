"""자동 대조(verify)가 너무 많이 잡는지(오탐)·놓치는지(누락)를 합성 말뭉치로 잰다.

  backend/.venv/bin/python scripts/qc-eval/measure.py <말뭉치 폴더>... [--out 보고서.json] [--models <PDF 모델 폴더>] [--cache 파싱.pickle]

--cache: 파싱 결과와 원본 글자를 저장해 두고 다음부터는 대조만 다시 돌린다(대조 규칙을 고치며 반복 측정할 때).
--reread-source: 캐시의 파싱 결과는 그대로 두고 원본 글자만 다시 읽는다(source_text.py를 고쳤을 때).

1) 깨끗한 결과: 실제 서비스 경로로 파싱·대조한 의심 지점(종류·심각도)을 문서마다 모은다. 사람이 하나씩 진짜 오류인지 본다.
2) 심은 오류: 성공한 결과의 한 줄에 실제로 생길 법한 오류를 하나씩 넣고 대조를 다시 돌려, 그 줄에 새 의심 지점이 생기는지 센다.
   글자는 그대로인데 자리가 바뀐 오류(STRUCTURE: 두 행의 값이 서로 바뀜, 빈 칸 밀림, 행 순서, 줄 중복 등)도 심는다.
3) 뜻이 같은 변화: 공백·천 단위 쉼표·굵게 등. 여기서 새 의심 지점이 생기면 과민이다.
--shared: 위의 세 가지 대신, 파서와 원본 글자가 함께 틀린 상황을 잰다. 같은 오류를 결과와 원본 글자에 함께 심은 것이라 둘의 대조는 짚을 수 없고,
  다른 근거로 보는 검증기(app/witness)만 짚을 수 있다. 그 오류를 심은 쪽만 다시 본다.
임시 저장소만 쓴다(runtime/를 건드리지 않음). OCR 모델은 붙이지 않는다(그림·스캔은 대조 대상이 아니라 '판정 불가').
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import copy
import dataclasses
import json
from pathlib import Path
import pickle
import random
import re
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

NUMBER = re.compile(r"(?<![\w.])[-−]?\d+(?:[.,]\d+)*(?![\w])")
DECIMAL = re.compile(r"(?<![\w.])\d+\.\d+(?![\w.])")
NEGATIVE = re.compile(r"(?<![\w])[-−](\d)")
COMPARATOR = {"≤": "≥", "≥": "≤", "<": ">", ">": "<", "±": "+"}
UNITS = [("mg/mL", "mg/L"), ("mL", "L"), ("mg", "g"), ("µg", "mg"), ("μg", "mg"), ("ppm", "ppb"), ("℃", "℉"), ("°C", "°F"),
         ("%", ""), ("kPa", "Pa"), ("bar", "mbar"), ("rpm", "rph"), ("EU", "U"), ("CFU", "CF")]
VERDICTS = [("PASS", "FAIL"), ("FAIL", "PASS"), ("Pass", "Fail"), ("부적합", "적합"), ("적합", "부적합"), ("불합격", "합격"),
            ("합격", "불합격"), ("승인", "반려"), ("Approved", "Rejected"), ("Yes", "No"), ("Conforms", "Does not conform"), ("OK", "NG")]
OCR_LOOKALIKE = {"0": "O", "1": "l", "5": "S", "8": "B"}
WORD = re.compile(r"[A-Za-z]{5,}|[가-힣]{3,}")
TABLE = re.compile(r"^\s*\|")
SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}")
# 콘솔이 만드는 고정 머리글·안내(메일 헤더·첨부 표 머리글, 이탤릭 안내): 원문이 아니므로 오류를 심지 않는다.
CONSOLE_ROWS = re.compile(r"^\s*(?:\|\s*항목\s*\|\s*값\s*\||\|\s*이름\s*\|\s*형식\s*\|\s*크기\s*\|\s*위치\s*\||\|\s*위치\s*\|\s*형식\s*\|\s*크기\s*\|"
                          r"\s*연결\s*\||_\()")


def content_lines(markdown: str) -> list[int]:
    """대조 대상인 본문 줄 번호(제목 표시·구분선·주석·보충 추출 뒤는 뺌)."""
    out = []
    for number, line in enumerate(markdown.split("\n"), start=1):
        if "docops:supplement" in line:
            break
        if not line.strip() or SEPARATOR.match(line) or CONSOLE_ROWS.match(line) or line.lstrip().startswith(("<!--", "#")):
            continue
        out.append(number)
    return out


def _cells(line: str) -> list[str]:
    return line.strip().strip("|").split("|")


def _set_cells(line: str, cells: list[str]) -> str:
    lead = line[: len(line) - len(line.lstrip())]
    return lead + "|" + "|".join(cells) + "|"


def mutate(kind: str, line: str, rng: random.Random) -> str | None:
    """한 줄에 오류 하나. 넣을 자리가 없으면 None."""
    if kind == "digit":
        found = [m for m in NUMBER.finditer(line) if any(ch.isdigit() for ch in m.group(0))]
        if not found:
            return None
        m = rng.choice(found)
        spots = [i for i in range(m.start(), m.end()) if line[i].isdigit()]
        i = rng.choice(spots)
        return line[:i] + str((int(line[i]) + rng.randint(1, 8)) % 10) + line[i + 1:]
    if kind == "decimal":
        found = list(DECIMAL.finditer(line))
        if not found:
            return None
        m = rng.choice(found)
        return line[:m.start()] + m.group(0).replace(".", "", 1) + line[m.end():]
    if kind == "sign":
        m = NEGATIVE.search(line)
        return line[:m.start()] + line[m.start() + 1:] if m else None
    if kind == "comparator":  # 숫자 앞 부등호만(줄 앞 '>'는 Markdown 인용, 링크의 꺾쇠는 문법)
        m = re.search(r"([≤≥<>±])(?=\s?\d)", line)
        return line[:m.start()] + COMPARATOR[m.group(1)] + line[m.end():] if m else None
    if kind == "unit":
        for old, new in UNITS:
            m = re.search(r"(?<=\d)\s?" + re.escape(old) + r"(?![A-Za-z])", line)
            if m:
                return line[:m.start()] + m.group(0).replace(old, new) + line[m.end():]
        return None
    if kind == "verdict":
        for old, new in VERDICTS:
            m = re.search(rf"(?<![\w가-힣]){re.escape(old)}(?![\w가-힣])", line)
            if m:
                return line[:m.start()] + new + line[m.end():]
        return None
    if kind == "ocr_lookalike":
        found = [m for m in NUMBER.finditer(line) if any(ch in OCR_LOOKALIKE for ch in m.group(0))]
        if not found:
            return None
        m = rng.choice(found)
        i = next(i for i in range(m.start(), m.end()) if line[i] in OCR_LOOKALIKE)
        return line[:i] + OCR_LOOKALIKE[line[i]] + line[i + 1:]
    if kind == "word_typo":
        found = list(WORD.finditer(line))
        if not found:
            return None
        m = rng.choice(found)
        word = m.group(0)
        i = rng.randrange(1, len(word) - 1)
        swap = "a" if word[i] != "a" and word[i].isascii() else "가" if word[i] != "가" else "나"
        return line[:m.start() + i] + swap + line[m.start() + i + 1:]
    if kind == "drop_line":
        return "" if len(line.strip()) >= 6 and not TABLE.match(line) else None
    if kind == "drop_row":
        return "| " + " | ".join("" for _ in _cells(line)) + " |" if TABLE.match(line) else None
    if kind == "drop_cell":
        if not TABLE.match(line):
            return None
        cells = _cells(line)
        filled = [i for i, c in enumerate(cells) if c.strip()]
        if not filled:
            return None
        cells[rng.choice(filled)] = " "
        return _set_cells(line, cells)
    if kind == "swap_cells":
        if not TABLE.match(line):
            return None
        cells = _cells(line)
        pairs = [(i, j) for i in range(len(cells)) for j in range(i + 1, len(cells)) if cells[i].strip() and cells[j].strip()
                 and cells[i].strip() != cells[j].strip()]
        if not pairs:
            return None
        i, j = rng.choice(pairs)
        cells[i], cells[j] = cells[j], cells[i]
        return _set_cells(line, cells)
    if kind == "extra_number":
        if TABLE.match(line):
            cells = _cells(line)
            i = rng.randrange(len(cells))
            cells[i] = cells[i].rstrip() + " 37.4 "
            return _set_cells(line, cells)
        return line.rstrip() + " 37.4"
    # 뜻이 같은 변화(잡으면 과민)
    if kind == "benign_spaces":
        return re.sub(r"(\S) (\S)", r"\1  \2", line, count=3) if " " in line.strip() else None
    if kind == "benign_thousands":
        m = re.search(r"(?:^|(?<=[\s|(:]))(\d{4,})(?=$|[\s|)%])", line)
        return line[:m.start()] + f"{int(m.group(1)):,}" + line[m.end():] if m and not m.group(1).startswith("0") else None
    if kind == "benign_bold":
        m = re.search(r"[A-Za-z가-힣]{3,}", line)
        return line[:m.start()] + "**" + m.group(0) + "**" + line[m.end():] if m and not TABLE.match(line) else None
    if kind == "benign_padding":
        return re.sub(r"\s*\|\s*", " | ", line).strip() if TABLE.match(line) else None
    if kind == "benign_minus":
        m = re.search(r"(?<![\w])-(\d)", line)
        return line[:m.start()] + "−" + line[m.start() + 1:] if m else None
    raise ValueError(kind)


ERRORS = ("digit", "decimal", "sign", "comparator", "unit", "verdict", "ocr_lookalike", "word_typo", "drop_line", "drop_row",
          "drop_cell", "swap_cells", "extra_number")
BENIGN = ("benign_spaces", "benign_thousands", "benign_bold", "benign_padding", "benign_minus")


STRUCTURE = ("swap_between_rows", "copy_between_rows", "join_digits", "split_digits", "shift_column", "merge_cells", "swap_row_order", "duplicate_line")


def restructure(kind: str, lines: list[str], number: int, others: list[int], rng: random.Random) -> tuple[list[str], list[int]] | None:
    """글자보다 자리가 틀린 오류. (바꾼 결과 줄 전체, 손댄 줄 번호). 넣을 자리가 없으면 None. others: 본문 줄 번호."""
    line, new = lines[number - 1], lines[:]
    if kind == "join_digits":
        new[number - 1] = re.sub(r"(?<=\d) +(?=\d)", "", line, count=1)
        return (new, [number]) if new[number - 1] != line and "](" not in line else None
    if kind == "split_digits":
        found = [m for m in re.finditer(r"(?<![\d.,A-Za-z%/\\-])\d{3,}(?![\d.,A-Za-z%-])", line)] if "](" not in line else []
        if not found:
            return None
        m = rng.choice(found)
        at = rng.randrange(m.start() + 1, m.end())
        new[number - 1] = line[:at] + " " + line[at:]
        return new, [number]
    if kind == "duplicate_line":
        return (lines[:number] + [line] + lines[number:], [number, number + 1]) if len(line.strip()) >= 6 else None
    if not TABLE.match(line):
        return None
    cells = _cells(line)
    if kind == "shift_column":
        spots = [i for i in range(len(cells) - 1) if bool(cells[i].strip()) != bool(cells[i + 1].strip())]
        if not spots:
            return None
        i = rng.choice(spots)
        cells[i], cells[i + 1] = cells[i + 1], cells[i]
        new[number - 1] = _set_cells(line, cells)
        return new, [number]
    if kind == "merge_cells":
        spots = [i for i in range(len(cells) - 1) if cells[i].strip() and cells[i + 1].strip()]
        if not spots:
            return None
        i = rng.choice(spots)
        cells[i], cells[i + 1] = f" {cells[i].strip()} {cells[i + 1].strip()} ", " "
        new[number - 1] = _set_cells(line, cells)
        return new, [number]
    below = next((n for n in range(number + 1, min(number + 4, len(lines) + 1)) if n in others and TABLE.match(lines[n - 1])), None)
    if below is None:
        return None
    other = _cells(lines[below - 1])
    if kind == "swap_row_order":
        if other == cells or below != number + 1:
            return None
        new[number - 1], new[below - 1] = lines[below - 1], line
        return new, [number, below]
    columns = [i for i in range(min(len(cells), len(other))) if cells[i].strip() and other[i].strip() and cells[i].strip() != other[i].strip()]
    if len(cells) != len(other) or len(columns) < 2:  # 한 열만 다르면 그 열을 바꾼 것은 행 순서를 바꾼 것과 같다
        return None
    i = rng.choice(columns)
    if kind == "copy_between_rows":
        cells[i] = other[i]
        new[number - 1] = _set_cells(line, cells)
        return new, [number]
    cells[i], other[i] = other[i], cells[i]
    new[number - 1], new[below - 1] = _set_cells(line, cells), _set_cells(lines[below - 1], other)
    return new, [number, below]


def moved_locations(locations: list[dict], number: int) -> list[dict]:
    """number줄 바로 뒤에 한 줄이 끼었을 때의 위치 기록(파서라면 그 결과에 맞게 남겼을 위치)."""
    return [{**loc, "start_line": loc["start_line"] + (loc["start_line"] > number),
             "end_line": loc["end_line"] + (loc["end_line"] > number or (loc["end_line"] == number and loc["start_line"] < number))} for loc in locations or []]


def touches(spot: dict, number: int, before: str, after: str) -> bool:
    """새 의심 지점이 바꾼 줄을 가리키는지: 그 줄 근처(빠진 글은 '있어야 할 자리 앞 줄'에 붙는다)이거나, 가리킨 글이 바꾼 글과 겹친다."""
    from app.verify_rules.normalize import compact
    line, end = spot.get("line"), spot.get("line_end") or spot.get("line")
    if line is None or line - 3 <= number <= (end or line) + 3:
        return True
    hit, made = compact(spot.get("source_hit") or ""), compact(spot.get("result_hit") or "")
    return bool(hit and (hit in compact(before) or compact(before) in hit)) or bool(made and made in compact(after))


def signature(spot: dict) -> tuple:
    return (spot["kind"], spot.get("unit"), spot.get("ref"), spot.get("source_hit"), spot.get("result_hit"), spot.get("line"))


def shared_errors(cases: list[dict], per_kind: int, rng: random.Random) -> list[dict]:
    """파서와 원본 글자가 함께 틀린 것을 다른 근거로 보는 검증기가 짚는지. 뜻이 같은 변화에는 조용한지도 센다."""
    from app.verify_rules.result import ResultView
    from app.witness import look

    out = []
    for case in cases:
        if "source" not in case:
            continue
        source, base = case["source"], case["markdown"]
        source.origin = ROOT / case["file"]
        lines, candidates = base.split("\n"), content_lines(base)
        whole = ResultView(source, base, case["locations"], case["format"])
        baseline: dict[str, Counter] = {}

        def seen(markdown: str, unit, change: tuple[str, str] | None = None, locations: list[dict] | None = None):
            one = dataclasses.replace(source, units=[both_wrong(unit, *change) if change else unit])
            report = look(one, ResultView(one, markdown, case["locations"] if locations is None else locations, case["format"]), case["format"], case["evidence"])
            return Counter((spot["kind"], spot["message"]) for spot in report.findings) if report else None

        for kind in ERRORS + STRUCTURE + BENIGN:
            order, done = candidates[:], 0
            rng.shuffle(order)
            for number in order:
                if done >= per_kind:
                    break
                unit = whole.unit_of_line(number)
                if unit is None or unit.kind in ("scan", "hidden_text", "garbled", "hidden", "empty"):
                    continue
                if kind in STRUCTURE:
                    made = restructure(kind, lines, number, candidates, rng)
                    if made is None:
                        continue
                    edited = made[0]
                else:
                    changed = mutate(kind, lines[number - 1], rng)
                    if changed is None or changed == lines[number - 1]:
                        continue
                    edited = [*lines[:number - 1], changed, *lines[number:]]
                if unit.key not in baseline:
                    first = seen(base, unit)
                    if first is None:
                        break
                    baseline[unit.key] = first
                done += 1
                after = seen("\n".join(edited), unit, (lines[number - 1], edited[number - 1]), moved_locations(case["locations"], number) if len(edited) != len(lines) else None)
                new = after - baseline[unit.key]
                out.append({"file": case["file"], "format": case["format"], "kind": kind, "line": number, "place": "table" if TABLE.match(lines[number - 1]) else "text",
                            "before": lines[number - 1][:160], "after": edited[number - 1][:160], "caught": bool(new), "found": [f"{a}: {b[:110]}" for a, b in list(new)[:2]]})
    return out


def both_wrong(unit, before: str, after: str):
    """원본 글자의 같은 줄에도 같은 오류를 넣은 단위. 검증기 가운데 원본 글자의 칸을 읽는 것(XLSX)이 정답을 미리 알지 못하게 한다."""
    old, new = [" ".join(cell.split()) for cell in _cells(before)], [" ".join(cell.split()) for cell in _cells(after)]
    changed = {a: b for a, b in zip(old, new) if a and a != b} if len(old) == len(new) else {}
    if not changed:
        return unit
    unit = copy.deepcopy(unit)
    for line in unit.lines:
        shown = [str(cell.get("value") or "") for cell in line.cells or []]
        if shown and all(value in shown for value in changed):
            for cell in line.cells:
                cell["value"] = changed.get(str(cell.get("value") or ""), cell.get("value"))
            line.cells = [cell for cell in line.cells if cell["value"]]
            break
    return unit


def shared_summary(rows: list[dict]) -> dict:
    out: dict = {}
    for name, kinds in (("errors", ERRORS + STRUCTURE), ("benign", BENIGN)):
        table: dict[str, dict] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
        for row in rows:
            if row["kind"] in kinds:
                cell = table[f"{row['format']} {row['place']}"][row["kind"]]
                cell[0] += row["caught"]
                cell[1] += 1
        out[name] = {group: {"all": f"{sum(a for a, _ in cells.values())}/{sum(b for _, b in cells.values())}", **{kind: f"{a}/{b}" for kind, (a, b) in cells.items()}}
                     for group, cells in sorted(table.items())}
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("folders", nargs="+")
    parser.add_argument("--out", default="")
    parser.add_argument("--models", default="")
    parser.add_argument("--per-kind", type=int, default=3, help="문서마다 오류 종류별로 심는 횟수")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--cache", default="", help="파싱 결과 저장 파일(있으면 다시 파싱하지 않음)")
    parser.add_argument("--reread-source", action="store_true", help="캐시를 쓰되 원본 글자는 지금 코드로 다시 읽는다")
    parser.add_argument("--shared", action="store_true", help="파서와 원본 글자가 함께 틀린 오류를 심고 다른 근거로 보는 검증기만 잰다")
    args = parser.parse_args()

    from app.verify import verify as verify_result

    rng = random.Random(args.seed)
    cache = Path(args.cache) if args.cache else None
    if cache and cache.exists():
        cases = pickle.loads(cache.read_bytes())
        if args.reread_source:
            reread_sources(cases)
    else:
        cases = collect(args)
        if cache:
            cache.write_bytes(pickle.dumps(cases))
    if args.shared:
        rows = shared_errors(cases, args.per_kind, rng)
        summary = shared_summary(rows)
        if args.out:
            Path(args.out).write_text(json.dumps({"summary": summary, "mutations": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False, indent=1))
        return 0
    clean, mutations = [], []
    for case in cases:
        row = {k: case[k] for k in ("file", "format", "status", "error_code")}
        clean.append(row)
        if "source" not in case:
            continue

        def run(markdown: str, locations: list[dict] | None = None) -> list[dict]:
            return verify_result(case["source"], markdown, case["locations"] if locations is None else locations, case["parser"], case["format"],
                                 case["evidence"])["spots"]
        base = case["markdown"]
        report_spots = run(base)
        row.update(spots_total=len(report_spots),
                   spots=[{k: s.get(k) for k in ("key", "severity", "kind", "ref", "message", "source_hit", "result_hit", "line")}
                          for s in report_spots])
        before = Counter(signature(s) for s in report_spots)
        lines = base.split("\n")
        candidates = content_lines(base)
        for kind in ERRORS + BENIGN:
            order = candidates[:]
            rng.shuffle(order)
            done = 0
            for number in order:
                if done >= args.per_kind:
                    break
                changed = mutate(kind, lines[number - 1], rng)
                if changed is None or changed == lines[number - 1]:
                    continue
                done += 1
                edited = lines[:]
                edited[number - 1] = changed
                started = time.perf_counter()
                after = run("\n".join(edited))
                counted = Counter(signature(x) for x in after)
                new = [s for s in after if before[signature(s)] <= 0 or counted[signature(s)] > before[signature(s)]]
                near = [s for s in new if touches(s, number, lines[number - 1], changed)]
                mutations.append({"file": row["file"], "format": case["format"], "kind": kind, "line": number,
                                  "before": lines[number - 1][:160], "after": changed[:160],
                                  "new": len(new), "near": len(near), "severity": max((s["severity"] for s in near), key=["low", "medium", "high"].index, default=None),
                                  "spot_kinds": sorted({s["kind"] for s in near}), "ms": round((time.perf_counter() - started) * 1000),
                                  "new_spots": [f"{s['severity']}/{s['kind']} L{s.get('line')}: {s['message'][:110]}" for s in new[:3]]})
        plain_before = Counter((s["kind"], s.get("source_hit"), s.get("result_hit")) for s in report_spots)
        for kind in STRUCTURE:
            order = candidates[:]
            rng.shuffle(order)
            done = 0
            for number in order:
                if done >= args.per_kind:
                    break
                made = restructure(kind, lines, number, candidates, rng)
                if made is None:
                    continue
                done += 1
                edited, touched = made
                left = plain_before.copy()
                new = []
                for spot in run("\n".join(edited), moved_locations(case["locations"], number) if len(edited) != len(lines) else None):
                    key = (spot["kind"], spot.get("source_hit"), spot.get("result_hit"))  # 줄이 끼면 줄 번호가 밀리므로 글로 견준다
                    if left[key] > 0:
                        left[key] -= 1
                    else:
                        new.append(spot)
                near = [s for s in new if s.get("line") is None or any(s["line"] - 1 <= n <= (s.get("line_end") or s["line"]) + 1 for n in touched)]
                mutations.append({"file": row["file"], "format": case["format"], "kind": kind, "line": number, "before": lines[number - 1][:160],
                                  "after": edited[number - 1][:160], "new": len(new), "near": len(near),
                                  "severity": max((s["severity"] for s in near), key=["low", "medium", "high"].index, default=None),
                                  "spot_kinds": sorted({s["kind"] for s in near}), "ms": 0,
                                  "new_spots": [f"{s['severity']}/{s['kind']} L{s.get('line')}: {s['message'][:110]}" for s in new[:3]]})
    summary = summarize(clean, mutations)
    out = {"summary": summary, "clean": clean, "mutations": mutations}
    if args.out:
        Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


def corpus_files(folders: list[str]) -> list[Path]:
    return [p for base in folders for p in sorted(Path(base).rglob("*")) if p.is_file() and not p.name.startswith(".")
            and p.suffix.lower() not in (".json", ".jsonl", ".py", ".pyc", ".md5")]


def relative(path: Path) -> str:
    path = path.resolve()
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)


def collect(args) -> list[dict]:
    return collect_files(corpus_files(args.folders), args.models)


def collect_files(files: list[Path], models: str = "") -> list[dict]:
    """실제 서비스 경로로 파싱하고 대조에 쓰는 입력(원본 글자·결과·위치)을 모은다."""
    from app.config import Settings
    from app.formats import IMAGE_FORMATS
    from app.service import DocumentService, source_dialect

    cases = []
    with tempfile.TemporaryDirectory(prefix="qc-eval-") as folder:
        settings = Settings(runtime_dir=Path(folder), docling_artifacts=Path(models) if models else None)
        for path in (settings.uploads, settings.results, settings.structures, settings.work):
            path.mkdir(parents=True, exist_ok=True)
        service = DocumentService(settings)
        service.repo.initialize()
        for path in files:
            doc = service.store_local(path, "qc-eval")
            _, run_id = service.begin(doc["id"])
            service.process(doc["id"], run_id)
            state = service.get(doc["id"])
            case = {"file": relative(path), "format": state["format"],
                    "status": state["status"], "error_code": state.get("error_code")}
            cases.append(case)
            if state["status"] != "completed" or state["format"] in IMAGE_FORMATS or state["format"] == "SVG":
                continue
            stored = service.parse_run(doc["id"], run_id)
            evidence = stored.get("evidence") or {}
            try:
                _, source = service.source_text(doc["id"], source_dialect(state["format"], evidence))
            except Exception:  # noqa: BLE001 — 원본 글자를 못 읽는 문서는 측정에서 뺀다
                continue
            case.update(source=source, markdown=stored["markdown"], locations=stored["locations"], parser=stored["parser"],
                        evidence=evidence)
    return cases


def reread_sources(cases: list[dict]) -> None:
    """캐시의 원본 글자를 지금 코드(source_text.py)로 다시 읽는다. 파싱 결과는 그대로."""
    from app.config import Settings
    from app.service import source_dialect
    from app.source_text import SourceUnavailable, read_source

    settings = Settings(runtime_dir=Path(tempfile.gettempdir()) / "qc-eval-unused")
    for case in cases:
        if "source" not in case:
            continue
        try:  # 서비스의 자동 대조와 같은 조건(인코딩·숨긴 칸·파싱 설정)으로 읽는다
            case["source"] = read_source(ROOT / case["file"], case["format"], settings, source_dialect(case["format"], case.get("evidence")))
        except SourceUnavailable:
            case.pop("source", None)


def summarize(clean: list[dict], mutations: list[dict]) -> dict:
    checked = [row for row in clean if "spots_total" in row]
    kinds = Counter(spot["kind"] for row in checked for spot in row["spots"])
    by_kind: dict[str, dict] = defaultdict(lambda: {"n": 0, "near": 0, "high": 0, "any_new": 0})
    by_format: dict[str, dict] = defaultdict(lambda: {"n": 0, "near": 0})
    for m in mutations:
        cell = by_kind[m["kind"]]
        cell["n"] += 1
        cell["near"] += m["near"] > 0
        cell["any_new"] += m["new"] > 0
        cell["high"] += m["severity"] == "high"
        if m["kind"] in ERRORS + STRUCTURE:
            by_format[m["format"]]["n"] += 1
            by_format[m["format"]]["near"] += m["near"] > 0
    return {"files": len(clean), "status": dict(Counter(row["status"] for row in clean)), "checked": len(checked),
            "clean_spots_total": sum(row["spots_total"] for row in checked),
            "clean_docs_with_spots": sum(1 for row in checked if row["spots_total"]), "clean_spot_kinds": dict(kinds.most_common()),
            "errors": {k: dict(by_kind[k]) for k in ERRORS + STRUCTURE if k in by_kind}, "benign": {k: dict(by_kind[k]) for k in BENIGN if k in by_kind},
            "errors_by_format": {k: dict(v) for k, v in sorted(by_format.items())}}


if __name__ == "__main__":
    sys.exit(main())
