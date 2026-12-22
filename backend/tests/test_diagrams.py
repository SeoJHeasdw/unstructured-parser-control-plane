"""도식 그림: 이어진 관계, 어두운 배경에서 내보낸 투명 그림, 띠로 잘린 PDF 그림, 글자를 명령으로 그린 EMF·WMF."""
import base64
import io

import pytest

from app.adapters.ocr import DESCRIPTION_LABEL, LINKS_PROMPT, ModelOcr, parse_image, split_links
from app.adapters.pdf_text import parse_pdf_text
from app.config import Settings
from app.fidelity import assess
from app.fidelity.pictures import PictureOcr
from app.fidelity.probe import probe
from app.format_readers.metafile import read_metafile
from app.notices import codes_of
from app.source_text import read_source
from tests import edge_case_files as files, metafiles
from tests.fake_ocr import FakeOcr
from tests.pdf_fixtures import raster_pdf, sliced_picture_pdf

pil = pytest.importorskip("PIL.Image")

FLOW = "일탈 발견\nQA 통보\n(24시간 이내)\n적합?\n출하 승인\n[연결]\n일탈 발견 → QA 통보 (24시간 이내)\n- QA 통보 (24시간 이내) → 적합?\n적합? →(예) 출하 승인\n적합? → 재시험"


@pytest.fixture
def ocr(monkeypatch):
    """범용 비전 모델 연결. 도식의 연결까지 물었을 때만 연결을 답한다."""
    fake = FakeOcr(lambda prompt, png: FLOW if LINKS_PROMPT in prompt else FLOW.split("\n[연결]")[0])
    fake.env(monkeypatch, mode="auto", kind="general")
    yield fake
    fake.close()


# ---------------------------------------------------------------- 연결

def test_only_links_between_words_that_were_read_are_kept():
    body, links = split_links(FLOW)
    assert body.endswith("출하 승인") and "[연결]" not in body
    assert links == ["일탈 발견 → QA 통보 (24시간 이내)", "QA 통보 (24시간 이내) → 적합?", "적합? →(예) 출하 승인"]  # '재시험'은 그림에서 읽은 글자에 없다
    assert split_links("표 하나\n| A | B |") == ("표 하나\n| A | B |", [])
    assert split_links("| LIMS | MES |\n**[연결]**\nLIMS → MES → LIMS")[1] == ["LIMS → MES → LIMS"]
    assert split_links("TK-77\n압력 추이: 2.1 → 2.4 bar\n[연결]\nTK-77 → 압력 추이")[1] == []  # 사진·화면 캡처에서 하나쯤 지어낸다


def test_a_diagram_picture_keeps_its_links_with_one_request(tmp_path, ocr):
    path = tmp_path / "flow.png"
    path.write_bytes(files.png(40, 30))
    parsed = parse_image(path, "PNG", Settings(tmp_path))
    assert parsed.markdown.startswith("일탈 발견\nQA 통보")
    assert parsed.markdown.endswith(f"> {DESCRIPTION_LABEL} 도식 연결: 일탈 발견 → QA 통보 (24시간 이내) / QA 통보 (24시간 이내) → 적합? / 적합? →(예) 출하 승인")
    assert len(ocr.requests) == 1 and any("모델이 만든 글입니다" in w for w in parsed.warnings)
    plain = parse_image(path, "PNG", Settings(tmp_path), {"image_description": "off"})
    assert plain.markdown == split_links(FLOW)[0] and LINKS_PROMPT not in ocr.requests[-1]["prompt"]


def test_diagrams_inside_documents_keep_their_links(tmp_path, ocr):
    path = tmp_path / "flow.docx"
    path.write_bytes(files.docx(files.para(files.picture(1, "rImg")), {"rImg": ("p.png", files.png(40, 30))}))
    inventory = probe(path, "DOCX", PictureOcr(ModelOcr(Settings(tmp_path))))
    assert [item["kind"] for item in inventory["items"]] == ["image_ocr", "image_description"]
    assert "일탈 발견 → QA 통보" in assess(inventory, "본문")[0]
    pdf = tmp_path / "flow.pdf"
    pdf.write_bytes(sliced_picture_pdf(1))
    assert "도식 연결: 일탈 발견 → QA 통보" in parse_pdf_text(pdf, Settings(tmp_path)).markdown


def test_scanned_pages_keep_the_plain_instruction(tmp_path, ocr):
    path = tmp_path / "scan.pdf"
    path.write_bytes(raster_pdf())
    parse_pdf_text(path, Settings(tmp_path))
    with pil.open(io.BytesIO(files.png(40, 30))) as image:
        image.save(tmp_path / "scan.tiff")
    parse_image(tmp_path / "scan.tiff", "TIFF", Settings(tmp_path))
    assert len(ocr.requests) == 2 and not any(LINKS_PROMPT in request["prompt"] for request in ocr.requests)


# ---------------------------------------------------------------- 보이는 대로 보내기

def _sent(tmp_path, monkeypatch, image):
    seen = []
    fake = FakeOcr(lambda prompt, png: seen.append(pil.open(io.BytesIO(png)).convert("L")) or "글")
    fake.env(monkeypatch)
    try:
        ModelOcr(Settings(tmp_path)).read(image)
    finally:
        fake.close()
    return seen[0]


@pytest.mark.parametrize("ink", [[(255, 255, 255)], [(0, 0, 0)], [(255, 255, 255), (0, 0, 0)]])
def test_ink_on_a_transparent_picture_stays_visible(tmp_path, monkeypatch, ink):
    image = pil.new("RGBA", (60, 40), (0, 0, 0, 0))
    for index, color in enumerate(ink):
        image.paste((*color, 255), (5, 5 + 18 * index, 55, 15 + 18 * index))
    sent = _sent(tmp_path, monkeypatch, image)
    for index in range(len(ink)):
        assert abs(sent.getpixel((30, 10 + 18 * index)) - sent.getpixel((1, 1))) > 90


def test_an_answer_that_only_says_unreadable_is_not_text(tmp_path, monkeypatch):
    fake = FakeOcr(lambda prompt, png: "[?]\n[?]")
    fake.env(monkeypatch)
    try:
        assert ModelOcr(Settings(tmp_path)).read(pil.new("RGB", (40, 30))).text == ""
    finally:
        fake.close()


@pytest.mark.parametrize("slices, tiles", [(4, False), (10, False), (3, True)])
def test_a_picture_stored_in_slices_is_read_once_as_a_whole(tmp_path, ocr, slices, tiles):
    path = tmp_path / "sliced.pdf"
    path.write_bytes(sliced_picture_pdf(slices, tiles=tiles))
    parsed = parse_pdf_text(path, Settings(tmp_path))
    assert len(ocr.requests) == 1 and parsed.markdown.count("[그림 속 글자]") == 1
    assert parsed.evidence["picture_ocr"]["1"][0]["bbox"] == [50.0, 100.0, 550.0, 600.0]
    assert read_source(path, "PDF", Settings(tmp_path)).units[0].pictures == 1  # 자동 대조도 같은 그림 하나로 센다


# ---------------------------------------------------------------- EMF·WMF

def test_words_drawn_in_metafiles_are_read_without_a_model():
    assert read_metafile(metafiles.flow_emf()).text == "일탈 발견\n온도 8.5 °C\nQA 통보"
    assert read_metafile(metafiles.flow_wmf()).text == read_metafile(metafiles.flow_wmf(compressed=True)).text == "원료 입고\nLOT-7731"
    glyphs = read_metafile(metafiles.emf(metafiles.text("AB", 1, 1, glyphs=True)))
    assert glyphs.text == "" and glyphs.unreadable == 1
    for broken in (b"", b"\x01\0\0\0", metafiles.flow_emf()[:150], metafiles.flow_wmf()[:50]):
        assert read_metafile(broken).bitmap is None


def _word(tmp_path, data, name="d.emf", body=None):
    path = tmp_path / "metafile.docx"
    path.write_bytes(files.docx(body or files.para(files.picture(1, "rImg")), {"rImg": (name, data)}))
    return path


def test_a_metafile_diagram_in_word_is_no_longer_dropped_silently(tmp_path):
    inventory = probe(_word(tmp_path, metafiles.flow_emf()), "DOCX")
    text, _, warnings, _ = assess(inventory, "본문")
    assert "- [도형 그림 글자 · 문단 1 도형 그림] 일탈 발견 / 온도 8.5 °C / QA 통보" in text
    assert "img-skip" not in codes_of(warnings)
    _, _, warnings, _ = assess(probe(_word(tmp_path, metafiles.photo_emf()), "DOCX"), "본문")
    assert "img-skip" in codes_of(warnings) and any("EMF·WMF 그림 1개" in w for w in warnings)


def test_a_photo_kept_in_a_metafile_goes_to_the_ocr_model(tmp_path, ocr):
    inventory = probe(_word(tmp_path, metafiles.photo_emf()), "DOCX", PictureOcr(ModelOcr(Settings(tmp_path))))
    assert [item["kind"] for item in inventory["items"]] == ["image_ocr", "image_description"]
    assert not {"img-skip"} & set(codes_of(assess(inventory, "본문")[2]))


def test_where_metafiles_can_be_drawn_the_model_adds_only_the_links(tmp_path, ocr, monkeypatch):
    """Windows의 Pillow는 메타파일을 그린다. 글자는 파일에서 읽은 그대로 두고 그린 그림으로는 연결만 묻는다."""
    from PIL import ImageFile, WmfImagePlugin

    class Drawer(ImageFile.StubHandler):
        def open(self, im):
            pass

        def load(self, im):
            return pil.new("RGB", im.size, "white")

    monkeypatch.setattr(WmfImagePlugin.WmfStubImageFile, "_handler", Drawer())
    inventory = probe(_word(tmp_path, metafiles.flow_emf()), "DOCX", PictureOcr(ModelOcr(Settings(tmp_path))))
    assert [item["kind"] for item in inventory["items"]] == ["metafile_text", "image_description"]
    with pil.open(io.BytesIO(base64.b64decode(ocr.requests[0]["body"]["messages"][0]["content"][1]["image_url"]["url"].split(",")[1]))) as sent:
        assert max(sent.size) == 2400


def test_the_preview_of_an_equation_object_is_not_mixed_into_the_text(tmp_path):
    body = files.para('<w:r><w:object><v:shape xmlns:v="urn:schemas-microsoft-com:vml"><v:imagedata r:id="rImg"/></v:shape>'
                      '<o:OLEObject xmlns:o="urn:schemas-microsoft-com:office:office" Type="Embed" ProgID="{}"/></w:object></w:r>')
    formula = probe(_word(tmp_path, metafiles.flow_wmf(), "d.wmf", body.replace("{}", "Equation.DSMT4")), "DOCX")
    assert not formula["items"] and any("수식" in note for note in formula["notes"])
    visio = probe(_word(tmp_path, metafiles.flow_wmf(), "d.wmf", body.replace("{}", "Visio.Drawing.15")), "DOCX")
    assert [item["text"] for item in visio["items"]] == ["원료 입고\nLOT-7731"]
