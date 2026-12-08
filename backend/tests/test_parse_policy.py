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
        with pytest.raises(Conflict, match=policy.label.split("(")[0]):
            check_options("CSV", {policy.key: policy.default})
        assert f"`{policy.key}`" in contract, f"계약 문서에 {policy.key} 설명이 없습니다"
    assert set(ProcessOptions.model_fields) == {"csv_delimiter", "encoding", *parse_policy.BY_KEY}


def test_saved_settings_override_env_and_defaults_and_document_options_override_both(tmp_path):
    store = parse_policy.PolicyStore(tmp_path, {"xlsx_hidden": "include", "image_description": "off"}, {"DOCOPS_PPTX_NOTES": "exclude"})
    current = store.current()
    assert current["xlsx_hidden"] == ("include", "env") and current["pptx_notes"] == ("exclude", "env")
    assert current["html_details"] == ("keep", "default") and current["image_description"] == ("off", "default")
    store.update({"pptx_notes": "include", "mail_body": "html"})
    assert store.current()["pptx_notes"] == ("include", "saved") and (tmp_path / "settings" / "parsing.json").is_file()
    options, applied = store.effective("EML", {"mail_body": "plain"})
    assert options == {"mail_body": "plain"} and applied == {"mail_body": "plain"}
    assert store.effective("EML", None)[1] == {"mail_body": "html"}
    assert store.effective("CSV", {"encoding": "cp949"}) == ({"encoding": "cp949"}, {})
    store.update({"mail_body": None})
    assert store.current()["mail_body"] == ("auto", "default")
    for bad in ({"mail_body": "both"}, {"unknown": "x"}):
        with pytest.raises(ValueError):
            store.update(bad)


def test_runs_before_the_settings_are_reread_as_they_were_made():
    assert source_dialect("EML", {"kind": "eml"}) == {"policies": {"mail_body": "plain"}}  # 그때는 텍스트 본문을 먼저 골랐다
    assert source_dialect("EML", {"policies": {"mail_body": "auto"}}) == {"policies": {"mail_body": "auto"}}
    assert source_dialect("PNG", {}) is None  # 그림 설명은 원본 글자와 관계없다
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
    doc = client.post("/api/live/documents", files={"file": (name, data, "application/octet-stream")}).json()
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
        "pptx_notes": "include", "pptx_hidden_slides": "exclude", "pptx_covered": "exclude", "image_description": "off"}
    saved = client.put("/api/live/parse-settings", json={"values": {"pptx_notes": "exclude"}}).json()["policies"]
    assert next(item for item in saved if item["key"] == "pptx_notes")["origin"] == "saved"
    stored, report = _parse(client, "회의 메모 뺌.pptx", deck)
    assert "NOTE-QA-0301" not in stored["markdown"] and stored["evidence"]["policies"]["pptx_notes"] == "exclude"
    assert report["spots"] == [] and stored["options"] is None  # 문서별로 고른 값만 실행 옵션에 남는다
    stored, _ = _parse(client, "회의 메모 넣음.pptx", deck, {"pptx_notes": "include"})  # 문서별 옵션이 먼저다
    assert "NOTE-QA-0301" in stored["markdown"] and stored["options"] == {"pptx_notes": "include"}
    assert client.put("/api/live/parse-settings", json={"values": {"pptx_notes": "maybe"}}).status_code == 422
    doc = client.post("/api/live/documents", files={"file": ("a.csv", b"a,b\n1,2\n", "text/csv")}).json()
    response = client.post(f"/api/live/documents/{doc['id']}/process", json={"mail_body": "html"})
    assert response.status_code == 409 and "메일(EML)" in response.json()["detail"]


def _mail() -> bytes:
    message = EmailMessage()
    message["Subject"] = "정정"
    message.set_content("초안 승인 LOT-A031-PASS")
    message.add_alternative("<p>정정 결과</p><table><tr><td>2026A031</td><td>부적합</td></tr></table>", subtype="html")
    return bytes(message)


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
