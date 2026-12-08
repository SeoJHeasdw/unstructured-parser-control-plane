"""화면이 서버 값을 따로 들고 있는 곳(예전 서버 호환·서버 응답 전 표시)이 서버와 같은지."""
from pathlib import Path
import re

import pytest

from app.formats import IMAGE_FORMATS
from app.ocr_model import DEFAULTS
from app.textnorm import LIST_NUMERAL

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend" / "src"


def _source(name: str) -> str:
    path = FRONTEND / name
    if not path.is_file():
        pytest.skip("frontend 소스가 없는 배포본")
    return path.read_text(encoding="utf-8")


def test_image_formats_match_the_server():
    match = re.search(r"const IMAGE_FORMATS = \[([^\]]*)\]", _source("LiveDocumentView.tsx"))
    assert match and set(re.findall(r"'([A-Z]+)'", match.group(1))) == set(IMAGE_FORMATS)


def test_ocr_default_prompts_match_the_server():
    match = re.search(r"const OCR_DEFAULTS: OcrPrompts = \{([^}]*)\}", _source("ModelWorkspace.tsx"))
    assert match
    shown = dict(re.findall(r"(\w+): '([^']*)'", match.group(1)))
    assert shown == {key: DEFAULTS[key] for key in ("text_prompt", "table_prompt", "page_prompt")}


def test_reset_guide_lists_what_reset_deletes():
    import importlib.util
    spec = importlib.util.spec_from_file_location("console_for_mirror", ROOT / "scripts" / "console.py")
    console = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(console)
    match = re.search(r"export const RESET_REMOVED: \[string, string\]\[\] = \[(.*?)\n\];", _source("ResetGuide.tsx"), re.S)
    assert match
    shown = re.findall(r"\['([^']+)', '", match.group(1))
    assert shown == [name for name, label in console.RESET_ITEMS if label]


def test_list_numeral_matches_the_server():
    """읽기 보기가 원본 번호로 보는 글과 자동 대조가 목록 표시로 보는 글이 같다."""
    match = re.search(r"export const LIST_NUMERAL = (.*?);\n", _source("markdown.ts"), re.S)
    assert match
    assert "".join(re.findall(r"String\.raw`([^`]*)`", match.group(1))) == LIST_NUMERAL
