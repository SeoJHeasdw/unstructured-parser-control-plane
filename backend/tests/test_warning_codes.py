"""경고 코드는 경고를 내는 곳에서 정한다(app/notices.py). 성공 실행마다 경고와 같은 순서로 저장하고 결과·실행 API, 소비자 계약,
작업 도구(MCP)가 그 코드를 그대로 쓴다. 경고 문구를 고쳐도 코드는 같다. 코드를 저장하기 전 실행만 문장 앞부분으로 코드를 정한다."""
import ast
import copy
import json
from pathlib import Path
import pickle
import re
import time

import pytest
from fastapi.testclient import TestClient

from app import consumer, parsing
from app.agent import codes
from app.config import Settings
from app.notices import code_of, notice
from main import create_app
from tests import synthetic_files as files
from tests.pdf_fixtures import raster_pdf

APP = Path(__file__).resolve().parents[1] / "app"
GUIDE = APP.parents[1] / "docs" / "AGENT_TOOLS.md"
SAMPLES = {
    "스캔 쪽.pdf": lambda: raster_pdf(visible="보이는 줄 LOT-7"),
    "회신.eml": lambda: files.eml("본문입니다.", attachments={"시험성적서.pdf": b"%PDF-1.7 x"}),
    "회신.msg": lambda: files.msg("변경 요청", "본문입니다.", {"첨부.txt": b"abc"}),
}


def test_a_notice_is_still_the_same_string():
    item = notice("ocr-off", "OCR 미적용: 스캔")
    assert item == "OCR 미적용: 스캔" and isinstance(item, str) and json.dumps([item], ensure_ascii=False) == '["OCR 미적용: 스캔"]'
    assert item in ["OCR 미적용: 스캔"] and item.startswith("OCR") and code_of(item) == "ocr-off"
    for twin in (copy.copy(item), copy.deepcopy(item), pickle.loads(pickle.dumps(item))):
        assert twin == item and code_of(twin) == "ocr-off"
    assert code_of("코드 없이 만든 문구") is None


def _emitted_codes():
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", None) in ("notice", "Notice") and node.args
                    and isinstance(node.args[0], ast.Constant)):
                yield path.relative_to(APP).as_posix(), node.args[0].value


def test_every_code_given_where_a_warning_is_made_is_explained_and_listed():
    guide = GUIDE.read_text(encoding="utf-8")
    found = set(_emitted_codes())
    assert len({code for _, code in found}) >= 25
    for where, code in found:
        assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", code), (where, code)
        assert code in codes.MEANINGS and f"`{code}`" in guide, (where, code)


@pytest.fixture
def client(tmp_path, monkeypatch):
    for key in ("OCR_BASE_URL", "OCR_MODEL", "OCR_API_KEY", "DOCOPS_IMAGE_DESCRIPTION"):
        monkeypatch.delenv(key, raising=False)
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as test_client:
        yield test_client


def _parse(client, name: str, data: bytes) -> tuple[str, dict, dict]:
    doc = client.post("/api/live/documents", files={"file": (name, data, "application/octet-stream")}).json()
    assert client.post(f"/api/live/documents/{doc['id']}/process").status_code == 202
    for _ in range(300):
        if client.get(f"/api/live/documents/{doc['id']}").json()["status"] != "processing":
            break
        time.sleep(0.05)
    run_id = client.get(f"/api/live/documents/{doc['id']}/runs").json()["runs"][0]["run_id"]
    return doc["id"], client.get(f"/api/live/documents/{doc['id']}/runs/{run_id}").json(), client.get(f"/api/live/documents/{doc['id']}/result").json()


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_saved_codes_follow_every_warning_and_match_what_the_tools_showed(client, name):
    _, run, result = _parse(client, name, SAMPLES[name]())
    assert run["warnings"], run
    assert len(run["warning_codes"]) == len(run["warnings"]) and None not in run["warning_codes"], run["warning_codes"]
    assert result["warning_codes"] == run["warning_codes"]
    # 발행 지점의 코드는 이 문구들에 대해 예전 문장 매핑과 같다(도구가 보이던 코드가 바뀌지 않는다)
    assert codes.warning_codes(run["warnings"], run["fidelity"], run["warning_codes"]) == codes.warning_codes(run["warnings"], run["fidelity"])


def test_rewording_a_warning_keeps_its_code(client, monkeypatch):
    monkeypatch.setattr(parsing, "PDF_OCR_WARNING", notice("ocr-off", "스캔·그림 쪽의 글자는 읽지 않았습니다(OCR 모델 미연결)."))
    _, run, _ = _parse(client, "스캔 쪽.pdf", SAMPLES["스캔 쪽.pdf"]())
    index = run["warnings"].index("스캔·그림 쪽의 글자는 읽지 않았습니다(OCR 모델 미연결).")
    assert run["warning_codes"][index] == "ocr-off"
    assert codes.warning_codes(run["warnings"], run["fidelity"], run["warning_codes"])[index] == ("ocr-off", "")
    assert codes.warning_codes(run["warnings"], run["fidelity"])[index] == ("other", "")   # 문장으로 추측하면 놓친다


def test_a_run_saved_without_codes_is_read_by_its_sentences(client):
    doc_id, run, _ = _parse(client, "스캔 쪽.pdf", SAMPLES["스캔 쪽.pdf"]())
    with client.app.state.documents.repo.connect() as conn:   # 경고 코드를 저장하기 전 실행처럼
        conn.execute("UPDATE parse_runs SET warning_codes=NULL WHERE run_id=?", (run["run_id"],))
    old = client.get(f"/api/live/documents/{doc_id}/runs/{run['run_id']}").json()
    assert old["warning_codes"] is None and client.get(f"/api/live/documents/{doc_id}/result").json()["warning_codes"] is None
    assert codes.warning_codes(old["warnings"], old["fidelity"], old["warning_codes"]) == codes.warning_codes(run["warnings"], run["fidelity"], run["warning_codes"])


def test_the_consumer_contract_carries_the_codes(tmp_path, monkeypatch):
    for key in ("OCR_BASE_URL", "OCR_MODEL", "OCR_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    source = tmp_path / "스캔 쪽.pdf"
    source.write_bytes(SAMPLES["스캔 쪽.pdf"]())
    out = consumer.convert(source, Settings(runtime_dir=tmp_path / "rt"))
    assert out["status"] == "completed" and len(out["warning_codes"]) == len(out["warnings"]) and "ocr-off" in out["warning_codes"]


def test_rereading_a_pdf_after_docling_found_no_text_has_its_own_code(tmp_path, monkeypatch):
    from app.adapters.registry import ParserRegistry
    from app.adapters.base import ParserError
    from tests.pdf_fixtures import text_pdf

    registry = ParserRegistry(Settings(runtime_dir=tmp_path / "rt"))
    monkeypatch.setattr(registry, "pdf_models_ready", lambda: True)

    def no_text(*args, **kwargs):
        raise ParserError("글자 없음", code="no_text")

    monkeypatch.setattr(registry.docling, "parse", no_text)
    source = tmp_path / "번호만.pdf"
    source.write_bytes(text_pdf(["LOT-2026A031"]))
    parsed = registry.parse(source, "PDF", {})
    first = parsed.warnings[0]
    assert first.startswith("Docling PDF 경로가") and code_of(first) == "docling-fallback" and "LOT-2026A031" in parsed.markdown
    assert codes.warning_codes([str(first)], None) == [("docling-fallback", "")]   # 코드를 저장하기 전 실행도 같은 코드
