"""파싱 설정(app/parse_policy.py): 항목 목록·저장·적용, 그리고 파서와 원본 글자가 같은 값을 쓰는지. 합성 파일과 임시 저장소만 쓴다."""
from email.message import EmailMessage
import io
from pathlib import Path
import time
import typing

import pytest
from fastapi.testclient import TestClient

from app import parse_policy
from app.config import Settings
from app.models import ProcessOptions
from app.service import Conflict, check_options, source_dialect
from app.source_text import read_source
from main import create_app
from tests.raw_upload import raw

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- 항목 목록

def test_every_policy_has_a_recommended_default_a_reason_and_is_wired_everywhere():
    contract = (ROOT / "docs" / "API_AND_DATA_CONTRACT.md").read_text(encoding="utf-8")
    for policy in parse_policy.POLICIES:
        assert policy.default in policy.values and len(policy.values) >= 2 and policy.reason.strip(), policy.key
        assert policy.legacy in (None, *policy.values), policy.key
        # 문서별 다시 파싱 옵션(API 본문)이 같은 값만 받는다.
        field = ProcessOptions.model_fields[policy.key].annotation
        assert set(typing.get_args(typing.get_args(field)[0])) == set(policy.values), policy.key
        # 해당 형식에는 받고, 다른 형식에는 이유를 들어 거절한다.
        fmt = sorted(policy.formats)[0]
        check_options(fmt, {policy.key: policy.default})
        other = next((name for name in ("CSV", "PNG", "ZIP") if name not in policy.formats), None)
        if other:  # 모든 형식에 걸리는 항목(symbol_forms)은 거절할 형식이 없다
            with pytest.raises(Conflict, match=policy.label.split("(")[0]):
                check_options(other, {policy.key: policy.default})
        assert f"`{policy.key}`" in contract, f"계약 문서에 {policy.key} 설명이 없습니다"
    assert set(ProcessOptions.model_fields) == {"csv_delimiter", "encoding", *parse_policy.BY_KEY}


def test_saved_settings_override_env_and_defaults_and_document_options_override_both(tmp_path):
    store = parse_policy.PolicyStore(tmp_path, {"xlsx_hidden": "include"}, {"DOCOPS_PPTX_NOTES": "exclude", "DOCOPS_IMAGE_DESCRIPTION": "0"})
    current = store.current()
    assert current["xlsx_hidden"] == ("include", "env") and current["pptx_notes"] == ("exclude", "env")
    assert current["html_details"] == ("keep", "default") and current["image_description"] == ("diagram", "default")  # 배포한 .env의 0은 고른 값이 아니다
    store.update({"pptx_notes": "include", "mail_body": "html"})
    assert store.current()["pptx_notes"] == ("include", "saved") and (tmp_path / "settings" / "parsing.json").is_file()
    options, applied = store.effective("EML", {"mail_body": "plain"})
    assert options == {"mail_body": "plain", "symbol_forms": "unify"} and applied == {"mail_body": "plain", "symbol_forms": "unify"}
    assert store.effective("EML", None)[1] == {"mail_body": "html", "symbol_forms": "unify"}
    assert store.effective("CSV", {"encoding": "cp949"}) == ({"encoding": "cp949", "symbol_forms": "unify"}, {"symbol_forms": "unify"})
    store.update({"mail_body": None})
    assert store.current()["mail_body"] == ("auto", "default")
    for bad in ({"mail_body": "both"}, {"unknown": "x"}):
        with pytest.raises(ValueError):
            store.update(bad)


def test_runs_before_the_settings_are_reread_as_they_were_made():
    # 그때는 텍스트 본문을 먼저 골랐고, 글자 모양을 통일하지 않았다
    assert source_dialect("EML", {"kind": "eml"}) == {"policies": {"mail_body": "plain", "symbol_forms": "keep"}}
    assert source_dialect("EML", {"policies": {"mail_body": "auto", "symbol_forms": "unify"}}) == {"policies": {"mail_body": "auto", "symbol_forms": "unify"}}
    assert source_dialect("PNG", {}) == {"policies": {"symbol_forms": "keep"}}  # 그림 설명은 원본 글자와 관계없다
    assert source_dialect("XLSX", {})["hidden"] == "include"


# ---------------------------------------------------------------- 항목별: 파서와 원본 글자가 같은 값

DETAILS = ("<html><body><p>보관 기준 SOP-QC-0108</p><details><summary>2. 검토 이력</summary><p>초안 저장값 54 %RH</p>"
           "<details open><summary>안쪽</summary><p>안쪽 값 7</p></details></details>"
           "<details open><summary>3. 열린 영역</summary><p>확정값 45 %RH</p></details><p>끝 문단</p></body></html>")


def test_closed_details_are_kept_by_default_and_dropped_by_setting(tmp_path):
    pytest.importorskip("docling.document_converter")
    from app.adapters.html import parse_html
    path = tmp_path / "상세.html"
    path.write_text(DETAILS, encoding="utf-8")
    settings = Settings(runtime_dir=tmp_path / "rt")
    from app.verify import verify
    for policy, kept in (("keep", True), ("drop", False)):
        parsed = parse_html(path, "HTML", settings, {"html_details": policy})
        source = read_source(path, "HTML", settings, {"policies": {"html_details": policy}})
        lines = [line.text for line in source.units[0].lines]
        assert ("54 %RH" in parsed.markdown) is kept and any("54 %RH" in line for line in lines) is kept
        assert ("안쪽 값 7" in parsed.markdown) is kept  # 닫힌 영역 안의 열린 영역도 화면에는 없다
        assert "2. 검토 이력" in parsed.markdown and "확정값 45 %RH" in parsed.markdown and "끝 문단" in parsed.markdown
        assert verify(source, parsed.markdown, [], parsed.parser, "HTML", parsed.evidence)["spots"] == []


def _deck_with_notes() -> bytes:
    pptx = pytest.importorskip("pptx")
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "2. 확정 교정값 0.08 bar"
    slide.notes_slide.notes_text_frame.text = "발표자 확인용 메모 NOTE-QA-0301"
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


def _parse(client, name: str, data: bytes, options: dict | None = None) -> tuple[dict, dict]:
    doc = client.post("/api/live/documents", **raw(name, data)).json()
    assert client.post(f"/api/live/documents/{doc['id']}/process", json=options).status_code == 202
    for _ in range(300):
        if client.get(f"/api/live/documents/{doc['id']}").json()["status"] != "processing":
            break
        time.sleep(0.1)
    run = client.get(f"/api/live/documents/{doc['id']}/runs").json()["runs"][0]
    stored = client.get(f"/api/live/documents/{doc['id']}/runs/{run['run_id']}").json()
    for _ in range(100):
        report = client.get(f"/api/live/documents/{doc['id']}/verify").json()
        if "spots" in report:
            return stored, report
        time.sleep(0.2)
    raise AssertionError(report)


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as test_client:
        yield test_client


def test_the_settings_screen_value_reaches_new_parses_and_their_comparison(client):
    pytest.importorskip("docling.document_converter")
    listing = client.get("/api/live/parse-settings").json()["policies"]
    notes = next(item for item in listing if item["key"] == "pptx_notes")
    assert notes["value"] == notes["default"] == "include" and notes["origin"] == "default" and notes["reason"]
    deck = _deck_with_notes()
    stored, report = _parse(client, "회의.pptx", deck)
    assert "NOTE-QA-0301" in stored["markdown"] and stored["evidence"]["policies"] == {
        "pptx_notes": "include", "pptx_comments": "include", "pptx_hidden_slides": "exclude", "pptx_covered": "exclude", "image_description": "diagram", "office_unseen": "exclude", "symbol_forms": "unify"}
    saved = client.put("/api/live/parse-settings", json={"values": {"pptx_notes": "exclude"}}).json()["policies"]
    assert next(item for item in saved if item["key"] == "pptx_notes")["origin"] == "saved"
    stored, report = _parse(client, "회의 메모 뺌.pptx", deck)
    assert "NOTE-QA-0301" not in stored["markdown"] and stored["evidence"]["policies"]["pptx_notes"] == "exclude"
    assert report["spots"] == [] and stored["options"] is None  # 문서별로 고른 값만 실행 옵션에 남는다
    stored, _ = _parse(client, "회의 메모 넣음.pptx", deck, {"pptx_notes": "include"})  # 문서별 옵션이 먼저다
    assert "NOTE-QA-0301" in stored["markdown"] and stored["options"] == {"pptx_notes": "include"}
    assert client.put("/api/live/parse-settings", json={"values": {"pptx_notes": "maybe"}}).status_code == 422
    doc = client.post("/api/live/documents", **raw("a.csv", b"a,b\n1,2\n")).json()
    response = client.post(f"/api/live/documents/{doc['id']}/process", json={"mail_body": "html"})
    assert response.status_code == 409 and "메일(EML·MSG)" in response.json()["detail"]


def _mail() -> bytes:
    message = EmailMessage()
    message["Subject"] = "정정"
    message.set_content("초안 승인 LOT-A031-PASS")
    message.add_alternative("<p>정정 결과</p><table><tr><td>2026A031</td><td>부적합</td></tr></table>", subtype="html")
    return bytes(message)


# ---------------------------------------------------------------- 접수할 때 정한 값으로 파싱한다

def _wait_done(client, doc_id: str) -> dict:
    for _ in range(300):
        doc = client.get(f"/api/live/documents/{doc_id}").json()
        if doc["status"] != "processing":
            return doc
        time.sleep(0.05)
    raise AssertionError(doc)


def _latest_run(client, doc_id: str) -> dict:
    run = client.get(f"/api/live/documents/{doc_id}/runs").json()["runs"][0]
    return client.get(f"/api/live/documents/{doc_id}/runs/{run['run_id']}").json()


def test_the_parse_setting_is_fixed_when_the_request_is_accepted(client):
    """A를 plain에서 접수 → 작업자가 A를 꺼내기 전에 설정을 html로 → B 접수: A는 plain, B는 html(대기열 길이와 관계없이)."""
    import threading
    service = client.app.state.documents
    entered, release = threading.Event(), threading.Event()
    original = service.process

    def paused(*args):
        entered.set()
        assert release.wait(30)
        original(*args)

    service.process = paused  # 작업자는 self.process를 부른다
    try:
        assert client.put("/api/live/parse-settings", json={"values": {"mail_body": "plain"}}).status_code == 200
        first = client.post("/api/live/documents", **raw("A.eml", _mail())).json()
        assert client.post(f"/api/live/documents/{first['id']}/process").status_code == 202
        assert entered.wait(30)
        assert client.put("/api/live/parse-settings", json={"values": {"mail_body": "html"}}).status_code == 200
        second = client.post("/api/live/documents", **raw("B.eml", _mail())).json()
        assert client.post(f"/api/live/documents/{second['id']}/process").status_code == 202
    finally:
        release.set()
    assert _wait_done(client, first["id"])["status"] == "completed" and _wait_done(client, second["id"])["status"] == "completed"
    a, b = _latest_run(client, first["id"]), _latest_run(client, second["id"])
    assert a["evidence"]["policies"]["mail_body"] == "plain" and "LOT-A031-PASS" in a["markdown"] and "부적합" not in a["markdown"]
    assert b["evidence"]["policies"]["mail_body"] == "html" and "부적합" in b["markdown"]
    assert a["options"] is None and b["options"] is None  # 문서별로 고른 값만 options에 남는다
    assert service._run_plans == {}


def test_begin_then_process_called_directly_uses_the_values_at_begin(client):
    """wheel·WDI 일꾼처럼 begin → process를 직접 부르는 호출자도 접수(begin) 때 값을 받는다."""
    service = client.app.state.documents
    assert client.put("/api/live/parse-settings", json={"values": {"mail_body": "plain"}}).status_code == 200
    doc = client.post("/api/live/documents", **raw("직접.eml", _mail())).json()
    _, run_id = service.begin(doc["id"])
    assert client.put("/api/live/parse-settings", json={"values": {"mail_body": "html"}}).status_code == 200
    service.process(doc["id"], run_id)
    run = service.parse_run(doc["id"], run_id)
    assert run["evidence"]["policies"]["mail_body"] == "plain" and "LOT-A031-PASS" in run["markdown"]
    _, explicit = service.begin(doc["id"], {"mail_body": "auto"})  # 문서별 옵션이 저장값보다 먼저
    service.process(doc["id"], explicit)
    run = service.parse_run(doc["id"], explicit)
    assert run["evidence"]["policies"]["mail_body"] == "auto" and run["options"] == {"mail_body": "auto"}
    with pytest.raises(Conflict, match="메일"):
        service.begin(client.post("/api/live/documents", **raw("a.csv", b"a,b\n")).json()["id"],
                      {"mail_body": "html"})


@pytest.mark.parametrize("preference, shown, hidden_kind, spot", [
    ("auto", "부적합", "hidden", None), ("html", "부적합", "hidden", None), ("plain", "LOT-A031-PASS", "alternative", "alternative_only")])
def test_mail_body_setting_is_followed_by_parser_and_source(tmp_path, preference, shown, hidden_kind, spot):
    from app.adapters.eml import parse_eml
    from app.verify import verify
    path = tmp_path / "정정.eml"
    path.write_bytes(_mail())
    settings = Settings(runtime_dir=tmp_path / "rt")
    parsed = parse_eml(path, settings, {"mail_body": preference})
    source = read_source(path, "EML", settings, {"policies": {"mail_body": preference}})
    assert shown in parsed.markdown and [unit.kind for unit in source.units if unit.key not in ("headers", "body", "attachments")] == [hidden_kind]
    kinds = [s["kind"] for s in verify(source, parsed.markdown, [], parsed.parser, "EML", parsed.evidence)["spots"]]
    assert kinds == ([spot] if spot else [])


# ---------------------------------------------------------------- 숨김·가림·변경 추적·메모: 문서별 옵션으로 넣고 빼기

def _one_pdf_page(content: str, crop: str = "") -> bytes:
    from tests.test_visible_content import _pdf, _stream
    return _pdf([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                 b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] " + crop.encode()
                 + b" /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
                 b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", _stream(content)])


@pytest.mark.parametrize("options, covered, outside", [
    (None, False, False), ({"pdf_covered": "include"}, True, False), ({"pdf_cropped": "include"}, False, True)])
def test_pdf_covered_and_cropped_text_follow_the_option(client, options, covered, outside):
    data = _one_pdf_page("BT /F1 12 Tf 40 640 Td (Approved limit: 30.0 C) Tj ET\nBT /F1 12 Tf 40 600 Td (Draft limit: 36.0 C) Tj ET\n"
                         "0 0 0 rg 35 595 200 20 re f\nBT /F1 12 Tf 560 400 Td (GUTTER-9987) Tj ET\n", "/CropBox [0 0 541 842]")
    stored, report = _parse(client, "덮개.pdf", data, options)
    text = stored["markdown"]
    assert "Approved limit: 30.0 C" in text and ("36.0" in text) is covered, text
    if stored["parser"].startswith("pdf"):  # 잘린 영역은 글자 층 파서 경로의 설정(Docling PDF 모델은 보이는 범위를 스스로 정한다)
        assert ("GUTTER-9987" in text) is outside, text
    assert report["spots"] == [], report["spots"]


_UNSEEN = """BT /F1 12 Tf 40 700 Td (Approved limit: 30.0 C) Tj ET
BT /F1 12 Tf 3 Tr 40 660 Td (Invisible 71.5) Tj ET
BT /F1 12 Tf 0 Tr 1 1 1 rg 40 620 Td (White 82.5) Tj ET
0 0 0 rg 38 576 200 20 re f
BT /F1 12 Tf 40 580 Td (Same black 93.5) Tj ET
0 0 0.6 rg 38 536 200 20 re f
BT /F1 12 Tf 1 1 1 rg 40 540 Td (White heading 64.5) Tj ET
BT /F1 12 Tf 180 540 Td (|) Tj ET
BT /F1 12 Tf 200 540 Td (-) Tj ET
BT /F1 12 Tf 220 540 Td (.) Tj ET
0.95 0.95 0.95 rg 38 496 200 20 re f
BT /F1 12 Tf 0.6 0.6 0.6 rg 40 500 Td (Pale note 55.5) Tj ET
"""


@pytest.mark.parametrize("options, unseen", [(None, False), ({"pdf_unseen": "include"}, True)])
def test_text_that_leaves_no_mark_on_the_page_follows_the_option(client, options, unseen):
    stored, report = _parse(client, "흰 글자.pdf", _one_pdf_page(_UNSEEN), options)
    text = stored["markdown"]
    assert all(value in text for value in ("30.0", "64.5", "55.5")), text
    assert all(mark in text.split("64.5")[1].split("Pale")[0] for mark in "|-."), text
    assert [value in text for value in ("71.5", "82.5", "93.5")] == [unseen] * 3, text
    assert report["spots"] == [], report["spots"]
    told = [warning for warning in stored["warnings"] if "82.5" in str(warning)]
    assert bool(told) is not unseen, stored["warnings"]
    assert stored["evidence"]["policies"]["pdf_unseen"] == ("include" if unseen else "exclude")


@pytest.mark.parametrize("content", ["1 1 1 rg 40 620 Td (White limit 82.5) Tj", "3 Tr 40 620 Td (Clear limit 82.5) Tj"])
def test_a_document_of_unseen_text_only_is_kept_and_goes_to_a_person(client, content):
    stored, report = _parse(client, "빈 화면.pdf", _one_pdf_page(f"BT /F1 12 Tf {content} ET"))
    assert "82.5" in stored["markdown"] and any("보이는 글자가 하나도 없는" in str(warning) for warning in stored["warnings"])
    assert [(spot["kind"], spot["severity"]) for spot in report["spots"]] == [("hidden_layer", "high")], report["spots"]
    assert "그림" not in report["spots"][0]["message"].split("확인되지")[0]


def test_a_run_made_before_the_option_is_compared_with_its_unseen_text(tmp_path):
    from app.config import Settings
    from app.service import source_dialect
    from app.source_text import read_source
    path = tmp_path / "a.pdf"
    path.write_bytes(_one_pdf_page(_UNSEEN))
    before, now = (read_source(path, "PDF", Settings(runtime_dir=tmp_path / "r"), source_dialect("PDF", {"policies": used})) for used in ({}, {"pdf_unseen": "exclude"}))
    texts = ["\n".join(line.text for line in source.units[0].lines) for source in (before, now)]
    assert "82.5" in texts[0] and "82.5" not in texts[1] and "71.5" in now.units[0].note




@pytest.mark.parametrize("readable", [True, False])
def test_white_text_over_a_picture_is_unseen_only_when_the_picture_is_known(tmp_path, readable):
    """흰 그림 위의 흰 글자는 보이지 않는다. 풀지 못한 그림 위의 흰 글자는 보이는지 알 수 없어 남긴다."""
    from app.config import Settings
    from app.source_text import read_source
    from tests.test_visible_content import _pdf, _stream
    kind = b"/ColorSpace /DeviceGray /BitsPerComponent 8 /Length 1 >>\nstream\n\xff\nendstream" if readable \
        else b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /JPXDecode /Length 4 >>\nstream\nxxxx\nendstream"
    path = tmp_path / "p.pdf"
    path.write_bytes(_pdf([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                           b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> /XObject << /Im 6 0 R >> >> /Contents 5 0 R >>",
                           b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
                           _stream("q 500 0 0 300 40 400 cm /Im Do Q\nBT /F1 12 Tf 40 760 Td (Approved 30.0) Tj ET\nBT /F1 12 Tf 1 1 1 rg 60 600 Td (Hidden 82.5) Tj ET"),
                           b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 " + kind]))
    text = "\n".join(line.text for line in read_source(path, "PDF", Settings(runtime_dir=tmp_path / "r")).units[0].lines)
    assert "30.0" in text and ("82.5" in text) is not readable, text


def test_the_invisible_layer_over_a_scan_is_kept(tmp_path):
    """스캔 그림 위의 투명 글자는 그 쪽의 유일한 글자다. 그림의 빈 자리에 놓였어도 빼지 않는다."""
    import pypdfium2 as pdfium
    from app.pdf_layers import hidden_chars, observe
    from tests.test_visible_content import _pdf, _stream
    image = b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8 /Length 1 >>\nstream\n\xff\nendstream"
    path = tmp_path / "scan.pdf"
    path.write_bytes(_pdf([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                           b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> /XObject << /Im 6 0 R >> >> /Contents 5 0 R >>",
                           b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
                           _stream("q 595 0 0 842 0 0 cm /Im Do Q\nBT /F1 12 Tf 3 Tr 40 700 Td (Scanned value 30.0) Tj ET"), image]))
    with pdfium.PdfDocument(path) as pdf:
        page = pdf[0]
        textpage = page.get_textpage()
        layers = observe(page, textpage)
        assert layers.hidden_page and not (hidden_chars(page, textpage, layers) or {}).get("unseen")
        textpage.close()
        page.close()


def _deck_with_hidden_slide() -> bytes:
    pptx = pytest.importorskip("pptx")
    deck = pptx.Presentation()
    shown = deck.slides.add_slide(deck.slide_layouts[5])
    shown.shapes.title.text = "확정 교정값 0.08 bar"
    draft = deck.slides.add_slide(deck.slide_layouts[5])
    draft.shapes.title.text = "초안 교정값 DRAFT-0.11 bar"
    draft.notes_slide.notes_text_frame.text = "숨긴 슬라이드 메모 NOTE-H-7"
    draft._element.set("show", "0")
    buffer = io.BytesIO()
    deck.save(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize("include", [False, True])
def test_hidden_slides_and_their_notes_follow_the_option(client, include):
    pytest.importorskip("docling.document_converter")
    stored, report = _parse(client, "숨긴 슬라이드.pptx", _deck_with_hidden_slide(), {"pptx_hidden_slides": "include"} if include else None)
    text = stored["markdown"]
    assert "확정 교정값 0.08 bar" in text and ("DRAFT-0.11" in text) is include and ("NOTE-H-7" in text) is include, text
    assert stored["evidence"]["policies"]["pptx_hidden_slides"] == ("include" if include else "exclude")
    assert report["spots"] == [], report["spots"]


@pytest.mark.parametrize("include", [False, True])
def test_text_covered_by_a_shape_follows_the_option(client, include):
    pytest.importorskip("docling.document_converter")
    from tests.test_visible_content import _two_pass_deck
    stored, report = _parse(client, "가림.pptx", _two_pass_deck("rect"), {"pptx_covered": "include"} if include else None)
    assert stored["markdown"].count("PASS") == (2 if include else 1), stored["markdown"]
    assert {spot["kind"] for spot in report["spots"]} <= {"image_unread"}, report["spots"]


def _screened_book() -> bytes:
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "결과"
    for row in (("항목", "값"), ("보이는 행", "VIS-11"), ("필터로 가린 행", "FILTERED-22"), ("요약", "SUM-44"), ("접힌 행", "FOLDED-33")):
        sheet.append(row)
    sheet.auto_filter.ref = "A1:B3"
    sheet.row_dimensions[3].hidden = True
    sheet.row_dimensions[5].outlineLevel = 1
    sheet.row_dimensions[5].hidden = True
    hidden = book.create_sheet("계산")
    hidden["A1"], hidden["B1"] = "숨긴 기준", "HIDDEN-SHEET-77"
    hidden.sheet_state = "hidden"
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize("options, screened, hidden_sheet", [
    (None, True, False), ({"xlsx_screened": "exclude"}, False, False), ({"xlsx_hidden_sheets": "include"}, True, True)])
def test_filtered_folded_rows_and_hidden_sheets_follow_the_option(client, options, screened, hidden_sheet):
    pytest.importorskip("docling.document_converter")
    stored, report = _parse(client, "가린 행.xlsx", _screened_book(), options)
    text = stored["markdown"]
    assert "VIS-11" in text and "SUM-44" in text, text
    assert ("FILTERED-22" in text) is screened and ("FOLDED-33" in text) is screened and ("HIDDEN-SHEET-77" in text) is hidden_sheet, text
    assert report["spots"] == [], report["spots"]


# ---------------------------------------------------------------- Excel: 보충 추출(수식 원문·글상자)과 청크도 같은 정책

def _policy_book(kind: str, formula: str, state: str = "hidden") -> bytes:
    """kind=filtered: 자동 필터 범위의 숨긴 3행에 수식. kind=sheet: 숨긴 시트(state)의 B2에 수식(보이는 시트 B2와 같은 주소)."""
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    visible = book.active
    visible.title = "visible"
    visible.append(["Item", "Value"])
    visible.append(["Keep", "OK-11"])
    if kind == "filtered":
        visible.append(["TARGET-ROW", formula])
        visible.append(["End", "DONE-44"])
        visible.auto_filter.ref = "A1:B4"
        visible.row_dimensions[3].hidden = True
    else:
        hidden = book.create_sheet("hidden_tab")
        hidden.append(["Item", "Value"])
        hidden.append(["TARGET-ROW", formula])
        hidden.sheet_state = state
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _uncached(data: bytes, sheet: str, cell: str) -> bool:
    """openpyxl로 저장한 수식은 계산 결과(캐시)가 없다: 값만 읽으면 None."""
    from openpyxl import load_workbook
    return load_workbook(io.BytesIO(data), data_only=True)[sheet][cell].value is None


def _chunks_text(client, doc_id: str) -> str:
    response = client.post("/api/retrieval/chunk", json={"source": {"doc_id": doc_id},
                                                         "strategies": [{"kind": "element", "params": {"table": "rows"}}]})
    assert response.status_code == 200, response.text
    return "\n".join(chunk["text"] for chunk in response.json()["results"][0]["chunks"])


@pytest.mark.parametrize("kind, policy_key, formula, state", [
    ("filtered", "xlsx_screened", "=700+37", None),
    ("sheet", "xlsx_hidden_sheets", "=900+31", "hidden"),
    ("sheet", "xlsx_hidden_sheets", "=900+31", "veryHidden")])
@pytest.mark.parametrize("mode", ["include", "exclude"])
def test_formula_text_follows_the_policy_in_the_stored_result_and_its_chunks(client, kind, policy_key, formula, state, mode):
    """보충 추출이 뺀 행·시트의 수식 원문을 되살리거나(필터 빼기), 넣은 숨긴 시트의 수식을 잃으면(숨긴 시트 넣기) 안 된다."""
    pytest.importorskip("docling.document_converter")
    data = _policy_book(kind, formula, state or "hidden")
    assert _uncached(data, "visible" if kind == "filtered" else "hidden_tab", "B3" if kind == "filtered" else "B2")
    stored, report = _parse(client, "policy.xlsx", data, {policy_key: mode})
    assert stored["evidence"]["policies"][policy_key] == mode
    included = mode == "include"
    for text in (stored["markdown"], _chunks_text(client, report["id"])):
        assert "OK-11" in text, text  # 같은 주소(B2)의 보이는 시트 칸은 정책과 관계없이 남는다
        if kind == "filtered":
            assert "DONE-44" in text, text
        assert ("TARGET-ROW" in text) is included, text
        assert (formula in text) is included, text  # 계산한 값이 아니라 저장된 수식 원문
    assert "737" not in stored["markdown"] and "931" not in stored["markdown"]
    assert report["spots"] == [], report["spots"]


def _mixed_hidden_book() -> bytes:
    """한 시트에 필터로 가린 행(3행), 직접 숨긴 행(6행, 필터 범위 밖), 직접 숨긴 열(D). 가린 곳마다 캐시 없는 수식."""
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "대장"
    for row in (("항목", "값", "비고"), ("보임", "SHOWN-1", "N1"), ("필터 가림", "FILTER-2", "=10+2"), ("보임2", "SHOWN-4", "N4"),
                ("보임3", "SHOWN-5", "N5"), ("직접 숨김", "DIRECT-6", "=60+6")):
        sheet.append(row)
    sheet["D2"], sheet["D4"] = "COL-D-SECRET", "=40+4"
    sheet.auto_filter.ref = "A1:C4"
    sheet.row_dimensions[3].hidden = True
    sheet.row_dimensions[6].hidden = True
    sheet.column_dimensions["D"].hidden = True
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize("hidden, screened", [("exclude", "include"), ("include", "exclude"), ("exclude", "exclude"), ("include", "include")])
def test_direct_hiding_and_filter_folding_are_separate_options_for_cells_and_formulas(client, hidden, screened):
    pytest.importorskip("docling.document_converter")
    data = _mixed_hidden_book()
    assert _uncached(data, "대장", "C3") and _uncached(data, "대장", "D4")
    stored, report = _parse(client, "가림 둘.xlsx", data, {"xlsx_hidden": hidden, "xlsx_screened": screened})
    for text in (stored["markdown"], _chunks_text(client, report["id"])):
        assert all(value in text for value in ("SHOWN-1", "SHOWN-4", "SHOWN-5")), text
        assert ("FILTER-2" in text) is (screened == "include") and ("=10+2" in text) is (screened == "include"), text
        for value in ("DIRECT-6", "=60+6", "COL-D-SECRET", "=40+4"):
            assert (value in text) is (hidden == "include"), (value, text)
    assert report["spots"] == [], report["spots"]


def _hidden_sheet_with_text_box(state: str = "hidden") -> bytes:
    """숨긴 시트 위에 떠 있는 글상자(그 시트 칸이 아니라 도형)."""
    from tests import edge_case_files as files
    from tests.test_visible_content import _patch
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    book.active.title = "보임"
    book.active.append(["항목", "값"])
    book.active.append(["확정", "SHOWN-BOX-1"])
    hidden = book.create_sheet("숨김")
    hidden.append(["옛 기준", "OLD-CELL-2"])
    hidden.sheet_state = state
    buffer = io.BytesIO()
    book.save(buffer)
    drawing = files._drawing([("HIDDEN-BOX-55 초안 메모", (3, 4, 5, 6))], None)
    rels = files._rels([("rIdD", files.R + "/drawing", "../drawings/drawing1.xml")])
    return _patch(buffer.getvalue(), {
        "xl/worksheets/sheet2.xml": ("</worksheet>", f'<drawing xmlns:r="{files.R}" r:id="rIdD"/></worksheet>'),
        "xl/worksheets/_rels/sheet2.xml.rels": rels,
        "xl/drawings/drawing1.xml": drawing,
        "[Content_Types].xml": ("</Types>", '<Override PartName="/xl/drawings/drawing1.xml" '
                                'ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/></Types>')})


@pytest.mark.parametrize("state", ["hidden", "veryHidden"])
@pytest.mark.parametrize("mode", ["include", "exclude"])
def test_text_box_on_a_hidden_sheet_follows_the_hidden_sheet_option(client, state, mode):
    """빼기면 숨긴 시트 위 글상자도 결과(문서 끝 '어느 표에도 들지 않은 칸'·보충 추출)와 청크에 없다. 넣기면 그 시트 칸에 들어간다."""
    pytest.importorskip("docling.document_converter")
    data = _hidden_sheet_with_text_box(state)
    stored, report = _parse(client, "숨긴 시트 글상자.xlsx", data, {"xlsx_hidden_sheets": mode})
    included = mode == "include"
    for text in (stored["markdown"], _chunks_text(client, report["id"])):
        assert "SHOWN-BOX-1" in text, text
        assert ("OLD-CELL-2" in text) is included and ("HIDDEN-BOX-55" in text) is included, text
    assert "보충 추출" not in stored["markdown"], stored["markdown"]
    assert report["spots"] == [], report["spots"]


def test_parsing_with_policies_keeps_the_original_download_identical(client):
    pytest.importorskip("docling.document_converter")
    data = _hidden_sheet_with_text_box()
    stored, report = _parse(client, "원본 보존.xlsx", data, {"xlsx_hidden_sheets": "include", "xlsx_screened": "exclude"})
    assert client.get(f"/api/live/documents/{report['id']}/source").content == data


def _word_with_hidden_changes_and_comment() -> bytes:
    from tests import edge_case_files as files
    from tests.test_visible_content import MOVE, _patch
    data = files.docx(
        files.para(files.run("보이는 글 VIS-W-1. "), files.run("HIDDEN-RUN-5", vanish=True))
        + files.para(files.run("판정 "), f'<w:del w:id="21" {MOVE}><w:r><w:delText>OLD-DEL-8</w:delText></w:r></w:del>',
                     f'<w:ins w:id="22" {MOVE}><w:r><w:t>NEW-INS-9</w:t></w:r></w:ins>')
        + files.para(files.run("검토 끝")))
    comments = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:comments xmlns:w="{files.W}">'
                '<w:comment w:id="0" w:author="QA 검토"><w:p><w:r><w:t>COMMENT-NOTE-4 확인 필요</w:t></w:r></w:p></w:comment></w:comments>')
    return _patch(data, {
        "word/comments.xml": comments,
        "word/_rels/document.xml.rels": ("</Relationships>", f'<Relationship Id="rIdC" Type="{files.R}/comments" Target="comments.xml"/></Relationships>'),
        "[Content_Types].xml": ("</Types>", '<Override PartName="/word/comments.xml" '
                                'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/></Types>')})


@pytest.mark.parametrize("options, present, absent", [
    (None, ["VIS-W-1", "NEW-INS-9", "> 메모 1(QA 검토): COMMENT-NOTE-4"], ["HIDDEN-RUN-5", "OLD-DEL-8"]),
    ({"docx_hidden_text": "include"}, ["HIDDEN-RUN-5", "NEW-INS-9"], ["OLD-DEL-8"]),
    ({"docx_changes": "original"}, ["OLD-DEL-8"], ["NEW-INS-9", "HIDDEN-RUN-5"]),
    ({"docx_comments": "exclude"}, ["VIS-W-1"], ["COMMENT-NOTE-4"])])
def test_word_hidden_text_tracked_changes_and_comments_follow_the_option(client, options, present, absent):
    pytest.importorskip("docling.document_converter")
    stored, report = _parse(client, "검토본.docx", _word_with_hidden_changes_and_comment(), options)
    text = stored["markdown"]
    assert all(value in text for value in present) and not any(value in text for value in absent), text
    assert report["spots"] == [], report["spots"]


def test_reveal_copy_changes_only_the_copy(tmp_path):
    from app.fidelity.reveal import reveal_copy
    source = tmp_path / "원본.docx"
    source.write_bytes(_word_with_hidden_changes_and_comment())
    before = source.read_bytes()
    assert reveal_copy(source, tmp_path / "a.docx", "DOCX", {"docx_hidden_text": "exclude", "docx_changes": "final"}) == []
    assert not (tmp_path / "a.docx").exists()
    notes = reveal_copy(source, tmp_path / "b.docx", "DOCX", {"docx_hidden_text": "include", "docx_changes": "original"})
    assert len(notes) == 2 and source.read_bytes() == before
    import zipfile
    with zipfile.ZipFile(tmp_path / "b.docx") as archive:
        xml = archive.read("word/document.xml").decode()
    assert "<w:vanish" not in xml and "NEW-INS-9" not in xml and "<w:t>OLD-DEL-8</w:t>" in xml and "delText" not in xml
