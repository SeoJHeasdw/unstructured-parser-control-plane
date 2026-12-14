"""표준 단어·용어 사전: 붙여 넣은 표에서 항목을 만들고, 사전 자체의 문제(빈 약어·중복·약어 형식)를 짚는다."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
import re
import unicodedata

from app.standards.table import Field, Pasted

WORD_FIELDS = (
    Field("name", "표준단어명", ("표준단어명", "단어명", "한글단어명", "단어", "한글명", "논리명"), required=True),
    Field("abbr", "영문약어명", ("영문약어명", "단어영문약어명", "영문약어", "약어명", "약어", "물리명")),
    Field("english", "영문명", ("영문명", "단어영문명", "영문풀네임", "영문full명", "영문")),
    Field("synonyms", "이음동의어", ("이음동의어", "동의어", "유사어")),
    Field("forbidden", "금칙어", ("금칙어", "사용금지어")),
    Field("id", "단어 ID", ("단어ID", "단어번호", "ID")),
    Field("description", "단어 정의", ("단어정의", "단어설명", "정의", "설명")),
)
TERM_FIELDS = (
    Field("name", "표준용어명", ("표준용어명", "용어명", "한글용어명", "용어", "한글명", "논리명", "속성명"), required=True),
    Field("abbr", "영문약어명", ("용어영문약어명", "영문약어명", "영문약어", "컬럼명", "물리명", "약어명", "약어")),
    Field("words", "단어 조합", ("단어조합", "단어구성", "용어구성")),
    Field("english", "영문명", ("용어영문명", "영문명", "영문풀네임")),
    Field("domain", "도메인명", ("도메인명", "도메인")),
    Field("description", "설명", ("용어설명", "설명", "정의")),
    Field("id", "용어 ID", ("용어ID", "용어번호", "ID")),
)

ISSUES = {
    "missing_name": "이름이 비어 있어 건너뛴 줄",
    "missing_abbr": "영문약어명이 빈 항목",
    "abbr_format": "영문약어명 형식이 다른 항목",
    "duplicate_name": "같은 이름이 다른 약어로 다시 나옴(첫 줄을 씀)",
    "repeated": "같은 항목이 다시 나옴",
    "shared_abbr": "다른 단어와 약어가 같음(컬럼명 풀이가 여러 후보가 됨)",
    "alias_is_word": "이음동의어·금칙어가 다른 표준단어 이름과 같음",
}
WORD_ABBR = re.compile(r"[A-Z][A-Z0-9]*")
TERM_ABBR = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*")


def name_key(text: str) -> str:
    """이름 비교용: 띄어쓰기를 없애고 로마자는 대문자로."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", text)).upper()


@dataclass(frozen=True)
class Word:
    name: str
    abbr: str
    english: str = ""
    synonyms: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = ()
    line: int = 0
    id: str = ""
    description: str = ""


@dataclass(frozen=True)
class Term:
    name: str
    abbr: str = ""
    domain: str = ""
    description: str = ""
    line: int = 0
    words: str = ""
    """단어 조합(고객+번호처럼 + 로 이은 표준단어)."""
    english: str = ""
    id: str = ""


@dataclass(frozen=True)
class Issue:
    line: int
    code: str
    name: str
    detail: str = ""


def _aliases(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(part.strip() for part in re.split(r"[,;\n、]+", text) if part.strip()))


def _read(pasted: Pasted, make, pattern: re.Pattern) -> tuple[list, list[Issue]]:
    items, issues, seen = [], [], {}
    for line, row in pasted.rows:
        if not any(cell.strip() for cell in row):
            continue
        item = make(line, row)
        if not item.name:
            issues.append(Issue(line, "missing_name", "", " / ".join(cell.strip() for cell in row if cell.strip())[:80]))
            continue
        key = name_key(item.name)
        if key in seen:
            first = seen[key]
            same = first.abbr == item.abbr
            issues.append(Issue(line, "repeated" if same else "duplicate_name", item.name,
                                "" if same else f"{first.line}줄 {first.abbr or '(빈 약어)'} · 이 줄 {item.abbr or '(빈 약어)'}"))
            continue
        seen[key] = item
        if not item.abbr:
            issues.append(Issue(line, "missing_abbr", item.name))
        elif not pattern.fullmatch(item.abbr):
            issues.append(Issue(line, "abbr_format", item.name, item.abbr))
        items.append(item)
    return items, issues


def build_words(pasted: Pasted) -> tuple[list[Word], list[Issue]]:
    def make(line: int, row: list[str]) -> Word:
        return Word(name=pasted.cell(row, "name"), abbr=pasted.cell(row, "abbr").upper(), english=pasted.cell(row, "english"),
                    synonyms=_aliases(pasted.cell(row, "synonyms")), forbidden=_aliases(pasted.cell(row, "forbidden")), line=line,
                    id=pasted.cell(row, "id"), description=pasted.cell(row, "description"))
    words, issues = _read(pasted, make, WORD_ABBR)
    by_abbr: dict[str, list[Word]] = defaultdict(list)
    for word in words:
        if word.abbr:
            by_abbr[word.abbr].append(word)
    for abbr, group in by_abbr.items():
        names_in_group = ", ".join(item.name for item in group[:12])
        if len(group) > 12:
            names_in_group += f" 외 {len(group) - 12}개"
        for word in group[1:]:
            issues.append(Issue(word.line, "shared_abbr", word.name, f"{abbr}: {names_in_group}"))
    names = {name_key(word.name): word for word in words}
    for word in words:
        for alias in (*word.synonyms, *word.forbidden):
            other = names.get(name_key(alias))
            if other is not None and other is not word:
                issues.append(Issue(word.line, "alias_is_word", word.name, f"{alias} → 표준단어 {other.name}"))
    return words, sorted(issues, key=lambda issue: issue.line)


def build_terms(pasted: Pasted) -> tuple[list[Term], list[Issue]]:
    def make(line: int, row: list[str]) -> Term:
        return Term(name=pasted.cell(row, "name"), abbr=pasted.cell(row, "abbr").upper(), domain=pasted.cell(row, "domain"),
                    description=pasted.cell(row, "description"), line=line, words=pasted.cell(row, "words"),
                    english=pasted.cell(row, "english"), id=pasted.cell(row, "id"))
    return _read(pasted, make, TERM_ABBR)


KINDS = {
    "words": (WORD_FIELDS, build_words, Word),
    "terms": (TERM_FIELDS, build_terms, Term),
}


def to_dict(item: Word | Term) -> dict:
    data = asdict(item)
    for key in ("synonyms", "forbidden"):
        if key in data:
            data[key] = list(data[key])
    return data


def from_dict(kind: str, data: dict) -> Word | Term:
    cls = KINDS[kind][2]
    known = {key: value for key, value in data.items() if key in cls.__dataclass_fields__}
    for key in ("synonyms", "forbidden"):
        if key in known:
            known[key] = tuple(known[key])
    return cls(**known)
