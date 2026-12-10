"""원본 보기의 조건부 서식(보기 전용): 규칙을 저장된 칸 값으로 계산해 덧칠 서식·색조·데이터 막대·아이콘을 칸마다 정한다.

규칙 우선순위(priority 작은 것이 먼저)대로 보고, 같은 속성은 먼저 맞은 규칙이 이긴다. '조건이 참이면 중지'(stopIfTrue)를 따른다.
Excel 2010 확장(x14)의 데이터 막대 모양(단색·테두리·음수 색·축)과 x14만 있는 규칙도 읽는다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
import math
import xml.etree.ElementTree as ET

from app.format_readers.ooxml import q
from app.xlsx_formula import BLANK, Context, Unsupported, XlError, compare, compile_formula, date_of, evaluate
from app.xlsx_layout import range_ref
from app.xlsx_view import Palette, _local, dxf_look

X14 = "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main"
XM = "http://schemas.microsoft.com/office/excel/2006/main"
Box = tuple[int, int, int, int]
MAX_CELLS = 200_000   # 한 규칙이 통계를 내려고 읽는 칸 수 상한
_ICON_COUNT = {"3": 3, "4": 4, "5": 5}


@dataclass
class Rule:
    kind: str
    priority: int
    ranges: list[Box]
    stop: bool = False
    dxf: dict | None = None
    operator: str | None = None
    formulas: list[str] = field(default_factory=list)
    attrs: dict = field(default_factory=dict)
    scale: list[tuple[dict, str]] = field(default_factory=list)       # (기준점, 색)
    bar: dict | None = None
    icons: dict | None = None
    uid: str | None = None


def _boxes(sqref: str) -> list[Box]:
    return [box for part in (sqref or "").split() if (box := range_ref(part.replace("$", "")))]


def _cfvo(node: ET.Element) -> dict:
    formula = node.find(f"{{{XM}}}f")
    return {"type": node.get("type", "min"), "val": formula.text if formula is not None else node.get("val"),
            "gte": node.get("gte", "1") not in ("0", "false")}


def _color(node: ET.Element | None, palette: Palette) -> str | None:
    return palette.attrs(node) if node is not None else None


def _rule(node: ET.Element, ranges: list[Box], dxfs: list[dict], palette: Palette) -> Rule | None:
    ns = node.tag[:-len("cfRule")]
    kind = node.get("type", "")
    rule = Rule(kind=kind, priority=int(node.get("priority", "0") or 0), ranges=ranges, stop=node.get("stopIfTrue") in ("1", "true"),
                operator=node.get("operator"), attrs=dict(node.attrib), uid=node.get("id"))
    dxf_id = node.get("dxfId")
    if dxf_id is not None and dxf_id.isdigit() and int(dxf_id) < len(dxfs):
        rule.dxf = dxfs[int(dxf_id)]
    inline = node.find(f"{{{X14}}}dxf")
    if inline is not None:
        rule.dxf = dxf_look(inline, palette)
    rule.formulas = [item.text or "" for item in node if _local(item.tag) == "f" or item.tag == f"{ns}formula" or _local(item.tag) == "formula"]
    scale = node.find(f"{ns}colorScale")
    if scale is not None:
        points = [_cfvo(item) for item in scale if _local(item.tag) == "cfvo"]
        colors = [_color(item, palette) or "#FFFFFF" for item in scale if _local(item.tag) == "color"]
        rule.scale = list(zip(points, colors))
    bar = node.find(f"{ns}dataBar")
    if bar is not None:
        points = [_cfvo(item) for item in bar if _local(item.tag) == "cfvo"]
        rule.bar = {"min": points[0] if points else {"type": "min"}, "max": points[1] if len(points) > 1 else {"type": "max"},
                    "color": _color(bar.find(f"{ns}color") if bar.find(f"{ns}color") is not None else bar.find(f"{{{X14}}}fillColor"), palette) or "#638EC6",
                    "min_length": float(bar.get("minLength", "10")), "max_length": float(bar.get("maxLength", "90")),
                    "show_value": bar.get("showValue", "1") not in ("0", "false"), "gradient": True, "border": None,
                    "negative": "#FF0000", "negative_border": None, "axis": "automatic", "axis_color": "#000000", "direction": "context"}
        if ns == f"{{{X14}}}":
            _x14_bar(rule.bar, bar, palette)
    icons = node.find(f"{ns}iconSet")
    if icons is not None:
        points = [_cfvo(item) for item in icons if _local(item.tag) == "cfvo"]
        custom = [(item.get("iconSet", ""), int(item.get("iconId", "0") or 0)) for item in icons if _local(item.tag) == "cfIcon"]
        rule.icons = {"set": icons.get("iconSet", "3TrafficLights1"), "points": points, "reverse": icons.get("reverse") in ("1", "true"),
                      "show_value": icons.get("showValue", "1") not in ("0", "false"), "custom": custom or None}
    return rule


def _x14_bar(bar: dict, node: ET.Element, palette: Palette) -> None:
    bar["x14"] = True
    bar["min_length"] = float(node.get("minLength", "10"))
    bar["max_length"] = float(node.get("maxLength", "90"))
    bar["gradient"] = node.get("gradient", "1") not in ("0", "false")
    bar["direction"] = node.get("direction", "context")
    bar["axis"] = node.get("axisPosition", "automatic")
    if node.get("border") in ("1", "true"):
        bar["border"] = _color(node.find(f"{{{X14}}}borderColor"), palette) or bar["color"]
    negative = _color(node.find(f"{{{X14}}}negativeFillColor"), palette)
    if node.get("negativeBarColorSameAsPositive") in ("1", "true"):
        negative = bar["color"]
    bar["negative"] = negative or "#FF0000"
    if bar["border"]:
        bar["negative_border"] = bar["border"] if node.get("negativeBarBorderColorSameAsPositive", "1") not in ("0", "false") \
            else _color(node.find(f"{{{X14}}}negativeBorderColor"), palette)
    bar["axis_color"] = _color(node.find(f"{{{X14}}}axisColor"), palette) or "#000000"
    points = [_cfvo(item) for item in node if _local(item.tag) == "cfvo"]
    if points:
        bar["min"], bar["max"] = points[0], points[-1]


def read_rules(blocks: list[ET.Element], ext: ET.Element | None, dxfs: list[dict], palette: Palette) -> list[Rule]:
    rules: list[Rule] = []
    by_id: dict[str, Rule] = {}
    for block in blocks:
        ranges = _boxes(block.get("sqref", ""))
        for node in block:
            if _local(node.tag) != "cfRule":
                continue
            rule = _rule(node, ranges, dxfs, palette)
            if rule is None:
                continue
            link = node.find(f".//{{{X14}}}id")
            if link is not None and link.text:
                by_id[link.text] = rule
            rules.append(rule)
    for block in ext.iter(f"{{{X14}}}conditionalFormatting") if ext is not None else ():
        sqref = block.find(f"{{{XM}}}sqref")
        ranges = _boxes(sqref.text if sqref is not None else "")
        for node in block.findall(f"{{{X14}}}cfRule"):
            linked = by_id.get(node.get("id") or "")
            bar = node.find(f"{{{X14}}}dataBar")
            if linked is not None and linked.bar is not None and bar is not None:
                _x14_bar(linked.bar, bar, palette)
                continue
            if linked is not None:
                continue
            rule = _rule(node, ranges, dxfs, palette)
            if rule is not None:
                rules.append(rule)
    rules.sort(key=lambda rule: rule.priority)
    return rules


# ---------------------------------------------------------------- 계산

def _numeric(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _cells(rule: Rule, extent: tuple[int, int]):
    count = 0
    for top, left, bottom, right in rule.ranges:
        for row in range(top, min(bottom, extent[0]) + 1):
            for col in range(left, min(right, extent[1]) + 1):
                count += 1
                if count > MAX_CELLS:
                    return
                yield row, col


def _percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    position = (len(ordered) - 1) * max(0.0, min(1.0, share))
    low = math.floor(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


class Evaluator:
    def __init__(self, sheet: str, read, extent, today: date):
        self.sheet, self.read, self.extent = sheet, read, extent
        self.today = float((today - date(1899, 12, 30)).days)
        self._stats: dict[int, dict] = {}

    def context(self, rule: Rule, row: int, col: int) -> Context:
        origin = (rule.ranges[0][0], rule.ranges[0][1]) if rule.ranges else (row, col)
        return Context(self.sheet, origin, (row, col), self.read, self.extent, self.today)

    def formula(self, rule: Rule, index: int, row: int, col: int):
        if index >= len(rule.formulas):
            return BLANK
        node = compile_formula(rule.formulas[index])
        if node is None:
            raise Unsupported(rule.formulas[index])
        return evaluate(node, self.context(rule, row, col))

    def numbers(self, rule: Rule) -> list[float]:
        stats = self._stats.setdefault(id(rule), {})
        if "numbers" not in stats:
            stats["numbers"] = [float(value) for row, col in _cells(rule, self.extent(self.sheet))
                                if _numeric(value := self.read(self.sheet, row, col))]
        return stats["numbers"]

    def threshold(self, rule: Rule, point: dict, row: int, col: int) -> float | None:
        numbers = self.numbers(rule)
        kind, raw = point.get("type", "min"), point.get("val")
        if not numbers and kind not in ("num", "formula"):
            return None
        if kind in ("min", "autoMin"):
            return min(numbers) if kind == "min" else min(0.0, min(numbers))
        if kind in ("max", "autoMax"):
            return max(numbers) if kind == "max" else max(0.0, max(numbers))
        value = self._value(rule, raw, row, col)
        if value is None:
            return None
        if kind == "percent":
            low, high = min(numbers), max(numbers)
            return low + (high - low) * value / 100
        if kind == "percentile":
            return _percentile(numbers, value / 100)
        return value

    def _value(self, rule: Rule, raw, row: int, col: int) -> float | None:
        if raw is None:
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            node = compile_formula(str(raw))
            if node is None:
                return None
            origin = rule.ranges[0][:2] if rule.ranges else (row, col)
            result = evaluate(node, Context(self.sheet, origin, origin, self.read, self.extent, self.today))
            return float(result) if _numeric(result) else None

    # ---- 맞는지
    def matches(self, rule: Rule, row: int, col: int, value) -> bool:
        kind = rule.kind
        if kind == "cellIs":
            if isinstance(value, XlError):
                return False
            first = self.formula(rule, 0, row, col)
            if isinstance(first, XlError):
                return False
            if rule.operator in ("between", "notBetween"):
                second = self.formula(rule, 1, row, col)
                if isinstance(second, XlError):
                    return False
                low, high = (first, second) if compare(first, second) <= 0 else (second, first)
                inside = compare(value, low) >= 0 and compare(value, high) <= 0
                return inside if rule.operator == "between" else not inside
            order = compare(value, first)
            return {"equal": order == 0, "notEqual": order != 0, "greaterThan": order > 0, "lessThan": order < 0,
                    "greaterThanOrEqual": order >= 0, "lessThanOrEqual": order <= 0}.get(rule.operator or "", False)
        if kind in ("expression", "containsText", "notContainsText", "beginsWith", "endsWith", "containsBlanks", "notContainsBlanks",
                    "containsErrors", "notContainsErrors", "timePeriod") and rule.formulas:
            result = self.formula(rule, 0, row, col)
            if isinstance(result, XlError):
                return False
            if isinstance(result, bool):
                return result
            if _numeric(result):
                return result != 0
            return isinstance(result, str) and result.upper() == "TRUE"
        return self._attribute_rule(rule, row, col, value)

    def _attribute_rule(self, rule: Rule, row: int, col: int, value) -> bool:
        kind, attrs = rule.kind, rule.attrs
        text = "" if value is BLANK else ("TRUE" if value is True else "FALSE" if value is False else
                                         (str(int(value)) if _numeric(value) and float(value).is_integer() else str(value)))
        needle = (attrs.get("text") or "").lower()
        if kind == "containsText":
            return needle in text.lower()
        if kind == "notContainsText":
            return needle not in text.lower()
        if kind == "beginsWith":
            return text.lower().startswith(needle)
        if kind == "endsWith":
            return text.lower().endswith(needle)
        if kind == "containsBlanks":
            return not text.strip()
        if kind == "notContainsBlanks":
            return bool(text.strip())
        if kind == "containsErrors":
            return isinstance(value, XlError)
        if kind == "notContainsErrors":
            return not isinstance(value, XlError)
        if kind == "timePeriod":
            return _numeric(value) and _in_period(attrs.get("timePeriod", ""), date_of(float(value)), date_of(self.today))
        if kind == "top10":
            if not _numeric(value):
                return False
            numbers = sorted(self.numbers(rule), reverse=attrs.get("bottom") not in ("1", "true"))
            rank = int(attrs.get("rank", "10") or 10)
            if attrs.get("percent") in ("1", "true"):
                rank = max(1, int(len(numbers) * rank / 100))
            if not numbers:
                return False
            edge = numbers[min(rank, len(numbers)) - 1]
            return value >= edge if attrs.get("bottom") not in ("1", "true") else value <= edge
        if kind == "aboveAverage":
            if not _numeric(value):
                return False
            numbers = self.numbers(rule)
            if not numbers:
                return False
            mean = sum(numbers) / len(numbers)
            spread = int(attrs.get("stdDev", "0") or 0)
            if spread:
                deviation = math.sqrt(sum((n - mean) ** 2 for n in numbers) / len(numbers))
                mean = mean + spread * deviation if attrs.get("aboveAverage", "1") not in ("0", "false") else mean - spread * deviation
            above = attrs.get("aboveAverage", "1") not in ("0", "false")
            equal = attrs.get("equalAverage") in ("1", "true")
            return (value > mean or (equal and value == mean)) if above else (value < mean or (equal and value == mean))
        if kind in ("duplicateValues", "uniqueValues"):
            if value is BLANK:
                return False
            counts = self._stats.setdefault(id(rule), {}).get("counts")
            if counts is None:
                counts = {}
                for r, c in _cells(rule, self.extent(self.sheet)):
                    item = self.read(self.sheet, r, c)
                    if item is not BLANK:
                        key = _key(item)
                        counts[key] = counts.get(key, 0) + 1
                self._stats[id(rule)]["counts"] = counts
            repeated = counts.get(_key(value), 0) > 1
            return repeated if kind == "duplicateValues" else not repeated
        return False

    # ---- 색조·막대·아이콘
    def scale_color(self, rule: Rule, row: int, col: int, value) -> str | None:
        if not _numeric(value) or len(rule.scale) < 2:
            return None
        stops = [(self.threshold(rule, point, row, col), color) for point, color in rule.scale]
        if any(level is None for level, _ in stops):
            return None
        value = float(value)
        if value <= stops[0][0]:
            return stops[0][1]
        for (low, low_color), (high, high_color) in zip(stops, stops[1:]):
            if value <= high:
                share = 0.0 if high == low else (value - low) / (high - low)
                return _mix(low_color, high_color, share)
        return stops[-1][1]

    def data_bar(self, rule: Rule, row: int, col: int, value) -> dict | None:
        """막대 자리(칸 폭에 대한 비율). Excel 2010 확장 막대는 음수가 있으면 축에서 양쪽으로, 아니면 왼쪽부터 짧게·길게."""
        bar = rule.bar
        if not bar or not _numeric(value):
            return None
        low, high = self.threshold(rule, bar["min"], row, col), self.threshold(rule, bar["max"], row, col)
        if low is None or high is None:
            return None
        value = float(value)
        minimum, maximum = bar["min_length"] / 100, bar["max_length"] / 100
        entry: dict = {}
        if bar.get("x14") and bar["axis"] != "none" and (bar["axis"] == "middle" or low < 0):
            if bar["axis"] == "middle":
                axis, reach = 0.5, max(abs(low), abs(high)) or 1.0
                positive_reach = negative_reach = reach
            else:
                span = (max(high, 0) - min(low, 0)) or 1.0
                axis = -min(low, 0) / span
                positive_reach, negative_reach = max(high, 0) or 1.0, -min(low, 0) or 1.0
            if value >= 0:
                start, end = axis, axis + (1 - axis) * min(1.0, value / positive_reach)
            else:
                start, end = axis - axis * min(1.0, -value / negative_reach), axis
            entry.update({"axis": round(axis, 4), "axis_color": bar["axis_color"]})
        else:
            share = 0.0 if high == low else max(0.0, min(1.0, (value - low) / (high - low)))
            start, end = 0.0, minimum + (maximum - minimum) * share
        negative = value < 0 and bar.get("x14")
        entry.update({"start": round(start, 4), "end": round(end, 4), "color": bar["negative"] if negative else bar["color"],
                      "gradient": bar["gradient"], "border": bar["negative_border"] if negative else bar["border"],
                      "show_value": bar["show_value"], "rtl": bar["direction"] == "rightToLeft"})
        return entry

    def icon(self, rule: Rule, row: int, col: int, value) -> dict | None:
        icons = rule.icons
        if not icons or not _numeric(value) or icons["set"] == "NoIcons":
            return None
        points = icons["points"]
        value = float(value)
        index = 0
        for position, point in enumerate(points[1:], start=1):
            level = self.threshold(rule, point, row, col)
            if level is None:
                return None
            if value > level or (point["gte"] and value == level):
                index = position
        count = len(points) or _ICON_COUNT.get(icons["set"][:1], 3)
        if icons["reverse"]:
            index = count - 1 - index
        if icons["custom"] and index < len(icons["custom"]):
            name, number = icons["custom"][index]
            if name == "NoIcons":
                return {"show_value": icons["show_value"]}
            return {"set": name, "index": number, "show_value": icons["show_value"]}
        return {"set": icons["set"], "index": index, "show_value": icons["show_value"]}


def _key(value):
    if isinstance(value, str):
        return ("s", value.lower())
    if isinstance(value, bool):
        return ("b", value)
    if _numeric(value):
        return ("n", float(value))
    return ("o", str(value))


def _mix(a: str, b: str, share: float) -> str:
    x, y = (tuple(int(color[i:i + 2], 16) for i in (1, 3, 5)) for color in (a, b))
    return "#" + "".join(f"{round(p + (q_ - p) * share):02X}" for p, q_ in zip(x, y))


def _in_period(period: str, day: date, today: date) -> bool:
    start_week = today - timedelta(days=(today.weekday() + 1) % 7)  # Excel 주는 일요일부터
    month = (today.year, today.month)
    previous = (today.year - (today.month == 1), 12 if today.month == 1 else today.month - 1)
    following = (today.year + (today.month == 12), 1 if today.month == 12 else today.month + 1)
    return {
        "today": day == today, "yesterday": day == today - timedelta(days=1), "tomorrow": day == today + timedelta(days=1),
        "last7Days": today - timedelta(days=6) <= day <= today,
        "thisWeek": start_week <= day < start_week + timedelta(days=7),
        "lastWeek": start_week - timedelta(days=7) <= day < start_week,
        "nextWeek": start_week + timedelta(days=7) <= day < start_week + timedelta(days=14),
        "thisMonth": (day.year, day.month) == month, "lastMonth": (day.year, day.month) == previous,
        "nextMonth": (day.year, day.month) == following,
    }.get(period, False)


_DXF_KEYS = ("bold", "italic", "underline", "strike", "color", "fill", "format")


def apply(rules: list[Rule], cells, read, sheet: str, extent, today: date) -> dict[tuple[int, int], dict]:
    """{(행, 열): {'look': 덧칠 서식, 'bar': 막대, 'icon': 아이콘}}. cells: 그릴 칸 (행, 열) 목록."""
    evaluator = Evaluator(sheet, read, extent, today)
    wanted = set(cells)
    out: dict[tuple[int, int], dict] = {}
    targets: dict[int, list[tuple[int, int]]] = {}
    for rule in rules:
        found = []
        for top, left, bottom, right in rule.ranges:
            if len(wanted) < (bottom - top + 1) * (right - left + 1):
                found += [(row, col) for row, col in wanted if top <= row <= bottom and left <= col <= right]
            else:
                found += [(row, col) for row in range(top, bottom + 1) for col in range(left, right + 1) if (row, col) in wanted]
        targets[id(rule)] = found
    stopped: set[tuple[int, int]] = set()
    for rule in rules:
        for row, col in targets[id(rule)]:
            if (row, col) in stopped:
                continue
            value = read(sheet, row, col)
            try:
                entry = out.setdefault((row, col), {})
                if rule.kind == "colorScale":
                    color = evaluator.scale_color(rule, row, col, value)
                    if color and "fill" not in entry.setdefault("look", {}):
                        entry["look"]["fill"] = color
                    continue
                if rule.kind == "dataBar":
                    bar = evaluator.data_bar(rule, row, col, value)
                    if bar and "bar" not in entry:
                        entry["bar"] = bar
                    continue
                if rule.kind == "iconSet":
                    icon = evaluator.icon(rule, row, col, value)
                    if icon and "icon" not in entry:
                        entry["icon"] = icon
                    continue
                if not evaluator.matches(rule, row, col, value):
                    continue
            except (Unsupported, RecursionError, ValueError, OverflowError, ArithmeticError, IndexError):
                continue
            look = entry.setdefault("look", {})
            for key in _DXF_KEYS:
                if rule.dxf and key in rule.dxf and key not in look:
                    look[key] = rule.dxf[key]
            for side, edge in (rule.dxf or {}).get("border", {}).items():
                look.setdefault("border", {}).setdefault(side, edge)
            if rule.stop:
                stopped.add((row, col))
    return {place: entry for place, entry in out.items() if entry.get("look") or entry.get("bar") or entry.get("icon")}
