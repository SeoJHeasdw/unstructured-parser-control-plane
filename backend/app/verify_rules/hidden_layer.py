"""자동 대조 규칙: PDF 그림 위의 보이지 않는 글자 층(렌더 모드 3)과 보이는 글자가 하나도 없는 쪽의 글자. 파서(pdf-text)와 원본 글자가 같은 숨은 층을 읽어 글자는 늘 '일치'하므로,
화면에 보이는 값인지는 같은 그림의 OCR과 항목·값·단위를 한 벌로 맞춰 본다.

- 읽는 증거: 원본 글자 쪽 단위의 숨은 층 묶음(`SourceUnit.regions`: 글·글자 수·상자), 그 쪽의 결과 줄과 그 안의 `[그림 속 글자]` 묶음,
  PDF 실행 근거의 그림별 OCR(`evidence.picture_ocr`, 상자가 겹치는(IoU ≥ 0.5) 그림과만 짝짓고 근거가 없으면 쪽에 묶음·OCR이 하나씩일 때만).
- 만드는 발견: `hidden_conflict`(높음) — 같은 그림 OCR과 항목·값·단위가 다름(`conflicts` 목록). `hidden_layer`(값이 있으면 높음, 없으면 중간) —
  OCR 짝이 없거나 항목 대응을 정할 수 없어 화면 값이 확인되지 않음. 둘 다 원본 층은 `pdf_hidden_layer`이고 그림 상자(`bbox`)를 붙인다.
  모두 같으면 발견이 없다(`agreed`로 센다).
- 덮어쓰거나 억제하는 발견: 없다. 다른 규칙의 발견을 읽지 않는다.
- 판정 근거로 넘기는 것: 숨은 층이 있는 쪽(이 함수가 결과를 돌려준 단위), 다름·같음 수. 판정 이유(`hidden_layer`)는 Verifier가 만든다."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import re

from app.verify_rules import finding
from app.verify_rules.normalize import PICTURE_LABEL, THOUSANDS, clip, fold, numbers


@dataclass
class HiddenLayerCheck:
    findings: list[dict] = field(default_factory=list)
    agreed: int = 0
    conflicts: int = 0


def check_hidden_layer(unit, view, lines: list[int], evidence: dict) -> HiddenLayerCheck | None:
    """숨은 층 묶음이 없는 쪽은 None. lines: 이 쪽의 결과 줄(위치가 없으면 결과 전체)."""
    if not unit.regions:
        return None
    out = HiddenLayerCheck()
    blocks: list[str] = []          # 결과 줄의 '[그림 속 글자]' 묶음
    current: list[str] | None = None
    for n in lines:
        raw = view.raw[n - 1]
        if PICTURE_LABEL in raw:
            current = []
            blocks.append("")
            continue
        if current is not None and not raw.strip():
            current = None
        elif current is not None:
            blocks[-1] = (blocks[-1] + "\n" + view.plain[n]).strip()
    by_box = ((evidence.get("picture_ocr") or {}).get(str(unit.page)) or []) if evidence.get("kind") == "pdf" else []
    for region in unit.regions:
        text = region.get("text") or ""
        hidden = numbers(text)
        if not hidden and (region.get("chars") or 0) < 4:
            continue
        target = next((n for n in lines if hidden and PICTURE_LABEL not in view.raw[n - 1]
                       and any(value in numbers(view.plain[n]) for value in hidden)), lines[0] if lines else None)
        ocr_text, pairing = _same_picture(region, by_box, blocks, len(unit.regions))
        verdict, details = measure_match(text, ocr_text) if ocr_text is not None else ("unpaired", [])
        hit = hidden[0] if hidden else clip(text, 0, 40)
        if verdict == "agree":
            out.agreed += 1
            continue
        if verdict == "conflict":
            out.conflicts += 1
            first = details[0]
            described = "; ".join(f"항목 {d['label'] or '(이름 없음)'} — 숨은 층 {d['hidden']}, 그림 OCR {d['ocr']}" for d in details[:6])
            entry = finding(unit, "high", "hidden_conflict",
                            f"{unit.label} 그림: 보이지 않는 글자 층과 같은 그림의 OCR이 항목·값·단위에서 다릅니다({described}). "
                            "원본 그림에서 실제로 보이는 값을 확인하세요.",
                            ref=f"{unit.label} 그림", line=target, source=clip(text), source_hit=first["hidden_value"],
                            result=view.text_at(target, first["hidden_value"]), result_hit=first["ocr_value"])
            entry["conflicts"] = details[:20]
        else:
            why = {"unpaired": "같은 그림의 OCR 결과가 없어" if pairing == "none" else "이 묶음이 어느 그림 OCR과 짝인지 정할 수 없어",
                   "unaligned": "같은 그림의 OCR과 항목·값·단위의 대응을 정할 수 없어",
                   "no_values": "값을 찾지 못해"}.get(verdict, "")
            entry = finding(unit, "high" if hidden else "medium", "hidden_layer",
                            f"{unit.label}{'의 화면에 보이지 않는 글자(투명하거나 바탕과 같은 색)' if region.get('alone') else ' 그림 위의 보이지 않는 글자 층'}에서 읽은 '{clip(text, 0, 60)}'"
                            + (f"의 값 {', '.join(hidden[:6])}" if hidden else "")
                            + f"은(는) 화면에 보이는 값으로 확인되지 않았습니다({why} 파서와 대조가 같은 숨은 층만 읽음). 원본 그림과 대조하세요.",
                            ref=f"{unit.label} 그림", line=target, source=clip(text), source_hit=hit,
                            result=view.text_at(target, hit if hidden else ""), result_hit=hit if hidden else "")
            if ocr_text:
                entry["ocr_text"] = clip(ocr_text, 0, 200)
        entry["source_layer"] = "pdf_hidden_layer"
        entry["bbox"] = region.get("place") or region.get("bbox")
        out.findings.append(entry)
    return out


_MEASURE = re.compile(r"[-+−]?\d+(?:[.,]\d+)*")
_UNIT = re.compile(r"\s*([A-Za-zµμ°℃%‰Ω][A-Za-z0-9µμ°℃%‰Ω/·²³⁻]{0,7})")
_LABEL_WORD = re.compile(r"[^\W\d_][\w\-]*")


def measurements(text: str) -> list[dict]:
    folded = fold(text)
    out, cursor = [], 0
    for match in _MEASURE.finditer(folded):
        if match.start() < cursor:
            continue
        label = " ".join(_LABEL_WORD.findall(folded[cursor:match.start()])[-3:]).casefold()
        unit_match = _UNIT.match(folded, match.end())
        unit = unit_match.group(1) if unit_match else ""
        cursor = unit_match.end() if unit_match else match.end()
        raw = match.group(0).replace("−", "-")
        value = raw.replace(",", "") if THOUSANDS.fullmatch(raw.lstrip("+-")) else raw.replace(",", ".")
        out.append({"label": label, "value": value, "unit": unit.casefold().replace("°c", "℃").replace("μ", "µ"), "text": (raw + (" " + unit if unit else "")).strip()})
    return out


def _same_number(a: str, b: str) -> bool:
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
    except ValueError:
        return a == b


def measure_match(hidden_text: str, ocr_text: str) -> tuple[str, list[dict]]:
    """돌려주는 값: agree · conflict(차이 목록) · unaligned · no_values."""
    left, right = measurements(hidden_text), measurements(ocr_text)
    if not left:
        return "no_values", []
    labels_l, labels_r = [m["label"] for m in left], [m["label"] for m in right]
    unique = all(labels_l) and len(set(labels_l)) == len(labels_l) and all(labels_r) and len(set(labels_r)) == len(labels_r)
    if unique and set(labels_l) == set(labels_r):
        pairs = [(m, next(o for o in right if o["label"] == m["label"])) for m in left]
    elif labels_l == labels_r and len(left) == len(right):
        pairs = list(zip(left, right))
    else:
        return "unaligned", []
    details = [{"label": a["label"], "hidden": a["text"], "ocr": b["text"], "hidden_value": a["value"], "ocr_value": b["value"]}
               for a, b in pairs if not (_same_number(a["value"], b["value"]) and a["unit"] == b["unit"])]
    return ("conflict", details) if details else ("agree", [])


def _overlap_share(a, b) -> float:
    inter = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _same_picture(region: dict, by_box: list[dict], blocks: list[str], regions: int) -> tuple[str | None, str]:
    """돌려주는 값: (같은 그림의 OCR 글 또는 None, 짝지은 방법)."""
    box = region.get("bbox")
    if by_box and box:
        best = max(by_box, key=lambda item: _overlap_share(box, item.get("bbox") or (0, 0, 0, 0)))
        if _overlap_share(box, best.get("bbox") or (0, 0, 0, 0)) >= 0.5:
            return best.get("text") or "", "box"
        return None, "none"
    if regions == 1 and len(blocks) == 1:
        return blocks[0], "only"
    return None, "ambiguous" if blocks else "none"
