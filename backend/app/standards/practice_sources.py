"""실습 사전의 원천 매핑 현황에 넣을 합성 원천 컬럼. 실습 사전의 단어·용어로 이름을 지어, 같은 사전이면 늘 같은 행을 만든다.

행의 종류: 승인 용어의 원천(이미 매핑됨) · 승인 용어와 같은 컬럼(사전으로 채움) · 단어 조합 컬럼(사전으로 채움) ·
사전에 없는 말이 든 컬럼(입력 필요) · 한글명 없는 예전 컬럼(용어가 빈 행).
"""
from collections import Counter
from random import Random
from types import SimpleNamespace

from fastapi import HTTPException

from app.standards import columns, designs

SYSTEMS = (  # 시스템, 스키마, DBMS, 업무 영역
    ("MNT", "MNT_OWN", "oracle", "설비관리"),
    ("LAB", "lab", "postgresql", ""),
    ("INV", "INV_OWN", "oracle", ""),
    ("PRD", "dbo", "mssql", ""),
    ("QMS", "qms", "mysql", ""),
    ("ERP", "ERPADM", "db2", ""),
)
TABLES = 70
SUFFIXES = ("MST", "DTL", "HIST", "REL", "LOG", "IF", "TMP")
ENTITIES = {  # 시스템마다 테이블 이름에 쓰는 단어
    "MNT": ("설비", "작업지시", "점검", "고장", "정비", "위치", "자산", "부서", "보증", "가동"),
    "LAB": ("시험", "배치", "결과", "교정", "검증", "제품", "품질", "승인", "모델", "단위"),
    "INV": ("자재", "창고", "재고", "입고", "출고", "단위", "부서", "위치", "제품", "배치"),
    "PRD": ("공정", "제품", "배치", "작업", "자원", "작업자", "계획", "실적", "설비", "가동"),
    "QMS": ("품질", "시험", "결과", "검증", "승인", "변경", "원인", "조치", "고장", "이력"),
    "ERP": ("부서", "자산", "취득", "폐기", "금액", "계획", "실적", "담당자", "승인", "제조업체"),
}
AUDIT = (("REG_DTM", "등록 일시", "행을 처음 저장한 일시"), ("CHG_DTM", "변경 일시", "행을 마지막으로 고친 일시"),
         ("REG_PIC_ID", "등록 담당자 식별자", ""), ("CHG_PIC_ID", "변경 담당자 식별자", ""),
         ("USE_YN", "사용 여부", "Y면 화면에 보인다"), ("DEL_FLG", "삭제 플래그", ""))
LEGACY = ("ATTR{:02d}", "RSV_COL{}", "ETC_TXT{}", "TMP_VAL{}", "ZZ_CHK{}", "LGCY_KEY{}", "IF_RCV_FLAG{}", "OLD_REF{}")
TYPES = {  # 형식 글자 → DBMS별 자료형
    "oracle": {"V": "VARCHAR2({})", "C": "CHAR({})", "N": "NUMBER({})", "D": "DATE", "DTM": "TIMESTAMP"},
    "postgresql": {"V": "varchar({})", "C": "char({})", "N": "numeric({})", "D": "date", "DTM": "timestamp"},
    "mssql": {"V": "nvarchar({})", "C": "nchar({})", "N": "decimal({})", "D": "date", "DTM": "datetime2"},
    "mysql": {"V": "varchar({})", "C": "char({})", "N": "decimal({})", "D": "date", "DTM": "datetime"},
    "db2": {"V": "VARCHAR({})", "C": "CHAR({})", "N": "DECIMAL({})", "D": "DATE", "DTM": "TIMESTAMP"},
}


def _datatype(dbms, domain):
    code = domain.split()[-1] if domain else "V100"
    letter = next((head for head in ("DTM", "V", "C", "N", "D") if code.startswith(head)), "V")
    size = code[len(letter):] or "100"
    pattern = TYPES[dbms][letter]
    return pattern.format(size) if "{}" in pattern else pattern


class _Sheet:
    """columns.mapping이 읽는 붙여넣기 표 모양."""

    def __init__(self, rows):
        self.rows = list(enumerate(rows, 1))

    def cell(self, row, key):
        return row.get(key, "")


def build(store):
    """실습 사전의 승인본으로 원천 행을 만든다. 시스템마다 (업무 영역, 행 목록)."""
    words = [w for w in store.read("words")["entries"] if w.get("abbr")]
    terms = [t for t in store.read("terms")["entries"] if t.get("abbr")]
    domains = {}
    for item in store.read("domains")["entries"]:
        domains.setdefault(item["name"], f"{item['name']} {item['domain']}")
    by_name = {w["name"]: w for w in words}
    classifiers = [w for w in words if w.get("classifier") == "Y"]
    modifiers = [w for w in words if w.get("classifier") != "Y"]
    rng = Random(7)
    result = []
    for system, schema, dbms, area in SYSTEMS:
        rows, seen, sizes = [], set(), Counter()

        def add(table, column, korean="", definition="", domain=""):
            if (table, column) in seen:
                return
            seen.add((table, column))
            sizes[table] += 1
            rows.append({"system": system, "schema": schema, "table": table, "column": column, "korean": korean,
                         "definition": definition, "datatype": _datatype(dbms, domain)})

        for term in terms:
            for source in term.get("sources", []):
                if source.get("system") == system:
                    add(source["table"], source["column"], term["name"], term.get("description", ""), term.get("domain", ""))
        entities = [by_name[name] for name in ENTITIES[system] if name in by_name]
        for index in range(TABLES):
            entity = entities[index % len(entities)]
            table = f"TB_{entity['abbr']}_{SUFFIXES[index // len(entities) % len(SUFFIXES)]}"
            if index >= len(entities) * len(SUFFIXES):
                table += str(index // (len(entities) * len(SUFFIXES)) + 1)
            classifier = by_name.get("식별자") or classifiers[0]
            add(table, f"{entity['abbr']}_{classifier['abbr']}", f"{entity['name']} {classifier['name']}", "",
                domains.get(classifier["name"], ""))
            size = 60 + (index * 37 + len(system) * 11) % 71
            while sizes[table] < size:
                pick = rng.random()
                if pick < 0.18:
                    term = rng.choice(terms)
                    add(table, term["abbr"], term["name"] if rng.random() < 0.7 else "", term.get("description", ""),
                        term.get("domain", ""))
                elif pick < 0.70:
                    parts = [entity] if rng.random() < 0.5 else []
                    parts += rng.sample(modifiers, rng.choice((1, 1, 2)))
                    last = rng.choice(classifiers)
                    parts.append(last)
                    korean = " ".join(part["name"] for part in parts)
                    add(table, "_".join(part["abbr"] for part in parts), korean if rng.random() < 0.8 else "",
                        korean + "을(를) 기록한다." if rng.random() < 0.4 else "", domains.get(last["name"], ""))
                elif pick < 0.80:
                    column, korean, definition = rng.choice(AUDIT)
                    add(table, column, korean, definition, "")
                else:
                    add(table, rng.choice(LEGACY).format(rng.randint(1, 15)))
        result.append((area, rows))
    return result


def fill(store):
    """원천 매핑 현황에 합성 원천을 더한다. 이미 있는 원천은 그대로 둔다. 더한 행 수."""
    design = designs.master(store)
    added = 0
    for area, rows in build(store):
        mapped = columns.mapping(store, _Sheet(rows))
        body = SimpleNamespace(system="", table="", area=area)
        try:
            added += designs.add_rows(store, design, body, mapped, True)["added"]
        except HTTPException:
            continue
    return added
