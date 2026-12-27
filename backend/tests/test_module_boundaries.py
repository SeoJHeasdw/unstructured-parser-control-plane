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
from tests.raw_upload import raw

APP = Path(__file__).resolve().parents[1] / "app"
# 파서·보충 추출·원본 글자·원본 보기가 함께 쓰는 형식 판독과 그 아래 모듈
LOW_LEVEL = ("format_readers/__init__.py", "format_readers/ooxml.py", "format_readers/word_flow.py",
             "format_readers/slide_flow.py", "format_readers/drawing_text.py", "format_readers/html_flow.py", "format_readers/docx_writer.py",
             "format_readers/doc_binary.py", "format_readers/doc_to_docx.py", "format_readers/rtf_to_docx.py", "format_readers/office_art.py",
             "format_readers/xls_to_xlsx.py", "format_readers/ppt_to_pptx.py", "pdf_page.py", "pdf_glyphs.py", "pdf_aligned.py", "pdf_rulings.py",
             "format_readers/signature.py", "xlsx_layout.py", "xlsx_controls.py",
             "xlsx_view.py", "xlsx_charts.py", "xlsx_format.py", "xlsx_numfmt.py", "pptx_layers.py", "pdf_layers.py", "pdf_forms.py", "cfb.py", "vba.py",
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


@pytest.mark.parametrize("name", sorted(path.name for path in (APP / "verify_rules").glob("*.py")))
def test_verify_rules_do_not_reach_back_into_the_verifier(name):
    """자동 대조 규칙은 증거를 받아 후보를 내는 함수다: Verifier(app.verify)·서비스를 가져오지 않고, 원장 규칙(app.qc)에서는
    판정 근거 한 줄(reason)만 쓴다. finding ID·우선순위·S번호·판정 상태는 확정 단계(qc.finalize·gate)가 정한다."""
    tree = ast.parse((APP / "verify_rules" / name).read_text(encoding="utf-8"))
    upward = [module for module in _imports(APP / "verify_rules" / name)
              if any(module == top or module.startswith(top + ".") for top in ("app.verify", "app.service", "app.repository", "app.routers", "app.agent"))]
    from_ledger = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module == "app.qc" for alias in node.names}
    plain_ledger = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names if alias.name == "app.qc"]
    assert not upward and from_ledger <= {"reason"} and not plain_ledger, f"{name} → {upward} {from_ledger} {plain_ledger}"


# 파서와 원본 글자가 표·칸·표시값을 만드는 데 함께 쓰는 모듈. 검증기가 이것을 부르면 같은 자리에서 함께 틀린다.
SHARED_BY_PARSER_AND_SOURCE = ("app.source_text", "app.parsing", "app.adapters", "app.fidelity", "app.pdf_page", "app.pdf_rulings", "app.pdf_lanes", "app.pdf_aligned", "app.pdf_equation",
                               "app.xlsx_view", "app.xlsx_format", "app.xlsx_numfmt", "app.xlsx_charts", "app.xlsx_tables", "openpyxl.reader", "docling")


@pytest.mark.parametrize("name", sorted(path.name for path in (APP / "witness").glob("*.py")))
def test_witnesses_do_not_use_what_the_parser_and_the_source_text_share(name):
    shared = [module for module in _imports(APP / "witness" / name) if any(module == top or module.startswith(top + ".") for top in SHARED_BY_PARSER_AND_SOURCE)]
    assert not shared, f"{name} → {shared}"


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
        doc = client.post("/api/live/documents", **raw("위험.docx", _package(entries))).json()
        assert client.post(f"/api/live/documents/{doc['id']}/process").status_code == 202
        for _ in range(200):
            state = client.get(f"/api/live/documents/{doc['id']}").json()
            if state["status"] != "processing":
                break
            time.sleep(0.05)
    assert state["status"] == "failed" and state["error_code"] == "unsafe_archive", state


# ---------------------------------------------------------------- 파서 엔진: 콘솔 저장소·웹 계층 없이 변환을 끝낸다

def test_the_parse_engine_does_not_need_the_console_store_or_web_layer():
    upward = [module for module in _imports(APP / "parsing.py")
              if module.split(".")[0] in ("fastapi", "starlette", "sqlite3") or module.startswith(("app.service", "app.repository", "app.routers", "app.agent"))]
    assert not upward, upward


def _same_as_the_console(client, tmp_path, name: str, data: bytes, options: dict | None = None):
    """같은 파일을 콘솔(접수 → 작업자 → 실행 원장)과 엔진 단독(임시 폴더, SQLite 없음)으로 변환해 비교한다."""
    from app.parsing import ParseEngine
    from tests.test_parse_policy import _parse
    stored, _ = _parse(client, name, data, options)
    service = client.app.state.documents
    plan = service.plan(name.rsplit(".", 1)[-1].upper(), options)
    path = tmp_path / name
    path.write_bytes(data)
    alone = Settings(runtime_dir=tmp_path / "engine-only")
    alone.work.mkdir(parents=True, exist_ok=True)
    output = io.StringIO()
    done = ParseEngine(alone).convert(path, name.rsplit(".", 1)[-1].upper(), plan.options, plan.policies, output)
    assert output.getvalue() == stored["markdown"]
    assert [location.model_dump() for location in done.locations] == stored["locations"]
    assert done.warnings == stored["warnings"] and done.evidence == stored["evidence"] and done.fidelity == stored["fidelity"]
    assert done.parser == stored["parser"] and not (tmp_path / "engine-only" / "documents.sqlite3").exists()


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as test_client:
        yield test_client


def test_the_engine_alone_matches_the_console_for_mail_text_and_csv(client, tmp_path):
    from tests.test_parse_policy import _mail
    _same_as_the_console(client, tmp_path, "정정.eml", _mail(), {"mail_body": "html"})
    _same_as_the_console(client, tmp_path, "메모.txt", "시험 메모 LOT-77\n두 번째 줄".encode("utf-8"))
    _same_as_the_console(client, tmp_path, "표.csv", "항목;값\n온도;-70\n".encode("cp949"), {"csv_delimiter": ";", "encoding": "cp949"})


def test_the_engine_alone_matches_the_console_for_office_with_policies(client, tmp_path):
    pytest.importorskip("docling.document_converter")
    from tests.test_parse_policy import _hidden_sheet_with_text_box, _policy_book
    _same_as_the_console(client, tmp_path, "필터.xlsx", _policy_book("filtered", "=700+37"), {"xlsx_screened": "exclude"})
    _same_as_the_console(client, tmp_path, "숨긴 시트.xlsx", _hidden_sheet_with_text_box(), {"xlsx_hidden_sheets": "include"})
