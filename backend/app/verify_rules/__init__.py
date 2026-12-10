"""자동 대조 규칙. 규칙은 증거를 읽어 의심점 후보를 내고, 문서 순서·finding ID·우선순위·S번호는 qc.finalize 한 단계에서 정한다."""
from __future__ import annotations

from dataclasses import dataclass, field


def finding(unit, severity: str, kind: str, message: str, ref: str = "", line: int | None = None, line_end: int | None = None,
            source: str = "", source_hit: str = "", result: str = "", result_hit: str = "", cell: str | None = None,
            result_role: str = "same") -> dict:
    """의심점 후보 한 건. ID·S번호·우선순위는 아직 없다."""
    return {"severity": severity, "kind": kind, "message": message, "unit": unit.key, "label": unit.label,
            "page": unit.page, "sheet": unit.sheet, "cell": cell, "ref": ref or unit.label, "line": line,
            "line_end": line_end or line, "source": source, "source_hit": source_hit, "result": result,
            "result_hit": result_hit, "result_role": result_role}


@dataclass
class UnitCheck:
    """원본 단위 하나를 대조한 결과: 단위 통계(원장의 units 한 줄)와 낸 순서대로의 의심점 후보."""
    stats: dict | None
    findings: list[dict] = field(default_factory=list)

    def add(self, unit, *args, **kwargs) -> dict:
        """후보 한 건을 만들어 낸 순서대로 더한다(finding과 같은 인자)."""
        entry = finding(unit, *args, **kwargs)
        self.findings.append(entry)
        return entry
