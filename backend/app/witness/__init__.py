"""파서와 다른 근거로 결과의 일부만 확인하는 검증기들.

파서와 원본 글자(source_text)는 같은 읽기 함수를 쓰므로 그 함수가 틀리면 둘이 함께 틀리고 자동 대조는 아무것도 짚지 못한다.
여기 검증기는 그 함수들을 부르지 않고 화면에 그려진 화소와 파일에 저장된 XML을 직접 본다. 결과를 고치지 않고 확인한 수와 어긋난 자리만 낸다.

- pdf_sight: 쪽을 그린 그림에서 괘선 격자, 글자의 자국, 숫자의 모양을 본다.
- xlsx_cells: 보정하기 전 통합문서의 XML에서 칸의 값과 마지막 표시색을 본다.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Tally:
    """검증 항목 하나: 볼 것(target) 가운데 다른 근거로 확인한 수·어긋난 수·보지 못한 수·설정에 따라 뺀 수."""
    id: str
    label: str
    layer: str                     # 확인에 쓴 근거: rendered_pixels · raw_xml
    shares: str = ""               # 파서와 함께 쓰는 근거(이것이 틀리면 이 검증도 함께 틀린다)
    unit: str = ""
    agreed: int = 0
    conflict: int = 0
    unverified: int = 0
    excluded: int = 0
    notes: dict[str, int] = field(default_factory=dict)   # 보지 못한 이유 → 수

    def skip(self, why: str, count: int = 1) -> None:
        self.unverified += count
        self.notes[why] = self.notes.get(why, 0) + count

    @property
    def target(self) -> int:
        return self.agreed + self.conflict + self.unverified + self.excluded

    def as_check(self) -> dict:
        state = "conflict" if self.conflict else "unverified" if not self.agreed else "partial" if self.unverified else "done"
        parts = [f"{self.target:,}{self.unit} 중 일치 {self.agreed:,}"]
        parts += [f"충돌 {self.conflict:,}"] if self.conflict else []
        parts += [f"확인 못 함 {self.unverified:,}(" + ", ".join(f"{why} {count:,}" for why, count in sorted(self.notes.items(), key=lambda item: -item[1])[:3]) + ")"] if self.unverified else []
        parts += [f"설정에 따라 제외 {self.excluded:,}"] if self.excluded else []
        return {"id": self.id, "label": self.label, "state": state, "source_layer": self.layer, "derived_from": "independent", **({"shares": self.shares} if self.shares else {}),
                "target": self.target, "agreed": self.agreed, "conflict": self.conflict, "unverified": self.unverified, "excluded": self.excluded,
                "detail": " · ".join(parts)}


@dataclass
class Report:
    findings: list[dict] = field(default_factory=list)
    tallies: list[Tally] = field(default_factory=list)

    @property
    def checks(self) -> list[dict]:
        return [tally.as_check() for tally in self.tallies if tally.target]


def look(source, view, fmt: str, evidence: dict) -> Report | None:
    """원본 파일을 다시 열어 결과를 확인한다. 원본을 열 수 없거나 검증기가 없는 형식은 None."""
    path = getattr(source, "origin", None)
    if path is None or not path.is_file():
        return None
    if fmt == "PDF":
        from app.witness.pdf_sight import inspect
    elif fmt in ("XLSX", "XLSM") and source.format in ("XLSX", "XLSM"):
        from app.witness.xlsx_cells import inspect
    elif fmt in ("DOCX", "DOCM", "PPTX", "PPTM") and source.format in ("DOCX", "DOCM", "PPTX", "PPTM"):
        from app.witness.office_parts import inspect
    else:
        return None
    return inspect(path, source, view, evidence)
