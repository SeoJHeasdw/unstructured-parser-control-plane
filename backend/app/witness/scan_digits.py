"""스캔에서 모델이 읽은 수를 그림의 숫자 모양으로 확인한다. 기준 모양은 글꼴이 아니라 그 문서에서 모델이 읽은 숫자들로 만든다.

모델이 8이라고 읽은 자국들은 서로 닮아야 한다. 한 곳의 8이 다른 8들보다 3들을 더 닮았으면 그 자리만 잘못 읽은 것이다.
그림의 낱말과 결과의 낱말은 놓인 차례와 너비, 수의 자릿수로 짝짓는다. 짝짓지 못한 수는 '확인 못 함'이다.
"""
from __future__ import annotations

from array import array
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import re
import unicodedata

from app.witness import Tally
from app.witness.digits import _dot, _feature, _likeness
from app.witness.scan_volume import Band, amount, bands

ALIKE = 0.86                 # 다른 숫자의 기준 모양을 이만큼 닮고
APART = 0.07                 # 읽은 숫자의 기준 모양보다 이만큼 더 닮아야 잘못 읽은 것으로 본다
TRUST = 0.4                  # 쪽의 수 가운데 이만큼은 모양까지 맞아야 짝을 믿는다. 도표의 눈금처럼 흩어진 수는 짝이 엇갈린다
SAME = 0.93                  # 서로 다른 숫자의 기준 모양이 이보다 닮을 수는 없다
LEAST = 3                    # 기준 모양을 만드는 데 드는 자국 수
MOST = 60
HELD = 4000                  # 기준 모양이 모일 때까지 미뤄 두는 수
TALL = 12                    # 이보다 낮은 자국은 모양으로 가리지 못한다(화소)
WORDS = 2500                 # 이보다 낱말이 많은 쪽은 보지 않는다
_RUNS = re.compile(rb"\x01+")
_HEAD = re.compile(r"[(\[]?[-+\u2212\u2013]?\d[\d.,/:%()\[\]\u2013-]*")
_LOW, _FLAT = set(".,"), set("-\u2212\u2013")
_FITS = {"T": "T", "s": "s", "-": "-s", "o": "T?-"}        # 결과의 글자 모양 → 맞는 자국. o: 괄호·백분율처럼 높이가 글꼴마다 다른 것

Box = tuple[int, int, int, int]


@dataclass
class Chunk:
    """그림의 낱말 하나. kinds: 키가 큰 자국 T, 바닥의 점·쉼표 s, 가운데의 줄표 -, 그 밖 ?."""
    kinds: str
    boxes: list[Box]
    width: float                # 글자 높이를 1로 본 너비
    shapes: dict = field(default_factory=dict)          # 자리 → 숫자 자국의 모양
    usual: dict = field(default_factory=dict)           # 자리 → 기본 글꼴의 숫자마다 닮은 정도

    @property
    def box(self) -> Box:
        lefts, tops, rights, bottoms = zip(*self.boxes)
        return min(lefts), min(tops), max(rights), max(bottoms)


@dataclass
class Token:
    """결과의 낱말 하나. head: 수로 시작하는 낱말의 수 부분."""
    text: str
    line: int
    width: float
    head: str = ""
    kinds: str = ""


def _marks(image, band: Band) -> list[Box]:
    """글줄 하나를 세로 빈틈에서 나눈 자국들의 상자."""
    line = image.crop((band.left, band.top, band.right, band.bottom))
    low, high = line.getextrema()
    if high - low < 60:
        return []
    middle, held = (low + high) / 2, line.histogram()
    light = sum(held[int(middle):]) > sum(held[:int(middle)])       # 바탕이 글자보다 넓다
    ink = line.point([1 if (value < middle if light else value > middle) else 0 for value in range(256)])
    wide, tall = ink.size
    turned, blank = ink.transpose(5).tobytes(), bytes(tall)         # 5: 가로세로를 바꾼다. 한 열이 한 줄이 된다
    columns = bytes(0 if turned[x * tall:(x + 1) * tall] == blank else 1 for x in range(wide))
    out = []
    for match in _RUNS.finditer(columns):
        box = ink.crop((match.start(), 0, match.end(), tall)).getbbox()
        out.append((band.left + match.start(), band.top + box[1], band.left + match.end(), band.top + box[3]))
    return out


def chunks(image, glance) -> tuple[list[Chunk], list[Chunk]]:
    """쪽의 그림에서 위에서 아래로, 왼쪽부터 놓인 낱말. 낱말 사이로 볼 틈을 좁게 잡은 것과 넓게 잡은 것 두 벌이다(폭을 맞춘 글꼴은 숫자 사이가 본문의 낱말 사이만큼 벌어진다)."""
    zoom = image.width / glance.width
    rows: list[list[Band]] = []
    for band in sorted(bands(glance), key=lambda band: (band.top + band.bottom) / 2):
        last = rows[-1][0] if rows else None
        if last is not None and min(band.bottom, last.bottom) - max(band.top, last.top) > 0.5 * min(band.bottom - band.top, last.bottom - last.top):
            rows[-1].append(band)
        else:
            rows.append([band])
    out: tuple[list[Chunk], list[Chunk]] = [], []
    for band in (band for row in rows for band in sorted(row, key=lambda band: band.left)):
        marks = _marks(image, Band(max(0, int(band.left * zoom) - 3), max(0, int(band.top * zoom) - 3), min(image.width, int(band.right * zoom) + 3), min(image.height, int(band.bottom * zoom) + 3)))
        if not marks:
            continue
        tall = sorted(box[3] - box[1] for box in marks)[int(0.7 * len(marks))]
        if tall < TALL:
            continue
        floor = sorted(box[3] for box in marks)[len(marks) // 2]             # 글줄의 바닥. 아래로 내려온 획(j·쉼표)에 끌리지 않는다
        named: list[tuple[str, Box]] = []
        for box in marks:
            high, wide = box[3] - box[1], box[2] - box[0]
            kind = ("T" if high > 0.58 * tall and wide < 0.95 * high else "s" if high < 0.45 * tall and wide < 0.35 * tall and box[3] > floor - 0.2 * tall
                    else "-" if high < 0.3 * tall and wide > 0.2 * tall else "?")
            named.append((kind, box))
        for words, gap, after in ((out[0], 0.32, 0.45), (out[1], 0.55, 0.75)):
            start = 0
            for at in range(1, len(named) + 1):
                if at == len(named) or named[at][1][0] - named[at - 1][1][2] > (after if named[at - 1][0] == "s" else gap) * tall:
                    group = named[start:at]
                    words.append(Chunk("".join(kind for kind, _ in group), [box for _, box in group], (group[-1][1][2] - group[0][1][0]) / tall))
                    start = at
    return out


def tokens(view, lines: list[int]) -> list[Token]:
    """결과에 차례로 적힌 낱말."""
    out = []
    for n in lines:
        raw = view.raw[n - 1]
        for word in re.split(r"[\s|]+", unicodedata.normalize("NFKC", raw if raw.lstrip().startswith("|") else view.plain[n])):
            word = word.strip("*_~`#")
            if not word or not any(map(str.isalnum, word)):
                continue
            token = Token(word, n, amount(word))
            head = _HEAD.match(word)
            if head and len(re.findall(r"\d", head[0])) >= 2:
                token.head = head[0]
                token.kinds = "".join("T" if char.isdigit() else "s" if char in _LOW else "-" if char in _FLAT else "o" for char in head[0])
            out.append(token)
    return out


def _fits(chunk: Chunk, token: Token) -> bool:
    whole = len(token.head) == len(token.text)
    if len(chunk.kinds) < len(token.kinds) or whole and len(chunk.kinds) != len(token.kinds):
        return False
    return all(kind in _FITS[wanted] for wanted, kind in zip(token.kinds, chunk.kinds))


class ScanDigits:
    def __init__(self):
        self.samples: dict[str, list] = defaultdict(list)       # 숫자 → 모델이 그 숫자로 읽은 자국들
        self.held: list[tuple] = []                             # 판정을 미룬 수
        self.written: Counter = Counter()                       # (쪽, 수) → 결과에 적힌 횟수

    @staticmethod
    def _models(samples: dict[str, list]) -> dict[str, array]:
        """숫자마다 다른 자국들과 가장 많이 닮은 자국 하나."""
        out = {}
        for digit, held in samples.items():
            if len(held) >= LEAST:
                some = held[:24]
                out[digit] = max(some, key=lambda shape: sum(sorted((_dot(shape, other) for other in some), reverse=True)[:1 + len(some) // 2]))
        mixed = {digit for digit in out for other in out if digit != other and _dot(out[digit], out[other]) > SAME}
        return {digit: model for digit, model in out.items() if digit not in mixed}         # 두 숫자의 기준이 같으면 짝을 잘못 지은 자국이 섞인 것이다

    def _shapes(self, image, chunk: Chunk, head: str) -> list:
        """숫자 자리마다의 자국 모양."""
        for at, char in enumerate(head):
            if char.isdigit() and at not in chunk.shapes:
                left, top, right, bottom = chunk.boxes[at]
                shape = _feature(image.crop((left - 1, top - 1, right + 1, bottom + 1)))
                chunk.shapes[at] = None if shape is None else array("f", shape)
        return [chunk.shapes.get(at) if char.isdigit() else None for at, char in enumerate(head)]

    def _learn(self, image, pairs) -> dict[str, list]:
        out = defaultdict(list, {digit: list(held) for digit, held in self.samples.items()})
        for chunk, token in pairs:
            for char, shape in zip(token.head, self._shapes(image, chunk, token.head)):
                if shape is not None and len(out[char]) < MOST:
                    out[char].append(shape)
        return out

    def _scattered(self, image, found: list[Chunk], wanted: list[Token], pairs: list) -> list[tuple[Chunk, Token]]:
        """차례로 짝짓지 못한 수(도표의 눈금처럼 읽는 차례가 정해지지 않은 것)를 숫자 모양으로 짝짓는다. 똑같이 읽히는 것 다음에, 한 자리만 다른 것이 하나씩 남은 것."""
        models = self._models(self.samples)
        used, done = {id(chunk) for chunk, _ in pairs}, {id(token) for _, token in pairs}
        tokens_ = [token for token in wanted if token.head and id(token) not in done and all(char in models for char in token.head if char.isdigit())]
        spare = [chunk for chunk in found if id(chunk) not in used and "TT" in chunk.kinds.replace("s", "").replace("-", "")]
        if not tokens_ or len(tokens_) * len(spare) > 60_000:
            return []
        off: dict[int, list[tuple[int, Chunk]]] = defaultdict(list)
        for at, token in enumerate(tokens_):
            for chunk in spare:
                if _fits(chunk, token):
                    shapes = self._shapes(image, chunk, token.head)
                    likes = [(_dot(shape, models[char]), max(_dot(shape, model) for model in models.values())) for char, shape in zip(token.head, shapes) if shape is not None]
                    wrong = sum(like < best - 0.02 or like < 0.75 for like, best in likes)
                    if likes and wrong <= 1:
                        off[at].append((wrong, chunk))
        out, taken = [], set()
        for at, options in off.items():
            if (same := next((chunk for wrong, chunk in options if not wrong and id(chunk) not in taken), None)) is not None:
                out.append((same, tokens_[at]))
                taken.add(id(same))
        matched = {id(token) for _, token in out}
        for at, options in off.items():
            near = [chunk for wrong, chunk in options if wrong and id(chunk) not in taken]
            if id(tokens_[at]) not in matched and len(near) == 1 and sum(map(str.isdigit, tokens_[at].head)) >= 3:
                out.append((near[0], tokens_[at]))
                taken.add(id(near[0]))
        return out

    def collect(self, image, glance, unit, view, lines: list[int], tally: Tally) -> None:
        wanted = tokens(view, lines)
        count = sum(bool(token.head) for token in wanted)
        if not count:
            return
        self.written.update((id(unit), token.head) for token in wanted if token.head)
        both = chunks(image, glance)
        if max(len(both[0]), len(wanted)) > WORDS or len(self.held) > HELD:
            tally.skip("수가 너무 많은 쪽", count)
            return

        def usual(chunk: Chunk, token: Token) -> float:
            """기본 글꼴과 닮은 정도. 글꼴이 달라도 맞는 짝이 조금 더 닮는다."""
            gaps = []
            for at, (char, shape) in enumerate(zip(token.head, self._shapes(image, chunk, token.head))):
                if shape is not None:
                    like = chunk.usual.get(at) or chunk.usual.setdefault(at, _likeness(shape))
                    gaps.append(max(like.values()) - like[char])
            return max(0.3, 1.0 - 1.5 * sum(gaps) / len(gaps)) if gaps else 0.5

        found, pairs = max(((found, [pair for pair in _paired(found, wanted, usual) if pair[1].head]) for found in both), key=lambda item: sum(len(token.kinds) for _, token in item[1]))
        models = self._models(self._learn(image, pairs))

        def alike(chunk: Chunk, token: Token) -> float:
            likes = [_dot(shape, models[char]) >= max(0.75, max(_dot(shape, model) for model in models.values()) - APART) for char, shape in zip(token.head, self._shapes(image, chunk, token.head)) if shape is not None and char in models]
            off = len(likes) - sum(likes)
            return 0.3 if not likes else 1.0 if not off else 0.4 if off == 1 else -1.0        # 한 자리만 다른 것이 찾는 것이다. 차례가 맞으면 짝짓는다

        pairs = [(chunk, token) for chunk, token in _paired(found, wanted, alike) if token.head]
        self.samples = self._learn(image, pairs)
        pairs += self._scattered(image, found, wanted, pairs)
        tally.skip("그림에서 자리를 찾지 못한 수", count - len(pairs)) if count > len(pairs) else None
        for chunk, token in pairs:
            shapes = self._shapes(image, chunk, token.head)
            left, top, right, bottom = Chunk("", chunk.boxes[:len(token.head)], 0).box
            self.held.append((unit, view, token, shapes, [left / image.width, top / image.height, right / image.width, bottom / image.height]))

    def _read(self, head: str, shapes: list, models: dict[str, array]) -> tuple[str, int, bool, bool]:
        """(그림의 모양으로 읽은 수, 다른 자릿수, 모든 자리가 또렷한지, 맞는 자리가 있는지)."""
        seen, wrong, clear, known = "", 0, True, False
        for char, shape in zip(head, shapes):
            if not char.isdigit() or shape is None:
                clear, seen = clear and not char.isdigit(), seen + char
                continue
            plain = _likeness(shape) if len(models) < 10 else {}            # 이 문서에 드문 숫자는 기본 글꼴의 모양으로 대신한다
            like = {digit: _dot(shape, models[digit]) if digit in models else plain[digit] for digit in "0123456789"}
            best = max(like, key=like.__getitem__)
            if best != char and like[best] >= ALIKE and like[best] - like[char] >= APART:
                wrong, seen = wrong + 1, seen + best
                continue
            sure = like[char] >= max(0.75, like[best] - 0.02)
            known, clear, seen = known or sure, clear and sure, seen + char
        return seen, wrong, clear, known

    def findings(self, tally: Tally) -> list[dict]:
        from app.verify_rules import finding
        models, out = self._models(self.samples), []
        read = [self._read(token.head, shapes, models) for _, _, token, shapes, _ in self.held]
        drawn = Counter((id(entry[0]), seen) for entry, (seen, *_) in zip(self.held, read))
        right = Counter(id(entry[0]) for entry, (_, wrong, clear, _) in zip(self.held, read) if clear and not wrong)
        many = Counter()
        for (page, _), count in self.written.items():
            many[page] += count
        for (unit, view, token, _, box), (seen, wrong, clear, known) in zip(self.held, read):
            # 그림에서 읽힌 수가 결과에도 그만큼 있으면 잘못 읽은 것이 아니라 옆의 수와 짝이 엇갈린 것이다
            if wrong == 1 and known and (right[id(unit)] >= TRUST * many[id(unit)] or sum(map(str.isdigit, token.head)) >= 3) and drawn[id(unit), seen] > self.written[id(unit), seen]:
                tally.conflict += 1
                entry = finding(unit, "high", "digit_shape", f"모델은 '{token.head}'(으)로 읽었는데 그림의 숫자 모양은 '{seen}'에 가깝습니다. 이 문서에서 모델이 읽은 다른 숫자들의 모양과 견준 것입니다. 원본 그림에서 확인하세요.",
                                ref=f"{unit.label} 숫자 모양", line=token.line, source=seen, source_hit=seen, result=view.text_at(token.line), result_hit=token.head)
                entry["bbox"] = box
                out.append(entry)
            elif clear and not wrong:
                tally.agreed += 1
            else:
                tally.skip("모양을 가리지 못한 수")
        return out


def _paired(found: list[Chunk], wanted: list[Token], alike) -> list[tuple[Chunk, Token]]:
    """차례를 지키며 너비와 자릿수가 맞는 낱말끼리 가장 많이 짝짓는다. 쪽에서 놓인 곳이 크게 다른 짝은 보지 않는다.
    alike: 수의 숫자 모양이 기준 모양과 닮은 정도(-1~1)."""
    many, reach = len(found), max(60, len(found) // 4)
    scale = many / max(1, len(wanted))
    before = [0.0] * (many + 1)
    steps: list[tuple[int, bytearray]] = []
    for number, token in enumerate(wanted):
        low, high = max(0, int(number * scale) - reach), min(many, int(number * scale) + reach)
        now = before[:]
        step = bytearray(high - low)                    # 1: 짝지음, 2: 자국을 건너뜀, 0: 낱말을 건너뜀
        for at in range(low, high):
            chunk = found[at]
            best, how = before[at + 1], 0
            if now[at] > best:
                best, how = now[at], 2
            apart = abs(chunk.width - token.width)
            if token.head:
                worth = (1.0 + 0.4 * len(token.kinds)) * alike(chunk, token) if _fits(chunk, token) else 0.0
            else:
                worth = 1.0 - apart / (0.3 * token.width + 0.4) if apart < 0.3 * token.width + 0.4 else 0.0
            if worth > 0 and before[at] + worth > best:
                best, how = before[at] + worth, 1
            now[at + 1], step[at - low] = best, how
        for at in range(high + 1, many + 1):
            now[at] = max(now[at], now[at - 1])
        steps.append((low, step))
        before = now
    out, at = [], many
    for number in range(len(wanted) - 1, -1, -1):
        low, step = steps[number]
        at = min(at, low + len(step))
        while at > low and step[at - 1 - low] == 2:
            at -= 1
        if at > low and step[at - 1 - low] == 1:
            out.append((found[at - 1], wanted[number]))
            at -= 1
    return out[::-1]
