"""조건부 서식 수식을 칸 값으로 계산하는 작은 계산기(보기 전용). 저장된 계산값(data_only)만 읽고 통합문서를 바꾸지 않는다.

Excel 규칙: 연산 순위(부호 > % > ^ > */ > +- > & > 비교), 비교는 숫자 < 글 < 논리 순서이고 글은 대소문자를 가리지 않는다.
빈 칸은 상대에 따라 0·""·FALSE. 상대 참조는 규칙 범위의 왼쪽 위 칸에서 지금 칸까지 옮겨 읽는다.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import math
import re
from typing import Any, Callable

from openpyxl.formula.tokenizer import Token, Tokenizer

from app.xlsx_layout import col_index


class XlError(str):
    """Excel 오류 값(#N/A 등)."""


class _Blank:
    def __repr__(self) -> str:
        return "BLANK"


BLANK = _Blank()
NA, VALUE, DIV0, REF, NUM, NAME = (XlError(code) for code in ("#N/A", "#VALUE!", "#DIV/0!", "#REF!", "#NUM!", "#NAME?"))
ERRORS = {"#N/A", "#VALUE!", "#DIV/0!", "#REF!", "#NUM!", "#NAME?", "#NULL!", "#GETTING_DATA", "#SPILL!", "#CALC!"}


class Unsupported(Exception):
    """계산기가 모르는 함수·참조(이름 정의, 구조적 참조 등)."""


@dataclass(frozen=True)
class Ref:
    sheet: str | None
    top: int
    left: int
    bottom: int
    right: int

    @property
    def single(self) -> bool:
        return self.top == self.bottom and self.left == self.right


@dataclass
class Context:
    sheet: str
    origin: tuple[int, int]
    at: tuple[int, int]
    read: Callable[[str, int, int], Any]           # (시트, 행, 열) → 값(빈 칸은 BLANK)
    extent: Callable[[str], tuple[int, int]]       # 시트 → 내용이 끝나는 (행, 열): 열·행 전체 참조를 자른다
    today: float                                   # 오늘의 일련번호


_EPOCH = date(1899, 12, 30)


def serial_of(day: date) -> float:
    return float((day - _EPOCH).days)


def date_of(number: float) -> date:
    return _EPOCH + timedelta(days=int(math.floor(number)))


# ---------------------------------------------------------------- 해석

_REF = re.compile(r"^(?:(?:'((?:[^']|'')+)'|([^'!]+))!)?(\$?)([A-Za-z]{1,3})?(\$?)(\d+)?(?::(\$?)([A-Za-z]{1,3})?(\$?)(\d+)?)?$")


def _parse_ref(text: str):
    match = _REF.match(text)
    if not match:
        raise Unsupported(text)
    quoted, plain, abs_c1, col1, abs_r1, row1, abs_c2, col2, abs_r2, row2 = match.groups()
    sheet = quoted.replace("''", "'") if quoted else plain
    if col1 is None and row1 is None:
        raise Unsupported(text)
    first = (col1, row1, bool(abs_c1), bool(abs_r1))
    second = (col2, row2, bool(abs_c2), bool(abs_r2)) if (col2 or row2) else first
    if (col1 is None) != (second[0] is None) or (row1 is None) != (second[1] is None):
        raise Unsupported(text)
    return ("ref", sheet, first, second)


class _Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = [token for token in tokens if token.type != Token.WSPACE]
        self.index = 0

    def peek(self) -> Token | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def take(self) -> Token:
        token = self.peek()
        if token is None:
            raise Unsupported("끝")
        self.index += 1
        return token

    def parse(self):
        node = self.comparison()
        if self.peek() is not None:
            raise Unsupported("남은 글")
        return node

    def _infix(self, values: tuple[str, ...], below):
        node = below()
        while (token := self.peek()) is not None and token.type == Token.OP_IN and token.value in values:
            self.take()
            node = ("op", token.value, node, below())
        return node

    def comparison(self):
        return self._infix(("=", "<>", "<", ">", "<=", ">="), self.concat)

    def concat(self):
        return self._infix(("&",), self.additive)

    def additive(self):
        return self._infix(("+", "-"), self.term)

    def term(self):
        return self._infix(("*", "/"), self.power)

    def power(self):
        return self._infix(("^",), self.unary)

    def unary(self):
        token = self.peek()
        if token is not None and token.type == Token.OP_PRE:
            self.take()
            operand = self.unary()
            return ("neg", operand) if token.value == "-" else operand
        return self.postfix()

    def postfix(self):
        node = self.primary()
        while (token := self.peek()) is not None and token.type == Token.OP_POST and token.value == "%":
            self.take()
            node = ("pct", node)
        return node

    def primary(self):
        token = self.take()
        if token.type == Token.OPERAND:
            if token.subtype == Token.NUMBER:
                return ("lit", float(token.value))
            if token.subtype == Token.TEXT:
                return ("lit", token.value[1:-1].replace('""', '"'))
            if token.subtype == Token.LOGICAL:
                return ("lit", token.value.upper() == "TRUE")
            if token.subtype == Token.ERROR:
                return ("lit", XlError(token.value.upper()))
            if token.subtype == Token.RANGE:
                return _parse_ref(token.value)
            raise Unsupported(token.value)
        if token.type == Token.PAREN and token.subtype == Token.OPEN:
            node = self.comparison()
            closing = self.take()
            if closing.type != Token.PAREN:
                raise Unsupported(")")
            return node
        if token.type == Token.FUNC and token.subtype == Token.OPEN:
            name = token.value[:-1].upper().removeprefix("_XLFN.").removeprefix("_XLWS.")
            args = []
            if (following := self.peek()) is not None and following.type == Token.FUNC and following.subtype == Token.CLOSE:
                self.take()
                return ("call", name, args)
            while True:
                following = self.peek()
                if following is not None and following.type == Token.SEP and following.subtype == Token.ARG:
                    self.take()
                    args.append(("lit", BLANK))
                    continue
                args.append(self.comparison())
                separator = self.take()
                if separator.type == Token.FUNC and separator.subtype == Token.CLOSE:
                    return ("call", name, args)
                if not (separator.type == Token.SEP and separator.subtype == Token.ARG):
                    raise Unsupported("인수")
        raise Unsupported(token.value)


_CACHE: dict[str, Any] = {}


def compile_formula(formula: str):
    text = formula.strip()
    if text.startswith("="):
        text = text[1:]
    if text not in _CACHE:
        if len(_CACHE) > 2000:
            _CACHE.clear()
        try:
            _CACHE[text] = _Parser(Tokenizer("=" + text).items).parse()
        except Unsupported:
            _CACHE[text] = None
        except Exception:  # noqa: BLE001 — 토큰을 나누지 못한 수식
            _CACHE[text] = None
    return _CACHE[text]


# ---------------------------------------------------------------- 값 다루기

def _resolve(node, ctx: Context) -> Ref:
    _, sheet, first, second = node
    shift_r, shift_c = ctx.at[0] - ctx.origin[0], ctx.at[1] - ctx.origin[1]
    last_row, last_col = ctx.extent(sheet or ctx.sheet)

    def point(part, end):
        col, row, abs_col, abs_row = part
        c = col_index(col.upper()) + (0 if abs_col else shift_c) if col else (max(1, last_col) if end else 1)
        r = int(row) + (0 if abs_row else shift_r) if row else (max(1, last_row) if end else 1)
        return r, c

    (r1, c1), (r2, c2) = point(first, False), point(second, True)
    if min(r1, r2, c1, c2) < 1:
        raise _Fail(REF)
    return Ref(sheet, min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))


class _Fail(Exception):
    def __init__(self, error: XlError):
        self.error = error


def _cell(ctx: Context, ref: Ref, row: int, col: int):
    return ctx.read(ref.sheet or ctx.sheet, row, col)


def _cells(ctx: Context, ref: Ref):
    last_row, last_col = ctx.extent(ref.sheet or ctx.sheet)
    for row in range(ref.top, min(ref.bottom, max(last_row, ref.top)) + 1):
        for col in range(ref.left, min(ref.right, max(last_col, ref.left)) + 1):
            yield _cell(ctx, ref, row, col)


def _scalar(value, ctx: Context):
    """참조를 한 값으로: 한 칸이면 그 값, 한 행·한 열 범위면 지금 칸과 같은 열·행(암시적 교차)."""
    if isinstance(value, Ref):
        if value.single:
            return _cell(ctx, value, value.top, value.left)
        if value.top == value.bottom and value.left <= ctx.at[1] <= value.right:
            return _cell(ctx, value, value.top, ctx.at[1])
        if value.left == value.right and value.top <= ctx.at[0] <= value.bottom:
            return _cell(ctx, value, ctx.at[0], value.left)
        raise _Fail(VALUE)
    return value


def _number(value) -> float:
    if isinstance(value, XlError):
        raise _Fail(value)
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if value is BLANK:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            raise _Fail(VALUE) from None
    raise _Fail(VALUE)


def _text(value) -> str:
    if isinstance(value, XlError):
        raise _Fail(value)
    if value is BLANK:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))
        from app.xlsx_numfmt import general
        return general(value)
    return str(value)


def _bool(value) -> bool:
    if isinstance(value, XlError):
        raise _Fail(value)
    if isinstance(value, bool):
        return value
    if value is BLANK:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str) and value.upper() in ("TRUE", "FALSE"):
        return value.upper() == "TRUE"
    raise _Fail(VALUE)


def _rank(value) -> int:
    return 0 if isinstance(value, (int, float)) and not isinstance(value, bool) else 1 if isinstance(value, str) else 2


def compare(a, b) -> int:
    """Excel 비교: -1, 0, 1."""
    if isinstance(a, XlError):
        raise _Fail(a)
    if isinstance(b, XlError):
        raise _Fail(b)
    if a is BLANK and b is BLANK:
        return 0
    if a is BLANK:
        a = 0.0 if _rank(b) == 0 else "" if _rank(b) == 1 else False
    if b is BLANK:
        b = 0.0 if _rank(a) == 0 else "" if _rank(a) == 1 else False
    ra, rb = _rank(a), _rank(b)
    if ra != rb:
        return -1 if ra < rb else 1
    if ra == 1:
        a, b = a.lower(), b.lower()
    return (a > b) - (a < b)


# ---------------------------------------------------------------- 계산

def evaluate(node, ctx: Context):
    """계산 결과(값 또는 XlError). 모르는 함수면 Unsupported."""
    try:
        return _scalar(_eval(node, ctx), ctx)
    except _Fail as failure:
        return failure.error


def _eval(node, ctx: Context):
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "ref":
        return _resolve(node, ctx)
    if kind == "neg":
        return -_number(_scalar(_eval(node[1], ctx), ctx))
    if kind == "pct":
        return _number(_scalar(_eval(node[1], ctx), ctx)) / 100
    if kind == "op":
        _, operator, left, right = node
        a, b = _scalar(_eval(left, ctx), ctx), _scalar(_eval(right, ctx), ctx)
        if operator == "&":
            return _text(a) + _text(b)
        if operator in ("=", "<>", "<", ">", "<=", ">="):
            order = compare(a, b)
            return {"=": order == 0, "<>": order != 0, "<": order < 0, ">": order > 0, "<=": order <= 0, ">=": order >= 0}[operator]
        x, y = _number(a), _number(b)
        if operator == "+":
            return x + y
        if operator == "-":
            return x - y
        if operator == "*":
            return x * y
        if operator == "/":
            if y == 0:
                raise _Fail(DIV0)
            return x / y
        if operator == "^":
            try:
                return float(x ** y)
            except (OverflowError, ZeroDivisionError, ValueError):
                raise _Fail(NUM) from None
    if kind == "call":
        _, name, args = node
        function = _FUNCTIONS.get(name)
        if function is None:
            raise Unsupported(name)
        return function(ctx, args)
    raise Unsupported(kind)


def _values(ctx: Context, args):
    """인수들의 값을 펼친다(참조는 칸마다). 참조 안의 글·논리·빈 칸은 숫자 함수가 건너뛴다."""
    for arg in args:
        value = _eval(arg, ctx)
        if isinstance(value, Ref):
            for item in _cells(ctx, value):
                yield item, True
        else:
            yield value, False


def _numbers(ctx: Context, args) -> list[float]:
    out = []
    for value, from_ref in _values(ctx, args):
        if isinstance(value, XlError):
            raise _Fail(value)
        if from_ref:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                out.append(float(value))
        elif value is not BLANK:
            out.append(_number(value))
    return out


def _arg(ctx: Context, args, index: int, default=BLANK):
    return _scalar(_eval(args[index], ctx), ctx) if index < len(args) else default


def _ref_arg(ctx: Context, args, index: int) -> Ref:
    value = _eval(args[index], ctx)
    if not isinstance(value, Ref):
        raise _Fail(VALUE)
    return value


_WILD = re.compile(r"~([*?~])|([*?])|([^*?~]+|~)")


def _pattern(text: str) -> re.Pattern:
    parts = []
    for escaped, wild, plain in _WILD.findall(text):
        parts.append(re.escape(escaped) if escaped else (".*" if wild == "*" else "." if wild else re.escape(plain)))
    return re.compile("^" + "".join(parts) + "$", re.I | re.S)


def _criterion(criterion) -> Callable[[Any], bool]:
    """COUNTIF 조건: 숫자, '>3', '<>x', 'a*'(와일드카드)."""
    if isinstance(criterion, (int, float)) and not isinstance(criterion, bool):
        return lambda value: isinstance(value, (int, float)) and not isinstance(value, bool) and float(value) == float(criterion)
    if isinstance(criterion, bool):
        return lambda value: value is criterion
    text = _text(criterion)
    match = re.match(r"^(<=|>=|<>|<|>|=)?(.*)$", text, re.S)
    operator, operand = (match.group(1) or "="), match.group(2)
    try:
        number = float(operand)
    except ValueError:
        number = None
    if number is not None:
        def numeric(value):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                return operator == "<>"
            order = (float(value) > number) - (float(value) < number)
            return {"=": order == 0, "<>": order != 0, "<": order < 0, ">": order > 0, "<=": order <= 0, ">=": order >= 0}[operator]
        return numeric
    if operator in ("=", "<>"):
        if operand == "":
            return (lambda value: value is BLANK or value == "") if operator == "=" else (lambda value: not (value is BLANK or value == ""))
        pattern = _pattern(operand)
        matches = lambda value: isinstance(value, str) and bool(pattern.match(value))  # noqa: E731
        return matches if operator == "=" else (lambda value: not matches(value))
    def textual(value):
        if not isinstance(value, str):
            return False
        order = (value.lower() > operand.lower()) - (value.lower() < operand.lower())
        return {"<": order < 0, ">": order > 0, "<=": order <= 0, ">=": order >= 0}[operator]
    return textual


def _ifs_cells(ctx: Context, args, start: int):
    pairs = [(_ref_arg(ctx, args, index), _criterion(_arg(ctx, args, index + 1))) for index in range(start, len(args) - 1, 2)]
    if not pairs:
        raise _Fail(VALUE)
    base = pairs[0][0]
    for row_offset in range(base.bottom - base.top + 1):
        for col_offset in range(base.right - base.left + 1):
            if all(test(_cell(ctx, ref, ref.top + row_offset, ref.left + col_offset)) for ref, test in pairs):
                yield row_offset, col_offset


def _countifs(ctx, args):
    return float(sum(1 for _ in _ifs_cells(ctx, args, 0)))


def _countif(ctx, args):
    test = _criterion(_arg(ctx, args, 1))
    return float(sum(1 for value in _cells(ctx, _ref_arg(ctx, args, 0)) if test(value)))


def _sumif(ctx, args):
    ref, test = _ref_arg(ctx, args, 0), _criterion(_arg(ctx, args, 1))
    target = _ref_arg(ctx, args, 2) if len(args) > 2 else ref
    total = 0.0
    for row in range(ref.top, ref.bottom + 1):
        for col in range(ref.left, ref.right + 1):
            if test(_cell(ctx, ref, row, col)):
                value = _cell(ctx, target, target.top + row - ref.top, target.left + col - ref.left)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    total += value
    return total


def _sumifs(ctx, args):
    target = _ref_arg(ctx, args, 0)
    total = 0.0
    for row_offset, col_offset in _ifs_cells(ctx, args, 1):
        value = _cell(ctx, target, target.top + row_offset, target.left + col_offset)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total += value
    return total


def _averageif(ctx, args):
    ref, test = _ref_arg(ctx, args, 0), _criterion(_arg(ctx, args, 1))
    target = _ref_arg(ctx, args, 2) if len(args) > 2 else ref
    found = []
    for row in range(ref.top, ref.bottom + 1):
        for col in range(ref.left, ref.right + 1):
            if test(_cell(ctx, ref, row, col)):
                value = _cell(ctx, target, target.top + row - ref.top, target.left + col - ref.left)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    found.append(value)
    if not found:
        raise _Fail(DIV0)
    return sum(found) / len(found)


def _round(mode: str):
    def run(ctx, args):
        value, places = _number(_arg(ctx, args, 0)), int(_number(_arg(ctx, args, 1, 0.0)))
        factor = 10.0 ** places
        scaled = abs(value) * factor
        shifted = math.floor(scaled + 0.5 + 1e-9) if mode == "half" else math.ceil(scaled - 1e-9) if mode == "up" else math.floor(scaled + 1e-9)
        return math.copysign(shifted / factor, value)
    return run


def _date(ctx, args):
    year, month, day = (int(_number(_arg(ctx, args, index))) for index in range(3))
    if 0 <= year < 1900:
        year += 1900
    month_index = year * 12 + (month - 1)
    base = date(month_index // 12, month_index % 12 + 1, 1)
    return serial_of(base) + day - 1


def _part(getter):
    return lambda ctx, args: float(getter(date_of(_number(_arg(ctx, args, 0)))))


def _weekday(ctx, args):
    number = _number(_arg(ctx, args, 0))
    kind = int(_number(_arg(ctx, args, 1, 1.0)))
    monday = date_of(number).weekday()  # 0 = 월
    sunday = (monday + 1) % 7            # 0 = 일
    if kind == 1:
        return float(sunday + 1)
    if kind == 2:
        return float(monday + 1)
    if kind == 3:
        return float(monday)
    raise _Fail(NUM)


def _months(ctx, args, end: bool):
    start = date_of(_number(_arg(ctx, args, 0)))
    months = int(_number(_arg(ctx, args, 1)))
    index = start.year * 12 + start.month - 1 + months
    year, month = index // 12, index % 12 + 1
    following = date(year + (month == 12), month % 12 + 1, 1)
    last = (following - timedelta(days=1)).day
    day = last if end else min(start.day, last)
    return serial_of(date(year, month, day))


def _find(case: bool):
    """FIND(대소문자 구분, 와일드카드 없음)·SEARCH(구분 없음, * ? 와일드카드)."""
    def run(ctx, args):
        needle, hay = _text(_arg(ctx, args, 0)), _text(_arg(ctx, args, 1))
        start = int(_number(_arg(ctx, args, 2, 1.0)))
        if start < 1 or start > len(hay) + 1:
            raise _Fail(VALUE)
        if case:
            position = hay.find(needle, start - 1)
        else:
            found = re.search(_pattern(needle).pattern[1:-1], hay[start - 1:], re.I | re.S)
            position = found.start() + start - 1 if found else -1
        if position < 0:
            raise _Fail(VALUE)
        return float(position + 1)
    return run


def _match(ctx, args):
    lookup = _arg(ctx, args, 0)
    ref = _ref_arg(ctx, args, 1)
    mode = int(_number(_arg(ctx, args, 2, 1.0)))
    cells = list(_cells(ctx, ref))
    if mode == 0:
        test = _criterion(lookup) if isinstance(lookup, str) else (lambda value: compare(value, lookup) == 0)
        for index, value in enumerate(cells):
            if value is not BLANK and test(value):
                return float(index + 1)
        raise _Fail(NA)
    best = None
    for index, value in enumerate(cells):
        if value is BLANK or _rank(value) != _rank(lookup):
            continue
        order = compare(value, lookup)
        if (mode > 0 and order <= 0) or (mode < 0 and order >= 0):
            best = index
    if best is None:
        raise _Fail(NA)
    return float(best + 1)


def _index(ctx, args):
    ref = _ref_arg(ctx, args, 0)
    row = int(_number(_arg(ctx, args, 1, 1.0)))
    col = int(_number(_arg(ctx, args, 2, 1.0))) if len(args) > 2 else 1
    if ref.top == ref.bottom and len(args) == 2:
        row, col = 1, row
    r, c = ref.top + max(row, 1) - 1, ref.left + max(col, 1) - 1
    if r > ref.bottom or c > ref.right:
        raise _Fail(REF)
    return _cell(ctx, ref, r, c)


def _lookup(vertical: bool):
    def run(ctx, args):
        lookup = _arg(ctx, args, 0)
        ref = _ref_arg(ctx, args, 1)
        offset = int(_number(_arg(ctx, args, 2))) - 1
        exact = not _bool(_arg(ctx, args, 3, True)) if len(args) > 3 else False
        keys = range(ref.top, ref.bottom + 1) if vertical else range(ref.left, ref.right + 1)
        found = None
        for key in keys:
            value = _cell(ctx, ref, key, ref.left) if vertical else _cell(ctx, ref, ref.top, key)
            if value is BLANK:
                continue
            if exact:
                if (_criterion(lookup)(value) if isinstance(lookup, str) else compare(value, lookup) == 0):
                    found = key
                    break
            elif _rank(value) == _rank(lookup) and compare(value, lookup) <= 0:
                found = key
        if found is None:
            raise _Fail(NA)
        return _cell(ctx, ref, found, ref.left + offset) if vertical else _cell(ctx, ref, ref.top + offset, found)
    return run


def _stdev(sample: bool):
    def run(ctx, args):
        numbers = _numbers(ctx, args)
        if len(numbers) < (2 if sample else 1):
            raise _Fail(DIV0)
        mean = sum(numbers) / len(numbers)
        return math.sqrt(sum((n - mean) ** 2 for n in numbers) / (len(numbers) - (1 if sample else 0)))
    return run


def _nth(largest: bool):
    def run(ctx, args):
        numbers = sorted(_numbers(ctx, args[:1]), reverse=largest)
        k = int(_number(_arg(ctx, args, 1)))
        if not 1 <= k <= len(numbers):
            raise _Fail(NUM)
        return numbers[k - 1]
    return run


def _rank_eq(ctx, args):
    value = _number(_arg(ctx, args, 0))
    numbers = _numbers(ctx, args[1:2])
    ascending = _bool(_arg(ctx, args, 2, False)) if len(args) > 2 else False
    if value not in numbers:
        raise _Fail(NA)
    return float(1 + sum(1 for n in numbers if (n < value if ascending else n > value)))


def _is_error(kind: str):
    def run(ctx, args):
        try:
            value = _arg(ctx, args, 0)
        except _Fail as failure:
            value = failure.error
        if not isinstance(value, XlError):
            return False
        return kind == "any" or (kind == "na") == (value == "#N/A")
    return run


def _iferror(only_na: bool):
    def run(ctx, args):
        try:
            value = _arg(ctx, args, 0)
        except _Fail as failure:
            value = failure.error
        if isinstance(value, XlError) and (not only_na or value == "#N/A"):
            return _arg(ctx, args, 1, "")
        return value
    return run


def _if(ctx, args):
    return _arg(ctx, args, 1, True) if _bool(_arg(ctx, args, 0)) else _arg(ctx, args, 2, False)


def _ifs(ctx, args):
    for index in range(0, len(args) - 1, 2):
        if _bool(_arg(ctx, args, index)):
            return _arg(ctx, args, index + 1)
    raise _Fail(NA)


def _switch(ctx, args):
    target = _arg(ctx, args, 0)
    for index in range(1, len(args) - 1, 2):
        if compare(target, _arg(ctx, args, index)) == 0:
            return _arg(ctx, args, index + 1)
    if len(args) % 2 == 0:
        return _arg(ctx, args, len(args) - 1)
    raise _Fail(NA)


def _logical(join):
    def run(ctx, args):
        flags = []
        for value, from_ref in _values(ctx, args):
            if isinstance(value, XlError):
                raise _Fail(value)
            if from_ref and (value is BLANK or isinstance(value, str)):
                continue
            flags.append(_bool(value))
        if not flags:
            raise _Fail(VALUE)
        return join(flags)
    return run


def _text_fn(ctx, args):
    from app.xlsx_numfmt import render
    value = _arg(ctx, args, 0)
    shown = render(value if value is not BLANK else 0, _text(_arg(ctx, args, 1)))
    return shown.text if shown else ""


def _datedif(ctx, args):
    start, end = date_of(_number(_arg(ctx, args, 0))), date_of(_number(_arg(ctx, args, 1)))
    unit = _text(_arg(ctx, args, 2)).upper()
    if end < start:
        raise _Fail(NUM)
    months = (end.year - start.year) * 12 + end.month - start.month - (end.day < start.day)
    return float({"D": (end - start).days, "M": months, "Y": months // 12, "YM": months % 12}.get(unit, (end - start).days))


def _value(ctx, args):
    value = _arg(ctx, args, 0)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = _text(value).strip().replace(",", "")
    try:
        return float(text[:-1]) / 100 if text.endswith("%") else float(text)
    except ValueError:
        raise _Fail(VALUE) from None


_FUNCTIONS: dict[str, Callable] = {
    "AND": _logical(all), "OR": _logical(any), "XOR": _logical(lambda flags: sum(flags) % 2 == 1),
    "NOT": lambda ctx, args: not _bool(_arg(ctx, args, 0)),
    "IF": _if, "IFS": _ifs, "SWITCH": _switch, "IFERROR": _iferror(False), "IFNA": _iferror(True),
    "CHOOSE": lambda ctx, args: _arg(ctx, args, int(_number(_arg(ctx, args, 0)))),
    "TRUE": lambda ctx, args: True, "FALSE": lambda ctx, args: False, "NA": lambda ctx, args: NA,
    "ISBLANK": lambda ctx, args: _arg(ctx, args, 0) is BLANK,
    "ISNUMBER": lambda ctx, args: isinstance(_safe(ctx, args), (int, float)) and not isinstance(_safe(ctx, args), bool),
    "ISTEXT": lambda ctx, args: isinstance(_safe(ctx, args), str) and not isinstance(_safe(ctx, args), XlError),
    "ISNONTEXT": lambda ctx, args: not (isinstance(_safe(ctx, args), str) and not isinstance(_safe(ctx, args), XlError)),
    "ISLOGICAL": lambda ctx, args: isinstance(_safe(ctx, args), bool),
    "ISERROR": _is_error("any"), "ISNA": _is_error("na"), "ISERR": _is_error("err"),
    "ISEVEN": lambda ctx, args: int(_number(_arg(ctx, args, 0))) % 2 == 0,
    "ISODD": lambda ctx, args: int(_number(_arg(ctx, args, 0))) % 2 == 1,
    "ISFORMULA": lambda ctx, args: False,
    "LEN": lambda ctx, args: float(len(_text(_arg(ctx, args, 0)))),
    "LEFT": lambda ctx, args: _text(_arg(ctx, args, 0))[:int(_number(_arg(ctx, args, 1, 1.0)))],
    "RIGHT": lambda ctx, args: (lambda text, n: text[-n:] if n else "")(_text(_arg(ctx, args, 0)), int(_number(_arg(ctx, args, 1, 1.0)))),
    "MID": lambda ctx, args: _text(_arg(ctx, args, 0))[int(_number(_arg(ctx, args, 1))) - 1:][:int(_number(_arg(ctx, args, 2)))],
    "UPPER": lambda ctx, args: _text(_arg(ctx, args, 0)).upper(), "LOWER": lambda ctx, args: _text(_arg(ctx, args, 0)).lower(),
    "PROPER": lambda ctx, args: _text(_arg(ctx, args, 0)).title(),
    "TRIM": lambda ctx, args: re.sub(r" +", " ", _text(_arg(ctx, args, 0))).strip(),
    "EXACT": lambda ctx, args: _text(_arg(ctx, args, 0)) == _text(_arg(ctx, args, 1)),
    "FIND": _find(True), "SEARCH": _find(False),
    "SUBSTITUTE": lambda ctx, args: _text(_arg(ctx, args, 0)).replace(_text(_arg(ctx, args, 1)), _text(_arg(ctx, args, 2))),
    "REPT": lambda ctx, args: _text(_arg(ctx, args, 0)) * max(0, int(_number(_arg(ctx, args, 1)))),
    "CONCATENATE": lambda ctx, args: "".join(_text(_arg(ctx, args, index)) for index in range(len(args))),
    "CONCAT": lambda ctx, args: "".join(_text(value) for value, _ in _values(ctx, args)),
    "TEXT": _text_fn, "VALUE": _value,
    "N": lambda ctx, args: (lambda value: float(value) if isinstance(value, (int, float)) else 0.0)(_arg(ctx, args, 0)),
    "T": lambda ctx, args: (lambda value: value if isinstance(value, str) else "")(_arg(ctx, args, 0)),
    "ROW": lambda ctx, args: float(_ref_arg(ctx, args, 0).top if args else ctx.at[0]),
    "COLUMN": lambda ctx, args: float(_ref_arg(ctx, args, 0).left if args else ctx.at[1]),
    "ROWS": lambda ctx, args: (lambda ref: float(ref.bottom - ref.top + 1))(_ref_arg(ctx, args, 0)),
    "COLUMNS": lambda ctx, args: (lambda ref: float(ref.right - ref.left + 1))(_ref_arg(ctx, args, 0)),
    "ABS": lambda ctx, args: abs(_number(_arg(ctx, args, 0))),
    "INT": lambda ctx, args: float(math.floor(_number(_arg(ctx, args, 0)))),
    "MOD": lambda ctx, args: (lambda a, b: a - b * math.floor(a / b) if b else (_ for _ in ()).throw(_Fail(DIV0)))(_number(_arg(ctx, args, 0)), _number(_arg(ctx, args, 1))),
    "ROUND": _round("half"), "ROUNDUP": _round("up"), "ROUNDDOWN": _round("down"), "TRUNC": _round("down"),
    "FLOOR": lambda ctx, args: (lambda a, b: math.floor(a / b) * b if b else 0.0)(_number(_arg(ctx, args, 0)), _number(_arg(ctx, args, 1, 1.0))),
    "CEILING": lambda ctx, args: (lambda a, b: math.ceil(a / b) * b if b else 0.0)(_number(_arg(ctx, args, 0)), _number(_arg(ctx, args, 1, 1.0))),
    "SQRT": lambda ctx, args: (lambda a: math.sqrt(a) if a >= 0 else (_ for _ in ()).throw(_Fail(NUM)))(_number(_arg(ctx, args, 0))),
    "POWER": lambda ctx, args: float(_number(_arg(ctx, args, 0)) ** _number(_arg(ctx, args, 1))),
    "SIGN": lambda ctx, args: float((lambda a: (a > 0) - (a < 0))(_number(_arg(ctx, args, 0)))),
    "PI": lambda ctx, args: math.pi, "EXP": lambda ctx, args: math.exp(_number(_arg(ctx, args, 0))),
    "LN": lambda ctx, args: math.log(_number(_arg(ctx, args, 0))), "LOG10": lambda ctx, args: math.log10(_number(_arg(ctx, args, 0))),
    "SUM": lambda ctx, args: float(sum(_numbers(ctx, args))),
    "PRODUCT": lambda ctx, args: float(math.prod(_numbers(ctx, args))),
    "AVERAGE": lambda ctx, args: (lambda n: sum(n) / len(n) if n else (_ for _ in ()).throw(_Fail(DIV0)))(_numbers(ctx, args)),
    "MIN": lambda ctx, args: min(_numbers(ctx, args), default=0.0), "MAX": lambda ctx, args: max(_numbers(ctx, args), default=0.0),
    "MEDIAN": lambda ctx, args: (lambda n: (n[len(n) // 2] if len(n) % 2 else (n[len(n) // 2 - 1] + n[len(n) // 2]) / 2) if n else (_ for _ in ()).throw(_Fail(NUM)))(sorted(_numbers(ctx, args))),
    "COUNT": lambda ctx, args: float(sum(1 for value, _ in _values(ctx, args) if isinstance(value, (int, float)) and not isinstance(value, bool))),
    "COUNTA": lambda ctx, args: float(sum(1 for value, _ in _values(ctx, args) if value is not BLANK)),
    "COUNTBLANK": lambda ctx, args: float(sum(1 for value in _cells(ctx, _ref_arg(ctx, args, 0)) if value is BLANK or value == "")),
    "COUNTIF": _countif, "COUNTIFS": _countifs, "SUMIF": _sumif, "SUMIFS": _sumifs, "AVERAGEIF": _averageif,
    "LARGE": _nth(True), "SMALL": _nth(False), "RANK": _rank_eq, "RANK.EQ": _rank_eq,
    "STDEV": _stdev(True), "STDEV.S": _stdev(True), "STDEVP": _stdev(False), "STDEV.P": _stdev(False),
    "TODAY": lambda ctx, args: ctx.today, "NOW": lambda ctx, args: ctx.today + (datetime.now().hour * 3600 + datetime.now().minute * 60) / 86400,
    "DATE": _date, "YEAR": _part(lambda day: day.year), "MONTH": _part(lambda day: day.month), "DAY": _part(lambda day: day.day),
    "HOUR": lambda ctx, args: float(int(_number(_arg(ctx, args, 0)) % 1 * 24 + 1e-9)),
    "MINUTE": lambda ctx, args: float(int(_number(_arg(ctx, args, 0)) % 1 * 1440 + 1e-9) % 60),
    "WEEKDAY": _weekday, "EDATE": lambda ctx, args: _months(ctx, args, False), "EOMONTH": lambda ctx, args: _months(ctx, args, True),
    "DAYS": lambda ctx, args: float(math.floor(_number(_arg(ctx, args, 0))) - math.floor(_number(_arg(ctx, args, 1)))),
    "DATEDIF": _datedif,
    "MATCH": _match, "INDEX": _index, "VLOOKUP": _lookup(True), "HLOOKUP": _lookup(False),
}


def _safe(ctx, args):
    try:
        return _arg(ctx, args, 0)
    except _Fail as failure:
        return failure.error
