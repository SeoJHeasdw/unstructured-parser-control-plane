"""용어 사전 점검: 용어마다 단어 조합을 단어 사전과, 용어명·영문명·약어를 승인된 용어 사전과 맞춰 보고, 빈 칸(단어 조합·단어 수·구성 단어 ID·구성 단어 정의)을 채운다.

붙여 넣은 칸의 값은 바꾸지 않는다. 단어 사전과 다른 값은 점검 내용으로만 알린다.
"""
from __future__ import annotations

from collections import defaultdict
import re

from app.standards.dictionary import TERM_FIELDS, make_source, name_key, read_path, source_path
from app.standards.naming import DEFAULT_MAX_LENGTH, Lexicon, Piece, combine, join_abbr, segment, split_name
from app.standards.table import Field, Pasted

CHECK_FIELDS = TERM_FIELDS + (
    Field("length", "단어 수(LEN)", ("LEN", "단어수", "단어개수")),
    Field("word_ids", "구성 단어 ID", ("구성단어ID", "단어ID조합")),
    Field("word_definitions", "구성 단어 정의", ("구성단어정의", "단어정의조합")),
)
FILLS = ("words", "length", "word_ids", "word_definitions")
"""비어 있으면 채우는 칸. 그 열이 없으면 결과 시트 끝에 더한다."""
JOIN = "+"
COMBO = re.compile(r"\s*[+＋]\s*")
NUMBER = re.compile(r"0|[1-9][0-9]{0,14}")

NEEDS_PERSON = ("missing_name", "unknown_word", "combo_mismatch", "ambiguous", "no_abbr")
WARNINGS = ("abbr_differs", "length_differs", "english_differs", "missing_abbr", "forbidden", "duplicate_name", "duplicate_source", "duplicate_abbr", "duplicate_english", "registered_source", "registered_english", "registered_name", "registered_abbr", "too_long")
CODES = {
    "missing_name": "용어가 빈 줄",
    "unknown_word": "단어 사전에 없는 단어",
    "combo_mismatch": "단어 조합이 용어와 다름",
    "ambiguous": "나누는 방법이 여럿",
    "no_abbr": "약어가 빈 단어",
    "abbr_differs": "약어가 단어 약어의 조합과 다름",
    "length_differs": "LEN이 단어 수와 다름",
    "english_differs": "영문명이 단어 영문명의 조합과 다름",
    "missing_abbr": "약어가 빈 용어",
    "forbidden": "금칙어를 씀",
    "duplicate_name": "같은 용어가 다시 나옴",
    "added_source": "같은 용어의 다른 원천",
    "duplicate_source": "다른 용어와 원천이 같음",
    "registered_source": "원천이 기존 용어에 연결됨",
    "duplicate_abbr": "다른 용어와 약어가 같음",
    "duplicate_english": "다른 용어와 영문명이 같음",
    "registered_english": "영문명이 기존 용어와 겹침",
    "registered_name": "이미 등록된 용어",
    "registered_abbr": "약어가 기존 용어와 겹침",
    "too_long": "약어 길이 한도 넘음",
    "synonym": "이음동의어를 씀",
    "split": "단어 조합 한 칸을 여러 단어로 나눔",
}
STATUS = {"ok": "확정", "person": "확인 필요", "warn": "주의", "empty": ""}


def _key(option: tuple[Piece, ...]) -> tuple:
    return tuple((piece.text, piece.kind, piece.word.name if piece.word else "") for piece in option)


def _options(name: str, parts: list[str], lexicon: Lexicon) -> list[tuple[Piece, ...]]:
    """단어 조합이 있으면 칸마다, 없으면 용어를 띄어쓰기마다 단어 사전으로 나눈다."""
    chunks = [name_key(part) for part in parts] if parts else split_name(name)
    options = combine([segment(chunk, lexicon.names, lexicon.longest_name) for chunk in chunks if chunk])
    distinct: dict[tuple, tuple[Piece, ...]] = {}
    for option in options:
        distinct.setdefault(_key(option), option)
    return list(distinct.values())


def _units(pieces: tuple[Piece, ...]) -> list[tuple[str, str]]:
    """약어 한 마디마다 (표준단어, 약어). 숫자는 앞 마디에 붙는다."""
    units: list[tuple[str, str]] = []
    for piece in pieces:
        if piece.kind == "digits" and units:
            label, abbr = units[-1]
            units[-1] = (label + piece.text, abbr + piece.text)
        else:
            units.append((piece.word.name if piece.word else piece.text, piece.abbr))
    return units


def _english(pieces: tuple[Piece, ...]) -> str:
    parts = []
    for piece in pieces:
        if piece.kind == "digits":
            parts.append(piece.text)
        elif piece.word is None or not piece.word.english:
            return ""
        else:
            parts.append(piece.word.english)
    return " ".join(parts)


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def check_one(pasted: Pasted, line: int, cells: list[str], lexicon: Lexicon, max_length: int = DEFAULT_MAX_LENGTH) -> dict:
    cell = lambda key: pasted.cell(cells, key)
    name, combo = cell("name"), cell("words")
    row: dict = {"line": line, "id": cell("id"), "name": name, "standard_name": "", "words_given": combo, "pieces": [], "words": "", "length_given": cell("length"), "length": 0,
                 "abbr_given": cell("abbr").upper(), "abbr": "", "abbr_diff": [], "english_given": cell("english"), "english": "",
                 "word_ids": "", "word_definitions": "", "fill": {}, "codes": [], "notes": []}
    sources = [read_path(v) for v in re.split(r"[,;\n、]+", cell("sources")) if v.strip()]
    if cell("table") and cell("column"):
        sources.append(make_source(cell("system"), cell("table"), cell("column")))
    row["sources"] = sorted({name_key(source_path(source)) for source in sources})
    if not any(value.strip() for value in cells):
        row["codes"] = ["empty"]
        return row
    if not name:
        row["codes"], row["notes"] = ["missing_name"], ["용어 칸이 비어 있습니다."]
        return row
    parts = [part for part in COMBO.split(combo) if part] if combo else []
    options = _options(name, parts, lexicon)
    pieces = options[0] if options else ()
    words = [piece for piece in pieces if piece.word is not None]
    units = _units(pieces)
    codes, notes = row["codes"], row["notes"]
    unknown = [piece.text for piece in pieces if piece.kind == "unknown"]
    if unknown:
        codes.append("unknown_word")
        notes.append("단어 사전에 없음: " + ", ".join(dict.fromkeys(unknown)))
    if len(options) > 1:
        codes.append("ambiguous")
        notes.append("나누는 방법: " + " / ".join(JOIN.join(label for label, _ in _units(option)) for option in options))
    if parts and name_key("".join(parts)) != name_key(name):
        codes.append("combo_mismatch")
        notes.append(f"단어 조합 {combo} ≠ 용어 {name}")
    if parts and len([piece for piece in pieces if piece.kind != "digits"]) > len(parts) and not unknown:
        codes.append("split")
    empty_words = [piece.word.name for piece in words if not piece.word.abbr]
    if empty_words:
        codes.append("no_abbr")
        notes.append("약어가 빈 단어: " + ", ".join(dict.fromkeys(empty_words)))
    for kind in ("forbidden", "synonym"):
        replaced = [f"{piece.text} → {piece.word.name}" for piece in pieces if piece.kind == kind]
        if replaced:
            codes.append(kind)
            notes.append(("금칙어 " if kind == "forbidden" else "이음동의어 ") + ", ".join(dict.fromkeys(replaced)))

    row["pieces"] = [piece.to_dict() for piece in pieces]
    row["words"] = JOIN.join(label for label, _ in units)
    row["length"] = len([piece for piece in pieces if piece.kind != "digits"])
    row["abbr"] = join_abbr(pieces)
    row["english"] = _english(pieces)
    if words and all(piece.word.id for piece in words):
        row["word_ids"] = JOIN.join(piece.word.id for piece in words)
    defined = {piece.word.name: piece.word.description for piece in words if piece.word.description}
    row["word_definitions"] = "\n".join(f"{word}: {text}" for word, text in defined.items())

    # 단어를 확정하지 못하면(사전에 없음·여럿·조합이 용어와 다름) 그 단어로 만든 값과 비교하지 않는다.
    clean = not (unknown or len(options) > 1 or "combo_mismatch" in codes)
    if not clean:
        row.update(abbr="", english="", word_ids="", word_definitions="")
    given = row["abbr_given"]
    if pasted.columns.get("abbr") is not None and not given:
        codes.append("missing_abbr")
        if row["abbr"]:
            notes.append(f"사전으로 만든 약어: {row['abbr']}")
    if clean and given and row["abbr"] and given != row["abbr"]:
        codes.append("abbr_differs")
        theirs = given.split("_")
        if len(theirs) == len(units):
            row["abbr_diff"] = [{"word": label, "given": mine, "expected": abbr} for (label, abbr), mine in zip(units, theirs) if mine != abbr]
        detail = ", ".join(f"{item['word']} {item['given']} → {item['expected']}" for item in row["abbr_diff"])
        notes.append(f"약어 {given} ≠ 사전 {row['abbr']}" + (f" ({detail})" if detail else ""))
    if clean and row["length_given"] and row["length"] and row["length_given"] != str(row["length"]):
        codes.append("length_differs")
        notes.append(f"LEN {row['length_given']} ≠ 단어 {row['length']}개")
    if clean and row["english_given"] and row["english"] and _plain(row["english_given"]) != _plain(row["english"]):
        codes.append("english_differs")
        notes.append(f"영문명 ≠ 사전 {row['english']}")
    final = given or row["abbr"]
    if final and len(final) > max_length:
        codes.append("too_long")
        notes.append(f"약어 {len(final)}자 > {max_length}자")

    row["standard_name"] = name_key(row["words"].replace(JOIN, "")) if clean else name_key(name)
    if clean:
        values = {"words": row["words"], "length": row["length"] or "", "word_ids": row["word_ids"], "word_definitions": row["word_definitions"]}
        for key in FILLS:
            if values[key] != "" and not cell(key):
                row["fill"][key] = values[key]
    return row


def mark_duplicates(rows: list[dict]) -> None:
    """같은 용어가 다시 나온 줄과, 용어가 다른데 약어가 같은 줄. 이음동의어·금칙어를 표준단어로 바꾼 이름으로 비교한다."""
    names, values = defaultdict(list), defaultdict(list)
    for index, row in enumerate(rows):
        if row["standard_name"]:
            names[row["standard_name"]].append(index)
        for field in ("abbr", "english"):
            if value := name_key(row[field + "_given"]):
                values[field, value].append(index)
        for path in row["sources"]:
            values["source", path].append(index)
    for indexes in names.values():
        seen = set(rows[indexes[0]]["sources"])
        for index in indexes[1:]:
            fresh = seen and not seen.issuperset(rows[index]["sources"])
            rows[index]["codes"].append("added_source" if fresh else "duplicate_name")
            rows[index]["notes"].append(f"{rows[indexes[0]]['line']}줄과 같은 용어" + (" · 신청하면 원천을 한 용어로 합침" if fresh else ""))
            seen.update(rows[index]["sources"])
    for (field, value), indexes in values.items():
        if len({rows[index]["standard_name"] for index in indexes}) < 2:
            continue
        for index in indexes:
            others = [rows[other]["line"] for other in indexes if rows[other]["standard_name"] != rows[index]["standard_name"]]
            rows[index]["codes"].append("duplicate_" + field)
            label = {"abbr": "약어", "english": "영문명", "source": "원천"}[field]
            rows[index]["notes"].append(f"{label} {value}가 {', '.join(map(str, others[:10]))}{' …' if len(others) > 10 else ''}줄과 같음")


def mark_registered(rows: list[dict], lexicon: Lexicon) -> None:
    """승인된 용어 사전에 이미 있는 용어와, 다른 용어가 쓰는 약어. 용어 ID와 이름이 둘 다 같으면 사전 시트를 다시 점검하는 자기 줄이다."""
    for row in rows:
        if not row.get("standard_name"):
            continue
        keys = (name_key(row["name"]), row["standard_name"])
        found = next((t for key in keys for t in lexicon.term_groups.get(key, ())
                      if not row["id"] or t.id != row["id"]), None)
        if found and not (row["id"] and found.id == row["id"] and name_key(found.name) in keys):
            row["codes"].append("registered_name")
            row["notes"].append(f"승인된 용어 사전에 있음: {found.name}" + (f" (약어 {found.abbr})" if found.abbr else ""))
        for path in row["sources"]:
            if other := next((t for t in lexicon.by_source.get(path, ()) if name_key(t.name) not in keys), None):
                row["codes"].append("registered_source")
                row["notes"].append(f"원천 {path}은 승인된 용어 {other.name}에 연결됨")
        english = name_key(row["english_given"])
        if english:
            matches = lexicon.exact_english(english)
            other = next((t for t in matches if name_key(t.name) not in keys), None)
            if other:
                row["codes"].append("registered_english")
                row["notes"].append(f"영문명 {row['english_given']}은 승인된 용어 {other.name}에서 사용 중")
        abbr = name_key(row["abbr_given"] or row["abbr"])
        others = [term.name for term in lexicon.terms_by_abbr.get(abbr, ()) if name_key(term.name) not in keys]
        if others:
            row["codes"].append("registered_abbr")
            row["notes"].append(f"약어 {abbr}는 승인된 용어 {', '.join(others[:5])}{' …' if len(others) > 5 else ''}가 씀")


def status(row: dict) -> str:
    if "empty" in row["codes"]:
        return "empty"
    if any(code in NEEDS_PERSON for code in row["codes"]):
        return "person"
    if any(code in WARNINGS for code in row["codes"]):
        return "warn"
    return "ok"


def check(pasted: Pasted, lexicon: Lexicon, max_length: int = DEFAULT_MAX_LENGTH) -> list[dict]:
    rows = [check_one(pasted, line, cells, lexicon, max_length) for line, cells in pasted.rows]
    mark_duplicates(rows)
    mark_registered(rows, lexicon)
    for row in rows:
        row["status"] = status(row)
    return rows


def counts(rows: list[dict]) -> dict:
    out = {"total": 0, "ok": 0, "person": 0, "warn": 0, "filled": 0}
    for row in rows:
        if row["status"] == "empty":
            continue
        out["total"] += 1
        out[row["status"]] += 1
        out["filled"] += bool(row["fill"])
        for code in row["codes"]:
            out[code] = out.get(code, 0) + 1
    return out


def _cell_value(text: str):
    """Excel에서 숫자였던 칸(앞자리 0 없는 정수)은 숫자로 돌려준다. 다른 칸은 붙여 넣은 그대로."""
    return int(text.strip()) if NUMBER.fullmatch(text.strip()) else text


def sheet(pasted: Pasted, rows: list[dict]) -> tuple[list[str], list[list]]:
    """붙여 넣은 시트 그대로에 빈 칸만 채우고, 끝에 점검 열을 더한다. 빈 줄도 남겨 원래 줄과 맞춘다."""
    headers = list(pasted.headers)
    labels = {item.key: item.label for item in CHECK_FIELDS}
    targets: dict[str, int] = {}
    for key in FILLS:
        index = pasted.columns.get(key)
        if index is None:
            if not any(key in row["fill"] for row in rows):
                continue
            index = len(headers)
            headers.append(labels[key])
        targets[key] = index
    headers += ["점검 상태", "점검 내용", "사전으로 만든 약어", "사전으로 만든 영문명"]
    out = []
    for (_, cells), row in zip(pasted.rows, rows):
        values: list = [_cell_value(value) for value in cells] + [""] * (len(headers) - len(cells))
        for key, index in targets.items():
            if key in row["fill"] and str(values[index]).strip() == "":
                values[index] = row["fill"][key]
        values[-4:] = [STATUS[row["status"]], "\n".join(row["notes"]), row["abbr"], row["english"]]
        out.append(values)
    return headers, out
