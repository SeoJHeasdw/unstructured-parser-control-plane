"""코드 주석·docstring에는 작업 경위를 쓰지 않는다(AGENTS.md '주석과 이력'). 경위는 docs/HISTORY.md, 근거는 docs/DECISIONS.md에 둔다.

기계로 가릴 수 있는 것만 본다: 시험 파일 참조, 계획 문서 절 번호, 날짜, 리뷰 경위, 예전 동작.
"""
import ast
import io
from pathlib import Path
import re
import tokenize

ROOT = Path(__file__).resolve().parents[2]
HISTORY = re.compile(
    r"tests?/test_\w+"                     # 시험 파일 참조: 규칙은 시험이 지키고, 주석이 시험을 가리킬 필요는 없다
    r"|\btest_\w+\.py"
    r"|\w+\.test\.tsx?"
    r"|§\s?\d"                             # 계획 문서 절 번호
    r"|(?<!MCP )\b20\d\d-\d\d-\d\d\b"      # 날짜(MCP 규격 판 이름은 외부 사실)
    r"|리뷰 (?:재현|지적)|예전에는|이전에는|고도화 계획"
)
TS_COMMENT = re.compile(r"/\*.*?\*/|(?<![:\w])//[^\n]*", re.S)


def _python_comments(path: Path):
    source = path.read_text(encoding="utf-8")
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            yield token.start[0], token.string
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            docstring = ast.get_docstring(node, clean=False)
            if docstring:
                yield node.body[0].lineno, docstring


def _frontend_comments(path: Path):
    source = path.read_text(encoding="utf-8")
    for match in TS_COMMENT.finditer(source):
        yield source.count("\n", 0, match.start()) + 1, match.group()


def _offenders(files, read):
    found = []
    for path in files:
        for line, text in read(path):
            if match := HISTORY.search(text):
                found.append(f"{path.relative_to(ROOT)}:{line}: {match.group()}")
    return found


def test_python_comments_carry_no_work_history():
    files = [path for pattern in ("backend/app/**/*.py", "backend/*.py", "backend/tests/**/*.py", "scripts/**/*.py")
             for path in ROOT.glob(pattern) if path.name != Path(__file__).name]
    assert len(files) > 100
    assert _offenders(sorted(files), _python_comments) == []


def test_frontend_comments_carry_no_work_history():
    files = [path for suffix in ("ts", "tsx", "css") for path in ROOT.glob(f"frontend/src/**/*.{suffix}")]
    assert len(files) > 50
    assert _offenders(sorted(files), _frontend_comments) == []


def test_the_rule_catches_each_kind_of_history():
    for text in ("# 회귀 시험은 tests/test_qc_ledger.py", "# 계획 §4.3", "# (2026-11-25 보류)",
                 "/* 리뷰 재현: … */", "# 예전에는 400곳만 줬다", "// markdown-view.test.tsx가 대조"):
        assert HISTORY.search(text), text
    for text in ("# MCP 2025-03-26 판까지의 JSON-RPC 일괄 요청", "# 한국어 기본 서식 31번(2026년 12월 11일)",
                 "# 문서번호 BMR-2026-0842"):
        assert not HISTORY.search(text), text
