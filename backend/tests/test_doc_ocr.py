"""비전 모델(메인)과 문서 OCR 모델(선택)을 함께 연결했을 때 일을 나눠 맡는다."""
import io

import pytest
from fastapi.testclient import TestClient

from app.adapters.base import ParserError
from app.adapters.ocr import DESCRIPTION_LABEL, GENERAL_WARNING, LINKS_PROMPT, ModelOcr, parse_image
from app.config import Settings
from app.consumer import _ocr
from main import create_app
from app.ocr_model import load_models
from tests.fake_ocr import FakeOcr

pil = pytest.importorskip("PIL.Image")

READ = "일탈 발견\nQA 통보\n출하 승인"
LINKS = "일탈 발견\nQA 통보\n출하 승인\n[연결]\n일탈 발견 → QA 통보\nQA 통보 → 출하 승인\nQA 통보 → 재시험"


@pytest.fixture
def models(monkeypatch):
    monkeypatch.setattr("app.ocr_model.time.sleep", lambda seconds: None)
    servers = []

    def start(reply, name: str, prefix: str = "OCR", kind: str = "general"):
        fake = FakeOcr(reply)
        servers.append(fake)
        monkeypatch.setenv(f"{prefix}_BASE_URL", fake.url)
        monkeypatch.setenv(f"{prefix}_MODEL", name)
        if prefix == "OCR":
            monkeypatch.setenv("OCR_KIND", kind)
        return fake
    yield start
    for server in servers:
        server.close()


def both(models, vlm=lambda prompt, png: LINKS, reader=lambda prompt, png: READ):
    return models(vlm, "vlm"), models(reader, "doc-ocr", prefix="DOC_OCR")


def _picture(tmp_path):
    buffer = io.BytesIO()
    pil.new("RGB", (60, 40), "white").save(buffer, format="PNG")
    path = tmp_path / "diagram.png"
    path.write_bytes(buffer.getvalue())
    return path


def test_the_ocr_model_reads_and_the_vision_model_adds_only_the_links(tmp_path, models):
    vlm, reader = both(models)
    result = parse_image(_picture(tmp_path), "PNG", Settings(tmp_path))
    assert result.markdown.startswith(READ)
    assert "도식 연결: 일탈 발견 → QA 통보 / QA 통보 → 출하 승인" in result.markdown and DESCRIPTION_LABEL in result.markdown
    assert "재시험" not in result.markdown, "문서 OCR이 읽지 않은 글로 이어지는 연결은 넣지 않는다"
    assert GENERAL_WARNING not in result.warnings, "글자는 문서 OCR 모델이 읽었다"
    assert [request["model"] for request in reader.requests] == ["doc-ocr"]
    assert [request["model"] for request in vlm.requests] == ["vlm"] and LINKS_PROMPT in vlm.requests[0]["prompt"]


def test_tables_descriptions_and_rereads_go_to_the_vision_model(tmp_path, models):
    vlm, reader = both(models, vlm=lambda prompt, png: "답")
    ocr = ModelOcr(Settings(tmp_path))
    image = pil.new("RGB", (60, 40), "white")
    ocr.table(image, page=1)
    ocr.describe(image, page=1)
    ocr.reread(pil.new("RGB", (61, 40), "white"))
    assert len(vlm.requests) == 3 and not reader.requests
    assert ocr.name == "doc-ocr" and ocr.judge_name == "vlm"


def test_a_vision_model_failure_keeps_the_text_read_by_the_ocr_model(tmp_path, models):
    both(models, vlm=lambda prompt, png: (500, {"error": "down"}))
    result = parse_image(_picture(tmp_path), "PNG", Settings(tmp_path))
    assert result.markdown == READ
    assert any("도식 연결" in warning and "만들지 못했습니다" in warning for warning in result.warnings)


def test_a_broken_ocr_model_fails_the_document_without_falling_back(tmp_path, models):
    vlm, _ = both(models, reader=lambda prompt, png: (500, {"error": "down"}))
    with pytest.raises(ParserError):
        parse_image(_picture(tmp_path), "PNG", Settings(tmp_path))
    assert not vlm.requests


def test_only_the_ocr_model_reads_everything_without_links(tmp_path, models):
    reader = models(lambda prompt, png: READ, "doc-ocr", prefix="DOC_OCR")
    result = parse_image(_picture(tmp_path), "PNG", Settings(tmp_path))
    assert result.markdown == READ and len(reader.requests) == 1
    main, reading = load_models()
    assert main is reading and main.model_id == "doc-ocr"


def test_the_parse_recipe_changes_only_when_an_ocr_model_is_added(tmp_path, models, monkeypatch):
    models(lambda prompt, png: READ, "vlm")
    alone = _ocr(Settings(tmp_path))
    models(lambda prompt, png: READ, "doc-ocr", prefix="DOC_OCR")
    together = _ocr(Settings(tmp_path))
    assert set(alone) == {"model", "kind", "mode", "prompts"}
    assert together["model"] == "doc-ocr" and together["vision"]["model"] == "vlm"


def test_the_screen_saves_the_ocr_model_beside_the_vision_model(tmp_path):
    with TestClient(create_app(Settings(tmp_path))) as client:
        client.put("/api/models/ocr", json={"base_url": "http://vlm.test/v1", "model_id": "vlm", "model_kind": "general"})
        listing = client.put("/api/models/doc_ocr", json={"base_url": "http://ocr.test/v1", "model_id": "doc-ocr", "api_key": "sk-doc"}).json()
        assert listing["ocr"]["model_id"] == "vlm" and listing["ocr"]["label"] == "비전 모델"
        assert listing["doc_ocr"]["model_id"] == "doc-ocr" and listing["doc_ocr"]["model_kind"] == "document"
        assert listing["doc_ocr"]["api_key_set"] and not listing["ocr"]["api_key_set"] and "sk-doc" not in str(listing)
        assert client.get("/api/live/parsers").json()["vision_model"]["model_id"] == "vlm"
        cleared = client.delete("/api/models/doc_ocr/saved").json()
        assert not cleared["doc_ocr"]["configured"] and cleared["ocr"]["configured"]
