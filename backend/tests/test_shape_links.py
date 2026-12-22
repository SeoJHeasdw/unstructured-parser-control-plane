"""도형과 화살표로 그린 도식의 연결: PowerPoint·Excel·Word의 도형, PDF로 저장된 도형."""
import io
import xml.etree.ElementTree as ET
import zipfile

import pytest

from app.adapters.pdf_text import parse_pdf_text
from app.config import Settings
from app.fidelity import assess
from app.fidelity.probe import probe
from app.format_readers.shape_links import LINKS_LABEL, shape_links
from app.source_text import read_source
from app.verify import verify
from tests import edge_case_files as files
from tests.pdf_fixtures import Page, drawn_pdf

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
XDR = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
WPS = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
WPC = "http://schemas.microsoft.com/office/word/2010/wordprocessingCanvas"
IN = 914400


def _spot(x, y, w, h, turn=""):
    return f'<a:xfrm {turn}><a:off x="{round(x * IN)}" y="{round(y * IN)}"/><a:ext cx="{round(w * IN)}" cy="{round(h * IN)}"/></a:xfrm>'


class Draw:
    """한 화면의 도형. prefix p는 슬라이드, xdr은 시트. 자리는 인치."""

    def __init__(self, prefix="p"):
        self.prefix, self.parts, self.number = prefix, [], 1

    def _add(self, xml):
        self.parts.append(xml)
        return self

    def box(self, x, y, text, w=2, h=0.6, *, prst="rect", plain=False):
        p, self.number = self.prefix, self.number + 1
        paint = "<a:noFill/>" if plain else '<a:solidFill><a:srgbClr val="EEEEEE"/></a:solidFill><a:ln><a:solidFill/></a:ln>'
        return self._add(f'<{p}:sp><{p}:nvSpPr><{p}:cNvPr id="{self.number}" name="도형"/><{p}:cNvSpPr/></{p}:nvSpPr><{p}:spPr>{_spot(x, y, w, h)}'
                         f'<a:prstGeom prst="{prst}"><a:avLst/></a:prstGeom>{paint}</{p}:spPr>'
                         f'<{p}:txBody><a:bodyPr/><a:p><a:r><a:t>{text}</a:t></a:r></a:p></{p}:txBody></{p}:sp>')

    def line(self, x, y, w, h, *, start=None, end=None, heads=("none", "triangle"), prst="straightConnector1", turn=""):
        p, self.number = self.prefix, self.number + 1
        glue = "".join(f'<a:{tag} id="{to}" idx="0"/>' for tag, to in (("stCxn", start), ("endCxn", end)) if to)
        return self._add(f'<{p}:cxnSp><{p}:nvCxnSpPr><{p}:cNvPr id="{self.number}" name="선"/><{p}:cNvCxnSpPr>{glue}</{p}:cNvCxnSpPr></{p}:nvCxnSpPr>'
                         f'<{p}:spPr>{_spot(x, y, w, h, turn)}<a:prstGeom prst="{prst}"><a:avLst/></a:prstGeom>'
                         f'<a:ln><a:headEnd type="{heads[0]}"/><a:tailEnd type="{heads[1]}"/></a:ln></{p}:spPr></{p}:cxnSp>')

    def xml(self):
        return "".join(self.parts)

    def links(self):
        return shape_links([ET.fromstring(f'<p:spTree xmlns:p="{P}" xmlns:xdr="{XDR}" xmlns:a="{A}">{self.xml()}</p:spTree>')])


def _flow(prefix="p"):
    """번호 2 시료 채취 → 3 적합? →(예) 4 출하 승인, 3 →(아니오) 5 일탈 등록."""
    return (Draw(prefix).box(1, 1, "시료 채취").box(1, 2.4, "적합?", prst="diamond").box(5, 2.4, "출하 승인").box(1, 4, "일탈 등록")
            .line(2, 1.6, 0, 0.8, start=2, end=3).line(3, 2.7, 2, 0, start=3, end=4).line(2, 3, 0, 1, start=3, end=5)
            .box(3.7, 2.35, "예", 0.6, 0.3, plain=True).box(2.1, 3.3, "아니오", 0.8, 0.3, plain=True))


FLOW = ["시료 채취 → 적합?", "적합? →(예) 출하 승인", "적합? →(아니오) 일탈 등록"]


def test_connectors_name_the_shapes_they_are_attached_to():
    assert _flow().links() == FLOW


def test_direction_follows_the_arrowheads():
    def link(*heads):
        return Draw().box(1, 1, "가동").box(5, 1, "정지").line(3, 1.3, 2, 0, start=2, end=3, heads=heads).links()
    assert link("none", "triangle") == ["가동 → 정지"] and link("triangle", "none") == ["정지 → 가동"]
    assert link("triangle", "arrow") == ["가동 ↔ 정지"] and link("none", "none") == ["가동 – 정지"]


def test_arrows_drawn_without_attaching_are_joined_only_where_they_touch():
    drawn = Draw().box(1, 1, "원료").box(5, 1, "칭량").line(3.05, 1.3, 1.9, 0)
    assert drawn.links() == ["원료 → 칭량"]
    assert Draw().box(1, 1, "원료").box(5, 1, "칭량").line(3.05, 1.3, 1.9, 0, heads=("none", "none")).links() == []  # 화살촉 없는 선은 장식일 수 있다
    assert Draw().box(1, 1, "원료").box(5, 1, "칭량").line(3.5, 1.3, 1, 0).links() == []  # 도형에 닿지 않는다


def test_block_arrows_flips_and_bent_connectors():
    assert Draw().box(1, 1, "입고").box(4, 1, "보관").box(3.2, 1.1, "검사 후", 0.6, 0.4, prst="rightArrow").links() == ["입고 →(검사 후) 보관"]
    assert Draw().box(1, 1, "입고").box(1, 3, "보관").box(1.8, 1.8, "", 0.4, 1, prst="downArrow").links() == ["입고 → 보관"]
    flipped = Draw().box(1, 1, "가").box(5, 3, "나").line(3, 1.3, 2, 2, prst="bentConnector3", turn='flipH="1" flipV="1"')
    assert flipped.links() == ["나 → 가"]
    turned = Draw().box(1, 1, "위").box(1, 4, "아래").line(0.8, 2.8, 2.4, 0, turn='rot="5400000"')
    assert turned.links() == ["위 → 아래"]


def test_lanes_behind_the_boxes_and_grouped_shapes():
    lanes = Draw().box(0, 0, "QC팀", 4, 6).box(4, 0, "QA팀", 4, 6).box(1, 2, "시험").box(5, 2, "승인").line(3, 2.3, 2, 0)
    assert lanes.links() == ["시험 → 승인"]
    inner = Draw().box(0, 0, "서버", 20, 6)
    group = (f'<p:grpSp><p:grpSpPr><a:xfrm><a:off x="{IN}" y="{IN}"/><a:ext cx="{2 * IN}" cy="{round(0.6 * IN)}"/>'
             f'<a:chOff x="0" y="0"/><a:chExt cx="{20 * IN}" cy="{6 * IN}"/></a:xfrm></p:grpSpPr>{inner.xml()}</p:grpSp>')
    assert Draw()._add(group).box(5, 1, "저장소").line(3, 1.3, 2, 0).links() == ["서버 → 저장소"]


def test_an_arrow_to_a_big_box_is_not_given_to_a_small_box_inside():
    platform = Draw().box(4, 0, "", 6, 5).box(4, 0, "플랫폼", 6, 0.4).box(4.12, 2, "운영 콘솔").box(7, 2, "검색").box(0, 2, "원천").line(2.02, 2.3, 1.98, 0)
    assert platform.links() == ["원천 → 플랫폼"]
    unnamed = Draw().box(4, 0, "", 6, 5).box(4.12, 2, "운영 콘솔").box(7, 2, "검색").box(0, 2, "원천").line(2.02, 2.3, 1.98, 0)
    assert unnamed.links() == []  # 큰 상자의 이름을 모르면 안쪽 상자로 대신하지 않는다


def test_icons_take_the_caption_next_to_them_as_their_name():
    icon = Draw().box(1, 1, "", 1, 1).box(0.9, 2.05, "분석 장비", 1.2, 0.3, plain=True).box(5, 1, "", 1, 1).box(5.1, 1.3, "자료 서버", 0.8, 0.3, plain=True)
    assert icon.line(2, 1.5, 3, 0, start=2, end=4).links() == ["분석 장비 → 자료 서버"]
    assert Draw().box(1, 1, "", 1, 1).box(5, 1, "", 1, 1).line(2, 1.5, 3, 0, start=2, end=3).links() == []  # 이름 없는 도형끼리는 적지 않는다


def test_words_between_two_lines_are_left_out():
    crowded = (Draw().box(1, 1, "가").box(5, 1, "나").box(1, 1.8, "다").box(5, 1.8, "라").line(3, 1.3, 2, 0, start=2, end=3).line(3, 2.1, 2, 0, start=4, end=5)
               .box(3.8, 1.55, "매일", 0.5, 0.3, plain=True))
    assert crowded.links() == ["가 → 나", "다 → 라"]


def _slides(*drawn, hidden=()):
    pptx = pytest.importorskip("pptx")
    deck, out = pptx.Presentation(), io.BytesIO()
    for number, draw in enumerate(drawn, start=1):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        for shape in ET.fromstring(f'<x xmlns:p="{P}" xmlns:a="{A}">{draw.xml()}</x>'):
            from lxml import etree
            slide.shapes._spTree.append(etree.fromstring(ET.tostring(shape)))
        if number in hidden:
            slide._element.set("show", "0")
    deck.save(out)
    return out.getvalue()


def test_slides_carry_their_links_and_hidden_slides_are_not_read(tmp_path):
    path = tmp_path / "flow.pptx"
    path.write_bytes(_slides(_flow(), Draw().box(1, 1, "초안").box(5, 1, "폐기").line(3, 1.3, 2, 0, start=2, end=3), hidden=(2,)))
    text, locations, warnings, _ = assess(probe(path, "PPTX"), "시료 채취\n적합?\n출하 승인\n일탈 등록\n예\n아니오")
    assert text.endswith("- [도형 연결 · 슬라이드 1 도형] " + " / ".join(FLOW)) and "초안" not in text
    assert [(place.page, place.start_line) for place in locations] == [(1, text.count("\n") + 1)]
    shown = assess(probe(path, "PPTX", policies={"pptx_hidden_slides": "include"}), "본문")[0]
    assert "[도형 연결 · 슬라이드 2 도형] 초안 → 폐기" in shown


def test_pictures_on_hidden_slides_are_not_sent_to_the_model(tmp_path):
    from pptx import Presentation
    deck = Presentation()
    for _ in range(2):
        deck.slides.add_slide(deck.slide_layouts[6]).shapes.add_picture(io.BytesIO(files.png(40, 30)), 0, 0)
    deck.slides[1]._element.set("show", "0")
    deck.save(tmp_path / "hidden.pptx")
    assert probe(tmp_path / "hidden.pptx", "PPTX")["images"]["raster"] == 1
    assert probe(tmp_path / "hidden.pptx", "PPTX", policies={"pptx_hidden_slides": "include"})["images"]["raster"] == 2


def test_a_flow_drawn_on_a_sheet(tmp_path):
    book = files.xlsx({"A1": "공정"}, text_boxes=[("자리", (1, 1, 3, 3))])
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(book)) as source, zipfile.ZipFile(out, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name.startswith("xl/drawings/") and name.endswith(".xml"):
                cells = "".join(f"<xdr:{tag}><xdr:col>{col}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{row}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:{tag}>"
                                for tag, col, row in (("from", 1, 4), ("to", 9, 30)))
                anchors = "".join(f"<xdr:twoCellAnchor>{cells}{part}<xdr:clientData/></xdr:twoCellAnchor>" for part in _flow("xdr").parts)
                data = f'<xdr:wsDr xmlns:xdr="{XDR}" xmlns:a="{A}">{anchors}</xdr:wsDr>'.encode()
            target.writestr(name, data)
    path = tmp_path / "flow.xlsx"
    path.write_bytes(out.getvalue())
    item = next(item for item in probe(path, "XLSX")["items"] if item["kind"] == "shape_links")
    assert item["text"].split("\n") == FLOW and (item["sheet"], item["row"], item["column"]) == ("시험 조건", 5, 2)


def test_a_flow_drawn_in_a_word_canvas(tmp_path):
    def shape(number, x, text):
        return (f'<wps:wsp><wps:cNvPr id="{number}" name="도형"/><wps:cNvSpPr/><wps:spPr>{_spot(x, 0, 1, 0.5)}<a:solidFill/></wps:spPr>'
                f'<wps:txbx><w:txbxContent>{files.para(files.run(text))}</w:txbxContent></wps:txbx><wps:bodyPr/></wps:wsp>')
    line = (f'<wps:wsp><wps:cNvPr id="9" name="선"/><wps:cNvCnPr><a:stCxn id="2" idx="3"/><a:endCxn id="3" idx="1"/></wps:cNvCnPr>'
            f'<wps:spPr>{_spot(1, 0.25, 1, 0)}<a:prstGeom prst="straightConnector1"/><a:ln><a:tailEnd type="triangle"/></a:ln></wps:spPr><wps:bodyPr/></wps:wsp>')
    canvas = f'<wpc:wpc xmlns:wpc="{WPC}"><wpc:bg/><wpc:whole/>{shape(2, 0, "신청")}{shape(3, 2, "승인")}{line}</wpc:wpc>'
    body = files.para('<w:r><mc:AlternateContent><mc:Choice Requires="wpc"><w:drawing>' + files._anchor(1, "캔버스", WPC, canvas)
                      + "</w:drawing></mc:Choice><mc:Fallback/></mc:AlternateContent></w:r>")
    path = tmp_path / "flow.docx"
    path.write_bytes(files.docx(body))
    assert [item["text"] for item in probe(path, "DOCX")["items"] if item["kind"] == "shape_links"] == ["신청 → 승인"]


# ---------------------------------------------------------------- PDF

def _arrow(page, x0, y0, x1, y1):
    """선과 채운 화살촉(Office가 PDF로 저장하는 모양: 선은 화살촉 밑변에서 끝난다)."""
    across, down = (x1 > x0) - (x1 < x0), (y1 > y0) - (y1 < y0)
    bx, by = x1 - 6 * across, y1 - 6 * down
    page.line(x0, y0, bx, by)
    points = [(x1, y1), (bx - 3 * down, by - 3 * across), (bx + 3 * down, by + 3 * across)]
    return page.raw(" ".join(f"{x} {page.height - y} {'l' if at else 'm'}" for at, (x, y) in enumerate(points)) + " h f")


def _pdf_flow():
    page = Page().text(60, 50, "출하 판정 흐름", 14)
    for x, y, text in ((60, 100, "시료 채취"), (60, 200, "적합"), (300, 200, "출하 승인"), (60, 300, "일탈 등록")):
        for step in range(4):  # 배경을 칠한 띠 여러 개 위에 테두리
            page.raw("0.9 g").box(x, y, x + 120, y + 40 - step * 8, "f").raw("0 g")
        page.box(x, y, x + 120, y + 40).text(x + 20, y + 24, text)
    _arrow(page, 120, 140, 120, 200)
    _arrow(page, 180, 220, 300, 220)
    _arrow(page, 120, 240, 120, 300)
    return page.text(230, 212, "합격").text(140, 272, "아니오")


def test_a_flow_saved_as_pdf_keeps_its_links_without_a_model(tmp_path):
    pytest.importorskip("pypdfium2")
    path, settings = tmp_path / "flow.pdf", Settings(tmp_path)
    path.write_bytes(drawn_pdf(_pdf_flow()))
    parsed = parse_pdf_text(path, settings)
    assert parsed.markdown.endswith(f"> {LINKS_LABEL} 시료 채취 → 적합 / 적합 →(합격) 출하 승인 / 적합 →(아니오) 일탈 등록")
    report = verify(read_source(path, "PDF", settings), parsed.markdown, [place.model_dump() for place in parsed.locations], "pdf-text", "PDF", parsed.evidence)
    assert report["summary"]["checked"] and not report["spots"], report["spots"]


def test_tables_charts_and_plain_lines_in_a_pdf_are_not_links(tmp_path):
    pytest.importorskip("pypdfium2")
    table = Page().table([50, 200, 350], [100, 130, 160], [(0, 0, "Item"), (0, 1, "Value"), (1, 0, "pH"), (1, 1, "7.2")])
    lines = Page().box(50, 100, 150, 140).text(60, 124, "Left").box(300, 100, 400, 140).text(310, 124, "Right").line(150, 120, 300, 120)
    axes = _arrow(_arrow(Page(), 100, 400, 100, 100), 100, 400, 450, 400).text(60, 90, "Yield").text(460, 404, "Batch")
    for page in (table, lines, axes):
        path = tmp_path / "plain.pdf"
        path.write_bytes(drawn_pdf(page))
        assert LINKS_LABEL not in parse_pdf_text(path, Settings(tmp_path)).markdown


def test_the_comparison_knows_the_line_that_repeats_the_shape_text():
    from app.verify_rules.normalize import SHAPE_LINKS, unlayered
    assert LINKS_LABEL.startswith(SHAPE_LINKS) and unlayered(f"> {LINKS_LABEL} 가 → 나") and unlayered("- [도형 연결 · 슬라이드 1 도형] 가 → 나")
