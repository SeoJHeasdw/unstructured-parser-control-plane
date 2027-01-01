"""파싱 결과를 원본 글자(source_text)와 자동으로 대조해 사람이 봐야 할 곳(의심 지점, S번호)을 고른다. 판정이 아니라 후보다."""
from __future__ import annotations

from collections import Counter
import logging

from app.formats import MODERN
from app.legacy_office import reading_format
from app.qc import assign_ids, finalize, priority, reason, rule_key
from app.source_text import SourceText, SourceUnit
from app.verify_rules import pictures
from app.verify_rules.cells import CellRule
from app.verify_rules.chart import check_chart
from app.verify_rules.csv_grid import check_csv_grid
from app.verify_rules.mail_alternative import check_alternative
from app.verify_rules.normalize import clip, compact, result_plain, source_line
from app.verify_rules.pdf_layout import check_layout, check_model_tables
from app.verify_rules.result import Coverage, ResultIndex, ResultView
from app.verify_rules.result_only import check_result_only
from app.verify_rules.text import TextRule
from app.witness import look

logger = logging.getLogger(__name__)

SEVERITY = ("high", "medium", "low")
MAX_SPOTS = 400
MAX_FINDINGS = 20_000


class Verifier:
    """문서 하나의 자동 대조: 결과를 대조할 형태로 읽고(ResultView), 원본 단위마다 형식에 맞는 규칙(verify_rules)을 부른 뒤
    결과에만 있는 글·그림 규칙을 돌리고, 판정 근거를 모아 의심점을 한 단계(qc.finalize)에서 확정한다."""

    def __init__(self, source: SourceText, markdown: str, locations: list[dict], parser: str | None, fmt: str,
                 evidence: dict | None = None):
        self.source, self.parser = source, parser or ""
        self.evidence = evidence or {}
        self.original_fmt, self.fmt = fmt.upper(), reading_format(fmt, evidence)  # 구형 Office는 새 형식 사본의 기준으로 대조한다
        self.markdown = markdown
        self.reasons: list[dict] = []
        self.checks: list[dict] = []
        self.contract = False           # 형식 계약(통과 후보 기준)을 모두 채웠는지
        self.hidden_pages: list[str] = []
        self.hidden_conflicts = 0
        self.hidden_agreed = 0
        self.chart_tally = Counter()
        self.chart_partial: list[str] = []
        self.view = ResultView(source, markdown, locations, self.fmt)
        self.notes: list[str] = []
        self.spots: list[dict] = []
        self.units: list[dict] = []
        self.whole = ResultIndex(list(self.view.plain), self.view.plain)
        self.unlocated: list[str] = []
        self.hidden_missing: list[str] = []
        self.unread_result_lines = 0                       # 원본을 상한까지만 읽어 대조하지 않은 결과 줄·행
        if source.truncated and not self.view.located:
            # 원본을 앞부분만 읽었으면 결과도 그 범위까지만 본다. 결과 전체와 세면 뒤쪽의 같은 글 때문에 앞의 차이를 놓친다.
            cut = self._read_cut()
            if cut is not None:
                self.unread_result_lines = sum(1 for n in self.view.plain if n > cut and compact(self.view.plain[n]))
                self.whole = ResultIndex([n for n in self.view.plain if n <= cut], self.view.plain)
        self.coverage = Coverage(self.view)
        self.cells = CellRule(self.view, self.source, self.fmt)
        self.text = TextRule(self.view, self.coverage, self.source, self.fmt, self.parser, self.evidence, self.whole)

    def _read_cut(self) -> int | None:
        """원본에서 읽은 마지막 줄들이 끝나는 결과 줄. 찾지 못하면 None(결과 전체와 대조)."""
        tail = [c for c in (compact(source_line(line, self.fmt)) for unit in self.source.units for line in unit.lines[-3:]) if c][-3:]
        probe = "".join(tail)
        if len(probe) < 8:
            return None
        at = self.whole.text.rfind(probe)
        return self.whole.line_at(at + len(probe) - 1) if at >= 0 else None

    def _index_for(self, unit: SourceUnit) -> tuple[ResultIndex, bool]:
        """단위의 결과 줄 색인. 위치가 기록된 결과인데 이 단위의 영역이 없으면 결과 전체와 대조하고 판정 근거(unlocated)에 남긴다."""
        if self.view.located and unit.key in self.view.regions:
            return ResultIndex(self.view.regions[unit.key], self.view.plain), True
        if self.view.located and unit.lines and unit.kind not in ("scan", "hidden") and unit.key != "headers":     # 시트 머리말은 제자리가 없어 늘 결과 끝에 있다
            self.unlocated.append(unit.label)
        return self.whole, False

    def run(self) -> dict:
        furniture = self.text.furniture()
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
            self.notes.append("이 결과는 원본과 같은 PDF 글자 층으로 파싱했습니다(pdf-text). 글자를 견준 것만으로는 누락이 거의 드러나지 않으니 "
                              "'다른 근거로 다시 본 것'에서 '확인 못 함'이 남은 항목은 원문 대조로 사람이 확인하세요.")
        if self.fmt in ("XLSX", "XLSM"):
            self.notes.append("파서도 같은 저장 값(openpyxl)을 읽습니다. 빠진 시트·행·칸과 표기 차이를 찾는 데 쓰입니다.")
        if furniture:
            self.notes.append(f"쪽마다 반복되는 줄 {len(furniture)}종(머리말·꼬리말·쪽 번호)은 대조에서 뺐습니다.")
        if self.unlocated:
            self.notes.append("결과 줄의 원문 위치가 기록되지 않은 " + ", ".join(self.unlocated[:6]) + (f" 외 {len(self.unlocated) - 6}개" if len(self.unlocated) > 6 else "")
                              + "은(는) 문서 전체와 대조했습니다.")
        if self.hidden_missing:
            self.notes.append("원본에서 숨긴 " + ", ".join(self.hidden_missing[:6]) + "의 내용은 결과에 없습니다(파서는 화면에 보이지 않는 시트·슬라이드·메일 대체 본문을 넣지 않음). 필요하면 원본에서 확인하세요.")
        if self.text.supplement_hits:
            self.notes.append(f"원래 위치가 아니라 결과 끝의 '보충 추출'에서만 찾은 글 {self.text.supplement_hits}곳이 있습니다(충실도 경고 supplement).")
        if self.view.located is False and self.fmt in ("PDF", "PPTX", "PPTM", "XLSX", "XLSM") and any(u.lines for u in self.source.units):
            self.notes.append("결과에 원문 위치(쪽·시트)가 기록되지 않아 단위 구분 없이 문서 전체와 대조했습니다.")
        if self.source.truncated:
            self.notes.append("원본이 커서 앞부분만 대조했습니다." + (f" 결과의 뒤쪽 {self.unread_result_lines:,}줄(행)은 대조하지 않았습니다(의심점으로도, 확인으로도 세지 않음)."
                                                               if self.unread_result_lines else ""))
        self.notes.extend(self.source.notes)
        self._judge()
        self._witness()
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
        return {"method": self.source.method, "format": self.original_fmt, "parser": self.parser, "rule_version": rule_key(),
                "source_layer": self.source.layer, "summary": summary, "units": self.units, "spots": spots,
                "spots_total": len(spots) + dropped, "omitted": dropped, "top": [entry["key"] for entry in top[:20]], "notes": self.notes,
                "reasons": self.reasons, "checks": self.checks, "contract": self.contract}

    def _witness(self) -> None:
        """파서와 다른 근거로 다시 본 결과. 원본 글자와의 대조와 따로 돌고, 실패해도 대조는 그대로 남는다."""
        try:
            report = look(self.source, self.view, self.original_fmt, self.evidence)
        except Exception as exc:  # noqa: BLE001 — 추가 검증의 실패가 대조를 막지 않는다
            logger.warning("Witness check failed (%s)", type(exc).__name__)
            self.checks.append({"id": "witness", "label": "다른 근거로 다시 보기", "state": "unverified", "detail": f"확인하지 못했습니다({type(exc).__name__})."})
            return
        if report is None:
            return
        for spot in report.findings:
            spot["source_layer"] = "rendered_pixels" if self.original_fmt == "PDF" else "raw_xml"
        already = _already_told(self.spots)
        self.spots.extend(spot for spot in report.findings if not already(spot))        # 되풀이하지 않은 것도 항목의 수에는 남는다
        self.checks.extend(report.checks)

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
            self.reasons.append(reason("source_garbled", f"원본 글자 층이 깨졌거나 글의 일부가 그림으로 그려진 {_names(garbled)}: 자동 대조를 할 수 없습니다."))
        if hidden_layer:
            agreed = f" 그림 OCR과 값이 같은 그림 {self.hidden_agreed}개도 모델 판독이라 운영 승인 근거로 쓰지 않습니다." if self.hidden_agreed else ""
            self.reasons.append(reason("hidden_layer", f"그림 위의 보이지 않는 글자 층에서 읽은 {_names(hidden_layer)}: 결과와 대조 기준이 같은 숨은 층이라 "
                                       "화면에 보이는 값과 같은지 확인되지 않았습니다." + agreed))
        if self.source.truncated:
            self.reasons.append(reason("truncated", "원본이 커서 앞부분만 대조했습니다." + (f" 결과의 뒤쪽 {self.unread_result_lines:,}줄(행)은 확인하지 않은 범위입니다."
                                                                                 if self.unread_result_lines else ""), unread=self.unread_result_lines))
        if self.unlocated or (self.view.located is False and self.fmt in ("PDF", "PPTX", "PPTM", "XLSX", "XLSM") and any(u.lines for u in self.source.units)):
            self.reasons.append(reason("unlocated", "결과 줄의 원문 위치가 없는 단위는 문서 전체와 대조해 빠짐·순서를 단위별로 확인하지 못했습니다."))
        if self.hidden_missing:
            self.reasons.append(reason("hidden_excluded", f"원본에서 숨긴 {_names(self.hidden_missing)}는 결과에 없고 대조에서 뺐습니다. 필수 범위인지 업무 기준으로 정하세요.",
                                       blocking=False))
        if self.text.supplement_hits:
            self.reasons.append(reason("supplement", f"결과 끝 '보충 추출'에서만 찾은 글 {self.text.supplement_hits}곳: 원래 위치가 아닙니다.", blocking=False))
        if self.fmt == "PDF" and self.parser == "pdf-text":
            self.reasons.append(reason("shared_layer", "결과와 대조 기준이 같은 PDF 글자 층입니다. 이 대조는 글자가 전달됐는지만 봅니다. "
                                       "표의 칸·화면의 글자·글자 모양·읽는 순서는 '다른 근거로 다시 본 것'에 일치로 센 만큼만 확인했습니다."))
        if self.fmt in ("XLSX", "XLSM"):
            self.reasons.append(reason("shared_layer", "파서와 대조 기준이 같은 저장 값입니다. 빠진 시트·행·칸은 찾지만 저장 값 자체가 맞는지는 확인하지 않습니다.",
                                       blocking=False))
        if self.original_fmt in MODERN:
            self.reasons.append(reason("shared_layer", f"파서와 대조 기준이 같은 새 형식 사본입니다({self.original_fmt} → {self.fmt}). 사본에서 빠진 글은 찾지만, "
                                       "구형 파일을 사본으로 옮긴 것이 맞는지는 원본과 사람이 확인해야 합니다."))
        if self.fmt == "MSG":
            self.reasons.append(reason("shared_layer", "파서와 대조 기준이 같은 MSG 속성 스트림입니다. 빠진 헤더·본문 줄·첨부는 찾지만 속성 값 자체가 맞는지는 확인하지 않습니다.",
                                       blocking=False))
        if self.fmt == "ZIP":
            self.reasons.append(reason("shared_layer", "파서와 대조 기준이 같은 ZIP 목차입니다. 이 대조는 파일 이름과 크기만 봅니다. 내용은 꺼낸 문서마다 따로 대조합니다.",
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
        independent = not (self.fmt == "PDF" and self.parser == "pdf-text") and self.fmt not in ("XLSX", "XLSM", "MSG", "ZIP") and self.original_fmt not in MODERN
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
                                "detail": ("" if visible == "unverified" else "레이아웃 모델의 결과를 글자 층과 대조했습니다. ")
                                          + "쪽 그림에서 글자를 새로 읽지는 않습니다. 표의 칸·글자의 자국과 모양·읽는 순서를 본 결과는 각 항목에 있습니다."})

    def _check_text(self, unit: SourceUnit, furniture: set[str]) -> dict:
        index, located = self._index_for(unit)
        checked = self.text.check(unit, index, located, furniture)
        self.spots.extend(checked.findings)
        if unit.layout and self.parser == "pdf-text":
            self.spots.extend(check_layout(unit, self.view, index.numbers))
        if asked := (self.evidence.get("model_checks") or {}).get(str(unit.page), {}).get("tables"):
            self.spots.extend(check_model_tables(unit, self.view, index.numbers, asked))
        if checked.hidden:
            self.hidden_missing.append(unit.label)
        if checked.unread is not None:
            self.unread_result_lines = max(self.unread_result_lines, checked.unread)
        if checked.hidden_layer is not None:
            self.hidden_pages.append(unit.label)
            self.hidden_agreed += checked.hidden_layer.agreed
            self.hidden_conflicts += checked.hidden_layer.conflicts
        return checked.stats

    def _check_cells(self, unit: SourceUnit) -> dict:
        index, located = self._index_for(unit) if unit.lines else (self.whole, False)
        checked = self.cells.check(unit, index, located)
        self.spots.extend(checked.findings)
        if checked.hidden:
            self.hidden_missing.append(unit.label)
        return checked.stats


def _already_told(spots: list[dict]):
    """원본 글자와의 대조가 이미 알린 글이나 구조를 의심한다고 알린 줄을 검증기가 또 알리는지."""
    gone: dict[str, list[str]] = {}
    wrong: dict[int, list[str]] = {}
    shaky: dict[str, list[tuple[int, int, Counter]]] = {}
    cells = {(s["unit"], s["cell"]) for s in spots if s["kind"] in ("cell_changed", "cell_moved", "cell_missing") and s.get("cell")}
    for spot in spots:
        gone.setdefault(spot["unit"], []).append(compact(spot["source_hit"]))
        wrong.setdefault(spot["line"] or 0, []).append(compact(spot["result_hit"]))
        if spot["kind"].endswith("_layout") and spot["line"]:
            shaky.setdefault(spot["unit"], []).append((spot["line"], spot["line_end"] or spot["line"], Counter(compact(spot["result"]))))

    def told(spot: dict) -> bool:
        if spot["kind"] == "cell_value":
            return (spot["unit"], spot["cell"]) in cells
        if spot["kind"] == "value_swapped":
            return any(spot["result_hit"] in text for text in wrong.get(spot["line"], ()))
        if spot["kind"] not in ("drawn_missing", "part_missing", "not_drawn"):
            return False
        lost = spot["kind"] != "not_drawn"
        hit = compact(spot["source_hit"] if lost else spot["result_hit"])
        held = gone.get(spot["unit"], ()) if lost else wrong.get(spot["line"] or 0, ())
        if hit and any(text and (hit in text or text in hit) for text in held):
            return True
        return any(not Counter(hit) - letters if lost else first <= (spot["line"] or 0) <= last for first, last, letters in shaky.get(spot["unit"], ()))
    return told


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
                      "source_hit": "", "result": clip(sample), "result_hit": "", "result_role": "same", "source_layer": "ocr_model",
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
