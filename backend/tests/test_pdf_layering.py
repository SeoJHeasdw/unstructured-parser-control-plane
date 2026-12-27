"""겹쳐 그린 PDF: 무엇이 화면에 보이고 무엇이 가려졌는지. 합성 PDF만 쓴다."""
import pytest

from tests.pdf_fixtures import Page, drawn_pdf
from tests.test_pdf_aligned import rows

pytest.importorskip("pypdfium2")


def parse(tmp_path, *pages, data=None, options=None):
    from app.adapters.pdf_text import parse_pdf_text
    from app.config import Settings
    from app.run_plan import source_dialect
    from app.source_text import read_source
    from app.verify import verify
    path = tmp_path / "쪽.pdf"
    path.write_bytes(data or drawn_pdf(*pages))
    settings = Settings(runtime_dir=tmp_path / "rt")
    parsed = parse_pdf_text(path, settings, options)
    evidence = {**parsed.evidence, "policies": {"pdf_tables": "cells", "pdf_aligned_tables": "cells", **(options or {})}}
    result = verify(read_source(path, "PDF", settings, source_dialect("PDF", evidence)), parsed.markdown, [loc.model_dump() for loc in parsed.locations], parsed.parser, "PDF", evidence)
    return parsed, result


def with_forms(page: Page, forms: list[tuple[str, tuple]]) -> bytes:
    """쪽의 내용 뒤에 양식 개체(Form XObject)들을 놓는다. forms: (안쪽 좌표의 내용, 놓는 행렬)."""
    names = " ".join(f"/Fm{n} {{{n}}} 0 R" for n in range(len(forms)))
    for n, (_, matrix) in enumerate(forms):
        page.raw("q " + " ".join(map(str, matrix)) + f" cm /Fm{n} Do Q")
    data = drawn_pdf(page)
    count = data.count(b" 0 obj\n")
    objects = [part.split(b"\nendobj\n")[0] for part in data[:data.rindex(b"xref\n0 ")].split(b" 0 obj\n")[1:]]
    named = names.format(*(count + 1 + n for n in range(len(forms))))
    objects = [body.replace(b"/Resources << /Font", f"/Resources << /XObject << {named} >> /Font".encode(), 1) for body in objects]
    for content, _ in forms:
        body = content.encode("latin-1")
        objects.append(b"<< /Type /XObject /Subtype /Form /BBox [0 0 400 400] /Resources << /Font << /F1 3 0 R >> >> /Length %d >>\nstream\n" % len(body) + body + b"\nendstream")
    out, places = bytearray(b"%PDF-1.7\n"), []
    for number, body in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % place for place in places)
    return bytes(out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, start))


LEGEND = "BT /F1 10 Tf 20 {y} Td ({text}) Tj ET\n"
PICTURE = "q 200 0 0 30 10 {y} cm BI /W 1 /H 1 /CS /G /BPC 8 /F /AHx ID FF> EI Q\n"      # 흰 그림
COVER = "1 1 1 rg 10 {y} 200 30 re f\n0 0 0 rg\n"


@pytest.mark.parametrize("cover", [COVER, PICTURE])
def test_a_background_in_one_figure_does_not_cover_text_in_another(tmp_path, cover):
    """두 그림의 안쪽 좌표가 같아도 쪽에 놓인 자리는 다르다."""
    forms = [(LEGEND.format(y=20, text="Lot A 80%"), (1, 0, 0, 1, 40, 500)), (cover.format(y=12) + LEGEND.format(y=20, text="Lot B 2-3%"), (1, 0, 0, 1, 40, 200))]
    parsed, result = parse(tmp_path, data=with_forms(Page().text(40, 60, "Figure 1"), forms))
    assert "Lot A 80%" in parsed.markdown and "Lot B 2-3%" in parsed.markdown and not parsed.evidence.get("removed") and result["spots"] == []


def test_text_covered_inside_a_figure_is_removed(tmp_path):
    forms = [(LEGEND.format(y=20, text="Old 4.0%") + LEGEND.format(y=80, text="Now 2.0%") + COVER.format(y=12), (2, 0, 0, 1.5, 40, 500))]
    parsed, result = parse(tmp_path, data=with_forms(Page().text(40, 60, "Figure 1"), forms))
    assert "Now 2.0%" in parsed.markdown and "Old" not in parsed.markdown and parsed.evidence["removed"]["1"]["covered"] == "Old 4.0%" and result["spots"] == []


def test_text_drawn_again_over_its_own_cover_stays(tmp_path):
    """글 → 흰 상자 → 같은 자리에 같은 글. 겹침 제거와 가림 제거가 서로 다른 쪽을 버리면 글이 통째로 사라진다."""
    page = Page().text(40, 60, "Limits").text(40, 100, "Temp = 80 C").raw("1 1 1 rg 30 730 200 24 re f 0 0 0 rg").text(40, 100, "Temp = 80 C")
    parsed, result = parse(tmp_path, page)
    assert parsed.markdown.count("Temp = 80 C") == 1 and not parsed.evidence.get("removed") and result["spots"] == []


@pytest.mark.parametrize("box, kept, gone", [
    ((40, 85, 400, 110), [], ["15.75"]),                       # 줄 전체
    ((118, 85, 155, 110), ["Original"], ["15.75", "5.75", "15."]),     # 값의 일부만 가려도 남은 숫자를 이어 쓰지 않는다
    ((40, 112, 400, 130), ["Original limit: 15.75 mg"], []),    # 줄 아래의 색 띠
])
def test_a_cover_takes_only_the_words_it_hides(tmp_path, box, kept, gone):
    page = Page().text(40, 100, "Original limit: 15.75 mg", 12).box(*box, "f").text(40, 180, "Current limit: 8.50 mg", 12)
    parsed, _ = parse(tmp_path, page)
    assert all(text in parsed.markdown for text in [*kept, "Current limit: 8.50 mg"]) and not any(text in parsed.markdown for text in gone)


WIDTHS = {".": .278, ",": .278, " ": .278, "r": .333, "-": .333, "(": .333, ")": .333, "l": .222, "i": .222, "t": .278, "m": .833, "f": .278, "A": .667, "w": .722}


def typed(page: Page, x: float, y: float, text: str, size: float = 14) -> Page:
    """글자마다 따로 그리고 공백은 저장하지 않는다(브라우저가 만든 PDF)."""
    for char in text:
        if char != " ":
            page.text(x, y, char, size)
        x += size * (WIDTHS.get(char, .556) if char.isascii() else 1)
    return page


@pytest.mark.parametrize("old, dx, dy", [("Limit 15.0 bar", 5, 0), ("Limit 15.0 bar", 3, 2), ("Range 7.25 mg max", -4, 1), ("ABCDEFGHJKLMNOP", 2, 0), ("x 1", 30, 0)])
def test_words_written_over_a_covered_value_keep_their_spaces(tmp_path, old, dx, dy):
    """PDFium은 거의 같은 자리에 겹친 두 줄의 글자를 가로 자리대로 섞어 주고 그 사이에는 공백을 만들지 않는다."""
    page = typed(Page(), 60 + dx, 100 + dy, old).raw("1 1 1 rg").box(40, 80, 260, 108, "f").raw("0 0 0 rg")
    parsed, result = parse(tmp_path, typed(typed(page, 60, 100, "Limit 10.5 bar max"), 60, 160, "End of page"))
    assert parsed.markdown.split("\n")[0] == "Limit 10.5 bar max" and parsed.evidence["removed"]["1"]["covered"] and result["spots"] == []


@pytest.mark.parametrize("below", ["Range 15.0 bar", "Range 18.0 bar", "15.0 Limit"])
def test_a_covered_value_written_elsewhere_too_is_not_missing(tmp_path, below):
    """가린 값과 같은 수가 쪽의 다른 곳에 보이면, 다른 곳의 것이 빠졌다고 하지 않는다."""
    page = typed(Page(), 63, 101, "Limit 15.0 bar").raw("1 1 1 rg").box(40, 80, 260, 108, "f").raw("0 0 0 rg")
    parsed, result = parse(tmp_path, typed(typed(page, 60, 100, "Limit 10.5 bar"), 60, 160, below))
    assert parsed.markdown.split("\n") == ["Limit 10.5 bar", below] and result["spots"] == []


def test_a_visible_value_lost_among_covered_letters_is_still_reported(tmp_path):
    """섞인 글자가 결과와 뺀 글로 설명되지 않으면 겹친 자리라도 알린다."""
    from app.config import Settings
    from app.source_text import read_source
    from app.verify import verify
    page = typed(Page(), 63, 100, "Limit 15.0 bar").raw("1 1 1 rg").box(40, 80, 260, 108, "f").raw("0 0 0 rg")
    parsed, _ = parse(tmp_path, typed(typed(page, 60, 100, "Limit 10.5 bar max"), 60, 160, "End of page"))
    source = read_source(tmp_path / "쪽.pdf", "PDF", Settings(runtime_dir=tmp_path / "rt"), {"reading": 5})
    source.units[0].lines[0].text = "Limit"
    wrong = parsed.markdown.replace("Limit 10.5 bar max", "Limit")
    result = verify(source, wrong, [loc.model_dump() for loc in parsed.locations], parsed.parser, "PDF", parsed.evidence)
    assert any(spot["kind"] == "drawn_missing" for spot in result["spots"])


@pytest.mark.parametrize("dx, dy", [(0.4, 0.4), (1, 1), (2, 0), (3, 1), (-1.5, 1)])
@pytest.mark.parametrize("draw", [typed, Page.text])
def test_text_with_its_own_shadow_is_read_once(tmp_path, draw, dx, dy):
    """그림자 효과는 같은 글을 조금 어긋나게 두 번 그린다. 화면에서는 한 번 읽히는 글이다."""
    page = draw(draw(Page(), 60 + dx, 100 + dy, "Limit 10.5 bar", 14), 60, 100, "Limit 10.5 bar", 14)
    parsed, result = parse(tmp_path, typed(page, 60, 160, "All 11 will fill 100 ml"))
    assert parsed.markdown == "Limit 10.5 bar\nAll 11 will fill 100 ml" and result["spots"] == []


def test_a_dotted_leader_is_not_a_shadow(tmp_path):
    page = typed(Page(), 60, 100, "Scope")
    for at in range(40):
        page.text(110 + 2.5 * at, 100, ".", 14)
    parsed, _ = parse(tmp_path, page.text(230, 100, "7", 14))
    assert parsed.markdown.count(".") >= 38


def test_letters_written_twice_for_a_shadow_are_reported_in_an_earlier_result(tmp_path):
    from app.config import Settings
    from app.source_text import read_source
    from app.verify import verify
    parsed, _ = parse(tmp_path, typed(typed(Page(), 61, 101, "Limit 10.5 bar"), 60, 100, "Limit 10.5 bar"))
    source = read_source(tmp_path / "쪽.pdf", "PDF", Settings(runtime_dir=tmp_path / "rt"), {"reading": 4})
    old = source.units[0].lines[0].text
    result = verify(source, old, [loc.model_dump() for loc in parsed.locations], parsed.parser, "PDF", {**parsed.evidence, "reading": 4})
    assert "1100..55" in old and any(spot["severity"] == "high" for spot in result["spots"])


def test_a_result_made_before_the_spaces_were_kept_is_compared_as_it_was_read(tmp_path):
    from app.config import Settings
    from app.source_text import read_source
    page = typed(Page(), 63, 100, "Limit 15.0 bar").raw("1 1 1 rg").box(40, 80, 260, 108, "f").raw("0 0 0 rg")
    path = tmp_path / "전.pdf"
    path.write_bytes(drawn_pdf(typed(page, 60, 100, "Limit 10.5 bar")))
    before, now = (read_source(path, "PDF", Settings(runtime_dir=tmp_path / "rt"), {"reading": reading}).units[0].lines[0].text for reading in (4, 5))
    assert (before, now) == ("Limit10.5bar", "Limit 10.5 bar")


def test_covered_words_do_not_split_the_words_written_over_them(tmp_path):
    """가린 줄의 낱말 사이가 보이는 낱말의 가운데에 놓여도 그 낱말은 나누지 않는다."""
    page = typed(Page(), 63, 100, "a b c d e f g h i j k").raw("1 1 1 rg").box(40, 80, 300, 108, "f").raw("0 0 0 rg")
    parsed, _ = parse(tmp_path, typed(page, 60, 100, "Calibration 20270104 approved"))
    assert parsed.markdown.strip() == "Calibration 20270104 approved"


def test_cells_written_over_covered_values_keep_their_spaces(tmp_path):
    page = typed(Page().table([50, 200, 350], [90, 120, 150], [(0, 0, ""), (0, 1, ""), (1, 0, ""), (1, 1, "")]), 58, 110, "Item").raw("")
    typed(page, 208, 110, "Limit"), typed(page, 58, 140, "Temp")
    typed(page, 211, 141, "18.5 mg max").raw("1 1 1 rg").box(202, 124, 348, 148, "f").raw("0 0 0 rg")
    parsed, _ = parse(tmp_path, typed(page, 208, 140, "12.5 mg max"))
    assert rows(parsed.markdown)[-1] == ["Temp", "12.5 mg max"]


def test_a_table_frame_filled_as_one_path_covers_nothing(tmp_path):
    """테두리를 바깥·안쪽 두 사각형의 짝수-홀수 채우기로 그린 표는 상자만 크고 안은 비어 있다."""
    page = Page().text(60, 100, "Lot A-104 : 12.5").raw("40 700 300 70 re 42 702 296 66 re f*")
    parsed, _ = parse(tmp_path, page)
    assert "Lot A-104 : 12.5" in parsed.markdown


def test_an_open_corner_cell_does_not_undo_a_large_table(tmp_path):
    """첫 행 오른쪽에 테두리 없이 적은 안내 글 하나 때문에 온전한 표를 버리지 않는다."""
    ys = [100 + 20 * k for k in range(8)]
    cells = [(0, 0, "Proof"), (1, 0, "Total", 2, 1), (1, 1, "Fund"), (1, 2, "Own"), (2, 1, "(won)"), (2, 2, "(won)")] + [(r, c, f"R{r}C{c}") for r in range(3, 7) for c in range(3) if (r, c) != (5, 1)] + [(5, 1, "")]
    page = Page().table([60, 160, 300, 440], ys, cells).text(170, 112, "note for the reader")
    parsed, _ = parse(tmp_path, page)
    table = rows(parsed.markdown)
    assert [len(row) for row in table] == [3] * 7 and table[0][0] == "Proof" and table[2] == ["Total", "(won)", "(won)"] and table[3] == ["R3C0", "R3C1", "R3C2"] and "note for the reader" in parsed.markdown


def test_boxes_joined_by_an_open_cell_are_still_a_drawing(tmp_path):
    page = Page().table([60, 160, 300], [100, 120, 140], [(0, 0, "Start"), (1, 0, "Mix"), (1, 1, "Fill")]).text(170, 112, "go")
    parsed, _ = parse(tmp_path, page)
    assert rows(parsed.markdown) == []


def test_inner_tables_are_written_in_the_order_shown(tmp_path):
    """한 칸 안의 표들이 화면과 다른 차례로 저장된 PDF."""
    page = Page().table([40, 90, 140, 540], [60, 80, 100, 120, 330], [(0, 0, "No", 1, 2), (0, 2, "SFR-1"), (1, 0, "Name", 1, 2), (1, 2, "Safety"), (2, 0, "Detail", 2, 1), (2, 1, "Goal"),
                                                                      (2, 2, "Safety management"), (3, 1, "Body"), (3, 2, "")])
    page.text(150, 135, "1) First").text(150, 205, "2) Second").text(150, 270, "3) Third")
    for top, name in ((210, "Second"), (275, "Third"), (140, "First")):
        page.table([160, 280, 500], [top, top + 16, top + 32, top + 48], [(0, 0, "Task"), (0, 1, "Note"), (1, 0, name + " A"), (1, 1, "checked daily"), (2, 0, name + " B"), (2, 1, "checked weekly")])
    parsed, result = parse(tmp_path, page)
    places = [parsed.markdown.index(name + " A") for name in ("First", "Second", "Third")]
    assert places == sorted(places) and result["spots"] == []
    assert [parsed.markdown.rindex(f"[안쪽 표 {n}]") for n in (1, 2, 3)] == sorted(parsed.markdown.rindex(f"[안쪽 표 {n}]") for n in (1, 2, 3))


def test_invisible_text_laid_over_visible_text_is_removed(tmp_path):
    page = Page().raw("BT /F1 12 Tf 40 720 Td (Current limit: 55 mg) Tj ET").raw("BT /F1 12 Tf 3 Tr 40 720 Td (Draft limit: 40 mg) Tj 0 Tr ET").text(40, 200, "End")
    parsed, _ = parse(tmp_path, page)
    assert "Current limit: 55 mg" in parsed.markdown and "Draft" not in parsed.markdown
