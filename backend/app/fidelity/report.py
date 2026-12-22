"""원본 인벤토리와 파싱 결과를 대조해 손실을 보고하고, 본문에서 빠진 도형·SVG 글자를 결과 끝 '보충 추출' 구획에 붙인다."""
import re
import unicodedata

from app.models import ResultLocation
from app.notices import fidelity_notice
from app.textnorm import compatibility_form, special_counts

SUPPLEMENT_MARK = "<!-- docops:supplement -->"
_KIND_LABEL = {"floating_text": "글상자", "svg_text": "SVG 글자", "metafile_text": "도형 그림 글자", "image_ocr": "그림 OCR", "image_description": "그림 설명 · 모델 생성",
               "shape_links": "도형 연결",
               "section_text": "머리말·꼬리말", "footnote": "각주·미주", "formula": "수식 원문"}


_PART = re.compile(r"\s*\S+\.xml\b|\s*문단 \d+$")


def _place(item: dict) -> str:
    """보충한 글이 원본의 무엇인지. 머리말·각주는 파일 속 부분 이름과 문단 번호를 빼고 '머리말'·'각주 1'만 적는다."""
    label = _KIND_LABEL.get(item["kind"], item["kind"])
    if item["kind"] in ("section_text", "footnote") and not item.get("sheet"):
        return _PART.sub("", _PART.sub("", item["location"])).strip() or label
    return f"{label} · {item['location']}"


def _compact(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("\\", "")
    return re.sub(r"\s+", "", text)


def _examples(counter: dict[str, int], limit: int = 6) -> str:
    return ", ".join(f"{ch}×{n}" for ch, n in sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:limit])


_PICTURE_AT = re.compile(r"!([A-Z]{1,3}\d+)(?:(?::[A-Z]{1,3}\d+)? 도형| 칸 안 그림)$")


def place_picture_text(markdown: str, locations, items: list[dict]) -> tuple[str, set[int]]:
    """통합문서 셀 위 그림·칸 안 그림의 OCR 글을 파서가 그 칸에 남긴 '[그림 A1]' 자리에 넣는다(같은 시트 줄에서 앞의 자리부터).
    (바꾼 결과, 넣은 항목 번호). 자리가 없는 그림은 보충 추출로 간다."""
    from app.xlsx_controls import PICTURE_MARK
    sheets: dict[int, str] = {}
    for location in locations or []:
        sheet = location.get("sheet") if isinstance(location, dict) else location.sheet
        start = location.get("start_line") if isinstance(location, dict) else location.start_line
        end = location.get("end_line") if isinstance(location, dict) else location.end_line
        for number in range(start, end + 1):
            sheets.setdefault(number, sheet)
    lines = markdown.split("\n")
    placed: set[int] = set()
    for index, item in enumerate(items):
        found = _PICTURE_AT.search(item.get("location") or "")
        if item["kind"] != "image_ocr" or not item.get("sheet") or not found:
            continue
        mark = PICTURE_MARK.format(cell=found.group(1))
        number = next((n for n, line in enumerate(lines, start=1) if mark in line and sheets.get(n) == item["sheet"]), None)
        if number is None:
            continue
        text = " / ".join(part.strip() for part in item["text"].splitlines() if part.strip())
        if lines[number - 1].lstrip().startswith("|"):
            text = text.replace("|", "\\|")
        lines[number - 1] = lines[number - 1].replace(mark, f"[그림 OCR] {text}", 1)
        placed.add(index)
    return "\n".join(lines), placed


def assess(inventory: dict, markdown: str, prepared: dict | None = None, result_locations=None) -> tuple[str, list[ResultLocation], list[str], dict]:
    """(보충한 결과, 보충 줄 위치, 경고, 보고서). result_locations: 결과 줄의 원문 위치(통합문서 그림 OCR을 그 칸 자리에 넣는 데 쓴다)."""
    items = inventory.get("items", [])
    markdown, placed = place_picture_text(markdown, result_locations, items)
    compact_output = _compact(markdown)
    missing_items = []
    next_offset = {}
    for index, item in enumerate(items):
        if index in placed:
            continue
        if item["kind"] in {"image_ocr", "image_description", "shape_links", "formula"}:
            missing_items.append(item)
            continue
        key = _compact(item["text"])
        if not key:
            continue
        start = next_offset.get(key, 0)
        match = compact_output.find(key, start) if start >= 0 else -1
        next_offset[key] = match + len(key) if match >= 0 else -1
        if match < 0:
            missing_items.append(item)

    final, locations = markdown, []
    if missing_items:
        base = markdown.rstrip("\n")
        lines = [SUPPLEMENT_MARK, "## 보충 추출: 파서 결과에 없던 원본 글자", ""]
        first = base.count("\n") + 3 if base else 1  # 빈 줄 하나 뒤에 시작
        for item in missing_items:
            text = " / ".join(part.strip() for part in item["text"].splitlines() if part.strip())
            line = f"- [{_place(item)}] {text}"
            if item["kind"] == "section_text" and line in lines:
                continue                    # 첫 쪽·홀짝 쪽마다 따로 둔 같은 머리말
            line_no = first + len(lines)
            lines.append(line)
            if item.get("sheet") and item.get("row"):
                locations.append(ResultLocation(start_line=line_no, end_line=line_no, sheet=item["sheet"], row=item["row"],
                                                column=item.get("column"), columns=item.get("columns")))
            elif item.get("page"):
                locations.append(ResultLocation(start_line=line_no, end_line=line_no, page=item["page"]))
        final = (base + "\n\n" if base else "") + "\n".join(lines)

    # 기대치는 문서 본문·글상자 글자다. SVG 글자는 기대치에 없으므로 보충분 중 글상자만 더해 센다(손실이 가려지지 않게).
    expected = inventory.get("symbols", {})
    found = special_counts(markdown)
    for item in missing_items:
        if item["kind"] in {"floating_text", "section_text", "footnote"}:
            for ch, count in special_counts(item["text"]).items():
                found[ch] = found.get(ch, 0) + count
    lost, normalized = {}, {}
    for ch, count in expected.items():
        gap = count - found.get(ch, 0)
        if gap <= 0:
            continue
        # 호환 형태가 비ASCII로 남으면('℃'→'°C') '바뀜', ASCII로 내려앉으면('²'→'2') 손실.
        compat = compatibility_form(ch)
        if compat and not compat.isascii() and compat in final:
            normalized[ch] = gap
        else:
            lost[ch] = gap

    findings, warnings = [], []

    def finding(code: str, severity: str, count: int, message: str, **detail) -> None:
        findings.append({"code": code, "severity": severity, "count": count, "message": message, **detail})
        if severity == "warning":
            warnings.append(fidelity_notice(code, message))

    total = inventory.get("symbol_total", 0)
    if lost:
        finding("symbol_lost", "warning", sum(lost.values()),
                f"특수기호 {sum(lost.values())}건이 결과에서 빠짐(원문 {total}건): {_examples(lost)}", chars=lost)
    if normalized:
        finding("symbol_normalized", "info", sum(normalized.values()),
                f"특수기호 {sum(normalized.values())}건이 호환 문자로 바뀌었을 수 있음: {_examples(normalized)}", chars=normalized)
    prepared = prepared or {}
    if prepared.get("symbol_font_converted"):
        finding("symbol_font_converted", "info", prepared["symbol_font_converted"],
                f"기호 글꼴 문자 {prepared['symbol_font_converted']}건을 유니코드로 바꿔 파싱함")
    unmapped = inventory.get("symbol_font", {}).get("unmapped", 0)
    if unmapped:
        finding("symbol_font_unmapped", "warning", unmapped,
                f"유니코드로 바꿀 수 없는 기호 글꼴 문자 {unmapped}건(Wingdings 등)은 결과에서 빠졌을 수 있음",
                examples=inventory["symbol_font"].get("examples", [])[:10])
    if prepared.get("scripts_converted"):
        finding("script_converted", "info", prepared["scripts_converted"],
                f"위·아래첨자 {prepared['scripts_converted']}건을 유니코드 첨자로 바꿔 파싱함(예: m², 10⁻³)")
    scripts = inventory.get("scripts", {})
    if not prepared and scripts.get("converted"):
        finding("script_flattened", "warning", scripts["converted"],
                f"위·아래첨자 {scripts['converted']}건이 일반 글자로 붙었을 수 있음(예: m² → m2)")
    if scripts.get("flattened"):
        sample = ", ".join(f"{e.get('context', '')}[{e['text']}]" for e in scripts.get("examples", [])[:3])
        finding("script_unconvertible", "warning", scripts["flattened"],
                f"유니코드로 바꿀 수 없는 첨자 {scripts['flattened']}건은 앞 글자에 붙어 나옴: {sample}",
                examples=scripts.get("examples", [])[:10])
    compact_final = _compact(final)
    low = [entry for entry in inventory.get("low_contrast", []) if _compact(entry["text"]) and _compact(entry["text"]) in compact_final]
    if low:
        total_low = len(low)
        finding("low_contrast_text", "warning", total_low,
                f"흰색에 가까운 글자 {total_low}건이 본문에 포함됨(숨은 메모·워터마크일 수 있음): {low[0]['text'][:30]}",
                examples=low[:10])
    hidden = inventory.get("hidden", [])
    shown_hidden = [entry for entry in hidden if _compact(entry["text"]) in compact_output]
    if shown_hidden:
        finding("hidden_text_included", "warning", len(shown_hidden), f"숨김 서식 글자 {len(shown_hidden)}건이 본문에 포함됨", examples=shown_hidden[:10])
    elif hidden:
        finding("hidden_text", "info", inventory.get("hidden_total", len(hidden)), f"숨김 서식 글자 {inventory.get('hidden_total', len(hidden))}건은 결과에서 제외됨")
    if inventory.get("hidden_sheets"):
        finding("hidden_sheets", "info", len(inventory["hidden_sheets"]), f"숨긴 시트 {len(inventory['hidden_sheets'])}개가 있음",
                sheets=inventory["hidden_sheets"][:20])
    merged_total = inventory.get("merged_total", 0)
    if merged_total:
        finding("merged_cells", "warning", merged_total,
                f"병합 셀 {merged_total}개: 결과 표에서 세로로 병합된 값은 행마다 반복됨(가로 병합은 맨 왼쪽 칸에만, 원 범위는 보고서 참고)",
                examples=inventory.get("merged", [])[:20])
    if missing_items:
        finding("supplemented", "warning", len(missing_items),
                f"원문에서 읽은 보충 항목 {len(missing_items)}건을 끝의 '보충 추출'에 덧붙임(원래 위치 아님)")
    images = inventory.get("images", {})
    raster = images.get("raster", 0) + images.get("raster_in_svg", 0)
    ocr = inventory.get("ocr") or {}
    attempted = ocr.get("attempted", 0)
    if attempted:
        finding("image_ocr", "info", attempted,
                f"그림 OCR {attempted}건 중 글자 인식 {ocr['recognized']}건, 미검출 {ocr['empty']}건, 실패 {ocr['failed']}건. 내장 원본 그림을 읽어 잘림·겹침이 적용된 화면과 범위가 다를 수 있음", ocr=ocr)
        if ocr["empty"] or ocr["failed"] or ocr["low_confidence"]:
            finding("image_ocr_review", "warning", attempted,
                    f"그림 OCR 검토 필요: 미검출 {ocr['empty']}건, 실패 {ocr['failed']}건, 낮은 신뢰도 영역 {ocr['low_confidence']}건")
    raster -= attempted - images.get("metafile_ocr", 0)
    if raster:
        nested = images.get("in_groups", 0) + images.get("in_text_boxes", 0) + images.get("in_objects", 0) + images.get("raster_in_svg", 0)
        finding("images_not_read", "warning", raster,
                f"래스터 그림 {raster}개(겹침·그룹·SVG 속 {nested}개)는 OCR 미적용으로 그림 속 글자를 추출하지 않음", images=images)
    if images.get("metafile_unread"):
        finding("metafiles_not_read", "warning", images["metafile_unread"],
                f"EMF·WMF 그림 {images['metafile_unread']}개는 글자를 읽지 못함(파일에 글자로 들어 있지 않거나 이 PC에서 그릴 수 없음). 도식이면 원본에서 확인해야 함")

    report = {
        "version": 1,
        "symbols": {"expected": total, "found": sum(found.get(ch, 0) for ch in expected), "lost": lost, "normalized": normalized,
                    "top": dict(list(expected.items())[:30])},
        "prepared": prepared or None,
        "findings": findings,
        "supplemented": len(missing_items),
        "notes": inventory.get("notes", []),
    }
    warnings.extend(inventory.get("notes", [])[:10])
    return final, locations, warnings, report
