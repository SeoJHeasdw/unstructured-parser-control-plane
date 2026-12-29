"""이름 규칙. 정방향: 한글명을 표준단어로 나눠 단어 영문약어를 잇는다. 역방향: 컬럼명을 약어로 나눠 한글 후보와 표준 용어를 찾는다.

나누기는 사전에 없는 글자 수, 조각 수, 표준단어가 아닌 말(이음동의어·금칙어) 수 순으로 가장 작은 것을 고르고,
같은 값이 여럿이면 모두 돌려 사람이 고르게 한다.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import accumulate, islice, product
import re
import unicodedata

from app.standards.dictionary import Term, Word, name_key, short_path, source_path
from app.standards.table import Field

SEPARATOR = "_"
# Oracle 12.1까지의 식별자 한도(30바이트). 12.2부터 128, PostgreSQL은 63.
DEFAULT_MAX_LENGTH = 30
MAX_OPTIONS = 8
NONSTANDARD = ("unknown", "synonym", "forbidden")

NEEDS_PERSON = ("unknown_word", "ambiguous", "no_abbr")
WARNINGS = ("forbidden", "differs", "duplicate", "too_long")
CODES = {
    "unknown_word": "사전에 없는 단어",
    "ambiguous": "나누는 방법이 여럿",
    "no_abbr": "약어가 빈 단어",
    "forbidden": "금칙어를 표준단어로 바꿈",
    "differs": "기존 약어와 다름",
    "duplicate": "다른 한글명과 약어가 같음",
    "too_long": "길이 한도 넘음",
    "synonym": "이음동의어를 표준단어로 바꿈",
    "joined": "붙여 쓴 약어를 나눔",
    "term_differs": "표준 용어의 약어와 다름",
}


NAME_FIELDS = (
    Field("name", "한글명", ("표준용어명", "용어명", "한글명", "논리명", "속성명", "컬럼한글명", "한글컬럼명", "항목명", "단어명"), required=True),
    Field("given", "기존 영문약어", ("용어영문약어명", "영문약어명", "영문약어", "컬럼명", "물리명", "영문컬럼명", "약어")),
)
COLUMN_FIELDS = (
    Field("column", "컬럼명", ("컬럼명", "물리컬럼명", "물리명", "영문컬럼명", "columnname", "컬럼", "필드명", "영문약어명"), required=True),
)


@dataclass(frozen=True)
class Piece:
    text: str
    kind: str
    """word · synonym · forbidden · digits · unknown"""
    word: Word | None = None

    @property
    def abbr(self) -> str:
        return self.word.abbr if self.word else self.text if self.kind == "digits" else ""

    def to_dict(self) -> dict:
        return {"text": self.text, "kind": self.kind, "name": self.word.name if self.word else "", "abbr": self.abbr}


class Lexicon:
    def __init__(self, words: list[Word], terms: list[Term] = ()):
        names: dict[str, list[tuple[Word, str]]] = defaultdict(list)
        for word in words:
            names[name_key(word.name)].append((word, "word"))
        for word in words:
            for kind, aliases in (("synonym", word.synonyms), ("forbidden", word.forbidden)):
                for alias in aliases:
                    key = name_key(alias)
                    if key and not any(entry_kind == "word" for _, entry_kind in names[key]):
                        names[key].append((word, kind))
        self.names = dict(names)
        # 금칙어이면서 따로 표준 단어로도 등록된 말 → 그 말을 쓰지 않기로 한 단어(ID → 식별자)
        self.avoid: dict[str, list[Word]] = defaultdict(list)
        for word in words:
            for alias in word.forbidden:
                key = name_key(alias)
                if key != name_key(word.name) and any(kind == "word" for _, kind in self.names.get(key, ())):
                    self.avoid[key].append(word)
        self.longest_name = max(map(len, self.names), default=1)
        abbrs: dict[str, list[tuple[Word, str]]] = defaultdict(list)
        for word in words:
            if word.abbr:
                abbrs[word.abbr].append((word, "word"))
        self.abbrs = dict(abbrs)
        self.english = defaultdict(list)
        for word in words:
            if word.english:
                self.english[name_key(word.english)].append((word, "word"))
        self.terms_by_english = defaultdict(list)
        self.longest_abbr = max(map(len, self.abbrs), default=1)
        self.term_groups = defaultdict(list)
        self.by_source = defaultdict(list)
        self.terms_by_abbr: dict[str, list[Term]] = defaultdict(list)
        for term in terms:
            if term.english:
                self.terms_by_english[name_key(re.sub(r"[_-]", "", term.english))].append(term)
            self.term_groups[name_key(term.name)].append(term)
            for source in term.sources:
                self.by_source[name_key(short_path(source))].append((name_key(source.get("schema", "")), term))
            if term.abbr:
                self.terms_by_abbr[name_key(term.abbr)].append(term)
        self.terms_by_name = {k: group[0] for k, group in self.term_groups.items() if len(group) == 1}
        self._grams: dict[str, list[str]] | None = None

    def exact_english(self, english):
        key = name_key(english)
        return [term for term in self.terms_by_english.get(re.sub(r"[_-]", "", key), ()) if name_key(term.english) == key]

    def at_source(self, source: dict, *, crowded: bool = False) -> list[Term]:
        """원천에 연결된 승인 용어. 스키마가 어느 한쪽에만 적혀 있으면 그 자리에 스키마가 하나뿐일 때만(crowded가 아닐 때) 같은 원천으로 본다."""
        rows = self.by_source.get(name_key(short_path(source)), ())
        schema = name_key(source.get("schema", ""))
        exact = [term for found, term in rows if found == schema]
        if exact and (schema or not crowded):
            return exact
        if crowded or len({found for found, _ in rows if found}) > 1:
            return []
        return [term for found, term in rows if not found or not schema]

    def unplaced(self, source: dict) -> list[Term]:
        """같은 시스템·테이블·컬럼에 연결됐지만 스키마를 적지 않은 승인 용어."""
        return [term for found, term in self.by_source.get(name_key(short_path(source)), ()) if not found]

    def related_terms(self, texts: list[str], limit: int) -> list[Term]:
        """이름의 두 글자 조각이 겹치는 승인 용어. 이름 전체에서 겹친 비율이 큰 것부터."""
        if self._grams is None:
            index = defaultdict(list)
            for key in self.term_groups:
                for gram in _grams(key):
                    index[gram].append(key)
            self._grams = dict(index)
        hits: dict[str, int] = defaultdict(int)
        for gram in set().union(*(_grams(name_key(text)) for text in texts)) if texts else ():
            for key in self._grams.get(gram, ()):
                hits[key] += 1
        ranked = sorted(hits, key=lambda key: (-hits[key] ** 2 / len(_grams(key)), len(key), key))
        return [term for key in ranked[:limit] for term in self.term_groups[key]][:limit]


def _grams(key: str) -> set[str]:
    return {key[i:i + 2] for i in range(len(key) - 1)}


def similar_terms(lexicon: Lexicon, name: str, abbr: str, skip: int | None = None, limit: int = 4, *, english: str = "") -> list[dict]:
    """승인 용어 가운데 용어명·영문명·영문 약어가 같은 것. skip은 고치는 중인 그 용어의 줄."""
    seen, out = set(), []
    for relation, terms in (("같은 이름", lexicon.term_groups.get(name_key(name), [])),
                            ("같은 약어", lexicon.terms_by_abbr.get(name_key(abbr), [])),
                            ("같은 영문명", lexicon.exact_english(english))):
        for term in terms:
            if term.line == skip or term.line in seen:
                continue
            seen.add(term.line)
            out.append({"relation": relation, "name": term.name, "abbr": term.abbr, "domain": term.domain,
                        "id": term.id, "sources": len(term.sources), "line": term.line})
    return out[:limit]


def _merge_unknown(path: tuple[Piece, ...]) -> tuple[Piece, ...]:
    out: list[Piece] = []
    for piece in path:
        if piece.kind == "unknown" and out and out[-1].kind == "unknown":
            out[-1] = Piece(out[-1].text + piece.text, "unknown")
        else:
            out.append(piece)
    return tuple(out)


def _identity(path: tuple[Piece, ...]) -> tuple:
    return tuple((piece.text, piece.kind, piece.word.name if piece.word else "") for piece in path)


def segment(text: str, table: dict[str, list[tuple[Word, str]]], longest: int) -> list[tuple[Piece, ...]]:
    """가장 좋은 나누기들. 숫자는 이어진 만큼 한 조각이다."""
    n = len(text)
    best: list[tuple[tuple[int, int, int], list[tuple[Piece, ...]]] | None] = [None] * (n + 1)
    best[0] = ((0, 0, 0), [()])

    def relax(end: int, cost: tuple[int, int, int], paths: list[tuple[Piece, ...]]):
        current = best[end]
        if current is None or cost < current[0]:
            best[end] = (cost, paths[:MAX_OPTIONS])
        elif cost == current[0]:
            known = {_identity(_merge_unknown(path)) for path in current[1]}
            merged = current[1] + [path for path in paths if _identity(_merge_unknown(path)) not in known]
            best[end] = (cost, merged[:MAX_OPTIONS])

    for start in range(n):
        if best[start] is None:
            continue
        (unknown, pieces, odd), paths = best[start]
        if text[start].isascii() and text[start].isdigit():
            if start == 0 or not text[start - 1].isdigit():
                end = start
                while end < n and text[end].isascii() and text[end].isdigit():
                    end += 1
                relax(end, (unknown, pieces + 1, odd), [path + (Piece(text[start:end], "digits"),) for path in paths])
        for end in range(start + 1, min(n, start + longest) + 1):
            for word, kind in table.get(text[start:end], ()):
                relax(end, (unknown, pieces + 1, odd + (kind != "word")), [path + (Piece(text[start:end], kind, word),) for path in paths])
        relax(start + 1, (unknown + 1, pieces, odd), [path + (Piece(text[start], "unknown"),) for path in paths])
    seen, out = set(), []
    for path in best[n][1] if best[n] else [()]:
        merged = _merge_unknown(path)
        if _identity(merged) not in seen:
            seen.add(_identity(merged))
            out.append(merged)
    return out


def combine(chunks: list[list[tuple[Piece, ...]]]) -> list[tuple[Piece, ...]]:
    return [sum(choice, ()) for choice in islice(product(*chunks), MAX_OPTIONS)]


def join_abbr(pieces: tuple[Piece, ...]) -> str:
    """숫자 조각은 앞 약어에 붙인다(주소1 → ADDR1). 모르는 단어나 빈 약어가 있으면 빈 값."""
    if not pieces or any(piece.kind == "unknown" or not piece.abbr for piece in pieces):
        return ""
    out = ""
    for piece in pieces:
        out += piece.abbr if piece.kind == "digits" and out else (SEPARATOR if out else "") + piece.abbr
    return out


def standard_name(pieces: tuple[Piece, ...]) -> str:
    """이음동의어·금칙어를 표준단어로 바꾼 한글명."""
    return "".join(piece.word.name if piece.word else piece.text for piece in pieces)


def split_name(name: str) -> list[str]:
    return [chunk for chunk in re.split(r"[\s_]+", unicodedata.normalize("NFC", name).upper()) if chunk]


def term_ref(term):
    return {"name": term.name, "abbr": term.abbr, "domain": term.domain,
            "id": term.id, "sources": [source_path(s) for s in term.sources]}


def abbreviate_one(name: str, lexicon: Lexicon, *, given: str = "", max_length: int = DEFAULT_MAX_LENGTH) -> dict:
    """한 한글명의 영문 약어. given이 비면 용어 사전의 약어와 비교한다."""
    row: dict = {"name": name.strip(), "given": given.strip().upper(), "given_source": "input" if given.strip() else None,
                 "abbr": "", "standard_name": "", "length": 0, "pieces": [], "options": [], "codes": [], "term": None}
    if not row["name"]:
        row["codes"] = ["empty"]
        return row
    term = lexicon.terms_by_name.get(name_key(row["name"]))
    if term:
        row["term"] = term_ref(term)
        if not row["given"] and term.abbr:
            row["given"], row["given_source"] = term.abbr, "terms"
    chunks = split_name(row["name"])
    if not chunks:
        row["codes"] = ["empty"]
        return row
    options = combine([segment(chunk, lexicon.names, lexicon.longest_name) for chunk in chunks])
    distinct: dict[str, tuple[Piece, ...]] = {}
    for option in options:
        distinct.setdefault(join_abbr(option) or repr(_identity(option)), option)
    chosen = options[0]
    row["pieces"] = [piece.to_dict() for piece in chosen]
    row["abbr"] = join_abbr(chosen)
    row["standard_name"] = standard_name(chosen)
    row["length"] = len(row["abbr"])
    codes = []
    if any(piece.kind == "unknown" for piece in chosen):
        codes.append("unknown_word")
    if len(distinct) > 1:
        codes.append("ambiguous")
        row["options"] = [{"abbr": join_abbr(option), "pieces": [piece.to_dict() for piece in option]} for option in distinct.values()]
    if any(piece.word is not None and not piece.word.abbr for piece in chosen):
        codes.append("no_abbr")
    if any(piece.kind == "forbidden" for piece in chosen):
        codes.append("forbidden")
    if any(piece.kind == "synonym" for piece in chosen):
        codes.append("synonym")
    if row["abbr"] and row["length"] > max_length:
        codes.append("too_long")
    if row["abbr"] and row["given"] and row["given"] != row["abbr"]:
        codes.append("differs")
    row["codes"] = codes
    return row


def spaced_pieces(name: str, lexicon: Lexicon) -> dict:
    """단어 사전으로 나눈 결과. 사전 단어가 띄어 쓴 자리를 가로질러 남는 글자가 생기면 띄어 쓴 단위로 나눈다."""
    result = abbreviate_one(name.replace(" ", ""), lexicon)
    parts = name.split()
    gaps, start = set(accumulate(map(len, parts[:-1]))), 0
    known = all(piece["kind"] != "unknown" for piece in result["pieces"])
    for piece in result["pieces"]:
        end = start + len(piece["text"])
        if not known and piece["kind"] != "unknown" and any(start < gap < end for gap in gaps):
            return abbreviate_one(name, lexicon)
        start = end
    return result


def _term_units(name: str, result: dict, lexicon: Lexicon, column: str = "") -> list[dict]:
    parts = name.split()
    gaps = set(accumulate(map(len, parts[:-1])))
    out, start = [], 0
    for piece in result["pieces"]:
        end = start + len(piece["text"])
        cuts = [start, *sorted(gap for gap in gaps if piece["kind"] == "unknown" and start < gap < end), end]
        out.extend({"text": piece["text"][a - start:b - start], "kind": piece["kind"], "name": piece["name"]} for a, b in zip(cuts, cuts[1:]))
        start = end
    if "ambiguous" in result["codes"] or "unknown_word" not in result["codes"]:
        return out
    return _join_syllables(out, gaps, lexicon, column)


def _join_syllables(pieces: list[dict], gaps: set[int], lexicon: Lexicon, column: str) -> list[dict]:
    """미등록 한 음절의 양쪽 경계를 비교한다. 동점인 구간은 한 단어로 신청하기 전에 사람이 나눈다."""
    singles = {i for i, p in enumerate(pieces) if p["kind"] == "unknown" and re.fullmatch("[가-힣]", p["text"])
               and p["text"] not in lexicon.term_groups}
    if not singles:
        return pieces
    tokens = column_tokens(column)[1]
    ends = list(accumulate(len(p["text"]) for p in pieces))
    joins = {i for i in singles if i - 1 in singles}
    uncertain = set()

    def eligible(i):
        if not 0 <= i < len(pieces):
            return False
        p = pieces[i]
        return p["kind"] in ("word", "unknown") and re.fullmatch("[가-힣]{2,}", p["text"])

    def keep(i, position):
        if pieces[i]["kind"] != "word":
            return False, False
        word = lexicon.names[pieces[i]["text"]][0][0]
        matches = len(tokens) == len(pieces) - 1 and tokens[position] in (word.abbr, name_key(word.english))
        return matches, word.classifier == "Y"

    for i in singles:
        if i - 1 in singles or i + 1 in singles:
            continue
        text = pieces[i]["text"]
        left, right = eligible(i - 1), eligible(i + 1)
        if not (left or right):
            continue
        if not (left and right):
            joins.add(i if left else i + 1)
            continue
        before = (ends[i - 1] not in gaps, pieces[i - 1]["text"] + text in lexicon.term_groups, *keep(i + 1, i))
        after = (ends[i] not in gaps, text + pieces[i + 1]["text"] in lexicon.term_groups, *keep(i - 1, i - 1))
        if before == after:
            uncertain.add(i)
            joins.update((i, i + 1))
        else:
            joins.add(i if before > after else i + 1)

    out = []
    for i, piece in enumerate(pieces):
        if i in joins:
            previous = out.pop()
            piece = {"text": previous["text"] + piece["text"], "kind": "unknown", "name": ""}
            if i in uncertain or previous.get("uncertain"):
                piece["uncertain"] = True
        out.append(piece)
    return out


def term_pieces(name: str, lexicon: Lexicon) -> list[dict]:
    """표시·단어 신청·승인 전 검사에서 함께 쓰는 용어의 구성 단위."""
    return _term_units(name, spaced_pieces(name, lexicon), lexicon)


def spaced_name(name: str, lexicon: Lexicon, column: str = "") -> str:
    if not re.fullmatch(r"[가-힣A-Za-z0-9 ]+", name):
        return name
    result = spaced_pieces(name, lexicon)
    if "ambiguous" in result["codes"]:
        return name
    compact = name.replace(" ", "")
    positions = [i for i, char in enumerate(name) if char != " "]
    start, parts = 0, []
    for piece in _term_units(name, result, lexicon, column):
        end = start + len(piece["text"])
        value = piece["name"] if piece["kind"] == "word" else compact[start:end]
        if piece.get("uncertain"):
            value = name[positions[start]:positions[end - 1] + 1]
        if piece["kind"] == "digits" and parts:
            parts[-1] += value
        else:
            parts.append(value)
        start = end
    return " ".join(parts)


def nonstandard(name: str, lexicon: Lexicon) -> list[dict]:
    """표준 단어가 아닌 말. 승인된 용어 이름이면 이미 합의한 것이라 비운다."""
    if name_key(name) in lexicon.term_groups:
        return []
    return [piece for piece in term_pieces(name, lexicon) if piece["kind"] in NONSTANDARD]


def word_relations(lexicon: Lexicon, words: list[Word], limit: int = 12) -> list[dict]:
    """모델이 혼동하지 않게 줄 유의어·금칙어 관계. 관계가 있는 단어만 뜻과 함께 준다."""
    wanted = {}
    for word in words:
        related = [found[0][0] for name in word.similar if (found := lexicon.names.get(name_key(name)))]
        for item in (word, *related, *lexicon.avoid.get(name_key(word.name), ())):
            if item.similar or item.forbidden:
                wanted[item.name] = {"단어": item.name, "뜻": item.description[:120],
                                     **({"유의어": list(item.similar)} if item.similar else {}),
                                     **({"금칙어": list(item.forbidden)} if item.forbidden else {})}
    return list(wanted.values())[:limit]


def cautions(parts: list[str], lexicon: Lexicon) -> list[str]:
    """금칙어 관계인 표준 단어를 쓴 용어에 남길 확인. 뜻은 이름만으로 가릴 수 없어 사람이 본다."""
    return [f"금칙어 관계 확인 · ‘{word.name}’의 뜻이면 ‘{part}’ 대신 ‘{word.name}’"
            for part in dict.fromkeys(parts) for word in lexicon.avoid.get(name_key(part), ())]


def mark_duplicates(rows: list[dict]) -> None:
    """표준단어로 바꾼 한글명이 다른데 약어가 같으면 서로의 줄 번호(line)를 남긴다."""
    groups: dict[str, list[int]] = defaultdict(list)
    for index, row in enumerate(rows):
        if row["abbr"]:
            groups[row["abbr"]].append(index)
    key = lambda index: name_key(rows[index]["standard_name"])
    for indexes in groups.values():
        if len({key(index) for index in indexes}) < 2:
            continue
        for index in indexes:
            others = [rows[other]["line"] for other in indexes if key(other) != key(index)]
            rows[index]["codes"].append("duplicate")
            rows[index]["duplicate_of"] = others[:20]


def new_words(rows: list[dict]) -> list[dict]:
    """사전에 없는 조각을 신규 단어 후보로 모은다. 나온 줄이 많은 순, 같으면 먼저 나온 순."""
    found: dict[str, dict] = {}
    for row in rows:
        seen: set[str] = set()
        for piece in row["pieces"]:
            if piece["kind"] != "unknown" or piece["text"] in seen:
                continue
            seen.add(piece["text"])
            item = found.setdefault(piece["text"], {"text": piece["text"], "count": 0, "names": [], "lines": []})
            item["count"] += 1
            if len(item["names"]) < 5 and row["name"] not in item["names"]:
                item["names"].append(row["name"])
            if len(item["lines"]) < 50:
                item["lines"].append(row["line"])
    return sorted(found.values(), key=lambda item: (-item["count"], item["lines"][0]))


def column_tokens(column: str) -> tuple[str, list[str]]:
    raw = column.strip().strip('"`[]')
    if "." in raw:
        raw = raw.rsplit(".", 1)[1]
    if re.search(r"[a-z]", raw) and re.search(r"[A-Z]", raw):
        raw = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", SEPARATOR, raw)
    tokens = [token for token in re.split(r"[_\s\-]+", raw.upper()) if token]
    return SEPARATOR.join(tokens), tokens


def interpret_one(column: str, lexicon: Lexicon) -> dict:
    """컬럼명 하나를 약어로 나눠 한글 후보를 만들고, 표준 용어(약어가 같거나 한글명이 같은 것)를 찾는다."""
    normalized, tokens = column_tokens(column)
    row: dict = {"column": column.strip(), "normalized": normalized, "pieces": [], "candidates": [], "codes": [], "status": "empty"}
    if not tokens:
        return row
    per_token = [segment(token, lexicon.abbrs, lexicon.longest_abbr) for token in tokens]
    options = combine(per_token)
    chosen = options[0]
    row["pieces"] = [piece.to_dict() for piece in chosen]
    codes = []
    if any(sum(piece.kind == "word" for piece in paths[0]) > 1 for paths in per_token):
        codes.append("joined")
    if len(options) > 1:
        codes.append("ambiguous")
    candidates, seen_terms = [], set()
    for term in lexicon.terms_by_abbr.get(normalized, ()):
        seen_terms.add(name_key(term.name))
        candidates.append({"name": term.name, "pieces": [], "term": term_ref(term), "evidence": "term_abbr"})
    for option in options:
        known = [piece for piece in option if piece.kind != "unknown"]
        if not known:
            continue
        name = standard_name(option)
        key = name_key(name)
        pieces = [piece.to_dict() for piece in option]
        matches = lexicon.term_groups.get(key) if len(known) == len(option) else None
        if matches:
            if key not in seen_terms:
                seen_terms.add(key)
                candidates.extend({"name": t.name, "pieces": pieces, "term": term_ref(t), "evidence": "term_name"} for t in matches)
        else:
            candidates.append({"name": name, "pieces": pieces, "term": None,
                               "evidence": "words" if len(known) == len(option) else "partial"})
    row["candidates"] = candidates
    if any(candidate["evidence"] == "term_name" and candidate["term"]["abbr"] and candidate["term"]["abbr"] != normalized for candidate in candidates):
        codes.append("term_differs")
    unknown = any(piece.kind == "unknown" for piece in chosen)
    if unknown:
        codes.append("unknown_word")
    names = {candidate["name"] for candidate in candidates}
    if any(candidate["term"] for candidate in candidates):
        row["status"] = "term" if sum(bool(candidate["term"]) for candidate in candidates) == 1 else "ambiguous"
    elif not candidates:
        row["status"] = "unknown"
    elif unknown:
        row["status"] = "partial"
    else:
        row["status"] = "words" if len(names) == 1 else "ambiguous"
    row["codes"] = codes
    return row
