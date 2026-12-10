"""결과 쪽 증거: 결과 줄 묶음의 대조 색인(줄마다 compact 글을 이은 글, 글자 → 결과 줄, 낱말 → 결과 줄)."""
from __future__ import annotations

from collections import Counter, defaultdict

from app.verify_rules.normalize import compact, tokens as split_tokens


class ResultIndex:
    def __init__(self, numbers_: list[int], plain: dict[int, str]):
        self.numbers = numbers_
        self.plain = plain
        chunks, owner = [], []
        self.start: dict[int, int] = {}
        offset = 0
        for n in numbers_:
            c = compact(plain[n])
            chunks.append(c)
            owner.extend([n] * len(c))
            self.start[n] = offset
            offset += len(c)
        self.text = "".join(chunks)
        self.owner = owner
        self.position = {n: i for i, n in enumerate(numbers_)}
        self._tokens: dict[str, set[int]] | None = None
        self._counts: Counter | None = None

    @property
    def tokens(self) -> dict[str, set[int]]:
        if self._tokens is None:
            index: dict[str, set[int]] = defaultdict(set)
            for n in self.numbers:
                for token in split_tokens(self.plain[n]):
                    index[token.norm].add(n)
            self._tokens = index
        return self._tokens

    @property
    def counts(self) -> Counter:
        if self._counts is None:
            self._counts = Counter(t.norm for n in self.numbers for t in split_tokens(self.plain[n]))
        return self._counts

    def line_at(self, offset: int) -> int | None:
        return self.owner[offset] if 0 <= offset < len(self.owner) else (self.owner[-1] if self.owner else None)
