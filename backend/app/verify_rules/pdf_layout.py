"""자동 대조 규칙: PDF 표의 칸이 글자가 놓인 자리와 맞는지. 파서(pdf-text)와 원본 글자가 같은 글자 층을 읽어 글자는 늘 일치하므로,
표의 구조는 글자 좌표(열의 빈 띠, 줄 간격, 줄이 칸을 채웠는지)로 따로 본다.

- 읽는 증거: 원본 글자 쪽 단위의 `SourceUnit.layout`(app/pdf_aligned.py가 남긴 의심 자리: 첫 글·행 수·상자), 그 쪽의 결과 줄.
- 만드는 발견: `table_layout` — 여러 행이 한 행에 합쳐진 곳은 높음(값이 어느 행의 것인지 알 수 없다), 줄 글자로 남은 표·떨어진 값이 한 칸에 든 열·
  표 밖으로 남은 줄은 중간. `formula_layout` — 한 줄로 적지 못한 식(분자가 여러 줄인 분수, 행렬)은 중간. `drawing_layout` — 연결을 읽지 못한 도식·그래프 안의 글은
  쪽마다 한 건, 중간. 색으로만 표시한 칸은 `table_layout` 중간. 상자(`bbox`)를 붙인다.
- 덮어쓰거나 억제하는 발견: 없다. 다른 규칙의 발견을 읽지 않는다.
- 판정 근거로 넘기는 것: 없다. 표 구조 전체를 확인한 것은 아니라는 근거(`shared_layer`)는 Verifier가 남긴다."""
from __future__ import annotations

from app.verify_rules import finding
from app.verify_rules.normalize import clip, compact

_AGAIN = " 다시 파싱하면 글자가 놓인 자리로 칸을 나눕니다."


def check_model_tables(unit, view, lines: list[int], tables: list[dict]) -> list[dict]:
    """파싱하면서 OCR 모델에 다시 물은 표 가운데 모델이 다르게 나눴고 어느 쪽이 맞는지 정하지 못한 것(실행의 evidence.model_checks)."""
    out = []
    for spot in tables:
        key = compact("".join(spot["row"]))
        line = next((n for n in lines if key and compact(view.plain[n]).replace("|", "") == key.replace("|", "")), None)
        apart = f"결과의 '{clip(spot['cell'], 0, 40)}' 자리를 모델은 " + (f"'{clip(spot['seen'], 0, 40)}'(으)로 읽었습니다. " if spot["seen"] else "빈 칸으로 읽었습니다. ") if spot["cell"] else ""
        entry = finding(unit, "medium", "table_layout", "쪽 그림으로 확인하지 못한 표를 OCR 모델에 다시 물었더니 행이나 열을 다르게 나눴습니다. " + apart + "결과는 바꾸지 않았으니 원본과 비교하세요.",
                        ref=f"{unit.label} 표", line=line, source=clip(" | ".join(spot["row"])), source_hit=clip(spot["cell"], 0, 60), result=view.text_at(line) if line else "")
        entry["bbox"] = spot["bbox"]
        out.append(entry)
    return out


def check_layout(unit, view, lines: list[int]) -> list[dict]:
    """lines: 이 쪽의 결과 줄(위치가 없으면 결과 전체)."""
    out = []
    for spot in unit.layout:
        key = compact(spot["text"])
        line = next((n for n in lines if key and key in compact(view.plain[n])), None)
        count = f"{spot['rows']}행" if spot["rows"] > 1 else "여러 행"
        packed = f"표의 행 {spot['rows']}곳마다" if spot["rows"] > 1 else "표의 한 행에"
        severity, message = {
            "rows": ("high", f"{packed} 여러 줄의 값이 나란히 합쳐져 있습니다(줄 사이에 선이 없는 표). 어느 값이 어느 줄의 것인지 원본에서 확인하세요."),
            "lines": ("medium", f"원본의 표({count})가 칸으로 나뉘지 않고 줄 글자로 남았습니다. 빈 칸이 있으면 값이 어느 열의 것인지 알 수 없으니 원본과 비교하세요."),
            "columns": ("medium", f"한 칸에 떨어진 값이 나란히 있는 행이 {spot['rows']}곳입니다(사이에 세로선이 없는 두 열). 어느 열의 값인지 원본에서 확인하세요."),
            "edge": ("medium", "표 바로 옆의 줄이 표 밖에 남았습니다. 표의 마지막 칸에서 이어지는 글이거나 빠진 행인지 원본에서 확인하세요."),
            "formula": ("medium", "한 줄로 적지 못한 식입니다(분모의 자리가 분명하지 않은 분수, 여러 줄인 분자, 행렬). 결과에는 식의 조각이 흩어져 있을 수 있으니 원본을 보고 확인하세요."),
            "tinted": ("medium", f"글 없이 색으로만 표시한 칸이 {spot['rows']}곳 있습니다(일정표의 막대 등). 결과에는 빈 칸으로 남으니 어느 칸이 칠해졌는지 원본에서 확인하세요."),
            "drawing": ("medium", "도식·그래프 안의 글이 조각으로 남았습니다. 화살표가 잇는 순서나 축과 선의 값은 결과에 없으니 원본 그림을 보고 확인하세요."),
        }[spot["kind"]]
        kind, name = {"formula": ("formula_layout", "식"), "drawing": ("drawing_layout", "도식")}.get(spot["kind"], ("table_layout", "표"))
        entry = finding(unit, severity, kind, message + (_AGAIN if spot["ready"] else ""), ref=f"{unit.label} {name}", line=line,
                        source=clip(spot["text"]), source_hit=clip(spot["text"], 0, 60), result=view.text_at(line) if line else "")
        entry["bbox"] = spot["bbox"]
        out.append(entry)
    return out
