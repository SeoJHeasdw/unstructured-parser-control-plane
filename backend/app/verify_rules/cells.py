"""자동 대조 규칙: XLSX·XLSM 시트와 칸으로 읽은 CSV의 칸 값(원본 → 결과)과 시트 영역의 결과에만 있는 줄·칸(결과 → 원본).

- 읽는 증거: 원본 글자의 행별 칸(`SourceLine.cells`: 주소·값·다른 표기, 시트 행 번호, 결과에서 뺀 숨긴 열), 결과 줄과 표 칸, 결과 위치
  기록의 시트 행 → 결과 줄(`ResultView.rows`)과 단위 영역, 결과 끝 보충 추출, 같은 통합문서의 차트(계열 이름·범주·값·캐시, 차트 데이터 표 대조용).
- 만드는 발견: `cell_changed`·`cell_missing`(칸마다, 숫자·판정어·부정하는 말이면 높음), `cell_moved`(같은 행 다른 칸. 두 값이 서로 바뀌었거나 일부 칸만
  옮겨 갔으면 칸 값과 같은 기준, 행 전체가 같은 만큼 밀렸으면 낮음), `cell_added`(원본에서 빈 칸인데 결과 값이 있음, 숫자·판정어면 높음), 시트 영역에서
  원본 행과 맞추지 않은 줄 중 `chart_table`(높음: 차트 데이터 표 값이 원본 차트와 다름)과 `added`(원본 셀·차트 값으로 설명되지 않거나 원본보다 많이 나오는 줄·행).
  제자리에 있는 옆 칸의 값은 이 칸 값의 근거로 쓰지 않는다(반복 측정값 '99.2 | 99.2'에서 하나만 바뀐 것을 넘기지 않게).
- 덮어쓰거나 억제하는 발견: 다른 규칙의 발견은 읽지 않는다. 숨긴 시트가 결과에 거의 없으면(맞춘 글자 50% 미만) 이 단위의 후보를 모두 버리고
  `hidden`으로 알린다(파서가 숨긴 시트를 넣지 않은 것).
- 판정 근거로 넘기는 것: 숨겨서 결과에 없는 단위(`hidden`). 판정 이유는 Verifier가 만든다."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import html
import re

from app.verify_rules import UnitCheck
from app.verify_rules.chart import same_value, value_text
from app.verify_rules.normalize import (CHART_KIND, CONSOLE_LABEL, HEADING, IMAGE_MARK, PICTURE_PLACE, SEPARATOR,
                                        cell_texts as split_cell_texts, cells as split_cells, clip, compact, holds, join_values, unlayered,
                                        value_key)
from app.verify_rules.severity import sensitive, weighty_change
from app.xlsx_controls import column_letters

_COLUMN = re.compile(r"([A-Z]{1,3})\d+")
_CSV_COLUMN = re.compile(r"(\d+)열")
_PICTURE_ADDRESS = re.compile(r"\[그림\s+([A-Z]{1,3})([1-9]\d{0,6})\]")


def _choices(cell: dict) -> list[str]:
    """칸의 값과 다른 표기. 결과 칸처럼 글자로 적힌 '&nbsp;'는 푼다."""
    return [value_key(html.unescape(text)) for text in (cell["value"], *cell.get("alts", [])) if compact(html.unescape(text))]


def _appended(cell: str, choices: list[str], row_values: str) -> bool:
    """결과 칸이 원본 값을 담고 원본에 없는 글이 더 붙었는지(같은 행 다른 칸 값이 합쳐진 것은 아님)."""
    for choice in sorted((c for c in choices if c), key=len, reverse=True):
        at = cell.find(choice)
        if at < 0:
            continue
        rest = cell[:at] + cell[at + len(choice):]
        others = row_values.replace(choices[0], "", 1)
        return bool(rest) and rest not in others
    return False


def _column_index(cell: str) -> int:
    match = _COLUMN.fullmatch(cell)
    if not match:
        return 0
    number = 0
    for ch in match.group(1):
        number = number * 26 + ord(ch) - 64
    return number


def _csv_column(cell: str) -> int:
    match = _CSV_COLUMN.search(cell)
    return int(match.group(1)) if match else 0


@dataclass
class CellCheck(UnitCheck):
    hidden: bool = False   # 숨긴 단위가 결과에 없어 후보를 버렸다


class CellRule:
    """문서 하나의 칸 대조. 시트별 결과 줄·시트 이름·차트·원본 칸 격자는 문서마다 한 번만 센다(1,000시트 통합문서)."""

    def __init__(self, view, source, fmt: str):
        self.view, self.source, self.fmt = view, source, fmt
        self._sheet_lines: dict[str, set[int]] | None = None
        self._sheet_names: set[str] = set()
        self._placed: dict[int, tuple[int, int]] = {}      # 결과 표 줄 → (시트 행, 시작 열)
        self._charts: dict[str, list[dict]] = {}
        self._grid_index: dict[int, dict] = {}

    def check(self, unit, index, located: bool) -> CellCheck:
        """index·located: 이 단위의 결과 줄 색인과 위치 기록 여부(Verifier가 정한다)."""
        stats = {"key": unit.key, "label": unit.label, "page": unit.page, "sheet": unit.sheet, "kind": unit.kind,
                 "note": unit.note, "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0,
                 "numbers_extra": 0, "spots": 0, "state": "checked", "result_lines": []}
        out = CellCheck(stats)
        if not unit.lines:
            stats["state"] = "hidden" if unit.kind == "hidden" else "empty"
            return out
        unit_lines = self.view.regions.get(unit.key, []) if located else []
        if unit_lines:
            stats["result_lines"] = [unit_lines[0], unit_lines[-1]]
        table_lines = [n for n in index.numbers if self.view.raw[n - 1].lstrip().startswith("|") and not SEPARATOR.match(self.view.raw[n - 1])]
        by_order = self.fmt == "CSV"
        total = matched = row_spots = 0
        last_line = None
        mapped_targets: set[int] = set()
        grid: dict[tuple[int, int], list[str]] = {}
        for line in unit.lines if unit.sheet else ():
            for cell in (line.cells or []) if line.row else ():  # 셀 메모는 칸의 값과 주소가 같다: 둘 다 둔다
                grid.setdefault((line.row, _column_index(cell["cell"])), []).extend(
                    _choices(cell))
        for line in unit.lines:
            cells = line.cells or []
            options = [_choices(cell) for cell in cells]
            size = sum(len(compact(cell["value"])) for cell in cells)
            total += size
            target, start_column, span = None, 1, 0
            if unit.sheet and self.view.rows.get((unit.sheet, line.row)):
                target, start_column, span = self.view.rows[(unit.sheet, line.row)][0]
            elif by_order and line.row and line.row <= len(table_lines):
                target = table_lines[line.row - 1]
            elif not unit.sheet or not located:
                target = self._best_row(table_lines, options)
            if target is None:
                target = self._best_row(table_lines, options)
            result_cells = split_cells(self.view.raw[target - 1]) if target else []
            result_texts = split_cell_texts(self.view.raw[target - 1]) if target else []
            # 원본 칸 하나만 나타낸 표 밖 줄(예: '체크박스 F9: ☑ 확인'): 짧은 값도 그 줄 안에 있으면 맞다
            single = bool(target) and span == 1 and not self.view.raw[target - 1].lstrip().startswith("|")
            # 같은 시트 행이 결과에서 여러 줄로 나뉜 경우(표 머리글과 따로 떨어진 병합 칸 글 등): 다른 줄도 그 행이다.
            alternates = [(split_cells(self.view.raw[t - 1]), sp == 1 and not self.view.raw[t - 1].lstrip().startswith("|"), start, sp)
                          for t, start, sp in (self.view.rows.get((unit.sheet, line.row)) or [])[1:]] if unit.sheet and located else []
            missing, shifted = [], []
            positions = [self._position(unit, cell, start_column) for cell in cells]
            in_place = {at for at, choices in zip(positions, options) if 0 <= at < len(result_cells) and result_cells[at] in choices}
            used = set(in_place)  # 원본 칸과 맞춘 결과 칸 위치
            loose = [value for k, value in enumerate(result_cells) if k not in in_place]  # 제 원본 칸으로 설명되지 않은 값
            row_values = "".join(choices[0] for choices in options if choices)
            for cell, choices, position in zip(cells, options, positions):
                if not choices:
                    continue
                column = _column_index(cell["cell"])
                beside = next((alt_cells for alt_cells, _, start, sp in alternates if start <= column < start + sp), None) if not start_column <= column < start_column + span else None
                if beside is not None and any(choice in beside for choice in choices):
                    matched += len(compact(cell["value"]))      # 같은 시트 행의 옆 표에 있는 칸
                    continue
                if alternates and not (result_cells and any(choice in result_cells for choice in choices)) and any(
                        any(choice in alt_cells for choice in choices)
                        or any(choice and choice in "".join(alt_cells) for choice in choices if len(choice) >= 4 or alt_single)
                        for alt_cells, alt_single, _, _ in alternates):
                    matched += len(compact(cell["value"]))
                    continue
                here = result_cells[position] if 0 <= position < len(result_cells) else ""
                if position in in_place:
                    matched += len(compact(cell["value"]))
                elif any(choice in loose for choice in choices):
                    matched += len(compact(cell["value"]))
                    found = [k for k, value in enumerate(result_cells) if value in choices and k not in in_place]
                    used.update(found)
                    if unit.sheet and target and located and self.view.raw[target - 1].lstrip().startswith("|"):  # 표 위 문단으로 옮긴 줄에는 열이 없다
                        shifted.append((cell, result_texts[position] if here else "", found[0] - position))
                elif here and PICTURE_PLACE.search(result_texts[position]) and any(choice and choice in here for choice in choices):
                    matched += len(compact(cell["value"]))
                    used.add(position)
                elif here and not single and _appended(here, choices, row_values):
                    missing.append((cell, result_texts[position]))  # 제자리 칸에 원본 값 + 원본에 없는 글('온습도계' → '온습도계37.4', '1.25bar' → '1.25mbar')
                    used.add(position)
                elif any(holds(join_values([value for k, value in enumerate(result_cells) if k not in in_place and (not here or abs(k - position) <= 1)]), choice)
                         for choice in choices if len(choice) >= 4 or single):
                    matched += len(compact(cell["value"]))  # 칸이 합쳐졌거나 줄바꿈이 다르다(제자리 칸 앞뒤에서만: 다른 칸의 같은 글로 넘어가지 않게)
                elif len(choices[0]) >= 4 and choices[0] in self.view.supplement_text:
                    matched += len(compact(cell["value"]))
                else:
                    produced = result_texts[position] if 0 <= position < len(result_cells) and result_cells[position] else ""
                    missing.append((cell, produced))
            if target:
                last_line = target
            added = self._added_cells(unit, line.row, result_cells, result_texts, used, start_column, grid) \
                if unit.sheet and located and target and not single and self.view.rows.get((unit.sheet, line.row)) else []
            if added:
                mapped_targets.add(target)
                self._added_spot(out, unit, line, target, added)
                row_spots += 1
            if target:
                mapped_targets.add(target)
            if not missing and not shifted:
                continue
            row_spots += 1
            line_no = target or last_line
            for cell, produced in missing:
                ref = f"{unit.sheet}!{cell['cell']}" if unit.sheet else f"{line.ref} {cell['cell'].split()[-1]}"
                message = (f"{unit.label} {line.ref}: 원본 칸 {cell['cell']} '{clip(cell['value'], 0, 40)}'"
                           + (f"이(가) 결과의 같은 칸에서 '{clip(produced, 0, 40)}'(으)로 다릅니다." if produced else "이(가) 결과의 같은 행에 없습니다."))
                out.add(unit, "high" if weighty_change(cell["value"], produced) else "medium", "cell_changed" if produced else "cell_missing", message,
                        ref=ref, line=line_no, source=clip(line.text), source_hit=cell["value"], result=self.view.text_at(line_no),
                        result_hit=produced or "", cell=cell["cell"] if unit.sheet else None)
            if shifted:
                shown = shifted[:4]
                names = ", ".join(f"{cell['cell']} '{clip(cell['value'], 0, 40)}'" + (f"(그 칸에는 '{clip(other, 0, 40)}')" if other else "")
                                  for cell, other, _ in shown)
                # 행 전체가 같은 만큼 밀렸으면 표의 시작 열 기록이 어긋난 것이고, 일부 칸만 옮겨 갔으면 값이 다른 열에 놓인 것이다.
                whole_row = not in_place and len({offset for _, _, offset in shifted}) == 1
                severity = "low" if whole_row else "high" if any(weighty_change(cell["value"], other) for cell, other, _ in shifted) else "medium"
                more = f" 외 {len(shifted) - len(shown)}칸" if len(shifted) > len(shown) else ""
                ref = f"{unit.sheet}!{shown[0][0]['cell']}" if unit.sheet else f"{line.ref} {shown[0][0]['cell'].split()[-1]}"
                out.add(unit, severity, "cell_moved", f"{unit.label} {line.ref}: 원본 칸 {names}{more}이(가) 결과의 같은 행 다른 칸에 있습니다({'값이 서로 바뀌었는지' if any(other for _, other, _ in shifted) and not whole_row else '열 밀림'} 확인).",
                        ref=ref, line=line_no, source=clip(line.text), source_hit=shown[0][0]["value"], result=self.view.text_at(line_no),
                        cell=shown[0][0]["cell"] if unit.sheet else None)
        if unit.kind == "hidden" and total and matched / total < 0.5:
            out.findings.clear()
            out.hidden = True
            stats.update(source_chars=total, matched_chars=matched, coverage=round(matched / total, 4), state="hidden")
            return out
        if unit.sheet and located and unit.kind != "hidden":
            self._sheet_extras(out, unit, unit_lines, mapped_targets, grid)
        stats["source_chars"], stats["matched_chars"] = total, matched
        stats["coverage"] = round(matched / total, 4) if total else None
        stats["spots"] = len(out.findings)
        return out

    @staticmethod
    def _position(unit, cell: dict, start_column: int) -> int:
        """원본 칸이 결과 행에서 놓일 칸 위치(0부터). 결과에서 뺀 숨긴 열만큼 앞당겨진다."""
        if not unit.sheet:
            return _csv_column(cell["cell"]) - 1
        column = _column_index(cell["cell"])
        return column - start_column - sum(1 for skipped in unit.skipped_cols if start_column <= skipped < column)

    def _added_cells(self, unit, row: int, result_cells: list[str], result_texts: list[str], used: set[int],
                     start_column: int, grid: dict) -> list[tuple[str, str, str]]:
        """원본 행에서 빈 칸인데 결과 칸에 값이 있는 곳: (칸 주소, 결과 값, 결과 칸 글). 세로 병합(위 칸 값 반복)과 같은 행의 다른 원본 값은 뺀다."""
        out = []
        by_row = self._grid_rows(grid)
        column, skipped = start_column, set(unit.skipped_cols)
        for k, value in enumerate(result_cells):
            while column in skipped:
                column += 1
            here, column = column, column + 1
            if not value or k in used or grid.get((row, here)) or PICTURE_PLACE.match(result_texts[k]):
                continue
            if any(value in choices for column_, choices in by_row.get(row, ())):
                continue  # 같은 행 다른 칸의 값(열 밀림은 다른 지점이 짚는다)
            above = next((grid[(r, here)] for r in range(row - 1, max(0, row - 500), -1) if grid.get((r, here))), None)
            if above and value in above:
                continue  # 세로 병합: 파서는 이어지는 행마다 값을 반복한다
            out.append((f"{column_letters(here)}{row}", value, result_texts[k]))
        return out

    def _grid_rows(self, grid: dict) -> dict:
        key = id(grid)
        if self._grid_index.get(key) is None:
            rows: dict[int, list] = defaultdict(list)
            for (r, c), choices in grid.items():
                rows[r].append((c, choices))
            self._grid_index = {key: rows}
        return self._grid_index[key]

    def _added_spot(self, out: CellCheck, unit, line, target: int, added: list[tuple[str, str, str]]) -> None:
        names = ", ".join(f"{cell} '{clip(text, 0, 30)}'" for cell, _, text in added[:4]) + (f" 외 {len(added) - 4}칸" if len(added) > 4 else "")
        out.add(unit, "high" if any(weighty_change("", value) for _, value, _ in added) else "medium", "cell_added",
                f"{unit.label} {line.ref}: 원본에서 빈 칸인 {names}에 결과 값이 있습니다(원본에 없는 값).",
                ref=f"{unit.sheet}!{added[0][0]}", line=target, source=clip(line.text), result=self.view.text_at(target, added[0][2]),
                result_hit=added[0][2], cell=added[0][0])

    def _sheet_extras(self, out: CellCheck, unit, region: list[int], mapped: set[int], grid: dict) -> None:
        """시트 영역에서 원본 행과 맞추지 않은 결과 줄(차트 데이터 표·차트 제목·글상자 등)을 원본 차트·셀 값과 대조한다."""
        if self._sheet_lines is None:  # 시트마다 한 번 세면 시트 수 × 행 수가 된다(1,000시트 통합문서)
            self._sheet_lines = defaultdict(set)
            for (sheet, row), entries in self.view.rows.items():
                self._sheet_lines[sheet].update(t for t, _, _ in entries)
                self._placed.update({n: (row, column) for n, column, span in entries if span > 1 and self.view.raw[n - 1].lstrip().startswith("|")})
            self._sheet_names = {value_key(u.sheet) for u in self.source.units if u.sheet}
            self._charts = defaultdict(list)
            for u in self.source.units:
                if u.kind == "chart" and u.chart:
                    self._charts[u.chart.get("host")].append(u.chart)
        rows_here = self._sheet_lines[unit.sheet]
        charts = self._charts.get(unit.sheet, [])
        expected: dict[str, list[list[str]]] = {}  # 범주 → 계열 값 후보들
        names: set[str] = set()
        titles = {value_key(chart.get("title") or "") for chart in charts if chart.get("title")}
        for chart in charts:
            for series in chart.get("series") or []:
                names.add(value_key(str(series.get("name") or "")))
                cats = series.get("category_cache") or {}
                cats = [cats.get(str(i), cats.get(i)) for i in range(len(series.get("values") or []))] if isinstance(cats, dict) and cats else \
                    list(series.get("categories") or series.get("category_cells") or [])
                cache = series.get("cache") or {}
                for i, value in enumerate(series.get("values") or []):
                    category = value_key(value_text(cats[i])) if i < len(cats) and cats[i] not in (None, "") else str(i + 1)
                    shown = [value_text(value)] + ([str(cache.get(str(i), cache.get(i)))] if cache else [])
                    expected.setdefault(category, []).append(shown)
        source_text = None
        values: set[str] = set()
        rows_out = {tuple(cell for cell in self.view.table_row(n)[1] if cell) for n in mapped if self.view.is_row(n)}  # 원본 행과 맞춘 결과 행
        texts_out = Counter(value_key(self.view.plain[n].strip()) for n in region if n in mapped and not self.view.is_row(n))
        in_chart = False  # 차트 종류 줄 아래의 데이터 표: 원본 셀과 같은 값이 한 번 더 나온다
        sheets = self._sheet_names
        has_picture = any(IMAGE_MARK in self.view.raw[n - 1] for n in region)
        for n in region:
            if n in self.view.supplement or n in mapped:
                continue  # 원본 행과 맞춘 줄(같은 행의 나머지 줄·차트 제목처럼 행 위치만 받은 줄은 여기서 본다)
            raw = self.view.raw[n - 1]
            plain = self.view.plain[n].strip()
            if has_picture and (address := _PICTURE_ADDRESS.fullmatch(raw.strip())):
                entries = self.view.rows.get((unit.sheet, int(address[2])), ())
                if (n, _column_index(address[1] + address[2]), 1) in entries:
                    continue
            if CHART_KIND.match(plain):
                in_chart = True
                continue
            if HEADING.match(raw) and CONSOLE_LABEL.match(plain):
                continue
            in_chart = in_chart and (not plain or raw.lstrip().startswith("|"))
            plain = CONSOLE_LABEL.sub("", plain).strip()
            key = value_key(plain)
            if not key or SEPARATOR.match(raw):
                continue
            if source_text is None:
                source_text = "".join(choice for choices in grid.values() for choice in choices)
                values = {choice for choices in grid.values() for choice in choices}
            if not raw.lstrip().startswith("|") and texts_out[key] and key not in titles:
                times = sum(1 for choices in grid.values() if key in choices)
                if texts_out[key] >= times > 0:
                    out.add(unit, "high" if sensitive(plain) else "medium", "added",
                            f"{unit.label} 결과 줄 '{clip(plain, 0, 60)}'이(가) 원본보다 많이 나옵니다(중복).",
                            line=n, result=self.view.text_at(n), result_hit=plain)
                    continue
            if n in rows_here and not raw.lstrip().startswith("|") and key in source_text:
                continue
            if unlayered(raw):
                continue
            if key in titles or (HEADING.match(raw) and key in sheets):
                continue  # 차트 제목, 시트 이름 제목
            if raw.lstrip().startswith("|"):
                cells = split_cells(raw)
                filled = [cell for cell in cells if cell]
                if not filled or all(cell in names for cell in filled):
                    continue  # 차트 표 머리글(계열 이름)
                texts = split_cell_texts(raw)
                category = cells[0]
                if category in expected and charts:
                    shown = list(zip(cells[1:], texts[1:]))
                    wrong = [(value, text, options) for (value, text), options in zip(shown, zip(*expected[category])) if value and not any(
                        same_value(value, option) for option in options)] if len(expected[category]) == 1 else [
                        (value, text, options) for (value, text), options in zip(shown, expected[category]) if value and not any(
                            same_value(value, option) for option in options)]
                    if wrong:
                        _, text, options = wrong[0]
                        out.add(unit, "high", "chart_table",
                                f"{unit.label}의 차트 데이터 표 '{texts[0]}' 행 값 '{text}'이(가) 원본 차트 값({', '.join(map(str, options[:2]))})과 다릅니다.",
                                ref=f"차트 표 {texts[0]}", line=n, source=f"원본 차트 {texts[0]} = {options[0]}", source_hit=str(options[0]),
                                result=self.view.text_at(n, text), result_hit=text)
                    continue
                visible = [text for cell, text in zip(cells, texts) if cell]
                if not in_chart and n in self._placed and not self._added_cells(unit, self._placed[n][0], cells, texts, set(), self._placed[n][1], grid):
                    continue  # 세로 병합 값만 되풀이된 행(묶음 이름을 빈 줄까지 병합한 표)
                if not in_chart and len(filled) > 1 and tuple(filled) in rows_out:
                    out.add(unit, "high" if any(sensitive(cell) for cell in filled) else "medium", "added",
                            f"{unit.label} 결과 행 '{clip(' | '.join(visible), 0, 60)}'이(가) 한 번 더 나옵니다(원본 행과 같은 내용 — 중복).",
                            line=n, result=self.view.text_at(n, visible[0]), result_hit=visible[0])
                    continue
                if all(cell in values or (cell in source_text if in_chart else len(cell) >= 4 and holds(source_text, cell)) for cell in filled):
                    continue  # 원본 셀 값(차트 표, 여러 칸을 합친 값)
                out.add(unit, "high" if any(sensitive(cell) for cell in filled) else "medium", "added",
                        f"{unit.label} 결과 행 '{clip(' | '.join(visible), 0, 60)}'은(는) 원본 셀·차트 값으로 설명되지 않습니다.",
                        line=n, result=self.view.text_at(n, visible[0]), result_hit=visible[0])
                continue
            if key in source_text or any(key in value_key(line.text) for line in unit.lines):
                continue
            out.add(unit, "high" if sensitive(plain) else "medium", "added",
                    f"{unit.label} 결과 줄 '{clip(plain, 0, 60)}'은(는) 원본 셀·차트 제목으로 설명되지 않습니다.",
                    line=n, result=self.view.text_at(n), result_hit=plain)

    def _best_row(self, table_lines: list[int], options: list[list[str]]) -> int | None:
        wanted = [choices for choices in options if choices]
        if not wanted or not table_lines:
            return None
        anchor = max(wanted, key=lambda choices: len(choices[0]))[0]
        best, score = None, 0
        for n in table_lines:
            row = self.view.table_row(n)
            if anchor not in row[0]:
                continue
            cells = row[1]
            hits = sum(1 for choices in wanted if any(choice in cells for choice in choices))
            if hits > score:
                best, score = n, hits
        return best

