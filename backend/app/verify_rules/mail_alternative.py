"""자동 대조 규칙: 메일에서 결과로 내지 않은 HTML 본문에만 있는 글.

- 읽는 증거: 원본 글자의 대체 본문 단위(`SourceUnit.kind == "alternative"`: 텍스트 본문을 결과로 냈을 때 HTML 본문에만 있는 줄),
  결과 전체를 이은 대조 글(`ResultIndex.text`, 원본을 앞부분만 읽었으면 읽은 범위까지).
- 만드는 발견: `alternative_only` 한 건(결과에 없는 줄을 모음). 줄에 숫자·뜻 있는 기호가 있으면 높음, 아니면 중간.
- 덮어쓰거나 억제하는 발견: 없다. 다른 규칙의 발견을 읽지 않는다.
- 판정 근거로 넘기는 것: 없다(단위 통계만)."""
from __future__ import annotations

from app.verify_rules import UnitCheck, finding
from app.verify_rules.normalize import clip, compact
from app.verify_rules.severity import sensitive


def check_alternative(unit, result_text: str) -> UnitCheck:
    stats = {"key": unit.key, "label": unit.label, "page": None, "sheet": None, "kind": unit.kind, "note": unit.note,
             "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0, "numbers_extra": 0, "spots": 0,
             "state": "checked", "result_lines": []}
    out = UnitCheck(stats)
    missing = [line for line in unit.lines if compact(line.text) not in result_text]
    total = sum(len(compact(line.text)) for line in unit.lines)
    stats.update(source_chars=total, matched_chars=total - sum(len(compact(line.text)) for line in missing))
    stats["coverage"] = round(stats["matched_chars"] / total, 4) if total else None
    if missing:
        sample = " / ".join(clip(line.text, 0, 40) for line in missing[:4])
        out.findings.append(finding(unit, "high" if any(sensitive(line.text) for line in missing) else "medium", "alternative_only",
                                    f"메일의 HTML 본문에만 있는 글 {len(missing)}줄이 결과에 없습니다(결과는 같은 메일의 텍스트 본문을 냈고, 메일 프로그램은 "
                                    f"보통 HTML 본문을 보여 줍니다): {sample}" + (" …" if len(missing) > 4 else ""),
                                    ref=missing[0].ref, source=clip(missing[0].text), source_hit=missing[0].text.strip()))
        stats["spots"] = 1
    return out
