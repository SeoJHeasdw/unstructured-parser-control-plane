"""파싱 결과를 원본 글자(source_text)와 자동으로 대조해 사람이 봐야 할 곳(의심 지점, S번호)을 고른다. 판정이 아니라 후보다."""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
import math

from app.qc import assign_ids, finalize, priority, reason, rule_key
from app.source_text import SourceLine, SourceText, SourceUnit
from app.verify_rules import finding, pictures
from app.verify_rules.cells import CellRule
from app.verify_rules.chart import check_chart
from app.verify_rules.csv_grid import check_csv_grid
from app.verify_rules.hidden_layer import check_hidden_layer
from app.verify_rules.mail_alternative import check_alternative
from app.verify_rules.normalize import (DESCRIPTION_MARK, DIGIT as _DIGIT, GARBLED as _GARBLED, LIST_MARKER as _LIST_MARKER, PICTURE_LABEL,
                                        SEPARATOR as _SEPARATOR, SUPPLEMENT_OCR, clip as _clip, compact, fold, numbers, result_plain,
                                        source_plain, specials, tokens as _tokens, value_key)
from app.verify_rules.result import Coverage, ResultIndex as _Index, ResultView
from app.verify_rules.result_only import check_result_only
from app.verify_rules.severity import critical as _critical, sensitive as _sensitive, verdict as _verdict

SEVERITY = ("high", "medium", "low")
MAX_SPOTS = 400
MAX_FINDINGS = 20_000

class Verifier:
    def __init__(self, source: SourceText, markdown: str, locations: list[dict], parser: str | None, fmt: str,
                 evidence: dict | None = None):
        self.source, self.fmt, self.parser = source, fmt.upper(), parser or ""
        self.evidence = evidence or {}
        self.markdown = markdown
        self.reasons: list[dict] = []
        self.checks: list[dict] = []
        self.contract = False           # 형식 계약(통과 후보 기준)을 모두 채웠는지
        self.hidden_pages: list[str] = []
        self.hidden_conflicts = 0
        self.hidden_agreed = 0
        self.chart_tally = Counter()
        self.chart_partial: list[str] = []
        # TXT·MD·LOG는 결과가 원본 글 그대로라 원본 줄도 결과와 같은 기준으로 본다.
        self.source_plain = result_plain if self.fmt in ("TXT", "MD", "LOG") else source_plain
        self.view = ResultView(source, markdown, locations, self.fmt)
        self.raw, self.plain, self._supplement = self.view.raw, self.view.plain, self.view.supplement
        self._regions, self.located = self.view.regions, self.view.located
        self.notes: list[str] = []
        self.spots: list[dict] = []
        self.units: list[dict] = []
        self.whole = _Index(list(self.plain), self.plain)
        self.supplement_text = self.view.supplement_text
        self.source_all = compact("".join(self._source_text(line) for unit in source.units for line in unit.lines))
        self.source_numbers = {n for unit in source.units for line in unit.lines for n in numbers(self._source_text(line))}
        self.supplement_hits = 0
        self.unlocated: list[str] = []
        self._result_spots: set[tuple[str, int]] = set()  # (종류, 결과 줄)
        self._line_spot: dict[int, dict] = {}              # 결과 줄 → 그 줄의 원본 줄 차이 지점
        self._dropped: set[int] = set()                    # 묶음 처리로 뺀 지점의 id()
        self.hidden_missing: list[str] = []
        self.unread_result_lines = 0                       # 원본을 상한까지만 읽어 대조하지 않은 결과 줄·행
        self.coverage = Coverage(self.view)
        self.cells = CellRule(self.view, self.source, self.fmt)
        self._unit_counts: Counter = Counter()  # 지금 대조하는 원본 단위의 낱말 수
        self._result_tokens: Counter | None = None
        self._source_tokens: Counter | None = None
        self._shown_compact: str | None = None
        if source.truncated and not self.located:
            # 원본을 앞부분만 읽었으면 결과도 그 범위까지만 본다. 결과 전체와 세면 뒤쪽의 같은 글 때문에 앞의 차이를 놓친다.
            cut = self._read_cut()
            if cut is not None:
                self.unread_result_lines = sum(1 for n in self.plain if n > cut and compact(self.plain[n]))
                self.whole = _Index([n for n in self.plain if n <= cut], self.plain)

    def _read_cut(self) -> int | None:
        """원본에서 읽은 마지막 줄들이 끝나는 결과 줄. 찾지 못하면 None(결과 전체와 대조)."""
        tail = [c for c in (compact(self._source_text(line)) for unit in self.source.units for line in unit.lines[-3:]) if c][-3:]
        probe = "".join(tail)
        if len(probe) < 8:
            return None
        at = self.whole.text.rfind(probe)
        return self.whole.line_at(at + len(probe) - 1) if at >= 0 else None

    def _source_text(self, line: SourceLine) -> str:
        """원본 줄의 대조용 글. 글 문서의 표 행은 그대로 둔다: 칸 앞 기호('● 시료 보관')는 칸 값이고 결과 표 줄('| ● …')도 걷지 않는다.
        Markdown·TXT 원본은 결과와 같은 Markdown이라 표 행도 결과 줄처럼 정리한다(링크·강조 표시)."""
        return line.text if line.columns is not None and self.source_plain is source_plain else self.source_plain(line.text)

    def _token_count(self, norm: str, side: str) -> int:
        """낱말 하나가 결과·원본 전체에 낱말로 나온 횟수('적합'은 '부적합' 안을 세지 않는다)."""
        if side == "result":
            if self._result_tokens is None:
                self._result_tokens = Counter(t.norm for n in self.whole.numbers for t in _tokens(self.plain[n]))
            return self._result_tokens[norm]
        if self._source_tokens is None:
            self._source_tokens = Counter(t.norm for unit in self.source.units for line in unit.lines
                                          for t in _tokens(self._source_text(line)))
        return self._source_tokens[norm]

    def _index_for(self, unit: SourceUnit) -> tuple[_Index, bool]:
        if self.located and unit.key in self._regions:
            return _Index(self._regions[unit.key], self.plain), True
        if self.located and unit.lines and unit.kind not in ("scan", "hidden"):
            self.unlocated.append(unit.label)
        return self.whole, False

    def spot(self, unit: SourceUnit, severity: str, kind: str, message: str, ref: str = "", line: int | None = None,
             line_end: int | None = None, source: str = "", source_hit: str = "", result: str = "", result_hit: str = "",
             cell: str | None = None, result_role: str = "same") -> dict:
        entry = finding(unit, severity, kind, message, ref, line, line_end, source, source_hit, result, result_hit, cell, result_role)
        self.spots.append(entry)
        return entry

    def _drop(self, entries) -> None:
        # 지점마다 list.remove 하면 제곱 시간이 든다.
        drop = {id(entry) for entry in entries}
        if drop:
            self._dropped |= drop
            self.spots = [entry for entry in self.spots if id(entry) not in drop]

    def result_text(self, line: int | None, center_text: str = "") -> str:
        return self.view.text_at(line, center_text)

    def run(self) -> dict:
        furniture = self._furniture()
        for unit in self.source.units:
            if unit.kind == "chart":
                checked = check_chart(unit)
                self.spots.extend(checked.findings)
                self.chart_tally.update(checked.tally)
                self.chart_partial.extend(checked.partial)
                self.units.append(checked.stats)
                continue
            if unit.kind == "alternative":
                checked = check_alternative(unit, self.whole.text)
                self.spots.extend(checked.findings)
                self.units.append(checked.stats)
                continue
            if self.fmt == "CSV" and self.source.records is not None:
                grid = check_csv_grid(unit, self.view, self.source, self.markdown, self.evidence)
                self.spots.extend(grid.findings)
                self.reasons.extend(grid.reasons)
                self.checks.extend(grid.checks)
                self.notes.extend(grid.notes)
                self.unread_result_lines += grid.unread
                self.contract = self.contract or grid.contract
                stats = grid.stats if grid.stats is not None else self._check_cells(unit)
            elif self.fmt in ("XLSX", "XLSM") or (self.fmt == "CSV" and unit.lines and unit.lines[0].cells is not None):
                stats = self._check_cells(unit)
            else:
                stats = self._check_text(unit, furniture)
            self.units.append(stats)
        self.spots.extend(check_result_only(self.view, self.coverage, self.fmt, self.spots))
        self.spots.extend(pictures.ocr_lines(self.view))
        unread, notes = pictures.unread(self.view, self.evidence)
        self.spots.extend(unread)
        self.notes.extend(notes)
        if self.fmt == "PDF" and self.parser == "pdf-text":
            self.notes.append("이 결과는 원본과 같은 PDF 글자 층으로 파싱했습니다(pdf-text). 글자 누락은 거의 드러나지 않으니 "
                              "표 구조·읽는 순서는 원문 대조로 사람이 확인하세요.")
        if self.fmt in ("XLSX", "XLSM"):
            self.notes.append("파서도 같은 저장 값(openpyxl)을 읽습니다. 빠진 시트·행·칸과 표기 차이를 찾는 데 쓰입니다.")
        if furniture:
            self.notes.append(f"쪽마다 반복되는 줄 {len(furniture)}종(머리말·꼬리말·쪽 번호)은 대조에서 뺐습니다.")
        if self.unlocated:
            self.notes.append("결과 줄의 원문 위치가 기록되지 않은 " + ", ".join(self.unlocated[:6]) + (f" 외 {len(self.unlocated) - 6}개" if len(self.unlocated) > 6 else "")
                              + "은(는) 문서 전체와 대조했습니다.")
        if self.hidden_missing:
            self.notes.append("원본에서 숨긴 " + ", ".join(self.hidden_missing[:6]) + "의 내용은 결과에 없습니다(파서는 화면에 보이지 않는 시트·슬라이드·메일 대체 본문을 넣지 않음). 필요하면 원본에서 확인하세요.")
        if self.supplement_hits:
            self.notes.append(f"원래 위치가 아니라 결과 끝의 '보충 추출'에서만 찾은 글 {self.supplement_hits}곳이 있습니다(충실도 경고 supplement).")
        if self.located is False and self.fmt in ("PDF", "PPTX", "PPTM", "XLSX", "XLSM") and any(u.lines for u in self.source.units):
            self.notes.append("결과에 원문 위치(쪽·시트)가 기록되지 않아 단위 구분 없이 문서 전체와 대조했습니다.")
        if self.source.truncated:
            self.notes.append("원본이 커서 앞부분만 대조했습니다." + (f" 결과의 뒤쪽 {self.unread_result_lines:,}줄(행)은 대조하지 않았습니다(의심점으로도, 확인으로도 세지 않음)."
                                                               if self.unread_result_lines else ""))
        self.notes.extend(self.source.notes)
        self._judge()
        unit_rank = {unit.key: index for index, unit in enumerate(self.source.units)}
        for spot in self.spots:
            spot.setdefault("source_layer", self._layer_of(spot))
        spots, dropped = finalize(self.spots, unit_rank, MAX_FINDINGS)
        if dropped:
            self.reasons.append(reason("findings_capped", f"의심점이 {len(spots) + dropped:,}곳이라 우선순위가 높은 {MAX_FINDINGS:,}곳만 상세를 남겼습니다. "
                                       f"상세가 없는 {dropped:,}곳은 미해결로 셉니다(앞의 지점을 모두 확인해도 통과 후보가 되지 않습니다).", omitted=dropped))
        counts = Counter(entry["severity"] for entry in spots)
        source_chars = sum(u["source_chars"] for u in self.units)
        matched = sum(u["matched_chars"] for u in self.units)
        summary = {"units": len(self.units), "checked": sum(1 for u in self.units if u["state"] == "checked"),
                   "source_chars": source_chars, "matched_chars": matched,
                   "coverage": round(matched / source_chars, 4) if source_chars else None,
                   "spots": len(spots), **{name: counts.get(name, 0) for name in SEVERITY},
                   "scan_units": sum(1 for u in self.units if u["kind"] == "scan")}
        top = sorted(spots, key=lambda e: e["rank"])
        return {"method": self.source.method, "format": self.fmt, "parser": self.parser, "rule_version": rule_key(),
                "source_layer": self.source.layer, "summary": summary, "units": self.units, "spots": spots,
                "spots_total": len(spots) + dropped, "omitted": dropped, "top": [entry["key"] for entry in top[:20]], "notes": self.notes,
                "reasons": self.reasons, "checks": self.checks, "contract": self.contract}

    def _layer_of(self, spot: dict) -> str:
        if spot["kind"] == "image_ocr" or spot["kind"] == "scan_ocr":
            return "ocr_model"
        return self.source.layer

    def _judge(self) -> None:
        units = self.units
        scans = [u["label"] for u in units if u["state"] == "scan"]
        garbled = [u["label"] for u in units if u["state"] == "garbled"]
        hidden_layer = self.hidden_pages
        if scans:
            self.reasons.append(reason("scan", f"글자 층이 없는 {_names(scans)}: 결과 글자는 OCR 모델이 읽은 것이라 원본 그림과 사람이 대조해야 합니다."))
        if garbled:
            self.reasons.append(reason("source_garbled", f"원본 글자 층이 깨진 {_names(garbled)}: 자동 대조를 할 수 없습니다."))
        if hidden_layer:
            agreed = f" 그림 OCR과 값이 같은 그림 {self.hidden_agreed}개도 모델 판독이라 운영 승인 근거로 쓰지 않습니다." if self.hidden_agreed else ""
            self.reasons.append(reason("hidden_layer", f"그림 위의 보이지 않는 글자 층에서 읽은 {_names(hidden_layer)}: 결과와 대조 기준이 같은 숨은 층이라 "
                                       "화면에 보이는 값과 같은지 확인되지 않았습니다." + agreed))
        if self.source.truncated:
            self.reasons.append(reason("truncated", "원본이 커서 앞부분만 대조했습니다." + (f" 결과의 뒤쪽 {self.unread_result_lines:,}줄(행)은 확인하지 않은 범위입니다."
                                                                                 if self.unread_result_lines else ""), unread=self.unread_result_lines))
        if self.unlocated or (self.located is False and self.fmt in ("PDF", "PPTX", "PPTM", "XLSX", "XLSM") and any(u.lines for u in self.source.units)):
            self.reasons.append(reason("unlocated", "결과 줄의 원문 위치가 없는 단위는 문서 전체와 대조해 빠짐·순서를 단위별로 확인하지 못했습니다."))
        if self.hidden_missing:
            self.reasons.append(reason("hidden_excluded", f"원본에서 숨긴 {_names(self.hidden_missing)}는 결과에 없고 대조에서 뺐습니다. 필수 범위인지 업무 기준으로 정하세요.",
                                       blocking=False))
        if self.supplement_hits:
            self.reasons.append(reason("supplement", f"결과 끝 '보충 추출'에서만 찾은 글 {self.supplement_hits}곳: 원래 위치가 아닙니다.", blocking=False))
        if self.fmt == "PDF" and self.parser == "pdf-text":
            self.reasons.append(reason("shared_layer", "결과와 대조 기준이 같은 PDF 글자 층입니다. 글자 전달만 확인했고 표 구조·읽는 순서·화면에 보이는 값은 "
                                       "확인하지 않았습니다."))
        if self.fmt in ("XLSX", "XLSM"):
            self.reasons.append(reason("shared_layer", "파서와 대조 기준이 같은 저장 값입니다. 빠진 시트·행·칸은 찾지만 저장 값 자체가 맞는지는 확인하지 않습니다.",
                                       blocking=False))
        if self.fmt == "MSG":
            self.reasons.append(reason("shared_layer", "파서와 대조 기준이 같은 MSG 속성 스트림입니다. 빠진 헤더·본문 줄·첨부는 찾지만 속성 값 자체가 맞는지는 확인하지 않습니다.",
                                       blocking=False))
        if self.source.unread:
            self.reasons.append(reason("source_unread", "원본에 있지만 대조 기준으로 읽지 못한 부분: " + ", ".join(self.source.unread[:4])
                                       + (f" 외 {len(self.source.unread) - 4}개" if len(self.source.unread) > 4 else "") + ". 사람이 원본을 열어 확인해야 합니다."))
        if not self.contract and self.fmt != "CSV":
            self.reasons.append(reason("no_contract", f"{self.fmt + ' ' if self.fmt else '이 '}형식은 아직 통과 후보 기준(형식 계약)을 검증하지 않았습니다. 기록 모드로 사람이 계속 검수합니다."))
        if self.chart_tally:
            tally = self.chart_tally
            if tally["no_cache"]:
                self.reasons.append(reason("chart_no_cache", f"차트 계열 {tally['no_cache']}개는 표시값(캐시)이 저장되지 않아 셀 값만 확인했습니다(차트 표시값 미확인)."))
            if tally["unresolved"]:
                self.reasons.append(reason("chart_unresolved", f"차트 계열 {tally['unresolved']}개는 참조(여러 영역·외부 통합문서·이름 정의)를 해석하지 못했습니다."))
            if tally["literal"]:
                self.reasons.append(reason("chart_literal", f"차트 계열 {tally['literal']}개는 셀 참조 없이 차트 안에 값을 직접 넣었습니다(원본 셀과 대조할 수 없음)."))
            if self.chart_partial:
                self.reasons.append(reason("chart_partial", "점이 많아 앞부분만 대조한 차트 계열이 있습니다(부분 검증: " + ", ".join(self.chart_partial[:4])
                                           + (f" 외 {len(self.chart_partial) - 4}개" if len(self.chart_partial) > 4 else "") + ")."))
            charts = [u for u in units if u["kind"] == "chart"]
            incomplete = tally["no_cache"] or tally["unresolved"] or tally["literal"] or self.chart_partial
            self.checks.append({"id": "chart_values", "label": "차트 (범주, 값) ↔ 원본 셀", "source_layer": "xlsx_chart_cache", "derived_from": "independent",
                                "state": "done" if not incomplete else "partial" if tally["match"] or tally["conflict"] or tally["partial"] else "unverified",
                                "detail": f"차트 {len(charts)}개 · 계열 일치 {tally['match']} · 충돌 {tally['conflict']} · 부분 검증 {tally['partial']}"
                                          + (f"({', '.join(self.chart_partial[:3])})" if self.chart_partial else "")
                                          + f" · 캐시 없음 {tally['no_cache']} · 해석 못 함 {tally['unresolved']}"})
        units = [u for u in units if u["kind"] != "chart"]
        checked = sum(1 for u in units if u["state"] == "checked")
        excluded = sum(1 for u in units if u["state"] in ("hidden", "empty"))
        unverified = sum(1 for u in units if u["state"] in ("scan", "garbled"))
        label = "제자리 셀 값" if self.fmt in ("CSV", "XLSX", "XLSM") else "본문 글자 보존"
        independent = not (self.fmt == "PDF" and self.parser == "pdf-text") and self.fmt not in ("XLSX", "XLSM", "MSG")
        self.checks.insert(0, {"id": "preserved", "label": label, "method": self.source.method, "source_layer": self.source.layer,
                               "derived_from": "independent" if independent else "same_layer",
                               "units": len(units), "checked": checked, "excluded": excluded, "unverified": unverified,
                               "state": "done" if checked and not unverified else "partial" if checked else "unverified"})
        if self.fmt == "PDF":
            visible = "unverified" if scans or hidden_layer or self.parser == "pdf-text" else "partial"
            if hidden_layer:
                self.checks.append({"id": "hidden_layer", "label": "보이지 않는 글자 층", "state": "unverified", "source_layer": "pdf_hidden_layer",
                                    "derived_from": "same_layer", "detail": f"그림 위 숨은 층 {_names(hidden_layer)} · 같은 그림 OCR과 항목·값·단위 다름 {self.hidden_conflicts} · 같음 {self.hidden_agreed}"})
            self.checks.append({"id": "visible", "label": "화면에 보이는 값", "state": visible,
                                "detail": "보이는 글자를 따로 읽은 근거(픽셀 판독)가 없습니다." if visible == "unverified" else
                                          "레이아웃 모델의 결과를 글자 층과 대조했습니다(글꼴의 글자 대응이 맞다고 가정)."})

    def _unit_order(self, key: str) -> int:
        for index, unit in enumerate(self.source.units):
            if unit.key == key:
                return index
        return len(self.source.units)

    def _furniture(self) -> set[str]:
        # Docling PDF 경로만 쪽 머리말·꼬리말을 결과 본문에서 뺀다(글자 층 파서 pdf-text는 그대로 둔다).
        if self.fmt != "PDF" or self.parser == "pdf-text":
            return set()
        units = [unit for unit in self.source.units if unit.lines]
        if len(units) < 3:
            return set()
        seen: Counter = Counter()
        for unit in units:
            seen.update(self._edge_shapes(unit))
        threshold = max(3, math.ceil(len(units) * 0.5))
        return {shape for shape, count in seen.items() if count >= threshold and shape}

    def _edge_shapes(self, unit: SourceUnit) -> set[str]:
        shapes = [_DIGIT.sub("#", compact(self._source_text(line))) for line in unit.lines]
        shapes = [shape for shape in shapes if shape]
        return set(shapes[:3] + shapes[-3:])

    def _check_text(self, unit: SourceUnit, furniture: set[str]) -> dict:
        stats = {"key": unit.key, "label": unit.label, "page": unit.page, "sheet": unit.sheet, "kind": unit.kind,
                 "note": unit.note, "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0,
                 "numbers_extra": 0, "spots": 0, "state": "checked", "result_lines": []}
        index, located = self._index_for(unit)
        unit_lines = self._regions.get(unit.key, []) if located else []
        if unit_lines:
            stats["result_lines"] = [unit_lines[0], unit_lines[-1]]
        before = len(self.spots)
        if unit.kind == "scan":
            stats["state"] = "scan"
            text_lines = [n for n in unit_lines if compact(self.plain[n])]
            if text_lines:
                sample = next((self.raw[n - 1] for n in text_lines if compact(self.plain[n])), "")
                self.spot(unit, "high", "scan_ocr", f"{unit.label}은 원본에 글자 층이 없습니다(스캔·그림). 결과 글자 {len(text_lines)}줄은 "
                          "OCR 모델이 읽은 것이라 숫자·단위·기호를 원본 그림과 사람이 대조해야 합니다.",
                          line=text_lines[0], line_end=text_lines[-1], result=_clip(sample))
            elif located or self.located:
                self.spot(unit, "high", "scan_empty", f"{unit.label}은 원본 글자 층도 결과 글자도 없습니다. 그림만 있는 쪽인지, "
                          "OCR이 꺼져 있거나 놓친 글자가 있는지 원본을 보고 확인하세요.")
            else:
                self.spot(unit, "high", "scan_ocr", f"{unit.label}은 원본에 글자 층이 없습니다(스캔·그림). 결과에서 이 쪽의 줄을 "
                          "구분할 수 없으니 원본 그림과 결과를 사람이 대조하세요.")
            stats["spots"] = len(self.spots) - before
            return stats
        if unit.kind == "garbled":
            stats["state"] = "garbled"
            self.spot(unit, "high", "source_garbled", f"{unit.label}의 원본 글자 층이 깨져 있어(글꼴의 유니코드 대응 없음) 자동 대조를 "
                      "할 수 없습니다. 결과 글자가 원본 화면과 같은지 사람이 확인하세요.",
                      line=unit_lines[0] if unit_lines else None, line_end=unit_lines[-1] if unit_lines else None)
            stats["spots"] = len(self.spots) - before
            return stats
        lines = []
        edges = {id(line) for line in unit.lines[:3] + unit.lines[-3:]}
        for line in unit.lines:
            plain = self._source_text(line)
            c = compact(plain)
            if not c or line.furniture or (id(line) in edges and _DIGIT.sub("#", c) in furniture):
                continue
            lines.append((line, plain, c))
        if not lines:
            stats["state"] = "empty" if unit.kind in ("text", "empty") else unit.kind
            if unit.kind == "hidden":
                stats["state"] = "hidden"
            stats["coverage"] = None
            return stats
        source_compact = "".join(c for _, _, c in lines)
        self._unit_counts = Counter(t.norm for _, plain, _ in lines for t in _tokens(plain))
        total = sum(len(c) for _, _, c in lines)
        matched = 0
        cursor, anchor = 0, None
        flagged: dict[int, dict] = {}   # 원본 줄 번호(lines 안의 순서) → 의심 지점
        best_for: dict[int, int | None] = {}
        line_spots = 0
        needed: dict[str, int] = {}
        reported: Counter = Counter()
        pending: list[int] = []
        verbatim: set[int] = set()
        for position, (line, plain, c) in enumerate(lines):
            found = index.text.find(c, cursor)
            if 0 <= found <= cursor + max(200, 2 * len(c)):
                matched += len(c)
                verbatim.add(position)
                self.coverage.cover(index, found, found + len(c))
                cursor = found + len(c)
                anchor = index.line_at(found)
                best_for[position] = anchor
                continue
            anywhere = found if found >= 0 else index.text.find(c)
            if anywhere >= 0:
                if len(c) >= 4 and c not in needed:
                    needed[c] = source_compact.count(c) - index.text.count(c)
                deficit = needed.get(c, 0)
                if deficit <= 0 or reported[c] >= deficit:
                    matched += len(c)
                    verbatim.add(position)
                    self.coverage.claim(index, c, anywhere)
                    cursor = max(cursor, anywhere + len(c)) if found >= 0 else cursor
                    anchor = index.line_at(anywhere) if found >= 0 else anchor
                    best_for[position] = index.line_at(anywhere)
                    continue
                reported[c] += 1
                severity = "high" if _sensitive(plain) else "medium"
                entry = self.spot_entry(unit, severity, "missing",
                                        f"원본 {line.ref}의 글이 원본에는 {source_compact.count(c)}번, 결과에는 {index.text.count(c)}번 나옵니다(같은 글 하나가 빠짐).",
                                        line.ref, anchor, plain, plain.strip(), self.result_text(anchor), "", "before")
                best_for[position] = anchor
                self.spots.append(entry)
                flagged[position] = entry
                line_spots += 1
                continue
            if len(c) >= 4 and c in self.supplement_text:
                matched += len(c)
                self.supplement_hits += 1
                continue
            pending.append(position)
        # 그대로 찾은 줄이 모두 결과에 자리를 잡은 뒤에 남은 줄을 맞춘다: 빠진 줄을 아직 짝이 정해지지 않은 다른 줄과 짝짓지 않게.
        for position in pending:
            line, plain, c = lines[position]
            anchor = next((best_for[p] for p in range(position - 1, -1, -1) if best_for.get(p) is not None), None)
            result = self._diff_row(unit, index, line, plain, c, anchor) if line.columns else None
            if result is None:
                result = self._diff_line(unit, index, line, plain, c, source_compact, anchor)
            self.coverage.cover_tokens(result["equal"])
            best_for[position] = result["best"]
            matched += max(0, len(c) - result["missing"])
            if result["spot"] is not None:
                self.spots.append(result["spot"])
                flagged[position] = result["spot"]
                if result["spot"]["line"]:
                    self._result_spots.add(("number", result["spot"]["line"]))
                    self._line_spot.setdefault(result["spot"]["line"], result["spot"])
                line_spots += 1
        stats["source_chars"], stats["matched_chars"] = total, matched
        stats["coverage"] = round(matched / total, 4) if total else None
        if unit.kind == "hidden" and total and self._hidden_share(lines, verbatim) < 0.5:
            self._drop(flagged.values())
            self.hidden_missing.append(unit.label)
            stats["state"] = "hidden"
            stats["spots"] = len(self.spots) - before
            return stats
        collapsed = total >= 40 and matched / total < 0.4
        if collapsed:
            self._drop(flagged.values())
            flagged.clear()
            sample_line, sample_plain, _ = lines[0]
            self.spot(unit, "high", "unit_missing",
                      f"{unit.label} 원본 글자의 {100 - round(matched * 100 / total)}%가 결과에서 보이지 않습니다"
                      f"(원본 {total:,}자 · 결과에서 찾은 {matched:,}자). 쪽 전체가 빠졌거나 순서·글자가 크게 다를 수 있습니다.",
                      ref=sample_line.ref, line=unit_lines[0] if unit_lines else None, line_end=unit_lines[-1] if unit_lines else None,
                      source=_clip(sample_plain))
        read_until = None
        if self.source.truncated:
            # 원본을 상한까지만 읽었다: 마지막으로 맞춘 결과 줄 뒤는 대조하지 않은 범위다(차이로 세지도, 해결로 세지도 않는다).
            read_until = max((n for n in best_for.values() if n is not None), default=0)
            self.unread_result_lines = max(self.unread_result_lines, sum(1 for n in index.numbers if n > read_until and compact(self.plain[n])))
        if not collapsed:
            self.coverage.checked.update(n for n in index.numbers if read_until is None or n <= read_until)
        source_numbers = Counter(n for _, plain, _ in lines for n in numbers(plain))
        result_numbers = Counter(n for line_no in index.numbers for n in numbers(self.plain[line_no]))
        missing_numbers = source_numbers - result_numbers
        stats["numbers_missing"] = sum(missing_numbers.values())
        spotted_lines = {entry["line"] for entry in self.spots if entry["unit"] == unit.key}
        extra = 0
        for line_no in index.numbers if not collapsed else ():
            if line_no in self._supplement or ("number", line_no) in self._result_spots:
                continue
            if read_until is not None and line_no > read_until:
                continue
            raw = self.raw[line_no - 1]
            if PICTURE_LABEL in raw or SUPPLEMENT_OCR in raw or DESCRIPTION_MARK in raw:
                continue
            marker = _LIST_MARKER.match(fold(self.plain[line_no]))
            ordinal = set(numbers(marker.group("marker"))) if marker else set()
            for value in dict.fromkeys(numbers(self.plain[line_no])):
                if value in ordinal:
                    continue
                if value in source_numbers or value in self.source_numbers or (len(value) < 2 and "." not in value):
                    continue
                extra += 1
                if line_no not in spotted_lines:
                    spotted_lines.add(line_no)
                    self._result_spots.add(("number", line_no))
                    self.spot(unit, "medium", "extra_number", f"결과의 숫자 '{value}'가 원본 {unit.label}에 없습니다(OCR 오인·글자 붙음·다른 쪽 내용일 수 있음).",
                              line=line_no, result=self.result_text(line_no, value), result_hit=value)
        stats["numbers_extra"] = extra
        lost = specials("".join(plain for _, plain, _ in lines)) - specials("".join(self.plain[n] for n in index.numbers))
        for ch, count in lost.items() if not collapsed else ():
            position = next((p for p, (_, plain, _) in enumerate(lines) if ch in fold(plain)), None)
            if position is None:
                continue
            line, plain, _ = lines[position]
            if position in flagged:
                entry = flagged[position]
                entry["severity"] = "high"
                entry["message"] += f" 기호 '{ch}' {count}건이 이 단위 결과에 없습니다."
                continue
            best = best_for.get(position)
            self.spot(unit, "high", "symbol", f"기호 '{ch}'가 원본 {unit.label}에 {count}건 더 있습니다(결과에서 빠지거나 다른 글자로 바뀜).",
                      ref=line.ref, line=best, source=_clip(plain, fold(plain).find(ch)), source_hit=ch,
                      result=self.result_text(best))
        broken = 0
        for line_no in index.numbers:
            if ("garbled", line_no) in self._result_spots:
                continue
            if _GARBLED.search(self.raw[line_no - 1]):
                self._result_spots.add(("garbled", line_no))
                found = _GARBLED.search(self.raw[line_no - 1]).group(0)
                existing = self._line_spot.get(line_no)
                if existing is not None and id(existing) not in self._dropped:
                    existing["severity"] = "high"
                    existing["message"] += f" 결과에 깨진 글자(U+{ord(found):04X})가 있습니다."
                    continue
                broken += 1
                self.spot(unit, "high", "garbled", f"결과에 깨진 글자(U+{ord(found):04X})가 있습니다. 원본의 해당 글자를 확인하세요.",
                          line=line_no, result=self.result_text(line_no, found), result_hit=found)
        hidden_layer = check_hidden_layer(unit, self.view, unit_lines or index.numbers, self.evidence)
        if hidden_layer is not None:
            self.hidden_pages.append(unit.label)
            self.hidden_agreed += hidden_layer.agreed
            self.hidden_conflicts += hidden_layer.conflicts
            self.spots.extend(hidden_layer.findings)
        stats["hidden_regions"] = len(unit.regions)
        stats["spots"] = len(self.spots) - before
        return stats

    def _diff_line(self, unit, index: _Index, line, plain: str, c: str, source_compact: str, anchor: int | None) -> dict:
        tokens = _tokens(plain)
        outcome = {"best": None, "missing": len(c), "spot": None, "equal": []}
        if not tokens:
            return outcome
        scores: Counter = Counter()
        anchor_at = index.position.get(anchor) if anchor is not None else None
        full: dict[int, bool] = {}
        for norm in {token.norm for token in tokens}:
            owners = index.tokens.get(norm)
            if owners and len(owners) <= 400:
                weight = 1.0 / len(owners)
                for n in owners:
                    if n in self._supplement:  # 보충 추출은 따로 본다(원래 자리가 아니다)
                        continue
                    if n not in full:  # 다른 원본 줄로 이미 모두 설명된 결과 줄은 이 줄의 짝이 아니다
                        full[n] = self.coverage.full(n)
                    if not full[n]:
                        scores[n] += weight
        if anchor_at is not None:
            for n in list(scores):
                if abs(index.position[n] - anchor_at) <= 3:
                    scores[n] *= 1.5
        if not scores:
            hit = plain.strip()
            severity = "high" if _sensitive(hit) or any(_verdict(t.norm) for t in tokens) else "medium" if len(c) >= 6 else "low"
            outcome["spot"] = self.spot_entry(unit, severity, "missing", f"원본 {line.ref}의 글이 결과에 없습니다.", line.ref,
                                              anchor, plain, hit, self.result_text(anchor), "", "before")
            return outcome
        best = max(scores, key=lambda n: (scores[n], -n))
        outcome["best"] = best
        at = index.position[best]
        source_norms = [t.norm for t in tokens]

        def align(numbers_: list[int]):
            found = [(token, n) for n in numbers_ for token in _tokens(self.plain[n])]
            ops = SequenceMatcher(None, source_norms, [t.norm for t, _ in found], autojunk=False).get_opcodes()
            return found, ops, sum(i2 - i1 for tag, i1, i2, _, _ in ops if tag == "equal")

        # 가장 닮은 결과 줄 하나와 먼저 맞춘다. 원본 한 줄이 결과 여러 줄에 걸친 경우에만 앞뒤 줄을 붙인다
        # (앞뒤 줄의 같은 낱말에 맞춰져 바뀐 글을 놓치지 않게: '±1.0 °C' → '°F'가 다음 행의 '°C'와 맞는 경우).
        result_tokens, opcodes, aligned = align([best])
        if aligned < len(tokens):
            window = index.numbers[max(0, at - 1): at + 2]
            if len(window) > 1:
                wide = align(window)
                if wide[2] >= aligned + 2 or (aligned < 0.6 * len(tokens) and wide[2] > aligned):
                    result_tokens, opcodes, aligned = wide
        outcome["equal"] = [result_tokens[j] for tag, _, _, j1, j2 in opcodes if tag == "equal" for j in range(j1, j2)]
        trusted = len(tokens) >= 3 and aligned / len(tokens) >= 0.6
        segments = []
        folded = fold(plain)
        for tag, i1, i2, j1, j2 in opcodes:
            if tag in ("equal", "insert"):
                continue
            original = folded[tokens[i1].start:tokens[i2 - 1].end]
            seg = compact(original)
            if not seg:
                continue
            single = i2 - i1 == 1
            short = len(seg) <= 3
            whole = index is self.whole  # 위치 없는 결과: 결과 전체와 원본 전체를 센다(단위끼리 세면 다른 단위의 같은 글로 넘어간다)
            if single:  # 낱말 하나는 낱말로 센다('적합'은 '부적합' 안에서 세지 않는다)
                norm = tokens[i1].norm
                elsewhere = self._token_count(norm, "result") >= self._token_count(norm, "source")
                expected = self._token_count(norm, "source") if whole else self._unit_counts[norm]
                in_unit = not (short and trusted) and index.counts[norm] >= expected and (len(seg) > 1 or not seg.isdigit())
            else:
                elsewhere = self.whole.text.count(seg) >= self.source_all.count(seg)
                in_unit = not (short and trusted) and index.text.count(seg) >= (self.source_all if whole else source_compact).count(seg) \
                    and (len(seg) > 1 or not seg.isdigit())
            if in_unit:
                self.coverage.claim_elsewhere(index, tokens[i1].norm if single else seg, single)
                continue  # 같은 단위의 다른 곳에 있다(줄바꿈·표 칸·순서 차이)
            if len(seg) >= 4 and seg in self.supplement_text:
                self.supplement_hits += 1
                continue
            moved = index is not self.whole and elsewhere
            if moved:
                self.coverage.claim_elsewhere(self.whole, tokens[i1].norm if single else seg, single)
            produced = ""
            produced_line = result_tokens[j1][1] if j1 < len(result_tokens) else (result_tokens[-1][1] if result_tokens else best)
            produced_tokens = [t for t, _ in result_tokens[j1:j2]] if tag == "replace" else []
            if tag == "replace" and j2 > j1:
                first, last = result_tokens[j1], result_tokens[j2 - 1]
                if first[1] == last[1]:
                    produced = fold(self.plain[first[1]])[first[0].start:last[0].end]
                else:
                    produced = fold(self.plain[first[1]])[first[0].start:]
            critical = _critical(tokens, i1, i2) or _critical([t for t, _ in result_tokens], j1, j2) if tag == "replace" else _critical(tokens, i1, i2)
            segments.append({"tag": tag, "original": original, "seg": seg, "moved": moved, "produced": produced, "line": produced_line,
                             "critical": critical, "produced_tokens": produced_tokens})
        if not segments:
            outcome["missing"] = 0
            return outcome
        if len(tokens) >= 3 and aligned / len(tokens) < 0.34:
            for entry in segments:
                entry["tag"], entry["produced"] = "delete", ""
                entry["line"] = anchor if anchor is not None else entry["line"]
            outcome["best"] = anchor
            outcome["equal"] = []
        real = [s for s in segments if not s["moved"]]
        if real and len(tokens) >= 3 and aligned / len(tokens) < 0.34 and sum(len(s["seg"]) for s in real) >= 0.5 * len(c):
            real = segments = [{"tag": "delete", "original": plain.strip(), "seg": c, "moved": False, "produced": "",
                                "line": anchor if anchor is not None else real[0]["line"], "critical": _critical(tokens, 0, len(tokens))}]
        outcome["missing"] = sum(len(s["seg"]) for s in real)
        shown = (real or segments)[:3]
        hit = " … ".join(s["original"] for s in shown)
        produced = " … ".join(s["produced"] for s in shown if s["produced"])
        target_line = shown[0]["line"]
        if not real:
            kind, severity = "moved", "low"
            message = f"원본 {line.ref}의 '{_clip(hit, 0, 60)}'이(가) 이 단위가 아닌 다른 곳에서만 보입니다(순서·위치 확인)."
        else:
            changed = any(s["tag"] == "replace" and s["produced"] for s in real)
            kind = "changed" if changed else "missing"
            sensitive = any(_sensitive(s["original"]) or s["critical"] for s in real)
            size = sum(len(s["seg"]) for s in real)
            severity = "high" if sensitive else "medium" if size >= 6 else "low"
            if changed:
                message = f"원본 '{_clip(hit, 0, 60)}'이(가) 결과에서 '{_clip(produced, 0, 60)}'(으)로 다릅니다."
                self.coverage.changed.update(s["line"] for s in real if s["produced"] and s["line"])
            elif hit == plain.strip():
                message = f"원본 {line.ref}의 글이 결과에 없습니다(있어야 할 자리: 결과 줄 {target_line} 근처)." if target_line else f"원본 {line.ref}의 글이 결과에 없습니다."
            else:
                message = f"원본 '{_clip(hit, 0, 60)}'이(가) 결과에 없습니다."
        outcome["spot"] = self.spot_entry(unit, severity, kind, message, line.ref, target_line, plain, hit,
                                          self.result_text(target_line, shown[0]["produced"]), produced,
                                          "before" if hit == plain.strip() and not produced else "same")
        return outcome

    def spot_entry(self, unit, severity, kind, message, ref, line, source, source_hit, result, result_hit, result_role="same") -> dict:
        """result_role: 결과 문맥이 그 줄 자체(same)인지, 빠진 글이 있어야 할 자리의 앞 줄(before)인지."""
        center = fold(source).find(source_hit.split(" … ")[0]) if source_hit else 0
        return {"severity": severity, "kind": kind, "message": message, "unit": unit.key, "label": unit.label,
                "page": unit.page, "sheet": unit.sheet, "cell": None, "ref": ref, "line": line, "line_end": line,
                "source": _clip(source, max(center, 0)), "source_hit": source_hit, "result": result, "result_hit": result_hit,
                "result_role": result_role}

    def _row_cells(self, n: int) -> list[str]:
        return self.view.table_row(n)[1]

    def _diff_row(self, unit: SourceUnit, index: _Index, line, plain: str, c: str, anchor: int | None) -> dict | None:
        """원본 표 행을 결과 표 행과 칸 단위로 맞춘다(칸 순서 바뀜·칸 값 바뀜·빠진 칸·덧붙은 칸). 맞는 결과 행이 없으면 None."""
        wanted = [cell for cell in (value_key(column) for column in line.columns) if cell]
        if len(wanted) < 2:
            return None
        scores: Counter = Counter()
        for norm in {token.norm for token in _tokens(plain)}:
            owners = index.tokens.get(norm)
            if owners and len(owners) <= 400:
                for n in owners:
                    scores[n] += 1.0 / len(owners)
        near = index.position.get(anchor) if anchor is not None else None
        best, best_hits = None, 0.0
        need = Counter(wanted)
        for n, _ in scores.most_common(12):
            if n in self._supplement or not self.raw[n - 1].lstrip().startswith("|") or _SEPARATOR.match(self.raw[n - 1]):
                continue
            got = Counter(cell for cell in self._row_cells(n) if cell)
            hits = sum((need & got).values())
            close = near is not None and abs(index.position[n] - near) <= 2
            if hits < max(2, 0.5 * len(wanted)) or (not close and hits < len(wanted) - 2):
                continue  # 다른 행: 빠진 행을 닮은 다른 행에 붙이지 않는다
            if self.coverage.full(n):
                continue  # 이미 다른 원본 행과 맞춘 결과 행
            hits += 0.5 if close else 0
            if hits > best_hits:
                best, best_hits = n, hits
        if best is None:
            return None
        got_cells = [cell for cell in self._row_cells(best) if cell]
        outcome = {"best": best, "missing": 0, "spot": None, "equal": []}
        if got_cells == wanted:
            self.coverage.cover(index, index.start[best], index.start[best] + len(compact(self.plain[best])))
            return outcome
        problems: list[tuple[str, str, str]] = []  # (종류, 원본 칸, 결과 칸)
        if Counter(got_cells) == need:
            moved = [(a, b) for a, b in zip(wanted, got_cells) if a != b]
            problems.append(("swapped", " · ".join(a for a, _ in moved[:4]), " · ".join(b for _, b in moved[:4])))
        else:
            ops = SequenceMatcher(None, wanted, got_cells, autojunk=False).get_opcodes()
            deleted = [cell for tag, i1, i2, _, _ in ops if tag == "delete" for cell in wanted[i1:i2]]
            inserted = [cell for tag, _, _, j1, j2 in ops if tag == "insert" for cell in got_cells[j1:j2]]
            for tag, i1, i2, j1, j2 in ops:
                if tag == "equal":
                    continue
                left, right = wanted[i1:i2], got_cells[j1:j2]
                if tag == "replace" and "".join(left) == "".join(right):
                    continue  # 칸이 합쳐지거나 나뉨(글은 같음)
                if tag == "replace":
                    for k in range(max(len(left), len(right))):
                        a = left[k] if k < len(left) else ""
                        b = right[k] if k < len(right) else ""
                        problems.append(("changed" if a and b else "missing" if a else "added", a, b))
                elif tag == "delete":
                    problems.extend(("swapped" if cell in inserted else "missing", cell, "") for cell in left)
                else:
                    problems.extend(("added", "", cell) for cell in right if cell not in deleted)
        if not problems:
            self.coverage.cover(index, index.start[best], index.start[best] + len(compact(self.plain[best])))
            return outcome
        self.coverage.changed.add(best)
        missing_chars = sum(len(a) for kind, a, _ in problems if kind in ("changed", "missing"))
        outcome["missing"] = missing_chars
        critical = any(_sensitive(a + b) or any(_verdict(t.norm) for t in _tokens(a + " " + b)) for _, a, b in problems)
        kinds = {kind for kind, _, _ in problems}
        names = {"changed": "값이 다른 칸", "missing": "빠진 칸", "added": "원본에 없는 칸", "swapped": "자리가 바뀐 칸"}
        described = "; ".join(
            f"{names[kind]} " + (f"'{_clip(a, 0, 30)}' → '{_clip(b, 0, 30)}'" if a and b else f"'{_clip(a or b, 0, 30)}'")
            for kind, a, b in problems[:4]) + (f" 외 {len(problems) - 4}곳" if len(problems) > 4 else "")
        kind = "changed" if "changed" in kinds else "cell_swapped" if kinds == {"swapped"} else "missing" if "missing" in kinds else "added"
        first = problems[0]
        outcome["spot"] = self.spot_entry(unit, "high" if critical else "medium", kind,
                                          f"원본 {line.ref}의 표 행이 결과 행과 칸 단위로 다릅니다: {described}.",
                                          line.ref, best, plain, first[1], self.result_text(best, first[2]), first[2])
        return outcome

    def _hidden_share(self, lines: list[tuple], verbatim: set[int]) -> float:
        """숨긴 단위가 결과에 들어갔는지: 보이는 단위에 없는 줄 중 결과에 그대로 있는 비율. 초안 슬라이드처럼 보이는 쪽과 거의 같은
        숨긴 단위는 같은 줄이 보이는 쪽 결과로 찾아지고 다른 줄이 '바뀜'으로 맞춰지므로 그 줄들로 넣었는지 판단하지 않는다."""
        if self._shown_compact is None:
            self._shown_compact = "\n".join(compact(line.text) for u in self.source.units if u.kind != "hidden" for line in u.lines)
        distinct = [(position, c) for position, (_, _, c) in enumerate(lines) if c not in self._shown_compact]
        total = sum(len(c) for _, c in distinct)
        return sum(len(c) for position, c in distinct if position in verbatim) / total if total else 0.0

    def _check_cells(self, unit: SourceUnit) -> dict:
        index, located = self._index_for(unit) if unit.lines else (self.whole, False)
        checked = self.cells.check(unit, index, located)
        self.spots.extend(checked.findings)
        if checked.hidden:
            self.hidden_missing.append(unit.label)
        return checked.stats


def verify(source: SourceText, markdown: str, locations: list[dict], parser: str | None, fmt: str,
           evidence: dict | None = None) -> dict:
    return Verifier(source, markdown, locations, parser, fmt, evidence).run()


def _names(labels: list[str]) -> str:
    return ", ".join(labels[:6]) + (f" 외 {len(labels) - 6}개" if len(labels) > 6 else "")


def image_only(markdown: str, fmt: str, parser: str | None) -> dict:
    lines = [n for n, line in enumerate(markdown.split("\n"), start=1) if compact(result_plain(line))]
    spots = []
    if lines:
        sample = markdown.split("\n")[lines[0] - 1]
        spots.append({"key": "S1", "severity": "high", "kind": "image_ocr", "unit": "image", "label": "이미지", "page": None,
                      "sheet": None, "cell": None, "ref": "이미지", "line": lines[0], "line_end": lines[-1], "source": "",
                      "source_hit": "", "result": _clip(sample), "result_hit": "", "result_role": "same", "source_layer": "ocr_model",
                      "message": f"이미지 원본은 글자 층이 없습니다. 결과 글자 {len(lines)}줄은 OCR 모델이 읽은 것이라 원본 그림과 사람이 대조해야 합니다."})
    assign_ids(spots)
    priority(spots, {"image": 0})
    return {"method": "이미지(글자 층 없음)", "format": fmt.upper(), "parser": parser or "", "rule_version": rule_key(),
            "source_layer": "image", "summary": {
                "units": 1, "checked": 0, "source_chars": 0, "matched_chars": 0, "coverage": None, "spots": len(spots),
                "high": len(spots), "medium": 0, "low": 0, "scan_units": 1},
            "units": [{"key": "image", "label": "이미지", "page": None, "sheet": None, "kind": "scan", "note": "글자 층 없음",
                       "source_chars": 0, "matched_chars": 0, "coverage": None, "numbers_missing": 0, "numbers_extra": 0,
                       "spots": len(spots), "state": "scan", "result_lines": [lines[0], lines[-1]] if lines else []}],
            "spots": spots, "spots_total": len(spots), "top": [s["key"] for s in spots], "notes": [],
            "reasons": [reason("image_only", "이미지 원본은 글자 층이 없어 기계 대조 근거가 없습니다. 원본 그림과 사람이 대조해야 합니다.")],
            "checks": [{"id": "preserved", "label": "본문 글자 보존", "state": "unverified", "method": "이미지(글자 층 없음)",
                        "source_layer": "image", "derived_from": "none", "units": 1, "checked": 0, "excluded": 0, "unverified": 1}],
            "contract": False}
