"""원본 보기가 칸 값을 Excel 화면과 같은 글자로 그리는 표시 형식 해석(보기 전용: 파싱·원본 글자·자동 대조는 xlsx_format을 쓴다).

구역(양수;음수;0;글)과 조건([<60]), 색([Red]·[Color10]), 지역([$-412]·[$₩-412]), 한자·한글 숫자([DBNum1~4]),
숫자(0 # ? . , % E+ 분수), 날짜·시간(y m d h s, 요일 aaa·ddd, 오전/오후, 경과 [h]), 글자(@), 빈 칸 _x, 채우기 *x.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from fractions import Fraction
import math
import re

# Excel 8색 이름과 [ColorN](N=1~56 → 색 번호표 8~63) 기본값
_NAMED = {"black": "#000000", "white": "#FFFFFF", "red": "#FF0000", "green": "#00FF00", "blue": "#0000FF",
          "yellow": "#FFFF00", "magenta": "#FF00FF", "cyan": "#00FFFF"}
_DEFAULT_INDEXED = (
    "000000", "FFFFFF", "FF0000", "00FF00", "0000FF", "FFFF00", "FF00FF", "00FFFF", "800000", "008000", "000080", "808000",
    "800080", "008080", "C0C0C0", "808080", "9999FF", "993366", "FFFFCC", "CCFFFF", "660066", "FF8080", "0066CC", "CCCCFF",
    "000080", "FF00FF", "FFFF00", "00FFFF", "800080", "800000", "008080", "0000FF", "00CCFF", "CCFFFF", "CCFFCC", "FFFF99",
    "99CCFF", "FF99CC", "CC99FF", "FFCC99", "3366FF", "33CCCC", "99CC00", "FFCC00", "FF9900", "FF6600", "666699", "969696",
    "003366", "339966", "003300", "333300", "993300", "993366", "333399", "333333")
_GENERAL = {"general", "@general"}
BRACKET_COLOR = re.compile(r"\[\s*(?:black|blue|cyan|green|magenta|red|white|yellow|color\s*\d+)\s*\]", re.I)
_COND = re.compile(r"^(<=|>=|<>|<|>|=)\s*(-?[0-9.]+(?:[eE][+-]?\d+)?)$")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_KO_DAYS = "월화수목금토일"
_KO_LOCALES = {"412", "0412", "ko", "ko-kr"}


# 동아시아 기본 제공 서식(27~36, 50~58): 정의가 파일에 없고 쓴 사람의 지역에 따라 뜻이 정해진다(ECMA-376 18.8.30).
# 고객 문서가 한국어 Excel에서 나오므로 한국어(ko-KR) 뜻으로 읽는다. 31은 Excel이 'yyyy"년" m"월" d"일"'을 저장한 번호다.
KOREAN_BUILTIN = {
    27: 'yyyy"年" mm"月" dd"日"', 28: "mm-dd", 29: "mm-dd", 30: "mm-dd-yy", 31: 'yyyy"년" m"월" d"일"', 32: 'h"시" mm"분"',
    33: 'h"시" mm"분" ss"초"', 34: "yyyy-mm-dd", 35: "yyyy-mm-dd", 36: 'yyyy"年" mm"月" dd"日"', 50: 'yyyy"年" mm"月" dd"日"',
    51: "mm-dd", 52: "yyyy-mm-dd", 53: "yyyy-mm-dd", 54: "mm-dd", 55: "yyyy-mm-dd", 56: "yyyy-mm-dd", 57: 'yyyy"年" mm"月" dd"日"',
    58: "mm-dd",
}

# 지역 형식을 따르는 기본 서식: 파일에는 번호만 있고 Excel이 시스템의 간단한 날짜로 보인다(openpyxl은 'mm-dd-yy'로 읽는다).
LOCALE_BUILTIN = {14: "yyyy-mm-dd", 22: "yyyy-mm-dd h:mm"}


def format_id(cell) -> int | None:
    """openpyxl 칸의 서식 번호(numFmtId). 읽기 전용 칸은 style_array, 일반 칸은 _style."""
    style = getattr(cell, "style_array", None) or getattr(cell, "_style", None)
    return getattr(style, "numFmtId", None)


def screen_format(number_format: str | None, number_id: int | None) -> str | None:
    """한국어 Excel 화면이 쓰는 서식: 지역 형식 기본 서식과, 파일에 정의 없이 번호만 있는 동아시아 기본 서식을 푼다."""
    if number_id in LOCALE_BUILTIN:
        return LOCALE_BUILTIN[number_id]
    if (number_format or "General") == "General" and number_id in KOREAN_BUILTIN:
        return KOREAN_BUILTIN[number_id]
    return number_format


@dataclass
class Shown:
    text: str
    color: str | None = None                     # 표시 형식의 색
    fill: tuple[str, str, str] | None = None     # '*' 채우기: (앞 글, 채울 글자, 뒤 글). 화면 폭만큼 채울 글자를 늘린다
    number: bool = False                         # 숫자·날짜(옆 칸으로 넘치지 않고, 칸보다 길면 ####)
    general: float | None = None                 # 일반 서식 숫자: 칸이 좁으면 화면이 자릿수를 줄인다


@dataclass
class _Section:
    tokens: list[tuple[str, str]]
    condition: tuple[str, float] | None = None
    color: str | None = None
    locale: str | None = None
    dbnum: int = 0
    is_date: bool = False
    is_text: bool = False
    is_general: bool = False


def _palette_color(name: str, indexed: list[str] | None) -> str | None:
    name = name.strip().lower()
    if name in _NAMED:
        return _NAMED[name]
    match = re.fullmatch(r"color\s*(\d+)", name)
    if match and 1 <= int(match.group(1)) <= 56:
        index = int(match.group(1)) + 7
        table = indexed if indexed and len(indexed) > index else None
        base = table[index][-6:] if table else _DEFAULT_INDEXED[index - 8]
        return "#" + base.upper()
    return None


def _split_sections(fmt: str) -> list[str]:
    sections, current, quoted, escaped, bracket = [], [], False, False, False
    for char in fmt:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if char == "\\" and not quoted:
            current.append(char)
            escaped = True
            continue
        if char == '"':
            quoted = not quoted
        elif char == "[" and not quoted:
            bracket = True
        elif char == "]" and not quoted:
            bracket = False
        if char == ";" and not quoted and not bracket:
            sections.append("".join(current))
            current = []
            continue
        current.append(char)
    sections.append("".join(current))
    return sections


_DATE_LETTERS = set("ymdhsegb")


def _tokenize(text: str, indexed: list[str] | None) -> _Section:
    section = _Section(tokens=[])
    tokens = section.tokens
    i, n = 0, len(text)
    lower = text.lower()
    while i < n:
        char = text[i]
        if char == '"':
            end = text.find('"', i + 1)
            end = n if end < 0 else end
            tokens.append(("lit", text[i + 1:end]))
            i = end + 1
        elif char == "\\" and i + 1 < n:
            tokens.append(("lit", text[i + 1]))
            i += 2
        elif char == "_" and i + 1 < n:
            tokens.append(("lit", " "))
            i += 2
        elif char == "*" and i + 1 < n:
            tokens.append(("fill", text[i + 1]))
            i += 2
        elif char == "[":
            end = text.find("]", i)
            if end < 0:
                tokens.append(("lit", text[i:]))
                break
            inner = text[i + 1:end]
            low = inner.lower()
            if re.fullmatch(r"h+|m+|s+", low):
                tokens.append(("elapsed", low))
                section.is_date = True
            elif low.startswith("$"):
                symbol, _, locale = inner[1:].partition("-")
                if symbol:
                    tokens.append(("lit", symbol))
                if locale:
                    section.locale = locale.lower()
            elif low.startswith("dbnum") and low[5:].isdigit():
                section.dbnum = int(low[5:])
            elif _COND.match(inner.strip()):
                operator, number = _COND.match(inner.strip()).groups()
                section.condition = (operator, float(number))
            else:
                color = _palette_color(inner, indexed)
                if color:
                    section.color = color
            i = end + 1
        elif lower.startswith("am/pm", i):
            tokens.append(("ampm", text[i:i + 5]))
            section.is_date = True
            i += 5
        elif lower.startswith("a/p", i):
            tokens.append(("ap", text[i:i + 3]))
            section.is_date = True
            i += 3
        elif lower.startswith("general", i):
            tokens.append(("general", "General"))
            section.is_general = True
            i += 7
        elif char in "0#?":
            tokens.append(("digit", char))
            i += 1
        elif char == ".":
            # 날짜의 '.0'(초 아래 자리)은 날짜 구역에서 따로 본다
            tokens.append(("dot", "."))
            i += 1
        elif char == ",":
            tokens.append(("comma", ","))
            i += 1
        elif char == "%":
            tokens.append(("pct", "%"))
            i += 1
        elif char in "Ee" and i + 1 < n and text[i + 1] in "+-":
            tokens.append(("exp", text[i:i + 2]))
            i += 2
        elif char == "/":
            tokens.append(("slash", "/"))
            i += 1
        elif char == "@":
            tokens.append(("text", "@"))
            section.is_text = True
            i += 1
        elif char.lower() in _DATE_LETTERS or (char.lower() == "a" and lower.startswith("aaa", i)):
            letter = char.lower()
            j = i
            while j < n and text[j].lower() == letter:
                j += 1
            tokens.append(("date", lower[i:j]))
            if letter != "b" or j - i > 1:
                section.is_date = True
            i = j
        else:
            tokens.append(("lit", char))
            i += 1
    if section.is_date:
        # 날짜 구역의 숫자 기호는 초 아래 자리(.0)만 뜻이 있다
        cleaned: list[tuple[str, str]] = []
        for kind, value in tokens:
            if kind == "dot":
                cleaned.append(("lit", "."))
            elif kind == "digit" and value == "0" and cleaned and cleaned[-1] in (("lit", "."), ("subsec", cleaned[-1][1])):
                if cleaned[-1] == ("lit", "."):
                    cleaned[-1] = ("subsec", "0")
                else:
                    cleaned[-1] = ("subsec", cleaned[-1][1] + "0")
            elif kind in ("digit", "comma", "pct", "slash", "exp"):
                cleaned.append(("lit", value))
            else:
                cleaned.append((kind, value))
        section.tokens = cleaned
    return section


def _parse(fmt: str, indexed: list[str] | None) -> list[_Section]:
    return [_tokenize(part, indexed) for part in _split_sections(fmt)][:4]


def _matches(condition: tuple[str, float], value: float) -> bool:
    operator, number = condition
    return {"<": value < number, "<=": value <= number, ">": value > number, ">=": value >= number,
            "=": value == number, "<>": value != number}[operator]


def _choose(sections: list[_Section], value: float) -> tuple[_Section, bool]:
    """(구역, 부호를 붙일지). 조건이 있는 구역은 조건대로, 없으면 양수;음수;0 순서."""
    numeric = [section for section in sections if not (section.is_text and not section.is_general and not _has_digits(section))]
    numeric = sections[:3] if len(sections) == 4 else numeric or sections
    if any(section.condition for section in numeric[:2]):
        first = numeric[0]
        if first.condition and _matches(first.condition, value):
            return first, value < 0 and not (first.condition[0] in ("<", "<=") and first.condition[1] <= 0)
        if len(numeric) > 1:
            second = numeric[1]
            if second.condition is None or _matches(second.condition, value):
                sign = value < 0 and not (second.condition is None or second.condition[0] in ("<", "<=") and second.condition[1] <= 0)
                return second, sign
            if len(numeric) > 2:
                return numeric[2], value < 0
        return first, value < 0
    if len(numeric) == 1:
        return numeric[0], value < 0
    if value < 0:
        return numeric[1], False
    if value == 0 and len(numeric) > 2:
        return numeric[2], False
    return numeric[0], False


def _has_digits(section: _Section) -> bool:
    return any(kind in ("digit", "general", "date", "elapsed") for kind, _ in section.tokens)


# ---------------------------------------------------------------- 일반 서식

def general(value: float) -> str:
    """일반 서식: 한 칸에 11자(음수 12자)까지. 정수는 11자리까지, 넘거나 아주 작으면 지수 표기(SheetJS SSF가 Excel과 맞춘 규칙)."""
    if value == 0:
        return "0"
    if isinstance(value, float) and not math.isfinite(value):
        return "#NUM!"
    value = float(value)
    width = 12 if value < 0 else 11
    exponent = math.floor(math.log10(abs(value)))
    if -4 <= exponent <= -1:
        text = _to_precision(value, 10 + exponent)
    elif abs(exponent) <= 9:
        text = _strip(f"{value:.12f}")
        if len(text) > width:
            text = _to_precision(value, 10)
            if len(text) > width:
                text = f"{value:.5e}"
    elif exponent == 10:
        text = f"{value:.10f}"[:12]
    else:
        text = _strip(f"{value:.11f}")
        if len(text) > width or text in ("0", "-0"):
            text = _to_precision(value, 6)
    return _strip(_normal_exponent(text.upper()))


def _strip(text: str) -> str:
    """소수 끝의 0과 남는 소수점을 지운다."""
    return re.sub(r"(?:\.0*|(\.\d*[1-9])0+)$", r"\1", text) if "." in text and "E" not in text.upper() else text


def _normal_exponent(text: str) -> str:
    if "E" not in text:
        return text
    text = re.sub(r"(?:\.0*|(\.\d*[1-9])0+)E", r"\1E", text)
    return re.sub(r"(E[+-])(\d)$", r"\g<1>0\2", text)


def _to_precision(value: float, digits: int) -> str:
    """자바스크립트 toPrecision과 같은 표기."""
    text = f"{value:.{digits - 1}e}"
    exponent = int(text.partition("e")[2])
    if exponent < -6 or exponent >= digits:
        return f"{text.partition('e')[0]}e{'+' if exponent >= 0 else '-'}{abs(exponent)}"
    return f"{value:.{max(0, digits - 1 - exponent)}f}"


# ---------------------------------------------------------------- 한자·한글 숫자

_HANJA = "〇一二三四五六七八九"
_FORMAL = "零壹貳參四五六七八九"
_HANGUL = "영일이삼사오육칠팔구"
_UNITS = {1: ("十", "百", "千"), 2: ("拾", "百", "阡"), 4: ("십", "백", "천")}
_BIG = {1: ("", "萬", "億", "兆", "京"), 2: ("", "萬", "億", "兆", "京"), 4: ("", "만", "억", "조", "경")}


def _dbnum_integer(number: int, kind: int) -> str:
    digits = {1: _HANJA, 2: _FORMAL, 4: _HANGUL}[kind]
    if number == 0:
        return digits[0]
    groups = []
    while number:
        number, rest = divmod(number, 10_000)
        groups.append(rest)
    out = []
    for level in range(len(groups) - 1, -1, -1):
        group = groups[level]
        if not group:
            continue
        part = []
        for place, divisor in ((2, 1000), (1, 100), (0, 10)):
            digit = group // divisor % 10
            if digit:
                part.append(digits[digit] + _UNITS[kind][place])  # Excel은 '一百'·'일백'처럼 1도 쓴다
        if group % 10:
            part.append(digits[group % 10])
        out.append("".join(part) + _BIG[kind][level])
    return "".join(out)


def _dbnum(text: str, kind: int) -> str:
    """숫자 글자를 한자·한글 숫자로. 정수 부분은 자리 단위(十百千萬)로, 소수 부분은 한 자씩."""
    if kind == 3:
        return text.translate({ord(str(d)): chr(0xFF10 + d) for d in range(10)})
    if kind not in (1, 2, 4):
        return text

    def whole(match: re.Match) -> str:
        integer, _, decimals = match.group(0).replace(",", "").partition(".")
        digits = {1: _HANJA, 2: _FORMAL, 4: _HANGUL}[kind]
        result = _dbnum_integer(int(integer), kind) if integer else ""
        if decimals:
            result += "." + "".join(digits[int(d)] for d in decimals)
        return result

    return re.sub(r"\d[\d,]*(?:\.\d+)?|\.\d+", whole, text)


# ---------------------------------------------------------------- 숫자 구역

def _number(section: _Section, magnitude: Decimal, negative: bool) -> str:
    tokens = [token for token in section.tokens if token[0] != "fill"]
    kinds = [kind for kind, _ in tokens]
    if "general" in kinds:
        body = general(float(magnitude))
        return ("-" if negative else "") + "".join(body if kind == "general" else value for kind, value in tokens if kind != "text")
    for kind in kinds:
        if kind == "pct":
            magnitude *= 100
    if "slash" in kinds:
        return ("-" if negative else "") + _fraction(tokens, magnitude)
    if "exp" in kinds:
        return ("-" if negative else "") + _exponent(tokens, magnitude)
    digit_positions = [index for index, kind in enumerate(kinds) if kind == "digit"]
    if not digit_positions:
        return ("-" if negative else "") + "".join(value for kind, value in tokens if kind in ("lit", "pct"))
    dot = next((index for index, kind in enumerate(kinds) if kind == "dot"), None)
    last_digit = digit_positions[-1]
    # 자리 기호 바로 뒤에 이어지는 쉼표(정수 끝 또는 마지막 기호 뒤)마다 1,000으로 나눈다
    scale_end = dot if dot is not None else len(kinds)
    integer_last = max([index for index in digit_positions if index < scale_end], default=-1)
    trailing = 0
    for anchor in {integer_last, last_digit}:
        index = anchor + 1
        while 0 <= anchor and index < len(kinds) and kinds[index] == "comma":
            trailing += 1
            index += 1
    magnitude /= Decimal(1000) ** trailing
    grouping = any(kind == "comma" for kind in kinds[:integer_last] if True) and any(
        kinds[i] == "comma" and any(k == "digit" for k in kinds[i + 1:integer_last + 1]) for i in range(integer_last))
    decimals = [index for index in digit_positions if dot is not None and index > dot]
    places = len(decimals)
    rounded = magnitude.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    whole, _, fraction = f"{rounded:f}".partition(".")
    whole = whole.lstrip("0")
    integer_marks = [index for index in digit_positions if dot is None or index < dot]
    out = [value if kind in ("lit", "pct") else "" for kind, value in tokens]
    if dot is not None:
        out[dot] = "."
    if integer_marks:
        minimum = sum(1 for index in integer_marks if tokens[index][1] == "0")
        pads = sum(1 for index in integer_marks if tokens[index][1] == "?")
        digits = whole.rjust(minimum, "0") if len(whole) < minimum else whole
        if grouping and digits:
            digits = f"{int(digits):,}"
        # 오른쪽 자리 기호부터 한 자씩, 남은 앞자리는 첫 기호에 모은다
        if grouping:
            out[integer_marks[0]] = digits.rjust(len(digits) + max(0, pads - max(0, len(whole) - minimum)), " ") if pads else digits
        else:
            remaining = digits
            for index in reversed(integer_marks):
                mark = tokens[index][1]
                if remaining:
                    out[index], remaining = remaining[-1], remaining[:-1]
                else:
                    out[index] = "0" if mark == "0" else " " if mark == "?" else ""
            if remaining:
                out[integer_marks[0]] = remaining + out[integer_marks[0]]
    elif whole:
        out[dot if dot is not None else 0] = whole + (out[dot] if dot is not None else "")
    if decimals:
        fraction = fraction.ljust(places, "0")
        # 뒤쪽 0은 '#'이면 지우고 '?'면 빈칸
        chars = list(fraction)
        for position in range(places - 1, -1, -1):
            mark = tokens[decimals[position]][1]
            if chars[position] == "0" and mark in "#?":
                chars[position] = "" if mark == "#" else " "
            else:
                break
        for position, index in enumerate(decimals):
            out[index] = chars[position]
    text = "".join(out)
    if negative and re.search(r"[1-9]", text):
        text = "-" + text
    return text


def _exponent(tokens: list[tuple[str, str]], magnitude: Decimal) -> str:
    kinds = [kind for kind, _ in tokens]
    split = kinds.index("exp")
    head, tail = tokens[:split], tokens[split + 1:]
    head_kinds = [kind for kind, _ in head]
    dot = head_kinds.index("dot") if "dot" in head_kinds else None
    int_marks = [value for kind, value in (head[:dot] if dot is not None else head) if kind == "digit"]
    dec_marks = [value for kind, value in (head[dot + 1:] if dot is not None else []) if kind == "digit"]
    exp_marks = [value for kind, value in tail if kind == "digit"]
    places = len(dec_marks)
    step = len(int_marks) if len(int_marks) > 1 and "#" in int_marks else 1
    if magnitude == 0:
        exponent = 0
    else:
        exponent = math.floor(math.log10(float(magnitude)))
        exponent = math.floor(exponent / step) * step
    mantissa = (magnitude.scaleb(-exponent)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    if magnitude and mantissa >= Decimal(10) ** step:
        exponent += step
        mantissa = (magnitude.scaleb(-exponent)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    whole, _, fraction = f"{mantissa:f}".partition(".")
    minimum = sum(1 for mark in int_marks if mark == "0")
    whole = whole.lstrip("0").rjust(minimum, "0") if whole.lstrip("0") or minimum else ""
    if fraction:
        chars = list(fraction)
        for position in range(len(chars) - 1, -1, -1):
            if chars[position] == "0" and dec_marks[position] in "#?":
                chars[position] = "" if dec_marks[position] == "#" else " "
            else:
                break
        fraction = "".join(chars)
    sign = "-" if exponent < 0 else ("+" if tokens[split][1][1] == "+" else "")
    power = str(abs(exponent)).rjust(sum(1 for mark in exp_marks if mark == "0"), "0")
    prefix = "".join(value for kind, value in head if kind == "lit" and head.index((kind, value)) < (head_kinds.index("digit") if "digit" in head_kinds else 0))
    suffix = "".join(value for kind, value in tail if kind == "lit")
    return f"{prefix}{whole}{'.' if dot is not None else ''}{fraction}{tokens[split][1][0]}{sign}{power}{suffix}"


def _fraction(tokens: list[tuple[str, str]], magnitude: Decimal) -> str:
    kinds = [kind for kind, _ in tokens]
    slash = kinds.index("slash")
    before, after = tokens[:slash], tokens[slash + 1:]
    # 분자 기호: 슬래시 바로 앞에서 이어지는 자리 기호. 그 앞(빈칸으로 떨어진) 자리 기호는 정수 부분
    numerator_marks: list[str] = []
    index = len(before) - 1
    while index >= 0 and before[index][0] == "digit":
        numerator_marks.insert(0, before[index][1])
        index -= 1
    integer_tokens = before[:index + 1]
    integer_marks = [value for kind, value in integer_tokens if kind == "digit"]
    denominator_text = "".join(value for kind, value in after if kind == "digit" or (kind == "lit" and value.isdigit()))
    fixed = int(denominator_text) if denominator_text.isdigit() and "#" not in denominator_text and "?" not in denominator_text else None
    denominator_marks = [value for kind, value in after if kind == "digit"]
    value = Fraction(str(magnitude))
    whole = int(value) if integer_marks else 0
    rest = value - whole
    if fixed:
        numerator, denominator = round(rest * fixed), fixed
    else:
        limit = 10 ** max(1, len(denominator_marks)) - 1
        approx = rest.limit_denominator(limit)
        numerator, denominator = approx.numerator, approx.denominator
    if integer_marks and numerator == denominator and numerator:
        whole, numerator = whole + 1, 0
    width_num, width_den = len(numerator_marks), len(denominator_marks) or len(denominator_text)
    integer_text = ""
    if integer_marks:
        minimum = sum(1 for mark in integer_marks if mark == "0")
        integer_text = str(whole) if whole or minimum else ""
        integer_text = integer_text.rjust(minimum, "0")
    gap = "".join(value for kind, value in integer_tokens if kind == "lit")
    if numerator == 0 and integer_marks:
        blank = " " * (width_num + 1 + width_den)
        return f"{integer_text or '0'}{gap and ' ' or ''}{blank}" if "?" in "".join(numerator_marks) else (integer_text or "0")
    numerator_text = str(numerator).rjust(width_num) if "?" in numerator_marks else str(numerator)
    denominator_text = str(denominator).ljust(width_den) if "?" in denominator_marks else str(denominator)
    lead = f"{integer_text}{gap}" if integer_text else (" " * (len(integer_marks) + len(gap)) if "?" in integer_marks else "")
    suffix = "".join(value for kind, value in after if kind == "lit" and not value.isdigit())
    return f"{lead}{numerator_text}/{denominator_text}{suffix}"


# ---------------------------------------------------------------- 날짜·시간

def serial(value, epoch_1904: bool = False) -> float | None:
    """날짜·시간 값 → Excel 일련번호."""
    if isinstance(value, datetime):
        base = datetime(1904, 1, 1) if epoch_1904 else datetime(1899, 12, 30)
        delta = value.replace(tzinfo=None) - base
        number = delta.days + delta.seconds / 86400 + delta.microseconds / 86_400_000_000
        if not epoch_1904 and number < 61:
            number -= 1  # 1900년 2월 29일(Lotus 호환으로 있는 날) 앞
        return number
    if isinstance(value, date):
        return serial(datetime(value.year, value.month, value.day), epoch_1904)
    if isinstance(value, time):
        return (value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1e6) / 86400
    if isinstance(value, timedelta):
        return value.total_seconds() / 86400
    return None


def _calendar(number: float, epoch_1904: bool) -> tuple[int, int, int, int]:
    """일련번호 → (년, 월, 일, 요일 0=월). 1900 체계의 60은 1900-02-29."""
    days = math.floor(number)
    if epoch_1904:
        day = date(1904, 1, 1) + timedelta(days=days)
    elif days == 60:
        return 1900, 2, 29, 2
    elif days == 0:
        return 1900, 1, 0, 5
    else:
        day = date(1899, 12, 31) + timedelta(days=days - (1 if days > 60 else 0))
    return day.year, day.month, day.day, day.weekday()


def _date(section: _Section, number: float, epoch_1904: bool) -> str:
    tokens = section.tokens
    korean = (section.locale or "") in _KO_LOCALES
    subsec = max((len(value) for kind, value in tokens if kind == "subsec"), default=0)
    has_ampm = any(kind in ("ampm", "ap") for kind, _ in tokens)
    total = round(number * 86400 * 10 ** subsec) / 10 ** subsec
    day_serial = math.floor(total / 86400)
    seconds = total - day_serial * 86400
    if day_serial < 0 or day_serial > 2_958_465:
        return "#" * 8
    year, month, day, weekday = _calendar(day_serial, epoch_1904)
    hour, minute, second = int(seconds // 3600), int(seconds % 3600 // 60), seconds % 60
    out = []
    kinds = [kind for kind, _ in tokens]
    for index, (kind, value) in enumerate(tokens):
        if kind == "date":
            letter, count = value[0], len(value)
            if letter == "y" or letter == "e":
                out.append(f"{year % 100:02d}" if letter == "y" and count <= 2 else str(year))
            elif letter == "m":
                if _is_minute(tokens, index):
                    out.append(f"{minute:02d}" if count >= 2 else str(minute))
                elif count == 1:
                    out.append(str(month))
                elif count == 2:
                    out.append(f"{month:02d}")
                elif korean:
                    out.append(f"{month}월" if count < 5 else str(month))
                else:
                    out.append(_MONTHS[month - 1][:3] if count == 3 else _MONTHS[month - 1][0] if count >= 5 else _MONTHS[month - 1])
            elif letter == "d":
                if count == 1:
                    out.append(str(day))
                elif count == 2:
                    out.append(f"{day:02d}")
                elif korean:
                    out.append(_KO_DAYS[weekday] + ("요일" if count >= 4 else ""))
                else:
                    out.append(_DAYS[weekday][:3] if count == 3 else _DAYS[weekday])
            elif letter == "a":
                out.append(_KO_DAYS[weekday] + ("요일" if count >= 4 else ""))
            elif letter == "h":
                shown = hour % 12 or 12 if has_ampm else hour
                out.append(f"{shown:02d}" if count >= 2 else str(shown))
            elif letter == "s":
                whole_second = int(second)
                out.append(f"{whole_second:02d}" if count >= 2 else str(whole_second))
            elif letter in "gb":
                out.append(str(year + 543) if letter == "b" else "")
        elif kind == "subsec":
            fraction = second - int(second)
            out.append("." + f"{fraction:.{len(value)}f}"[2:])
        elif kind == "elapsed":
            letter = value[0]
            amount = {"h": total / 3600, "m": total / 60, "s": total}[letter]
            amount = math.floor(amount) if amount >= 0 else -math.floor(-amount)
            out.append(str(amount).rjust(len(value), "0"))
        elif kind == "ampm":
            out.append(("오전" if hour < 12 else "오후") if korean else ("AM" if hour < 12 else "PM"))
        elif kind == "ap":
            out.append(("A" if hour < 12 else "P") if value[0].isupper() else ("a" if hour < 12 else "p"))
        elif kind == "lit":
            out.append(value)
    del kinds
    return "".join(out)


def _is_minute(tokens: list[tuple[str, str]], index: int) -> bool:
    """m이 분인지: 바로 앞 시간 기호가 h이거나 바로 뒤가 s면 분."""
    for kind, value in reversed(tokens[:index]):
        if kind in ("date", "elapsed"):
            if value[0] == "h":
                return True
            break
    for kind, value in tokens[index + 1:]:
        if kind in ("date", "elapsed", "subsec"):
            return value[0] == "s"
    return False


# ---------------------------------------------------------------- 한 칸

def _apply_text(section: _Section, text: str) -> str:
    return "".join(text if kind == "text" else value for kind, value in section.tokens if kind in ("text", "lit"))


def _with_fill(section: _Section, render) -> tuple[str, tuple[str, str, str] | None]:
    """'*x'가 있는 구역: 앞·뒤 글을 따로 그려 채울 자리를 남긴다."""
    tokens = section.tokens
    position = next((index for index, (kind, _) in enumerate(tokens) if kind == "fill"), None)
    text = render(section)
    if position is None:
        return text, None
    marker = "\u0000"
    marked = _Section(tokens=tokens[:position] + [("lit", marker)] + [t for t in tokens[position + 1:] if t[0] != "fill"],
                      condition=section.condition, color=section.color, locale=section.locale, dbnum=section.dbnum,
                      is_date=section.is_date, is_text=section.is_text, is_general=section.is_general)
    left, _, right = render(marked).partition(marker)
    return left + right, (left, tokens[position][1], right)


def render(value, number_format: str | None, *, indexed: list[str] | None = None, epoch_1904: bool = False) -> Shown | None:
    """칸 값의 화면 표기. 빈 칸이면 None."""
    if value is None:
        return None
    fmt = (number_format or "General").strip() or "General"
    if isinstance(value, bool):
        return Shown("TRUE" if value else "FALSE")
    if isinstance(value, str):
        sections = _parse(fmt, indexed) if fmt.lower() not in _GENERAL else []
        text_section = sections[3] if len(sections) == 4 else next((s for s in sections if s.is_text), None) if len(sections) == 1 else None
        if text_section is None:
            return Shown(value)
        shown, fill = _with_fill(text_section, lambda s: _apply_text(s, value))
        return Shown(shown, color=text_section.color, fill=fill)
    number = serial(value, epoch_1904)
    if number is None:
        if not isinstance(value, (int, float)):
            return Shown(str(value))
        number = float(value)
    if isinstance(number, float) and not math.isfinite(number):
        return Shown("#NUM!", number=True)
    if fmt.lower() in _GENERAL:
        return Shown(general(number), number=True, general=float(number))
    try:
        sections = _parse(fmt, indexed)
        section, signed = _choose(sections, number)
        if section.is_text:
            return Shown(general(number), number=True, general=float(number))  # 글자 서식 칸의 숫자는 일반 서식으로 보인다
        if section.is_date:
            if number < 0:
                return Shown("#" * 8, number=True)
            text, fill = _with_fill(section, lambda s: _date(s, number, epoch_1904))
        else:
            magnitude = abs(Decimal(repr(float(number)))) if isinstance(number, float) else abs(Decimal(number))
            text, fill = _with_fill(section, lambda s: _number(s, magnitude, signed))
        if section.dbnum:
            text = _dbnum(text, section.dbnum)
            fill = tuple(_dbnum(part, section.dbnum) for part in fill) if fill else None  # type: ignore[assignment]
    except (ValueError, InvalidOperation, ArithmeticError, IndexError, KeyError, OverflowError):
        return Shown(general(number), number=True, general=float(number))
    general_value = float(number) if section.is_general and not section.dbnum and text.strip() == general(number) else None
    return Shown(text, color=section.color, fill=fill, number=True, general=general_value)


def plain(shown: Shown | None) -> str | None:
    """화면 표기에서 칸 폭에 따른 채우기·여백을 뺀 글(파싱 결과·원본 글자에 쓴다)."""
    if shown is None:
        return None
    if shown.fill:
        left, _, right = shown.fill
        return (left.strip() + right.strip()).strip()
    return shown.text.strip()
