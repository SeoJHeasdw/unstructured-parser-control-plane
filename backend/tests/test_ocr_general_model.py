"""범용 비전 모델을 OCR 자리에 연결했을 때: 끊긴 답, 추론 블록, 감싼 코드 블록, 게이트웨이 오류, 실제 응답 모델 이름."""
import io
from pathlib import Path

import pytest

from app.adapters import ocr
from app.adapters.base import ParserError
from app.adapters.ocr import GENERAL_WARNING, TRUNCATED_WARNING, parse_image
from app.adapters.pdf_text import parse_pdf_text
from app.agent.codes import warning_codes
from app.config import Settings
from app.connection_store import StoreError, clean_ocr_patch
from app.fidelity.pictures import PictureOcr
from app.ocr_model import (GENERAL_DEFAULTS, MAX_TOKENS, TEST_KOREAN, OcrConnection, OcrError, check_ocr, choose_method, load_ocr, recognize, unwrap)
from tests.fake_ocr import FakeOcr, answer
from tests.pdf_fixtures import raster_pdf

PIL = pytest.importorskip("PIL.Image")


@pytest.fixture
def serve(monkeypatch):
    monkeypatch.setattr("app.ocr_model.time.sleep", lambda seconds: None)
    servers = []

    def start(reply):
        servers.append(FakeOcr(reply))
        return servers[-1]
    yield start
    for server in servers:
        server.close()


def _conn(fake, kind="general", mode="page"):
    return OcrConnection("t", fake.url, "sk-secret", "gw/alias", mode, kind=kind)


def _png() -> bytes:
    buffer = io.BytesIO()
    PIL.new("RGB", (40, 30), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _image(tmp_path: Path) -> Path:
    path = tmp_path / "scan.png"
    path.write_bytes(_png())
    return path


def test_unwrap_drops_reasoning_and_wrapping_but_keeps_document_text():
    assert unwrap("<think>12.5 or 72.5?</think>\n순도 99.1 %") == "\n순도 99.1 %"
    assert unwrap("생각 중…</think>순도 99.1 %") == "순도 99.1 %"
    assert unwrap("<think>끝나지 않은 생각") == ""
    assert unwrap("Here is the transcription:\n```markdown\n순도 99.1 %\n```") == "순도 99.1 %"
    assert unwrap("```html\n<table><tr><td>1</td></tr></table>\n```\n") == "<table><tr><td>1</td></tr></table>"
    assert unwrap("```\n끊긴 답 12") == "끊긴 답 12"
    for kept in ("시험 3 결과:\n```\n99.1 %\n```", "앞 문장\n```\ncode\n```\n뒤 문장", "```\na\n```\n본문\n```\nb\n```", "그냥 글자"):
        assert unwrap(kept) == kept


def test_general_kind_asks_to_turn_reasoning_off_and_document_kind_sends_nothing_new(serve):
    fake = serve(lambda prompt, png: "ok")
    recognize(_conn(fake), _png(), "p")
    sent = fake.requests[-1]["body"]
    assert sent["chat_template_kwargs"] == {"enable_thinking": False} and sent["reasoning_effort"] == "none" and sent["reasoning"] == {"effort": "none"}
    assert fake.requests[-1]["body"]["max_tokens"] == MAX_TOKENS["general"]
    recognize(_conn(fake, kind="document"), _png(), "p")
    assert set(fake.requests[-1]["body"]) == {"model", "temperature", "max_tokens", "stream", "messages"}


@pytest.mark.parametrize("rejected, kept, calls", [
    (("reasoning", "reasoning_effort"), "chat_template_kwargs", 2),  # vLLM 옛 버전: 템플릿 항목은 남겨야 추론이 꺼진다
    (("reasoning", "reasoning_effort", "chat_template_kwargs"), None, 3),
])
def test_gateway_that_rejects_a_reasoning_option_keeps_the_rest_and_is_remembered(serve, rejected, kept, calls):
    def reply(prompt, png):
        return (400, {"error": {"message": "Unsupported parameter"}}) if any(name in fake.requests[-1]["body"] for name in rejected) else "읽음"
    fake = serve(reply)
    assert recognize(_conn(fake), _png(), "p", attempts=1).text == "읽음"
    assert len(fake.requests) == calls
    last = fake.requests[-1]["body"]
    assert not any(name in last for name in rejected) and (kept is None or kept in last)
    recognize(_conn(fake), _png(), "p", attempts=1)  # 다음 쪽부터는 거절당한 항목을 다시 보내지 않는다
    assert len(fake.requests) == calls + 1


@pytest.mark.parametrize("status", [500, 502])
def test_router_that_answers_5xx_to_a_reasoning_option_is_retried_without_it(serve, status):
    fake = serve(lambda prompt, png: (status, {"error": {"message": "upstream error"}}) if "reasoning" in fake.requests[-1]["body"] else "읽음")
    assert recognize(_conn(fake), _png(), "p", attempts=1).text == "읽음"
    assert "reasoning" not in fake.requests[-1]["body"] and "chat_template_kwargs" in fake.requests[-1]["body"]


def test_gateway_that_fails_5xx_even_without_the_options_still_reports_the_status(serve):
    fake = serve(lambda prompt, png: (502, {"error": {"message": "bad gateway"}}))
    with pytest.raises(OcrError, match="HTTP 502") as caught:
        recognize(_conn(fake), _png(), "p", attempts=1)
    assert caught.value.status == 502 and len(fake.requests) == 3


@pytest.mark.parametrize("through_proxy, status", [(True, 502), (True, None), (False, 502)])
def test_failure_through_a_proxy_tells_to_put_the_gateway_in_no_proxy(serve, monkeypatch, through_proxy, status):
    monkeypatch.setattr("app.ocr_model.proxy_in_use", lambda url: through_proxy)
    fake = serve(lambda prompt, png: (502, {"error": {"message": "bad gateway"}}))
    conn = _conn(fake)
    if status is None:
        conn = OcrConnection(conn.label, "http://127.0.0.1:9/v1", "", conn.model_id, kind="general")
    with pytest.raises(OcrError) as caught:
        recognize(conn, _png(), "p", attempts=1)
    assert ("NO_PROXY" in str(caught.value)) is through_proxy


def test_auth_failure_is_not_blamed_on_the_proxy(serve, monkeypatch):
    monkeypatch.setattr("app.ocr_model.proxy_in_use", lambda url: True)
    fake = serve(lambda prompt, png: (401, {"error": {"message": "invalid key"}}))
    with pytest.raises(OcrError) as caught:
        recognize(_conn(fake), _png(), "p", attempts=1)
    assert "NO_PROXY" not in str(caught.value)


def test_check_tells_when_reasoning_stays_on(serve):
    fake = serve(lambda prompt, png: (200, {"choices": [{"finish_reason": "stop", "message": {
        "content": f"{TEST_KOREAN} 판정: 적합 OCR TEST 12.5 mg/mL", "reasoning_content": "음…"}}]}))
    assert "추론이 꺼지지 않았습니다" in check_ocr(_conn(fake))["note"]


def test_gateway_errors_are_named_and_never_leak_the_key(serve):
    rejected = serve(lambda prompt, png: (404, {"error": {"message": "No endpoints found that support image input sk-secret"}}))
    with pytest.raises(OcrError) as caught:
        recognize(_conn(rejected), _png(), "p")
    assert "HTTP 404" in str(caught.value) and "image input" in str(caught.value) and "sk-secret" not in str(caught.value)
    assert caught.value.status == 404 and len(rejected.requests) == 1
    in_body = serve(lambda prompt, png: (200, {"error": {"code": 429, "message": "rate limited"}}))
    with pytest.raises(OcrError, match="게이트웨이 오류 429"):
        recognize(_conn(in_body), _png(), "p")
    assert len(in_body.requests) == 3
    assert check_ocr(_conn(rejected))["status"] == 404


def test_check_tells_korean_reasoning_budget_and_the_model_that_answered(serve):
    both = serve(lambda prompt, png: answer(f"{TEST_KOREAN} 판정: 적합\nOCR TEST 12.5 mg/mL", model="nvidia/real-model"))
    result = check_ocr(_conn(both))
    assert result["ok"] and "note" not in result and result["model"] == "nvidia/real-model"
    english = check_ocr(_conn(serve(lambda prompt, png: "OCR TEST 12.5 mg/mL")))
    assert english["ok"] and TEST_KOREAN in english["note"]
    starved = check_ocr(_conn(serve(lambda prompt, png: answer(None, "length"))))
    assert not starved["ok"] and "추론" in starved["error"]


def test_truncated_image_is_flagged_and_empty_truncation_is_a_failure_not_a_blank_picture(serve, tmp_path, monkeypatch):
    cut = serve(lambda prompt, png: answer("순도 99.", "length"))
    cut.env(monkeypatch, kind="general")
    parsed = parse_image(_image(tmp_path), "PNG", Settings(tmp_path))
    assert TRUNCATED_WARNING + "프레임 1" in parsed.warnings and GENERAL_WARNING in parsed.warnings
    starved = serve(lambda prompt, png: answer("", "length"))
    starved.env(monkeypatch, kind="general")
    with pytest.raises(ParserError) as caught:
        parse_image(_image(tmp_path), "PNG", Settings(tmp_path))
    assert caught.value.code == "parse_failed"
    blank = serve(lambda prompt, png: answer("", "stop"))
    blank.env(monkeypatch, kind="general")
    with pytest.raises(ParserError) as caught:
        parse_image(_image(tmp_path), "PNG", Settings(tmp_path))
    assert caught.value.code == "no_text"


def test_truncated_scan_page_and_served_model_reach_the_pdf_warnings(serve, tmp_path, monkeypatch):
    pytest.importorskip("pypdfium2")
    fake = serve(lambda prompt, png: answer("PRESSURE 17 b", "length", model="nvidia/real-model"))
    fake.env(monkeypatch, kind="general")
    path = tmp_path / "scan.pdf"
    path.write_bytes(raster_pdf())
    parsed = parse_pdf_text(path, Settings(tmp_path))
    assert TRUNCATED_WARNING + "PDF 쪽 1" in parsed.warnings and GENERAL_WARNING in parsed.warnings
    assert any("fake-ocr → real-model" in warning for warning in parsed.warnings)


def test_document_model_results_do_not_get_the_general_warning(serve, tmp_path, monkeypatch):
    fake = serve(lambda prompt, png: "순도 99.1 %")
    fake.env(monkeypatch)
    parsed = parse_image(_image(tmp_path), "PNG", Settings(tmp_path))
    assert GENERAL_WARNING not in parsed.warnings and parsed.parser_version == "fake-ocr/page"


def test_truncated_office_picture_keeps_its_location(serve, tmp_path, monkeypatch):
    fake = serve(lambda prompt, png: answer("순도 99.", "length"))
    fake.env(monkeypatch, kind="general")
    pictures = PictureOcr(ocr.ModelOcr(Settings(tmp_path)))
    assert pictures.read(_png(), "시험!B3") == "순도 99."
    assert pictures.notes() == [GENERAL_WARNING, TRUNCATED_WARNING + "시험!B3"]


def test_settings_keep_the_kind_and_its_prompts():
    assert clean_ocr_patch({"model_kind": "general", "mode": "page"})["kind"] == "general"
    assert clean_ocr_patch({})["kind"] == "document"
    with pytest.raises(StoreError):
        clean_ocr_patch({"model_kind": "chat"})
    conn = load_ocr({"OCR_KIND": "general", "OCR_BASE_URL": "http://x/v1", "OCR_MODEL": "m"})
    assert conn.mode == "auto" and conn.page_prompt == GENERAL_DEFAULTS["page_prompt"]
    assert load_ocr({"OCR_KIND": "general", "OCR_PAGE_PROMPT": "직접"}).page_prompt == "직접"


@pytest.mark.parametrize("kind, model, mode, layout, expected", [
    ("general", "gw/openrouter-x", "auto", True, ("page", "page_prompt")),
    ("general", "gw/openrouter-x", "auto", False, ("page", "page_prompt")),
    ("document", "PaddleOCR-VL-1.6", "auto", True, ("region", "text_prompt")),
    ("document", "PaddleOCR-VL-1.6", "auto", False, ("page", "text_prompt")),  # 레이아웃이 없으면 그 모델의 글자 지시문으로 쪽 전체
    ("document", "schift-ocr-1-beta", "auto", True, ("page", "page_prompt")),
    ("document", "schift-ocr-1-beta", "region", True, ("region", "text_prompt")),  # 사람이 정한 값이 먼저
    ("general", "gw/openrouter-x", "region", False, ("region", "text_prompt")),
])
def test_method_is_chosen_from_kind_model_and_layout(kind, model, mode, layout, expected):
    conn = OcrConnection("t", "http://x/v1", "", model, mode, kind=kind)
    method = choose_method(conn, layout)
    assert (method.mode, method.prompt) == (expected[0], getattr(conn, expected[1])) and method.reason


def test_connection_listing_tells_the_method_in_use(serve, tmp_path):
    from fastapi.testclient import TestClient
    from main import create_app
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as client:
        saved = client.put("/api/models/ocr", json={"base_url": "http://127.0.0.1:9/v1", "model_id": "gw/alias", "model_kind": "general"}).json()["ocr"]
        assert saved["mode"] == "auto" and saved["model_kind"] == "general"
        assert saved["method"]["mode"] == "page" and "범용" in saved["method"]["reason"]
        assert saved["general_defaults"]["page_prompt"] == GENERAL_DEFAULTS["page_prompt"]
        assert client.get("/api/live/parsers").json()["ocr_model"]["mode"] == "page"


def test_new_warnings_have_agent_codes():
    assert [code for code, _ in warning_codes([TRUNCATED_WARNING + "프레임 1", GENERAL_WARNING], None)] == ["ocr-cut", "ocr-general"]
