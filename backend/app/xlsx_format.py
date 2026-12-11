"""Excel 표시 형식: 셀에 저장된 값이 한국어 Excel 화면에 보이는 글자(00047, 0.00 bar, 10,203.45 ppm, 2026년 12월 11일).

Docling 2.150의 셀 표기(_format_excel_value)는 통화·백분율만 서식을 적용하고 나머지 사용자 지정 서식은 str(value)로 둔다.
그래서 앞자리 0(00000), 단위 글자("bar"), 천 단위 구분(#,##0), 요일·분수·한자 숫자가 결과에서 사라진다. 이 모듈이 숫자 서식을
풀고, 날짜·시간·분수·지수·조건·한자 숫자처럼 여기서 풀지 않는 서식은 원본 보기와 같은 해석기(app/xlsx_numfmt)로 푼다.
일반 서식 숫자는 칸 폭과 상관없이 유효 숫자 15자리까지 쓴다(화면의 11자 줄임은 칸 폭에 따른 표시라 결과에 넣지 않는다).
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext
import re

_COLOR = re.compile(r"\[(?:Black|Blue|Cyan|Green|Magenta|Red|White|Yellow|Color\s*\d+)\]", re.I)
_LOCALE = re.compile(r"\[\$([^\]-]*)(?:-[0-9A-Fa-f]+)?\]")
_DATE_TOKEN = re.compile(r"[ymdhs]|AM/PM|A/P", re.I)
_GENERAL = {"general", "", "@"}


def _sections(fmt: str) -> list[str]:
    sections, current, quoted, escaped = [], [], False, False
    for char in fmt:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            current.append(char)
            escaped = True
        elif char == '"':
            current.append(char)
            quoted = not quoted
        elif char == ";" and not quoted:
            sections.append("".join(current))
            current = []
        else:
            current.append(char)
    sections.append("".join(current))
    return sections


def _tokens(section: str) -> list[tuple[str, str]] | None:
    """('lit', 글자) | ('ph', 0#?) | ('dot', '.') | ('comma', ',') | ('pct', '%'). 다루지 못하는 서식이면 None."""
    tokens: list[tuple[str, str]] = []
    index = 0
    while index < len(section):
        char = section[index]
        if char == '"':
            end = section.find('"', index + 1)
            if end < 0:
                return None
            tokens.append(("lit", section[index + 1:end]))
            index = end + 1
            continue
        if char == "\\":
            if index + 1 < len(section):
                tokens.append(("lit", section[index + 1]))
            index += 2
            continue
        if char == "_":  # 다음 글자 폭만큼 빈칸
            tokens.append(("lit", " "))
            index += 2
            continue
        if char == "*":  # 칸을 채우는 반복 글자: 화면 폭에 따라 다르므로 넣지 않는다
            index += 2
            continue
        if char in "0#?":
            tokens.append(("ph", char))
        elif char == ".":
            tokens.append(("dot", char))
        elif char == ",":
            tokens.append(("comma", char))
        elif char == "%":
            tokens.append(("pct", char))
        elif char in "Ee/@[":
            return None  # 지수·분수·글자 자리·조건
        elif _DATE_TOKEN.match(section, index):
            return None
        else:
            tokens.append(("lit", char))
        index += 1
    return tokens


def _render(value: Decimal, tokens: list[tuple[str, str]]) -> str:
    kinds = [kind for kind, _ in tokens]
    if "ph" not in kinds:
        return "".join(text for kind, text in tokens if kind != "comma")
    first = kinds.index("ph")
    last = len(kinds) - 1 - kinds[::-1].index("ph")
    dot = next((i for i in range(first, len(kinds)) if kinds[i] == "dot"), None)
    int_end = dot if dot is not None and dot <= last else last + 1
    int_ph = "".join(text for kind, text in tokens[first:int_end] if kind == "ph")
    dec_ph = "".join(text for kind, text in tokens[int_end + 1:last + 1] if kind == "ph") if int_end <= last else ""
    int_kinds = kinds[first:int_end]
    grouping = any(kind == "comma" and "ph" in int_kinds[i + 1:] for i, kind in enumerate(int_kinds))
    # 정수 자리 끝(소수점 바로 앞)과 마지막 숫자 자리 뒤의 쉼표는 하나에 1,000으로 나눈다(#,##0,"천" · 0,.0 · 0.0,,"M").
    scale, before = 0, int_end - 1
    while before > first and kinds[before] == "comma":
        scale, before = scale + 1, before - 1
    after = last + 1
    while after < len(kinds) and kinds[after] == "comma":
        scale, after = scale + 1, after + 1
    value *= Decimal(100) ** kinds.count("pct")
    value /= Decimal(1000) ** scale
    with localcontext() as context:
        context.prec = max(28, value.adjusted() + len(dec_ph) + 4)
        rounded = value.quantize(Decimal(1).scaleb(-len(dec_ph)), rounding=ROUND_HALF_UP)
    whole, _, fraction = f"{rounded:.{len(dec_ph)}f}".partition(".")
    # 소수: '0' 자리까지는 남기고, 그 뒤 '#'·'?' 자리의 끝 0은 지운다('?'는 빈칸).
    required = len(dec_ph.rstrip("#?"))
    digits = list(fraction)
    while len(digits) > required and digits[-1] == "0":
        digits[-1] = " " if dec_ph[len(digits) - 1] == "?" else ""
        if digits[-1] == "":
            digits.pop()
        else:
            break
    fraction = "".join(digits)
    zeros = int_ph.count("0")
    if whole == "0" and not zeros:
        whole = ""  # '#.##'의 0.5 → '.5'
    if grouping and whole:
        whole = f"{int(whole):,}"
    if len(whole.replace(",", "")) < zeros:
        whole = whole.rjust(len(whole) + zeros - len(whole.replace(",", "")), "0")
    if "?" in int_ph:
        whole = whole.rjust(zeros + int_ph.count("?"))
    inner = tokens[first:int_end]
    if any(kind == "lit" for kind, _ in inner):
        # 자리 사이 글자(000-00): 숫자를 오른쪽 자리부터 채우고, 남은 숫자는 맨 왼쪽 자리 앞에 붙인다.
        digits, built = list(whole.replace(",", "").lstrip("0") or ""), []
        for index in range(len(inner) - 1, -1, -1):
            kind, text = inner[index]
            if kind == "lit":
                built.append(text)
            elif kind == "ph":
                built.append(digits.pop() if digits else {"0": "0", "?": " "}.get(text, ""))
                if index == next(i for i, (k, _) in enumerate(inner) if k == "ph") and digits:
                    built.append("".join(digits))
                    digits = []
        whole = "".join(reversed(built))
    number = whole + ("." + fraction if dot is not None and (fraction or dot <= last) else ("." if dot is not None else ""))
    out = [text for kind, text in tokens[:first] if kind != "comma"]
    out.append(number)
    out += [text for index, (kind, text) in enumerate(tokens) if int_end <= index <= last and kind == "lit"]  # 소수 자리 사이 글자(드묾)
    out += [text for index, (kind, text) in enumerate(tokens) if index > last and kind in ("lit", "pct")]
    return "".join(out)


def display(value, number_format: str | None, *, number_id: int | None = None, epoch_1904: bool = False) -> str | None:
    """숫자·날짜·시간 칸의 화면 표기. number_id: 칸의 서식 번호(지역 형식·동아시아 기본 서식을 푼다).
    해석할 수 없으면 None(호출한 쪽의 기본 표기를 쓴다)."""
    from datetime import date, time, timedelta
    from app.xlsx_numfmt import plain, render, screen_format

    if isinstance(value, bool) or isinstance(value, str) or value is None:
        return None
    number_format = screen_format(number_format, number_id)
    if isinstance(value, (date, time, timedelta)):
        try:
            return plain(render(value, number_format, epoch_1904=epoch_1904)) or None
        except Exception:  # noqa: BLE001 — 해석하지 못한 날짜 서식은 원래 처리에 맡긴다
            return None
    if not isinstance(value, (int, float)):
        return None
    shown = _number_display(value, number_format)
    if shown is None or "dbnum" in (number_format or "").lower():
        try:
            shown = plain(render(value, number_format, epoch_1904=epoch_1904)) or shown
        except Exception:  # noqa: BLE001
            pass
    return shown


def _number_display(value, number_format: str | None) -> str | None:
    fmt = (number_format or "").strip()
    if fmt.lower() in _GENERAL:
        if isinstance(value, float):
            if value != value or value in (float("inf"), float("-inf")):
                return None
            if value.is_integer() and abs(value) < 1e15:
                return str(int(value))
            text = f"{value:.15g}"
            return text if "e" not in text else None
        return str(value)
    fmt = _COLOR.sub("", fmt)
    fmt = _LOCALE.sub(lambda m: f'"{m.group(1)}"' if m.group(1) else "", fmt)
    sections = _sections(fmt)
    if len(sections) > 4:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    if not amount.is_finite():
        return None
    if amount < 0 and len(sections) > 1:
        section, sign = sections[1], ""
    elif amount == 0 and len(sections) > 2:
        section, sign = sections[2], ""
    else:
        section, sign = sections[0], "-" if amount < 0 else ""
    tokens = _tokens(section)
    if tokens is None:
        return None
    rendered = _render(abs(amount), tokens)
    if sign and not re.search(r"[1-9]", rendered):
        sign = ""  # 반올림해 0이 된 음수는 부호를 붙이지 않는다
    return sign + rendered

