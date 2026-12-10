"""대조 코드를 옮기거나 정리한 뒤 원장 전체가 같은지 본다(동작을 바꾸지 않는 변경의 확인).

  # 1) 비교 입력: 말뭉치 파싱 캐시(measure.py --cache)와, 시험이 Verifier에 넣는 입력(선택)
  backend/.venv/bin/python scripts/qc-eval/measure.py samples/... --cache 파싱.pickle
  (backend에서) PYTHONPATH=../scripts/qc-eval CAPTURE_OUT=시험입력.pickle .venv/bin/python -m pytest -q -p capture_verify
  # 2) 기준 코드와 새 코드로 같은 입력을 대조
  git archive HEAD backend/app | tar -x -C <기준 폴더>
  backend/.venv/bin/python scripts/qc-eval/same_ledger.py run <기준 폴더>/backend 기준.pickle --cache 파싱.pickle --inputs 시험입력.pickle
  backend/.venv/bin/python scripts/qc-eval/same_ledger.py run backend 새.pickle --cache 파싱.pickle --inputs 시험입력.pickle
  # 3) 비교: 다른 실행 수와 앞의 몇 건(종료 코드 1)
  backend/.venv/bin/python scripts/qc-eval/same_ledger.py diff 기준.pickle 새.pickle

말뭉치 문서는 깨끗한 결과, 근거 없이 대조한 결과, 그림 자리를 35개 덧붙인 결과와, 한 줄에 오류·뜻이 같은 변화를 심은 결과
(measure.mutate, 결과의 깨진 글자, 표 행에 덧붙은 칸, 고정 시드)를 모두 대조한다. 비교하는 것: verify 출력 전체(의심점 JSON·finding ID·S번호·순위·단위 통계·근거·점검·메모)와 판정 상태. 규칙 키(rule_version)는
대조 코드가 바뀌면 바뀌어야 하므로 뺀다. 임시 저장소도 runtime/도 쓰지 않는다.
"""
from __future__ import annotations

import argparse
import difflib
import json
from pathlib import Path
import pickle
import random
import sys

HERE = Path(__file__).resolve().parent


def _mutations():
    from measure import BENIGN, ERRORS, mutate

    def extra(kind, line, rng):
        if kind == "garbled":
            if not line.strip():
                return None
            i = rng.randrange(len(line))
            return line[:i] + "\ufffd" + line[i + 1:]
        if kind == "extra_cell":
            if not line.lstrip().startswith("|"):
                return None
            return line.rstrip() + (" 99.5 |" if line.rstrip().endswith("|") else " | 99.5")
        return mutate(kind, line, rng)
    return ERRORS + BENIGN + ("garbled", "extra_cell"), extra


def run(args) -> int:
    backend = Path(args.backend).resolve()
    sys.path.insert(0, str(backend))
    from app import qc
    from app import verify as verify_module
    if not Path(verify_module.__file__).resolve().is_relative_to(backend):
        raise SystemExit(f"app을 {backend}에서 읽지 못했습니다: {verify_module.__file__}")
    sys.path.append(str(HERE))  # measure.py는 app 뒤에: 같은 이름의 app을 다시 찾지 않게
    from measure import content_lines
    kinds, mutate = _mutations()

    def ledger(source, markdown, locations, parser, fmt, evidence) -> str:
        try:
            out = dict(verify_module.verify(source, markdown, locations, parser, fmt, evidence))
        except Exception as error:  # noqa: BLE001 — 실패도 비교한다
            return f"ERROR {type(error).__name__}: {error}"
        out.pop("rule_version", None)
        state = qc.gate(out["spots"], out["reasons"], {}, 0, 0, omitted=out.get("omitted", 0))
        return json.dumps({"verify": out, "gate": state}, ensure_ascii=False, sort_keys=True, default=str)

    results: dict[str, str] = {}
    for path in args.inputs:
        for index, blob in enumerate(pickle.loads(Path(path).read_bytes())):
            results[f"test:{Path(path).name}:{index}"] = ledger(*pickle.loads(blob))
    for path in args.cache:
        rng = random.Random(7)
        for case in pickle.loads(Path(path).read_bytes()):
            if "source" not in case:
                continue
            key = f"{Path(path).name}:{case['file']}"
            rest = (case["locations"], case["parser"], case["format"], case["evidence"])
            base = case["markdown"]
            results[key] = ledger(case["source"], base, *rest)
            # 근거가 없는 실행(예전 버전에서 파싱), 그림 자리가 상한(30)보다 많은 결과
            results[f"{key}#no_evidence"] = ledger(case["source"], base, case["locations"], case["parser"], case["format"], {})
            results[f"{key}#many_images"] = ledger(case["source"], base + "\n" + "\n\n".join(["<!-- image -->"] * 35), *rest)
            lines = base.split("\n")
            for kind in kinds:
                order = content_lines(base)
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
                    results[f"{key}#{kind}:{number}"] = ledger(case["source"], "\n".join(edited), *rest)
    Path(args.out).write_bytes(pickle.dumps(results))
    findings = sum(len(json.loads(v)["verify"]["spots"]) for v in results.values() if not v.startswith("ERROR"))
    print(f"대조 {len(results):,}건 · 의심점 {findings:,}건 · 오류 {sum(1 for v in results.values() if v.startswith('ERROR'))}건 → {args.out}")
    return 0


def diff(args) -> int:
    a = pickle.loads(Path(args.a).read_bytes())
    b = pickle.loads(Path(args.b).read_bytes())
    different = [k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
    kinds: dict[str, int] = {}
    for value in a.values():
        if not value.startswith("ERROR"):
            for spot in json.loads(value)["verify"]["spots"]:
                kinds[spot["kind"]] = kinds.get(spot["kind"], 0) + 1
    print(f"대조 {len(a):,} / {len(b):,}건 · 의심점 {sum(kinds.values()):,}건({len(kinds)}종) · 다름 {len(different):,}건")

    def pretty(value):
        if value is None or value.startswith("ERROR"):
            return [str(value)]
        return json.dumps(json.loads(value), ensure_ascii=False, indent=1).splitlines()
    for key in different[:args.show]:
        print("==", key)
        print("\n".join(list(difflib.unified_diff(pretty(a.get(key)), pretty(b.get(key)), lineterm="", n=1))[:40]))
    return 1 if different else 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run", help="입력을 지정한 코드로 대조해 원장을 남긴다")
    one.add_argument("backend", help="app 패키지가 든 backend 폴더")
    one.add_argument("out")
    one.add_argument("--cache", action="append", default=[], help="measure.py --cache로 만든 파싱 캐시")
    one.add_argument("--inputs", action="append", default=[], help="capture_verify로 모은 시험 입력")
    one.add_argument("--per-kind", type=int, default=2, help="문서마다 변형 종류별로 심는 횟수")
    two = sub.add_parser("diff", help="두 원장이 같은지")
    two.add_argument("a")
    two.add_argument("b")
    two.add_argument("--show", type=int, default=3)
    args = parser.parse_args()
    return run(args) if args.command == "run" else diff(args)


if __name__ == "__main__":
    raise SystemExit(main())
