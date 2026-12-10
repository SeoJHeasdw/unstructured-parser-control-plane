"""모듈 경계: 형식 판독(저수준)은 위 계층(fidelity·서비스·저장소·라우터·작업 도구·자동 대조)을 가져오지 않는다.
형식 판독으로 옮긴 압축 검사는 전과 같은 오류 코드로 실패를 나눈다."""
import ast
import io
from pathlib import Path
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.adapters.base import ParserError
from app.config import Settings
from app.format_readers.ooxml import check_archive
from main import create_app

APP = Path(__file__).resolve().parents[1] / "app"
# 파서·보충 추출·원본 글자·원본 보기가 함께 쓰는 형식 판독과 그 아래 모듈
LOW_LEVEL = ("format_readers/__init__.py", "format_readers/ooxml.py", "format_readers/signature.py", "xlsx_layout.py", "xlsx_controls.py",
             "xlsx_view.py", "xlsx_charts.py", "xlsx_format.py", "pptx_layers.py", "pdf_layers.py", "pdf_forms.py", "cfb.py", "vba.py",
             "textnorm.py", "text_encoding.py", "formats.py", "format_gate.py", "structure.py", "parse_policy.py")
UPPER = ("app.fidelity", "app.service", "app.repository", "app.routers", "app.agent", "app.verify", "app.qc", "app.source_text",
         "app.chunking", "app.chunk_qc", "app.retrieval_jobs", "app.lineage", "app.adapters.docling", "app.adapters.registry")


def _imports(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):  # 함수 안 늦은 import까지
        if isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
        elif isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)


@pytest.mark.parametrize("name", LOW_LEVEL)
def test_format_readers_do_not_import_upper_layers(name):
    upward = [module for module in _imports(APP / name) if module == "main" or any(module == top or module.startswith(top + ".") for top in UPPER)]
    assert not upward, f"{name} → {upward}"


def _package(entries: dict[str, bytes], compress: int = zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compress) as archive:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name)  # 이름을 그대로 두려고 ZipInfo로 쓴다(압축 방식은 항목마다 정해야 한다)
            info.compress_type = compress
            archive.writestr(info, data)
    return buffer.getvalue()


@pytest.mark.parametrize("entries, code", [
    ({"[Content_Types].xml": b"<Types/>", "../outside.xml": b"x"}, "unsafe_archive"),
    ({"[Content_Types].xml": b"<Types/>", "C:/outside.xml": b"x"}, "unsafe_archive"),
    ({"[Content_Types].xml": b"<Types/>", "/root.xml": b"x"}, "unsafe_archive"),
    ({"[Content_Types].xml": b"<Types/>", "word/zeros.xml": b"\0" * 6_000_000}, "limit_exceeded"),  # 압축 비율
    ({f"part{index}.xml": b"" for index in range(10_001)}, "limit_exceeded"),                       # 항목 수
])
def test_archive_check_keeps_its_error_codes(tmp_path, entries, code):
    path = tmp_path / "package.docx"
    path.write_bytes(_package(entries))
    with pytest.raises(ParserError) as caught:
        check_archive(path)
    assert caught.value.code == code


def test_archive_check_passes_a_normal_package_and_rejects_a_broken_one(tmp_path):
    from tests import edge_case_files as files
    good = tmp_path / "good.docx"
    good.write_bytes(files.docx(files.para(files.run("정상 문서"))))
    check_archive(good)
    broken = tmp_path / "broken.docx"
    broken.write_bytes(b"PK\x03\x04" + b"\x00" * 64)
    with pytest.raises(ParserError) as caught:
        check_archive(broken)
    assert caught.value.code == "format_unrecognized"


def test_an_unsafe_office_package_fails_with_the_same_code_through_the_api(tmp_path):
    """형식 확인(서명·본문 부분)은 통과하지만 위험한 경로가 든 DOCX: 파서에 넘기기 전에 unsafe_archive로 실패한다."""
    from tests import edge_case_files as files
    data = files.docx(files.para(files.run("본문")))
    with zipfile.ZipFile(io.BytesIO(data)) as source:
        entries = {info.filename: source.read(info) for info in source.infolist()}
    entries["../escape.txt"] = b"x"
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as client:
        doc = client.post("/api/live/documents", files={"file": ("위험.docx", _package(entries), "application/octet-stream")}).json()
        assert client.post(f"/api/live/documents/{doc['id']}/process").status_code == 202
        for _ in range(200):
            state = client.get(f"/api/live/documents/{doc['id']}").json()
            if state["status"] != "processing":
                break
            time.sleep(0.05)
    assert state["status"] == "failed" and state["error_code"] == "unsafe_archive", state
