"""특수기호: 같은 뜻 다른 모양 글자 통일(파싱 설정 symbol_forms), 파서가 만든 문자 참조·이스케이프, PDF 기호 글꼴,
글자 층이 깨진 PDF 쪽의 OCR 모델 읽기. 합성 파일과 임시 저장소만 쓴다."""
import pytest
from fastapi.testclient import TestClient

from app.adapters.text import decode_table, escape_cell
from app.config import Settings
from app.models import ResultLocation
from app.parsing import unify_result
from app.textnorm import unify_forms
from main import create_app
from tests import edge_case_files as files
from tests.fake_ocr import FakeOcr
from tests.test_parser_resilience import process


def test_same_forms_are_unified_but_symbols_with_different_meanings_stay_apart():
    assert unify_forms("A➔B ⇨ C ➡ D ⟶ E ⬅ F") == "A→B → C → D → E ← F"
    assert unify_forms("ＡＢＣ１２３％ ㎖ ㎕ ㎎ ℃ µg Ⅳ 2020–2021 −70 “인용” 1〜3 ⋯ 원료・자재") == 'ABC123% mL μL mg °C μg IV 2020-2021 -70 "인용" 1~3 … 원료·자재'
    assert unify_forms("품질\u200b관리\u00ad ✔\ufe0f a\u00a0b\u3000c") == "품질관리 ✓ a b c"
    # 뜻이 다른 기호는 그대로: 선택 상태, 평가 표시, 확인·불가, 비교, 논리 화살표, 원 숫자, 첨자, 인치·초, 근사
    kept = "☑ ☒ ☐ ● ○ ◎ ◉ ✓ ✗ × ≤ < → ⇒ ① ² m² ′ ″ ≒ ≈ 「」 ※ ±"
    assert unify_forms(kept) == kept
    assert len(set(unify_forms("✓✔ ✗✘ ×✕").split())) == 3
    # Markdown 문법이 되는 전각 글자는 바꾸지 않는다(표 칸 나눔·제목·꾸밈)
    assert unify_forms("｜＃＊＿｀＼") == "｜＃＊＿｀＼"
    text = "첫 줄\n둘째 ➔ 줄\r\n셋"
    assert unify_forms(text).count("\n") == text.count("\n")


def test_unified_result_moves_offsets_inside_a_line():
    markdown = "첫 줄\n가\u200b나 ㎖ 끝"
    unified, [moved] = unify_result(markdown, [ResultLocation(start_line=2, end_line=2, start_offset=6, end_offset=7)])
    line = unified.split("\n")[1]
    assert line == "가나 mL 끝" and line[moved.start_offset:moved.end_offset] == "끝"


@pytest.mark.parametrize("value", ["R&D <5% > 3", "&copy2026", "&amp;", "a\\b", "a\\|b", "x|y", "<br> 글자", "&lt;br>",
                                   "줄\n바꿈\r\n끝", "끝\\", "C:\\path\\file", "a\\\\b", "\\|", "A_B *별* #1"])
def test_csv_cells_keep_their_characters_and_mark_only_what_would_change(value):
    cell = escape_cell(value)
    assert decode_table(f"| {cell} |\n| --- |\n| x |")[0][0] == value.replace("\r\n", "\n")
    if value in ("R&D <5% > 3", "a\\b", "C:\\path\\file", "A_B *별* #1"):
        assert cell == value  # 되돌릴 때 바뀌지 않는 글자는 그대로(검색·임베딩 글자)


def test_text_result_and_source_follow_the_same_forms_option(tmp_path):
    from tests.test_parse_policy import _parse
    body = "반응기 ➔ 보관 ＬＯＴ－０１ ㎖ 측정\u200b값 −70℃\n"
    with TestClient(create_app(Settings(tmp_path))) as client:
        unified, report = _parse(client, "기호.txt", body.encode())
        assert unified["markdown"].strip() == "반응기 → 보관 LOT-01 mL 측정값 -70°C"
        assert unified["evidence"]["policies"]["symbol_forms"] == "unify" and report["spots"] == []  # 원본 글자도 같게 통일해 읽는다
        kept, report = _parse(client, "기호 원문.txt", body.encode(), {"symbol_forms": "keep"})
        assert kept["markdown"].strip() == body.strip() and report["spots"] == []


def test_docling_results_use_plain_characters_not_references_or_escapes(tmp_path):
    pytest.importorskip("docling.document_converter")
    doc = files.docx(files.para(files.run("기준 &lt;5% &amp; R&amp;D, LOT_NO A_B_C")) + files.para(files.run("둘째 문단 &gt; 끝")))
    with TestClient(create_app(Settings(tmp_path))) as client:
        stored = process(client, "글자.docx", doc, timeout=60)
    assert "기준 <5% & R&D, LOT_NO A_B_C" in stored["markdown"] and "둘째 문단 > 끝" in stored["markdown"]
    assert "&lt;" not in stored["markdown"] and "&amp;" not in stored["markdown"] and "\\_" not in stored["markdown"]
    # 위치는 Docling 조각을 다시 이어 저장한 결과와 같을 때만 붙는다(조각도 같은 설정으로 만든다)
    import io
    import openpyxl
    book = openpyxl.Workbook()
    book.active.append(["기준", "<5% & R&D"])
    book.active.append(["LOT_NO", "A_B_C"])
    data = io.BytesIO()
    book.save(data)
    with TestClient(create_app(Settings(tmp_path))) as client:
        sheet = process(client, "글자.xlsx", data.getvalue(), timeout=60)
    assert "<5% & R&D" in sheet["markdown"] and "LOT_NO" in sheet["markdown"] and any(loc.get("sheet") for loc in sheet["locations"])


def _pdf(objects: list[bytes]) -> bytes:
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _stream(data: bytes) -> bytes:
    return b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"


def _font_pdf(content: bytes, font: bytes, cmap: bytes) -> bytes:
    """Helvetica(F1)와 ToUnicode가 cmap인 글꼴 font(F2) 하나로 쓴 한 쪽 PDF."""
    return _pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 120] /Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /TrueType /BaseFont /" + font + b" /ToUnicode 7 0 R >>", _stream(content),
        _stream(b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /W def 1 begincodespacerange <00> <FF> "
                b"endcodespacerange " + cmap + b" endcmap CMapName currentdict /CMap defineresource pop end end"),
    ])


def test_pdf_symbol_font_glyphs_become_the_characters_on_screen(tmp_path):
    pytest.importorskip("pypdfium2")
    from app.source_text import read_source
    data = _font_pdf(b"BT /F1 12 Tf 10 60 Td (A ) Tj /F2 12 Tf <E0FC> Tj /F1 12 Tf ( B end) Tj ET", b"ABCDEF+Wingdings-Regular",
                     b"2 beginbfchar <E0> <F0E0> <FC> <F0FC> endbfchar")
    settings = Settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        stored = process(client, "기호.pdf", data)
    assert stored["markdown"] == "A →✓ B end" and stored["parser"] == "pdf-text"
    path = tmp_path / "기호.pdf"
    path.write_bytes(data)
    assert read_source(path, "PDF", settings).units[0].lines[0].text == "A →✓ B end"  # 원본 글자도 같은 함수로 읽는다


def test_garbled_pdf_pages_are_read_by_the_ocr_model(tmp_path, monkeypatch):
    pytest.importorskip("pypdfium2")
    pytest.importorskip("PIL.Image")
    codes = bytes(range(0x41, 0x41 + 26))
    cmap = b"26 beginbfchar " + b" ".join(b"<%02X> <E0%02X>" % (code, code) for code in codes) + b" endbfchar"
    data = _font_pdf(b"BT /F2 14 Tf 10 60 Td <" + codes.hex().encode() + b"> Tj ET", b"CustomBroken", cmap)
    fake = FakeOcr(lambda prompt, png: "정상 글자 LOT-4729")
    fake.env(monkeypatch, mode="page")
    try:
        with TestClient(create_app(Settings(tmp_path))) as client:
            stored = process(client, "깨짐.pdf", data, timeout=30)
    finally:
        fake.close()
    assert stored["markdown"] == "정상 글자 LOT-4729" and stored["evidence"]["garbled_read"] == [1]
    assert any("글자 층이 깨져 있어" in warning for warning in stored["warnings"])
    assert not any(warning.startswith("글자 층이 깨져 보이는 PDF 쪽") for warning in stored["warnings"])
