"""화면에 보이는 대로 읽기: XLSX 열 너비·숨김·표시 형식·기호 글꼴·글상자·칸 안 체크박스, PDF 양식 값·가린 글자·CropBox,
메일의 cid 그림과 다른 형식으로 붙은 메일, 파싱 옵션 검사. 모두 합성 파일이다."""
from email.message import EmailMessage
import io
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.xlsx_controls import control_texts, read_controls, read_text_boxes
from app.xlsx_format import display
from app.xlsx_layout import read_layouts
from main import create_app
from tests import edge_case_files as files


def _patch(data: bytes, edits: dict) -> bytes:
    """ZIP 안 부분 고치기: {이름: 새 글 | (옛 글, 새 글)}."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        names = source.namelist()
        for name in names:
            body = source.read(name)
            edit = edits.get(name)
            if isinstance(edit, tuple):
                assert edit[0].encode() in body, (name, edit[0])
                body = body.replace(edit[0].encode(), edit[1].encode(), 1)
            elif isinstance(edit, str):
                body = edit.encode()
            target.writestr(name, body)
        for name, edit in edits.items():
            if name not in names:
                target.writestr(name, edit.encode())
    return out.getvalue()


def _parse(client, name: str, data: bytes, options: dict | None = None) -> tuple[dict, dict, dict]:
    doc = client.post("/api/live/documents", **raw(name, data)).json()
    assert client.post(f"/api/live/documents/{doc['id']}/process", json=options).status_code == 202
    for _ in range(300):
        if client.get(f"/api/live/documents/{doc['id']}").json()["status"] != "processing":
            break
        time.sleep(0.1)
    state = client.get(f"/api/live/documents/{doc['id']}").json()
    assert state["status"] == "completed", state
    result = client.get(f"/api/live/documents/{doc['id']}/result").json()
    run = client.get(f"/api/live/documents/{doc['id']}/runs").json()["runs"][0]
    stored = client.get(f"/api/live/documents/{doc['id']}/runs/{run['run_id']}").json()
    for _ in range(100):
        report = client.get(f"/api/live/documents/{doc['id']}/verify").json()
        if "spots" in report:
            break
        time.sleep(0.2)
    return result, stored, report


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as test_client:
        yield test_client


# ---------------------------------------------------------------- XLSX

ROWS = {"A1": "질문", "B1": "답안", "C1": "증빙", "A2": "장비 목록이 최신입니까?", "C2": "INV-038",
        "A3": "임시 장비", "B3": "있음", "C3": "INV-041", "A4": "보조 회선", "B4": "없음", "C4": "NET-009"}


def test_checkbox_in_a_wide_column_stays_in_that_column(tmp_path):
    """기본 열 폭(64px)으로 계산하면 넓은 B열 안쪽의 'No'가 C열로 밀린다. 실제 열 너비로 칸을 고른다."""
    data = files.xlsx(ROWS, sheet="실사")
    data = _patch(data, {"xl/worksheets/sheet1.xml": ("<sheetData>", '<cols><col min="2" max="2" width="46" customWidth="1"/></cols><sheetData>')})
    data = files.with_form_controls(data, [("Yes", "Checkbox", 1, (1, 6, 1, 4, 1, 66, 1, 25)),
                                           ("No", "Checkbox", 0, (1, 75, 1, 4, 1, 135, 1, 25))])
    path = tmp_path / "실사.xlsx"
    path.write_bytes(data)
    layouts = read_layouts(path)
    assert layouts["실사"].col_px(2) == 322 and layouts["실사"].col_px(3) == 64
    controls, _ = read_controls(path, layouts)
    assert control_texts(controls["실사"]) == {(2, 2): "☑ Yes ☐ No"}


DAY = __import__("datetime").datetime(2026, 12, 11)


def test_number_formats_show_what_excel_shows():
    assert display(47, "00000") == "00047" and display(0, '0.00" bar"') == "0.00 bar"
    assert display(10203.45, '#,##0.00" ppm"') == "10,203.45 ppm" and display(0.00037, "0.00%") == "0.04%"
    assert display(-5, "#,##0;(#,##0)") == "(5)" and display(7, "000-00") == "000-07" and display(1234567, '#,##0,"천"') == "1,235천"
    assert display(0.30000000000000004, "General") == "0.3" and display(47.0, "General") == "47"
    # 마지막 숫자 자리 뒤·소수점 바로 앞의 쉼표도 1,000으로 나눈다(Microsoft 문서의 백만 단위 '0.0,,"M"').
    assert display(2_500_000, '0.0,,"M"') == "2.5M" and display(2_500_000, '#,##0.0,,"M"') == "2.5M"
    assert display(1234, "0,.0") == "1.2" and display(1_234_567, "#,##0.00,") == "1,234.57" and display(-2_500_000, '0.0,,"M";(0.0,,"M")') == "(2.5M)"
    # 분수·지수·날짜·조건·한자 숫자·요일은 원본 보기와 같은 해석기로 푼다
    assert display(1.25, "# ?/?") == "1 1/4" and display(12, "0.00E+00") == "1.20E+01" and display(150, '[>100]"큼";0') == "큼"
    assert display(123, "[DBNum1][$-412]General") == "一百二十三" and display(DAY, "yyyy-mm-dd aaaa") == "2026-12-11 금요일"
    # 지역 형식 기본 서식(14·22번)은 한국어 간단한 날짜, 정의 없이 번호만 있는 동아시아 기본 서식(31번 등)은 그 뜻으로
    assert display(DAY, "mm-dd-yy", number_id=14) == "2026-12-11" and display(DAY, "m/d/yy h:mm", number_id=22) == "2026-12-11 0:00"
    assert display(46367.0, "General", number_id=31) == "2026년 12월 11일" and display(46367.0, "General") == "46367"
    assert display(True, "0") is None and display("00047", "@") is None


def test_hidden_rows_and_columns_follow_the_parse_option(client):
    pytest.importorskip("docling.document_converter")
    import openpyxl
    from openpyxl.styles import Font
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "교정 대장"
    for row in (("설비", "성적서", "이전 값", "상태", "기호"), ("PX-01", 47, "OLD-047", "유효", "à"),
                ("PX-02", "00048-A", "OLD-048", "보존", "§"), ("PX-03", 0, "OLD-049", "유효", "è")):
        sheet.append(row)
    sheet["B2"].number_format = "00000"
    sheet["B4"].number_format = '0.00" bar"'
    for ref in ("E2", "E3", "E4"):
        sheet[ref].font = Font(name="Wingdings")
    sheet.column_dimensions["C"].hidden = True
    sheet.row_dimensions[3].hidden = True
    data = io.BytesIO()
    book.save(data)

    result, stored, report = _parse(client, "교정 대장.xlsx", data.getvalue())
    text = result["markdown"]
    assert "OLD-047" not in text and "PX-02" not in text and "00048-A" not in text
    assert "00047" in text and "0.00 bar" in text and "→" in text and "à" not in text
    assert stored["evidence"]["hidden"] == "exclude" and stored["evidence"]["hidden_dropped_cells"] >= 5
    assert any(w.startswith("숨긴 행·열을 결과에서 뺐습니다('교정 대장' 열 C · 행 3") for w in result["warnings"]), result["warnings"]
    rows = {loc["row"]: text.split("\n")[loc["start_line"] - 1] for loc in stored["locations"] if loc.get("row")}
    assert "PX-01" in rows[2] and "PX-03" in rows[4] and 3 not in rows  # 원문 행 번호가 숨긴 행을 건너뛴다
    assert report["spots_total"] == 0, report["spots"]  # 원본 쪽도 같은 정책·표시 형식·기호로 읽는다

    included, stored, report = _parse(client, "교정 대장 포함.xlsx", data.getvalue(), {"xlsx_hidden": "include"})
    assert "OLD-047" in included["markdown"] and "00048-A" in included["markdown"]
    assert stored["evidence"]["hidden"] == "include" and report["spots_total"] == 0, report["spots"]
    assert any("숨긴 행·열이 결과에 들어 있습니다" in w for w in included["warnings"])


def test_text_box_over_a_cell_goes_into_that_cell_even_inside_alternate_content(client, tmp_path):
    data = files.xlsx({"A1": "항목", "B1": "값", "A2": "예외 승인 증빙", "A3": "분류", "B3": "Cisco"}, sheet="실사",
                      text_boxes=[("별도 승인번호 EX-26-014", (1, 1, 3, 1))])
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        drawing = archive.read("xl/drawings/drawing1.xml").decode()
    start, end = drawing.index("<xdr:sp"), drawing.index("</xdr:sp>") + len("</xdr:sp>")
    wrapped = (drawing[:start] + '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
               '<mc:Choice Requires="a14">' + drawing[start:end] + "</mc:Choice><mc:Fallback/></mc:AlternateContent>" + drawing[end:])
    data = _patch(data, {"xl/drawings/drawing1.xml": wrapped})
    path = tmp_path / "글상자.xlsx"
    path.write_bytes(data)
    assert read_text_boxes(path) == {"실사": {(2, 2): "별도 승인번호 EX-26-014"}}
    from app.source_preview import worksheet_preview
    preview = worksheet_preview(path, "실사", "A3")
    assert preview["cell"] == "A3" and preview["rows"][1][1] == ""  # 요청한 칸 주소를 그대로 돌려준다. 글상자는 칸 값이 아니다
    box = next(item for item in preview["drawings"] if item["kind"] == "shape")  # 원본 보기는 글상자를 원래 자리에 그린다
    assert box["at"] == "B2" and box["from"] == [1, 1, 0, 0] and box["to"] == [1, 3, 0, 0]
    assert [run["text"] for paragraph in box["text"]["paragraphs"] for run in paragraph["runs"]] == ["별도 승인번호 EX-26-014"]
    if pytest.importorskip("docling.document_converter"):
        result, _, report = _parse(client, "글상자.xlsx", data)
        line = next(line for line in result["markdown"].split("\n") if "예외 승인 증빙" in line)
        assert "별도 승인번호 EX-26-014" in line and "보충 추출" not in result["markdown"]
        assert report["spots_total"] == 0, report["spots"]


def test_picture_and_text_box_in_one_merged_cell_keep_both_in_reading_order(client, monkeypatch, tmp_path):
    """A1:D1 병합 칸의 왼쪽(A1)에 로고 그림, 오른쪽(D1)에 글상자: 둘 다 그 병합 칸에 왼쪽→오른쪽 순서로 남는다.
    그림 OCR이 없으면 '[그림 A1]' 자리 표시, 있으면 그 자리에 읽은 글. 같은 칸의 원본 값과 다르다고 짚지 않는다."""
    data = files.xlsx({"E1": "Rev.3", "A2": "항목", "B2": "값", "C2": "단위", "D2": "비고", "E2": "담당",
                       "A3": "온도", "B3": 5, "C3": "℃", "D3": "-", "E3": "김"}, sheet="1.General Info",
                      merges=["A1:D1"], text_boxes=[("SAMSUNG CONFIDENTIAL", (3, 0, 4, 1))], picture_at=(0, 0))
    path = tmp_path / "로고.xlsx"
    path.write_bytes(data)
    assert read_text_boxes(path) == {"1.General Info": {(1, 1): "SAMSUNG CONFIDENTIAL"}}  # 원본 글자: 그림은 글이 아니다
    assert read_text_boxes(path, pictures=True) == {"1.General Info": {(1, 1): "[그림 A1] SAMSUNG CONFIDENTIAL"}}
    from app.source_preview import worksheet_preview
    preview = worksheet_preview(path, "1.General Info", "A1")  # 원본 보기는 칸 값 대신 원래 자리에 그림과 글상자를 그린다
    assert preview["rows"][0][0] == "" and [(item["kind"], item["at"]) for item in preview["drawings"]] == [("shape", "A1"), ("picture", "A1")]
    assert preview["drawings"][1]["src"] == "xl/media/image1.png" and preview["drawings"][1]["drawable"] is True
    pytest.importorskip("docling.document_converter")
    result, _, report = _parse(client, "로고.xlsx", data)
    assert "| [그림 A1] SAMSUNG CONFIDENTIAL " in result["markdown"], result["markdown"]
    assert [spot["kind"] for spot in report["spots"]] == ["image_unread"], report["spots"]
    assert any("셀 위 그림 1개는 그림이 놓인 칸" in w for w in result["warnings"])

    from tests.fake_ocr import FakeOcr
    fake = FakeOcr(lambda prompt, png: "SAMSUNG | BIOLOGICS")
    fake.env(monkeypatch)
    try:
        result, _, report = _parse(client, "로고 OCR.xlsx", data)
    finally:
        fake.close()
    assert "| [그림 OCR] SAMSUNG \\| BIOLOGICS SAMSUNG CONFIDENTIAL " in result["markdown"], result["markdown"]
    assert "보충 추출" not in result["markdown"]  # 끝에 따로 떼지 않고 그림이 놓인 칸에
    assert [spot["kind"] for spot in report["spots"]] == ["image_ocr"], report["spots"]


def test_in_cell_checkbox_values_become_marks(client):
    pytest.importorskip("docling.document_converter")
    data = files.xlsx({"A1": "항목", "B1": "확인", "A2": "로그 보관", "A3": "외부 반출"}, sheet="점검")
    styles = ('<?xml version="1.0" encoding="UTF-8"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts><fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
              '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
              '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"><extLst><ext uri="{C7286773-470A-42A8-94C5-96B5CB345126}">'
              '<xfpb:xfComplement xmlns:xfpb="http://schemas.microsoft.com/office/spreadsheetml/2022/featurepropertybag" i="0"/></ext></extLst></xf>'
              '</cellXfs></styleSheet>')
    bag = ('<?xml version="1.0" encoding="UTF-8"?><xfpb:FeaturePropertyBags xmlns:xfpb="http://schemas.microsoft.com/office/spreadsheetml/2022/featurepropertybag">'
           '<xfpb:bag type="Checkbox"/></xfpb:FeaturePropertyBags>')
    data = _patch(data, {"xl/styles.xml": styles, "xl/featurePropertyBag/featurePropertyBag.xml": bag,
                         "xl/worksheets/sheet1.xml": ('<c r="A2" t="s"><v>2</v></c>', '<c r="A2" t="s"><v>2</v></c><c r="B2" s="1" t="b"><v>1</v></c>')})
    data = _patch(data, {"xl/worksheets/sheet1.xml": ('<c r="A3" t="s"><v>3</v></c>', '<c r="A3" t="s"><v>3</v></c><c r="B3" s="1" t="b"><v>0</v></c>')})
    result, _, report = _parse(client, "확인란.xlsx", data)
    lines = [" ".join(line.split()) for line in result["markdown"].split("\n")]
    assert any(line.startswith("| 로그 보관 | ☑") for line in lines) and any(line.startswith("| 외부 반출 | ☐") for line in lines), lines
    assert report["spots_total"] == 0, report["spots"]


def _cell_picture_book(function: bool = False, stored: bool = True) -> bytes:
    """Analytical!C19는 칸 안 그림, C20은 그림이 아닌 서식 있는 값. 둘 다 칸 값은 #VALUE!로 저장된다."""
    import openpyxl
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Analytical"
    for row in (["Test", "Method", "Picture", "Spec"], ["Purity", "SEC-HPLC", "자리", "≥ 95%"], ["Identity", "Peptide map", "자리", "Conforms"]):
        sheet.append(row)
    sheet.move_range("A1:D3", rows=17)
    data = io.BytesIO()
    book.save(data)
    return files.with_cell_pictures(data.getvalue(), [("xl/worksheets/sheet1.xml", "C19", "image"), ("xl/worksheets/sheet1.xml", "C20", "entity")],
                                    function, stored)


def test_a_picture_placed_in_a_cell_is_a_picture_not_its_stored_error_value(tmp_path):
    from app.source_preview import CELL_PICTURE, worksheet_preview
    from app.source_text import read_source
    path = tmp_path / "칸 그림.xlsx"
    path.write_bytes(_cell_picture_book())
    assert read_layouts(path)["Analytical"].pictures == {(19, 3): "xl/media/cell1.png"}
    rows = {line.row: {cell["cell"]: cell["value"] for cell in line.cells} for line in read_source(path, "XLSX", None).units[0].lines}
    assert rows[19] == {"A19": "Purity", "B19": "SEC-HPLC", "D19": "≥ 95%"}  # 그림 칸의 #VALUE!는 화면 글자가 아니다
    assert rows[20]["C20"] == "#VALUE!"  # 그림이 아닌 서식 있는 값은 그대로 둔다
    preview = worksheet_preview(path, "Analytical", "C19")
    assert preview["first_row"] == 1 and preview["rows"][18][2] == CELL_PICTURE and preview["rows"][19][2] == "#VALUE!"
    assert preview["pictures"] == [[18, 2, "xl/media/cell1.png", True]]  # 원본 보기는 그 칸에 그림을 그린다


def test_a_picture_in_a_cell_is_counted_as_a_picture_and_not_reported_as_a_changed_value(client):
    pytest.importorskip("docling.document_converter")
    result, _, report = _parse(client, "칸 그림.xlsx", _cell_picture_book())
    row = next(line for line in result["markdown"].split("\n") if line.startswith("| Purity"))
    assert "[그림 C19]" in row and "<!-- image -->" not in result["markdown"]
    assert [spot["kind"] for spot in report["spots"]] == ["image_unread"], report["spots"]
    assert any("래스터 그림 1개" in warning for warning in result["warnings"]), result["warnings"]
    assert any("Analytical!C19" in warning and "#UNKNOWN!" in warning for warning in result["warnings"]), result["warnings"]


@pytest.mark.parametrize("function", [False, True])
def test_ocr_text_of_a_picture_in_a_cell_goes_into_that_cell(client, monkeypatch, function):
    """'셀에 배치'한 그림과 IMAGE 함수 그림: 읽은 글이 문서 끝이 아니라 그림이 든 칸에 남는다."""
    pytest.importorskip("docling.document_converter")
    from tests.fake_ocr import FakeOcr
    fake = FakeOcr(lambda prompt, png: "Main peak 98.1%")
    fake.env(monkeypatch)
    try:
        result, _, report = _parse(client, "칸 그림 OCR.xlsx", _cell_picture_book(function))
    finally:
        fake.close()
    row = next(line for line in result["markdown"].split("\n") if line.startswith("| Purity"))
    assert [cell.strip() for cell in row.strip("|").split("|")] == ["Purity", "SEC-HPLC", "[그림 OCR] Main peak 98.1%", "≥ 95%"]
    assert "보충 추출" not in result["markdown"] and "<!-- image -->" not in result["markdown"]
    assert [spot["kind"] for spot in report["spots"]] == ["image_ocr"], report["spots"]


def test_an_image_function_without_a_stored_picture_is_announced(client):
    pytest.importorskip("docling.document_converter")
    result, _, report = _parse(client, "주소만.xlsx", _cell_picture_book(True, stored=False))
    row = next(line for line in result["markdown"].split("\n") if line.startswith("| Purity"))
    assert "[그림 C19]" in row and "#VALUE!" not in row
    assert any("Analytical!C19" in warning and "저장되지 않아" in warning for warning in result["warnings"]), result["warnings"]
    assert [spot["kind"] for spot in report["spots"]] == ["image_unread"], report["spots"]


def test_error_text_in_a_cell_is_not_sent_to_the_ocr_model(client, monkeypatch):
    """그림 없이 오류 글자만 있는 통합문서는 OCR 모델을 부르지 않는다."""
    pytest.importorskip("docling.document_converter")
    from tests.fake_ocr import FakeOcr
    calls = []
    fake = FakeOcr(lambda prompt, png: calls.append(1) or "x")
    fake.env(monkeypatch)
    try:
        result, _, report = _parse(client, "오류 글자.xlsx", files.xlsx({"A1": "항목", "B1": "값", "A2": "Purity", "B2": "#UNKNOWN!"}, sheet="Data"))
    finally:
        fake.close()
    assert "#UNKNOWN!" in result["markdown"] and not calls and report["spots_total"] == 0


def test_options_are_checked_against_the_format(client):
    doc = client.post("/api/live/documents", **raw("a.csv", b"a,b\n1,2\n")).json()
    for options, message in (({"xlsx_hidden": "include"}, "통합문서"), ({"image_description": "on"}, "그림을 읽는 형식")):
        response = client.post(f"/api/live/documents/{doc['id']}/process", json=options)
        assert response.status_code == 409 and message in response.json()["detail"]
    assert client.post(f"/api/live/documents/{doc['id']}/process", json={"xlsx_hidden": "maybe"}).status_code == 422


# ---------------------------------------------------------------- PDF

def _pdf(objects: list[bytes]) -> bytes:
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _stream(content: str) -> bytes:
    return f"<< /Length {len(content.encode())} >>\nstream\n{content}endstream".encode()


def test_pdf_reads_form_values_and_drops_covered_and_cropped_text(client):
    content = ("BT /F1 12 Tf 40 760 Td (Equipment serial) Tj ET\n"
               "BT /F1 12 Tf 330 712 Td (Approved) Tj ET BT /F1 12 Tf 420 712 Td (Hold) Tj ET\n"
               "BT /F1 12 Tf 40 640 Td (Approved limit: 30.0 C) Tj ET\n"
               "BT /F1 12 Tf 40 600 Td (Draft limit: 36.0 C) Tj ET\n"
               "0 0 0 rg 35 595 200 20 re f\n"                      # 글자 뒤에 그린 검은 상자(가림)
               "BT /F1 12 Tf 560 400 Td (GUTTER-9987) Tj ET\n")    # CropBox 밖
    on, off = _stream("0 0 1 rg 0 0 13 13 re f"), _stream("")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [5 0 R 6 0 R 7 0 R] /NeedAppearances false >> >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /CropBox [0 0 541 842] /Resources << /Font << /F1 4 0 R >> >> "
        b"/Contents 8 0 R /Annots [5 0 R 6 0 R 7 0 R] >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (serial) /V (000-8Q17) /Rect [160 755 300 777] /P 3 0 R /F 4 >>",
        b"<< /Type /Annot /Subtype /Widget /FT /Btn /T (approved) /V /Off /AS /Off /Rect [315 708 328 721] /P 3 0 R /F 4 "
        b"/AP << /N << /Yes 9 0 R /Off 10 0 R >> >> >>",
        b"<< /Type /Annot /Subtype /Widget /FT /Btn /T (hold) /V /Yes /AS /Yes /Rect [405 708 418 721] /P 3 0 R /F 4 "
        b"/AP << /N << /Yes 9 0 R /Off 10 0 R >> >> >>",
        _stream(content),
        on.replace(b"<< /Length", b"<< /Type /XObject /Subtype /Form /BBox [0 0 13 13] /Length"),
        off.replace(b"<< /Length", b"<< /Type /XObject /Subtype /Form /BBox [0 0 13 13] /Length"),
    ]
    result, stored, report = _parse(client, "인수 양식.pdf", _pdf(objects))
    text = result["markdown"]
    assert "[양식 입력값]" in text and "Equipment serial: 000-8Q17" in text and "☐ Approved · ☑ Hold" in text, text
    assert "Approved limit: 30.0 C" in text and "36.0" not in text and "GUTTER-9987" not in text
    assert stored["evidence"]["removed"]["1"] == {"outside": "GUTTER-9987", "covered": "Draft limit: 36.0 C"}
    assert any("가린 글자 'Draft limit: 36.0 C'" in w and "CropBox" in w for w in result["warnings"]), result["warnings"]
    assert report["spots_total"] == 0, report["spots"]


def _one_page(content: str) -> bytes:
    return _pdf([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                 b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
                 b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", _stream(content)])


def test_pdf_keeps_text_written_over_a_cover_and_drops_only_what_it_hides(client, tmp_path):
    """흰 상자로 'OLD: 71'을 덮고 같은 자리에 'NEW: 17'을 쓴 쪽은 처음부터 'NEW: 17'만 쓴 쪽과 화면이 같다.
    결과·원본 글자·원본 찾기 모두 'NEW: 17' 하나여야 한다: 덮개보다 나중에 그린 글자는 가려지지 않았다."""
    from app.source_find import search
    from app.source_text import read_source
    edited = _one_page("BT /F1 12 Tf 40 600 Td (OLD: 71) Tj ET\n1 1 1 rg 35 595 80 20 re f\n0 0 0 rg\n"
                       "BT /F1 12 Tf 40 600 Td (NEW: 17) Tj ET\nBT /F1 12 Tf 40 560 Td (Result: PASS) Tj ET\n")
    plain = _one_page("BT /F1 12 Tf 40 600 Td (NEW: 17) Tj ET\nBT /F1 12 Tf 40 560 Td (Result: PASS) Tj ET\n")
    texts = []
    for name, data in (("수정본.pdf", edited), ("대조군.pdf", plain)):
        result, stored, report = _parse(client, name, data)
        text = result["markdown"]
        assert "NEW: 17" in text and "Result: PASS" in text and "OLD" not in text and "71" not in text, text
        assert report["spots_total"] == 0, report["spots"]
        assert (stored["evidence"].get("removed") or {}).get("1") == ({"covered": "OLD: 71"} if name == "수정본.pdf" else None)
        path = tmp_path / name
        path.write_bytes(data)
        source = read_source(path, "PDF", Settings(runtime_dir=tmp_path / "rt"))
        texts.append(" ".join(line.text for unit in source.units for line in unit.lines))
        assert search(source, "NEW: 17")["total"] == 1
    assert texts[0] == texts[1]


@pytest.mark.parametrize("pieces", [["OLD: 71", "NEW: 17"], ["OLD: 71 NEW: 17"]])
def test_docling_pdf_result_drops_only_the_covered_object(tmp_path, pieces):
    """PDF 모델 경로(Docling)도 같은 기준: 가린 글자 객체의 글만 겹치는 항목에서 한 번 빼고, 덮개 뒤에 쓴 새 값과 다른 글은 남긴다."""
    pytest.importorskip("docling_core")
    from docling_core.types.doc import BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, ProvenanceItem, Size
    from app.adapters.docling import _drop_pdf_covered
    from app.pdf_layers import covered_runs
    path = tmp_path / "수정본.pdf"
    path.write_bytes(_one_page("BT /F1 12 Tf 40 600 Td (OLD: 71) Tj ET\n1 1 1 rg 35 595 80 20 re f\n"
                               "BT /F1 12 Tf 40 600 Td (NEW: 17) Tj ET\nBT /F1 12 Tf 40 560 Td (Result: PASS OLD: 71) Tj ET\n"))
    runs = covered_runs(path)
    assert [text for _, text in runs[1]] == ["OLD: 71"]
    document = DoclingDocument(name="수정본")
    document.add_page(page_no=1, size=Size(width=595, height=842))
    for text, bottom in [*((piece, 598) for piece in pieces), ("Result: PASS OLD: 71", 558)]:
        place = BoundingBox(l=40, t=bottom + 14, r=120, b=bottom, coord_origin=CoordOrigin.BOTTOMLEFT)
        document.add_text(label=DocItemLabel.TEXT, text=text, prov=ProvenanceItem(page_no=1, bbox=place, charspan=(0, len(text))))
    assert _drop_pdf_covered(document, runs) == {1: ["OLD: 71"]}
    assert [item.text for item in document.texts] == ["NEW: 17", "Result: PASS OLD: 71"]  # 다른 자리의 같은 글은 보이는 글이다


# ---------------------------------------------------------------- Word 변경 추적

MOVE = 'w:author="QA" w:date="2026-12-01T09:00:00Z"'


def moved_docx() -> bytes:
    """'HOLD LOT 12'를 변경 추적 '이동'으로 '초안 메모' 문단에서 '최종 판정' 문단으로 옮긴 문서. 일반 삽입도 하나 둔다."""
    return files.docx(
        files.para(files.run("Final decision. "), '<w:moveToRangeStart w:id="11" w:name="move1" ' + MOVE + '/>',
                   f'<w:moveTo w:id="12" {MOVE}><w:r><w:t>HOLD LOT 12</w:t></w:r></w:moveTo>', '<w:moveToRangeEnd w:id="11"/>')
        + files.para(files.run("Draft note: "), '<w:moveFromRangeStart w:id="13" w:name="move1" ' + MOVE + '/>',
                     f'<w:moveFrom w:id="14" {MOVE}><w:r><w:t>HOLD LOT 12</w:t></w:r></w:moveFrom>', '<w:moveFromRangeEnd w:id="13"/>')
        + files.para(files.run("Reviewer: "), f'<w:ins w:id="15" {MOVE}><w:r><w:t>J. Kim</w:t></w:r></w:ins>'))


def test_word_tracked_move_keeps_the_moved_text_at_its_new_place(client, tmp_path):
    """변경 추적 '이동'은 Word 화면(최종본)처럼 새 자리에만 보인다. 파서가 이동해 온 글을 빠뜨리면 최종 판정 문구가 사라진다."""
    pytest.importorskip("docling.document_converter")
    from app.source_text import read_source
    result, _, report = _parse(client, "판정.docx", moved_docx())
    text = result["markdown"]
    assert "Final decision. HOLD LOT 12" in text and text.count("HOLD LOT 12") == 1 and "Reviewer: J. Kim" in text, text
    assert report["spots_total"] == 0, report["spots"]
    path = tmp_path / "판정.docx"
    path.write_bytes(moved_docx())
    lines = [line.text.strip() for line in read_source(path, "DOCX", Settings(runtime_dir=tmp_path / "rt")).units[0].lines]
    assert lines == ["Final decision. HOLD LOT 12", "Draft note:", "Reviewer: J. Kim"]


# ---------------------------------------------------------------- 메일

def _mail(subject: str) -> EmailMessage:
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, "field@factory.example", "records@factory.example"
    message["Date"] = "Thu, 03 Dec 2026 10:15:00 +0900"
    return message


def test_mail_cid_pictures_attached_mail_and_depth_limit(client):
    message = _mail("입고 메일")
    message.set_content("입고 기록 IMG-MAIL-035")
    message.add_alternative('<p>입고 기록 IMG-MAIL-035</p><img src="cid:asset-035@factory.example">', subtype="html")
    html = message.get_payload()[1]
    html.add_related(files.png(), "image", "png", cid="<asset-035@factory.example>", filename="본문설비명판.png")
    html.add_related(files.png(rgb=(1, 2, 3)), "image", "png", cid="<unused-035@factory.example>")
    inner = _mail("받은편지 원본")
    inner.set_content("전달 구분 MIME-827-B")
    message.add_attachment(bytes(inner), maintype="application", subtype="octet-stream", filename="받은편지 원본.eml")
    deep = _mail("안쪽 3단")
    deep.set_content("CHAIN-284")
    for level in (2, 1):
        outer = _mail(f"안쪽 {level}단")
        outer.set_content(f"{level}단 전달")
        outer.add_attachment(deep)
        deep = outer
    message.add_attachment(deep)

    result, _, report = _parse(client, "입고 메일.eml", bytes(message))
    text = result["markdown"]
    picture_rows = [line for line in text.split("\n") if "cid:" in line]
    assert any("cid:asset-035@factory.example · 이름 본문설비명판.png" in line for line in picture_rows), text
    assert any("cid:unused-035@factory.example · 본문에서 참조 안 함" in line for line in picture_rows)
    assert "| 본문설비명판.png |" not in text  # 본문이 참조한 그림은 첨부가 아니다
    assert "첨부 메일 (위치 1.2): 받은편지 원본" in text and "MIME-827-B" in text
    assert "application/octet-stream 형식으로 붙었지만 메일이라 펼쳤습니다" in text
    assert "깊이 한도 3단계: 이 메일의 본문·첨부는 펼치지 않음" in text and "CHAIN-284" not in text


# ---------------------------------------------------------------- 그림 설명(모델 생성)

def test_picture_description_is_opt_in_and_labelled(client, monkeypatch):
    pytest.importorskip("docling.document_converter")
    from app.adapters.ocr import DESCRIBE_PROMPT
    from tests.fake_ocr import FakeOcr
    fake = FakeOcr(lambda prompt, png: "냉장고 내부 사진. 선반 3단\n- 시료 상자 2개" if prompt == DESCRIBE_PROMPT else "")
    fake.env(monkeypatch)
    try:
        doc = client.post("/api/live/documents", **raw("냉장고.png", files.png(40, 30))).json()
        client.post(f"/api/live/documents/{doc['id']}/process")
        for _ in range(100):
            state = client.get(f"/api/live/documents/{doc['id']}").json()
            if state["status"] != "processing":
                break
            time.sleep(0.1)
        assert state["status"] == "failed" and state["error_code"] == "no_text"  # 기본값: 설명을 만들지 않는다
        assert not any(request["prompt"] == DESCRIBE_PROMPT for request in fake.requests)

        result, stored, _ = _parse(client, "냉장고 설명.png", files.png(40, 30), {"image_description": "on"})
        assert result["markdown"] == "_(그림 속 글자 없음)_\n\n> [그림 설명 · 모델 생성] 냉장고 내부 사진. 선반 3단 / 시료 상자 2개"
        assert stored["evidence"]["image_description"] == "on"
        assert any("모델이 만든 글입니다(원본 글자가 아님)" in w for w in result["warnings"])

        workbook = files.xlsx({"A1": "항목", "A2": "사진"}, sheet="점검", picture_at=(1, 1))
        result, _, report = _parse(client, "사진 붙은 점검.xlsx", workbook, {"image_description": "on"})
        assert "[그림 설명 · 모델 생성 · " in result["markdown"] and "냉장고 내부 사진" in result["markdown"]
        assert not [spot for spot in report["spots"] if spot["kind"] == "extra_number"]  # 설명 속 숫자는 원본 글자가 아니다
    finally:
        fake.close()


# ---------------------------------------------------------------- PPTX(합성 검수 표본 samples/pptx-review)

from pathlib import Path
from tests.raw_upload import raw

PPTX_SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "pptx-review"


def _sample(name: str) -> bytes:
    path = PPTX_SAMPLES / name
    if not path.is_file():
        pytest.skip("합성 PPTX 표본이 없습니다")
    return path.read_bytes()


def test_pptx_slide_order_chart_cache_covered_shapes_and_hidden_notes(client, tmp_path):
    pytest.importorskip("docling.document_converter")
    data = _sample("audit-ppt-layout.pptx")
    result, stored, report = _parse(client, "발표 검수.pptx", data)
    text = result["markdown"]
    assert "CURRENT 42.5 bar" in text and "OBSOLETE 84.2 bar" not in text  # 뒤에 그린 불투명 도형에 가린 글자
    assert stored["evidence"]["covered"] == [{"slide": 2, "text": "OBSOLETE 84.2 bar"}]
    assert "61.25" in text and "83.75" in text and "HIDDEN-NOTE" not in text and "98.75" not in text
    assert any("숨긴 슬라이드 4의 본문과 발표자 메모" in w for w in result["warnings"]), result["warnings"]
    assert report["spots_total"] == 0, report["spots"]  # 차트 숫자는 원본 차트 캐시에 있다
    from app.structure import inspect_file
    path = tmp_path / "발표 검수.pptx"
    path.write_bytes(data)
    links = inspect_file(path, path.name)["root"]["links"]
    assert [link["location"] for link in links if link["kind"] == "hyperlink"] == ["슬라이드 3"]  # 파일 번호(slide1.xml)가 아니라 발표 순서


def _two_pass_deck(cover: str) -> bytes:
    """같은 'PASS' 글상자 두 개(위·아래). cover: rect(위쪽만 흰 사각형) · clear(완전 투명 PNG를 쪽 전체에) · top(위 절반만 불투명한 PNG)."""
    pptx = pytest.importorskip("pptx")
    from PIL import Image
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Pt
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    for top in (Pt(100), Pt(400)):
        slide.shapes.add_textbox(Pt(100), top, Pt(200), Pt(40)).text_frame.text = "PASS"
    if cover == "rect":
        shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Pt(90), Pt(90), Pt(220), Pt(60))
        shape.fill.solid()
        shape.fill.fore_color.rgb = RGBColor(255, 255, 255)
    else:
        image = Image.new("RGBA", (40, 40), (255, 255, 255, 0))
        if cover == "top":
            image.paste((255, 255, 255, 255), (0, 0, 40, 20))
        data = io.BytesIO()
        image.save(data, format="PNG")
        data.seek(0)
        slide.shapes.add_picture(data, 0, 0, deck.slide_width, deck.slide_height)
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


@pytest.mark.parametrize("cover, shown", [("rect", 1), ("clear", 2), ("top", 1)])
def test_pptx_covered_text_is_removed_by_shape_not_by_matching_text(client, tmp_path, cover, shown):
    """가린 도형만 뺀다: 같은 글('PASS')의 보이는 도형은 남고, 투명한 그림은 덮개가 아니다(불투명한 부분만 가린다)."""
    pytest.importorskip("docling.document_converter")
    from app.source_text import read_source
    data = _two_pass_deck(cover)
    result, stored, report = _parse(client, f"{cover}.pptx", data)
    assert result["markdown"].count("PASS") == shown, result["markdown"]
    assert ((stored["evidence"] or {}).get("covered") or []) == ([{"slide": 1, "text": "PASS"}] if shown == 1 else [])
    # 덮개 그림 자체는 OCR을 붙이지 않아 '읽지 않은 그림'으로 사람에게 간다. 가린 글은 의심점이 아니다.
    assert {spot["kind"] for spot in report["spots"]} <= {"image_unread"}, report["spots"]
    path = tmp_path / f"{cover}.pptx"
    path.write_bytes(data)
    assert sum(line.text.count("PASS") for line in read_source(path, "PPTX", Settings(runtime_dir=tmp_path / "rt")).units[0].lines) == shown


def test_pptx_cropped_pictures_reach_ocr_as_shown(tmp_path):
    from io import BytesIO
    from PIL import Image
    from app.fidelity.probe import probe
    path = tmp_path / "잘린 그림.pptx"
    path.write_bytes(_sample("audit-ppt-image-crop.pptx"))

    class Recorder:
        stats, applied, errors = {}, True, []

        def __init__(self):
            self.seen = []

        def start(self, data):
            self.seen.append(Image.open(BytesIO(data)).convert("L").tobytes())
            return data

        def finish(self, key, location):
            return ""

        def description(self, key):
            return ""

        def close(self):
            pass
    recorder = Recorder()
    probe(path, "PPTX", recorder)
    assert len(recorder.seen) == 2 and recorder.seen[0] != recorder.seen[1]  # 왼쪽·오른쪽을 따로(원본 전체가 아니라)


def test_pptx_over_500_slides_is_parsed(client):
    pytest.importorskip("docling.document_converter")
    result, _, _ = _parse(client, "501장.pptx", _sample("audit-ppt-501.pptx"))
    assert "SLIDE-BOUNDARY-501" in result["markdown"]


# ---------------------------------------------------------------- 원문 보기

def test_source_image_frames_for_formats_the_browser_cannot_draw(client):
    from PIL import Image
    frames = [Image.new("RGB", (40, 20), color) for color in ("white", "black", "red")]
    data = io.BytesIO()
    frames[0].save(data, format="TIFF", save_all=True, append_images=frames[1:])
    doc = client.post("/api/live/documents", **raw("운송기록.tiff", data.getvalue())).json()
    response = client.get(f"/api/live/documents/{doc['id']}/source-image", params={"frame": 2})
    assert response.status_code == 200 and response.headers["content-type"] == "image/png" and response.headers["x-frame-count"] == "3"
    assert Image.open(io.BytesIO(response.content)).convert("L").getpixel((5, 5)) == 0  # 둘째 프레임(검정)
    assert client.get(f"/api/live/documents/{doc['id']}/source-image", params={"frame": 4}).status_code == 409
    other = client.post("/api/live/documents", **raw("a.txt", b"x")).json()
    assert client.get(f"/api/live/documents/{other['id']}/source-image").status_code == 409


def test_source_image_opens_every_frame_of_a_long_tiff(client):
    """129장 TIFF(각 12×12): 화면 보기는 마지막 장까지 연다."""
    from PIL import Image
    count = 129
    frames = [Image.new("L", (12, 12), 255 if index % 2 else 0) for index in range(count)]
    data = io.BytesIO()
    frames[0].save(data, format="TIFF", save_all=True, append_images=frames[1:])
    doc = client.post("/api/live/documents", **raw("묶음.tiff", data.getvalue())).json()
    response = client.get(f"/api/live/documents/{doc['id']}/source-image", params={"frame": count})
    assert response.status_code == 200, response.text
    assert response.headers["x-frame-count"] == str(count)
    assert Image.open(io.BytesIO(response.content)).convert("L").getpixel((5, 5)) == 0  # 129번째(홀수 번째) 장은 검정


def test_sheet_preview_keeps_cell_alignment_like_excel(tmp_path):
    """원본 보기의 칸 맞춤: 정한 맞춤은 그대로(선택 영역의 가운데는 화면이 이웃 빈 칸까지 펴서 그린다),
    '일반'은 Excel처럼 숫자·날짜 오른쪽, 참·거짓 가운데. 병합 칸 세로 기본값은 아래."""
    import datetime
    import openpyxl
    from openpyxl.styles import Alignment
    from app.source_preview import worksheet_preview
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "양식"
    sheet["A1"], sheet["B1"], sheet["C1"], sheet["D1"], sheet["E1"] = "제목", 12.5, True, "비고", datetime.date(2026, 1, 2)
    sheet["A1"].alignment = Alignment(horizontal="center", vertical="center")
    sheet["D1"].alignment = Alignment(horizontal="centerContinuous")
    sheet.merge_cells("A3:C4")
    sheet["A3"] = "병합"
    sheet["A5"] = "위"
    sheet["A5"].alignment = Alignment(horizontal="left", vertical="top")
    path = tmp_path / "맞춤.xlsx"
    book.save(path)
    preview = worksheet_preview(path, "양식", "A1")
    assert preview["align"] == [[0, 0, "center", "middle"], [0, 1, "right", None], [0, 2, "center", None], [0, 3, "centerContinuous", None],
                                [0, 4, "right", None], [2, 0, None, "bottom"], [4, 0, None, "top"]]


def test_sheet_preview_shows_cached_values_formulas_and_hidden_sheets(tmp_path):
    import openpyxl
    from app.source_preview import worksheet_preview
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "대장"
    sheet["A1"], sheet["B1"] = 2, "=A1*3"
    book.create_sheet("보관").sheet_state = "hidden"
    path = tmp_path / "수식.xlsx"
    book.save(path)
    preview = worksheet_preview(path, "대장", "A1")
    assert preview["rows"][0][1] == "" and preview["formulas"] == [[0, 1, "=A1*3", True]]  # openpyxl은 계산값을 저장하지 않는다
    assert preview["hidden_sheets"] == {"보관": "hidden"}


def _blank_result_formula() -> bytes:
    """B1은 Excel이 계산해 빈 글을 저장한 수식(t="str", 빈 <v>), C1은 계산값 없이 만든 수식."""
    import openpyxl
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "3. DP"
    sheet["A1"], sheet["B1"], sheet["C1"] = "Yield", '=IFERROR(#REF!*1000000/#REF!/$E44/$F44, "")', "=SUM(10,32)"
    data = io.BytesIO()
    book.save(data)
    return _patch(data.getvalue(), {"xl/worksheets/sheet1.xml": ('<c r="B1">', '<c r="B1" t="str">')})


def test_a_formula_saved_with_an_empty_text_result_has_a_result(tmp_path):
    from app.source_preview import worksheet_preview
    path = tmp_path / "빈 결과.xlsx"
    path.write_bytes(_blank_result_formula())
    preview = worksheet_preview(path, "3. DP", "A1")
    assert preview["rows"][0][1:3] == ["", ""]
    assert preview["formulas"] == [[0, 1, '=IFERROR(#REF!*1000000/#REF!/$E44/$F44, "")', False], [0, 2, "=SUM(10,32)", True]]


def test_only_formulas_without_a_saved_result_are_supplemented(client):
    pytest.importorskip("docling.document_converter")
    result, _, _ = _parse(client, "빈 결과.xlsx", _blank_result_formula())
    assert "IFERROR" not in result["markdown"] and "=SUM(10,32)" in result["markdown"]
    assert any("수식 셀 1개" in warning for warning in result["warnings"]), result["warnings"]


def test_sheet_preview_inside_a_wide_merge_keeps_its_value_and_range(tmp_path, monkeypatch):
    """시트는 통째로 보인다(내용이 끝난 곳 조금 뒤까지). 열이 아주 많은 시트만 고른 칸 둘레 열을 그리는데,
    A1:Z1 병합 안의 W1로 옮기면 창이 S열부터다: 창 밖 첫 칸(A1)의 값을 창 안 병합 부분에 두고 원래 범위를 알린다."""
    import openpyxl
    from app import source_preview
    from app.source_preview import worksheet_preview
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "출하"
    sheet["A1"], sheet["A2"], sheet["W2"] = "RELEASE LIMIT 17", "항목", "기준"
    sheet.merge_cells("A1:Z1")
    path = tmp_path / "병합.xlsx"
    book.save(path)
    near = worksheet_preview(path, "출하", "H1")
    assert near["columns"][0] == "A" and near["columns"][-1] == "AA" and near["first_row"] == 1 and len(near["rows"]) == 12
    assert near["rows"][0][0] == "RELEASE LIMIT 17" and near["merges"] == [[0, 0, 1, 26, "A1:Z1"]]
    monkeypatch.setattr(source_preview, "WIDE_COLS", 8)
    inside = worksheet_preview(path, "출하", "W1")
    assert inside["columns"][0] == "S" and inside["rows"][0][0] == "RELEASE LIMIT 17" and inside["rows"][1][4] == "기준"
    assert inside["merges"] == [[0, 0, 1, 8, "A1:Z1"]]


def test_sheet_preview_and_source_text_show_rich_text_scripts_like_the_parser_copy(tmp_path):
    """openpyxl은 서식 조각을 이어 붙여 10⁶을 '106'으로 준다. 원문 보기·원본 글자는 사본 보정이 바꾼 칸만 바꿔 보인다:
    같은 글자의 평문 칸('106')은 그대로, 다 바꿀 수 없는 첨자('주1')는 사본 보정처럼 두고, 인라인 문자열·글자 단위 기호 글꼴도 같다."""
    from app.source_preview import worksheet_preview
    from app.source_text import read_source
    data = files.xlsx({"A1": [("10", None), ("6", "sup")], "B1": "106", "C1": [("CO", None), ("2", "sub")],
                       "D1": [("Assay", None), ("주1", "sup")], "A2": "평문", "B2": "기호"}, sheet="배양")
    data = _patch(data, {
        "xl/worksheets/sheet1.xml": (
            '<c r="A2" t="s"><v>4</v></c>',
            '<c r="A2" t="inlineStr"><is><r><t>m</t></r><r><rPr><vertAlign val="superscript"/></rPr><t>3</t></r></is></c>'),
        "xl/sharedStrings.xml": (
            '<si><t xml:space="preserve">기호</t></si>',
            '<si><r><t>압력 </t></r><r><rPr><rFont val="Symbol"/></rPr><t>³</t></r><r><t> 10</t></r></si>')})
    path = tmp_path / "배양.xlsx"
    path.write_bytes(data)
    preview = worksheet_preview(path, "배양", "A1")
    assert preview["rows"][0][:4] == ["10⁶", "106", "CO₂", "Assay주1"]
    assert preview["rows"][1][:2] == ["m³", "압력 ≥ 10"]
    source = read_source(path, "XLSX", Settings(runtime_dir=tmp_path / "rt"))
    first, second = source.units[0].lines[:2]
    assert [cell["value"] for cell in first.cells] == ["10⁶", "106", "CO₂", "Assay주1"]
    assert [cell["value"] for cell in second.cells] == ["m³", "압력 ≥ 10"]
    assert "106" in first.cells[0]["alts"]  # 저장된 글자는 대조 후보로 남는다


def test_pdf_falls_back_to_the_text_layer_when_docling_finds_no_text(tmp_path, monkeypatch):
    from app.adapters.base import ParserError
    from app.adapters.registry import ParserRegistry
    registry = ParserRegistry(Settings(runtime_dir=tmp_path / "rt"))
    monkeypatch.setattr(registry, "pdf_models_ready", lambda: True)

    def no_text(*args, **kwargs):
        raise ParserError("PDF 텍스트 층에서 글자를 찾지 못했습니다.", code="no_text")
    monkeypatch.setattr(registry.docling, "parse", no_text)
    path = tmp_path / "상장.pdf"
    path.write_bytes(_pdf([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                           b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
                           b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", _stream("BT /F1 10 Tf 20 20 Td (AW-26-00017) Tj ET\n")]))
    parsed = registry.parse(path, "PDF")
    assert "AW-26-00017" in parsed.markdown and parsed.warnings[0].startswith("Docling PDF 경로가 글자를 찾지 못해")


def test_merged_note_beside_a_table_on_the_same_row_is_not_reported_missing(client):
    """표 머리글과 같은 시트 행에 떨어진 병합 칸 글이 있으면 결과가 두 줄로 나뉜다. 대조는 그 행의 다른 줄도 본다."""
    pytest.importorskip("docling.document_converter")
    import openpyxl
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "값 '특수'#시트"
    for row in (("월", "값"), ("7월", 61.25), ("8월", 83.75)):
        sheet.append(row)
    sheet.merge_cells("D1:H1")
    sheet["D1"] = "창 경계를 넘는 병합 범위"
    data = io.BytesIO()
    book.save(data)
    result, _, report = _parse(client, "특수시트.xlsx", data.getvalue())
    assert "창 경계를 넘는 병합 범위" in result["markdown"] and report["spots_total"] == 0, report["spots"]
