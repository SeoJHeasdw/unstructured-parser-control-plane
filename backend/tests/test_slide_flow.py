"""PowerPoint가 도형을 감싸 저장하거나 표 칸·SmartArt·숨긴 도형에 둔 글이 조용히 빠지거나 다른 값으로 읽히지 않는다."""
import io

import pytest

from app import parse_policy
from app.config import Settings
from app.format_readers.drawing_text import diagram_paragraphs, linear_math, paragraph_text
from app.format_readers.slide_flow import number_mark
from app.parsing import ParseEngine
from app.run_plan import source_dialect
from app.source_text import read_source
from app.verify import verify

pptx = pytest.importorskip("pptx")
pytest.importorskip("docling.document_converter")
from lxml import etree  # noqa: E402
from pptx.opc.package import Part  # noqa: E402
from pptx.opc.packuri import PackURI  # noqa: E402
from pptx.util import Inches  # noqa: E402

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
D = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS = (f'xmlns:a="{A}" xmlns:m="{M}" xmlns:p="{P}" xmlns:r="{R}" xmlns:a14="http://schemas.microsoft.com/office/drawing/2010/main" '
      'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"')
WATER = "<m:oMath><m:sSub><m:e><m:r><m:t>H</m:t></m:r></m:e><m:sub><m:r><m:t>2</m:t></m:r></m:sub></m:sSub><m:r><m:t>O</m:t></m:r></m:oMath>"
MEAN = "<m:oMath><m:f><m:num><m:r><m:t>a+b</m:t></m:r></m:num><m:den><m:r><m:t>2</m:t></m:r></m:den></m:f></m:oMath>"


def run(text: str, props: str = "") -> str:
    return f"<a:r><a:rPr {props}/><a:t>{text}</a:t></a:r>"


def math(body: str) -> str:
    return (f'<mc:AlternateContent><mc:Choice Requires="a14"><a14:m>{body}</a14:m></mc:Choice>'
            "<mc:Fallback><a:r><a:t> </a:t></a:r></mc:Fallback></mc:AlternateContent>")


def write(body, *paragraphs: str) -> None:
    for p in body.findall(f"{{{A}}}p"):
        body.remove(p)
    for xml in paragraphs:
        body.append(etree.fromstring(f"<a:p {NS}>{xml}</a:p>"))


def box(slide, text: str, top: float = 1):
    shape = slide.shapes.add_textbox(Inches(1), Inches(top), Inches(4), Inches(.5))
    shape.text_frame.text = text
    return shape


def wrap(el) -> None:
    """수식이 든 도형을 PowerPoint처럼 통째로 감싼다."""
    parent, holder = el.getparent(), etree.fromstring(f'<mc:AlternateContent {NS}><mc:Choice Requires="a14"/><mc:Fallback/></mc:AlternateContent>')
    parent.replace(el, holder)
    holder[0].append(el)


def attach(part, name: str, kind: str, content_type: str, xml: str) -> str:
    return part.relate_to(Part(PackURI(name), content_type, part.package, xml.encode("utf-8")), kind)


@pytest.fixture
def parse(tmp_path):
    def convert(build, options: dict | None = None):
        deck = pptx.Presentation()
        build(deck.slides.add_slide(deck.slide_layouts[6]))
        path = tmp_path / "deck.pptx"
        deck.save(path)
        settings = Settings(runtime_dir=tmp_path)
        settings.work.mkdir(parents=True, exist_ok=True)
        chosen = {**{policy.key: policy.default for policy in parse_policy.policies_for("PPTX")}, **(options or {})}
        out = io.StringIO()
        done = ParseEngine(settings).convert(path, "PPTX", chosen, chosen, out)
        source = read_source(path, "PPTX", settings, source_dialect("PPTX", done.evidence))
        report = verify(source, out.getvalue(), [place.model_dump() for place in done.locations], done.parser, "PPTX", done.evidence)
        return out.getvalue(), report["spots"], done.warnings
    return convert


def rows(markdown: str) -> list[list[str]]:
    lines = [line for line in markdown.split("\n") if line.startswith("|") and not set(line) <= set("|- :")]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]


def test_shapes_saved_inside_alternate_content_are_not_lost(parse):
    def build(slide):
        wrap(box(slide, "허용 한도 0.08")._element)
        frame = slide.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(1))
        for (r, c), text in {(0, 0): "항목", (0, 1): "값", (1, 0): "용매"}.items():
            frame.table.cell(r, c).text = text
        write(frame.table.cell(1, 1)._tc.txBody, run("정제수 ") + math(WATER))
        wrap(frame._element)
    markdown, spots, _ = parse(build)
    assert "허용 한도 0.08" in markdown and rows(markdown) == [["항목", "값"], ["용매", "정제수 H₂O"]] and not spots


def test_table_cells_keep_equations_numbers_breaks_and_field_scripts(parse):
    def build(slide):
        table = slide.shapes.add_table(4, 2, Inches(1), Inches(1), Inches(6), Inches(2)).table
        number = '<a:pPr><a:buAutoNum type="arabicParenR"/></a:pPr>'
        for r, paragraphs in enumerate(([run("순서")], [number + run("칭량"), number + run("혼합")], [run("평균 ") + math(MEAN)], [run("SE-") + "<a:br/>" + run("HPLC")])):
            write(table.cell(r, 0)._tc.txBody, *paragraphs)
        for r, xml in enumerate((run("값"), run("25") + run("o", 'baseline="30000"') + run("C"),
                                 run("CO") + '<a:fld id="{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}" type="x"><a:rPr baseline="-25000"/><a:t>2</a:t></a:fld>', run("7.0"))):
            write(table.cell(r, 1)._tc.txBody, xml)
    markdown, spots, _ = parse(build)
    assert rows(markdown) == [["순서", "값"], ["1) 칭량 2) 혼합", "25°C"], ["평균 (a+b)/2", "CO₂"], ["SE- HPLC", "7.0"]] and not spots


def test_fractions_outside_tables_stay_as_latex_and_are_announced(parse):
    markdown, spots, warnings = parse(lambda slide: write(box(slide, "x")._element.txBody, run("평균은 ") + math(MEAN) + run(" 이다")))
    assert r"\frac{a+b}{2}" in markdown and not spots and any("LaTeX" in line for line in warnings)


def smart_art(slide) -> None:
    names = {"2": "배양", "3": "정제", "4": "1차 정제", "5": "충전"}
    points = "".join(f'<dgm:pt modelId="{key}"><dgm:t><a:p><a:r><a:t>{text}</a:t></a:r></a:p></dgm:t></dgm:pt>' for key, text in names.items())
    links = "".join(f'<dgm:cxn modelId="{i + 10}" srcId="{a}" destId="{b}" srcOrd="{o}" sibTransId="{t}"/>' for i, (a, b, o, t) in enumerate(
        (("1", "5", 2, ""), ("1", "2", 0, "9"), ("1", "3", 1, ""), ("3", "4", 0, ""))))
    xml = (f'<dgm:dataModel xmlns:dgm="{D}" xmlns:a="{A}"><dgm:ptLst><dgm:pt modelId="1" type="doc"/>{points}'
           f'<dgm:pt modelId="9" type="sibTrans"><dgm:t><a:p><a:r><a:t>24시간</a:t></a:r></a:p></dgm:t></dgm:pt>'
           '<dgm:pt modelId="8" type="pres"><dgm:t><a:p><a:r><a:t>표시용</a:t></a:r></a:p></dgm:t></dgm:pt></dgm:ptLst>'
           f'<dgm:cxnLst>{links}</dgm:cxnLst></dgm:dataModel>')
    rid = attach(slide.part, "/ppt/diagrams/data1.xml", f"{R}/diagramData",
                 "application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml", xml)
    slide.shapes._spTree.append(etree.fromstring(
        f'<p:graphicFrame {NS}><p:nvGraphicFramePr><p:cNvPr id="9" name="SmartArt"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
        f'<p:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></p:xfrm><a:graphic><a:graphicData uri="{D}">'
        f'<dgm:relIds xmlns:dgm="{D}" r:dm="{rid}" r:lo="x" r:qs="x" r:cs="x"/></a:graphicData></a:graphic></p:graphicFrame>'))


def test_smart_art_becomes_a_list_in_drawing_order(parse):
    markdown, spots, _ = parse(smart_art)
    assert [line for line in markdown.split("\n") if line.strip()] == ["- 배양", "- 24시간", "- 정제", "    - 1차 정제", "- 충전"] and not spots


def test_smart_art_text_without_links_is_still_read():
    root = etree.fromstring(f'<dgm:dataModel xmlns:dgm="{D}" xmlns:a="{A}"><dgm:ptLst><dgm:pt modelId="2"><dgm:t><a:p><a:r><a:t>남은 글</a:t></a:r></a:p>'
                            "</dgm:t></dgm:pt></dgm:ptLst></dgm:dataModel>")
    assert [(level, paragraph_text(p)) for level, p in diagram_paragraphs(root)] == [(0, "남은 글")]


def test_hidden_shapes_are_left_out_announced_and_do_not_cover_other_text(parse):
    from pptx.dml.color import RGBColor

    def build(slide):
        box(slide, "보이는 글 0.08")
        cover = slide.shapes.add_shape(1, Inches(1), Inches(1), Inches(4), Inches(.5))
        cover.fill.solid()
        cover.fill.fore_color.rgb = RGBColor(255, 255, 255)
        cover.text_frame.text = "숨긴 초안 0.09"
        cover._element.nvSpPr.cNvPr.set("hidden", "1")
    markdown, spots, warnings = parse(build)
    assert "보이는 글 0.08" in markdown and "0.09" not in markdown and not spots and any("숨긴 초안 0.09" in line for line in warnings)
    markdown, spots, _ = parse(build, {"pptx_covered": "include"})
    assert "보이는 글 0.08" in markdown and "숨긴 초안 0.09" in markdown and not spots


def test_comments_and_note_line_breaks_are_kept(parse):
    def build(slide):
        box(slide, "본문")
        write(slide.notes_slide.notes_text_frame._txBody, run("첫 줄") + "<a:br/>" + run("10") + run("-6", 'baseline="30000"'))
        modern = "http://schemas.microsoft.com/office/powerpoint/2018/8/main"
        attach(slide.part, "/ppt/comments/modern1.xml", "http://schemas.microsoft.com/office/2018/10/relationships/comments", "application/vnd.ms-powerpoint.comments+xml",
               f'<p188:cmLst xmlns:p188="{modern}" xmlns:a="{A}"><p188:cm id="1" authorId="7"><p188:replyLst><p188:reply id="2" authorId="7"><p188:txBody><a:p><a:r>'
               '<a:t>답글 확인</a:t></a:r></a:p></p188:txBody></p188:reply></p188:replyLst><p188:txBody><a:p><a:r><a:t>근거 필요</a:t></a:r></a:p></p188:txBody></p188:cm></p188:cmLst>')
        attach(slide.part.package.presentation_part, "/ppt/authors.xml", "http://schemas.microsoft.com/office/2018/10/relationships/authors", "application/vnd.ms-powerpoint.authors+xml",
               f'<p188:authorLst xmlns:p188="{modern}"><p188:author id="7" name="검토자"/></p188:authorLst>')
    markdown, spots, _ = parse(build)
    assert "> 발표자 메모(슬라이드 1): 첫 줄\n> 10⁻⁶" in markdown and not spots
    assert "> 댓글(슬라이드 1, 검토자): 근거 필요" in markdown and "> 댓글(슬라이드 1, 검토자): 답글 확인" in markdown
    markdown, spots, warnings = parse(build, {"pptx_comments": "exclude"})
    assert "근거 필요" not in markdown and not spots and any("슬라이드 댓글 2개" in line for line in warnings)


@pytest.mark.parametrize("scheme, value, shown", [
    ("arabicPeriod", 3, "3."), ("arabicParenBoth", 2, "(2)"), ("alphaUcParenR", 27, "AA)"), ("romanUcPeriod", 4, "IV."), ("circleNumDbPlain", 5, "⑤"), ("arabicPlain", 7, "7")])
def test_automatic_numbers(scheme, value, shown):
    assert number_mark(scheme, value) == shown


def test_equations_in_one_line():
    def value(body: str) -> str:
        return linear_math(etree.fromstring(f'<m:oMath xmlns:m="{M}">{body}</m:oMath>'))
    r = "<m:r><m:t>{}</m:t></m:r>".format
    assert value(f"<m:f><m:num>{r('C')}</m:num><m:den>{r('V')}</m:den></m:f>") == "C/V"
    assert value(f"<m:rad><m:deg/><m:e>{r('x+1')}</m:e></m:rad>") == "√(x+1)"
    assert value(f'<m:nary><m:naryPr><m:chr m:val="∑"/></m:naryPr><m:sub>{r("i=1")}</m:sub><m:sup>{r("n")}</m:sup><m:e>{r("x")}</m:e></m:nary>') in ("∑_(i=1)ⁿx", "∑ᵢ₌₁ⁿx")
    assert value(f"<m:d><m:e>{r('a')}</m:e></m:d><m:sSup><m:e>{r('')}</m:e><m:sup>{r('2')}</m:sup></m:sSup>") == "(a)²"
