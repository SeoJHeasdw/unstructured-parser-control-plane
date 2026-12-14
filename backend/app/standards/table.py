"""붙여 넣은 표 글(Excel에서 복사한 TSV, CSV, 한 줄에 하나)을 행으로 읽고, 머리글로 열의 뜻을 짐작한다."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
import io
import re
import unicodedata

MAX_CHARS = 20_000_000
MAX_ROWS = 100_000
# 시트 맨 위 제목 줄 아래에 머리글이 있을 때 찾아보는 줄 수
HEADER_SCAN = 10


class TableError(ValueError):
    """읽을 수 없는 붙여넣기(너무 큼·비어 있음·없는 열)."""


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    aliases: tuple[str, ...]
    required: bool = False


@dataclass(frozen=True)
class Pasted:
    headers: list[str]
    has_header: bool
    columns: dict[str, int | None]
    rows: list[tuple[int, list[str]]] = field(default_factory=list)
    """(붙여 넣은 글의 줄 번호, 칸들). 머리글 줄과 그 위 줄은 빠진다. 빈 줄도 남겨 결과를 원래 줄에 맞춘다."""
    header_line: int | None = None

    def cell(self, row: list[str], key: str) -> str:
        index = self.columns.get(key)
        return row[index].strip() if index is not None and index < len(row) else ""


def _delimiter(text: str) -> str:
    if "\t" in text:
        return "\t"
    lines = [line for line in text.split("\n")[:6] if line.strip()]
    counts = {line.count(",") for line in lines}
    return "," if lines and len(counts) == 1 and counts != {0} else "\t"


def read_rows(text: str) -> list[list[str]]:
    if len(text) > MAX_CHARS:
        raise TableError(f"붙여 넣은 글이 너무 깁니다({MAX_CHARS:,}자까지).")
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    # Excel은 칸 안에 줄바꿈·탭·큰따옴표가 있으면 칸을 큰따옴표로 감싸 복사한다.
    try:
        rows = [[unicodedata.normalize("NFC", cell) for cell in row] for row in csv.reader(io.StringIO(text), delimiter=_delimiter(text))]
    except csv.Error as exc:
        raise TableError(f"표로 읽지 못했습니다: {exc}") from exc
    while rows and not any(cell.strip() for cell in rows[-1]):
        rows.pop()
    if len(rows) > MAX_ROWS:
        raise TableError(f"행이 너무 많습니다({MAX_ROWS:,}행까지). 나눠서 넣어 주세요.")
    return rows


def header_key(text: str) -> str:
    return re.sub(r"[\s_\-()\[\]/·.:]", "", unicodedata.normalize("NFC", text)).lower()


def _matches(cell: str, alias: str, loose: bool) -> bool:
    key, want = header_key(cell), header_key(alias)
    return bool(key) and (key == want if not loose else len(want) >= 3 and want in key)


def guess_columns(header: list[str], fields: tuple[Field, ...]) -> dict[str, int | None]:
    """필드마다 머리글이 맞는 첫 열. 모든 필드에서 별칭과 같은 열을 먼저 잡고, 남은 필드만 별칭을 품은 열(한글 용어명(논리))을 본다."""
    taken: set[int] = set()
    out: dict[str, int | None] = {item.key: None for item in fields}
    for loose in (False, True):
        for item in fields:
            if out[item.key] is not None:
                continue
            hit = next((index for alias in item.aliases for index, cell in enumerate(header)
                        if index not in taken and _matches(cell, alias, loose)), None)
            if hit is not None:
                out[item.key] = hit
                taken.add(hit)
    return out


def read_pasted(text: str, fields: tuple[Field, ...], *, has_header: bool | None = None,
                columns: dict[str, int | None] | None = None) -> Pasted:
    """has_header·columns를 주지 않으면 첫 줄 머리글로 짐작한다. 머리글이 없으면 필수 필드를 첫 열로 둔다."""
    rows = read_rows(text)
    if not rows:
        raise TableError("붙여 넣은 내용이 없습니다.")
    width = max(len(row) for row in rows)
    padded = [row + [""] * (width - len(row)) for row in rows[:HEADER_SCAN]]
    scores = [guess_columns(row, fields) for row in padded]
    count = lambda guessed: sum(index is not None for index in guessed.values())
    # 첫 줄이 머리글이 아니면, 둘 이상의 열 이름이 맞는 줄(제목 줄 아래 머리글)을 찾는다. 한 열만 맞는 줄은 값일 수 있다.
    top = 0 if count(scores[0]) else next((index for index, guessed in enumerate(scores) if count(guessed) >= 2), 0)
    guessed = scores[top]
    header = has_header if has_header is not None else count(guessed) > 0
    first = padded[top] if header else padded[0]
    headers = [cell.strip() or f"{index + 1}열" for index, cell in enumerate(first)] if header else [f"{index + 1}열" for index in range(width)]
    if columns is None:
        chosen = guessed if header else {item.key: None for item in fields}
        for item in fields:
            if item.required and chosen[item.key] is None:
                chosen[item.key] = next((index for index in range(width) if index not in chosen.values()), None)
    else:
        chosen = {item.key: None for item in fields}
        for key, index in columns.items():
            if key not in chosen:
                raise TableError(f"알 수 없는 열 항목입니다: {key}")
            if index is not None and not (isinstance(index, int) and 0 <= index < width):
                raise TableError(f"{key} 열 번호가 붙여 넣은 표 밖입니다.")
            chosen[key] = index
    missing = [item.label for item in fields if item.required and chosen[item.key] is None]
    if missing:
        raise TableError(f"{', '.join(missing)} 열을 골라 주세요.")
    body = rows[top + 1:] if header else rows
    start = top + 2 if header else 1
    return Pasted(headers=headers, has_header=header, columns=chosen,
                  rows=[(start + offset, row) for offset, row in enumerate(body)], header_line=top + 1 if header else None)
