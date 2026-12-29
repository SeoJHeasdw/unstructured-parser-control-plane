"""표준 단어·도메인·용어 사전: 붙여 넣은 표에서 항목을 만들고, 사전 자체의 문제(빈 약어·중복·약어 형식)를 짚는다."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, replace
import re
import unicodedata

from app.standards.table import Field, Pasted
from app.standards.xlsx import column

DELETED = Field("deleted", "DEL_YN", ("DEL_YN", "삭제여부", "삭제YN", "삭제"))
NOTE = Field("note", "비고", ("비고", "메모", "참고"))
# 계산 열: 내려받은 Excel을 다시 넣을 때 '관련 시스템'이 원천 시스템 열로 잡히지 않게 먼저 잡는다.
SYSTEMS = Field("systems", "관련 시스템", ("관련시스템",))
USAGE = Field("usage", "용어 연결 현황", ("용어연결현황", "연결용어수"))
WORD_FIELDS = (
    Field("name", "단어명", ("표준단어명", "단어명", "한글단어명", "단어", "한글명", "논리명"), required=True),
    Field("abbr", "영문 약어", ("영문약어명", "단어영문약어명", "영문약어", "약어명", "약어", "물리명")),
    Field("english", "영문", ("영문명", "단어영문명", "영문풀네임", "영문full명", "영문")),
    Field("synonyms", "동의어", ("동의어", "이음동의어", "비표준어")),
    Field("similar", "유의어", ("유의어", "유사어", "관련어")),
    Field("forbidden", "금칙어", ("금칙어", "사용금지어")),
    Field("classifier", "분류어 여부", ("분류어여부", "분류어YN", "분류어")),
    Field("id", "단어 ID", ("단어ID", "단어번호", "ID")),
    Field("description", "단어 정의", ("단어정의", "단어설명", "정의", "설명")),
    NOTE, DELETED, SYSTEMS, USAGE,
)
TERM_FIELDS = (
    Field("name", "용어", ("표준용어명", "용어명", "한글용어명", "용어", "한글명", "논리명", "속성명"), required=True),
    Field("abbr", "영문 약어", ("용어영문약어명", "영문약어명", "영문약어", "물리명", "약어명", "약어", "컬럼명")),
    Field("words", "단어 조합", ("단어조합", "단어구성", "용어구성")),
    Field("english", "영문명", ("용어영문명", "영문명", "영문풀네임")),
    Field("domain", "도메인", ("도메인명", "도메인", "표준도메인")),
    Field("description", "용어 설명", ("용어설명", "설명", "정의")),
    Field("sources", "원천 매핑 현황", ("원천매핑", "원천매핑현황", "원천컬럼매핑", "원천칼럼매핑", "원천", "원천(시스템.테이블.컬럼)", "시스템.테이블.컬럼")),
    Field("system", "시스템", ("시스템", "원천시스템", "시스템명", "원천시스템명"), exact_with="sources"),
    Field("table", "원천 테이블", ("원천테이블", "테이블", "테이블명", "원천테이블명"), exact_with="sources"),
    Field("column", "원천 컬럼", ("원천컬럼", "원천칼럼", "컬럼", "칼럼", "원천컬럼명", "원천칼럼명", "칼럼명"), exact_with="sources"),
    Field("id", "용어 ID", ("용어ID", "용어번호", "ID")),
    NOTE, DELETED, SYSTEMS,
)

DOMAIN_FIELDS = (
    Field("name", "도메인 그룹", ("도메인그룹", "분류어", "분류어명", "도메인분류"), required=True),
    Field("domain", "표준 도메인", ("표준도메인", "표준도메인명", "도메인", "도메인명", "도메인코드")),
    Field("format", "형식", ("형식", "도메인형식", "포맷", "FORMAT")),
    Field("type", "TYPE", ("TYPE", "타입", "데이터타입", "자료형", "DATATYPE", "데이터유형")),
    Field("length", "LENGTH", ("LENGTH", "길이", "LEN", "크기", "자릿수")),
    NOTE, DELETED,
)

ISSUES = {
    "invalid_source": "원천은 시스템.테이블.컬럼 형식으로 입력하세요",
    "dotted_column": "점이 3개 이상이라 시스템.테이블 뒤를 모두 컬럼명으로 읽음",
    "missing_system": "원천 시스템 확인 필요",
    "system_only": "테이블·컬럼이 비어 시스템 칸은 원천으로 넣지 않음",
    "missing_domain": "표준도메인 누락",
    "invalid_classifier": "분류어 여부는 Y 또는 N으로 입력하세요",
    "duplicate_term": "용어명 중복",
    "joined_term": "같은 용어의 원천을 한 건으로 합침",
    "shared_source": "다른 용어에도 연결된 원천",
    "same_english": "다른 용어와 영문명이 같음",
    "same_abbr": "다른 용어와 영문 약어가 같음",
    "missing_name": "이름이 비어 있어 건너뛴 줄",
    "missing_abbr": "영문약어명이 빈 항목",
    "abbr_format": "영문약어명 형식이 다른 항목",
    "duplicate_name": "같은 이름이 다른 약어로 다시 나옴(첫 줄을 씀)",
    "repeated": "같은 항목이 다시 나옴",
    "shared_abbr": "다른 단어와 약어가 같음(컬럼명 풀이가 여러 후보가 됨)",
    "alias_is_word": "동의어가 다른 표준단어 이름과 같음",
    "invalid_deleted": "DEL_YN은 Y 또는 N으로 입력하세요",
    "unknown_format": "형식은 I·C·V·DTM·BIG·N·B 중 하나로 입력하세요",
    "format_mismatch": "표준 도메인과 형식·TYPE·LENGTH가 다름",
    "similar_unknown": "유의어가 표준 단어에 없음",
    "similar_one_way": "유의어가 한쪽 단어에만 적혀 있음",
}
# 형식 글자의 기본 TYPE과, DBMS마다 달리 적는 같은 뜻의 TYPE(Oracle·PostgreSQL·MySQL·DB2).
FORMATS = {
    "I": ("INT", {"INT", "INTEGER", "SMALLINT", "NUMBER", "INT4", "MEDIUMINT", "TINYINT"}),
    "BIG": ("BIGINT", {"BIGINT", "INT8", "NUMBER"}),
    "N": ("NUMERIC", {"NUMERIC", "NUMBER", "DECIMAL", "DEC", "FLOAT", "DOUBLE", "REAL"}),
    "C": ("CHAR", {"CHAR", "NCHAR", "CHARACTER", "GRAPHIC"}),
    "V": ("VARCHAR", {"VARCHAR", "VARCHAR2", "NVARCHAR", "NVARCHAR2", "CHARACTERVARYING", "VARGRAPHIC", "TEXT", "CLOB"}),
    "DTM": ("DATETIME", {"DATETIME", "TIMESTAMP", "DATE", "TIME", "TIMESTAMPTZ", "TIMESTAMPWITHTIMEZONE"}),
    "B": ("BINARY", {"BINARY", "VARBINARY", "BLOB", "BYTEA", "RAW", "LONGRAW", "LONGBLOB"}),
}
DOMAIN_CODE = re.compile(r"(DTM|BIG|I|C|V|N|B)\s*\(?\s*(\d+(?:\s*,\s*\d+)?)?\s*\)?", re.I)
WORD_ABBR = re.compile(r"[A-Z][A-Z0-9]*")
TERM_ABBR = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*")
# 웹·문서에서 복사한 칸에 섞이는 폭 없는 글자
INVISIBLE = re.compile("[\u200b-\u200d\u2060\ufeff]")
SOURCE_PARTS = (("system", "시스템"), ("table", "테이블"), ("column", "컬럼"))


def name_key(text: str) -> str:
    """이름 비교용: 띄어쓰기를 없애고 로마자는 대문자로."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", text)).upper()


# 용어 하나에 값이 하나인 칸
TERM_VALUES = (("words", "단어 조합"), ("english", "영문명"), ("abbr", "영문 약어"), ("domain", "도메인"), ("description", "용어 설명"), ("note", "비고"))


def differing(first, second):
    """둘 다 적혀 있는데 서로 다른 칸의 이름. 도메인은 그룹 이름을 뺀 규격만 적기도 한다(번호 V10, V10)."""
    def same(key):
        short, long = sorted((name_key(first[key]), name_key(second[key])), key=len)
        return short == long or key == "domain" and long.endswith(short)

    return [label for key, label in TERM_VALUES if first.get(key) and second.get(key) and not same(key)]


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
    similar: tuple[str, ...] = ()
    note: str = ""
    deleted: str = ""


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
    note: str = ""
    deleted: str = ""


@dataclass(frozen=True)
class Domain:
    name: str
    domain: str
    line: int = 0
    format: str = ""
    type: str = ""
    length: str = ""
    note: str = ""
    deleted: str = ""


@dataclass(frozen=True)
class Issue:
    line: int
    code: str
    name: str
    detail: str = ""


ID_PREFIX = {"words": "W", "terms": "T"}


def valid_id(kind, value):
    return bool(isinstance(value, str) and re.fullmatch(ID_PREFIX[kind] + r"[0-9]{4}", value) and value[1:] != "0000")


def number_entries(kind, entries, reserved=()):
    ordered = sorted(entries, key=lambda entry: entry["line"])
    used = set()
    missing = []
    for index, entry in enumerate(ordered):
        value = entry.get("id")
        if valid_id(kind, value) and value not in used:
            used.add(value)
        else:
            missing.append(index)
    last = max((int(key[1:]) for key in (*used, *reserved) if valid_id(kind, key)), default=0)
    if last + len(missing) > 9999:
        raise ValueError(f"{ID_PREFIX[kind]}9999를 넘어 ID를 부여할 수 없습니다. 번호 범위를 확인하세요.")
    for number, index in enumerate(missing, last + 1):
        ordered[index] = {**ordered[index], "id": f"{ID_PREFIX[kind]}{number:04d}"}
    return ordered


def _aliases(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(part.strip() for part in re.split(r"[,;\n、]+", text) if part.strip()))


def is_deleted(entry) -> bool:
    return (entry.get("deleted") if isinstance(entry, dict) else entry.deleted) == "Y"


def _flag(value: str) -> str:
    """DEL_YN 칸. 비어 있으면 '', 이 표에서 정하지 않았다는 뜻이다(합치기에서 기존 값을 둔다)."""
    return value.strip().upper()


def _keep(prior, item) -> bool:
    """같은 이름이 다시 나오면 삭제된 줄보다 쓰는 줄을 둔다."""
    return is_deleted(prior) and not is_deleted(item)


def _read(pasted: Pasted, make, pattern: re.Pattern) -> tuple[list, list[Issue]]:
    items, issues, seen = [], [], {}
    for line, row in pasted.rows:
        if not any(cell.strip() for cell in row):
            continue
        item = make(line, row)
        if not item.name:
            issues.append(Issue(line, "missing_name", "", " / ".join(cell.strip() for cell in row if cell.strip())[:80]))
            continue
        if item.deleted not in ("", "Y", "N"):
            issues.append(Issue(line, "invalid_deleted", item.name, item.deleted))
            item = replace(item, deleted="")
        key = name_key(item.name)
        if key in seen:
            index = seen[key]
            first = items[index]
            if _keep(first, item):
                items[index] = item
            elif not is_deleted(item) and not is_deleted(first):
                same = first.abbr == item.abbr
                issues.append(Issue(line, "repeated" if same else "duplicate_name", item.name,
                                    "" if same else f"{first.line}줄 {first.abbr or '(빈 약어)'} · 이 줄 {item.abbr or '(빈 약어)'}"))
            continue
        seen[key] = len(items)
        items.append(item)
    for item in items:
        if is_deleted(item):
            continue
        if not item.abbr:
            issues.append(Issue(item.line, "missing_abbr", item.name))
        elif not pattern.fullmatch(item.abbr):
            issues.append(Issue(item.line, "abbr_format", item.name, item.abbr))
    return items, issues


def build_words(pasted: Pasted) -> tuple[list[Word], list[Issue]]:
    def make(line: int, row: list[str]) -> Word:
        return Word(name=pasted.cell(row, "name"), abbr=pasted.cell(row, "abbr").upper(), english=pasted.cell(row, "english"),
                    synonyms=_aliases(pasted.cell(row, "synonyms")), forbidden=_aliases(pasted.cell(row, "forbidden")), line=line,
                    id=pasted.cell(row, "id"), description=pasted.cell(row, "description"), classifier=pasted.cell(row, "classifier").upper(),
                    similar=_aliases(pasted.cell(row, "similar")), note=pasted.cell(row, "note"), deleted=_flag(pasted.cell(row, "deleted")))
    words, issues = _read(pasted, make, WORD_ABBR)
    active = [word for word in words if not is_deleted(word)]
    by_abbr: dict[str, list[Word]] = defaultdict(list)
    for word in active:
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
    names = {name_key(word.name): word for word in active}
    for word in active:
        for alias in word.synonyms:
            other = names.get(name_key(alias))
            if other is not None and other is not word:
                issues.append(Issue(word.line, "alias_is_word", word.name, f"{alias} → 표준단어 {other.name}"))
        for value in word.similar:
            other = names.get(name_key(value))
            if other is None or other is word:
                issues.append(Issue(word.line, "similar_unknown", word.name, value))
            elif name_key(word.name) not in map(name_key, other.similar):
                issues.append(Issue(word.line, "similar_one_way", word.name, f"{value}에는 {word.name}이 없음"))
    return words, sorted(issues, key=lambda issue: issue.line)


def source_path(source):
    """원천을 가리키는 글. read_path로 되읽으면 같은 원천이 된다. 시스템이 비고 컬럼에 점이 있으면 앞의 점을 남긴다."""
    path = ".".join(filter(None, (source["table"], source["column"])))
    if source["system"]:
        return source["system"] + "." + path
    return "." + path if "." in source["column"] else path


def make_source(system, table, column):
    return {"system": system, "table": table, "column": column}


def read_path(text):
    """앞의 점 둘까지가 시스템·테이블·컬럼을 나누고, 그 뒤의 점은 컬럼명의 일부다. 점이 하나면 시스템이 빠진 테이블.컬럼이다."""
    cells = [".".join(part.strip() for part in cell.split(".")) for cell in text.split(".", 2)]
    return make_source(*[""] * (3 - len(cells)), *cells)


def source_problem(source):
    """원천으로 쓸 수 없는 까닭. 쓸 수 있으면 빈 글. 시스템은 비어도 된다."""
    empty = [label for key, label in SOURCE_PARTS if key != "system" and not source[key]]
    if empty:
        return "·".join(empty) + " 누락"
    for key, label in SOURCE_PARTS:
        if re.search(r"[,;、\r\n]" if key == "column" else r"[.,;、\r\n]", source[key]):
            return f"{label}에 구분 기호가 있음"
    return "" if all(source["column"].split(".")) else "컬럼 누락"


def merge_sources(*groups):
    """같은 원천은 한 번만."""
    return list({name_key(source_path(s)): s for group in groups for s in group}.values())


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


def domain_code(entry) -> tuple[str, str] | None:
    """표준 도메인 값(번호V10, V10, N(12,2), DTM)의 형식 글자와 LENGTH."""
    value = re.sub(r"\s+", "", unicodedata.normalize("NFC", entry.get("domain", "")))
    group = re.sub(r"\s+", "", entry.get("name", ""))
    if group and value.upper().startswith(group.upper()) and len(value) > len(group):
        value = value[len(group):]
    match = DOMAIN_CODE.fullmatch(value)
    return (match.group(1).upper(), re.sub(r"\s+", "", match.group(2) or "")) if match else None


COLUMN_TYPE = re.compile(r"([A-Z0-9]+)\((\d+)(?:,(\d+))?(?:BYTE|CHAR)?\)")


def exceeds(datatype, domain) -> bool:
    """원천 자료형의 값이 도메인(번호 V10) 길이에 다 들어가지 않는지. 글자끼리, 숫자끼리만 견주고 길이를 모르면 거짓이다."""
    found, code = COLUMN_TYPE.fullmatch(name_key(datatype or "")), re.search(DOMAIN_CODE.pattern + "$", domain or "", re.I)
    if not found or not code or not code[2]:
        return False
    size, scale = int(found[2]), int(found[3] or 0)
    limit, _, decimals = re.sub(r"\s", "", code[2]).partition(",")
    if code[1].upper() in "CV":
        return found[1] in FORMATS["C"][1] | FORMATS["V"][1] and size > int(limit)
    return code[1].upper() == "N" and found[1] in FORMATS["N"][1] and (scale > int(decimals or 0) or size - scale > int(limit) - int(decimals or 0))


def complete_domain(entry: dict) -> tuple[dict, list[str]]:
    """빈 형식·TYPE·LENGTH를 표준 도메인에서 채우고, 표준 도메인이 비면 형식과 LENGTH로 만든다. 어긋난 칸은 문제로 돌려준다."""
    entry = dict(entry)
    for key in ("format", "type", "length"):
        entry[key] = re.sub(r"\s+", "" if key == "length" else " ", str(entry.get(key) or "")).strip()
    entry["format"] = entry["format"].upper()
    entry["type"] = entry["type"].upper()
    code = domain_code(entry)
    issues = []
    if not entry.get("domain") and entry["format"]:
        length = entry["length"]
        entry["domain"] = entry["format"] + (f"({length})" if "," in length else length)
        code = domain_code(entry)
    if code:
        letter, length = code
        if entry["format"] and entry["format"] != letter or entry["length"] and length and entry["length"] != length:
            issues.append("format_mismatch")
        entry["format"] = entry["format"] or letter
        entry["length"] = entry["length"] or length
    if entry["format"] and entry["format"] not in FORMATS:
        issues.append("unknown_format")
    elif entry["format"]:
        default, names = FORMATS[entry["format"]]
        if entry["type"] and re.sub(r"[\s_]", "", entry["type"]) not in names:
            issues.append("format_mismatch")
        entry["type"] = entry["type"] or default
    return entry, issues


def build_domains(pasted: Pasted):
    items, issues, seen = [], [], {}
    for line, row in pasted.rows:
        if not any(cell.strip() for cell in row):
            continue
        raw = {key: pasted.cell(row, key) for key in ("name", "domain", "format", "type", "length", "note")}
        values, problems = complete_domain(raw)
        item = Domain(line=line, deleted=_flag(pasted.cell(row, "deleted")), **values)
        if item.deleted not in ("", "Y", "N"):
            issues.append(Issue(line, "invalid_deleted", item.name, item.deleted))
            item = replace(item, deleted="")
        key = identity("domains", asdict(item))
        if not item.name or not item.domain:
            issues.append(Issue(line, "missing_name" if not item.name else "missing_domain", item.name))
            continue
        if key in seen:
            if _keep(items[seen[key]], item):
                items[seen[key]] = item
            elif not is_deleted(item):
                issues.append(Issue(line, "repeated", item.name))
            continue
        if not is_deleted(item):
            issues.extend(Issue(line, code, item.name, item.domain) for code in problems)
        seen[key] = len(items)
        items.append(item)
    return items, issues


def _source_cell(pasted: Pasted, row: list[str], key: str) -> str:
    """원천 칸. 전각 점·쉼표는 점·쉼표로 읽는다."""
    return INVISIBLE.sub("", unicodedata.normalize("NFKC", pasted.cell(row, key))).strip()


def _where(pasted: Pasted, key: str, line: int) -> str:
    index = pasted.columns[key]
    assert index is not None
    return f"{column(index)}{line} · {pasted.headers[index]}"


def _parts_note(pasted: Pasted, parts: dict[str, str], line: int) -> str:
    """시스템·테이블·컬럼 열마다 읽은 값과 그 열의 머리글."""
    return " · ".join(f"{label} '{parts[key]}'({_where(pasted, key, line)})" if parts[key] else f"{label} 빈 칸({_where(pasted, key, line)})"
                      for key, label in SOURCE_PARTS if pasted.columns.get(key) is not None)


def build_terms(pasted: Pasted, *, join=False) -> tuple[list[Term], list[Issue]]:
    """join이면 용어명이 같은 줄의 원천을 모아 한 건으로 합친다. 다른 칸이 어긋나면 합치지 않고 알린다."""
    items, issues, names = [], [], {}
    for line, row in pasted.rows:
        if not any(cell.strip() for cell in row):
            continue
        name = pasted.cell(row, "name")
        if not name:
            issues.append(Issue(line, "missing_name", ""))
            continue
        found = [(read_path(path), f"'{path}'({_where(pasted, 'sources', line)})") for path in _aliases(_source_cell(pasted, row, "sources"))]
        parts = {key: _source_cell(pasted, row, key) for key, _ in SOURCE_PARTS}
        filled = [key for key, _ in SOURCE_PARTS if parts[key]]
        system_only = ""
        if len(filled) == 1 and "." in parts[filled[0]]:
            found += [(read_path(path), f"'{path}'({_where(pasted, filled[0], line)})") for path in _aliases(parts[filled[0]])]
        elif parts["table"] and parts["column"]:
            if any(re.search(r"[,;、\r\n]", value) for value in parts.values()):
                issues.append(Issue(line, "invalid_source", name, f"{_parts_note(pasted, parts, line)} · 한 칸에 하나만 적고 원천마다 줄을 나누세요"))
                continue
            found.append((make_source(**parts), _parts_note(pasted, parts, line)))
        elif filled == ["system"]:
            system_only = parts["system"]
        elif filled:
            missing = "컬럼" if parts["table"] else "테이블"
            issues.append(Issue(line, "invalid_source", name, f"{_parts_note(pasted, parts, line)} · {missing} 누락"))
        sources = {}
        for source, where in found:
            if reason := source_problem(source):
                issues.append(Issue(line, "invalid_source", name, f"{where} · {reason}"))
                continue
            path = source_path(source)
            if name_key(path) in sources:
                continue
            if not source["system"]:
                issues.append(Issue(line, "missing_system", name, path))
            if "." in source["column"]:
                issues.append(Issue(line, "dotted_column", name, f"{path} · 테이블 {source['table']} · 컬럼 {source['column']}"))
            sources[name_key(path)] = source
        if system_only and name_key(system_only) not in {name_key(s["system"]) for s in sources.values()}:
            issues.append(Issue(line, "system_only", name, _parts_note(pasted, parts, line)))
        item = Term(name=name, abbr=pasted.cell(row, "abbr").upper(), domain=pasted.cell(row, "domain"),
                    description=pasted.cell(row, "description"), line=line, words=pasted.cell(row, "words"),
                    english=pasted.cell(row, "english"), id=pasted.cell(row, "id"), sources=tuple(merge_sources(sources.values())),
                    note=pasted.cell(row, "note"), deleted=_flag(pasted.cell(row, "deleted")))
        if item.deleted not in ("", "Y", "N"):
            issues.append(Issue(line, "invalid_deleted", name, item.deleted))
            item = replace(item, deleted="")
        if not is_deleted(item) and (at := names.setdefault(name_key(name), len(items))) < len(items):
            first = items[at]
            other = differing(asdict(first), asdict(item))
            if join and not other:
                blanks = {key: getattr(item, key) for key in ("id", *dict(TERM_VALUES)) if not getattr(first, key)}
                items[at] = replace(first, **blanks, sources=tuple(merge_sources(first.sources, item.sources)))
                unused = f" · 용어 ID는 {first.id}를 쓰고 {item.id}는 쓰지 않음" if first.id and item.id and first.id != item.id else ""
                issues.append(Issue(line, "joined_term", name, f"{first.line}줄에 합침{unused}"))
                continue
            issues.append(Issue(line, "duplicate_term", name, f"{first.line}줄과 용어명이 같음" + (
                f" · 다른 칸: {', '.join(other)} · 같은 뜻이면 값을 맞추고 다른 뜻이면 용어명을 나누세요" if other else "")))
        items.append(item)
    return items, sorted([*issues, *_across_terms(items)], key=lambda issue: issue.line)


def _across_terms(items):
    """용어마다의 약어 표기와, 다른 용어와 겹치는 원천·영문명·영문 약어."""
    owners = {}
    for item in items:
        if is_deleted(item):
            continue
        if not item.abbr or not TERM_ABBR.fullmatch(item.abbr):
            yield Issue(item.line, "missing_abbr" if not item.abbr else "abbr_format", item.name, item.abbr)
        for code, value in (*(("shared_source", source_path(s)) for s in item.sources), ("same_english", item.english), ("same_abbr", item.abbr)):
            first = owners.setdefault((code, name_key(value)), item) if value else item
            if name_key(first.name) != name_key(item.name):
                yield Issue(item.line, code, item.name, f"{first.line}줄 ‘{first.name}’ · {value}")


def read_items(kind, pasted):
    """들여올 표의 항목과 점검."""
    return build_terms(pasted, join=True) if kind == "terms" else KINDS[kind][1](pasted)


KINDS = {
    "words": (WORD_FIELDS, build_words, Word),
    "domains": (DOMAIN_FIELDS, build_domains, Domain),
    "terms": (TERM_FIELDS, build_terms, Term),
}


LISTS = ("synonyms", "forbidden", "similar", "sources")


def to_dict(item: Word | Term | Domain) -> dict:
    data = asdict(item)
    for key in LISTS:
        if key in data:
            data[key] = list(data[key])
    return data


def from_dict(kind: str, data: dict) -> Word | Term | Domain:
    """승인본 한 줄. 열이 늘기 전에 저장한 줄도 같은 모양이 되고, 도메인은 빈 형식·TYPE·LENGTH를 채운다."""
    cls = KINDS[kind][2]
    if kind == "domains":
        data = {**data, **complete_domain(data)[0]}
    known = {key: value for key, value in data.items() if key in cls.__dataclass_fields__}
    for key in LISTS:
        if key in known:
            known[key] = tuple(known[key])
    return cls(**known)


def comparable(kind: str, entry: dict | None) -> dict | None:
    return to_dict(from_dict(kind, entry)) if entry else None
