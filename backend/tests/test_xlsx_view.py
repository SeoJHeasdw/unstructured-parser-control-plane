"""원본 보기의 Excel 화면 재현: 칸 서식, 서식 조각, 메모, 셀 위 도형·그림·선·차트 자리, 통합문서 안 그림 보내기. 합성 파일만 쓴다."""
import io
import zipfile

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from main import create_app
from tests import edge_case_files as files

openpyxl = pytest.importorskip("openpyxl")
from openpyxl.styles import Alignment, Border, Color, Font, PatternFill, Side  # noqa: E402

XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _marker(tag, col, row, col_off=0, row_off=0):
    return (f"<xdr:{tag}><xdr:col>{col}</xdr:col><xdr:colOff>{col_off}</xdr:colOff><xdr:row>{row}</xdr:row>"
            f"<xdr:rowOff>{row_off}</xdr:rowOff></xdr:{tag}>")


SHAPES = (
    # B12 안 (10px, 4px)부터 D15 왼쪽 위까지: 채우기(테마 색 + 밝기), 점선 테두리, 서식 있는 두 문단
    f'<xdr:twoCellAnchor>{_marker("from", 1, 11, 95250, 38100)}{_marker("to", 3, 14)}'
    '<xdr:sp macro="" textlink=""><xdr:nvSpPr><xdr:cNvPr id="20" name="TextBox 20" descr="검토 메모"/><xdr:cNvSpPr txBox="1"/></xdr:nvSpPr>'
    '<xdr:spPr><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
    '<a:solidFill><a:schemeClr val="accent4"><a:lumMod val="20000"/><a:lumOff val="80000"/></a:schemeClr></a:solidFill>'
    '<a:ln w="19050"><a:solidFill><a:srgbClr val="C00000"/></a:solidFill><a:prstDash val="dash"/></a:ln></xdr:spPr>'
    '<xdr:txBody><a:bodyPr anchor="ctr" wrap="none"/><a:lstStyle/>'
    '<a:p><a:pPr algn="ctr"/><a:r><a:rPr lang="ko-KR" sz="1200" b="1"><a:solidFill><a:srgbClr val="C00000"/></a:solidFill></a:rPr><a:t>주의: 기준 변경</a:t></a:r></a:p>'
    '<a:p><a:r><a:rPr lang="ko-KR" sz="900" u="sng"><a:latin typeface="Wingdings"/></a:rPr><a:t></a:t></a:r></a:p></xdr:txBody></xdr:sp>'
    '<xdr:clientData/></xdr:twoCellAnchor>'
    # 그룹: 안 도형은 그룹 좌표(chOff·chExt)에 대한 비율로. 도형 서식(style)의 채우기·선·글자색
    f'<xdr:twoCellAnchor>{_marker("from", 4, 11)}{_marker("to", 5, 14, 300000)}'
    '<xdr:grpSp><xdr:nvGrpSpPr><xdr:cNvPr id="30" name="Group 30"/><xdr:cNvGrpSpPr/></xdr:nvGrpSpPr>'
    '<xdr:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="1000" cy="1000"/><a:chOff x="0" y="0"/><a:chExt cx="1000" cy="1000"/></a:xfrm></xdr:grpSpPr>'
    '<xdr:sp macro="" textlink=""><xdr:nvSpPr><xdr:cNvPr id="31" name="Oval 31"/><xdr:cNvSpPr/></xdr:nvSpPr>'
    '<xdr:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="500" cy="1000"/></a:xfrm><a:prstGeom prst="ellipse"><a:avLst/></a:prstGeom></xdr:spPr>'
    '<xdr:style><a:lnRef idx="2"><a:schemeClr val="accent1"><a:shade val="50000"/></a:schemeClr></a:lnRef><a:fillRef idx="1"><a:schemeClr val="accent1"/></a:fillRef>'
    '<a:effectRef idx="0"><a:schemeClr val="accent1"/></a:effectRef><a:fontRef idx="minor"><a:schemeClr val="lt1"/></a:fontRef></xdr:style>'
    '<xdr:txBody><a:bodyPr anchor="ctr"/><a:lstStyle/><a:p><a:r><a:rPr lang="ko-KR"/><a:t>OK</a:t></a:r></a:p></xdr:txBody></xdr:sp>'
    '<xdr:sp macro="" textlink=""><xdr:nvSpPr><xdr:cNvPr id="32" name="Arrow 32"/><xdr:cNvSpPr/></xdr:nvSpPr>'
    '<xdr:spPr><a:xfrm rot="5400000" flipH="1"><a:off x="550" y="250"/><a:ext cx="450" cy="500"/></a:xfrm><a:prstGeom prst="rightArrow"><a:avLst/></a:prstGeom>'
    '<a:solidFill><a:srgbClr val="70AD47"><a:alpha val="50000"/></a:srgbClr></a:solidFill></xdr:spPr></xdr:sp>'
    '</xdr:grpSp><xdr:clientData/></xdr:twoCellAnchor>'
    # 화살표 연결선
    f'<xdr:twoCellAnchor>{_marker("from", 3, 15)}{_marker("to", 5, 17)}'
    '<xdr:cxnSp macro=""><xdr:nvCxnSpPr><xdr:cNvPr id="40" name="Connector 40"/><xdr:cNvCxnSpPr/></xdr:nvCxnSpPr>'
    '<xdr:spPr><a:prstGeom prst="straightConnector1"><a:avLst/></a:prstGeom><a:ln w="28575"><a:solidFill><a:srgbClr val="2F5597"/></a:solidFill>'
    '<a:tailEnd type="triangle"/></a:ln></xdr:spPr></xdr:cxnSp><xdr:clientData/></xdr:twoCellAnchor>'
    # 숨긴 도형은 그리지 않는다
    f'<xdr:twoCellAnchor>{_marker("from", 0, 0)}{_marker("to", 2, 2)}'
    '<xdr:sp macro="" textlink=""><xdr:nvSpPr><xdr:cNvPr id="50" name="Hidden 50" hidden="1"/><xdr:cNvSpPr/></xdr:nvSpPr>'
    '<xdr:spPr><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:solidFill><a:srgbClr val="FF0000"/></a:solidFill></xdr:spPr></xdr:sp>'
    '<xdr:clientData/></xdr:twoCellAnchor>'
    # 시트 왼쪽 위에서 잰 절대 위치(absoluteAnchor): 70px·25px → A열(64px) 다음 B1 안(1행 높이 40px)
    '<xdr:absoluteAnchor><xdr:pos x="666750" y="238125"/><xdr:ext cx="285750" cy="95250"/>'
    '<xdr:sp macro="" textlink=""><xdr:nvSpPr><xdr:cNvPr id="60" name="Stamp 60"/><xdr:cNvSpPr/></xdr:nvSpPr>'
    '<xdr:spPr><a:prstGeom prst="roundRect"><a:avLst><a:gd name="adj" fmla="val 30000"/></a:avLst></a:prstGeom><a:solidFill><a:prstClr val="red"/></a:solidFill></xdr:spPr></xdr:sp>'
    '<xdr:clientData/></xdr:absoluteAnchor>'
    # 사용자 정의 도형(점 편집한 삼각형): 경로 좌표(10×10)와 글 상자를 화면의 도형 해석기에 넘긴다
    f'<xdr:twoCellAnchor>{_marker("from", 6, 1)}{_marker("to", 7, 3)}'
    '<xdr:sp macro="" textlink=""><xdr:nvSpPr><xdr:cNvPr id="70" name="Freeform 70"/><xdr:cNvSpPr/></xdr:nvSpPr>'
    '<xdr:spPr><a:custGeom><a:avLst/><a:gdLst><a:gd name="half" fmla="*/ w 1 2"/></a:gdLst><a:rect l="l" t="t" r="r" b="b"/>'
    '<a:pathLst><a:path w="10" h="10" fill="darken"><a:moveTo><a:pt x="0" y="10"/></a:moveTo><a:lnTo><a:pt x="5" y="0"/></a:lnTo>'
    '<a:arcTo wR="5" hR="5" stAng="0" swAng="5400000"/><a:close/></a:path></a:pathLst></a:custGeom>'
    '<a:solidFill><a:srgbClr val="FFC000"/></a:solidFill></xdr:spPr></xdr:sp><xdr:clientData/></xdr:twoCellAnchor>'
)


def _styled_book() -> bytes:
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont
    from openpyxl.comments import Comment
    from openpyxl.chart import BarChart, Reference
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "점검표"
    sheet.sheet_view.showGridLines = False
    sheet.column_dimensions["B"].width = 22
    sheet.row_dimensions[1].height = 30
    sheet["B1"] = "설비 점검 기록표"
    sheet["B1"].font = Font(size=18, bold=True, color="1F3864")
    sheet.merge_cells("B1:D1")
    sheet["D1"].border = Border(right=Side("thick", color="FF0000"))
    thin = Side("thin", color="808080")
    for column, head in zip("BCD", ["항목", "기준", "결과"]):
        cell = sheet[f"{column}3"]
        cell.value = head
        cell.font = Font(bold=True, color=Color(theme=0))
        cell.fill = PatternFill("solid", fgColor=Color(theme=4, tint=0.3999755851924192))
        cell.border = Border(top=thin, bottom=Side("medium"), left=thin, right=thin)
    sheet["B4"], sheet["C4"], sheet["D4"] = "보관 온도", "≤ −70 ℃", 12.5
    sheet["D4"].font = Font(color=Color(indexed=10), italic=True, underline="double", strike=True)
    sheet["C4"].fill = PatternFill("gray125", fgColor="000000", bgColor="FFFFFF")
    sheet["B8"] = CellRichText(["필수 ", TextBlock(InlineFont(b=True, color="FF0000"), "*확인"), " 항목은 ",
                                TextBlock(InlineFont(u="single", vertAlign="superscript"), "주")])
    sheet["B9"] = "줄 바꿈이 있는 긴 설명 칸"
    sheet["B9"].alignment = Alignment(wrap_text=True, vertical="top", indent=2, text_rotation=45)
    sheet["B10"] = "글꼴"
    sheet["B10"].font = Font(name="Courier New", size=9)
    sheet["C4"].comment = Comment("검토자: 기준 재확인 필요", "QA")
    chart = BarChart()
    chart.title = "결과 추이"
    chart.add_data(Reference(sheet, min_col=4, min_row=3, max_row=4), titles_from_data=True)
    sheet.add_chart(chart, "F8")
    data = io.BytesIO()
    book.save(data)
    source = zipfile.ZipFile(io.BytesIO(data.getvalue()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for info in source.infolist():
            body = source.read(info)
            if info.filename == "xl/drawings/drawing1.xml":
                text = body.decode().replace("<wsDr ", f'<wsDr xmlns:xdr="{XDR}" xmlns:a="{A}" ', 1)
                body = text.replace("</wsDr>", SHAPES + "</wsDr>").encode()
            archive.writestr(info, body)
    return out.getvalue()


@pytest.fixture
def styled(tmp_path):
    path = tmp_path / "서식.xlsx"
    path.write_bytes(_styled_book())
    return path


def test_cell_styles_resolve_theme_indexed_and_pattern_colors(styled):
    from app.source_preview import worksheet_preview
    preview = worksheet_preview(styled, "점검표", "B4")
    assert preview["first_row"] == 1 and preview["columns"][0] == "A"  # 앞쪽 칸은 Excel을 연 화면처럼 A1부터
    assert preview["font"] == {"name": "Calibri", "size": 11.0} and preview["gridlines"] is False
    assert preview["heights"][0] == 40.0 and preview["heights"][1] == 20.0  # 30pt, 기본 15pt
    looks = {(r, c): preview["styles"][index] for r, c, index in preview["cell_styles"]}
    assert looks[(0, 1)]["size"] == 18.0 and looks[(0, 1)]["bold"] and looks[(0, 1)]["color"] == "#1F3864"
    assert looks[(0, 1)]["border"] == {"right": [3, "solid", "#FF0000"]}  # 병합 B1:D1의 오른쪽 테두리는 끝 칸 D1에 저장된다
    header = looks[(2, 1)]
    assert header["color"] == "#FFFFFF" and header["fill"] == "#95B3D7"  # 테마 0(lt1), 테마 4(accent1 4F81BD) 밝게 40%
    assert header["border"] == {"top": [1, "solid", "#808080"], "right": [1, "solid", "#808080"],
                                "bottom": [2, "solid", "#000000"], "left": [1, "solid", "#808080"]}
    assert looks[(3, 3)] == {"italic": True, "underline": "double", "strike": True, "color": "#FF0000"}  # 색 번호 10 = 빨강
    assert looks[(3, 2)]["fill"] == "#DFDFDF"  # 12.5% 무늬는 전경색 12.5%로 섞는다
    assert looks[(8, 1)] == {"wrap": True, "indent": 2, "rotate": 45}
    assert looks[(9, 1)] == {"size": 9.0, "font": "Courier New"}
    assert (3, 1) not in looks  # 기본 서식 칸은 빠진다
    assert preview["notes"] == [[3, 2, "검토자: 기준 재확인 필요"]]
    rich = dict(((r, c), runs) for r, c, runs in preview["rich"])
    assert rich[(7, 1)] == [{"text": "필수 "}, {"bold": True, "color": "#FF0000", "text": "*확인"}, {"text": " 항목은 "},
                            {"underline": "single", "script": "sup", "text": "주"}]


def test_drawings_keep_their_place_style_text_and_stacking(styled):
    from app.source_preview import worksheet_preview
    drawings = worksheet_preview(styled, "점검표", "B4")["drawings"]
    assert [(item["kind"], item.get("name")) for item in drawings] == [
        ("frame", "Chart 1"), ("shape", "TextBox 20"), ("group", "Group 30"), ("line", "Connector 40"), ("shape", "Stamp 60"), ("shape", "Freeform 70")]
    chart, box, group, line, stamp, freeform = drawings
    assert chart["label"] == "막대 차트" and chart["title"] == "결과 추이" and chart["at"] == "F8" and chart["ext"] == [566.9, 283.5]
    assert box["at"] == "B12" and box["from"] == [11, 1, 4.0, 10.0] and box["to"] == [14, 3, 0.0, 0.0] and box["alt"] == "검토 메모"
    assert box["fill"] == "#E6E0EC" and box["line"] == {"color": "#C00000", "width": 2.0, "dash": "dashed"}
    text = box["text"]
    assert text["anchor"] == "middle" and text["wrap"] is False and text["inset"] == [9.6, 4.8, 9.6, 4.8]
    first, second = text["paragraphs"]
    assert first["align"] == "center" and first["runs"] == [{"size": 12.0, "color": "#C00000", "font": "Calibri", "font_ea": "맑은 고딕",
                                                                "bold": True, "text": "주의: 기준 변경"}]
    assert second["runs"][0]["text"] == "✓" and second["runs"][0]["underline"] == "single"  # 기호 글꼴 글자는 유니코드 기호로
    oval, arrow = group["children"]
    assert oval["rel"] == [0, 0, 0.5, 1] and oval["geom"] == "ellipse" and oval["fill"] == "#4F81BD"
    assert oval["line"] == {"color": "#28405E", "width": 1.5, "dash": "solid"}  # 도형 서식의 선: accent1 50% 셰이드
    assert oval["text"]["paragraphs"][0]["runs"][0]["color"] == "#FFFFFF"  # 도형 서식의 글자색(lt1)
    assert arrow["rel"] == [0.55, 0.25, 0.45, 0.5] and arrow["rotate"] == 90 and arrow["flip_h"] is True and arrow["opacity"] == 0.5
    assert group["at"] == "E12" and group["to"] == [14, 5, 0.0, 31.5]
    assert line["line"] == {"color": "#2F5597", "width": 3.0, "dash": "solid", "tail": "triangle"} and line["from"] == [15, 3, 0.0, 0.0]
    assert stamp["at"] == "B1" and stamp["from"] == [0, 1, 25.0, 6.0] and stamp["ext"] == [30.0, 10.0] and stamp["geom"] == "roundRect"
    assert stamp["adjust"] == {"adj": 30000.0} and "adjust" not in box  # 파일에 저장된 조정값(모서리 반지름)
    assert freeform["geom"] == "custom" and freeform["custom"] == {
        "av": [], "gd": [["half", "*/ w 1 2"]], "rect": ["l", "t", "r", "b"],
        "path": [{"c": [["M", "0", "10"], ["L", "5", "0"], ["A", "5", "5", "0", "5400000"], ["Z"]], "w": 10, "h": 10, "fill": "darken"}]}


def test_small_sheets_are_drawn_whole(tmp_path):
    from app.source_preview import worksheet_preview
    data = files.xlsx({"A1": "머리", "AF300": "끝"}, sheet="넓은 시트", text_boxes=[("아래 상자", (0, 310, 2, 315))])
    path = tmp_path / "넓은 시트.xlsx"
    path.write_bytes(data)
    preview = worksheet_preview(path, "넓은 시트", "C5")
    assert preview["first_row"] == 1 and preview["first_col"] == 1 and preview["columns"][-1] == "AG"  # 내용 끝 + 1열
    assert len(preview["rows"]) == 318 and preview["rows"][299][31] == "끝"  # 도형 끝(316행) + 2행
    assert preview["extent"] == [316, 32]


def test_drawings_outside_the_window_are_left_out_and_ones_reaching_in_are_measured_from_its_edge(tmp_path, monkeypatch):
    """칸 수가 예산을 넘는 큰 시트만 고른 칸 둘레를 나눠 그린다(여기서는 예산을 15행으로 줄여 본다)."""
    from app import source_preview
    from app.source_preview import worksheet_preview
    monkeypatch.setattr(source_preview, "CELL_BUDGET", 0)
    monkeypatch.setattr(source_preview, "WINDOW_ROWS", 15)
    data = files.xlsx({"A1": "머리", "A60": "끝"}, sheet="긴 시트",
                      text_boxes=[("위쪽 상자", (0, 1, 2, 3)), ("걸친 상자", (1, 33, 3, 42)), ("먼 상자", (30, 0, 32, 2))])
    path = tmp_path / "긴 시트.xlsx"
    path.write_bytes(data)
    preview = worksheet_preview(path, "긴 시트", "A40")
    assert preview["first_row"] == 35 and preview["columns"][0] == "A" and len(preview["rows"]) == 15
    assert preview["extent"][0] == 60  # 창 밖에도 내용이 있다
    texts = [item["text"]["paragraphs"][0]["runs"][0]["text"] for item in preview["drawings"]]
    assert texts == ["걸친 상자"]
    reaching = preview["drawings"][0]
    assert reaching["from"] == [0, 1, -20.0, 0.0] and reaching["to"] == [8, 3, 0.0, 0.0]  # 창 위 1행(20px)에서 시작


def test_media_endpoint_serves_workbook_pictures_only(tmp_path):
    from PIL import Image
    data = files.xlsx({"A1": "로고"}, sheet="표지", picture_at=(0, 0))
    tiff = io.BytesIO()
    Image.new("RGB", (4, 3), "red").save(tiff, "TIFF")
    patched = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(patched, "w") as archive:
        for info in source.infolist():
            archive.writestr(info, source.read(info))
        archive.writestr("xl/media/scan.tif", tiff.getvalue())
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as client:
        doc = client.post("/api/live/documents", files={"file": ("표지.xlsx", patched.getvalue(), "application/octet-stream")}).json()
        url = f"/api/live/documents/{doc['id']}/source-media"
        picture = client.get(url, params={"part": "xl/media/image1.png"})
        assert picture.status_code == 200 and picture.headers["content-type"] == "image/png"
        assert picture.headers["x-content-type-options"] == "nosniff" and picture.content.startswith(b"\x89PNG")
        converted = client.get(url, params={"part": "xl/media/scan.tif"})
        assert converted.status_code == 200 and converted.headers["content-type"] == "image/png"
        assert Image.open(io.BytesIO(converted.content)).size == (4, 3)
        for part in ("xl/worksheets/sheet1.xml", "xl/media/none.png", "../xl/media/image1.png", "docProps/../xl/media/image1.png"):
            assert client.get(url, params={"part": part}).status_code == 409, part
        text = client.post("/api/live/documents", files={"file": ("메모.txt", b"plain", "text/plain")}).json()
        assert client.get(f"/api/live/documents/{text['id']}/source-media", params={"part": "xl/media/image1.png"}).status_code == 409


def test_view_extras_never_break_the_cell_values(tmp_path, monkeypatch):
    """겉모양(서식·도형)을 읽다 실패해도 칸 값은 그대로 보인다."""
    from app import xlsx_view
    from app.source_preview import worksheet_preview
    path = tmp_path / "서식.xlsx"
    path.write_bytes(_styled_book())
    monkeypatch.setattr(xlsx_view, "read_drawings", lambda *args: (_ for _ in ()).throw(ValueError("깨진 도형")))
    monkeypatch.setattr(xlsx_view, "cell_style", lambda *args: (_ for _ in ()).throw(ValueError("깨진 서식")))
    preview = worksheet_preview(path, "점검표", "B4")
    assert preview["rows"][3][1] == "보관 온도" and preview["drawings"] == [] and preview["styles"] == []
