"""표준 단어·도메인·용어 사전: 붙여 넣은 표에서 항목을 만들고, 사전 자체의 문제(빈 약어·중복·약어 형식)를 짚는다."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, replace
import re
import unicodedata

from app.standards.table import Field, Pasted

WORD_FIELDS = (
    Field("name", "표준단어명", ("표준단어명", "단어명", "한글단어명", "단어", "한글명", "논리명"), required=True),
    Field("abbr", "영문약어명", ("영문약어명", "단어영문약어명", "영문약어", "약어명", "약어", "물리명")),
    Field("english", "영문명", ("영문명", "단어영문명", "영문풀네임", "영문full명", "영문")),
    Field("synonyms", "이음동의어", ("이음동의어", "동의어", "유사어")),
    Field("forbidden", "금칙어", ("금칙어", "사용금지어")),
    Field("classifier", "분류어 여부", ("분류어여부", "분류어YN", "분류어")),
    Field("id", "단어 ID", ("단어ID", "단어번호", "ID")),
    Field("description", "단어 정의", ("단어정의", "단어설명", "정의", "설명")),
)
TERM_FIELDS = (
    Field("name", "표준용어명", ("표준용어명", "용어명", "한글용어명", "용어", "한글명", "논리명", "속성명"), required=True),
    Field("abbr", "영문약어명", ("용어영문약어명", "영문약어명", "영문약어", "물리명", "약어명", "약어", "컬럼명")),
    Field("words", "단어 조합", ("단어조합", "단어구성", "용어구성")),
    Field("english", "영문명", ("용어영문명", "영문명", "영문풀네임")),
    Field("domain", "도메인명", ("도메인명", "도메인", "표준도메인")),
    Field("description", "설명", ("용어설명", "설명", "정의")),
    Field("sources", "원천 매핑", ("원천매핑", "원천컬럼매핑", "원천칼럼매핑", "원천")),
    Field("system", "시스템", ("시스템", "원천시스템", "시스템명")),
    Field("table", "원천 테이블", ("원천테이블", "테이블", "테이블명")),
    Field("column", "원천 컬럼", ("원천컬럼", "원천칼럼", "컬럼", "칼럼", "원천컬럼명", "원천칼럼명", "칼럼명")),
    Field("id", "용어 ID", ("용어ID", "용어번호", "ID")),
)

DOMAIN_FIELDS = (
    Field("name", "분류어", ("분류어", "분류어명"), required=True),
    Field("domain", "표준도메인", ("표준도메인", "표준도메인명", "도메인", "도메인명"), required=True),
)

ISSUES = {
    "invalid_source": "원천은 시스템.테이블.컬럼 형식으로 입력하세요",
    "missing_system": "원천 시스템 확인 필요",
    "missing_domain": "표준도메인 누락",
    "invalid_classifier": "분류어 여부는 Y 또는 N으로 입력하세요",
    "duplicate_term": "같은 용어 ID 또는 같은 이름·원천의 내용이 다릅니다",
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
    classifier: str = ""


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
    sources: tuple[dict, ...] = ()


@dataclass(frozen=True)
class Domain:
    name: str
    domain: str
    line: int = 0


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
                    id=pasted.cell(row, "id"), description=pasted.cell(row, "description"), classifier=pasted.cell(row, "classifier").upper())
    words, issues = _read(pasted, make, WORD_ABBR)
    by_abbr: dict[str, list[Word]] = defaultdict(list)
    for word in words:
        if word.classifier not in ("", "Y", "N"):
            issues.append(Issue(word.line, "invalid_classifier", word.name))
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


def source_path(source):
    return ".".join(source[k] for k in ("system", "table", "column") if source[k])


def domain_label(entry):
    value = entry["domain"]
    if name_key(value).startswith(name_key(entry["name"])) and len(value) > len(entry["name"]):
        return value
    return entry["name"] + " " + value


def identity(kind, entry):
    name = name_key(entry["name"])
    if kind == "domains":
        return name_key(domain_label(entry))
    if kind == "terms":
        if entry.get("id"):
            return ("id", entry["id"])
        return (name, tuple(sorted(name_key(source_path(s)) for s in entry.get("sources", []))))
    return name


def build_domains(pasted: Pasted):
    items, issues, seen = [], [], set()
    for line, row in pasted.rows:
        if not any(cell.strip() for cell in row):
            continue
        item = Domain(pasted.cell(row, "name"), pasted.cell(row, "domain"), line)
        key = identity("domains", asdict(item))
        if not item.name or not item.domain or key in seen:
            code = "missing_name" if not item.name else "missing_domain" if not item.domain else "repeated"
            issues.append(Issue(line, code, item.name))
            continue
        seen.add(key)
        items.append(item)
    return items, issues


def build_terms(pasted: Pasted) -> tuple[list[Term], list[Issue]]:
    items, issues, seen = [], [], {}
    for line, row in pasted.rows:
        if not any(cell.strip() for cell in row):
            continue
        name = pasted.cell(row, "name")
        if not name:
            issues.append(Issue(line, "missing_name", ""))
            continue
        paths = list(_aliases(pasted.cell(row, "sources")))
        parts = [pasted.cell(row, k) for k in ("system", "table", "column")]
        if any(parts):
            paths.append(".".join(parts if parts[0] else parts[1:]))
        sources = {}
        for path in paths:
            bits = [v.strip() for v in path.split(".")]
            if len(bits) not in (2, 3) or not all(bits):
                issues.append(Issue(line, "invalid_source", name, path))
                continue
            if len(bits) == 2:
                issues.append(Issue(line, "missing_system", name, path))
            sources[name_key(path)] = {"system": bits[0] if len(bits) == 3 else "", "table": bits[-2], "column": bits[-1]}
        item = Term(name=name, abbr=pasted.cell(row, "abbr").upper(), domain=pasted.cell(row, "domain"),
                    description=pasted.cell(row, "description"), line=line, words=pasted.cell(row, "words"),
                    english=pasted.cell(row, "english"), id=pasted.cell(row, "id"), sources=tuple(sources.values()))
        key = identity("terms", asdict(item))
        if key in seen:
            i = seen[key]
            prior = items[i]
            if replace(item, line=prior.line, sources=prior.sources) != prior:
                issues.append(Issue(line, "duplicate_term", name))
            else:
                merged = {name_key(source_path(s)): s for s in (*prior.sources, *item.sources)}
                items[i] = replace(prior, sources=tuple(merged.values()))
            continue
        seen[key] = len(items)
        if not item.abbr or not TERM_ABBR.fullmatch(item.abbr):
            issues.append(Issue(line, "missing_abbr" if not item.abbr else "abbr_format", name, item.abbr))
        items.append(item)
    return items, issues


KINDS = {
    "words": (WORD_FIELDS, build_words, Word),
    "domains": (DOMAIN_FIELDS, build_domains, Domain),
    "terms": (TERM_FIELDS, build_terms, Term),
}


def to_dict(item: Word | Term | Domain) -> dict:
    data = asdict(item)
    for key in ("synonyms", "forbidden", "sources"):
        if key in data:
            data[key] = list(data[key])
    return data


def from_dict(kind: str, data: dict) -> Word | Term | Domain:
    cls = KINDS[kind][2]
    known = {key: value for key, value in data.items() if key in cls.__dataclass_fields__}
    for key in ("synonyms", "forbidden", "sources"):
        if key in known:
            known[key] = tuple(known[key])
    return cls(**known)
