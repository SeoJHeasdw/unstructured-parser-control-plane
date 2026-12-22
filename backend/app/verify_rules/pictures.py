"""자동 대조 규칙: 그림 속 글자.

- 읽는 증거: 결과 줄(그림 자리 `<!-- image -->`, 칸 안 그림 자리 `[그림 B2]`(`SourceUnit.cell_pictures`에 있는 주소만), OCR 모델이 읽어 넣은 줄의 `[그림 속 글자]`·`[그림 OCR`, 결과 끝 보충 추출 줄),
  결과 줄이 속한 원본 단위(위치 기록), 원본 글자의 쪽별 큰 그림 수(`SourceUnit.pictures`), 메일 첨부 단위의 본문 그림 줄,
  PDF 실행 근거의 그림 OCR(`evidence.picture_ocr`), Office 실행 근거의 그림 OCR 통계(`evidence.office_ocr`).
- 만드는 발견: `image_ocr`(중간) — OCR 모델이 읽어 넣은 결과 줄마다. `image_unread`(중간) — OCR 없이 넘어간 그림마다(앞 30곳).
  PDF는 쪽별로 OCR 근거를 본다. Office는 OCR 통계가 있으면 실패했거나 보내지 못한 그림이 있을 때만 문서에 한 건이다. 차트 그림(뒤 두 줄 안에 차트 종류 이름)은 차트 표로 대조하므로 뺀다.
- 덮어쓰거나 억제하는 발견: 없다. 다른 규칙의 발견을 읽지 않는다.
- 판정 근거로 넘기는 것: 30곳을 넘긴 그림 수(메모)."""
from __future__ import annotations

import re

from app.source_text import SourceUnit
from app.verify_rules import finding
from app.verify_rules.normalize import CHART_KIND, IMAGE_MARK, PICTURE_LABEL, SUPPLEMENT_OCR, clip

MAX_IMAGE_SPOTS = 30
_PICTURE_ADDRESS = re.compile(r"\[그림 ([A-Z]{1,3}\d+)\]")


def ocr_lines(view) -> list[dict]:
    """OCR 모델이 읽어 넣은 결과 줄: 원본 글자 층에 없는 글이라 사람이 원본 그림과 본다."""
    out = []
    pseudo = SourceUnit(key="ocr", label="그림 속 글자")
    units = {unit.key: unit for unit in view.source.units}
    for n, raw in enumerate(view.raw, start=1):
        if SUPPLEMENT_OCR in raw or PICTURE_LABEL in raw:
            owner = view.owner(n)
            unit = units.get(owner, pseudo)
            out.append(finding(unit, "medium", "image_ocr", "그림 속 글자를 OCR 모델로 읽어 넣은 줄입니다. 원본 그림의 글자와 같은지 사람이 확인하세요.",
                               line=n, result=clip(raw)))
    return out


def unread(view, evidence: dict) -> tuple[list[dict], list[str]]:
    """OCR을 적용하지 않은 그림: 그림 속 글자·표는 결과에도 원본 글자 층에도 없어 기계 대조로는 드러나지 않는다. (후보, 메모)."""
    read_units = {view.owner(n) for n, raw in enumerate(view.raw, 1) if PICTURE_LABEL in raw or SUPPLEMENT_OCR in raw}
    office = evidence.get("office_ocr") or {}
    if view.fmt != "PDF" and office:
        # OCR을 보낸 문서: 글자가 없던 그림은 읽은 것이고, 요청이 실패했거나 보내지 못한 그림만 남는다.
        rest = office.get("failed", 0) + office.get("left", 0)
        if not rest:
            return [], []
        n = next((n for n, raw in enumerate(view.raw, 1) if IMAGE_MARK in raw and n not in view.supplement), None)
        return [finding(view.unit_of_line(n or 1), "medium", "image_unread",
                        f"문서의 그림 {office.get('attempted', 0) + office.get('left', 0)}개 중 {rest}개는 OCR 요청이 실패했거나 보내지 못해 속 글자를 읽지 못했습니다. "
                        "어느 그림인지는 처리 경고에 있습니다. 다시 처리하거나 원본을 보고 확인하세요.", line=n, result=view.text_at(n) if n else "")], []
    if read_units and view.fmt != "PDF":
        return [], []
    held = {unit.key: set(unit.cell_pictures) for unit in view.source.units if unit.cell_pictures}
    places: list[tuple[SourceUnit, int | None, str]] = []
    for n, raw in enumerate(view.raw, start=1):
        if IMAGE_MARK in raw and n not in view.supplement:
            if view.owner(n) in read_units:
                continue
            following = [view.plain[k].strip() for k in range(n + 1, min(n + 7, len(view.raw) + 1)) if view.plain[k].strip()][:2]
            if any(CHART_KIND.match(line) for line in following):
                continue  # 차트 그림: 숫자는 차트 데이터 표로 냈고 원본 차트와 대조한다
            places.append((view.unit_of_line(n), n, "이 그림"))
        for address in _PICTURE_ADDRESS.findall(raw) if held else ():
            owner = view.owner(n)
            if address in held.get(owner, ()):
                places.append((view.unit_of_line(n), n, f"{address} 칸 안 그림"))
    picture_ocr = evidence.get("picture_ocr") or {} if evidence.get("kind") == "pdf" else {}
    marked = {unit.key for unit, _, _ in places}
    for unit in view.source.units:
        if unit.pictures and unit.kind == "text" and unit.key not in marked:
            proof = picture_ocr.get(str(unit.page))
            if proof is None and unit.key not in read_units:
                where = f"{unit.label}의 큰 그림 {unit.pictures}개"
            elif proof and len(proof) < unit.pictures and all(item.get("text") for item in proof):
                where = f"{unit.label}의 큰 그림 {unit.pictures}개 중 {unit.pictures - len(proof)}개"
            else:
                continue
            lines = view.regions.get(unit.key) or []
            places.append((unit, lines[0] if lines else None, where))
        if unit.key == "attachments":  # 메일 본문 그림: 텍스트 본문을 냈어도 메일 프로그램은 HTML과 그 그림을 보여 준다
            for line in unit.lines:
                if line.ref.startswith("본문 그림") and line.columns:
                    row = f"| {line.columns[0]} |"
                    n = next((k for k, raw in enumerate(view.raw, start=1) if raw.lstrip().startswith(row)), None)
                    places.append((unit, n, f"메일 본문 그림(위치 {line.columns[0]})"))
    out = [finding(unit, "medium", "image_unread",
                   f"{where} 속 글자는 OCR 결과가 없습니다. 원본 글자 층에도 없어 자동 대조로는 확인할 수 없습니다. "
                   "그림에 글자·숫자·표가 있으면 원본을 보고 확인하세요.", line=n, result=view.text_at(n) if n else "")
           for unit, n, where in places[:MAX_IMAGE_SPOTS]]
    notes = [f"그림 OCR을 적용하지 않은 그림 {len(places):,}개 중 앞 {MAX_IMAGE_SPOTS}개만 의심점으로 남겼습니다."] if len(places) > MAX_IMAGE_SPOTS else []
    return out, notes
