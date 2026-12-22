"""의심점의 심각도: 바뀌면 뜻이 달라지는 글자(숫자·뜻 있는 기호), 판정어, 부정하는 말·반대말, 뜻이 뒤집히는 자리(숫자 뒤 단위, 숫자 앞 부호·부등호)."""
from __future__ import annotations

import re

from app.textnorm import is_special

MEANINGFUL = set("%‰°<>=≤≥±~")  # 숫자와 함께 뜻이 바뀌는 ASCII·기호


def sensitive(text: str) -> bool:
    return any(ch.isdigit() or ch in MEANINGFUL or is_special(ch) for ch in text)


# 판정·비교를 뜻하는 낱말: 한 글자만 바뀌어도(적합 → 부적합) 결론이 뒤집힌다. 한 글자 낱말(예·유·무)은 낱말 전체가 같을 때만.
VERDICT_WORDS = frozenset(w.casefold() for w in (
    "적합", "부적합", "합격", "불합격", "승인", "불승인", "미승인", "반려", "통과", "불통과", "양호", "불량", "정상", "비정상", "이상",
    "일치", "불일치", "충족", "미충족", "만족", "불만족", "완료", "미완료", "유효", "무효", "보류", "폐기", "해당", "비해당", "있음", "없음",
    "예", "아니오", "아니요", "가능", "불가", "이하", "미만", "초과", "이내", "금지", "허용", "상한", "하한", "최대", "최소", "증가", "감소", "필수",
    "pass", "passed", "fail", "failed", "ok", "ng", "yes", "no", "approved", "rejected", "accept", "accepted", "reject", "conforms",
    "complies", "conform", "release", "released", "hold", "valid", "invalid", "true", "false", "positive", "negative", "detected", "nd"))
_VERDICT_STEMS = tuple(w for w in VERDICT_WORDS if len(w) >= 2 and "가" <= w[0] <= "힣")
_LATIN_HEAD = re.compile(r"[A-Za-z]+")
_WORD = re.compile(r"[가-힣]+|[A-Za-z]+")


def verdict(word: str) -> bool:
    w = word.casefold()
    if w in VERDICT_WORDS or (len(w) >= 2 and "가" <= w[0] <= "힣" and w.startswith(_VERDICT_STEMS)):
        return True
    head = _LATIN_HEAD.match(w)  # 'PASS로'처럼 로마자 낱말에 조사가 붙은 낱말
    return bool(head) and head.end() < len(w) and head.group(0) in VERDICT_WORDS


_NEGATION = re.compile(r"않|없|아니|못하|못한|못했|금지|불가|\b(?:not|no|never|without|cannot)\b|n't\b", re.IGNORECASE)


# 서로 바뀌면 지시가 거꾸로 되는 낱말 쌍. 뒤에 붙은 조사는 같아야 한다('전에' → '후에').
_OPPOSITES = tuple(pair.split("/") for pair in (
    "이전/이후 사전/사후 전/후 냉장/냉동 개방/폐쇄 열림/닫힘 시작/종료 투입/배출 입고/출고 포함/제외 가열/냉각 상승/하강 상승/하락 양성/음성 상부/하부 좌측/우측 "
    "before/after open/closed open/close on/off min/max minimum/maximum increase/decrease above/below upper/lower shall/may must/may").split())


def _opposite(original: str, produced: str) -> bool:
    a, b = original.casefold(), produced.casefold()
    return any(a.startswith(x) and b.startswith(y) and a[len(x):] == b[len(y):] for pair in _OPPOSITES for x, y in (pair, pair[::-1]))


def flips(original: str, produced: str) -> bool:
    """뜻이 거꾸로 됐는지: 부정하는 말이 한쪽에만 있거나('사용하지 않는다' → '사용한다') 반대말로 바뀜('전에' → '후에')."""
    return bool(_NEGATION.search(original)) != bool(_NEGATION.search(produced)) or _opposite(original, produced)


def weighty_change(original: str, produced: str = "") -> bool:
    """칸 값(보이는 글)이 바뀌거나 빠졌을 때 결론이 달라질 수 있는지: 숫자·뜻 있는 기호, 판정어, 부정하는 말·반대말."""
    return (sensitive(original + produced) or flips(original, produced)
            or any(verdict(word) for word in _WORD.findall(f"{original} {produced}")))


def numeric(norm: str) -> bool:
    return bool(norm) and norm[0].isdigit()


def critical(tokens: list, i1: int, i2: int) -> bool:
    """tokens[i1:i2]가 바뀌면 뜻이 뒤집히는 자리인지: 판정어, 숫자 바로 뒤의 단위, 숫자 앞 부호·부등호."""
    for i in range(i1, min(i2, len(tokens))):
        norm = tokens[i].norm
        if verdict(norm) or sensitive(norm):
            return True
        if i > 0 and (numeric(tokens[i - 1].norm) or tokens[i - 1].norm in ("°", "%")) and norm[:1].isalpha():
            return True  # 숫자 뒤 단위(°C → °F, bar → mbar)
        if norm in ("-", "+", "~", "/") and i + 1 < len(tokens) and numeric(tokens[i + 1].norm):
            return True
    return False
