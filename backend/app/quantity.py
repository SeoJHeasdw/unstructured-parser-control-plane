"""글에서 수량(부호·지수·단위·분모)을 뜻이 달라지지 않게 읽는 규칙. 검색 순위, 같은 글 접기, 정답 문구 비교가 함께 쓴다.

대소문자를 버리면 메가(M)와 밀리(m)가 같아지고, 부호와 위첨자를 버리면 영하와 영상, 10³과 103이 같아진다.
"""
from __future__ import annotations

from collections import defaultdict
import functools
import re
import unicodedata

UNITS = ("% °C °F K Pa hPa kPa MPa mPa GPa bar mbar psi atm g mg kg ug ng pg L mL uL dL nL m mm cm km um nm M mM uM nM W mW kW MW V mV kV A mA uA "
         "Hz kHz MHz mHz GHz s sec ms us ns min h hr rpm ppm ppb J mJ kJ MJ N mN kN cal kcal mol mmol umol nmol IU CFU cP Da kDa mEq lux").split()
_SPOKEN = {"ml": "mL", "ul": "uL", "dl": "dL", "nl": "nL", "l": "L", "v": "V", "ma": "mA", "hz": "Hz", "khz": "kHz", "pa": "Pa", "hpa": "hPa", "kpa": "kPa",
           "°c": "°C", "°f": "°F", "iu": "IU", "cfu": "CFU", "kw": "kW", "kv": "kV", "w": "W", "k": "K"}
_EXACT = frozenset(UNITS) - _SPOKEN.keys()
_FOLDED = defaultdict(set)
for _unit in _EXACT:
    _FOLDED[_unit.casefold()].add(_unit)
AMBIGUOUS = {folded: sorted(units) for folded, units in _FOLDED.items() if len(units) > 1}   # mpa → MPa, mPa

_SUPER = str.maketrans({**{char: str(i) for i, char in enumerate("⁰¹²³⁴⁵⁶⁷⁸⁹")}, "⁻": "-", "⁺": "+"})
_RAISED = re.compile("(?<=[0-9A-Za-zμµΩ])[⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺]+")
_DASHES = re.compile("[\u2010\u2011\u2012\u2013\u2212\ufe63\uff0d]")
_NUMBER = r"\d+(?:[.,]\d+)*(?:\^-?\d+|e[+-]?\d+(?![\d.])|\s?[x×]\s?10\^[+-]?\d+)?"
_UNIT = r"(?:%|°[CFcf]|[A-Za-zμ]+)(?:\^-?\d)?(?![A-Za-z])"
_QUANTITY = re.compile(rf"(?P<number>(?<![\d.,A-Za-z_^]){_NUMBER})(?:\s?(?P<unit>{_UNIT})(?P<per>(?:/(?:\d+(?:\.\d+)?\s?)?{_UNIT}|\s/\s{_UNIT})*))?", re.I)
_JOINED = re.compile(r"[A-Za-z0-9][-_/]$"), re.compile(r"[-_/][A-Za-z0-9]")      # 문서번호·날짜의 조각
_WORD = re.compile(r"(?<![A-Za-z])[A-Za-z]{2,4}(?![A-Za-z])")
LARGE, SMALL = "\ue000", "\ue001"          # 정답 문구 비교에서 대소문자로 갈리는 단위 뒤에 붙이는 표시(메가·몰 / 밀리·미터)
_MARKED = re.compile(rf"(?<![A-Za-z])(?:{'|'.join(unit for units in AMBIGUOUS.values() for unit in units)})(?![A-Za-z])")


def plain(text: str) -> str:
    """위첨자는 ^로, 여러 가지 줄표는 '-'로 맞춘 NFKC. 대소문자는 그대로 둔다."""
    text = _RAISED.sub(lambda match: "^" + match.group().translate(_SUPER), text or "")
    return _DASHES.sub("-", unicodedata.normalize("NFKC", text))


def unit_name(written: str) -> str | None:
    """단위의 정식 표기. 대소문자만으로 뜻이 갈리는데 어느 쪽인지 모르면(mpa) None, 모르는 단위도 None."""
    written = written.replace("μ", "u")
    if written in _EXACT:
        return written
    folded = written.casefold()
    if folded in _SPOKEN:
        return _SPOKEN[folded]
    found = _FOLDED.get(folded, ())
    return next(iter(found)) if len(found) == 1 else None


def negative(text: str, at: int) -> bool:
    """at에서 시작하는 수 앞의 '-'가 부호인지. '2-8'·'A-12'·날짜처럼 앞말에 이어진 줄표는 부호가 아니다."""
    if at == 0 or text[at - 1] != "-":
        return False
    before = text[at - 2] if at > 1 else ""
    return not before or not (before.isalnum() or before in "-)]%°\"'")


def _code(text: str) -> str:
    """FTS5가 대소문자와 기호를 접어도 남는 이름. 대문자는 앞에 '_'를 붙인다."""
    text = text.replace("%", "pct").replace("°", "deg").replace("^", "e").replace("-", "n").replace("+", "")
    return re.sub(r"[A-Z]", lambda match: "_" + match.group().lower(), text)


def _amount(number: str) -> str:
    value = re.sub(r"\s", "", number).replace("×", "x").lower()
    value = re.sub(r"x10\^\+?", "e", value).replace("e+", "e").replace(",", "")
    return value.replace("-", "n").replace(".", "p").replace("^", "t")


def _unit(written: str) -> tuple[str, bool]:
    """단위의 이름과, 아는 단위인지. 거듭제곱(m^2)도 이름에 든다."""
    base, _, power = written.partition("^")
    name = unit_name(base)
    return _code(name or base.casefold()) + (_code("^" + power) if power else ""), name is not None


def _per(text: str) -> str:
    count, unit = re.fullmatch(r"([\d.]*)\s?(.+)", text.strip()).groups()
    return "_per_" + _amount(count) + _unit(unit)[0]


def quantities(text: str) -> list[tuple[str, str, str]]:
    """글에 나온 순서대로 (부호까지 든 수의 이름, 단위까지 든 이름, 후보를 찾을 때만 쓰는 느슨한 이름). 단위를 확정하지 못하면 둘째는 빈 글이다."""
    text = plain(text)
    out = []
    for match in _QUANTITY.finditer(text):
        start, unit = match.start("number"), match["unit"]
        name, known = _unit(unit) if unit else ("", False)
        likely = known or bool(unit) and unit.casefold() in AMBIGUOUS
        if not likely and (_JOINED[0].search(text[max(0, start - 2):start]) or _JOINED[1].match(text, match.end("number"))):
            continue
        amount = _amount(match["number"])
        signed = ("n" if negative(text, start) else "") + amount
        per = "".join(map(_per, (match["per"] or "").split("/")[1:]))
        out.append((f"s_{signed}", f"q_{signed}{name}{per}" if known else "",
                    "u_" + amount + _code(unit.replace("μ", "u").casefold()) if likely else ""))
    return out


def identity(text: str) -> str:
    """대소문자를 접으면 사라지는 뜻만 모은 글: 수량의 이름과, 수 없이 쓴 갈리는 단위(표 머리글의 MPa·mPa)."""
    words = [word for word in _WORD.findall(plain(text)) if word in _EXACT and word.casefold() in AMBIGUOUS]
    return " ".join([*(whole or number for number, whole, _ in quantities(text)), *words])


def marked(text: str) -> str:
    """대소문자로 갈리는 단위 뒤에 표시를 붙인 글. 그 뒤에 대소문자를 접어도 MPa와 mPa가 구별된다."""
    return _MARKED.sub(lambda match: match.group() + (SMALL if match.group() == AMBIGUOUS[match.group().casefold()][-1] else LARGE), plain(text))


@functools.lru_cache(maxsize=1024)
def _pattern(phrase: str) -> re.Pattern | None:
    folded = re.sub(r"[\s|*`]+", "", marked(phrase).casefold())
    if not folded:
        return None
    known = LARGE in folded or SMALL in folded
    gap = r"[\s|*`]*" if known else rf"[\s|*`{LARGE}{SMALL}]*"        # 대소문자를 가려 쓰지 않은 문구(5 mpa)는 어느 쪽이든 맞는다
    pieces = [rf"(?:{char}|(?![{LARGE}{SMALL}]))" if char in (LARGE, SMALL) else re.escape(char) for char in folded]
    before = r"(?<![\d.,])" if folded[0].isdigit() or folded[0] == "." else ""
    after = r"(?!\d|[.,]\d)" if folded[-1].isdigit() else ""
    return re.compile(before + gap.join(pieces) + after)


def folded(text: str) -> str:
    """정답 문구를 찾을 글: 표기와 대소문자를 맞추되 띄어쓰기·표 구분자와, 대소문자로 갈리는 단위의 구별은 남긴다."""
    return marked(text).casefold()


def contains(phrase: str, text: str) -> bool:
    """정답 문구가 글(folded)에 있는지. 숫자로 시작하는 문구는 앞에 음수 부호가 붙은 자리를 맞힌 것으로 보지 않는다."""
    pattern = _pattern(phrase or "")
    if pattern is None:
        return False
    signed = re.sub(r"[\s|*`]+", "", plain(phrase))[:1].isdigit()
    return any(not (signed and negative(text, match.start())) for match in pattern.finditer(text))
