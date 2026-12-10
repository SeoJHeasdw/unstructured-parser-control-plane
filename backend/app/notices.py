"""파싱 경고의 안정 코드. 경고를 내는 곳이 사람용 문구와 코드를 함께 만든다.
문구를 고쳐도 API·작업 도구(MCP·CLI)가 받는 코드는 같다. 코드는 ASCII 소문자·숫자·하이픈이다(사람이 옮겨 적는다).
코드 뜻과 사람용 표는 app/agent/codes.py의 MEANINGS와 docs/AGENT_TOOLS.md에 있다."""
from __future__ import annotations

# 충실도 점검(fidelity findings, severity=warning) 코드 → 경고 코드
FIDELITY_CODES = {
    "symbol_lost": "sym-lost",
    "symbol_font_unmapped": "sym-font",
    "script_flattened": "sub-flat",
    "script_unconvertible": "sub-bad",
    "low_contrast_text": "low-contrast",
    "hidden_text_included": "hidden-in",
    "merged_cells": "merged",
    "supplemented": "supplement",
    "image_ocr_review": "img-ocr",
    "images_not_read": "img-skip",
}


class Notice(str):
    """경고 문구(str)와 그 코드. 문자열이 필요한 곳(warnings 목록·JSON)에서는 그대로 문구다."""

    code: str

    def __new__(cls, code: str, text: str) -> Notice:
        self = super().__new__(cls, text)
        self.code = code
        return self

    def __reduce__(self):
        return Notice, (self.code, str(self))


def notice(code: str, text: str) -> Notice:
    return Notice(code, text)


def fidelity_notice(code: str, text: str) -> Notice:
    return Notice(FIDELITY_CODES.get(code, "fid-" + code.replace("_", "-")), text)


def code_of(text: str) -> str | None:
    """발행 지점에서 붙인 코드. 코드 없이 만든 문구(예전 실행)는 None."""
    return getattr(text, "code", None)


def codes_of(warnings) -> list[str | None]:
    return [code_of(text) for text in warnings]
