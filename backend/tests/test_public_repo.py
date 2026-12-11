"""공개 저장소에 올리는 파일의 위생(AGENTS.md '공개 저장소').

보이지 않는 방향 제어 글자는 코드와 다르게 읽히게 할 수 있어(Trojan Source) push 보안 검사가 막는다. 필요하면 `\\u` 이스케이프로 쓴다.
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
BIDI_CONTROLS = re.compile("[\u202a-\u202e\u2066-\u2069]")
TEXT_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".mjs", ".css", ".html", ".md", ".json", ".jsonl", ".csv", ".txt",
                 ".toml", ".yml", ".yaml", ".cmd", ".sh", ".ini", ".cfg", ".example", ".svg", ".xml"}
SKIP_DIRS = {".git", "node_modules", ".venv", "runtime", "dist", "offline", "__pycache__", ".pytest_cache"}


def _text_files():
    for path in ROOT.rglob("*"):
        if path.is_file() and path.suffix in TEXT_SUFFIXES and not SKIP_DIRS & set(path.relative_to(ROOT).parts):
            yield path


def test_no_bidirectional_control_characters_in_text_files():
    files = list(_text_files())
    assert len(files) > 200
    found = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if BIDI_CONTROLS.search(text):
            found.append(str(path.relative_to(ROOT)))
    assert found == []


def test_the_pattern_catches_each_control_character():
    for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)):
        assert BIDI_CONTROLS.search(f"a{chr(code)}b"), hex(code)
    assert not BIDI_CONTROLS.search("일반 글자 → ← ↔ \u200b")
