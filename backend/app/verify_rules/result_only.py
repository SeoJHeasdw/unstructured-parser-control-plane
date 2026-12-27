"""자동 대조 규칙: 결과에만 있는 글(역방향). 원본 → 결과 대조는 결과에 글이 덧붙은 경우('적합' → '부적합', 칸 값 뒤 숫자)를
원본 글이 결과 안에 있으므로 통과시킨다. 이 규칙이 결과 줄에서 원본 글로 설명되지 않는 조각을 찾는다.

- 읽는 증거: 결과 줄(정리한 글), 본문 글 규칙이 남긴 설명 기록(`Coverage`: 결과 줄마다 원본 글로 설명된 글자, 글 단위로 대조한 결과 줄,
  '다름'으로 짚은 결과 줄), 결과 끝 보충 추출 줄, OCR 모델이 읽어 넣은 줄, 형식(메일은 콘솔이 만든 제목·안내 줄과 표 머리글을 뺀다. MSG는 헤더·첨부 표 전체).
  콘솔이 넣은 이름표(`normalize.CONSOLE_LABEL`)와 줄 머리의 목록 번호(`normalize.LIST_MARKER`)는 설명된 글로 본다.
- 만드는 발견: `added` — 결과 줄마다 한 건(조각 앞 세 개를 보임). 판정어·숫자·뜻 있는 기호가 바뀌거나 원본 글에 숫자·판정어가 붙으면 높음, 아니면 중간.
  한 자리 번호(표 칸의 한 자리 값은 아님)와 문장 부호·한 글자 조사만인 조각, 원본에서 줄머리라 걷어 낸 글머리 기호는 뺀다.
- 덮어쓰거나 억제하는 발견: 이미 다른 발견(`extra_number`·`garbled`·`changed`·`cell_swapped`)이 있는 결과 줄은 보지 않는다.
  칸 대조로 보는 형식(XLSX·XLSM·CSV)은 보지 않는다(칸 규칙이 결과에만 있는 칸·줄을 따로 본다).
- 판정 근거로 넘기는 것: 없다."""
from __future__ import annotations

from app.textnorm import is_special
from app.verify_rules import finding
from app.verify_rules.normalize import (CONSOLE_LABEL, EQUATION, LIST_MARKER, MAIL_STRUCTURE, MAIL_TABLE, PICTURE_LABEL, SEPARATOR,
                                        ZIP_LIST_LINE, clip, compact_map, fold, tokens as split_tokens, unlayered)
from app.verify_rules.severity import MEANINGFUL, critical, numeric, verdict

_BUSY = ("extra_number", "garbled", "changed", "cell_swapped")


def ocr_block_lines(raw_lines: list[str]) -> set[int]:
    """'[그림 속 글자]' 표시 아래 빈 줄까지(OCR 모델이 읽은 글)."""
    lines, inside = set(), False
    for n, raw in enumerate(raw_lines, start=1):
        if PICTURE_LABEL in raw:
            inside = True
            lines.add(n)
        elif inside and not raw.strip():
            inside = False
        elif inside:
            lines.add(n)
    return lines


def mail_console_lines(raw_lines: list[str], fmt: str) -> set[int]:
    """메일 결과에서 콘솔이 만든 줄. MSG 원본에는 헤더 이름표가 글자로 없어 헤더·첨부 표를 통째로 뺀다(EML은 원본도 같은 행으로 읽는다)."""
    lines, inside = set(), False
    for n, raw in enumerate(raw_lines, start=1):
        head = bool(MAIL_TABLE.match(raw))
        inside = head or (inside and raw.startswith("|"))
        if head or MAIL_STRUCTURE.match(raw) or (inside and fmt == "MSG"):
            lines.add(n)
    return lines


def check_result_only(view, coverage, fmt: str, findings: list[dict]) -> list[dict]:
    if fmt in ("XLSX", "XLSM", "CSV") or not coverage.checked:
        return []
    out = []
    busy = {entry["line"] for entry in findings if entry["kind"] in _BUSY}
    skipped = ocr_block_lines(view.raw)
    if fmt in ("EML", "MSG"):
        skipped |= mail_console_lines(view.raw, fmt)
    if fmt == "ZIP":
        skipped |= {n for n, raw in enumerate(view.raw, start=1) if ZIP_LIST_LINE.match(raw)}
    for n in sorted(coverage.checked):
        if n in view.supplement or n in coverage.changed or n in busy or n in skipped:
            continue
        raw = view.raw[n - 1]
        if unlayered(raw):
            continue
        plain = view.plain[n]
        cov = coverage.line(n)
        if not cov or all(cov):
            continue
        mapping = compact_map(plain)
        folded = fold(plain)
        for match in CONSOLE_LABEL.finditer(folded.strip()):
            offset = len(folded) - len(folded.lstrip())
            a, b = mapping[match.start() + offset], mapping[match.end() + offset]
            cov[a:b] = b"\x01" * (b - a)
        for match in EQUATION.finditer(plain) if fmt in ("DOCX", "DOCM", "PPTX", "PPTM") else ():  # 경고(equation)로 알린다
            a, b = mapping[match.start()], mapping[match.end()]
            cov[a:b] = b"\x01" * (b - a)
        marker = LIST_MARKER.match(folded)
        if marker:
            a, b = mapping[marker.start("marker")], mapping[marker.end("marker")]
            cov[a:b] = b"\x01" * (b - a)
        tokens = split_tokens(plain)
        fragments: list[tuple[list[int], bool]] = []
        for i, token in enumerate(tokens):
            a, b = mapping[token.start], mapping[token.end]
            if a == b or all(cov[a:b]):
                continue
            attached = any(cov[a:b])
            if fragments and fragments[-1][0][-1] == i - 1:
                fragments[-1][0].append(i)
                fragments[-1] = (fragments[-1][0], fragments[-1][1] or attached)
            else:
                fragments.append(([i], attached))
        found = []
        for members, attached in fragments:
            norms = [tokens[i].norm for i in members]
            text = folded[tokens[members[0]].start:tokens[members[-1]].end]
            symbols = any(ch in MEANINGFUL or is_special(ch) for ch in text)
            if len(members) == 1 and coverage.spare_heads[text] > 0:  # 원본에서는 줄머리라 글머리로 걷은 기호
                coverage.spare_heads[text] -= 1
                continue
            if not attached:
                numbers_ = [x for x in norms if numeric(x)]
                letters = sum(len(x) for x in norms if x[:1].isalpha())
                verdicts = any(verdict(x) for x in norms)
                hangul = sum(1 for x in norms for ch in x if "가" <= ch <= "힣")
                wordy = hangul >= 2 or letters - hangul >= 3  # 한국어 낱말은 두 글자로도 뜻이 있다
                in_cell = raw.lstrip().startswith("|") and not SEPARATOR.match(raw) and text.isdigit()
                if numbers_ and all(len(x) < 2 for x in numbers_) and not wordy and not verdicts and not symbols and not in_cell:
                    continue  # 한 자리 번호(목록·쪽 번호)
                if not numbers_ and not wordy and not verdicts and not symbols:
                    continue  # 문장 부호·한 글자 조사
            is_critical = critical(tokens, members[0], members[-1] + 1) or (attached and any(
                verdict(tokens[i].norm) or numeric(tokens[i].norm) for i in members))
            found.append((text, attached, is_critical))
        if not found:
            continue
        shown = found[:3]
        parts = []
        for text, attached, _ in shown:
            parts.append(f"'{clip(text, 0, 40)}'" + ("(원본 글에 덧붙음)" if attached else ""))
        out.append(finding(view.unit_of_line(n), "high" if any(is_critical for _, _, is_critical in found) else "medium", "added",
                           f"결과의 {', '.join(parts)}{' 외 ' + str(len(found) - 3) + '곳' if len(found) > 3 else ''}은(는) 원본 글로 설명되지 않습니다"
                           "(원본에 없거나 원본보다 많이 나옴, 원본 글에 다른 글이 붙음).",
                           line=n, result=view.text_at(n, shown[0][0]), result_hit=shown[0][0]))
    return out
