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
