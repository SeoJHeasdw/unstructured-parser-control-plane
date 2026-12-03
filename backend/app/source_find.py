"""원본 글자(source_text.SourceText)에서 찾기: 원문 대조의 텍스트 찾기가 쓴다. 대조 규칙이 아니다."""
from __future__ import annotations

import re

from app.source_text import SourceLine, SourceText, _fold

FIND_COUNT_LIMIT = 10_000   # 찾은 줄을 세는 상한(넘으면 more)
_SPACES = re.compile(r"\s+")


def _searchable(line: SourceLine) -> str:
    """셀의 표기 후보(0.5 → 50%)도 원본에 있는 글자로 찾는다."""
    alts = [alt for cell in line.cells or () for alt in cell.get("alts", ())]
    return "\n".join([line.text, *alts]) if alts else line.text


def _key(text: str, ignore_spaces: bool) -> str:
    folded = _fold(text).casefold()
    return _SPACES.sub("", folded) if ignore_spaces else folded


def search(source: SourceText, needle: str, limit: int = 50, ignore_spaces: bool = False) -> dict:
    """찾은 줄(앞 limit개)과 찾은 줄 수. 줄마다 나온 횟수(count), 통합문서면 처음 나온 셀(cell)."""
    key = _key(needle, ignore_spaces)
    hits: list[dict] = []
    total = 0
    if not key.strip():
        return {"hits": hits, "total": 0, "more": False}
    for unit in source.units:
        for line in unit.lines:
            count = _key(_searchable(line), ignore_spaces).count(key)
            if not count:
                continue
            total += 1
            if len(hits) < limit:
                hit = {"unit": unit.key, "label": unit.label, "page": unit.page, "sheet": unit.sheet,
                       "ref": line.ref, "row": line.row, "text": line.text, "count": count}
                cell = unit.sheet and next((c["cell"] for c in line.cells or ()
                                            if any(key in _key(v, ignore_spaces) for v in (c["value"], *c.get("alts", ())))), None)
                if cell:
                    hit["cell"] = cell
                hits.append(hit)
            if total >= FIND_COUNT_LIMIT:
                return {"hits": hits, "total": total, "more": True}
    return {"hits": hits, "total": total, "more": total > len(hits)}
