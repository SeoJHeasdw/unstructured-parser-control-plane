"""통합문서에서 칸 밖에 적힌 글(셀 메모·스레드 댓글, 인쇄용 머리글·바닥글, 도형·SmartArt)과 칸 안 첨자가 조용히 빠지지 않는다."""
import io
import re
import zipfile

from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.comments import Comment
from openpyxl.drawing.image import Image
import pytest

from app import parse_policy
from app.config import Settings
from app.parsing import ParseEngine
from app.run_plan import source_dialect
from app.source_text import read_source
from app.verify import verify
from app.xlsx_layout import print_texts
from tests.edge_case_files import png

pytest.importorskip("docling.document_converter")
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
D = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
SUP = InlineFont(vertAlign="superscript")


@pytest.fixture
def parse(tmp_path):
    def convert(data: bytes, options: dict | None = None):
        path = tmp_path / "book.xlsx"
        path.write_bytes(data)
        settings = Settings(runtime_dir=tmp_path)
        settings.work.mkdir(parents=True, exist_ok=True)
        chosen = {**{policy.key: policy.default for policy in parse_policy.policies_for("XLSX")}, **(options or {})}
        out = io.StringIO()
        done = ParseEngine(settings).convert(path, "XLSX", chosen, chosen, out)
        source = read_source(path, "XLSX", settings, source_dialect("XLSX", done.evidence))
        report = verify(source, out.getvalue(), [place.model_dump() for place in done.locations], done.parser, "XLSX", done.evidence)
        return out.getvalue(), [spot for spot in report["spots"] if spot["kind"] != "image_unread"], done
    return convert


def _book() -> Workbook:
    book = Workbook()
    sheet = book.active
    sheet.title = "결과"
    for row in (["Step", "Days", "온도", "이전 값"], ["HCCF", "0,1,3,5", None, 1], ["DS", 7, None, 2]):
        sheet.append(row)
    sheet["C2"] = CellRichText("25", TextBlock(SUP, "o"), "C 보관")
    sheet["C3"] = CellRichText("10", TextBlock(SUP, "-6"))
    return book


def _saved(book: Workbook) -> bytes:
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _edit(data: bytes, change: dict, extra: dict) -> bytes:
    """부분 이름 → 바꿀 함수, 더할 부분."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            body = source.read(name)
            target.writestr(name, change[name](body.decode("utf-8")).encode("utf-8") if name in change else body)
        for name, body in extra.items():
            target.writestr(name, body)
    return out.getvalue()


def test_cell_comments_follow_the_sheet_with_their_address(parse):
    book = _book()
    sheet = book.active
    sheet["B2"].comment, sheet["A3"].comment, sheet["D2"].comment = Comment("검토자:\n재시험 값 0.08", "검토자"), Comment("7일차\n추가", "담당"), Comment("숨긴 열 메모", "담당")
    sheet.column_dimensions["D"].hidden = True
    hidden = book.create_sheet("기준")
    hidden["A1"], hidden.sheet_state = "x", "hidden"
    hidden["A1"].comment = Comment("숨긴 시트 메모", "담당")
    book.create_sheet("메모만")["B2"].comment = Comment("값 없이 메모만", "담당")
    markdown, spots, done = parse(_saved(book))
    for part in ("> 셀 메모 B2(검토자): 재시험 값 0.08", "> 셀 메모 A3(담당): 7일차\n> 추가", "## 시트: 메모만\n\n> 셀 메모 B2(담당): 값 없이 메모만"):
        assert part in markdown, part
    assert "숨긴 열 메모" not in markdown and "숨긴 시트 메모" not in markdown and not spots
    assert any(place.row == 2 and place.column == 2 and place.sheet == "결과" for place in done.locations)
    markdown, spots, done = parse(_saved(book), {"xlsx_comments": "exclude"})
    assert "재시험" not in markdown and not spots and any("셀 메모 3개는 파싱 설정" in line for line in done.warnings)
    assert "숨긴 열 메모" in parse(_saved(book), {"xlsx_hidden": "include"})[0]


def test_threaded_comments_replace_the_placeholder_note(parse):
    book = _book()
    book.active["B2"].comment = Comment("[스레드 댓글]\n사용 중인 버전의 Excel에서 …\n댓글:\n근거 확인", "tc={1}")
    ns = "http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments"
    ms = "http://schemas.microsoft.com/office/2017/10/relationships"
    data = _edit(_saved(book), {
        "xl/worksheets/_rels/sheet1.xml.rels": lambda x: x.replace("</Relationships>", f'<Relationship Id="rId90" Type="{ms}/threadedComment" Target="/xl/threadedComments/threadedComment1.xml"/></Relationships>'),
        "xl/_rels/workbook.xml.rels": lambda x: x.replace("</Relationships>", f'<Relationship Id="rId91" Type="{ms}/person" Target="persons/person.xml"/></Relationships>'),
    }, {
        "xl/threadedComments/threadedComment1.xml": f'<ThreadedComments xmlns="{ns}"><threadedComment ref="B2" personId="p1" id="1"><text>근거 확인</text></threadedComment>'
                                                    '<threadedComment ref="B2" personId="p2" id="2" parentId="1"><text>성적서 첨부함</text></threadedComment></ThreadedComments>',
        "xl/persons/person.xml": f'<personList xmlns="{ns}"><person displayName="검토자" id="p1"/><person displayName="담당" id="p2"/></personList>'})
    markdown, spots, _ = parse(data)
    assert "> 셀 메모 B2(검토자): 근거 확인" in markdown and "> 셀 메모 B2(담당): 성적서 첨부함" in markdown and "스레드 댓글" not in markdown and not spots


def test_print_headers_are_supplemented_without_page_codes(parse):
    book = _book()
    book.active.oddHeader.center.text, book.active.oddHeader.right.text = "문서번호 SOP-QC-0040", "&P / &N"
    book.active.oddFooter.left.text = '&"맑은 고딕,Bold"&12개정 3 && 배포본 &D'
    markdown, spots, _ = parse(_saved(book))
    assert "[머리말·꼬리말 · 결과 인쇄용] 문서번호 SOP-QC-0040" in markdown and "개정 3 & 배포본" in markdown and "&P" not in markdown and not spots


def test_only_words_are_taken_from_print_headers():
    from app.format_readers.ooxml import read_xml
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    sheet = read_xml(f'<worksheet xmlns="{main}"><headerFooter><oddHeader>&amp;L&amp;G&amp;C&amp;"Arial"&amp;14&amp;KFF0000대외비&amp;R&amp;P</oddHeader>'
                     "<oddFooter>&amp;C-&amp;P-</oddFooter></headerFooter></worksheet>".encode("utf-8"))
    assert print_texts(sheet) == ["대외비"]


def test_scripts_degrees_and_drawn_text(parse):
    book = _book()
    book.active.add_image(Image(io.BytesIO(png(20, 20))), "F2")
    anchor = "<xdr:from><xdr:col>1</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:ext cx=\"9\" cy=\"9\"/>"
    drawn = (f'<xdr:oneCellAnchor xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" xmlns:a="{A}" xmlns:r="{R}">{anchor.format(8)}'
             '<xdr:sp macro="" textlink=""><xdr:nvSpPr><xdr:cNvPr id="8" name="T"/><xdr:cNvSpPr/></xdr:nvSpPr><xdr:spPr/><xdr:txBody><a:bodyPr/><a:p><a:r><a:t>보관 25</a:t></a:r>'
             '<a:r><a:rPr baseline="30000"/><a:t>o</a:t></a:r><a:r><a:t>C</a:t></a:r><a:br/><a:r><a:t>둘째 줄</a:t></a:r></a:p></xdr:txBody></xdr:sp><xdr:clientData/></xdr:oneCellAnchor>'
             f'<xdr:oneCellAnchor xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" xmlns:a="{A}" xmlns:r="{R}">{anchor.format(10)}'
             '<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="7" name="S"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><a:graphic>'
             f'<a:graphicData uri="{D}"><dgm:relIds xmlns:dgm="{D}" r:dm="rId77"/></a:graphicData></a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:oneCellAnchor>')
    diagram = (f'<dgm:dataModel xmlns:dgm="{D}" xmlns:a="{A}"><dgm:ptLst><dgm:pt modelId="1" type="doc"/>'
               + "".join(f'<dgm:pt modelId="{i}"><dgm:t><a:p><a:r><a:t>{t}</a:t></a:r></a:p></dgm:t></dgm:pt>' for i, t in ((2, "정제"), (3, "배양")))
               + '</dgm:ptLst><dgm:cxnLst><dgm:cxn modelId="9" srcId="1" destId="2" srcOrd="1"/><dgm:cxn modelId="8" srcId="1" destId="3" srcOrd="0"/></dgm:cxnLst></dgm:dataModel>')
    data = _edit(_saved(book), {
        "xl/drawings/drawing1.xml": lambda x: re.sub(r"</(?:xdr:)?wsDr>$", lambda end: drawn + end.group(0), x.strip()),
        "xl/drawings/_rels/drawing1.xml.rels": lambda x: x.replace("</Relationships>", f'<Relationship Id="rId77" Type="{R}/diagramData" Target="/xl/diagrams/data1.xml"/></Relationships>'),
    }, {"xl/diagrams/data1.xml": diagram})
    markdown, spots, _ = parse(data)
    for part in ("25°C 보관", "10⁻⁶", "글상자 B9: 보관 25°C 둘째 줄", "글상자 B11: 배양 · 정제"):
        assert part in markdown, part
    assert not spots
