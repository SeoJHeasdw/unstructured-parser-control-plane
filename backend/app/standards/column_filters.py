"""데이터 표준 표에서 페이지를 나누기 전에 열의 값으로 거른다."""
from typing import Literal
import unicodedata

from fastapi import HTTPException
from pydantic import BaseModel, Field, TypeAdapter, ValidationError


class Criterion(BaseModel):
    mode: Literal["contains", "values"]
    text: str = Field("", max_length=200)
    values: list[str] = Field(default_factory=list, max_length=50)


FILTERS = TypeAdapter(dict[str, Criterion])
OPTION_COUNT = 50
OPTION_LENGTH = 160


def read(raw, fields, facet=""):
    try:
        criteria = FILTERS.validate_json(raw) if raw else {}
    except ValidationError as exc:
        raise HTTPException(422, "열 필터 조건을 확인하세요.") from exc
    if criteria.keys() - fields.keys() or (facet and facet not in fields):
        raise HTTPException(422, "필터를 적용할 열을 확인하세요.")
    for rule in criteria.values():
        if ((rule.mode == "contains" and not key(rule.text)) or
                (rule.mode == "values" and (not rule.values or any(len(value) > OPTION_LENGTH for value in rule.values)))):
            raise HTTPException(422, "열 필터 값을 확인하세요.")
    return criteria


def key(value):
    return unicodedata.normalize("NFC", str(value) if value is not None else "").strip().casefold()


def matches(row, fields, criteria):
    for column, rule in criteria.items():
        value = key(fields[column](row))
        if rule.mode == "contains" and key(rule.text) not in value:
            return False
        if rule.mode == "values" and value not in {key(option) for option in rule.values}:
            return False
    return True


def options(values, query):
    found = {}
    partial = False
    query = key(query)
    for value in values:
        if query not in key(value):
            continue
        if len(value) > OPTION_LENGTH:
            partial = True
        else:
            found.setdefault(key(value), value)
    ordered = [found[code] for code in sorted(found)]
    return {"values": ordered[:OPTION_COUNT], "partial": partial or len(ordered) > OPTION_COUNT}


def conditions(criteria, expressions):
    parts, params = [], []
    for column, rule in criteria.items():
        expression = f"standards_filter_key({expressions[column]})"
        if rule.mode == "contains":
            parts.append(f"instr({expression},?)>0")
            params.append(key(rule.text))
        else:
            parts.append(f"{expression} IN ({','.join('?' for _ in rule.values)})")
            params.extend(map(key, rule.values))
    return parts, params


def setup(db):
    db.create_function("standards_filter_key", 1, key, deterministic=True)


def sql_options(db, expression, source, params, query):
    base = f"SELECT coalesce(CAST({expression} AS TEXT),'') AS value {source}"
    found = db.execute(f"""
        SELECT min(value) FROM ({base}) WHERE instr(standards_filter_key(value),?)>0 AND length(value)<=?
        GROUP BY standards_filter_key(value)
        ORDER BY standards_filter_key(value) LIMIT ?
    """, (*params, key(query), OPTION_LENGTH, OPTION_COUNT + 1))
    result = options((row[0] for row in found), query)
    if not result["partial"]:
        result["partial"] = db.execute(f"SELECT 1 FROM ({base}) WHERE length(value)>? AND instr(standards_filter_key(value),?)>0 LIMIT 1",
                                           (*params, OPTION_LENGTH, key(query))).fetchone() is not None
    return result
