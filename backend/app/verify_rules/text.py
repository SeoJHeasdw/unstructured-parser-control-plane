"""자동 대조 규칙: 글 문서의 본문(원본 → 결과). PDF 쪽·PPTX 슬라이드·Word·HTML·메일·TXT·MD 단위의 원본 줄을 결과에서 찾고,
찾지 못한 줄은 가장 닮은 결과 줄(표 행이면 칸 단위)과 낱말로 맞춰 바뀐 곳·빠진 곳을 짚는다.

- 읽는 증거: 원본 글자의 단위와 줄(쪽 반복 줄 표시, 표 행 칸, 글자 층 없음·깨짐), 단위의 결과 줄 색인과 결과 전체 색인
  (원본을 앞부분만 읽었으면 읽은 범위까지), 결과 끝 보충 추출, 원본 전체의 글·숫자·낱말 수, 파서(Docling PDF만 쪽 머리말·꼬리말을 뺀다).
- 만드는 발견: `scan_ocr`·`scan_empty`(글자 층 없는 쪽), `source_garbled`(원본 글자 층 깨짐), `missing`·`changed`·`moved`·`cell_swapped`·`added`
  (원본 줄·표 행 단위), `cell_moved`(빈 칸이 밀려 값이 다른 열에 놓임), `row_moved`(원본 표와 행 순서가 다름, 표마다 한 건),
  `unit_missing`(단위 글자의 60% 넘게 보이지 않음), `extra_number`(결과에만 있는 숫자, 결과 줄마다 한 번),
  `symbol`(기호가 원본보다 적음), `garbled`(결과의 깨진 글자, 결과 줄마다 한 번). 단위 끝에서 PDF 숨은 글자 층 규칙(`hidden_layer.py`)을 부른다.
- 짝짓기: 결과 글자는 원본 글 하나만 설명한다. 두 줄이 값을 서로 바꿨으면 차례와 첫 낱말(표는 첫 칸)이 맞는 줄과 짝지어 값이 바뀐 것으로 알리고,
  원본 글이 다른 자리에 있다는 이유로 넘기지 않는다.
- 덮어쓰거나 억제하는 발견: 쪽이 통째로 빠졌으면(맞춘 글자 40% 미만) 이 단위의 줄 발견을 버리고 `unit_missing` 한 건으로 바꾼다. 숨긴 단위가 결과에
  거의 없으면 줄 발견을 버리고 `hidden`으로 알린다. 기호가 빠진 줄에 이미 발견이 있으면 그 발견을 높음으로 올리고 문구를 더한다. 깨진 글자가 있는
  결과 줄에 앞 단위까지의 줄 발견이 있으면(위치 없는 결과) 새 발견 대신 그 발견을 높음으로 올린다.
- 남기는 것(결과에만 있는 글 규칙이 읽음): 원본 글로 설명된 결과 글자, 글 단위로 대조한 결과 줄, '다름'으로 짚은 결과 줄(`Coverage`).
- 판정 근거로 넘기는 것: 숨긴 단위(`hidden`), 대조하지 않은 결과 줄 수(`unread`), 숨은 글자 층 결과, 보충 추출에서만 찾은 글 수(`supplement_hits`)."""
from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
import math
import re
import unicodedata

from app.verify_rules import UnitCheck
from app.verify_rules.hidden_layer import HiddenLayerCheck, check_hidden_layer
from app.verify_rules.normalize import (GARBLED, LIST_MARKER, cell_plain, cell_texts, clip, compact, fold, head_bullets, numbers, source_line, specials,
                                        tokens as split_tokens, unlayered, value_key)
from app.verify_rules.result import ResultIndex
from app.verify_rules.severity import critical as is_critical, flips, sensitive as is_sensitive, verdict as is_verdict, weighty_change

_NUMBER_RUN = re.compile(r"[0-9]+")
_RULE_LINE = re.compile(r"([-=_*·․─━])\1{4,}")
_PLAIN_MARKUP = ("TXT", "MD", "LOG")
_READING_ORDER = ("DOCX", "DOCM", "HTML", "HTM", "MHT", "MHTML", "EML", "MSG", *_PLAIN_MARKUP)  # 원본 글이 읽는 순서로 저장된 형식(PDF·슬라이드는 좌표뿐이다)
_FOOTNOTE_MARK = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+")
_LABEL = 12          # 문장 속에도 나올 만한 짧은 글(상자 이름)의 길이
_MAX_REJECTED = 64  # 숫자·표 경계에 걸린 자리를 이보다 많이 건너뛰면 그 자리를 받아들인다(짧은 줄이 많은 큰 문서의 시간)


def _solid(cells: list[str]) -> str:
    """칸 값을 이은 글(칸 경계와 숫자 사이 틈은 보지 않는다)."""
    return "".join(cells).replace(" ", "")


def _between(opcodes: list[tuple]) -> int:
    """맞은 첫 낱말과 끝 낱말 사이에 끼어 있는 맞지 않은 결과 낱말 수."""
    matched = [k for k, op in enumerate(opcodes) if op[0] == "equal"]
    return sum(j2 - j1 for tag, _, _, j1, j2 in opcodes[matched[0]:matched[-1]] if tag != "equal") if matched else 0


def _spelled(value: str, texts: dict[str, str]) -> str:
    """대조 기준 칸 값(여럿이면 ' · '·' | '로 이음)을 사람에게 보이는 칸 글로."""
    if value in texts:
        return " ".join(texts[value].split())
    for joint in (" · ", " | "):
        if joint in value:
            return joint.join(_spelled(part, texts) for part in value.split(joint))
    return value


def _script(ch: str) -> str:
    return "한" if "가" <= ch <= "힣" else "a" if ch.isascii() and ch.isalpha() else ""


def _out_of_order(places: list[tuple[int, int]]) -> list[int]:
    """(원본 순서, 결과 줄)에서 결과 줄이 뒤로 가지 않는 가장 긴 흐름에 들지 않는 원본 순서."""
    tails: list[int] = []
    ends: list[int] = []
    back: list[int] = []
    for k, (_, n) in enumerate(places):
        at = bisect_right(tails, n)
        back.append(ends[at - 1] if at else -1)
        if at == len(tails):
            tails.append(n)
            ends.append(k)
        else:
            tails[at], ends[at] = n, k
    keep, k = set(), ends[-1] if ends else -1
    while k >= 0:
        keep.add(k)
        k = back[k]
    return [position for k, (position, _) in enumerate(places) if k not in keep]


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
        self._source_keys: Counter | None = None
        heads = Counter(ch for unit in source.units for line in unit.lines if line.columns is None for ch in head_bullets(line.text))
        # 줄이 다르게 나뉘면 한쪽에서만 줄머리가 된 기호가 글머리로 걷힌다: 한쪽에서 더 걷은 만큼은 없는 글도 생긴 글도 아니다.
        self._spare_heads = view.heads - heads
        coverage.spare_heads = heads - view.heads

    def _source_text(self, line) -> str:
        return source_line(line, self.fmt)

    def _keys(self, line) -> list[str]:
        """원본 표 행의 칸 값(빈 칸 포함)."""
        return [value_key(cell_plain(text) if self.fmt in _PLAIN_MARKUP else text) for text in line.columns]

    def _own_key(self, key: str) -> bool:
        """첫 칸 값이 원본·결과 표에서 한 행씩만 가리키는지."""
        if self._source_keys is None:
            self._source_keys = Counter(next((cell for cell in self._keys(line) if cell), "") for unit in self.source.units
                                        for line in unit.lines if line.columns)
        return self._source_keys[key] == 1 and self.view.row_keys[key] == 1

    def _locate(self, index: ResultIndex, c: str, begin: int, row: bool, follows: int = -1, following: str = "") -> int:
        """원본 줄이 결과에 나오는 자리. 더 긴 숫자·낱말·다른 원본 줄의 일부이거나 표 밖과 표 안에 걸친 자리는 그 줄이 아니다.
        follows·following: 바로 앞 원본 줄이 끝난 자리와 다음 원본 줄(PDF는 줄바꿈이 낱말·숫자 가운데에 올 수 있다)."""
        at, rejected = index.text.find(c, begin), 0
        while at >= 0 and rejected < _MAX_REJECTED and not self._fits(index, at, c, row, at == follows, following):
            rejected += 1
            at = index.text.find(c, at + 1)
        return at

    def _fits(self, index: ResultIndex, at: int, c: str, row: bool, follows: bool, following: str) -> bool:
        end, text = at + len(c), index.text
        first, last = index.owner[at], index.owner[end - 1]
        if first == last and len(c) < index.size[first] and text[index.start[first]:index.start[first] + index.size[first]] in self._unit_lines:
            return False  # 그 결과 줄은 이 글로 시작하거나 끝나는 다른 원본 줄이다
        if first != last and (self.view.is_row(first) != self.view.is_row(last) or (row and at != index.start[first])):
            return False
        before = text[at - 1] if at and index.owner[at - 1] == first else ""
        after = text[end] if end < len(text) and index.owner[end] == last else ""
        if c[0].isdigit() and before and not follows:
            if (before.isdigit() or (before in ".," and at >= 2 and text[at - 2].isdigit())) and not index.spaced_before(at):
                return False
        if c[-1].isdigit() and after and not (self.fmt == "PDF" and following and text.startswith(following[:8], end)):
            if (after.isdigit() or (after in ".," and end + 1 < len(text) and text[end + 1].isdigit() and index.owner[end + 1] == last)) \
                    and not index.spaced_before(end):
                return False
        if len(c) <= 3 and self.fmt != "PDF":  # 짧은 줄은 다른 낱말의 일부와 우연히 같다('적합' ⊂ '부적합')
            if before and _script(before) and _script(before) == _script(c[0]) and not index.spaced_before(at):
                return False
            if after and _script(after) == "a" == _script(c[-1]) and not index.spaced_before(end):
                return False
        return True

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

    def furniture(self) -> dict[str, list[tuple[str, int]]]:
        """쪽마다 반복되는 줄(머리말·꼬리말·쪽 번호)의 모양: 이어진 숫자를 #으로 바꾼 compact 글 → 숫자 자리마다 (늘 같은 값 | 쪽 번호를 따름).
        숫자가 쪽 번호로도 고정값으로도 설명되지 않는 모양은 쪽 끝에 걸친 표 행이다(로트·측정값이 쪽마다 다르다)."""
        # Docling PDF 경로만 쪽 머리말·꼬리말을 결과 본문에서 뺀다(글자 층 파서 pdf-text는 그대로 둔다).
        if self.fmt != "PDF" or self.parser == "pdf-text":
            return {}
        units = [unit for unit in self.source.units if unit.lines]
        if len(units) < 3:
            return {}
        seen: dict[str, dict[int, list[int]]] = defaultdict(dict)
        for ordinal, unit in enumerate(units, 1):
            for c in self._edge_lines(unit):
                seen[_NUMBER_RUN.sub("#", c)].setdefault(unit.page or ordinal, [int(n[:12]) for n in _NUMBER_RUN.findall(c)])
        threshold = max(3, math.ceil(len(units) * 0.5))
        out = {}
        for shape, pages in seen.items():
            if not shape or len(pages) < threshold:
                continue
            rules = []
            for values in zip(*([(page, number) for number in found] for page, found in pages.items())):
                rules.append(max((("same", *Counter(n for _, n in values).most_common(1)[0]),
                                  ("page", *Counter(n - page for page, n in values).most_common(1)[0])), key=lambda rule: rule[2]))
            if all(count >= 0.8 * len(pages) for _, _, count in rules):
                out[shape] = [(kind, value) for kind, value, _ in rules]
        return out

    def _edge_lines(self, unit) -> list[str]:
        found = [c for c in (compact(self._source_text(line)) for line in unit.lines) if c]
        return list(dict.fromkeys(found[:3] + found[-3:]))

    @staticmethod
    def _is_furniture(c: str, page: int | None, furniture) -> bool:
        rules = furniture.get(_NUMBER_RUN.sub("#", c)) if furniture else None
        return rules is not None and all(int(n[:12]) == (value if kind == "same" else value + (page or 0))
                                         for n, (kind, value) in zip(_NUMBER_RUN.findall(c), rules))

    def check(self, unit, index, located: bool, furniture) -> TextCheck:
        """index·located: 이 단위의 결과 줄 색인과 위치 기록 여부(Verifier가 정한다). furniture: 대조에서 뺄 쪽 반복 줄 모양(furniture())."""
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
            out.add(unit, "high", "source_garbled", f"{unit.label}에는 글자가 아니라 작은 그림으로 그려진 글이 {unit.drawn}곳 있습니다(숫자·영문이 흔합니다). "
                    "글자 층에 없어 OCR 모델 없이는 결과에서 빠지고 자동 대조도 할 수 없습니다. 숫자가 빠지지 않았는지 원본을 보고 확인하세요."
                    if unit.drawn else f"{unit.label}의 원본 글자 층이 깨져 있어(글꼴의 유니코드 대응 없음) 자동 대조를 "
                    "할 수 없습니다. 결과 글자가 원본 화면과 같은지 사람이 확인하세요.",
                    line=unit_lines[0] if unit_lines else None, line_end=unit_lines[-1] if unit_lines else None)
            stats["spots"] = len(out.findings)
            return out
        lines = []
        beside: list[str] = []  # 대조에서 뺀 쪽 반복 줄
        edges = set(self._edge_lines(unit)) if furniture else set()
        for line in unit.lines:
            plain = self._source_text(line)
            c = compact(plain)
            if not c:
                continue
            if line.furniture or (c in edges and self._is_furniture(c, unit.page, furniture)):
                beside.append(c)
                continue
            lines.append((line, plain, c))
        if not lines:
            stats["state"] = "empty" if unit.kind in ("text", "empty") else unit.kind
            if unit.kind == "hidden":
                stats["state"] = "hidden"
            stats["coverage"] = None
            return out
        source_compact = "".join(c for _, _, c in lines)
        self._unit_lines = {c for _, _, c in lines}
        self._unit_counts = Counter(t.norm for _, plain, _ in lines for t in split_tokens(plain))
        total = sum(len(c) for _, _, c in lines)
        matched = 0
        self._excused: Counter = Counter()  # 빠진 기호로 세지 않는 것: 모양만 보통 숫자로 바뀐 각주 번호, 결과에서 줄머리가 된 기호
        cursor, anchor = 0, None
        flagged: dict[int, dict] = {}   # 원본 줄 번호(lines 안의 순서) → 의심 지점
        best_for: dict[int, int | None] = {}
        needed: dict[str, int] = {}
        reported: Counter = Counter()
        pending: list[int] = []
        shifted_rows: dict[int, dict] = {}
        verbatim: set[int] = set()
        beyond: set[int] = set()        # 결과 끝 '보충 추출'에서 찾은 줄
        follows = -1
        for position, (line, plain, c) in enumerate(lines):
            row = bool(line.columns) and sum(1 for text in line.columns if text.strip()) > 1
            following = lines[position + 1][2] if position + 1 < len(lines) else ""
            found = self._locate(index, c, cursor, row, follows, following)
            follows = -1
            if found < 0 and self.fmt == "PDF":
                found = self._rejoined(index, c, following, cursor)
                if found >= 0:  # 줄 끝에서 하이픈으로 나뉜 영어 낱말을 결과가 이었다
                    c = c[:-1]
                    matched += 1
            if found >= 0 and line.columns:
                n = index.line_at(found)
                if index.start[n] == found and self.view.is_row(n) and len(compact(index.plain[n])) == len(c):
                    spot = self._shifted(unit, line, plain, n)
                    if spot:
                        shifted_rows[position] = {"best": n, "spot": spot, "missing": 0, "equal": []}
                        self.coverage.cover(index, found, found + len(c))
                        self.coverage.changed.add(n)
                        cursor, anchor = found + len(c), n
                        best_for[position] = n
                        pending.append(position)
                        continue
            if found >= 0 and (len(c) <= _LABEL and index.size[index.line_at(found)] > len(c) or index.line_at(found) != index.line_at(found + len(c) - 1)) and (own := self.coverage.own_line(index, c)) >= 0:
                matched += len(c)                    # 문장 속이나 두 줄에 걸쳐 이어져 보이는 같은 글이 아니라 그 글만 있는 줄이 제 자리다
                verbatim.add(position)
                self.coverage.cover(index, own, own + len(c))
                best_for[position] = index.line_at(own)
                continue
            if 0 <= found <= cursor + max(200, 2 * len(c)):
                matched += len(c)
                verbatim.add(position)
                self.coverage.cover(index, found, found + len(c))
                cursor = follows = found + len(c)
                anchor = index.line_at(found)
                best_for[position] = anchor
                continue
            anywhere = found if found >= 0 else self._locate(index, c, 0, row, following=following)
            if anywhere >= 0:
                if c not in needed:
                    needed[c] = self._deficit(index, plain, c, source_compact)
                deficit = needed[c]
                if deficit <= 0 or reported[c] >= deficit:
                    matched += len(c)
                    verbatim.add(position)
                    own = self.coverage.own_line(index, c)
                    if own >= 0:
                        self.coverage.cover(index, own, own + len(c))
                    else:
                        self.coverage.claim(index, c, anywhere)
                    cursor = max(cursor, anywhere + len(c)) if found >= 0 else cursor
                    anchor = index.line_at(anywhere) if found >= 0 else anchor
                    best_for[position] = index.line_at(anywhere)
                    continue
                reported[c] += 1
                severity = "high" if is_sensitive(plain) or any(is_verdict(t.norm) for t in split_tokens(plain)) else "medium"
                entry = _entry(unit, severity, "missing",
                               f"원본 {line.ref}의 글이 원본에는 {self._times(plain, c, source_compact)}번, 결과에는 "
                               f"{max(0, self._times(plain, c, source_compact) - deficit)}번 나옵니다(같은 글 하나가 빠짐).",
                               line.ref, anchor, plain, plain.strip(), self.view.text_at(anchor), "", "before")
                best_for[position] = anchor
                out.findings.append(entry)
                flagged[position] = entry
                continue
            if len(c) >= 4 and (c in self.view.supplement_text or line.columns and unit.key == "headers" and self.fmt in ("DOCX", "DOCM")
                                and all(compact(cell) in self.view.supplement_text or compact(cell) in self.whole.text for cell in line.columns)):
                beyond.add(position)
                matched += len(c)
                self.supplement_hits += 1
                continue
            pending.append(position)
        for c in beside:
            at = index.text.find(c)
            if at >= 0:
                self.coverage.claim(index, c, at)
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
        self._order(out, unit, index, lines, {p: best_for[p] for p in verbatim if best_for.get(p) is not None})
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
            if unlayered(raw):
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
        lost = specials("".join(plain for at, (_, plain, _) in enumerate(lines) if at not in beyond)) - specials("".join(self.view.plain[n] for n in index.numbers))
        for ch, count in lost.items() if not collapsed else ():
            holders = [p for p, (_, plain, _) in enumerate(lines) if ch in fold(plain)]
            entries = [flagged[p] for p in holders if p in flagged and ch in fold(flagged[p]["source_hit"] or flagged[p]["source"])]
            count -= self._excused[ch] + max(0, self._spare_heads[ch])
            if not holders or count <= 0:
                continue
            if entries:  # 이미 짚은 줄에서 빠진 기호: 그 지점에 함께 적는다
                entries[0]["severity"] = "high"
                entries[0]["message"] += f" 기호 '{ch}' {count}건이 이 단위 결과에 없습니다."
                continue
            position = next((p for p in holders if p not in verbatim), holders[0])
            if position in flagged:
                flagged[position]["severity"] = "high"
                flagged[position]["message"] += f" 기호 '{ch}' {count}건이 이 단위 결과에 없습니다."
                continue
            line, plain, _ = lines[position]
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

    def _times(self, plain: str, c: str, source_compact: str) -> int:
        words = split_tokens(plain)
        return self._unit_counts[words[0].norm] if len(c) < 4 and len(words) == 1 else source_compact.count(c)

    def _deficit(self, index: ResultIndex, plain: str, c: str, source_compact: str) -> int:
        """이 줄의 글이 원본보다 결과에 몇 번 모자라는지. 짧은 줄은 다른 글의 일부로도 나오므로 낱말로 센다."""
        words = split_tokens(plain)
        if len(c) >= 4:
            return source_compact.count(c) - index.text.count(c)
        if len(words) != 1:
            return 0
        norm = words[0].norm
        if index is self.whole:
            return self._token_count(norm, "source") - self._token_count(norm, "result")
        return self._unit_counts[norm] - index.counts[norm]

    @staticmethod
    def _rejoined(index: ResultIndex, c: str, following: str, cursor: int) -> int:
        """줄 끝 하이픈으로 나뉜 낱말('vali-' + 'dation')이 결과에서 이어진 자리(없으면 -1)."""
        rest = re.match(r"[a-z]+", following)
        if not rest or len(c) < 3 or c[-1] != "-" or _script(c[-2]) != "a":
            return -1
        return index.text.find(c[:-1] + rest.group(0), cursor)

    def _order(self, out: TextCheck, unit, index: ResultIndex, lines: list[tuple], placed: dict[int, int]) -> None:
        """결과에 그대로 있지만 원본과 순서가 다른 표 행(표마다 한 건)과, 읽는 순서가 정해진 형식의 문단."""
        seen = Counter(c for _, _, c in lines)
        shown = Counter(compact(self.view.plain[n]) for n in index.numbers)
        tables: list[list[tuple[int, int]]] = [[]]
        paragraphs: list[tuple[int, int]] = []
        for position, (line, _, c) in enumerate(lines):
            n = placed.get(position)
            alone = n is not None and seen[c] == 1 and shown[c] <= 1
            if line.columns:
                if alone and self.view.is_row(n):
                    tables[-1].append((position, n))
                continue
            if tables[-1]:
                tables.append([])
            if alone and self.fmt in _READING_ORDER and len(c) >= 8 and not self.view.is_row(n):
                paragraphs.append((position, n))
        for places, kind, severity, where in [(rows, "row_moved", "medium", "결과 표에서 다른 순서에 있습니다(행 순서 바뀜)") for rows in tables] \
                + [(paragraphs, "moved", "low", "결과에서 앞뒤 글과 다른 순서에 있습니다(읽는 순서 확인)")]:
            moved = _out_of_order(places)
            if not moved:
                continue
            line, plain, _ = lines[moved[0]]
            n = dict(places)[moved[0]]
            names = ", ".join(lines[p][0].ref for p in moved[:3]) + (f" 외 {len(moved) - 3}곳" if len(moved) > 3 else "")
            out.add(unit, severity, kind, f"원본 {names}이(가) {where}.", ref=line.ref, line=n, source=clip(plain), source_hit=clip(plain),
                    result=self.view.text_at(n))

    def _candidates(self, index: ResultIndex, tokens: list, anchor_at: int | None) -> tuple[Counter, list[int]]:
        """짝이 될 만한 결과 줄: 드문 낱말을 나눠 가진 줄의 점수와, 앞줄이 끝난 자리 바로 뒤에서 아직 설명되지 않은 줄."""
        scores: Counter = Counter()
        full: dict[int, bool] = {}

        def used(n: int) -> bool:  # 보충 추출은 따로 보고, 다른 원본 줄로 이미 모두 설명된 결과 줄은 이 줄의 짝이 아니다
            if n not in full:
                full[n] = n in self.view.supplement or self.coverage.full(n)
            return full[n]

        for norm in dict.fromkeys(token.norm for token in tokens):
            owners = index.tokens.get(norm)
            if owners and len(owners) <= 400:
                for n in owners:
                    if not used(n):
                        scores[n] += 1.0 / len(owners)
        following = []
        if anchor_at is not None:
            for n in list(scores):
                if abs(index.position[n] - anchor_at) <= 3:
                    scores[n] *= 1.5
            following = [n for n in index.numbers[anchor_at + 1:anchor_at + 7] if index.text and compact(self.view.plain[n]) and not used(n)][:2]
        return scores, following

    def _diff_line(self, unit, index: ResultIndex, line, plain: str, c: str, source_compact: str, anchor: int | None) -> dict:
        tokens = split_tokens(plain)
        outcome = {"best": None, "missing": len(c), "spot": None, "equal": []}
        if not tokens:
            return outcome
        if _RULE_LINE.fullmatch(c):         # 글자로 그은 가로줄(-----)은 결과에서 표 구분 줄과 같아 견줄 글이 아니다
            return {**outcome, "missing": 0}
        anchor_at = index.position.get(anchor) if anchor is not None else None
        scores, following = self._candidates(index, tokens, anchor_at)
        source_norms = [t.norm for t in tokens]

        def align(numbers_: list[int]):
            found = [(token, n) for n in numbers_ for token in self.coverage.free_tokens(n)]  # 결과 글자는 원본 글 하나만 설명한다
            ops = SequenceMatcher(None, source_norms, [t.norm for t, _ in found], autojunk=False).get_opcodes()
            return found, ops, sum(i2 - i1 for tag, i1, i2, _, _ in ops if tag == "equal")

        def likeness(n: int) -> tuple:
            found, _, aligned = aligned_with[n]
            # 두 줄이 값이나 이름을 서로 바꿨으면 어느 쪽과도 비슷하다: 차례가 맞는 줄, 첫 낱말이 같은 줄을 먼저 본다.
            return (aligned / len(tokens) + (0.25 if following and n == following[0] else 0.1 if n in following else 0)
                    + (0.1 if found and found[0][0].norm == source_norms[0] else 0), round(scores[n], 9), -n)

        nearby = [n for n, _ in sorted(scores.items(), key=lambda pair: (-round(pair[1], 9), pair[0]))[:4]]
        aligned_with = {n: align([n]) for n in dict.fromkeys(nearby + [n for n in following if scores[n]])}
        aligned_with = {n: made for n, made in aligned_with.items() if made[2]}
        if not aligned_with:
            hit = plain.strip()
            severity = "high" if is_sensitive(hit) or any(is_verdict(t.norm) for t in tokens) else "medium" if len(c) >= 6 else "low"
            outcome["spot"] = _entry(unit, severity, "missing", f"원본 {line.ref}의 글이 결과에 없습니다.", line.ref,
                                              anchor, plain, hit, self.view.text_at(anchor), "", "before")
            outcome["best"] = anchor
            return outcome
        best = max(aligned_with, key=likeness)
        outcome["best"] = best
        at = index.position[best]

        # 가장 닮은 결과 줄 하나와 먼저 맞춘다. 원본 한 줄이 결과 여러 줄에 걸친 경우에만 앞뒤 줄을 붙인다
        # (앞뒤 줄의 같은 낱말에 맞춰져 바뀐 글을 놓치지 않게: '±1.0 °C' → '°F'가 다음 행의 '°C'와 맞는 경우).
        result_tokens, opcodes, aligned = aligned_with[best]
        if line.columns and self.view.is_row(best) and aligned < 0.8 * len(tokens) and not set(filter(None, self._keys(line))) & set(self._row_cells(best)):
            # 같은 칸이 하나도 없는 행: 구분자나 주소 꼬리 같은 흔한 글자만 닮은 다른 행이다
            outcome["spot"] = _entry(unit, "high" if weighty_change(plain) else "medium", "missing", f"원본 {line.ref}의 표 행이 결과에 없습니다.",
                                     line.ref, anchor, plain, plain.strip(), self.view.text_at(anchor), "", "before")
            outcome["best"] = anchor
            return outcome
        if aligned < len(tokens):
            window = index.numbers[max(0, at - 1): at + 2]
            if len(window) > 1:
                wide = align(window)
                gained = wide[2] - aligned
                # 줄이 나뉜 것이면 맞은 부분들이 이어져 있다. 사이에 다른 글이 끼면 다음 행의 같은 값에 맞춘 것이다(두 행의 값이 서로 바뀐 표).
                if (gained >= 2 or (aligned < 0.6 * len(tokens) and gained > 0)) and _between(wide[1]) - _between(opcodes) <= gained:
                    result_tokens, opcodes, aligned = wide
        outcome["equal"] = [result_tokens[j] for tag, _, _, j1, j2 in opcodes if tag == "equal" for j in range(j1, j2)]
        trusted = (len(tokens) >= 3 and aligned / len(tokens) >= 0.6) or (
            len(tokens) == len(result_tokens) == 2 and aligned == 1 and opcodes[0][0] == "equal")
        weighty = any(is_sensitive(t.norm) or is_verdict(t.norm) for t in tokens)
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
            if single and self._spare_heads[seg] > 0:  # 결과에서 줄머리가 되어 글머리로 걷힌 기호
                self._spare_heads[seg] -= 1
                self._excused[seg] += 1
                continue
            short = len(seg) <= 3
            whole = index is self.whole  # 위치 없는 결과: 결과 전체와 원본 전체를 센다(단위끼리 세면 다른 단위의 같은 글로 넘어간다)
            if single:  # 낱말 하나는 낱말로 센다('적합'은 '부적합' 안에서 세지 않는다)
                norm = tokens[i1].norm
                elsewhere = self._token_count(norm, "result") >= self._token_count(norm, "source")
                expected = self._token_count(norm, "source") if whole else self._unit_counts[norm]
                present = index.counts[norm] >= expected
            else:
                elsewhere = self.whole.text.count(seg) >= self.source_all.count(seg)
                present = index.text.count(seg) >= (self.source_all if whole else source_compact).count(seg)
            produced_tokens = [t for t, _ in result_tokens[j1:j2]] if tag == "replace" else []
            replaced = trusted and bool(produced_tokens)  # 나머지가 맞는 줄의 그 자리에 다른 글이 있다: 다른 곳에 같은 글이 있어도 바뀐 것이다
            if present and not replaced and not (short and trusted) and (len(seg) > 1 or not seg.isdigit()):
                self.coverage.claim_elsewhere(index, tokens[i1].norm if single else seg, single)
                continue  # 같은 단위의 다른 곳에 있다(줄바꿈·표 칸·순서 차이)
            if len(seg) >= 4 and seg in self.view.supplement_text:
                self.supplement_hits += 1
                continue
            moved = index is not self.whole and elsewhere and not replaced
            if moved:
                self.coverage.claim_elsewhere(self.whole, tokens[i1].norm if single else seg, single)
            produced = ""
            produced_line = result_tokens[j1][1] if j1 < len(result_tokens) else (result_tokens[-1][1] if result_tokens else best)
            if produced_tokens:
                first, last = result_tokens[j1], result_tokens[j2 - 1]
                if first[1] == last[1]:
                    produced = fold(self.view.plain[first[1]])[first[0].start:last[0].end]
                else:
                    produced = fold(self.view.plain[first[1]])[first[0].start:]
            swapped = replaced and present
            footnote = self._footnote_mark(folded, tokens[i1].start, original, produced)
            critical = is_critical(tokens, i1, i2) or flips(original, produced) or (swapped and weighty)
            if tag == "replace":
                critical = critical or is_critical([t for t, _ in result_tokens], j1, j2)
            segments.append({"tag": tag, "original": original, "seg": seg, "moved": moved, "here": present, "swapped": swapped, "footnote": footnote,
                             "produced": produced, "line": produced_line, "critical": critical and not footnote})
        if not segments:
            outcome["missing"] = 0
            norms = [t.norm for t, _ in aligned_with[best][0]]
            if aligned < len(tokens) and self.view.is_row(best) and not Counter(source_norms) - Counter(norms):
                # 한 줄의 낱말이 모두 같은 표 행에 있는데 차례가 다르다: 줄바꿈 차이가 아니라 칸이 서로 바뀐 것이다.
                moved = folded[tokens[opcodes[0][1]].start:tokens[opcodes[0][2] - 1].end] if opcodes[0][0] != "equal" else next(
                    folded[tokens[i1].start:tokens[i2 - 1].end] for tag, i1, i2, _, _ in opcodes if tag in ("replace", "delete"))
                self.coverage.changed.add(best)
                outcome["spot"] = _entry(unit, "high" if weighty else "medium", "cell_swapped",
                                         f"원본 {line.ref}의 글이 결과의 같은 행에 다른 차례로 있습니다(칸이 서로 바뀌었는지 확인): '{clip(moved, 0, 60)}'.",
                                         line.ref, best, plain, moved, self.view.text_at(best, moved), "")
            return outcome
        if len(tokens) >= 3 and aligned / len(tokens) < 0.34:
            for entry in segments:
                entry["tag"], entry["produced"] = "delete", ""
                entry["line"] = anchor if anchor is not None else entry["line"]
            outcome["best"] = anchor
            outcome["equal"] = []
        real = [s for s in segments if not s["moved"]]
        if real and len(tokens) >= 3 and aligned / len(tokens) < 0.34 and sum(len(s["seg"]) for s in real) >= 0.5 * len(c):
            real = segments = [{"tag": "delete", "original": plain.strip(), "seg": c, "moved": False, "here": False, "swapped": False, "footnote": False,
                                "produced": "", "line": anchor if anchor is not None else real[0]["line"], "critical": is_critical(tokens, 0, len(tokens))}]
        outcome["missing"] = sum(len(s["seg"]) for s in real)
        shown = (real or segments)[:3]
        hit = " … ".join(s["original"] for s in shown)
        produced = " … ".join(s["produced"] for s in shown if s["produced"])
        target_line = shown[0]["line"]
        if not real:
            kind, severity = "moved", "low"
            place = "그 자리가 아니라 같은 단위의 다른 곳에만 있습니다" if all(s["here"] for s in shown) else "이 단위가 아닌 다른 곳에서만 보입니다"
            message = f"원본 {line.ref}의 '{clip(hit, 0, 60)}'이(가) {place}(순서·위치 확인)."
        else:
            changed = any(s["tag"] == "replace" and s["produced"] for s in real)
            kind = "changed" if changed else "missing"
            sensitive = any((is_sensitive(s["original"]) or s["critical"]) and not s["footnote"] for s in real)
            size = sum(len(s["seg"]) for s in real)
            replaced_word = any(s["swapped"] or (s["produced"] and len(s["seg"]) >= 2) for s in real)
            severity = "high" if sensitive else "medium" if size >= 6 or replaced_word else "low"
            if changed:
                message = f"원본 '{clip(hit, 0, 60)}'이(가) 결과에서 '{clip(produced, 0, 60)}'(으)로 다릅니다."
                if all(s["footnote"] for s in real):
                    message = f"원본의 각주 번호 '{clip(hit, 0, 60)}'이(가) 결과에서 보통 숫자 '{clip(produced, 0, 60)}'(으)로 이어집니다."
                elif any(s["swapped"] for s in real):
                    message += " 원본의 이 글은 결과의 다른 자리에 있습니다(두 곳의 값이 서로 바뀌었는지 확인)."
                self.coverage.changed.update(s["line"] for s in real if s["produced"] and s["line"])
            elif hit == plain.strip():
                message = f"원본 {line.ref}의 글이 결과에 없습니다(있어야 할 자리: 결과 줄 {target_line} 근처)." if target_line else f"원본 {line.ref}의 글이 결과에 없습니다."
            else:
                message = f"원본 '{clip(hit, 0, 60)}'이(가) 결과에 없습니다."
            for s in real:
                if s["footnote"]:
                    self._excused.update(s["seg"])
        outcome["spot"] = _entry(unit, severity, kind, message, line.ref, target_line, plain, hit,
                                          self.view.text_at(target_line, shown[0]["produced"]), produced,
                                          "before" if hit == plain.strip() and not produced else "same")
        return outcome

    @staticmethod
    def _footnote_mark(folded: str, start: int, original: str, produced: str) -> bool:
        """글 뒤에 붙은 위첨자 번호가 보통 숫자로 바뀌기만 했는지. 숫자·로마자 뒤(10⁶, cm²)는 값과 단위라 아니다."""
        before = folded[start - 1] if start else ""
        return (bool(_FOOTNOTE_MARK.fullmatch(original)) and unicodedata.normalize("NFKC", original) == produced
                and bool(before) and not before.isdigit() and _script(before) != "a" and not before.isspace())

    def _row_cells(self, n: int) -> list[str]:
        return self.view.table_row(n)[1]

    def _shifted(self, unit, line, plain: str, n: int) -> dict | None:
        return self._boundary_shift(unit, line, plain, n) or self._column_shift(unit, line, plain, n)

    def _boundary_shift(self, unit, line, plain: str, n: int) -> dict | None:
        """행의 글자가 완전히 같아도 칸이 갈린 위치가 다르면 서로 다른 값이다."""
        wanted = [value for value in self._keys(line) if value]
        got = [value for value in self._row_cells(n) if value]
        if wanted == got or _solid(wanted) != _solid(got) or any("|" in text for text in line.columns):
            return None
        first = next(i for i, (a, b) in enumerate(zip(wanted, got)) if a != b)
        before, after = wanted[first:first + 2], got[first:first + 2]
        high = any(is_sensitive(value) or is_verdict(value) for value in before + after)
        return _entry(unit, "high" if high else "medium", "changed",
                      f"원본 {line.ref}과 결과의 표 칸 경계가 다릅니다. '{clip(' | '.join(before))}' → '{clip(' | '.join(after))}'",
                      line.ref, n, plain, before[0], self.view.text_at(n, after[0]), after[0])

    def _column_shift(self, unit, line, plain: str, n: int) -> dict | None:
        """칸 값은 같지만 빈 칸의 자리가 달라 값이 다른 열에 놓인 행. 가로 병합이 있으면 원본 칸 수가 결과보다 적어 자리를 비교하지 않는다."""
        wanted, got = self._keys(line), self._row_cells(n)
        if len(wanted) != len(got) or wanted == got or [v for v in wanted if v] != [v for v in got if v]:
            return None
        places = list(zip((i for i, v in enumerate(wanted) if v), (i for i, v in enumerate(got) if v)))
        moved = [(line.columns[a].strip(), a + 1, b + 1) for a, b in places if a != b]
        high = any(is_sensitive(value) or is_verdict(value) for value, _, _ in moved)
        named = ", ".join(f"'{clip(value, 0, 30)}' {a}열 → {b}열" for value, a, b in moved[:3]) + (f" 외 {len(moved) - 3}칸" if len(moved) > 3 else "")
        return _entry(unit, "high" if high else "medium", "cell_moved", f"원본 {line.ref}의 값이 결과 표에서 다른 열에 있습니다(빈 칸이 밀림): {named}.",
                      line.ref, n, plain, moved[0][0], self.view.text_at(n, moved[0][0]), moved[0][0])

    def _diff_row(self, unit, index: ResultIndex, line, plain: str, c: str, anchor: int | None) -> dict | None:
        """원본 표 행을 결과 표 행과 칸 단위로 맞춘다(칸 순서 바뀜·칸 값 바뀜·빠진 칸·덧붙은 칸). 맞는 결과 행이 없으면 None."""
        wanted = [cell for cell in self._keys(line) if cell]
        if len(wanted) < 2:
            return None
        scores: Counter = Counter()
        for norm in dict.fromkeys(token.norm for token in split_tokens(plain)):
            owners = index.tokens.get(norm)
            if owners and len(owners) <= 400:
                for n in owners:
                    scores[n] += 1.0 / len(owners)
        near = index.position.get(anchor) if anchor is not None else None
        best, best_hits = None, 0.0
        need = Counter(wanted)
        lone_key = self._own_key(wanted[0])
        ranked = [n for n, _ in sorted(scores.items(), key=lambda pair: (-round(pair[1], 9), pair[0]))[:12]]
        if near is not None:
            ranked += [n for n in index.numbers[near + 1:near + 4] if n not in ranked]
        for n in ranked:
            if n in self.view.supplement or not self.view.is_row(n) or self.coverage.full(n):
                continue  # 모두 설명된 행은 이미 다른 원본 행과 맞춘 결과 행이다
            cells = [cell for cell in self._row_cells(n) if cell]
            hits = sum((need & Counter(cells)).values())
            close = near is not None and abs(index.position[n] - near) <= 2
            same_key = bool(cells) and cells[0] == wanted[0] and (lone_key or close)  # 첫 칸이 행의 이름이다: 값이 바뀌어도 그 행이다
            if close and _solid(cells) == _solid(wanted):
                spot = self._shifted(unit, line, plain, n)
                if spot:
                    self.coverage.changed.add(n)
                    self.coverage.cover(index, index.start[n], index.start[n] + len(compact(self.view.plain[n])))
                    return {"best": n, "spot": spot, "missing": 0, "equal": []}
            if not same_key and (hits < max(2, 0.5 * len(wanted)) or (not close and hits < len(wanted) - 2)):
                continue  # 다른 행: 빠진 행을 닮은 다른 행에 붙이지 않는다
            hits += (0.5 if close else 0) + (1 if same_key else 0) + (0.25 if n not in self.coverage.changed else 0)  # 똑같이 닮았으면 아직 짝이 없는 행
            if hits > best_hits:
                best, best_hits = n, hits
        if best is None:
            return None
        got_cells = [cell for cell in self._row_cells(best) if cell]
        outcome = {"best": best, "missing": 0, "spot": None, "equal": []}
        if got_cells == wanted:
            self.coverage.cover(index, index.start[best], index.start[best] + len(compact(self.view.plain[best])))
            outcome["spot"] = self._column_shift(unit, line, plain, best)
            if outcome["spot"]:
                self.coverage.changed.add(best)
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
                if tag == "replace" and _solid(left) == _solid(right):  # 글은 같고 칸만 합쳐지거나 나뉨: 값이 놓인 열이 다르다
                    problems.append(("swapped", " | ".join(left), " | ".join(right)))
                    continue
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
        raw = self.view.raw[best - 1]
        left, right = dict(zip(self._keys(line), line.columns)), dict(zip(self._row_cells(best), cell_texts(raw)))
        problems = [(kind, _spelled(a, left), _spelled(b, right)) for kind, a, b in problems]
        critical = any(weighty_change(a, b) for _, a, b in problems)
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
