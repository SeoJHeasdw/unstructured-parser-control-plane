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
    doc = client.post("/api/live/documents", files={"file": (name, data, "application/octet-stream")}).json()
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


def test_number_formats_show_what_excel_shows():
    assert display(47, "00000") == "00047" and display(0, '0.00" bar"') == "0.00 bar"
    assert display(10203.45, '#,##0.00" ppm"') == "10,203.45 ppm" and display(0.00037, "0.00%") == "0.04%"
    assert display(-5, "#,##0;(#,##0)") == "(5)" and display(7, "000-00") == "000-07" and display(1234567, '#,##0,"천"') == "1,235천"
    assert display(0.30000000000000004, "General") == "0.3" and display(47.0, "General") == "47"
    for unsupported in ("# ?/?", "0.00E+00", "yyyy-mm-dd", "[>100]0;0"):
        assert display(12, unsupported) is None  # 해석하지 못한 서식은 원래 처리에 맡긴다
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
    assert preview["cell"] == "A3" and preview["rows"][1][1] == "별도 승인번호 EX-26-014"  # 요청한 칸 주소를 그대로 돌려준다
    if pytest.importorskip("docling.document_converter"):
        result, _, report = _parse(client, "글상자.xlsx", data)
        line = next(line for line in result["markdown"].split("\n") if "예외 승인 증빙" in line)
        assert "별도 승인번호 EX-26-014" in line and "보충 추출" not in result["markdown"]
        assert report["spots_total"] == 0, report["spots"]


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
                         "xl/worksheets/sheet1.xml": ('<row r="2">', '<row r="2"><c r="B2" s="1" t="b"><v>1</v></c>')})
    data = _patch(data, {"xl/worksheets/sheet1.xml": ('<row r="3">', '<row r="3"><c r="B3" s="1" t="b"><v>0</v></c>')})
    result, _, report = _parse(client, "확인란.xlsx", data)
    lines = [" ".join(line.split()) for line in result["markdown"].split("\n")]
    assert any(line.startswith("| 로그 보관 | ☑") for line in lines) and any(line.startswith("| 외부 반출 | ☐") for line in lines), lines
    assert report["spots_total"] == 0, report["spots"]


def test_options_are_checked_against_the_format(client):
    doc = client.post("/api/live/documents", files={"file": ("a.csv", b"a,b\n1,2\n", "text/csv")}).json()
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
    from app.adapters.ocr import DESCRIBE_PROMPT
    from tests.fake_ocr import FakeOcr
    fake = FakeOcr(lambda prompt, png: "냉장고 내부 사진. 선반 3단\n- 시료 상자 2개" if prompt == DESCRIBE_PROMPT else "")
    fake.env(monkeypatch)
    try:
        doc = client.post("/api/live/documents", files={"file": ("냉장고.png", files.png(40, 30), "image/png")}).json()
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


def test_pptx_cropped_pictures_reach_ocr_as_shown(tmp_path):
    from io import BytesIO
    from PIL import Image
    from app.fidelity.probe import probe
    path = tmp_path / "잘린 그림.pptx"
    path.write_bytes(_sample("audit-ppt-image-crop.pptx"))

    class Recorder:
        describing, stats, applied, errors = False, {}, True, []

        def __init__(self):
            self.seen = []

        def read(self, data, location):
            self.seen.append(Image.open(BytesIO(data)).convert("L").tobytes())
            return ""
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
    doc = client.post("/api/live/documents", files={"file": ("운송기록.tiff", data.getvalue(), "image/tiff")}).json()
    response = client.get(f"/api/live/documents/{doc['id']}/source-image", params={"frame": 2})
    assert response.status_code == 200 and response.headers["content-type"] == "image/png" and response.headers["x-frame-count"] == "3"
    assert Image.open(io.BytesIO(response.content)).convert("L").getpixel((5, 5)) == 0  # 둘째 프레임(검정)
    assert client.get(f"/api/live/documents/{doc['id']}/source-image", params={"frame": 4}).status_code == 409
    other = client.post("/api/live/documents", files={"file": ("a.txt", b"x", "text/plain")}).json()
    assert client.get(f"/api/live/documents/{other['id']}/source-image").status_code == 409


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


def test_sheet_preview_and_source_text_show_rich_text_scripts_like_the_parser_copy(tmp_path):
    """openpyxl은 서식 조각을 이어 붙여 10⁶을 '106'으로 준다. 원문 보기·원본 글자는 사본 보정이 바꾼 칸만 바꿔 보인다:
    같은 글자의 평문 칸('106')은 그대로, 다 바꿀 수 없는 첨자('a')는 사본 보정처럼 두고, 인라인 문자열·글자 단위 기호 글꼴도 같다."""
    from app.source_preview import worksheet_preview
    from app.source_text import read_source
    data = files.xlsx({"A1": [("10", None), ("6", "sup")], "B1": "106", "C1": [("CO", None), ("2", "sub")],
                       "D1": [("Assay", None), ("a", "sup")], "A2": "평문", "B2": "기호"}, sheet="배양")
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
    assert preview["rows"][0][:4] == ["10⁶", "106", "CO₂", "Assaya"]
    assert preview["rows"][1][:2] == ["m³", "압력 ≥ 10"]
    source = read_source(path, "XLSX", Settings(runtime_dir=tmp_path / "rt"))
    first, second = source.units[0].lines[:2]
    assert [cell["value"] for cell in first.cells] == ["10⁶", "106", "CO₂", "Assaya"]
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
