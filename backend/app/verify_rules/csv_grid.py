"""자동 대조 규칙: CSV 주소별 칸 대조(양방향). 원본 레코드와 결과 표를 행 단위로 맞춘 뒤 칸마다 비교한다.

- 읽는 증거: 원본 글자의 CSV 레코드(`SourceText.records`: 빈 칸·줄바꿈 그대로, 글자 상한에서 잘렸는지), 결과 Markdown 전체를 콘솔 CSV 표
  문법으로 되읽은 칸(`adapters.text.decode_table`), CSV 실행 근거(구분자·인코딩과 그 확실성, 다른 구분자 후보).
- 만드는 발견: `grid_width`(높음: 열 수가 다름), `row_missing`·`row_extra`(뜻 있는 글자가 있으면 높음)·`row_moved`(중간),
  `cell_swapped`·`cell_changed`·`cell_missing`·`cell_added`(숫자·판정어·부정하는 말이 있으면 높음, 띄어쓰기만 다르면 낮음). 한 행의 차이는 칸마다 한 건이다(두 칸 맞바뀜은 한 쌍에 한 건,
  행 순서 바뀜은 행에 한 건).
- 덮어쓰거나 억제하는 발견: 없다. 다른 규칙의 발견을 읽지 않는다. 결과가 CSV 표 문법이 아니면 발견 없이 `stats=None`과 `grid_unavailable`을 돌려주고,
  Verifier가 값 기준 칸 대조로 바꾼다.
- 판정 근거로 넘기는 것: 구분자·인코딩·열 수 모자란 레코드의 막는 이유, CSV 형식 계약 점검(`csv_grid`)과 계약 충족 여부, 대조하지 않은 결과 행 수,
  행이 많아 정렬 없이 비교했다는 메모."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.adapters.text import DELIMITERS, decode_table
from app.qc import reason
from app.verify_rules import UnitCheck
from app.verify_rules.normalize import clip, compact
from app.verify_rules.severity import sensitive, weighty_change

GRID_DIFF_ROWS = 20_000  # 차이 구간의 원본·결과 행 수 합이 이보다 크면 행 정렬 없이 순서대로 비교한다


@dataclass
class CsvGridCheck(UnitCheck):
    reasons: list[dict] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    unread: int = 0          # 원본을 상한까지만 읽어 대조하지 않은 결과 행
    contract: bool = False   # CSV 형식 계약(구분자·인코딩 확실, 모자란 레코드 없음, 끝까지 대조)을 채웠는지


def check_csv_grid(unit, view, source, markdown: str, evidence: dict) -> CsvGridCheck:
    out = CsvGridCheck(None)
    grid = decode_table(markdown)
    if grid is None:
        out.reasons.append(reason("grid_unavailable", "결과가 콘솔 CSV 표 문법이 아니어서 주소별 칸 대조를 하지 못했습니다(값 기준 대조로 바꿈)."))
        return out
    stats = {"key": unit.key, "label": unit.label, "page": unit.page, "sheet": unit.sheet, "kind": unit.kind,
             "note": unit.note, "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0,
             "numbers_extra": 0, "spots": 0, "state": "checked", "result_lines": [1, len(grid) + 1] if grid else []}
    out.stats = stats
    records = [[_newlines(value) for value in row] for row in source.records or []]
    if source.truncated and records:
        records = records[:-1]  # 글자 상한에서 잘린 마지막 레코드는 온전하지 않을 수 있다
    width = max((len(row) for row in records), default=0)
    result_width = max((len(row) for row in grid), default=0)
    source_rows = [tuple(row + [""] * (width - len(row))) for row in records]
    result_rows = [tuple(row) for row in grid]
    if source.truncated:
        out.unread += max(0, len(result_rows) - len(source_rows))
        result_rows = result_rows[:len(source_rows)]
    total = sum(len(compact(value)) for row in records for value in row)
    stats["source_chars"] = total
    if width != result_width and records and grid:
        out.add(unit, "high", "grid_width", f"원본 표는 {width}열인데 결과 표는 {result_width}열입니다(구분자·칸 나눔이 다름).",
                ref="머리 행", line=1, source=clip(" | ".join(records[0])), result=view.text_at(1))
    n, m = len(source_rows), len(result_rows)
    head = 0
    while head < min(n, m) and source_rows[head] == result_rows[head]:
        head += 1
    tail = 0
    while tail < min(n, m) - head and source_rows[n - 1 - tail] == result_rows[m - 1 - tail]:
        tail += 1
    matched_rows = head + tail
    diffs: list[tuple[str, int | None, int | None]] = []  # (종류, 원본 레코드 0부터, 결과 행 0부터)
    s_mid, r_mid = source_rows[head:n - tail], result_rows[head:m - tail]
    if s_mid or r_mid:
        if len(s_mid) + len(r_mid) <= GRID_DIFF_ROWS:
            opcodes = SequenceMatcher(None, s_mid, r_mid, autojunk=False).get_opcodes()
        else:
            opcodes = [("replace", 0, len(s_mid), 0, len(r_mid))]
            out.notes.append(f"차이 나는 행이 {len(s_mid):,}행이 넘어 행 정렬 없이 순서대로 비교했습니다.")
        if source.truncated and tail == 0 and (len(opcodes) > 1 or head) and opcodes[-1][0] != "equal":
            # 잘린 경계에서는 결과 창과 원본이 한두 행 어긋날 수 있다(앞에서 빠지거나 생긴 행만큼). 경계의 차이는 판단하지 않는다.
            tag, i1, i2, j1, j2 = opcodes.pop()
            out.unread += max(i2 - i1, j2 - j1)
        for tag, i1, i2, j1, j2 in opcodes:
            if tag == "equal":
                matched_rows += i2 - i1
                continue
            pairs = max(i2 - i1, j2 - j1) if tag == "replace" else 0
            for k in range(pairs):
                i = head + i1 + k if i1 + k < i2 else None
                j = head + j1 + k if j1 + k < j2 else None
                diffs.append(("pair" if i is not None and j is not None else "missing" if i is not None else "extra", i, j))
            if tag == "delete":
                diffs.extend(("missing", head + i, None) for i in range(i1, i2))
            elif tag == "insert":
                diffs.extend(("extra", None, head + j) for j in range(j1, j2))
    source_count = Counter(source_rows)
    result_count = Counter(result_rows)
    waiting: dict[tuple, list[int]] = defaultdict(list)
    for kind, i, _ in diffs:
        if kind == "missing":
            waiting[source_rows[i]].append(i)
    moved: dict[int, int] = {}
    for kind, _, j in diffs:
        if kind == "extra" and waiting.get(result_rows[j]):
            moved[j] = waiting[result_rows[j]].pop(0)
    moved_sources = set(moved.values())
    matched = sum(len(compact(v)) for i in range(head) for v in records[i]) + sum(len(compact(v)) for i in range(n - tail, n) for v in records[i])
    paired = {i for kind, i, _ in diffs if i is not None}
    mid_equal = set(range(head, n - tail)) - paired
    matched += sum(len(compact(v)) for i in mid_equal for v in records[i])
    row_spots = 0
    for kind, i, j in diffs:
        if kind == "pair":
            a, b = source_rows[i], result_rows[j]
            cells = [(c, a[c] if c < len(a) else None, b[c] if c < len(b) else None) for c in range(max(len(a), len(b)))]
            diff = [(c, x, y) for c, x, y in cells if (x or "") != (y or "")]
            matched += sum(len(compact(x or "")) for c, x, y in cells if (x or "") == (y or ""))
            if not diff:
                continue
            row_spots += 1
            _grid_pair_spot(out, unit, view, i, j, records[i], diff, source_count, result_count, a, b)
        elif kind == "missing" and i in moved_sources:
            matched += sum(len(compact(v)) for v in records[i])
        elif kind == "missing":
            row_spots += 1
            text = " | ".join(records[i])
            severity = "high" if sensitive(text) else "medium"
            line = _record_line(j if j is not None else min(i, m), m)
            out.add(unit, severity, "row_missing", f"원본 {i + 1}행이 결과에 없습니다.", ref=f"{i + 1}행", line=line,
                    source=clip(text), source_hit=text.strip(), result=view.text_at(line), result_role="before",
                    cell=f"{i + 1}행")
        elif j in moved:
            row_spots += 1
            i = moved[j]
            line = _record_line(j, m)
            out.add(unit, "medium", "row_moved", f"원본 {i + 1}행이 결과 {j + 1}번째 행 자리에 있습니다(행 순서 바뀜).",
                    ref=f"{i + 1}행", line=line, source=clip(" | ".join(records[i])), result=view.text_at(line), cell=f"{i + 1}행")
        else:
            row_spots += 1
            row = result_rows[j]
            text = " | ".join(row)
            same = next((k + 1 for k, other in enumerate(source_rows) if other == row), None) if source_count[row] else None
            severity = "high" if sensitive(text) else "medium"
            message = (f"결과 {j + 1}번째 행은 원본에 없는 행입니다" + (f"(원본 {same}행과 같은 내용 — 중복)." if same else "."))
            line = _record_line(j, m)
            out.add(unit, severity, "row_extra", message, ref=f"결과 {j + 1}번째 행", line=line,
                    result=view.text_at(line), result_hit=text.strip(), cell=f"{j + 1}행")
    stats["matched_chars"] = min(matched, total)
    stats["coverage"] = round(min(matched, total) / total, 4) if total else None
    stats["spots"] = len(out.findings)
    _csv_contract(out, source, evidence, records, width, row_spots, matched_rows, n)
    return out


def _grid_pair_spot(out: CsvGridCheck, unit, view, i, j, record, diff, source_count, result_count, a, b) -> None:
    line = _record_line(j, None)
    row_text = clip(" | ".join(record))
    if a in result_count and b in source_count and a != b and source_count[a] == result_count[a] and source_count[b] == result_count[b]:
        out.add(unit, "medium", "row_moved", f"원본 {i + 1}행의 내용이 결과에서 다른 순서에 있습니다(행 순서 바뀜).",
                ref=f"{i + 1}행", line=line, source=row_text, result=view.text_at(line), cell=f"{i + 1}행")
        return
    used: set[int] = set()
    for c1, x1, y1 in diff:
        for c2, x2, y2 in diff:
            if c1 < c2 and c1 not in used and c2 not in used and x1 == y2 and x2 == y1 and x1 != x2:
                used.update((c1, c2))
                out.add(unit, "high" if weighty_change(a[c1], a[c2]) else "medium", "cell_swapped",
                        f"원본 {i + 1}행 {c1 + 1}열 '{clip(a[c1], 0, 30)}'과 {c2 + 1}열 '{clip(a[c2], 0, 30)}'이 결과에서 서로 바뀌었습니다.",
                        ref=f"{i + 1}행 {c1 + 1}열", line=line, source=row_text, source_hit=x1 or "", result=view.text_at(line),
                        result_hit=y1 or "", cell=f"{i + 1}행 {c1 + 1}열")
    for c, x, y in diff:
        if c in used:
            continue
        severity = "high" if weighty_change(x or "", y or "") else "medium"
        if compact(x or "") == compact(y or ""):
            kind, severity = "cell_changed", "low"
            message = f"원본 {i + 1}행 {c + 1}열 '{clip(x or '', 0, 40)}'이(가) 결과에서 띄어쓰기·줄바꿈만 다릅니다."
        elif not x:
            kind, message = "cell_added", f"원본 {i + 1}행 {c + 1}열은 빈 칸인데 결과에 '{clip(y or '', 0, 40)}'이(가) 있습니다(원본에 없는 값)."
        elif not y:
            kind, message = "cell_missing", f"원본 {i + 1}행 {c + 1}열 '{clip(x, 0, 40)}'이(가) 결과에서 빈 칸입니다."
        else:
            kind, message = "cell_changed", f"원본 {i + 1}행 {c + 1}열 '{clip(x, 0, 40)}'이(가) 결과에서 '{clip(y, 0, 40)}'(으)로 다릅니다."
        out.add(unit, severity, kind, message, ref=f"{i + 1}행 {c + 1}열", line=line,
                source=row_text, source_hit=x or "", result=view.text_at(line), result_hit=y or "", cell=f"{i + 1}행 {c + 1}열")


def _csv_contract(out: CsvGridCheck, source, evidence: dict, records, width, row_spots, matched_rows, n) -> None:
    evidence = evidence if evidence.get("kind") == "csv" else {}
    names = DELIMITERS
    if not evidence:
        out.reasons.append(reason("no_evidence", "이 실행에는 구분자·인코딩 근거가 기록되지 않았습니다(이전 버전에서 파싱). 다시 파싱하면 기록됩니다."))
    else:
        if not evidence.get("delimiter_certain"):
            chosen = evidence.get("delimiter")
            stats = {c.get("delimiter"): c for c in evidence.get("delimiter_candidates") or []}
            details = []
            for alt in evidence.get("delimiter_alternatives") or []:
                c = stats.get(alt, {})
                if c.get("share", 0) >= 0.9 and c.get("width", 0) > 1:
                    details.append(f"{names.get(alt, alt)}(으)로 읽어도 {c['width']}열로 일관되게 나뉩니다")
                elif c:
                    details.append(f"{names.get(alt, alt)}(으)로 읽으면 표본 {c.get('rows', 0)}행 중 {round(c.get('multi', 0) * 100)}%가 여러 칸으로 "
                                   f"나뉩니다(가장 흔한 열 수 {c.get('width')}, {round(c.get('share', 0) * 100)}%)")
                else:
                    details.append(f"{names.get(alt, alt)}도 후보입니다")
            out.reasons.append(reason("delimiter_ambiguous",
                                      f"구분자를 {names.get(chosen, chosen)}(으)로 골라 {evidence.get('width')}열로 읽었지만, "
                                      + ("; ".join(details) or "다른 구분자도 후보입니다")
                                      + ". 원천 형식으로 구분자를 지정해 다시 파싱해야 통과 후보가 됩니다.",
                                      delimiter=chosen, alternatives=evidence.get("delimiter_alternatives") or []))
        if not evidence.get("encoding_certain"):
            out.reasons.append(reason("encoding_uncertain", f"인코딩을 {evidence.get('encoding')}(으)로 추정했습니다(UTF-8이 아님). 다른 인코딩으로도 "
                                      "읽힐 수 있어 원천 형식으로 인코딩을 지정해 다시 파싱해야 통과 후보가 됩니다.", encoding=evidence.get("encoding")))
    ragged = sum(1 for row in records if len(row) < width)
    if ragged:
        out.reasons.append(reason("ragged", f"열 수가 모자란 원본 레코드 {ragged:,}개(빈 줄 포함)는 결과 표에서 빈 칸으로 채워져 "
                                  "'칸 없음'과 '빈 칸'을 구별할 수 없습니다."))
    checked = n and not source.truncated
    out.checks.append({"id": "csv_grid", "label": "CSV 주소별 칸 대조(양방향)", "state": "done" if checked else "partial",
                       "detail": f"원본 레코드 {n:,}개 · 열 {width} · 같은 행 {matched_rows:,}개 · 다른 행 {row_spots:,}개",
                       "derived_from": "same_contract", "source_layer": "csv_records"})
    if evidence and evidence.get("delimiter_certain") and evidence.get("encoding_certain") and not ragged and checked:
        out.contract = True


def _newlines(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _record_line(index: int | None, rows: int | None) -> int:
    """결과 표의 행 번호(0부터) → 결과 줄. 2줄은 구분선이다."""
    if index is None:
        return 1
    if rows is not None:
        index = min(index, max(rows - 1, 0))
    return 1 if index == 0 else index + 2
