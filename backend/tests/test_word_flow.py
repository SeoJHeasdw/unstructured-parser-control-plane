"""Word 표·문단에서 화면에 보이는 글이 감싼 태그·병합·필드·서식 때문에 조용히 빠지거나 다른 값으로 읽히지 않는다."""
import io
import re
import xml.etree.ElementTree as ET
import zipfile

import pytest

from app import parse_policy
from app.config import Settings
from app.fidelity.prepare import prepare_copy
from app.format_readers.word_flow import eq_text, open_flow
from app.parsing import ParseEngine
from app.run_plan import source_dialect
from app.source_text import read_source
from app.textnorm import to_script
from app.verify import verify
from tests import edge_case_files as files

TRACK = 'w:id="9" w:author="검토자" w:date="2026-01-01T00:00:00Z"'
M = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
SUP = '<w:vertAlign w:val="superscript"/>'


def run(text: str, props: str = "") -> str:
    return f'<w:r>{f"<w:rPr>{props}</w:rPr>" if props else ""}<w:t xml:space="preserve">{text}</w:t></w:r>'


def para(*runs: str) -> str:
    return f"<w:p>{''.join(runs)}</w:p>"


def row(*cells: str, props: str = "") -> str:
    return f"<w:tr>{f'<w:trPr>{props}</w:trPr>' if props else ''}{''.join(c if c.startswith('<w:') and not c.startswith('<w:p') else files.cell(c) for c in cells)}</w:tr>"


def grid(columns: int, *rows: str) -> str:
    return f"<w:tbl><w:tblPr/><w:tblGrid>{'<w:gridCol w:w=\"1000\"/>' * columns}</w:tblGrid>{''.join(rows)}</w:tbl><w:p/>"


def field(code: str, data: str = "", result: str = "") -> str:
    return (f'<w:r><w:fldChar w:fldCharType="begin">{data}</w:fldChar></w:r><w:r><w:instrText xml:space="preserve">{code}</w:instrText></w:r>'
            + (f'<w:r><w:fldChar w:fldCharType="separate"/></w:r>{result}' if result else "") + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def check_box(*marks: str) -> str:
    return field(" FORMCHECKBOX ", f'<w:ffData><w:checkBox><w:sizeAuto/>{"".join(marks)}</w:checkBox></w:ffData>')


def drop_down(*marks: str) -> str:
    entries = "".join(f'<w:listEntry w:val="{text}"/>' for text in ("적합", "부적합"))
    return field(" FORMDROPDOWN ", f'<w:ffData><w:ddList>{"".join(marks)}{entries}</w:ddList></w:ffData>')


def sdt(content: str) -> str:
    return f"<w:sdt><w:sdtPr/><w:sdtContent>{content}</w:sdtContent></w:sdt>"


@pytest.fixture
def parse(tmp_path):
    """콘솔과 같은 순서(드러내기 → 사본 보정 → 파서 → 원문 대조)로 읽는다. (표 행들, 표 밖 줄, 자동 대조 의심점, 경고)"""
    pytest.importorskip("docling.document_converter")

    def convert(body: str, options: dict | None = None, **parts):
        path = tmp_path / "flow.docx"
        path.write_bytes(files.docx(body, **parts))
        settings = Settings(runtime_dir=tmp_path)
        settings.work.mkdir(parents=True, exist_ok=True)
        chosen = {**{policy.key: policy.default for policy in parse_policy.policies_for("DOCX")}, **(options or {})}
        out = io.StringIO()
        done = ParseEngine(settings).convert(path, "DOCX", chosen, chosen, out)
        source = read_source(path, "DOCX", settings, source_dialect("DOCX", done.evidence))
        spots = verify(source, out.getvalue(), [], done.parser, "DOCX", done.evidence)["spots"]
        lines = [line for line in out.getvalue().split("\n") if line.strip()]
        rows = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in lines
                if line.startswith("|") and not re.fullmatch(r"[|\s:-]+", line)]
        return rows, [line for line in lines if not line.startswith("|")], spots, done.warnings
    return convert


WRAPPED = {
    "tracked insertion": f"<w:ins {TRACK}>{run(',5')}</w:ins>",
    "deletion then insertion": f"<w:del {TRACK}><w:r><w:delText>,4</w:delText></w:r></w:del><w:ins {TRACK}>{run(',5')}</w:ins>",
    "smart tag": f'<w:smartTag w:uri="urn:x" w:element="chmetcnv">{run(",5")}</w:smartTag>',
    "content control": sdt(run(",5")),
    "simple field": f'<w:fldSimple w:instr="REF days">{run(",5")}</w:fldSimple>',
    "custom xml": f'<w:customXml w:element="days">{run(",5")}</w:customXml>',
    "direction": f'<w:bdo w:val="ltr">{run(",5")}</w:bdo>',
    "nested": f'<w:smartTag w:element="a">{sdt(f"<w:ins {TRACK}>{run(chr(44))}</w:ins>")}{run("5")}</w:smartTag>',
    "equation": f"<m:oMath {M}><m:r><m:t>,5</m:t></m:r></m:oMath>",
}


@pytest.mark.parametrize("wrapped", WRAPPED.values(), ids=WRAPPED)
def test_a_merged_cell_keeps_text_inside_wrapping_tags_on_every_row(parse, wrapped):
    """1~2행과 3~7행이 따로 병합된 Days 열, 1~7행이 병합된 온도 열."""
    body = [row("Step", "Analysis item", "Days", "Temperature")]
    for i in range(7):
        days = {0: files.cell("0,1,3,5", vmerge="restart"), 2: files.cell(para(run("0,1,3"), wrapped), vmerge="restart")}
        body.append(row("HCCF", "ProA-HPLC, SE-HPLC", days.get(i, files.cell("", vmerge="continue")),
                        files.cell("17~25" if i == 0 else "", vmerge="continue" if i else "restart")))
    rows, _, spots, _ = parse(grid(4, *body))
    assert rows[1:] == [["HCCF", "ProA-HPLC, SE-HPLC", "0,1,3,5", "17~25"]] * 7
    assert spots == []


def test_rows_and_cells_inside_content_controls_stay_in_the_table(parse):
    body = grid(3, row("항목", "기준", "결과"), sdt(row("pH", "7.0", "6.9")), f'<w:customXml w:element="r">{row("농도", "1.0", "1.1")}</w:customXml>',
                row("순도", sdt(files.cell("≥95")), f'<w:customXml w:element="c">{files.cell("98")}</w:customXml>'))
    rows, _, spots, _ = parse(body)
    assert rows == [["항목", "기준", "결과"], ["pH", "7.0", "6.9"], ["농도", "1.0", "1.1"], ["순도", "≥95", "98"]] and spots == []


def _tracked_rows() -> str:
    return (grid(2, row("항목", "값"), row("지운 행", "1", props=f"<w:del {TRACK}/>"), row("넣은 행", "2", props=f"<w:ins {TRACK}/>"),
                 row("고친 행", files.cell(para(run("0,1"), f"<w:del {TRACK}><w:r><w:delText>,2</w:delText></w:r></w:del>", f"<w:ins {TRACK}>{run(',3')}</w:ins>"))))
            + f'<w:p><w:pPr><w:rPr><w:del {TRACK}/></w:rPr></w:pPr>{run("보관 2~")}</w:p>' + para(run("8 ℃")))


@pytest.mark.parametrize("version, kept, value, lines", [("final", "넣은 행", "0,1,3", ["보관 2~8 °C"]), ("original", "지운 행", "0,1,2", ["보관 2~", "8 °C"])])
def test_tracked_rows_and_paragraph_marks_follow_the_chosen_version(parse, version, kept, value, lines):
    rows, text, spots, _ = parse(_tracked_rows(), {"docx_changes": version})
    assert [cells[0] for cells in rows] == ["항목", kept, "고친 행"] and rows[-1][1] == value
    assert text == lines and spots == []


def test_a_vertical_merge_without_a_start_cell_does_not_repeat_an_unrelated_value(parse):
    lone = grid(2, row("머리", "값"), row("a", files.cell("고아 값", vmerge="continue")), row("b", files.cell("", vmerge="continue")))
    rows, _, spots, _ = parse(lone)
    assert [cells[1] for cells in rows] == ["값", "고아 값", "고아 값"] and spots == []
    broken = grid(3, row("가", "나", "다"), row("1", files.cell("V", vmerge="restart"), "3"), row(files.cell("넓은 칸", span=2), "6"),
                  row("7", files.cell("", vmerge="continue"), "9"))
    assert parse(broken)[0][-1] == ["7", "", "9"]


def test_old_form_fields_show_what_word_draws(parse):
    body = grid(2, row("판정", "선택"), row(files.cell(para(check_box("<w:checked/>"), run(" 적합"))), files.cell(para(drop_down('<w:result w:val="1"/>')))),
                row(files.cell(para(check_box('<w:default w:val="1"/>', '<w:checked w:val="0"/>'), run(" 부적합"))), files.cell(para(drop_down()))))
    rows, text, spots, _ = parse(body + para(check_box('<w:default w:val="1"/>'), run(" 해당")) + para(run("이름 "), field(" FORMTEXT ", result=run("홍길동"))))
    assert rows[1:] == [["☒ 적합", "부적합"], ["☐ 부적합", "적합"]]
    assert text == ["☒ 해당", "이름 홍길동"] and spots == []


def test_content_control_check_boxes_keep_the_symbols_of_the_document(parse):
    def box(on: bool) -> str:
        return (f'<w:sdt><w:sdtPr><w14:checkbox xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"><w14:checked w14:val="{int(on)}"/>'
                f'</w14:checkbox></w:sdtPr><w:sdtContent>{run("☒" if on else "☐")}</w:sdtContent></w:sdt>')
    line = para(box(True), run(" 예 "), box(False), run(" 아니오"))
    rows, text, spots, _ = parse(grid(2, row("확인", "비고"), row(files.cell(line), "-")) + line)
    assert rows[1][0] == text[0] == "☒ 예 ☐ 아니오" and spots == []


def test_automatic_numbers_in_table_cells_are_kept(parse):
    numbering = files.numbering_lists([("decimal", "%1.")], [("ganada", "%1)")], [("bullet", "•")])
    styles = '<w:style w:type="paragraph" w:styleId="No"><w:name w:val="번호"/><w:pPr><w:numPr><w:numId w:val="2"/></w:numPr></w:pPr></w:style>'
    styled = '<w:p><w:pPr><w:pStyle w:val="No"/></w:pPr></w:p>'
    empty = '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr></w:p>'
    body = grid(3, row("No.", "구분", "내용"), row(files.cell(empty), files.cell(styled), files.cell(files.list_para(3, "점"))),
                row(files.cell(empty), files.cell(styled), files.cell(para(run("절차")) + files.list_para(1, "계량") + files.list_para(1, "교반"))))
    rows, _, spots, _ = parse(body, numbering=numbering, styles=styles)
    assert rows[1:] == [["1.", "가)", "점"], ["2.", "나)", "절차  3. 계량 4. 교반"]] and spots == []


def test_scripts_made_by_styles_position_and_dashes_are_not_flattened(parse):
    styles = (f'<w:style w:type="character" w:styleId="Up"><w:name w:val="위첨자"/><w:rPr>{SUP}</w:rPr></w:style>'
              '<w:style w:type="character" w:styleId="Up2"><w:name w:val="위첨자2"/><w:basedOn w:val="Up"/></w:style>')
    raised, lowered = '<w:position w:val="6"/><w:sz w:val="14"/>', '<w:position w:val="-4"/><w:sz w:val="14"/>'
    cells = [para(run("10"), run("6", '<w:rStyle w:val="Up2"/>')), para(run("10"), run("6", raised)), para(run("H"), run("2", lowered), run("O")),
             para(run("125", raised), run("I")), para(run("10"), run("–3", SUP)), para(run("10"), f"<w:r><w:rPr>{SUP}</w:rPr><w:noBreakHyphen/><w:t>6</w:t></w:r>"),
             para(run("25"), run("o", SUP), run("C")), para(run("37 "), run("0", SUP), run("C"))]
    rows, _, spots, _ = parse(grid(len(cells), row(*"abcdefgh"), row(*map(files.cell, cells))), styles=styles)
    assert rows[1] == ["10⁶", "10⁶", "H₂O", "¹²⁵I", "10⁻³", "10⁻⁶", "25°C", "37 °C"] and spots == []


def test_slightly_shifted_digits_and_other_raised_letters_stay_as_they_are(parse):
    small = '<w:position w:val="2"/>'
    _, text, _, _ = parse(para(run("0,1,", small), run("3,"), run("5", small), run("일")) + para(run("2"), run("o", SUP), run("차"))
                          + para(run("10", '<w:position w:val="6"/>'), run("6", '<w:position w:val="6"/>')))
    assert text == ["0,1,3,5일", "2o차", "106"]


def test_simple_equations_become_text_and_complex_ones_are_announced(parse):
    def sub(base, low, high=None):
        kind = "sSubSup" if high else "sSub"
        return (f"<m:{kind}><m:e><m:r><m:t>{base}</m:t></m:r></m:e><m:sub><m:r><m:t>{low}</m:t></m:r></m:sub>"
                + (f"<m:sup><m:r><m:t>{high}</m:t></m:r></m:sup>" if high else "") + f"</m:{kind}>")
    ion = f"<m:oMath {M}>{sub('SO', '4', '2-')}</m:oMath>"
    fraction = f"<m:oMath {M}><m:f><m:num><m:r><m:t>a</m:t></m:r></m:num><m:den><m:r><m:t>b</m:t></m:r></m:den></m:f></m:oMath>"
    _, text, spots, warnings = parse(para(run("황산 이온 "), ion) + para(fraction))
    assert text[0] == "황산 이온 SO₄²⁻" and "\\frac" in text[1]
    assert [w.code for w in warnings] == ["equation"] and all("SO₄" not in spot["message"] for spot in spots)


def test_text_drawn_by_overlay_fields_and_alternate_symbols_is_read(parse):
    symbol = ('<w:r><mc:AlternateContent><mc:Choice Requires="w16se"/><mc:Fallback><w:t>☑</w:t></mc:Fallback></mc:AlternateContent></w:r>')
    ruby = f"<w:r><w:ruby><w:rubyPr/><w:rt>{run('항체')}</w:rt><w:rubyBase>{run('mAb')}</w:rubyBase></w:ruby></w:r>"
    body = para(field(" eq \\o\\ac(○,3)"), run(" 시료")) + para(symbol, run(" 완료")) + para(ruby, run(" 생산")) + para(run("0,1"), sdt(run("5") + "<w:r><w:tab/></w:r>" + run("7")))
    _, text, spots, _ = parse(body)
    assert text == ["③ 시료", "☑ 완료", "mAb(항체) 생산", "0,15\t7"] and spots == []


@pytest.mark.parametrize("code, text", [
    ("EQ \\o\\ac(○,25)", "㉕"), ("EQ \\o\\ac(○,가)", "㉮"), ("EQ \\o\\ac(○,검)", "(검)"), ("eq \\s\\up5(2-)\\s\\do2(4)", "²⁻₄"), ("EQ \\f(1,2)", "1/2"),
    ("EQ \\f(A+B,2)", "(A+B)/2"), ("EQ \\r(3,x)", "³√(x)"), ("EQ \\b\\bc\\[(1,2)", "[12]"), ("EQ \\i\\su(1,5,3)", ""), ("EQ \\f(1", ""), ("PAGE", None)])
def test_overlay_field_codes(code, text):
    assert eq_text(code) == text


def test_unread_parts_and_drawn_formulas_are_announced(parse):
    ole = ('<w:r><w:object><v:shape xmlns:v="urn:schemas-microsoft-com:vml"><v:imagedata r:id="rIdW"/></v:shape>'
           '<o:OLEObject xmlns:o="urn:schemas-microsoft-com:office:office" Type="Embed" ProgID="ChemDraw.Document.6.0"/></w:object></w:r>')
    body = para(run("구조식 "), ole) + '<w:altChunk r:id="rIdX"/>' + para(field(" EQ \\i(0,1,x) "), run("적분"))
    _, _, _, warnings = parse(body, media={"rIdW": ("image1.png", files.png())})
    codes = {w.code: w for w in warnings}
    assert {"part-skip", "formula-obj", "field-skip"} <= set(codes) and "ChemDraw" in codes["formula-obj"]


def test_text_hidden_by_a_style_and_double_strikes_match_the_source(parse):
    styles = '<w:style w:type="character" w:styleId="Memo"><w:name w:val="메모"/><w:rPr><w:vanish/></w:rPr></w:style>'
    body = para(run("보이는 글"), run("숨긴 메모", '<w:rStyle w:val="Memo"/>')) + para(run("값 "), run("5", "<w:dstrike/>"), run("7"))
    _, text, spots, _ = parse(body, styles=styles)
    assert text == ["보이는 글", "값 ~~5~~7"] and spots == []
    assert parse(body, {"docx_hidden_text": "include"}, styles=styles)[1][0] == "보이는 글숨긴 메모"


def test_strict_open_xml_source_is_read(tmp_path):
    data = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(files.docx(para(run("엄격 형식")) + grid(2, row("가", "나"))))) as usual, zipfile.ZipFile(data, "w") as strict:
        for info in usual.infolist():
            text = usual.read(info).decode()
            text = text.replace("http://schemas.openxmlformats.org/wordprocessingml/2006/main", "http://purl.oclc.org/ooxml/wordprocessingml/main")
            strict.writestr(info, text.replace("http://schemas.openxmlformats.org/officeDocument/2006/relationships", "http://purl.oclc.org/ooxml/officeDocument/relationships"))
    path = tmp_path / "strict.docx"
    path.write_bytes(data.getvalue())
    source = read_source(path, "DOCX", Settings(runtime_dir=tmp_path))
    assert [line.text for unit in source.units for line in unit.lines] == ["엄격 형식", "가 | 나"]


def test_the_original_view_copy_opens_rows_but_keeps_tracked_changes(tmp_path):
    """브라우저의 Word 그리기는 콘텐츠 컨트롤로 감싼 행·칸을 그리지 않는다."""
    pytest.importorskip("lxml")
    source, target = tmp_path / "source.docx", tmp_path / "view.docx"
    source.write_bytes(files.docx(grid(2, row("가", "나"), sdt(row("1", files.cell(para(f"<w:ins {TRACK}>{run('2')}</w:ins>", run("3", SUP))))))
                                  + para(check_box("<w:checked/>"), run(" 적합"))))
    assert prepare_copy(source, target, "DOCX", only_if_changed=True, symbols_only=True).changed
    with zipfile.ZipFile(target) as archive:
        xml = archive.read("word/document.xml").decode()
    assert "<w:sdt>" not in xml and xml.count("<w:tr>") == 2 and "<w:ins " in xml and "superscript" in xml and ">3</w:t>" in xml
    mark = xml[:xml.index("☒")]
    assert mark.rindex("<w:r>") > mark.rindex("<w:fldChar")  # 필드 표시가 든 실행의 글은 브라우저에 그려지지 않는다


def test_a_plain_document_is_left_untouched(tmp_path):
    pytest.importorskip("lxml")
    path = tmp_path / "plain.docx"
    path.write_bytes(files.docx(para(run("그대로")) + grid(2, row("가", files.cell("나", vmerge="restart")), row("다", files.cell("", vmerge="continue")))))
    assert not prepare_copy(path, tmp_path / "copy.docx", "DOCX", only_if_changed=True).changed
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    before = ET.tostring(root)
    assert not open_flow(root).changed and ET.tostring(root) == before


@pytest.mark.parametrize("text, kind, expected", [("–3", "sup", "⁻³"), ("‑6", "sup", "⁻⁶"), ("−2", "sub", "₋₂"), ("max", "sub", None)])
def test_dashes_in_script_position_are_minus_signs(text, kind, expected):
    assert to_script(text, kind) == expected


@pytest.mark.parametrize("tracked", ["final", "original"])
def test_opening_the_same_text_twice_changes_nothing_more(tracked):
    """'원래 글'을 고르면 설정 적용과 사본 보정이 같은 글을 차례로 편다: 양식 칸·수식 값이 두 번 들어가지 않는다."""
    import xml.etree.ElementTree as ET
    from app.format_readers.word_flow import RunStyles
    body = para(run("결과 "), check_box("<w:checked/>"), run(" 적합 "), drop_down('<w:result w:val="1"/>'), field(r" EQ \f(1,2) "), *WRAPPED.values())
    root = ET.fromstring(f'<w:document {files.NS_DOC}><w:body>{body}</w:body></w:document>')
    assert open_flow(root, RunStyles(), tracked=tracked).changed
    first = ET.tostring(root)
    assert not open_flow(root, RunStyles()).changed and ET.tostring(root) == first


def _with_diagram(data: bytes) -> bytes:
    """SmartArt 자료(rId77)를 단 문서."""
    dgm, rel = "http://schemas.openxmlformats.org/drawingml/2006/diagram", "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    drawing = "http://schemas.openxmlformats.org/drawingml/2006/main"
    link = f'<Relationship Id="rId77" Type="{rel}/diagramData" Target="diagrams/data1.xml"/></Relationships>'
    points = "".join(f'<dgm:pt modelId="{i}"><dgm:t><a:p><a:r><a:t>{text}</a:t></a:r><a:r><a:rPr baseline="30000"/><a:t>{sup}</a:t></a:r></a:p></dgm:t></dgm:pt>'
                     for i, text, sup in ((2, "정제", ""), (3, "배양 10", "6")))
    out, name = io.BytesIO(), "word/_rels/document.xml.rels"
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w") as target:
        for part in source.namelist():
            if part != name:
                target.writestr(part, source.read(part))
        rels = source.read(name).decode("utf-8") if name in source.namelist() else '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>'
        target.writestr(name, rels.replace("</Relationships>", link))
        target.writestr("word/diagrams/data1.xml", f'<dgm:dataModel xmlns:dgm="{dgm}" xmlns:a="{drawing}"><dgm:ptLst><dgm:pt modelId="1" type="doc"/>{points}</dgm:ptLst><dgm:cxnLst>'
                        '<dgm:cxn modelId="9" srcId="1" destId="2" srcOrd="1"/><dgm:cxn modelId="8" srcId="1" destId="3" srcOrd="0"/></dgm:cxnLst></dgm:dataModel>')
    return out.getvalue()


@pytest.mark.parametrize("changes", ["final", "original"])
def test_smart_art_text_is_placed_where_the_diagram_stands(parse, monkeypatch, changes):
    shape = ('<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"><wp:extent cx="9" cy="9"/><wp:docPr id="1" name="S"/>'
             '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/diagram">'
             '<dgm:relIds xmlns:dgm="http://schemas.openxmlformats.org/drawingml/2006/diagram" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:dm="rId77"/>'
             "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>")
    build = files.docx
    monkeypatch.setattr(files, "docx", lambda body, **parts: _with_diagram(build(body, **parts)))
    _, lines, spots, _ = parse(para(run("공정")) + shape + para(run("끝")), {"docx_changes": changes})
    assert lines == ["공정", "배양 10⁶", "정제", "끝"] and not spots
