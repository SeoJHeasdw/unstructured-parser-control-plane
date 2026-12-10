"""OCR은 연결한 문서 OCR 모델만 쓴다(docs/DECISIONS.md 'OCR은 모델만'). 라이브러리 OCR은 설치 목록에 없고 앱 코드가 가져오지 않으며,
Docling 파이프라인은 내장 OCR(EasyOCR·Tesseract·RapidOCR·ocrmac 엔진)을 켜지 않는다.
RapidOCR은 Docling 자체 의존성(docling-slim[standard])이라 설치되지만 do_ocr=False라 불리지 않는다."""
import ast
from pathlib import Path
import re

BACKEND = Path(__file__).resolve().parents[1]
NOT_INSTALLED = {"easyocr", "pytesseract", "tesserocr", "paddleocr", "ocrmac"}
NOT_IMPORTED = NOT_INSTALLED | {"rapidocr", "rapidocr_onnxruntime"}


def _requirement_names(path: Path) -> set[str]:
    names = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line and not line.startswith("-"):
            names.add(re.split(r"[\s\[<>=!~;@]", line, maxsplit=1)[0].lower().replace("_", "-"))
    return names


def test_no_requirement_file_installs_a_library_ocr():
    files = sorted(BACKEND.glob("requirements*.txt"))
    assert {path.name for path in files} >= {"requirements.txt", "requirements.lock.txt", "requirements-docling.txt",
                                            "requirements-docling.lock.txt"}
    assert {"docling", "rapidocr"} <= _requirement_names(BACKEND / "requirements-docling.lock.txt")   # 이름을 제대로 읽는다
    for path in files:
        assert not _requirement_names(path) & NOT_INSTALLED, path.name


def _app_trees():
    for path in sorted((BACKEND / "app").rglob("*.py")):
        yield path.relative_to(BACKEND).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def test_app_code_imports_no_library_ocr():
    seen = 0
    for where, tree in _app_trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            seen += len(modules)
            for module in modules:
                assert module.split(".")[0] not in NOT_IMPORTED, (where, node.lineno, module)
    assert seen > 100


def test_docling_pipelines_never_turn_on_their_own_ocr():
    built = set()
    for where, tree in _app_trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (getattr(node.func, "id", None) or getattr(node.func, "attr", "")).endswith("PdfPipelineOptions"):
                ocr = next((keyword.value for keyword in node.keywords if keyword.arg == "do_ocr"), None)
                assert isinstance(ocr, ast.Constant) and ocr.value is False, (where, node.lineno)
                built.add(where)
            assert not (isinstance(node, ast.Attribute) and node.attr == "do_ocr" and isinstance(node.ctx, ast.Store)), (where, node.lineno)
    assert {"app/adapters/docling.py", "app/adapters/ocr.py"} <= built   # PDF 변환기, 레이아웃만 돌리는 이미지 변환기
