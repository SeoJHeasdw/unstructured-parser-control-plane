"""자동 대조 규칙: Excel 차트에 저장된 표시(차트 캐시)와 차트가 참조하는 셀 값.

- 읽는 증거: 원본 글자의 차트 단위(`SourceUnit.kind == "chart"`, `unit.chart`의 계열별 참조 셀·값·캐시·범주). 결과 Markdown은 읽지 않는다.
- 만드는 발견: `chart_conflict`(높음) — 점 개수, 점의 값, 점의 범주가 캐시와 다를 때. 원본 층은 `xlsx_chart_cache`.
- 덮어쓰거나 억제하는 발견: 없다. 다른 규칙의 발견을 읽지 않는다.
- 판정 근거로 넘기는 것: 계열 상태별 수(`tally`)와 일부만 대조한 계열(`partial`). 판정 이유는 Verifier가 만든다."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
import math
import re

from app.verify_rules import finding


@dataclass
class ChartCheck:
    stats: dict
    findings: list[dict] = field(default_factory=list)
    tally: Counter = field(default_factory=Counter)
    partial: list[str] = field(default_factory=list)


def check_chart(unit) -> ChartCheck:
    stats = {"key": unit.key, "label": unit.label, "page": None, "sheet": unit.sheet, "kind": "chart", "note": unit.note,
             "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0, "numbers_extra": 0, "spots": 0,
             "state": "checked", "result_lines": [], "series": []}
    out = ChartCheck(stats)
    chart = unit.chart or {}
    title = chart.get("title") or unit.label

    def conflict(series, name, message, cell=None, source="", source_hit="", result="", result_hit=""):
        sheet = series.get("sheet")
        entry = finding(unit, "high", "chart_conflict", f"차트 '{title}' 계열 '{name}' " + message + " 어느 값이 보고서·화면에 쓰였는지 원본에서 확인하세요.",
                        ref=f"{sheet}!{cell}" if cell else f"차트 '{title}'", source=source, source_hit=source_hit, result=result,
                        result_hit=result_hit, cell=cell)
        entry["sheet"] = sheet
        entry["source_layer"] = "xlsx_chart_cache"
        out.findings.append(entry)

    for series in chart.get("series", []):
        name = series.get("name") or series.get("formula") or "계열"
        cache = {int(k): v for k, v in (series.get("cache") or {}).items()} if series.get("cache") is not None else None
        cat_cache = {int(k): v for k, v in (series.get("category_cache") or {}).items()}
        cells, values = series.get("cells") or [], series.get("values") or []
        cat_cells = series.get("category_cells") or []
        total = int(series.get("points_total") or len(cells))
        checked = len(cells)
        if series.get("literal") and not cells:
            state = "literal"
        elif not series.get("resolved"):
            state = "unresolved"
        elif cache is None:
            state = "no_cache"
        else:
            state = "match"
            cached_count = series.get("cache_count")
            extra = sorted(index for index in cache if index >= total)
            if (cached_count is not None and cached_count != total) or extra:
                state = "conflict"
                shown = ", ".join(f"{index + 1}번째 {cache[index]}" for index in extra[:5])
                conflict(series, name, f"점 개수가 다릅니다: 참조 셀 {total:,}개, 차트에 저장된 점 {cached_count if cached_count is not None else len(cache):,}개"
                         + (f"(캐시에만 있는 점: {shown})." if extra else "."),
                         source=f"참조 {series.get('formula') or ''} = 셀 {total:,}개", source_hit=f"{total:,}",
                         result=f"차트 캐시 점 {cached_count if cached_count is not None else len(cache):,}개" + (f" · {shown}" if extra else ""),
                         result_hit=str(cache[extra[0]]) if extra else str(cached_count))
            for index, (cell, value) in enumerate(zip(cells, values)):
                cached = cache.get(index)
                cat_cell = cat_cells[index] if index < len(cat_cells) else None
                cat_shown = cat_cache.get(index)
                value_ok = same_value(value, cached)
                category_ok = not cat_cells or not cat_cache or same_category(cat_cell, cat_shown)
                if value_ok and category_ok:
                    continue
                state = "conflict"
                cell_pair = f"({value_text(cat_cell) if cat_cell not in (None, '') else '범주 없음'}, {'빈 칸' if value in (None, '') else value_text(value)})"
                cache_pair = f"({cat_shown if cat_shown not in (None, '') else '범주 없음'}, {'없음' if cached in (None, '') else cached})"
                what = "범주와 값" if not value_ok and not category_ok else "값" if not value_ok else "범주"
                conflict(series, name, f"{index + 1}번째 점의 {what}이(가) 다릅니다: 원본 셀 {series['sheet']}!{cell} {cell_pair} ↔ 차트에 저장된 표시 {cache_pair}.",
                         cell=cell, source=f"셀 {series['sheet']}!{cell} (범주, 값) = {cell_pair}",
                         source_hit=value_text(value) if not value_ok else value_text(cat_cell),
                         result=f"차트 '{title}' 저장된 표시 (범주, 값) = {cache_pair}",
                         result_hit=str(cached) if not value_ok else str(cat_shown))
            if state == "match" and checked < total:
                state = "partial"
        if state in ("partial", "conflict") and checked < total:
            out.partial.append(f"'{title}'·'{name}' {checked:,}/{total:,}")
        out.tally[state] += 1
        stats["series"].append({"name": name, "state": state, "sheet": series.get("sheet"), "points": total, "checked": checked})
    states = {item["state"] for item in stats["series"]}
    stats["state"] = ("conflict" if "conflict" in states else "unverified" if states & {"no_cache", "unresolved"}
                      else "partial" if "partial" in states else "checked") if states else "empty"
    stats["spots"] = len(out.findings)
    return out


def value_text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def same_category(cell, cached) -> bool:
    """날짜 범주는 차트 캐시에 Excel 날짜 일련번호(1900 체계)로 저장될 수 있다."""
    if cached in (None, "") or cell in (None, ""):
        return (cached in (None, "")) == (cell in (None, ""))
    if isinstance(cell, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+)?", cell):
        try:
            serial = float(cached)
            return (date(1899, 12, 30) + timedelta(days=int(serial))).isoformat() == cell[:10]
        except (TypeError, ValueError, OverflowError):
            return str(cached).strip()[:10] == cell[:10]
    return same_value(cell, cached)


def same_value(cell, cached) -> bool:
    """차트 캐시는 보통 전체 자릿수로 저장된다."""
    if cached in (None, ""):
        return cell in (None, "")
    if cell in (None, ""):
        return False
    try:
        return math.isclose(float(cell), float(cached), rel_tol=1e-9, abs_tol=1e-12)
    except (TypeError, ValueError):
        return str(cell).strip() == str(cached).strip()
