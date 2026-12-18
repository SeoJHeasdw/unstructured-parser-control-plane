"""정답셋(사람·생성 모델이 만든 정답)으로 파서 결과와 자동 대조(verify)를 함께 잰다.

  backend/.venv/bin/python scripts/qc-eval/gold.py [정답 파일·폴더]... [--cache 파싱.pickle] [--out 보고서.json] [--models <PDF 모델 폴더>]

정답을 주지 않으면 samples/qc-gold/*.jsonl과 samples/generated/ground_truth를 읽는다. 형식은 samples/qc-gold/README.md.
정답(사실) 하나마다 네 갈래로 센다.
- 맞음·조용: 파서가 맞고 자동 대조도 그 자리를 짚지 않았다.
- 맞음·짚음: 파서는 맞는데 그 자리에 의심점이 났다(오탐 후보. 같은 줄의 다른 차이일 수 있어 사람이 본다).
- 틀림·잡음: 파서가 틀렸고 그 자리에 의심점이 났다.
- 틀림·놓침: 파서가 틀렸는데 의심점이 없다. 자동 대조만 믿으면 사람이 놓친다.
human 사실(그림·스캔 속 글자처럼 원본 글자 층이 없는 곳)은 자동 대조가 그 단위를 사람 확인으로 돌렸는지 센다.
임시 저장소만 쓴다(runtime/를 건드리지 않음). OCR 모델은 붙이지 않는다.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import pickle
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = ("has", "lacks", "row", "order", "count", "cell")
# 사람 확인으로 돌린 것으로 보는 의심점 종류(그 단위 전체를 사람이 본다)
HUMAN_KINDS = {"scan_ocr", "scan_empty", "image_ocr", "image_unread", "hidden_layer", "hidden_conflict", "source_garbled", "unit_missing",
               "alternative_only"}
DEFAULT_SOURCES = ("samples/qc-gold", "samples/generated/ground_truth")
_GROUPING = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_SCOPE = re.compile(r"^(?:슬라이드|slide)\s*(\d+)", re.I)
_SHEET_RANGE = re.compile(r"^(.+?)!([A-Z]{1,3}\d+)(?::[A-Z]{1,3}\d+)?$")
_CELL = re.compile(r"^([A-Z]{1,3})(\d+)$")
_PAGE_KEY = re.compile(r"^p\d+$")
_SHEET_KEY = re.compile(r"^sheet:")


# ------------------------------------------------------------------ 글 맞추기

def norm(text: str) -> tuple[str, list[bool]]:
    """대조 기준 글(compact)과 글자마다 '앞에 띄어쓰기·표 꾸밈이 있었는지'. 천 단위 쉼표는 뺀다."""
    from app.verify_rules.normalize import compact, fold
    folded = _GROUPING.sub("", fold(text)).replace("µ", "μ")
    out, gaps, gap = [], [], True
    for ch in folded:
        kept = compact(ch)
        if not kept:
            gap = True
            continue
        for k in kept:
            out.append(k)
            gaps.append(gap)
            gap = False
    return "".join(out), gaps


def script(ch: str) -> str:
    if "\uac00" <= ch <= "\ud7a3" or "\u3131" <= ch <= "\u318e":
        return "hangul"
    if ch.isdigit():
        return "digit"
    if ch.isalpha():
        return "latin"  # 로마자·그 밖의 글자: 숫자와 붙으면 한 식별자(EQ01)
    return ""


def joined(text: str, gaps: list[bool], at: int, end: bool) -> bool:
    """at 앞뒤 글자가 한 낱말·한 숫자로 이어지는지. 한글 낱말 끝에는 조사가 붙으므로(설비는·적합함) 끝 경계는 한글끼리 붙어도 끊긴 것으로 본다."""
    if at <= 0 or at >= len(text) or gaps[at]:
        return False
    before, after = text[at - 1], text[at]
    a, b = script(before), script(after)
    if a and b:
        if a == "hangul" and b == "hangul":
            return not end
        return a == b or {a, b} == {"latin", "digit"}
    if before in ".," and at >= 2 and text[at - 2].isdigit() and after.isdigit():
        return True
    return after in ".," and before.isdigit() and at + 1 < len(text) and text[at + 1].isdigit()


def find_word(needle: str, text: str, gaps: list[bool], start: int = 0) -> int:
    """낱말 경계에 맞는 첫 위치(없으면 -1). '적합'은 '부적합' 안에서, '0.5'는 '0.51' 안에서 찾지 않는다."""
    if not needle:
        return -1
    at = text.find(needle, start)
    while at >= 0:
        if not joined(text, gaps, at, end=False) and not joined(text, gaps, at + len(needle), end=True):
            return at
        at = text.find(needle, at + 1)
    return -1


# ------------------------------------------------------------------ 정답 읽기

def load_facts(sources: list[str]) -> list[dict]:
    facts: list[dict] = []
    for source in sources:
        path = (ROOT / source) if not Path(source).is_absolute() else Path(source)
        if path.is_dir() and (path / "manifest.json").is_file() and (path / "gold").is_dir():
            facts.extend(generated_facts(path))
        elif path.is_dir():
            for item in sorted(path.rglob("*.jsonl")):  # 묶음마다 하위 폴더(samples/qc-gold/<묶음>/facts.jsonl)
                facts.extend(read_jsonl(item))
        elif path.suffix == ".jsonl":
            facts.extend(read_jsonl(path))
    seen = Counter(fact["id"] for fact in facts)
    duplicated = [key for key, count in seen.items() if count > 1]
    if duplicated:
        raise SystemExit(f"정답 id가 겹칩니다: {', '.join(duplicated[:10])}")
    return facts


def read_jsonl(path: Path) -> list[dict]:
    facts = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        try:
            fact = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{path.name} {number}줄: JSON이 아닙니다({exc}).") from exc
        problem = invalid(fact)
        if problem:
            raise SystemExit(f"{path.name} {number}줄({fact.get('id')}): {problem}")
        fact.setdefault("set", path.parent.name if path.stem == "facts" else path.stem)
        facts.append(fact)
    return facts


def invalid(fact: dict) -> str:
    if not fact.get("id") or not fact.get("file"):
        return "id와 file이 있어야 합니다."
    check = fact.get("check")
    if check not in CHECKS:
        return f"check는 {', '.join(CHECKS)} 중 하나입니다."
    if check in ("has", "lacks", "count", "cell") and not str(fact.get("text", "")).strip() and check != "cell":
        return "text가 비어 있습니다."
    if check in ("row", "order") and not [t for t in fact.get("texts") or [] if str(t).strip()]:
        return "texts(두 개 이상)가 있어야 합니다."
    if check == "count" and not isinstance(fact.get("n"), int):
        return "count에는 n(정수)이 있어야 합니다."
    if check == "cell" and not (fact.get("sheet") and fact.get("cell")):
        return "cell에는 sheet와 cell(예: B3)이 있어야 합니다."
    if fact.get("severity", "medium") not in ("high", "medium", "low"):
        return "severity는 high·medium·low 중 하나입니다."
    return ""


def generated_facts(folder: Path) -> list[dict]:
    """합성 말뭉치(samples/generated)의 gold/*.json을 사실로 바꾼다. 그림 속 글자는 human."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    corpus = folder.parent / "corpus"
    facts: list[dict] = []
    for entry in manifest:
        gold_path = folder / "gold" / f"{entry['file_id']}.json"
        if not gold_path.is_file():
            continue
        gold = json.loads(gold_path.read_text(encoding="utf-8"))
        file = str((corpus / entry["path"]).relative_to(ROOT))
        base = {"file": file, "set": "generated"}
        fid = entry["file_id"]

        def add(suffix: str, **fact):
            facts.append({**base, "id": f"G-{fid}-{suffix}", **fact})

        for index, item in enumerate(gold.get("key_values") or [], start=1):
            # 항목 이름(label)은 문서에 글자로 없는 정리용 이름일 수 있어 값만 본다.
            add(f"kv{index}", check="has", text=item["value"], kind="key_value", severity="high", **_scope(item))
        for t_index, table in enumerate(gold.get("tables") or [], start=1):
            scope = _scope(table)
            pictured = "이미지" in str(table.get("location") or "") or "그림" in str(table.get("location") or "")
            if "page" in scope:
                scope["anywhere"] = True  # 표는 쪽을 넘을 수 있어 문서 전체에서 찾고, 쪽은 사람 확인으로 돌렸는지 볼 때만 쓴다
            extra = {"human": True} if pictured else {}
            header = [cell for cell in table.get("header") or [] if str(cell).strip()]
            if len(header) >= 2 and not gold.get("display_header_rows"):  # 두 줄 머리글이면 header는 합쳐 쓴 이름이다
                add(f"t{t_index}h", check="row", texts=header, kind="table_header", severity="medium", **scope, **extra)
            for r_index, row in enumerate((table.get("rows") or [])[:120], start=1):
                cells = [str(cell) for cell in row if str(cell).strip()]
                if len(cells) >= 2:
                    add(f"t{t_index}r{r_index}", check="row", texts=cells, kind="table_row", severity="high", **scope, **extra)
                elif cells:
                    add(f"t{t_index}r{r_index}", check="has", text=cells[0], kind="table_row", severity="high", **scope, **extra)
        for index, row in enumerate(gold.get("display_header_rows") or [], start=1):
            cells = [cell for cell in (row if isinstance(row, list) else []) if str(cell).strip()]
            if len(cells) >= 2:
                add(f"dh{index}", check="row", texts=cells, kind="table_header", severity="medium")
        for index, text in enumerate(gold.get("numbers_with_units") or [], start=1):
            add(f"n{index}", check="has", text=text, kind="number_unit", severity="high")
        for index, text in enumerate(gold.get("headings") or [], start=1):
            add(f"h{index}", check="has", text=text, kind="heading", severity="low")
        for index, item in enumerate(gold.get("captions") or [], start=1):
            add(f"c{index}", check="has", text=item["text"], kind="caption", severity="low", **_scope(item))
        for index, text in enumerate(gold.get("text_snippets") or [], start=1):
            if str(text).strip():
                add(f"s{index}", check="has", text=text, kind="text", severity="medium")
        for index, item in enumerate(gold.get("speaker_notes") or [], start=1):
            add(f"note{index}", check="has", text=item["text"], kind="speaker_note", severity="medium")
        for key in ("visible_image_text", "visual_evidence"):
            for index, item in enumerate(gold.get(key) or [], start=1):
                text = item.get("text") if isinstance(item, dict) else str(item)
                if text:
                    add(f"{key.split('_')[1][:3]}{index}", check="has", text=text, kind="image_text", severity="medium", human=True,
                        **_scope(item if isinstance(item, dict) else {}))
    return facts


def _scope(item: dict) -> dict:
    if not isinstance(item, dict):
        return {}
    if isinstance(item.get("page"), int):
        return {"page": item["page"]}
    if isinstance(item.get("slide"), int):
        return {"page": item["slide"]}
    location = str(item.get("location") or "")
    match = _SCOPE.match(location)
    if match:
        return {"page": int(match.group(1))}
    match = _SHEET_RANGE.match(location)
    if match:
        return {"sheet": match.group(1)}
    return {}


# ------------------------------------------------------------------ 결과에서 확인

class Result:
    """한 문서의 파싱 결과와 자동 대조. 정답 확인과 의심점 짝짓기에 쓴다."""

    def __init__(self, case: dict):
        from app.verify import verify
        from app.verify_rules.normalize import result_plain
        from app.verify_rules.result import ResultView
        self.case = case
        self.raw = case["markdown"].split("\n")
        self.view = ResultView(case["source"], case["markdown"], case["locations"], case["format"].upper())
        self.report = verify(case["source"], case["markdown"], case["locations"], case["parser"], case["format"], case["evidence"])
        self.spots = self.report["spots"]
        self.lines = {n: norm(result_plain(line)) for n, line in enumerate(self.raw, start=1)}
        self.cells = {n: [norm(c)[0] for c in _cells(line)] for n, line in enumerate(self.raw, start=1) if line.lstrip().startswith("|")}

    def scope(self, fact: dict) -> list[int]:
        """사실의 범위(쪽·시트)에 해당하는 결과 줄. 결과에 위치가 있는데 그 쪽·시트가 없으면 빈 범위다(문서 전체에서 찾아 맞다고 하지 않는다)."""
        regions = self.view.regions
        if fact.get("anywhere"):
            return list(self.lines)
        for key, kind in ((f"p{fact.get('page')}", _PAGE_KEY), (f"sheet:{fact.get('sheet')}", _SHEET_KEY)):
            if key in regions:
                return regions[key]
            if (fact.get("page") if kind is _PAGE_KEY else fact.get("sheet")) and any(kind.match(other) for other in regions):
                return []
        return list(self.lines)

    def joined(self, numbers: list[int]) -> tuple[str, list[bool], list[int]]:
        text, gaps, owner = [], [], []
        for n in numbers:
            t, g = self.lines[n]
            text.append(t)
            gaps.extend([True] + g[1:] if g else [])
            owner.extend([n] * len(t))
        return "".join(text), gaps, owner

    def check(self, fact: dict) -> tuple[bool, list[int], str]:
        """(맞음, 관련 결과 줄, 설명)."""
        from app.verify_rules.normalize import cell_plain, result_plain
        lines = self.scope(fact)
        check = fact["check"]
        if check in ("has", "lacks", "count"):
            needle = norm(result_plain(str(fact["text"])))[0]  # 결과 줄과 같은 정리(줄 앞 '# '는 결과에서 제목 표시로 빠진다)
            text, gaps, owner = self.joined(lines)
            hits, at = [], find_word(needle, text, gaps)
            while at >= 0:
                hits.append(at)
                at = find_word(needle, text, gaps, at + max(1, len(needle)))
            where = sorted({owner[h] for h in hits})
            if check == "has":
                return bool(hits), where or self.nearest(lines, [str(fact["text"])]), "" if hits else "결과에 없음"
            if check == "lacks":
                return not hits, where, f"결과에 {len(hits)}번 나옴" if hits else ""
            return len(hits) == fact["n"], where or self.nearest(lines, [str(fact["text"])]), f"결과에 {len(hits)}번(정답 {fact['n']}번)"
        if check in ("row", "order"):
            texts = [norm(result_plain(str(t)))[0] for t in fact["texts"] if str(t).strip()]
            if check == "row":
                cells = [norm(cell_plain(str(t)))[0] for t in fact["texts"] if str(t).strip()]
                for n in lines:
                    if self._in_row(n, texts, cells):
                        return True, [n], ""
                return False, self.nearest(lines, fact["texts"]), "한 행(줄)에 차례로 없음"
            text, gaps, owner = self.joined(lines)
            at, where = 0, []
            for needle in texts:
                found = find_word(needle, text, gaps, at)
                if found < 0:
                    return False, where or self.nearest(lines, fact["texts"]), f"'{needle}'이(가) 앞 글 뒤에 없음"
                where.append(owner[found])
                at = found + len(needle)
            return True, sorted(set(where)), ""
        if check == "cell":
            match = _CELL.match(str(fact["cell"]))
            if not match:
                return False, [], "셀 주소 오류"
            column = 0
            for ch in match.group(1):
                column = column * 26 + ord(ch) - 64
            rows = self.view.rows.get((fact["sheet"], int(match.group(2))))
            if not rows:
                return False, [], "결과에 그 행의 위치가 없음"
            target, start, _ = rows[0]
            cells = self.cells.get(target) or [self.lines[target][0]]
            unit = self.case["source"].unit(f"sheet:{fact['sheet']}")
            position = column - start - sum(1 for skipped in (unit.skipped_cols if unit else []) if start <= skipped < column)
            got = cells[position] if 0 <= position < len(cells) else ""
            want = norm(str(fact.get("text", "")))[0]
            return got == want, [target], "" if got == want else f"결과 칸 '{got}'"
        return False, [], "알 수 없는 check"

    def _in_row(self, n: int, texts: list[str], wanted: list[str]) -> bool:
        """표 행이면 칸마다 통째로 같아야 한다('보관 허용 범위'는 '보관 허용 범위 - 설비' 칸이 아니다). 표가 아닌 줄은 낱말 순서."""
        cells = self.cells.get(n)
        if cells is not None:
            position = 0
            for needle in wanted:
                while position < len(cells) and cells[position] != needle:
                    position += 1
                if position >= len(cells):
                    return False
                position += 1
            return True
        text, gaps = self.lines[n]
        at = 0
        for needle in texts:
            found = find_word(needle, text, gaps, at)
            if found < 0:
                return False
            at = found + len(needle)
        return True

    def human_units(self) -> list[str]:
        return sorted({spot.get("unit") or "" for spot in self.spots if spot["kind"] in HUMAN_KINDS})

    def nearest(self, lines: list[int], texts: list[str]) -> list[int]:
        """정답 글자가 가장 많이 겹치는 결과 줄(틀린 자리를 짐작)."""
        from app.verify_rules.normalize import tokens as _tokens
        wanted = {token.norm for text in texts for token in _tokens(str(text)) if len(token.norm) >= 2 or token.norm.isdigit()}
        if not wanted:
            return []
        best, score = None, 0
        for n in lines:
            have = {token.norm for token in _tokens(self.raw[n - 1])}
            hit = len(wanted & have)
            if hit > score:
                best, score = n, hit
        return [best] if best is not None and score * 2 >= len(wanted) else []

    def spots_for(self, fact: dict, where: list[int], ok: bool = False) -> list[dict]:
        """그 사실을 짚은 의심점: 관련 결과 줄 근처이면서 글이 겹치거나, 원본 쪽 글이 정답을 담거나, 단위 전체를 사람에게 돌린 것.
        맞는 사실(ok)에는 그 글을 직접 짚은 것만 센다(쪽 전체를 사람에게 돌린 그림·스캔 지점은 오탐이 아니다)."""
        from app.verify_rules.normalize import compact
        texts = [compact(str(t)) for t in ([fact.get("text")] if fact.get("text") else []) + list(fact.get("texts") or []) if str(t).strip()]
        out = []
        unit = f"p{fact['page']}" if fact.get("page") else f"sheet:{fact['sheet']}" if fact.get("sheet") else None
        for spot in self.spots:
            line, end = spot.get("line"), spot.get("line_end") or spot.get("line")
            near = line is not None and any(line - 1 <= n <= (end or line) + 1 for n in where)
            said = [compact(spot.get(key) or "") for key in ("source_hit", "result_hit", "source")]
            overlap = any(t and s and (t in s or (len(s) >= 2 and s in t)) for t in texts for s in said)
            if ok:
                if spot["kind"] not in HUMAN_KINDS and ((near and overlap) or (overlap and len(min(texts, key=len, default="")) >= 3)):
                    out.append(spot)
                continue
            whole_unit = spot["kind"] in HUMAN_KINDS and unit is not None and spot.get("unit") == unit
            if (near and (overlap or spot["kind"] in HUMAN_KINDS)) or (overlap and len(min(texts, key=len, default="")) >= 3) or whole_unit:
                out.append(spot)
        return out


def _cells(raw: str) -> list[str]:
    from app.verify_rules.normalize import cell_plain
    parts = re.split(r"(?<!\\)\|", raw.strip())
    if parts and not parts[0].strip():
        parts = parts[1:]
    if parts and not parts[-1].strip():
        parts = parts[:-1]
    return [cell_plain(part) for part in parts]


def in_hidden(source, fact: dict) -> bool:
    """정답이 숨긴 시트·슬라이드에만 있는지."""
    from app.verify_rules.normalize import compact
    if fact.get("sheet"):
        return any(u.sheet == fact["sheet"] and u.kind == "hidden" for u in source.units)
    texts = [compact(str(t)) for t in ([fact.get("text")] if fact.get("text") else []) + list(fact.get("texts") or []) if str(t).strip()]
    hidden = "".join(compact(line.text) for u in source.units if u.kind == "hidden" for line in u.lines)
    shown = "".join(compact(line.text) for u in source.units if u.kind != "hidden" for line in u.lines)
    return bool(texts) and all(t in hidden and t not in shown for t in texts)


def routed_to_human(result: Result | None, case: dict | None, fact: dict) -> bool:
    if case is None:
        return False
    if result is None:  # 파싱 실패·이미지: 문서 전체가 사람 확인
        return True
    if any(spot["kind"] in HUMAN_KINDS for spot in result.spots):
        return True
    return any(reason.get("code") in ("scan", "image_only", "hidden_layer") for reason in result.report.get("reasons") or [])


# ------------------------------------------------------------------ 실행

def evaluate(facts: list[dict], cases: dict[str, dict]) -> list[dict]:
    results: dict[str, Result | None] = {}
    rows = []
    for fact in facts:
        case = cases.get(fact["file"])
        row = {"id": fact["id"], "set": fact.get("set"), "file": fact["file"], "check": fact["check"], "kind": fact.get("kind", ""),
               "severity": fact.get("severity", "medium"), "human": bool(fact.get("human"))}
        if case is None:
            row.update(outcome="no_file", detail="파싱하지 않은 파일")
            rows.append(row)
            continue
        if fact["file"] not in results:
            results[fact["file"]] = Result(case) if "source" in case else None
        result = results[fact["file"]]
        if result is None:
            row.update(parser=case["status"], format=case["format"])
            if fact.get("human") or case["status"] != "completed":
                row.update(outcome="human_routed" if routed_to_human(None, case, fact) else "human_missed",
                           detail=f"파싱 {case['status']} {case.get('error_code') or ''}".strip())
            else:
                row.update(outcome="unchecked", detail="원본 글자를 읽지 못해 대조 없음")
            rows.append(row)
            continue
        ok, where, detail = result.check(fact)
        spots = result.spots_for(fact, where, ok)
        row.update(format=case["format"], parser_ok=ok, lines=where[:5], detail=detail,
                   spots=[f"{s['key']} {s['severity']}/{s['kind']}: {s['message'][:120]}" for s in spots[:3]])
        if fact.get("human"):
            row["outcome"] = "human_ok" if ok else ("human_routed" if spots or routed_to_human(result, case, fact) else "human_missed")
        elif ok:
            row["outcome"] = "flagged_ok" if spots else "ok"
        elif spots:
            row["outcome"] = "caught"
        elif in_hidden(case["source"], fact):
            row["outcome"] = "policy"  # 숨긴 시트·슬라이드: 실행 정책으로 뺐고 판정 근거(hidden_excluded)에 남는다
        elif not where and not fact.get("page") and not fact.get("sheet") and result.human_units():
            row["outcome"] = "human_routed"  # 위치 모를 빠진 글 + 사람이 볼 쪽(스캔·그림)이 있는 문서
        else:
            row["outcome"] = "missed"
        if not ok and where:
            row["result_line"] = result.raw[where[0] - 1][:200]
        rows.append(row)
    return rows


def summarize(rows: list[dict]) -> dict:
    outcomes = Counter(row["outcome"] for row in rows)
    wrong = outcomes["caught"] + outcomes["missed"]
    right = outcomes["ok"] + outcomes["flagged_ok"]
    by_format: dict[str, Counter] = defaultdict(Counter)
    by_kind: dict[str, Counter] = defaultdict(Counter)
    for row in rows:
        by_format[row.get("format") or "-"][row["outcome"]] += 1
        by_kind[row.get("kind") or "-"][row["outcome"]] += 1
    return {"facts": len(rows), "outcomes": dict(outcomes),
            "parser_accuracy": round(right / (right + wrong), 4) if right + wrong else None,
            "verify_recall": round(outcomes["caught"] / wrong, 4) if wrong else None,
            "verify_false_alarm": round(outcomes["flagged_ok"] / right, 4) if right else None,
            "human_routed": outcomes["human_routed"], "human_missed": outcomes["human_missed"],
            "by_format": {k: dict(v) for k, v in sorted(by_format.items())},
            "by_kind": {k: dict(v) for k, v in sorted(by_kind.items())}}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("sources", nargs="*")
    parser.add_argument("--cache", default="", help="파싱 결과 저장 파일(measure.py와 같은 형식, 없는 파일만 새로 파싱)")
    parser.add_argument("--models", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--show", type=int, default=30, help="놓침·오탐 후보를 몇 개 보일지")
    parser.add_argument("--reread-source", action="store_true", help="캐시를 쓰되 원본 글자는 지금 코드로 다시 읽는다")
    args = parser.parse_args()
    from measure import collect_files, reread_sources

    facts = load_facts(args.sources or list(DEFAULT_SOURCES))
    cache = Path(args.cache) if args.cache else None
    cases_list = pickle.loads(cache.read_bytes()) if cache and cache.exists() else []
    if args.reread_source:
        reread_sources(cases_list)
    cases = {case["file"]: case for case in cases_list}
    missing = sorted({fact["file"] for fact in facts} - set(cases))
    if missing:
        paths = [ROOT / name for name in missing if (ROOT / name).is_file()]
        fresh = collect_files(paths, args.models)
        cases.update({case["file"]: case for case in fresh})
        if cache:
            cache.write_bytes(pickle.dumps(list(cases.values())))
    rows = evaluate(facts, cases)
    summary = summarize(rows)
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "facts": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("by_kind",)}, ensure_ascii=False, indent=1))
    for label, outcome in (("틀림·놓침", "missed"), ("맞음·짚음", "flagged_ok"), ("사람 확인 안 됨", "human_missed")):
        chosen = [row for row in rows if row["outcome"] == outcome]
        if chosen:
            print(f"\n== {label} {len(chosen)}")
            for row in chosen[:args.show]:
                print(f"  {row['id']} [{row.get('format')}] {row['check']} {row.get('detail', '')} | {row.get('result_line', '')[:100]}"
                      + (f" | {row['spots'][0][:100]}" if row.get("spots") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
