"""PDF 본문 줄을 문단으로 잇는다. 글자 층에는 화면의 줄만 있어, 그대로 두면 '정지 상⏎태'처럼 낱말이 끊긴 채 검색·임베딩에 들어간다.

줄을 바꾼 이유가 폭 때문일 때만 잇는다: 왼쪽 끝이 같고, 줄 간격이 같고, 앞줄이 단의 오른쪽 끝까지 찼고, 다음 줄이 새 항목이 아닐 때.
낱말 사이에서 바뀐 줄은 끝에 공백이 저장되는 일이 많다. 다만 공백이 오른쪽 끝을 넘으면 저장하지 않는 프로그램이 있어(LibreOffice), 줄이 꽉 찼으면 조사·어미와
같은 쪽의 다른 낱말로 띄어쓰기를 정한다.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
import re

from app.pdf_glyphs import CellLine, Glyph, Writer, cell_lines, join_lines
from app.textnorm import LIST_NUMERAL

LONG = 14.0         # 이보다 짧은 줄(글자 크기의 배수)은 폭 때문에 바뀐 줄로 보지 않는다(항목·이름표·주소)
SPACING = 4.5       # 같은 문단의 줄 간격으로 볼 수 있는 최대 폭(글자 크기의 배수. 줄 간격 200%인 한글 글꼴)
INDENT = 4.0        # 첫 줄 들여쓰기·내어쓰기로 보는 폭(글자 크기의 배수)
_ITEM = re.compile(r"\s*(?:[-–—•·●○◦▪■□◆◇▶▷►☑☐☒✓※*]|[①-⑳㉠-㉻⑴-⒇]|\[[^\]]{1,12}\]\s|(?:제\s?\d+\s?[장절조항])|"
                   r"[(（]?(?:" + LIST_NUMERAL + r")(?:\.(?:" + LIST_NUMERAL + r"))*[.)）]\s+\S|\d+(?:\.\d+)+\s)")
_VERB_CUT = re.compile(r"[한된하였었있없이겠][.]?$")          # '기록한⏎다. 다음': 다.는 항목 번호가 아니라 앞 문장의 끝이다
_HANGUL_END = re.compile(r"[가-힣]$")
# 낱말의 첫머리에 오지 않는 조사·어미만으로 된 어절: 앞줄의 낱말에서 끊겨 나온 것이다.
_TAIL = re.compile(r"(?:을|를|은|는|의|에|에서|에서는|에서도|서도|서는|에게|에는|에도|로|로서|로써|으로|으로는|와|과|와는|도|만|까지|부터|보다|처럼|마다|이다|이며|이고|이나|이면|인|인지|임|"
                   r"이|가|다|다는|며|고|면|서|지|지만|거나|도록|므로|여|여서|여야|야|였다|었다|았다|했다|됐다|된다|한다|된|한|할|될|함|됨|하고|하며|하여|하여야|하였다|하였으며|하는|하지|하기|"
                   r"되고|되며|되어|되었다|되는|되지|되면|하면|한지|하오며|하오니|는지|던|기|기로|게|요|습니다|합니다|됩니다|입니다|하십시오|십시오)[.,;:)」』”’]*$"
                   r"|(?:록$|으면|으며|으나|어졌|아졌|어야|아야|어서|아서|었|였|겠|습니|십시)")
_STUB = re.compile(r"[가-힣](?:을|를|은|는|이|가|의|에|로|와|과|도|만)?[.,;:)]*$")       # 한 글자와 조사: 앞 낱말의 끝 글자일 때가 많다(일련번⏎호를)
# 어절이 여기서 끝났다고 볼 끝 글자(두 글자 이상 어절).
_WHOLE_END = re.compile(r"(?:[수것때전후중뒤시을를은는이가의에로와과도만며고면한된할될여서지게히인적던른운든들등뀐꾼진난린친긴킨쓴본준둔낸]|및|또는|거나|부터|까지|마다|하여|경우|때문)$")
_NOUN_END = frozenset("수것때전후중뒤시등")      # 다른 낱말의 첫 글자일 때도 많은 끝 글자
_ALONE = frozenset("및등각그")                 # 혼자 어절이 되는 글자
_BOUND = frozenset("수것때전후중뒤시")           # 꾸미는 말(할·한) 뒤에서만 혼자 어절이 되는 글자
_CLOSED = re.compile(r"[.!?…:;。]['\"’”)\]]?$")


@dataclass
class Line:
    text: str
    shape: CellLine | None      # 한 덩어리로 놓인 가로 줄이 아니면 None(잇지 않는다)
    top: float = 0.0
    base: float = 0.0


def measured(text: str, glyphs: list[Glyph], writer: Writer) -> Line:
    solid = [glyph for glyph in glyphs if not glyph.text.isspace()]
    if len(solid) < 2 or not all(glyph.upright for glyph in solid):
        return Line(text, None)
    shapes = cell_lines(glyphs, writer)
    ordered = sorted(solid, key=lambda glyph: glyph.left)
    size = max(glyph.size for glyph in solid)
    if len(shapes) != 1 or any(b.left - a.right > 2.0 * size for a, b in zip(ordered, ordered[1:])):
        return Line(text, None)
    return Line(text, replace(shapes[0], text=" ".join(text.split())), min(glyph.top for glyph in solid), max(glyph.base for glyph in solid))


def _alike(a: CellLine, b: CellLine) -> bool:
    return abs(a.size - b.size) <= 0.08 * max(a.size, b.size)


def joined(lines: list[Line], writer: Writer) -> list[str]:
    """이어진 줄을 문단으로 이은 글. 빈 줄과 놓인 모양을 모르는 줄은 그대로 둔다."""
    shaped = [line for line in lines if line.shape is not None]
    stores = any(line.shape.spaced for line in shaped)
    pitches = sorted(b.base - a.base for a, b in zip(shaped, shaped[1:])        # 폭 때문에 바뀐 것으로 보이는 줄의 간격
                     if a.shape.right - a.shape.left >= LONG * a.shape.size and _alike(a.shape, b.shape) and 0.9 * a.shape.size <= b.base - a.base <= SPACING * a.shape.size)
    pitch = pitches[len(pitches) // 3] if pitches else 0.0

    def column(line: Line) -> tuple[float, float, int]:
        """이 줄이 든 단: (왼쪽 끝, 오른쪽 끝, 오른쪽 끝까지 찬 줄 수)."""
        shape = line.shape
        mates = [other.shape for other in shaped if _alike(shape, other.shape) and abs(other.shape.left - shape.left) <= INDENT * shape.size]
        right = max(mate.right for mate in mates)
        return min(mate.left for mate in mates), right, sum(1 for mate in mates if mate.right >= right - 1.3 * shape.size)

    def follows(group: list[Line], line: Line, left: float, right: float, support: int) -> bool:
        first, last = group[0], group[-1]
        a, b = last.shape, line.shape
        cut = last is first and not a.spaced and a.right >= right - 0.3 * a.size and b.left < first.shape.left - 0.5 * a.size and _hangul(a.text, b.text) and a.right - a.left >= 25 * a.size     # 다른 줄보다 벌려 쓴 두 줄 문단
        torn = not a.spaced and a.right >= right - 0.3 * a.size and _hangul(a.text, b.text) and bool(_TAIL.match(b.text.split()[0])) and abs(a.size - b.size) <= 0.2 * a.size     # 굵은 글씨가 섞여 크기가 다르게 잡힌 줄
        if not (_alike(a, b) or torn) or not 0.9 * a.size <= line.base - last.base <= min(SPACING * a.size, max((1.6 if cut else 1.2) * pitch, 1.05 * (last.base - group[-2].base) if len(group) > 1 else 0.0)):
            return False
        indent = b.left - first.shape.left if last is first else b.left - a.left
        item = bool(_ITEM.match(first.text))
        if not (-INDENT * a.size <= indent <= (INDENT * a.size if item else 0.6 * a.size) if last is first else abs(indent) <= 0.6 * a.size):
            return False
        if _ITEM.match(line.text) and not (line.text.lstrip().startswith("다.") and _VERB_CUT.search(a.text)) or a.right - a.left < LONG * a.size:
            return False
        if a.right + b.head + (writer.space * a.size if not (stores and not a.spaced) else 0.0) < right - 0.3 * a.size and a.right + 1.3 * a.size < right:
            return False                    # 다음 낱말이 들어갈 자리가 있는데 줄을 바꿨다
        if a.spaced:
            return True
        if _CLOSED.search(a.text):
            return False
        wide = (a.right - a.left) / a.size
        return stores and bool(_HANGUL_END.search(a.text)) or support >= 3 or wide >= 25 and support == 2 or wide >= 30 and _hangul(a.text, b.text)

    groups: list[list[Line]] = []
    spans: list[tuple[float, float]] = []
    for line in lines:
        if line.shape is not None and groups and groups[-1][-1].shape is not None \
                and follows(groups[-1], line, *(edges := column(groups[-1][-1]))):
            groups[-1].append(line)
            spans[-1] = (min(spans[-1][0], edges[0]), max(spans[-1][1], edges[1]))
            continue
        groups.append([line])
        spans.append(column(line)[:2] if line.shape is not None else (0.0, 0.0))

    many = [(group, span) for group, span in zip(groups, spans) if len(group) > 1]
    words = Counter(word.strip(_EDGE) for line in shaped for word in line.text.split()[1:-1])
    breaks = [(_last(a.text), b.text.split()[0]) for group, _ in many for a, b in zip(group, group[1:]) if not a.shape.spaced and _hangul(a.text, b.text)]
    ended = sum(1 for group, _ in many for a in group[:-1] if a.shape.spaced)
    kept = ended > 0 and ended >= 0.2 * (ended + len(breaks))           # 낱말 사이에서 바뀐 줄 끝의 공백을 저장하는 문서
    cut = sum(1 for left, right in breaks if _cut(left, right, words))
    whole_words = len(breaks) >= 4 and cut < 0.2 * len(breaks)          # 낱말 가운데에서는 줄을 바꾸지 않는 문서

    def glued(a: CellLine, b: CellLine) -> bool:
        """한글과 한글 사이에서 바뀐 줄을 붙여 쓸지."""
        left_word, right_word = _last(a.text), b.text.split()[0]
        if _cut(left_word, right_word, words):
            return True
        if kept:                            # 공백이 오른쪽 끝을 넘어 저장되지 않은 줄도 섞여 있다
            head = left_word[-1] + right_word[:1 if _STUB.match(right_word) else 2]
            noun = left_word[-1] in _NOUN_END and any(head in word for word in words)      # '관리시⏎스템', '평가등⏎급을'
            return len(left_word) < 3 or not _WHOLE_END.search(left_word) or noun
        return not whole_words and len(left_word) > 1 and bool(_STUB.match(right_word)) and not _WHOLE_END.search(left_word)

    out = []
    for group, (left, right) in zip(groups, spans):
        text = group[0].text
        for a, b in zip(group, group[1:]):
            if a.shape.spaced:
                text = text.rstrip() + " " + b.text.lstrip()
            elif _hangul(a.text, b.text):
                text = text.rstrip() + ("" if glued(a.shape, b.shape) else " ") + b.text.lstrip()
            else:                           # 들여 쓴 줄도 단의 왼쪽 끝부터 찬 것으로 본다
                pair = [replace(a.shape, left=left), replace(b.shape, left=left)]
                apart = len(join_lines(pair, (left - 0.5, a.top, right + 0.5, b.base), writer)) > len(a.shape.text) + len(b.shape.text)
                text = text.rstrip() + (" " if apart else "") + b.text.lstrip()
        out.append(text)
    return out


_EDGE = ".,;:!?()[]{}<>「」『』“”‘’\"'·"


def _hangul(before: str, after: str) -> bool:
    return bool(_HANGUL_END.search(before)) and "가" <= after.lstrip()[:1] <= "힣"


def _last(text: str) -> str:
    """마지막 어절. '할 수'·'한 후'처럼 앞말에 매인 글자는 앞말까지 한 어절로 본다."""
    words = text.split()
    if len(words) > 1 and words[-1] in _BOUND and "가" <= words[-2][-1] <= "힣" and (ord(words[-2][-1]) - 0xAC00) % 28 in (4, 8) and words[-2][-1] not in "을를은는":
        return words[-2] + words[-1]
    return words[-1]


def _cut(left: str, right: str, words: Counter) -> bool:
    """어절이 가운데에서 끊긴 것이 분명한지."""
    if right.startswith("한다") and re.search(r"(?:게|로|도록|고|지|도)$", left):
        return False                        # '있게 한다', '대상으로 한다'
    stem = left + right[:2]
    return bool(_TAIL.match(right)) or len(left) == 1 and left not in _ALONE or len(right) > 1 and any(word.startswith(stem) or len(stem) > 3 and stem in word for word in words)
