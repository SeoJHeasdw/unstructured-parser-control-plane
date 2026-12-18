"""자동 대조 규칙: 글 문서의 본문(원본 → 결과). PDF 쪽·PPTX 슬라이드·Word·HTML·메일·TXT·MD 단위의 원본 줄을 결과에서 찾고,
찾지 못한 줄은 가장 닮은 결과 줄(표 행이면 칸 단위)과 낱말로 맞춰 바뀐 곳·빠진 곳을 짚는다.

- 읽는 증거: 원본 글자의 단위와 줄(쪽 반복 줄 표시, 표 행 칸, 글자 층 없음·깨짐), 단위의 결과 줄 색인과 결과 전체 색인
  (원본을 앞부분만 읽었으면 읽은 범위까지), 결과 끝 보충 추출, 원본 전체의 글·숫자·낱말 수, 파서(Docling PDF만 쪽 머리말·꼬리말을 뺀다).
- 만드는 발견: `scan_ocr`·`scan_empty`(글자 층 없는 쪽), `source_garbled`(원본 글자 층 깨짐), `missing`·`changed`·`moved`·`cell_swapped`·`added`
  (원본 줄·표 행 단위), `unit_missing`(단위 글자의 60% 넘게 보이지 않음), `extra_number`(결과에만 있는 숫자, 결과 줄마다 한 번),
  `symbol`(기호가 원본보다 적음), `garbled`(결과의 깨진 글자, 결과 줄마다 한 번). 단위 끝에서 PDF 숨은 글자 층 규칙(`hidden_layer.py`)을 부른다.
- 덮어쓰거나 억제하는 발견: 쪽이 통째로 빠졌으면(맞춘 글자 40% 미만) 이 단위의 줄 발견을 버리고 `unit_missing` 한 건으로 바꾼다. 숨긴 단위가 결과에
  거의 없으면 줄 발견을 버리고 `hidden`으로 알린다. 기호가 빠진 줄에 이미 발견이 있으면 그 발견을 높음으로 올리고 문구를 더한다. 깨진 글자가 있는
  결과 줄에 앞 단위까지의 줄 발견이 있으면(위치 없는 결과) 새 발견 대신 그 발견을 높음으로 올린다.
- 남기는 것(결과에만 있는 글 규칙이 읽음): 원본 글로 설명된 결과 글자, 글 단위로 대조한 결과 줄, '다름'으로 짚은 결과 줄(`Coverage`).
- 판정 근거로 넘기는 것: 숨긴 단위(`hidden`), 대조하지 않은 결과 줄 수(`unread`), 숨은 글자 층 결과, 보충 추출에서만 찾은 글 수(`supplement_hits`)."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
import math

from app.verify_rules import UnitCheck
from app.verify_rules.hidden_layer import HiddenLayerCheck, check_hidden_layer
from app.verify_rules.normalize import (DESCRIPTION_MARK, DIGIT, GARBLED, LIST_MARKER, PICTURE_LABEL, SEPARATOR, SUPPLEMENT_OCR, clip,
                                        compact, fold, numbers, source_line, specials, tokens as split_tokens, value_key)
from app.verify_rules.result import ResultIndex
from app.verify_rules.severity import critical as is_critical, sensitive as is_sensitive, verdict as is_verdict


@dataclass
class TextCheck(UnitCheck):
    hidden: bool = False                           # 숨긴 단위가 결과에 없어 줄 발견을 버렸다
    unread: int | None = None                      # 원본을 상한까지만 읽어 대조하지 않은 이 단위의 결과 줄
    hidden_layer: HiddenLayerCheck | None = None   # PDF 숨은 글자 층(후보는 findings에 이미 들어 있다)


def _entry(unit, severity, kind, message, ref, line, source, source_hit, result, result_hit, result_role="same") -> dict:
    """원본 줄에서 나온 후보. result_role: 결과 문맥이 그 줄 자체(same)인지, 빠진 글이 있어야 할 자리의 앞 줄(before)인지."""
    center = fold(source).find(source_hit.split(" … ")[0]) if source_hit else 0
    return {"severity": severity, "kind": kind, "message": message, "unit": unit.key, "label": unit.label,
            "page": unit.page, "sheet": unit.sheet, "cell": None, "ref": ref, "line": line, "line_end": line,
            "source": clip(source, max(center, 0)), "source_hit": source_hit, "result": result, "result_hit": result_hit,
            "result_role": result_role}


class TextRule:
    """문서 하나의 본문 글 대조. 결과 줄마다 한 번만 내는 발견(결과에만 있는 숫자·깨진 글자), 낱말 수, 보충 추출에서 찾은 수는 문서 단위다."""

    def __init__(self, view, coverage, source, fmt: str, parser: str, evidence: dict, whole: ResultIndex):
        self.view, self.coverage, self.source, self.fmt, self.parser, self.evidence = view, coverage, source, fmt, parser, evidence
        self.whole = whole
        self.source_all = compact("".join(self._source_text(line) for unit in source.units for line in unit.lines))
        self.source_numbers = {n for unit in source.units for line in unit.lines for n in numbers(self._source_text(line))}
        self.supplement_hits = 0
        self._result_spots: set[tuple[str, int]] = set()  # (종류, 결과 줄)
        self._line_spot: dict[int, dict] = {}              # 결과 줄 → 그 줄의 원본 줄 차이 지점
        self._dropped: set[int] = set()                    # 묶음 처리로 뺀 지점의 id()
        self._unit_counts: Counter = Counter()             # 지금 대조하는 원본 단위의 낱말 수
        self._result_tokens: Counter | None = None
        self._source_tokens: Counter | None = None
        self._shown_compact: str | None = None

    def _source_text(self, line) -> str:
        return source_line(line, self.fmt)

    def _drop(self, out: TextCheck, entries) -> None:
        # 지점마다 list.remove 하면 제곱 시간이 든다.
        drop = {id(entry) for entry in entries}
        if drop:
            self._dropped |= drop
            out.findings = [entry for entry in out.findings if id(entry) not in drop]

    def _token_count(self, norm: str, side: str) -> int:
        """낱말 하나가 결과·원본 전체에 낱말로 나온 횟수('적합'은 '부적합' 안을 세지 않는다)."""
        if side == "result":
            if self._result_tokens is None:
                self._result_tokens = Counter(t.norm for n in self.whole.numbers for t in split_tokens(self.view.plain[n]))
            return self._result_tokens[norm]
        if self._source_tokens is None:
            self._source_tokens = Counter(t.norm for unit in self.source.units for line in unit.lines
                                          for t in split_tokens(self._source_text(line)))
        return self._source_tokens[norm]

    def furniture(self) -> set[str]:
        """쪽마다 반복되는 줄(머리말·꼬리말·쪽 번호)의 모양: 숫자를 #으로 바꾼 compact 글."""
        # Docling PDF 경로만 쪽 머리말·꼬리말을 결과 본문에서 뺀다(글자 층 파서 pdf-text는 그대로 둔다).
        if self.fmt != "PDF" or self.parser == "pdf-text":
            return set()
        units = [unit for unit in self.source.units if unit.lines]
        if len(units) < 3:
            return set()
        seen: Counter = Counter()
        for unit in units:
            seen.update(self._edge_shapes(unit))
        threshold = max(3, math.ceil(len(units) * 0.5))
        return {shape for shape, count in seen.items() if count >= threshold and shape}

    def _edge_shapes(self, unit) -> set[str]:
        shapes = [DIGIT.sub("#", compact(self._source_text(line))) for line in unit.lines]
        shapes = [shape for shape in shapes if shape]
        return set(shapes[:3] + shapes[-3:])

    def check(self, unit, index, located: bool, furniture: set[str]) -> TextCheck:
        """index·located: 이 단위의 결과 줄 색인과 위치 기록 여부(Verifier가 정한다). furniture: 대조에서 뺄 쪽 반복 줄 모양."""
        stats = {"key": unit.key, "label": unit.label, "page": unit.page, "sheet": unit.sheet, "kind": unit.kind,
                 "note": unit.note, "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0,
                 "numbers_extra": 0, "spots": 0, "state": "checked", "result_lines": []}
        out = TextCheck(stats)
        unit_lines = self.view.regions.get(unit.key, []) if located else []
        if unit_lines:
            stats["result_lines"] = [unit_lines[0], unit_lines[-1]]
        if unit.kind == "scan":
            stats["state"] = "scan"
            text_lines = [n for n in unit_lines if compact(self.view.plain[n])]
            if text_lines:
                sample = next((self.view.raw[n - 1] for n in text_lines if compact(self.view.plain[n])), "")
                out.add(unit, "high", "scan_ocr", f"{unit.label}은 원본에 글자 층이 없습니다(스캔·그림). 결과 글자 {len(text_lines)}줄은 "
                        "OCR 모델이 읽은 것이라 숫자·단위·기호를 원본 그림과 사람이 대조해야 합니다.",
                        line=text_lines[0], line_end=text_lines[-1], result=clip(sample))
            elif located or self.view.located:
                out.add(unit, "high", "scan_empty", f"{unit.label}은 원본 글자 층도 결과 글자도 없습니다. 그림만 있는 쪽인지, "
                        "OCR이 꺼져 있거나 놓친 글자가 있는지 원본을 보고 확인하세요.")
            else:
                out.add(unit, "high", "scan_ocr", f"{unit.label}은 원본에 글자 층이 없습니다(스캔·그림). 결과에서 이 쪽의 줄을 "
                        "구분할 수 없으니 원본 그림과 결과를 사람이 대조하세요.")
            stats["spots"] = len(out.findings)
            return out
        if unit.kind == "garbled":
            stats["state"] = "garbled"
            out.add(unit, "high", "source_garbled", f"{unit.label}의 원본 글자 층이 깨져 있어(글꼴의 유니코드 대응 없음) 자동 대조를 "
                    "할 수 없습니다. 결과 글자가 원본 화면과 같은지 사람이 확인하세요.",
                    line=unit_lines[0] if unit_lines else None, line_end=unit_lines[-1] if unit_lines else None)
            stats["spots"] = len(out.findings)
            return out
        lines = []
        edges = {id(line) for line in unit.lines[:3] + unit.lines[-3:]}
        for line in unit.lines:
            plain = self._source_text(line)
            c = compact(plain)
            if not c or line.furniture or (id(line) in edges and DIGIT.sub("#", c) in furniture):
                continue
            lines.append((line, plain, c))
        if not lines:
            stats["state"] = "empty" if unit.kind in ("text", "empty") else unit.kind
            if unit.kind == "hidden":
                stats["state"] = "hidden"
            stats["coverage"] = None
            return out
        source_compact = "".join(c for _, _, c in lines)
        self._unit_counts = Counter(t.norm for _, plain, _ in lines for t in split_tokens(plain))
        total = sum(len(c) for _, _, c in lines)
        matched = 0
        cursor, anchor = 0, None
        flagged: dict[int, dict] = {}   # 원본 줄 번호(lines 안의 순서) → 의심 지점
        best_for: dict[int, int | None] = {}
        line_spots = 0
        needed: dict[str, int] = {}
        reported: Counter = Counter()
        pending: list[int] = []
        shifted_rows: dict[int, dict] = {}
        verbatim: set[int] = set()
        for position, (line, plain, c) in enumerate(lines):
            found = index.text.find(c, cursor)
            if found >= 0 and line.columns and self.fmt in ("DOCX", "DOCM", "PPTX", "PPTM", "HTML", "HTM", "MHT", "MHTML"):
                n = index.line_at(found)
                if n and index.start[n] == found and self.view.raw[n - 1].lstrip().startswith("|") and compact(index.plain[n]) == c:
                    spot = self._boundary_shift(unit, line, plain, n)
                    if spot:
                        shifted_rows[position] = {"best": n, "spot": spot, "missing": 0, "equal": []}
                        self.coverage.cover(index, found, found + len(c))
                        self.coverage.changed.add(n)
                        cursor, anchor = found + len(c), n
                        best_for[position] = n
                        pending.append(position)
                        continue
            if 0 <= found <= cursor + max(200, 2 * len(c)):
                matched += len(c)
                verbatim.add(position)
                self.coverage.cover(index, found, found + len(c))
                cursor = found + len(c)
                anchor = index.line_at(found)
                best_for[position] = anchor
                continue
            anywhere = found if found >= 0 else index.text.find(c)
            if anywhere >= 0:
                if len(c) >= 4 and c not in needed:
                    needed[c] = source_compact.count(c) - index.text.count(c)
                deficit = needed.get(c, 0)
                if deficit <= 0 or reported[c] >= deficit:
                    matched += len(c)
                    verbatim.add(position)
                    self.coverage.claim(index, c, anywhere)
                    cursor = max(cursor, anywhere + len(c)) if found >= 0 else cursor
                    anchor = index.line_at(anywhere) if found >= 0 else anchor
                    best_for[position] = index.line_at(anywhere)
                    continue
                reported[c] += 1
                severity = "high" if is_sensitive(plain) else "medium"
                entry = _entry(unit, severity, "missing",
                                        f"원본 {line.ref}의 글이 원본에는 {source_compact.count(c)}번, 결과에는 {index.text.count(c)}번 나옵니다(같은 글 하나가 빠짐).",
                                        line.ref, anchor, plain, plain.strip(), self.view.text_at(anchor), "", "before")
                best_for[position] = anchor
                out.findings.append(entry)
                flagged[position] = entry
                line_spots += 1
                continue
            if len(c) >= 4 and c in self.view.supplement_text:
                matched += len(c)
                self.supplement_hits += 1
                continue
            pending.append(position)
        # 그대로 찾은 줄이 모두 결과에 자리를 잡은 뒤에 남은 줄을 맞춘다: 빠진 줄을 아직 짝이 정해지지 않은 다른 줄과 짝짓지 않게.
        for position in pending:
            line, plain, c = lines[position]
            anchor = next((best_for[p] for p in range(position - 1, -1, -1) if best_for.get(p) is not None), None)
            result = shifted_rows.get(position)
            if result is None and line.columns:
                result = self._diff_row(unit, index, line, plain, c, anchor)
            if result is None:
                result = self._diff_line(unit, index, line, plain, c, source_compact, anchor)
            self.coverage.cover_tokens(result["equal"])
            best_for[position] = result["best"]
            matched += max(0, len(c) - result["missing"])
            if result["spot"] is not None:
                out.findings.append(result["spot"])
                flagged[position] = result["spot"]
                if result["spot"]["line"]:
                    self._result_spots.add(("number", result["spot"]["line"]))
                    self._line_spot.setdefault(result["spot"]["line"], result["spot"])
                line_spots += 1
        stats["source_chars"], stats["matched_chars"] = total, matched
        stats["coverage"] = round(matched / total, 4) if total else None
        if unit.kind == "hidden" and total and self._hidden_share(lines, verbatim) < 0.5:
            self._drop(out, flagged.values())
            out.hidden = True
            stats["state"] = "hidden"
            stats["spots"] = len(out.findings)
            return out
        collapsed = total >= 40 and matched / total < 0.4
        if collapsed:
            self._drop(out, flagged.values())
            flagged.clear()
            sample_line, sample_plain, _ = lines[0]
            out.add(unit, "high", "unit_missing",
                    f"{unit.label} 원본 글자의 {100 - round(matched * 100 / total)}%가 결과에서 보이지 않습니다"
                    f"(원본 {total:,}자 · 결과에서 찾은 {matched:,}자). 쪽 전체가 빠졌거나 순서·글자가 크게 다를 수 있습니다.",
                    ref=sample_line.ref, line=unit_lines[0] if unit_lines else None, line_end=unit_lines[-1] if unit_lines else None,
                    source=clip(sample_plain))
        read_until = None
        if self.source.truncated:
            # 원본을 상한까지만 읽었다: 마지막으로 맞춘 결과 줄 뒤는 대조하지 않은 범위다(차이로 세지도, 해결로 세지도 않는다).
            read_until = max((n for n in best_for.values() if n is not None), default=0)
            out.unread = sum(1 for n in index.numbers if n > read_until and compact(self.view.plain[n]))
        if not collapsed:
            self.coverage.checked.update(n for n in index.numbers if read_until is None or n <= read_until)
        source_numbers = Counter(n for _, plain, _ in lines for n in numbers(plain))
        result_numbers = Counter(n for line_no in index.numbers for n in numbers(self.view.plain[line_no]))
        missing_numbers = source_numbers - result_numbers
        stats["numbers_missing"] = sum(missing_numbers.values())
        spotted_lines = {entry["line"] for entry in out.findings if entry["unit"] == unit.key}
        extra = 0
        for line_no in index.numbers if not collapsed else ():
            if line_no in self.view.supplement or ("number", line_no) in self._result_spots:
                continue
            if read_until is not None and line_no > read_until:
                continue
            raw = self.view.raw[line_no - 1]
            if PICTURE_LABEL in raw or SUPPLEMENT_OCR in raw or DESCRIPTION_MARK in raw:
                continue
            marker = LIST_MARKER.match(fold(self.view.plain[line_no]))
            ordinal = set(numbers(marker.group("marker"))) if marker else set()
            for value in dict.fromkeys(numbers(self.view.plain[line_no])):
                if value in ordinal:
                    continue
                if value in source_numbers or value in self.source_numbers or (len(value) < 2 and "." not in value):
                    continue
                extra += 1
                if line_no not in spotted_lines:
                    spotted_lines.add(line_no)
                    self._result_spots.add(("number", line_no))
                    out.add(unit, "medium", "extra_number", f"결과의 숫자 '{value}'가 원본 {unit.label}에 없습니다(OCR 오인·글자 붙음·다른 쪽 내용일 수 있음).",
                            line=line_no, result=self.view.text_at(line_no, value), result_hit=value)
        stats["numbers_extra"] = extra
        lost = specials("".join(plain for _, plain, _ in lines)) - specials("".join(self.view.plain[n] for n in index.numbers))
        for ch, count in lost.items() if not collapsed else ():
            position = next((p for p, (_, plain, _) in enumerate(lines) if ch in fold(plain)), None)
            if position is None:
                continue
            line, plain, _ = lines[position]
            if position in flagged:
                entry = flagged[position]
                entry["severity"] = "high"
                entry["message"] += f" 기호 '{ch}' {count}건이 이 단위 결과에 없습니다."
                continue
            best = best_for.get(position)
            out.add(unit, "high", "symbol", f"기호 '{ch}'가 원본 {unit.label}에 {count}건 더 있습니다(결과에서 빠지거나 다른 글자로 바뀜).",
                    ref=line.ref, line=best, source=clip(plain, fold(plain).find(ch)), source_hit=ch,
                    result=self.view.text_at(best))
        broken = 0
        for line_no in index.numbers:
            if ("garbled", line_no) in self._result_spots:
                continue
            if GARBLED.search(self.view.raw[line_no - 1]):
                self._result_spots.add(("garbled", line_no))
                found = GARBLED.search(self.view.raw[line_no - 1]).group(0)
                existing = self._line_spot.get(line_no)
                if existing is not None and id(existing) not in self._dropped:
                    existing["severity"] = "high"
                    existing["message"] += f" 결과에 깨진 글자(U+{ord(found):04X})가 있습니다."
                    continue
                broken += 1
                out.add(unit, "high", "garbled", f"결과에 깨진 글자(U+{ord(found):04X})가 있습니다. 원본의 해당 글자를 확인하세요.",
                        line=line_no, result=self.view.text_at(line_no, found), result_hit=found)
        out.hidden_layer = check_hidden_layer(unit, self.view, unit_lines or index.numbers, self.evidence)
        if out.hidden_layer is not None:
            out.findings.extend(out.hidden_layer.findings)
        stats["hidden_regions"] = len(unit.regions)
        stats["spots"] = len(out.findings)
        return out

    def _diff_line(self, unit, index: ResultIndex, line, plain: str, c: str, source_compact: str, anchor: int | None) -> dict:
        tokens = split_tokens(plain)
        outcome = {"best": None, "missing": len(c), "spot": None, "equal": []}
        if not tokens:
            return outcome
        scores: Counter = Counter()
        anchor_at = index.position.get(anchor) if anchor is not None else None
        full: dict[int, bool] = {}
        for norm in {token.norm for token in tokens}:
            owners = index.tokens.get(norm)
            if owners and len(owners) <= 400:
                weight = 1.0 / len(owners)
                for n in owners:
                    if n in self.view.supplement:  # 보충 추출은 따로 본다(원래 자리가 아니다)
                        continue
                    if n not in full:  # 다른 원본 줄로 이미 모두 설명된 결과 줄은 이 줄의 짝이 아니다
                        full[n] = self.coverage.full(n)
                    if not full[n]:
                        scores[n] += weight
        if anchor_at is not None:
            for n in list(scores):
                if abs(index.position[n] - anchor_at) <= 3:
                    scores[n] *= 1.5
        if not scores:
            hit = plain.strip()
            severity = "high" if is_sensitive(hit) or any(is_verdict(t.norm) for t in tokens) else "medium" if len(c) >= 6 else "low"
            outcome["spot"] = _entry(unit, severity, "missing", f"원본 {line.ref}의 글이 결과에 없습니다.", line.ref,
                                              anchor, plain, hit, self.view.text_at(anchor), "", "before")
            return outcome
        best = max(scores, key=lambda n: (scores[n], -n))
        outcome["best"] = best
        at = index.position[best]
        source_norms = [t.norm for t in tokens]

        def align(numbers_: list[int]):
            found = [(token, n) for n in numbers_ for token in split_tokens(self.view.plain[n])]
            ops = SequenceMatcher(None, source_norms, [t.norm for t, _ in found], autojunk=False).get_opcodes()
            return found, ops, sum(i2 - i1 for tag, i1, i2, _, _ in ops if tag == "equal")

        # 가장 닮은 결과 줄 하나와 먼저 맞춘다. 원본 한 줄이 결과 여러 줄에 걸친 경우에만 앞뒤 줄을 붙인다
        # (앞뒤 줄의 같은 낱말에 맞춰져 바뀐 글을 놓치지 않게: '±1.0 °C' → '°F'가 다음 행의 '°C'와 맞는 경우).
        result_tokens, opcodes, aligned = align([best])
        if aligned < len(tokens):
            window = index.numbers[max(0, at - 1): at + 2]
            if len(window) > 1:
                wide = align(window)
                if wide[2] >= aligned + 2 or (aligned < 0.6 * len(tokens) and wide[2] > aligned):
                    result_tokens, opcodes, aligned = wide
        outcome["equal"] = [result_tokens[j] for tag, _, _, j1, j2 in opcodes if tag == "equal" for j in range(j1, j2)]
        trusted = len(tokens) >= 3 and aligned / len(tokens) >= 0.6
        segments = []
        folded = fold(plain)
        for tag, i1, i2, j1, j2 in opcodes:
            if tag in ("equal", "insert"):
                continue
            original = folded[tokens[i1].start:tokens[i2 - 1].end]
            seg = compact(original)
            if not seg:
                continue
            single = i2 - i1 == 1
            short = len(seg) <= 3
            whole = index is self.whole  # 위치 없는 결과: 결과 전체와 원본 전체를 센다(단위끼리 세면 다른 단위의 같은 글로 넘어간다)
            if single:  # 낱말 하나는 낱말로 센다('적합'은 '부적합' 안에서 세지 않는다)
                norm = tokens[i1].norm
                elsewhere = self._token_count(norm, "result") >= self._token_count(norm, "source")
                expected = self._token_count(norm, "source") if whole else self._unit_counts[norm]
                in_unit = not (short and trusted) and index.counts[norm] >= expected and (len(seg) > 1 or not seg.isdigit())
            else:
                elsewhere = self.whole.text.count(seg) >= self.source_all.count(seg)
                in_unit = not (short and trusted) and index.text.count(seg) >= (self.source_all if whole else source_compact).count(seg) \
                    and (len(seg) > 1 or not seg.isdigit())
            if in_unit:
                self.coverage.claim_elsewhere(index, tokens[i1].norm if single else seg, single)
                continue  # 같은 단위의 다른 곳에 있다(줄바꿈·표 칸·순서 차이)
            if len(seg) >= 4 and seg in self.view.supplement_text:
                self.supplement_hits += 1
                continue
            moved = index is not self.whole and elsewhere
            if moved:
                self.coverage.claim_elsewhere(self.whole, tokens[i1].norm if single else seg, single)
            produced = ""
            produced_line = result_tokens[j1][1] if j1 < len(result_tokens) else (result_tokens[-1][1] if result_tokens else best)
            produced_tokens = [t for t, _ in result_tokens[j1:j2]] if tag == "replace" else []
            if tag == "replace" and j2 > j1:
                first, last = result_tokens[j1], result_tokens[j2 - 1]
                if first[1] == last[1]:
                    produced = fold(self.view.plain[first[1]])[first[0].start:last[0].end]
                else:
                    produced = fold(self.view.plain[first[1]])[first[0].start:]
            critical = is_critical(tokens, i1, i2) or is_critical([t for t, _ in result_tokens], j1, j2) if tag == "replace" else is_critical(tokens, i1, i2)
            segments.append({"tag": tag, "original": original, "seg": seg, "moved": moved, "produced": produced, "line": produced_line,
                             "critical": critical, "produced_tokens": produced_tokens})
        if not segments:
            outcome["missing"] = 0
            return outcome
        if len(tokens) >= 3 and aligned / len(tokens) < 0.34:
            for entry in segments:
                entry["tag"], entry["produced"] = "delete", ""
                entry["line"] = anchor if anchor is not None else entry["line"]
            outcome["best"] = anchor
            outcome["equal"] = []
        real = [s for s in segments if not s["moved"]]
        if real and len(tokens) >= 3 and aligned / len(tokens) < 0.34 and sum(len(s["seg"]) for s in real) >= 0.5 * len(c):
            real = segments = [{"tag": "delete", "original": plain.strip(), "seg": c, "moved": False, "produced": "",
                                "line": anchor if anchor is not None else real[0]["line"], "critical": is_critical(tokens, 0, len(tokens))}]
        outcome["missing"] = sum(len(s["seg"]) for s in real)
        shown = (real or segments)[:3]
        hit = " … ".join(s["original"] for s in shown)
        produced = " … ".join(s["produced"] for s in shown if s["produced"])
        target_line = shown[0]["line"]
        if not real:
            kind, severity = "moved", "low"
            message = f"원본 {line.ref}의 '{clip(hit, 0, 60)}'이(가) 이 단위가 아닌 다른 곳에서만 보입니다(순서·위치 확인)."
        else:
            changed = any(s["tag"] == "replace" and s["produced"] for s in real)
            kind = "changed" if changed else "missing"
            sensitive = any(is_sensitive(s["original"]) or s["critical"] for s in real)
            size = sum(len(s["seg"]) for s in real)
            severity = "high" if sensitive else "medium" if size >= 6 else "low"
            if changed:
                message = f"원본 '{clip(hit, 0, 60)}'이(가) 결과에서 '{clip(produced, 0, 60)}'(으)로 다릅니다."
                self.coverage.changed.update(s["line"] for s in real if s["produced"] and s["line"])
            elif hit == plain.strip():
                message = f"원본 {line.ref}의 글이 결과에 없습니다(있어야 할 자리: 결과 줄 {target_line} 근처)." if target_line else f"원본 {line.ref}의 글이 결과에 없습니다."
            else:
                message = f"원본 '{clip(hit, 0, 60)}'이(가) 결과에 없습니다."
        outcome["spot"] = _entry(unit, severity, kind, message, line.ref, target_line, plain, hit,
                                          self.view.text_at(target_line, shown[0]["produced"]), produced,
                                          "before" if hit == plain.strip() and not produced else "same")
        return outcome

    def _row_cells(self, n: int) -> list[str]:
        return self.view.table_row(n)[1]

    def _boundary_shift(self, unit, line, plain: str, n: int) -> dict | None:
        """행의 글자가 완전히 같아도 칸이 갈린 위치가 다르면 서로 다른 값이다."""
        wanted = [value for text in line.columns if (value := value_key(text))]
        got = [value for value in self._row_cells(n) if value]
        if wanted == got or "".join(wanted) != "".join(got) or any("|" in text for text in line.columns):
            return None
        first = next(i for i, (a, b) in enumerate(zip(wanted, got)) if a != b)
        before, after = wanted[first:first + 2], got[first:first + 2]
        high = any(is_sensitive(value) or is_verdict(value) for value in before + after)
        return _entry(unit, "high" if high else "medium", "changed",
                      f"원본 {line.ref}과 결과의 표 칸 경계가 다릅니다. '{clip(' | '.join(before))}' → '{clip(' | '.join(after))}'",
                      line.ref, n, plain, before[0], self.view.text_at(n, after[0]), after[0])

    def _diff_row(self, unit, index: ResultIndex, line, plain: str, c: str, anchor: int | None) -> dict | None:
        """원본 표 행을 결과 표 행과 칸 단위로 맞춘다(칸 순서 바뀜·칸 값 바뀜·빠진 칸·덧붙은 칸). 맞는 결과 행이 없으면 None."""
        wanted = [cell for cell in (value_key(column) for column in line.columns) if cell]
        if len(wanted) < 2:
            return None
        scores: Counter = Counter()
        for norm in {token.norm for token in split_tokens(plain)}:
            owners = index.tokens.get(norm)
            if owners and len(owners) <= 400:
                for n in owners:
                    scores[n] += 1.0 / len(owners)
        near = index.position.get(anchor) if anchor is not None else None
        best, best_hits = None, 0.0
        need = Counter(wanted)
        for n, _ in scores.most_common(12):
            if n in self.view.supplement or not self.view.raw[n - 1].lstrip().startswith("|") or SEPARATOR.match(self.view.raw[n - 1]):
                continue
            got = Counter(cell for cell in self._row_cells(n) if cell)
            hits = sum((need & got).values())
            close = near is not None and abs(index.position[n] - near) <= 2
            if hits < max(2, 0.5 * len(wanted)) or (not close and hits < len(wanted) - 2):
                continue  # 다른 행: 빠진 행을 닮은 다른 행에 붙이지 않는다
            if self.coverage.full(n):
                continue  # 이미 다른 원본 행과 맞춘 결과 행
            hits += 0.5 if close else 0
            if hits > best_hits:
                best, best_hits = n, hits
        if best is None:
            return None
        got_cells = [cell for cell in self._row_cells(best) if cell]
        outcome = {"best": best, "missing": 0, "spot": None, "equal": []}
        if got_cells == wanted:
            self.coverage.cover(index, index.start[best], index.start[best] + len(compact(self.view.plain[best])))
            return outcome
        problems: list[tuple[str, str, str]] = []  # (종류, 원본 칸, 결과 칸)
        if Counter(got_cells) == need:
            moved = [(a, b) for a, b in zip(wanted, got_cells) if a != b]
            problems.append(("swapped", " · ".join(a for a, _ in moved[:4]), " · ".join(b for _, b in moved[:4])))
        else:
            ops = SequenceMatcher(None, wanted, got_cells, autojunk=False).get_opcodes()
            deleted = [cell for tag, i1, i2, _, _ in ops if tag == "delete" for cell in wanted[i1:i2]]
            inserted = [cell for tag, _, _, j1, j2 in ops if tag == "insert" for cell in got_cells[j1:j2]]
            for tag, i1, i2, j1, j2 in ops:
                if tag == "equal":
                    continue
                left, right = wanted[i1:i2], got_cells[j1:j2]
                if tag == "replace" and "".join(left) == "".join(right):
                    continue  # 칸이 합쳐지거나 나뉨(글은 같음)
                if tag == "replace":
                    for k in range(max(len(left), len(right))):
                        a = left[k] if k < len(left) else ""
                        b = right[k] if k < len(right) else ""
                        problems.append(("changed" if a and b else "missing" if a else "added", a, b))
                elif tag == "delete":
                    problems.extend(("swapped" if cell in inserted else "missing", cell, "") for cell in left)
                else:
                    problems.extend(("added", "", cell) for cell in right if cell not in deleted)
        if not problems:
            self.coverage.cover(index, index.start[best], index.start[best] + len(compact(self.view.plain[best])))
            return outcome
        self.coverage.changed.add(best)
        missing_chars = sum(len(a) for kind, a, _ in problems if kind in ("changed", "missing"))
        outcome["missing"] = missing_chars
        critical = any(is_sensitive(a + b) or any(is_verdict(t.norm) for t in split_tokens(a + " " + b)) for _, a, b in problems)
        kinds = {kind for kind, _, _ in problems}
        names = {"changed": "값이 다른 칸", "missing": "빠진 칸", "added": "원본에 없는 칸", "swapped": "자리가 바뀐 칸"}
        described = "; ".join(
            f"{names[kind]} " + (f"'{clip(a, 0, 30)}' → '{clip(b, 0, 30)}'" if a and b else f"'{clip(a or b, 0, 30)}'")
            for kind, a, b in problems[:4]) + (f" 외 {len(problems) - 4}곳" if len(problems) > 4 else "")
        kind = "changed" if "changed" in kinds else "cell_swapped" if kinds == {"swapped"} else "missing" if "missing" in kinds else "added"
        first = problems[0]
        outcome["spot"] = _entry(unit, "high" if critical else "medium", kind,
                                          f"원본 {line.ref}의 표 행이 결과 행과 칸 단위로 다릅니다: {described}.",
                                          line.ref, best, plain, first[1], self.view.text_at(best, first[2]), first[2])
        return outcome

    def _hidden_share(self, lines: list[tuple], verbatim: set[int]) -> float:
        """숨긴 단위가 결과에 들어갔는지: 보이는 단위에 없는 줄 중 결과에 그대로 있는 비율. 초안 슬라이드처럼 보이는 쪽과 거의 같은
        숨긴 단위는 같은 줄이 보이는 쪽 결과로 찾아지고 다른 줄이 '바뀜'으로 맞춰지므로 그 줄들로 넣었는지 판단하지 않는다."""
        if self._shown_compact is None:
            self._shown_compact = "\n".join(compact(line.text) for u in self.source.units if u.kind != "hidden" for line in u.lines)
        distinct = [(position, c) for position, (_, _, c) in enumerate(lines) if c not in self._shown_compact]
        total = sum(len(c) for _, c in distinct)
        return sum(len(c) for position, c in distinct if position in verbatim) / total if total else 0.0
