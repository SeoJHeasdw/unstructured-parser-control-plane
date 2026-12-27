"""파싱 엣지 케이스: 특수기호·기호 글꼴·첨자·병합 셀·표 위 글상자·흰회색 글자·SVG/중첩 그림·DRM 래핑·특수기호 파일명.

모두 합성 파일로 재현한다. Docling 없이도 도는 테스트와, Docling이 설치된 환경에서만 도는 실측 테스트를 나눈다.
"""
import io
import re
import time
import unicodedata
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.adapters.base import ParsedDocument
from app.config import Settings
from app.fidelity import assess, prepare_copy, probe
from app.format_gate import check
from app.format_readers.signature import parse_signatures
from app.lineage import parse_name
from app.source_text import read_source
from app.textnorm import contrast_ratio, display_name, map_symbol_font_text, name_key, reads_attached, symbol_font_char, to_script
from main import create_app
from tests import edge_case_files as files
from tests.synthetic_files import cfb
from tests.raw_upload import raw

SIGNATURES = parse_signatures("합성DRM=ascii:SYNTHETIC-DRM")

# Docling 2.150.0이 보정 전 사본에서 실제로 낸 결과(합성 문서 실측)를 줄인 것. Docling 없이 대조 로직을 시험한다.
DOCLING_DOCX_UNPREPARED = """보관 온도 -70℃ 이하, 압력 ≥ 2 bar, 허용 오차 ±0.5, 범위 10∓1

기호 글꼴: 압력  10 bar, 편차 0.2

면적 25 m2, 용매 H2O, 농도 10-3 mol

내부 검토용 흰회색 문구

표 위 메모: 재측정 필요

아래 표 참고

| 시험 조건   | 시험 조건   | 시험 조건   |
|---------|---------|---------|
| 보관      | 온도      | -70℃    |
| 보관      | 습도      | ≤ 30%   |

측정 그림"""

DOCLING_XLSX_PREPARED = """온도 조건

| 항목    | 기준    | 단위    | 비고        |
|-------|-------|-------|-----------|
| 보관 온도 | ≤ −70 | ℃     | 검토자 숨은 메모 |
| 면적    | 25    | m²    |           |
| 허용 오차 | ±0.5  | mg/m³ |           |
| 냉매    | CO₂   | -     |           |
| 구간    | 공통    | 공통    | 공통        |

<!-- image -->"""


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path, drm_signatures=SIGNATURES))) as instance:
        yield instance


def upload(client, name, content):
    return client.post("/api/live/documents", **raw(name, content))


def processed(client, name, content, timeout=5):
    doc = upload(client, name, content).json()
    assert client.post(f"/api/live/documents/{doc['id']}/process").status_code == 202
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = client.get(f"/api/live/documents/{doc['id']}").json()
        if current["status"] != "processing":
            return current
        time.sleep(0.01)
    raise AssertionError(current)


# ---------------------------------------------------------------- 문자 도우미

def test_symbol_font_scripts_and_contrast_helpers():
    assert symbol_font_char("Symbol", 0xF0B3) == "≥" and symbol_font_char("Symbol", 0xF0B1) == "±"
    assert symbol_font_char("Symbol", 0xF0B0) == "°" and symbol_font_char("Marlett", 0xF0FC) is None
    # Wingdings는 같은 뜻의 흔한 기호로(→는 🡪 대신 →: 맑은 고딕에 없는 글자는 다시 네모가 된다). 표에 없는 코드는 자리 표시.
    assert symbol_font_char("Wingdings", 0xF0FC) == "✓" and symbol_font_char("Wingdings", 0xE0) == "→"
    assert map_symbol_font_text("Wingdings", "A \uf0e0 B")[0] == "✌ → [기호]"
    assert map_symbol_font_text("Wingdings", "à §") == ("→ ▪", 2, 0)
    assert map_symbol_font_text("Wingdings", "\uf01f") == ("[기호]", 0, 1)  # 빼면 앞뒤 관계가 사라진다
    assert map_symbol_font_text("Wingdings", "한글à")[0] == "한글→"  # 한글은 Office가 다른 글꼴로 그린다
    assert map_symbol_font_text("Calibri", "à") == ("à", 0, 0)
    assert to_script("2", "sup") == "²" and to_script("-3", "sup") == "⁻³" and to_script("2", "sub") == "₂"
    assert to_script("주1", "sup") is None  # 일부만 바꿀 수 있으면 바꾸지 않는다
    assert [to_script(text, "sup") for text in ("a", "a,b", "1,2", "TM", "nd", "o")] == ["ᵃ", "ᵃ,ᵇ", "¹,²", "™", None, None]
    assert all(reads_attached(text, kind) for text, kind in (("nd", "sup"), ("®", "sup"), ("max", "sub"))) and not reads_attached("주1", "sup")
    assert contrast_ratio("F2F2F2") < 1.6 < contrast_ratio("BFBFBF")
    assert contrast_ratio("FFFFFF", "000000") == 21.0


def test_file_names_keep_symbol_meaning():
    """엣지 케이스 6: 파일명 속 '섭씨 -70도'의 부호·단위가 문서군 판단에서 사라지지 않는다."""
    assert name_key("시료 -70℃ 보관") != name_key("시료 70℃ 보관")
    assert name_key("시료 -70℃ 보관") == name_key("시료 −70°C 보관") == name_key("시료 －70˚C 보관") == name_key("시료-70℃ 보관")
    assert name_key("측정 ±0.5") != name_key("측정 0.5")
    assert name_key("면적 25m²") == name_key("면적 25m2")
    assert name_key("보고서-2026-01") == "보고서202601"  # 구분용 붙임표는 예전처럼 무시
    assert parse_name("시료 -70℃ 보관 기준.xlsx").base_key != parse_name("시료 70℃ 보관 기준.xlsx").base_key
    assert parse_name("시료 -70℃ 보관 기준.xlsx").base_key == parse_name("시료 −70°C 보관 기준_v2.xlsx").base_key
    nfd = unicodedata.normalize("NFD", "섭씨 −70℃ 보관.xlsx")
    assert display_name(nfd) == "섭씨 −70℃ 보관.xlsx"
    assert display_name("보고서\u202excod.exe") == "보고서xcod.exe"


def test_upload_name_is_nfc_and_download_header_keeps_symbols(client):
    nfd = unicodedata.normalize("NFD", "시료 보관 −70℃ ±2 (m²).txt")
    doc = upload(client, nfd, "온도 기록".encode()).json()
    assert doc["name"] == "시료 보관 −70℃ ±2 (m²).txt" and doc["format"] == "TXT"
    response = client.get(f"/api/live/documents/{doc['id']}/source")
    assert response.status_code == 200
    assert "filename*=utf-8''" in response.headers["content-disposition"]
    assert "%E2%84%83" in response.headers["content-disposition"]  # ℃


# ---------------------------------------------------------------- 형식·DRM 판별 (엣지 케이스 8·9)

def test_gate_detects_drm_wrapped_office_files(tmp_path):
    wrapped_docx = tmp_path / "보고서.docx"
    wrapped_docx.write_bytes(files.drm_wrapped(files.edge_case_docx()))
    result = check(wrapped_docx, "DOCX", SIGNATURES)
    assert result.code == "drm_protected" and result.vendor == "합성DRM"
    assert "SYNTHETIC-DRM" in result.evidence["header_text"]
    unregistered = check(wrapped_docx, "DOCX", ())
    assert unregistered.code == "drm_suspected" and unregistered.evidence["entropy"] >= 7.5
    wrapped_xlsx = tmp_path / "점검표.xlsx"
    wrapped_xlsx.write_bytes(files.unmarked_ciphertext())
    assert check(wrapped_xlsx, "XLSX", SIGNATURES).code == "drm_suspected"


def test_gate_separates_mismatch_password_and_irm(tmp_path):
    def gate(name, data, ext):
        path = tmp_path / name
        path.write_bytes(data)
        return check(path, ext, ())

    renamed = gate("a.xlsx", files.edge_case_docx(), "XLSX")
    assert renamed.code == "format_mismatch" and renamed.detected == "docx" and "Word(DOCX)" in renamed.message
    legacy = gate("b.xlsx", cfb({"Workbook": b"\x09\x08" + b"\0" * 64}), "XLSX")
    assert legacy.code == "format_mismatch" and legacy.detected == "xls"
    password = gate("c.docx", cfb({"EncryptionInfo": b"\0" * 64, "EncryptedPackage": b"\1" * 64,
                                   "\x06DataSpaces": {"DataSpaceInfo": {"StrongEncryptionDataSpace": b"\0" * 16}}}), "DOCX")
    assert password.code == "encrypted"
    irm = gate("d.docx", cfb({"EncryptionInfo": b"\0" * 64, "EncryptedPackage": b"\1" * 64,
                              "\x06DataSpaces": {"DataSpaceInfo": {"\x09DRMEncryptedDataSpace": b"\0" * 16}}}), "DOCX")
    assert irm.code == "drm_protected" and irm.vendor == "Microsoft IRM"
    assert gate("e.xlsx", files.edge_case_xlsx(), "XLSX").passed
    assert gate("f.txt", "보관 온도 -70℃".encode(), "TXT").passed
    assert gate("g.txt", files.unmarked_ciphertext(), "TXT").code == "drm_suspected"
    assert gate("h.pdf", files.edge_case_docx(), "PDF").code == "format_mismatch"


def test_signature_config_rejects_malformed_entries():
    assert parse_signatures(" A=hex:0A0B ; B=ascii:TAG ") == (
        parse_signatures("A=hex:0a0b")[0], parse_signatures("B=ascii:TAG")[0])
    for bad in ("A", "A=hex:0", "A=hex:zz", "A=ascii:x", "A=regex:abc"):
        with pytest.raises(ValueError):
            parse_signatures(bad)


def test_drm_files_fail_with_stable_codes_without_reaching_the_parser(client, monkeypatch):
    service = client.app.state.documents
    called = []
    monkeypatch.setattr(service.parsers, "parse", lambda *args: called.append(args))
    protected = processed(client, "보고서.docx", files.drm_wrapped(files.edge_case_docx()))
    assert protected["status"] == "failed" and protected["error_code"] == "drm_protected"
    assert "합성DRM" in protected["error"] and "해제" in protected["error"]
    suspected = processed(client, "점검표.xlsx", files.unmarked_ciphertext())
    assert suspected["status"] == "failed" and suspected["error_code"] == "drm_suspected"
    unsupported = processed(client, "그림.heic", b"example")
    assert unsupported["status"] == "unsupported" and unsupported["error_code"] == "unsupported_format"
    assert called == []
    structure = client.post(f"/api/live/documents/{protected['id']}/structure").json()
    assert "drm-suspect" in structure["root"]["flags"] and structure["root"]["stats"]["drm_vendor"] == "합성DRM"


# ---------------------------------------------------------------- 사본 보정

def _part(data: bytes, name: str) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return archive.read(name).decode("utf-8")


def test_prepare_converts_symbol_font_and_scripts_only_in_the_copy(tmp_path):
    source = tmp_path / "edge.docx"
    original = files.edge_case_docx()
    source.write_bytes(original)
    stats = prepare_copy(source, tmp_path / "prepared.docx", "DOCX")
    assert stats.symbol_font_converted == 2 and stats.scripts_converted == 3 and stats.scripts_kept == 0
    xml = _part((tmp_path / "prepared.docx").read_bytes(), "word/document.xml")
    assert "w:sym" not in xml and "≥" in xml and "±0.2" not in xml  # ±는 별도 run으로 들어간다
    assert ">²<" in xml and ">₂<" in xml and ">⁻³<" in xml
    assert source.read_bytes() == original  # 원본은 그대로
    assert "xmlns:wps=" in xml and 'mc:Ignorable="wps wpg asvg"' in xml  # 접두어·나머지 XML 유지

    unconvertible = tmp_path / "note.docx"
    unconvertible.write_bytes(files.docx(files.para(files.run("각주"), files.run("주1", sup=True))))
    kept = prepare_copy(unconvertible, tmp_path / "note-prepared.docx", "DOCX")
    assert kept.scripts_converted == 0 and kept.scripts_kept == 1 and not kept.changed

    sheet = tmp_path / "edge.xlsx"
    sheet.write_bytes(files.edge_case_xlsx())
    xstats = prepare_copy(sheet, tmp_path / "prepared.xlsx", "XLSX")
    shared = _part((tmp_path / "prepared.xlsx").read_bytes(), "xl/sharedStrings.xml")
    assert xstats.scripts_converted == 3 and ">²<" in shared and ">³<" in shared and ">₂<" in shared

    slide = tmp_path / "deck.pptx"
    slide.write_bytes(files._package({"ppt/slides/slide1.xml": (
        '<p:sld xmlns:p="p" xmlns:a="a"><a:p><a:r><a:t>면적 m</a:t></a:r><a:r><a:rPr baseline="30000"/><a:t>2</a:t></a:r>'
        '<a:r><a:rPr><a:sym typeface="Symbol"/></a:rPr><a:t></a:t></a:r></a:p></p:sld>')}))
    pstats = prepare_copy(slide, tmp_path / "prepared.pptx", "PPTX")
    slide_xml = _part((tmp_path / "prepared.pptx").read_bytes(), "ppt/slides/slide1.xml")
    assert pstats.scripts_converted == 1 and pstats.symbol_font_converted == 1 and ">²<" in slide_xml and ">≥<" in slide_xml


WINGDINGS = 'w:ascii="Wingdings" w:hAnsi="Wingdings"'


def _word_font_slots() -> bytes:
    """Word가 기호 글꼴로 그리는 글자: 사설 영역은 hAnsi 칸(eastAsia 힌트면 eastAsia 칸), 0x80~0xFF는 hAnsi 칸이고
    글꼴은 직접 서식 → 문자 스타일 → 문단 스타일(바탕 스타일 포함) 순으로 물려받는다. 테마 글꼴 속성은 같은 칸의 글꼴 이름보다 앞선다."""
    styles = (files.font_style("paragraph", "Normal", "", default=True) + files.font_style("character", "SymChar", WINGDINGS)
              + files.font_style("paragraph", "SymPara", WINGDINGS, "Normal") + files.font_style("paragraph", "SymChild", "", "SymPara"))
    body = "".join([
        files.para(files.run("A "), files.fonts_run("", 'w:ascii="맑은 고딕" w:eastAsia="맑은 고딕" w:hAnsi="Wingdings"'), files.run(" B")),
        files.para(files.run("C "), files.fonts_run("", style="SymChar"), files.run(" D")),
        files.styled_para("SymChild", files.run(" 문단 스타일")),
        files.para(files.fonts_run("", 'w:ascii="Wingdings" w:eastAsia="Wingdings" w:hAnsi="Wingdings" w:hint="eastAsia"'), files.run(" 힌트")),
        files.para(files.fonts_run("§ 항목", WINGDINGS)),
        files.para(files.run("테마 "), files.fonts_run("", 'w:asciiTheme="minorHAnsi" w:hAnsiTheme="minorHAnsi" ' + WINGDINGS)),
    ])
    numbering = files.numbering_xml([("decimal", "%1.", "Wingdings"), ("bullet", "§", "Wingdings"), ("bullet", "o", "Courier New"),
                                     ("bullet", "", "Wingdings")])
    return files.docx(body + "".join(files.list_para(n, f"목록 {n}") for n in range(1, 5)), styles=styles, numbering=numbering)


FONT_SLOT_LINES = ["A → B", "C → D", "• 문단 스타일", "• 힌트", "▪ 항목", "테마 "]


def test_symbol_font_glyphs_follow_word_font_slots_and_style_inheritance(tmp_path):
    source = tmp_path / "slots.docx"
    source.write_bytes(_word_font_slots())
    stats = prepare_copy(source, tmp_path / "prepared.docx", "DOCX")
    xml = _part((tmp_path / "prepared.docx").read_bytes(), "word/document.xml")
    paragraphs = ["".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", p)) for p in xml.split("</w:p>")][:6]
    assert paragraphs == FONT_SLOT_LINES
    # 번호 수준은 사설 영역만('%1.'은 그대로), 글머리 기호 수준은 글 전체. 표에 없는 글머리 기호는 자리 표시로 바꾸지 않는다.
    numbering = _part((tmp_path / "prepared.docx").read_bytes(), "word/numbering.xml")
    assert re.findall(r'lvlText w:val="([^"]*)"', numbering) == ["→%1.", "▪", "o", ""]
    assert stats.symbol_font_converted == 7 and stats.symbol_font_unmapped == 0

    inventory = probe(source, "DOCX")
    assert inventory["symbol_font"]["converted"] == 5 and inventory["symbol_font"]["unmapped"] == 0
    lines = [line.text for line in read_source(source, "DOCX", Settings(runtime_dir=tmp_path)).units[0].lines]
    assert lines[:6] == FONT_SLOT_LINES  # 자동 대조의 원본 글자도 파서 사본과 같은 규칙으로 읽는다


def _with_parts(data: bytes, parts: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            target.writestr(info, source.read(info))
        for name, text in parts.items():
            target.writestr(name, text)
    return out.getvalue()


def test_table_bullet_codes_without_a_resolved_symbol_font_use_the_documents_symbol_font(tmp_path):
    """표 칸의 글머리 기호(U+F09F·U+F0E0)가 실행 서식에 기호 글꼴 없이 들어 있다: Word 화면에서는 표 스타일 같은 다른 층의 기호 글꼴로 그린다.
    스타일이 쓰는 기호 글꼴(없으면 글꼴 표)로 읽는다. 후보 글꼴마다 글자가 다르면 그중 글머리·화살표인 글자 하나를 고르고
    (Symbol ◊·Wingdings →), 그래도 하나로 정해지지 않으면 [기호]로 자리를 남긴다. 직접 정한 다른 글꼴이면 그대로."""
    table_style = ('<w:style w:type="table" w:styleId="Check"><w:name w:val="Check"/><w:tblStylePr w:type="firstCol">'
                   '<w:rPr><w:rFonts w:ascii="Wingdings" w:hAnsi="Wingdings"/></w:rPr></w:tblStylePr></w:style>')
    rows = [[files.cell(files.para(files.run("\uf09f 첫 항목"))), files.cell("값")],
            [files.cell(files.para(files.run("\uf0e0 화살표"))), files.cell("값")],
            [files.cell(files.para(files.fonts_run("\uf0e0", 'w:ascii="Arial" w:hAnsi="Arial"'), files.run(" 직접 Arial"))), files.cell("값")],
            [files.cell(files.para(files.run("\uf0a7 \uf0d8 \uf06c \uf0ab 여러 기호"))), files.cell("값")]]
    font_table = '<w:fonts xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:font w:name="Symbol"/><w:font w:name="Wingdings"/></w:fonts>'
    styled = _with_parts(files.docx(files.table(rows, 2), styles=table_style), {"word/fontTable.xml": font_table})
    plain = _with_parts(files.docx(files.table(rows[:2] + rows[3:], 2)), {"word/fontTable.xml": font_table})
    # Symbol ♣·¬·λ 대신 Wingdings ▪·➢·●. U+F0AB는 Symbol ↔·Wingdings ★ 둘 다 글머리·화살표라 정하지 않는다.
    expected = {"styled": ["• 첫 항목", "→ 화살표", "\uf0e0 직접 Arial", "▪ ➢ ● ★ 여러 기호"],
                "plain": ["• 첫 항목", "→ 화살표", "▪ ➢ ● [기호] 여러 기호"]}
    for name, data in (("styled", styled), ("plain", plain)):
        source = tmp_path / f"{name}.docx"
        source.write_bytes(data)
        prepare_copy(source, tmp_path / f"{name}-prepared.docx", "DOCX")
        xml = _part((tmp_path / f"{name}-prepared.docx").read_bytes(), "word/document.xml")
        cells = ["".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", cell)) for cell in re.findall(r"<w:tc>.*?</w:tc>", xml)][::2]
        assert cells == expected[name]  # 스타일에 Wingdings만이면 그 글꼴. 글꼴 표에 Symbol·Wingdings가 함께면 글머리·화살표인 쪽
        lines = [line.text for line in read_source(source, "DOCX", Settings(runtime_dir=tmp_path)).units[0].lines]
        assert all(cell in " ".join(lines) for cell in expected[name])  # 자동 대조의 원본 글자도 같은 규칙


def _symbol_field(instr: str, stored: str, fonts: str = "") -> str:
    """Word 복합 필드: 시작 · 필드 코드 · 구분 · 저장된 결과 실행 · 끝."""
    props = f"<w:rPr><w:rFonts {fonts}/></w:rPr>" if fonts else ""
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve">{instr}</w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f'<w:r>{props}<w:t>{stored}</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def test_word_symbol_fields_show_the_symbol_the_field_draws(client, tmp_path):
    """SYMBOL 필드(옛 .doc에서 넘어온 문서·서식 파일의 글머리)는 필드 코드에 기호 글꼴을 적는다. 파서는 필드 코드를 버리고
    저장된 결과 글자(글꼴 서식 없는 U+F0xx)만 읽어 네모가 된다. 필드 코드의 글꼴로 바꾸고, 결과가 없는 단순 필드는 기호를 넣는다.
    닫히지 않은 필드가 다음 문단 글을 덮지 않고, 기호 삽입으로 얻은 '·'를 실행의 Symbol 글꼴로 다시 바꾸지 않는다."""
    pytest.importorskip("docling.document_converter")
    body = (files.table([[files.cell(files.para(_symbol_field(' SYMBOL 224 \\f "Wingdings" \\s 10 ', "\uf0e0"), files.run(" 화살표 항목"))),
                          files.cell("값")],
                         [files.cell(files.para('<w:fldSimple w:instr=" SYMBOL 159 \\f Wingdings "><w:r><w:t>\uf09f</w:t></w:r></w:fldSimple>',
                                                files.run(" 점 항목"))), files.cell("값")]], 2)
            + files.para('<w:fldSimple w:instr="SYMBOL 252 \\f &quot;Wingdings&quot;"/>', files.run(" 확인"))
            + files.para(_symbol_field(" SYMBOL 0xB7 ", "\uf0b7", 'w:ascii="Symbol" w:hAnsi="Symbol"'), files.run(" 글꼴은 결과 실행"))
            + files.para(files.fonts_run("A", 'w:ascii="Symbol" w:hAnsi="Symbol"'),
                         '<w:r><w:rPr><w:rFonts w:ascii="Symbol" w:hAnsi="Symbol"/></w:rPr><w:sym w:font="Wingdings" w:char="F09E"/></w:r>')
            + files.para('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText>SYMBOL 224 \\f Wingdings</w:instrText></w:r>'
                         '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>\uf0e0</w:t></w:r>')
            + files.para(files.run("닫히지 않은 필드 다음 문단")))
    data = files.docx(body)
    expected = ["→ 화살표 항목", "• 점 항목", "✓ 확인", "• 글꼴은 결과 실행", "Α·", "→", "닫히지 않은 필드 다음 문단"]
    source = tmp_path / "fields.docx"
    source.write_bytes(data)
    stats = prepare_copy(source, tmp_path / "fields-prepared.docx", "DOCX")
    assert stats.symbol_font_converted >= 5 and stats.symbol_font_unmapped == 0
    xml = _part((tmp_path / "fields-prepared.docx").read_bytes(), "word/document.xml")
    paragraphs = ["".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", p)) for p in re.findall(r"<w:p>.*?</w:p>", xml)]
    assert [p for p in paragraphs if p != "값"] == expected
    lines = [line.text for line in read_source(source, "DOCX", Settings(runtime_dir=tmp_path)).units[0].lines]
    assert all(any(text in line for line in lines) for text in expected)  # 자동 대조의 원본 글자도 같은 규칙
    doc = processed(client, "필드.docx", data, timeout=60)
    assert doc["status"] == "completed", doc
    markdown = client.get(f"/api/live/documents/{doc['id']}/result").json()["markdown"]
    assert all(text in markdown for text in expected) and "\uf0e0" not in markdown and "\uf09f" not in markdown, markdown


def test_display_copy_maps_only_symbol_glyphs_and_downloads_stay_original(client):
    data = _word_font_slots()
    doc = upload(client, "기호.docx", data).json()
    shown = client.get(f"/api/live/documents/{doc['id']}/source", params={"view": "display"})
    assert shown.status_code == 200 and shown.content != data
    xml = _part(shown.content, "word/document.xml")
    assert "→" in xml and "</w:t>" in xml  # 테마 글꼴 글자는 Word에서도 기호 글꼴로 그리지 않는다
    assert 'lvlText w:val="▪"' in _part(shown.content, "word/numbering.xml")
    assert client.get(f"/api/live/documents/{doc['id']}/source").content == data
    assert list(client.app.state.documents.settings.work.iterdir()) == []  # 보낸 뒤 사본을 지운다

    scripts = files.docx(files.para(files.run("면적 m"), files.run("2", sup=True)))
    plain = upload(client, "첨자.docx", scripts).json()
    assert client.get(f"/api/live/documents/{plain['id']}/source", params={"view": "display"}).content == scripts  # 첨자 서식은 원본 그대로 그린다
    workbook = files.edge_case_xlsx()
    sheet = upload(client, "표.xlsx", workbook).json()
    assert client.get(f"/api/live/documents/{sheet['id']}/source", params={"view": "display"}).content == workbook
    assert client.get(f"/api/live/documents/{doc['id']}/source", params={"view": "other"}).status_code == 422


# ---------------------------------------------------------------- 원본 인벤토리

def test_docx_inventory_covers_each_edge_case(tmp_path):
    path = tmp_path / "edge.docx"
    path.write_bytes(files.edge_case_docx())
    inv = probe(path, "DOCX")
    assert inv["symbol_font"]["converted"] == 2 and inv["scripts"]["converted"] == 3
    assert inv["symbols"]["≥"] == 2 and inv["symbols"]["±"] == 2 and inv["symbols"]["²"] == 1 and inv["symbols"]["∓"] == 1
    assert [e["text"] for e in inv["low_contrast"]] == ["내부 검토용 흰회색 문구"] and inv["low_contrast"][0]["ratio"] < 1.6
    assert [e["text"] for e in inv["hidden"]] == ["인쇄 안 되는 숨김 문구"]
    assert {(m["rows"], m["cols"], m["value"]) for m in inv["merged"]} == {(1, 3, "시험 조건"), (2, 1, "보관")}
    assert [(i["kind"], i["text"]) for i in inv["items"]] == [
        ("floating_text", "표 위 메모: 재측정 필요"), ("svg_text", "설정 온도 -70℃"), ("svg_text", "허용 편차 ±2℃")]
    images = inv["images"]
    assert images["svg"] == 1 and images["svg_with_text"] == 1 and images["raster_in_svg"] == 1
    assert images["raster"] == 2 and images["in_groups"] == 2  # 그룹 안 그림(그림 위에 겹친 그림)


def test_xlsx_inventory_finds_merges_drawing_text_and_near_white_cells(tmp_path):
    path = tmp_path / "edge.xlsx"
    path.write_bytes(files.edge_case_xlsx())
    inv = probe(path, "XLSX")
    assert {m["location"]: m["value"] for m in inv["merged"]} == {"시험 조건!A1:D1": "온도 조건", "시험 조건!B7:D7": "공통"}
    assert [e["location"] for e in inv["low_contrast"]] == ["시험 조건!D3"]
    box = inv["items"][0]
    assert box["kind"] == "floating_text" and box["location"] == "시험 조건!B3:D5 도형"
    assert (box["sheet"], box["row"], box["column"], box["columns"]) == ("시험 조건", 3, 2, 3)
    assert inv["scripts"]["converted"] == 3 and inv["images"]["raster"] == 1


def test_symbol_heavy_file_counts_215_including_formatted_squares(tmp_path):
    """엣지 케이스 7: 제곱을 포함한 특수기호 215건. 위첨자 서식 '2'도 '²'로 센다."""
    data, expected = files.symbol_heavy_docx()
    path = tmp_path / "symbols.docx"
    path.write_bytes(data)
    inv = probe(path, "DOCX")
    assert inv["symbol_total"] == 215 and inv["symbols"] == {ch: n for ch, n in expected.items()}
    flattened = "\n".join(line.replace("²", "2") if "면적" in line else line for line in _docx_lines(data))
    _, _, warnings, report = assess(inv, flattened, None)
    assert report["symbols"]["lost"] == {"²": 7}
    assert any(w.startswith("특수기호 7건이 결과에서 빠짐(원문 215건)") for w in warnings)


def _docx_lines(data: bytes) -> list[str]:
    xml = _part(data, "word/document.xml")
    lines = []
    for paragraph in xml.split("</w:p>"):
        texts = re.findall(r"<w:t[^>]*>([^<]*)</w:t>", paragraph)
        sup = re.search(r'superscript"/></w:rPr><w:t[^>]*>([^<]*)<', paragraph)
        line = "".join(texts)
        if sup:
            line = line[: -len(sup.group(1))] + "²"
        if line:
            lines.append(line)
    return lines


# ---------------------------------------------------------------- 대조·보충

def test_assess_reports_docling_losses_and_supplements_missing_text(tmp_path):
    path = tmp_path / "edge.docx"
    path.write_bytes(files.edge_case_docx())
    final, locations, warnings, report = assess(probe(path, "DOCX"), DOCLING_DOCX_UNPREPARED, None)
    lost = report["symbols"]["lost"]
    assert lost["≥"] == 1 and lost["±"] == 1 and lost["²"] == 1 and lost["₂"] == 1 and lost["⁻"] == 1
    codes = {f["code"] for f in report["findings"]}
    assert {"symbol_lost", "script_flattened", "low_contrast_text", "merged_cells", "supplemented", "images_not_read", "hidden_text"} <= codes
    assert "표 위 메모" not in final.split("<!-- docops:supplement -->")[1]  # 이미 본문에 있는 글상자는 다시 넣지 않는다
    assert "- [SVG 글자 · 문단 7 SVG 그림] 설정 온도 -70℃" in final
    assert any("흰색에 가까운 글자 1건" in w for w in warnings)
    assert any(w.startswith("래스터 그림 3개") for w in warnings)


def test_xlsx_supplement_keeps_sheet_location(tmp_path):
    path = tmp_path / "edge.xlsx"
    path.write_bytes(files.edge_case_xlsx())
    final, locations, warnings, report = assess(probe(path, "XLSX"), DOCLING_XLSX_PREPARED, {"scripts_converted": 3})
    lines = final.split("\n")
    assert len(locations) == 1
    location = locations[0]
    assert lines[location.start_line - 1] == "- [글상자 · 시험 조건!B3:D5 도형] 표 위 글상자: 단위 확인 필요"
    assert (location.sheet, location.row, location.column, location.columns) == ("시험 조건", 3, 2, 3)
    assert report["symbols"]["lost"] == {} and report["supplemented"] == 1


def test_api_parses_prepared_copy_and_stores_fidelity_report(client, monkeypatch):
    service = client.app.state.documents
    seen = {}

    def fake_parse(path, extension, options=None):
        seen["path"], seen["shared"] = path, _part(path.read_bytes(), "xl/sharedStrings.xml")
        return ParsedDocument(markdown=DOCLING_XLSX_PREPARED, parser="docling", parser_version="test")

    monkeypatch.setattr(service.parsers, "parse", fake_parse)
    doc = processed(client, "시료 보관 −70℃ 기준.xlsx", files.edge_case_xlsx())
    assert doc["status"] == "completed" and doc["error_code"] is None
    assert seen["path"].name == "prepared.xlsx" and ">²<" in seen["shared"]
    assert not seen["path"].exists() and list(service.settings.work.iterdir()) == []  # 사본은 처리 후 지운다
    result = client.get(f"/api/live/documents/{doc['id']}/result").json()
    assert "표 위 글상자: 단위 확인 필요" in result["markdown"]
    assert result["fidelity"]["prepared"]["scripts_converted"] == 3 and result["fidelity"]["supplemented"] == 1
    assert any("병합 셀 2개" in w for w in result["warnings"])
    run = client.get(f"/api/live/documents/{doc['id']}/runs").json()["runs"][0]
    stored = client.get(f"/api/live/documents/{doc['id']}/runs/{run['run_id']}").json()
    assert stored["fidelity"] == result["fidelity"]
    assert any(loc.get("sheet") == "시험 조건" and loc.get("row") == 3 for loc in stored["locations"])


def test_prepared_copy_failure_falls_back_to_original(client, monkeypatch):
    from app.adapters.base import ParserError
    service = client.app.state.documents
    calls = []

    def flaky(path, extension, options=None):
        calls.append(path.name)
        if path.name.startswith("prepared"):
            raise ParserError("사본 실패 예시")
        return ParsedDocument(markdown="면적 m2", parser="docling", parser_version="test")

    monkeypatch.setattr(service.parsers, "parse", flaky)
    doc = processed(client, "edge.docx", files.edge_case_docx())
    assert doc["status"] == "completed" and calls[0] == "prepared.docx" and calls[1].endswith(".docx") and len(calls) == 2
    result = client.get(f"/api/live/documents/{doc['id']}/result").json()
    assert any("원본으로 파싱했습니다" in w for w in result["warnings"])
    assert result["fidelity"]["prepared"] is None
    assert any(f["code"] == "script_flattened" for f in result["fidelity"]["findings"])


# ---------------------------------------------------------------- Docling 실측 (설치된 환경에서만)

def test_real_docling_recovers_symbols_and_scripts(tmp_path):
    pytest.importorskip("docling.document_converter")
    from app.adapters.docling import DoclingAdapter
    adapter = DoclingAdapter(Settings(runtime_dir=tmp_path))
    for name, data, ext in (("edge.docx", files.edge_case_docx(), "DOCX"), ("edge.xlsx", files.edge_case_xlsx(), "XLSX")):
        source, prepared = tmp_path / name, tmp_path / f"prepared-{name}"
        source.write_bytes(data)
        before = adapter.parse(source, ext).markdown
        prepare_copy(source, prepared, ext)
        after = adapter.parse(prepared, ext).markdown
        assert "m2" in before and "m²" in after
        if ext == "DOCX":
            assert "압력  10" in before and "압력 ≥ 10" in after and "10⁻³" in after and "H₂O" in after
        else:
            assert "CO2" in before and "CO₂" in after and "mg/m³" in after
        final, _, _, report = assess(probe(source, ext), after, None)
        assert report["symbols"]["lost"] == {}


# ---------------------------------------------------------------- 이미 설치된 환경에서 정상 파일을 막지 않는지

def test_gate_never_rejects_text_that_the_text_parser_can_read(client, tmp_path):
    """문서번호 'BMR-…'(BMP 서명 'BM'), 로그 속 '%PDF-' 같은 서명 문자열이 있어도 텍스트로 처리한다."""
    samples = {
        "배치기록.txt": "BMR-2026-0842 배치 기록\n보관 −70℃".encode(),
        "업로드.log": b"2026-11-19 upload ok header=%PDF-1.7 size=10",
        "점검.md": "BM 점검 결과".encode("cp949"),
        "목록.csv": "BMR-2026-0842,−70℃\n".encode(),
    }
    for name, data in samples.items():
        path = tmp_path / name
        path.write_bytes(data)
        assert check(path, name.rsplit(".", 1)[1].upper(), SIGNATURES).passed, name
        assert processed(client, name, data)["status"] == "completed", name
    from app.format_readers.signature import sniff
    assert sniff("BMR-2026-0842".encode()) == "text"
    real_bmp = b"BM" + (70).to_bytes(4, "little") + b"\0" * 4 + (54).to_bytes(4, "little") + (40).to_bytes(4, "little") + b"\0" * 40
    assert sniff(real_bmp) == "image"


def test_office_main_part_is_found_through_package_relationships(tmp_path):
    """본문 파일 이름이 'word/document2.xml'이어도(일부 생성 도구) 형식 불일치로 막지 않고 점검한다."""
    with zipfile.ZipFile(io.BytesIO(files.edge_case_docx())) as archive:
        parts = {info.filename: archive.read(info) for info in archive.infolist()}
    renamed = {("word/document2.xml" if name == "word/document.xml" else name.replace("word/_rels/document.xml.rels", "word/_rels/document2.xml.rels")): data
               for name, data in parts.items()}
    renamed["_rels/.rels"] = parts["_rels/.rels"].replace(b"word/document.xml", b"word/document2.xml")
    renamed["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(b"/word/document.xml", b"/word/document2.xml")
    path = tmp_path / "renamed.docx"
    path.write_bytes(files._package(renamed))
    gate = check(path, "DOCX", ())
    assert gate.passed and gate.evidence["main_part"] == "word/document2.xml"
    assert check(path, "XLSX", ()).code == "format_mismatch"
    inventory = probe(path, "DOCX")
    assert inventory["symbol_font"]["converted"] == 2 and inventory["items"][0]["text"] == "표 위 메모: 재측정 필요"
    stats = prepare_copy(path, tmp_path / "prepared.docx", "DOCX")
    assert stats.parts_changed == ["word/document2.xml"] and stats.scripts_converted == 3
