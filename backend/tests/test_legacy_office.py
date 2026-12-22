"""구형 Office(.doc·.xls·.ppt)를 새 형식 사본으로 바꿔 읽어도 글·병합 표·첨자·숨김 처리가 새 형식 파일과 같다.

시험 파일(tests/legacy)은 합성 문서를 LibreOffice로 97~2003 형식으로 저장한 것이다. 개인 정보나 고객 자료가 없다."""
import io
import re
from pathlib import Path
import struct

from fastapi.testclient import TestClient
import pytest

from app import parse_policy
from app.adapters.base import ParserError
from app.config import Settings
from app.format_readers.doc_binary import LegacyError
from app.legacy_office import modern_copy
from app.parsing import ParseEngine
from app.run_plan import source_dialect
from app.source_text import read_source
from app.verify import verify
from main import create_app
from tests.raw_upload import raw
from tests.synthetic_files import cfb

pytest.importorskip("docling.document_converter")
xlrd = pytest.importorskip("xlrd")
HERE = Path(__file__).parent / "legacy"


class Parsed:
    def __init__(self, markdown, spots, warnings, evidence, source):
        self.markdown, self.spots, self.warnings, self.evidence, self.source = markdown, spots, warnings, evidence, source
        self.lines = [line for line in markdown.split("\n") if line.strip()]
        self.rows = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in self.lines
                     if line.startswith("|") and not re.fullmatch(r"[|\s:-]+", line)]


@pytest.fixture
def parse(tmp_path):
    """콘솔과 같은 순서(사본 → 파서 → 원본 글자 → 자동 대조)로 읽는다."""
    def run(path, options: dict | None = None) -> Parsed:
        path = Path(path)
        fmt = path.suffix[1:].upper()
        settings = Settings(runtime_dir=tmp_path)
        settings.work.mkdir(parents=True, exist_ok=True)
        chosen = {**{policy.key: policy.default for policy in parse_policy.policies_for(fmt)}, **(options or {})}
        out = io.StringIO()
        done = ParseEngine(settings).convert(path, fmt, chosen, chosen, out)
        source = read_source(path, fmt, settings, source_dialect(fmt, done.evidence))
        spots = verify(source, out.getvalue(), [place.model_dump() for place in done.locations], done.parser, fmt, done.evidence)["spots"]
        spots = [spot for spot in spots if spot["kind"] != "image_unread"]  # 그림 글자(OCR)는 이 시험의 대상이 아니다
        return Parsed(out.getvalue(), spots, done.warnings, done.evidence, source)
    return run


@pytest.fixture
def saved(tmp_path):
    def write(name: str, data: bytes) -> Path:
        path = tmp_path / name
        path.write_bytes(data)
        return path
    return write


PLAN = ["HCCF", "ProA-HPLC, SE-HPLC", "0,1,3,5", "17~25"]


def test_word_merged_cells_keep_every_value_on_every_row(parse):
    got = parse(HERE / "plan.doc")
    assert got.rows[0] == ["Step", "Analysis item", "Days", "Temperature(°C)"] and got.rows[1:8] == [PLAN] * 7
    assert got.evidence["read_as"] == "DOCX" and not got.spots


def test_word_scripts_symbols_lists_and_form_fields(parse):
    text = parse(HERE / "plan.doc").markdown
    for part in ("10⁻⁶ mol/L, H₂O", "기호 → 다음", "☒ 적합 ☐ 부적합", "1. 시약 준비", "- 가) 완충액", "2. 측정", "글상자 허용 한도 0.08",
                 "[SOP-QC-0040](https://intranet.example/sop/40)", "25 °C에서 측정", "메모 1(검토자): 근거 확인 필요"):
        assert part in text, part


def test_word_hidden_text_and_tracked_changes_follow_the_settings(parse):
    path = HERE / "plan.doc"
    shown = parse(path)
    assert "추가됨 그대로" in shown.markdown and "숨김 글" not in shown.markdown and "지워짐" not in shown.markdown
    assert "숨김 글보이는 글" in parse(path, {"docx_hidden_text": "include"}).markdown
    before = parse(path, {"docx_changes": "original"})
    assert "추가됨" not in before.markdown and "지워짐" in before.markdown and not before.spots
    assert "근거 확인 필요" not in parse(path, {"docx_comments": "exclude"}).markdown


def test_excel_merges_number_formats_scripts_and_hidden_columns(parse):
    got = parse(HERE / "results.xls")
    assert got.rows[:3] == [["Step", "Days", "농도", "결과", "일자"], ["HCCF", "0,1,3,5", "10⁻⁶ mol/L", "1.500", "2026-03-01"],
                            ["HCCF", "0,1,3,5", "≤ 0.5 EU/mg", "2.500", "2026-03-02"]]
    assert "이전 값" not in got.markdown and any("숨긴 행·열" in line for line in got.warnings) and not got.spots
    assert "이전 값" in parse(HERE / "results.xls", {"xlsx_hidden": "include"}).markdown
    for part in ("결과 추이", "> 셀 메모 D3(검토자): 재시험 값", "LIMS 출력본"):
        assert part in got.markdown, part
    assert got.evidence["read_as"] == "XLSX" and "재시험 값" not in parse(HERE / "results.xls", {"xlsx_comments": "exclude"}).markdown


def test_excel_check_boxes_say_which_answer_is_chosen(parse):
    got = parse(HERE / "checklist.xls")
    answers = {row[0]: row[1] for row in got.rows}
    assert answers["장비 목록이 최신입니까?"] == "☑ Yes ☐ No" and answers["사용 중인 공급사 (복수 선택)"] == "☑ Cisco ☐ Juniper ☑ Other"
    assert not got.spots


def test_slides_keep_titles_levels_scripts_tables_and_notes(parse):
    got = parse(HERE / "slides.ppt")
    for part in ("# 안정성 시험 계획", "- 첫 항목", "    - 둘째 수준", "10⁻⁶ mol/L H₂O", "발표자 메모 0.08"):
        assert part in got.markdown, part
    assert got.rows[1:8] == [PLAN] * 7 and not got.spots and got.evidence["read_as"] == "PPTX"
    assert any("숨긴 슬라이드 3" in line for line in got.warnings)
    assert len(parse(HERE / "slides.ppt", {"pptx_hidden_slides": "include"}).markdown) > len(got.markdown)


HTML = '<html><head><meta charset="utf-8"></head><body><table><tr><th>품목</th><th>농도</th></tr><tr><td rowspan="2">HCCF</td><td>10<sup>-6</sup></td></tr><tr><td>&lt;0.5</td></tr></table></body></html>'
SHEET_XML = ('<?xml version="1.0"?><?mso-application progid="Excel.Sheet"?><Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
             'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="결과"><Table><Row><Cell><Data ss:Type="String">품목</Data></Cell>'
             '<Cell><Data ss:Type="String">값</Data></Cell></Row><Row><Cell ss:MergeDown="1"><Data ss:Type="String">HCCF</Data></Cell><Cell><Data ss:Type="Number">1.5</Data></Cell></Row>'
             '<Row><Cell ss:Index="2"><Data ss:Type="Number">2.5</Data></Cell></Row></Table></Worksheet></Workbook>')


@pytest.mark.parametrize("name, data, read_as, shown, rows", [
    ("export.xls", HTML.encode("utf-8"), "HTML", "HTML", [["품목", "농도"], ["HCCF", "10⁻⁶"], ["HCCF", "<0.5"]]),
    ("export.doc", HTML.encode("utf-8"), "HTML", "HTML", [["품목", "농도"], ["HCCF", "10⁻⁶"], ["HCCF", "<0.5"]]),
    ("tab.xls", "품목\t값\nHCCF\t007\n".encode("cp949"), "CSV", "구분자로 나눈 글", [["품목", "값"], ["HCCF", "007"]]),
    ("sheet.xls", SHEET_XML.encode("utf-8"), "XLSX", "XML 스프레드시트", [["품목", "값"], ["HCCF", "1.5"], ["HCCF", "2.5"]]),
])
def test_files_that_only_carry_an_old_extension_are_read_by_their_real_content(parse, saved, name, data, read_as, shown, rows):
    got = parse(saved(name, data))
    unescaped = [[cell.replace("&lt;", "<").replace("\\<", "<") for cell in row] for row in got.rows]
    assert unescaped == rows and got.evidence["read_as"] == read_as and not got.spots
    assert any(line for line in got.warnings if "실제 내용은" in line and shown in line)


def test_a_new_format_file_with_an_old_extension_is_read_as_the_new_format(parse, saved):
    from tests import edge_case_files as files
    got = parse(saved("renamed.doc", files.docx(files.para(files.run("허용 한도 0.08")))))
    assert "허용 한도 0.08" in got.markdown and got.evidence["read_as"] == "DOCX" and any("Word(DOCX)" in line for line in got.warnings)


def _refused(path: Path, tmp_path: Path) -> ParserError:
    with pytest.raises(ParserError) as caught:
        modern_copy(path, path.suffix[1:].upper(), tmp_path)
    return caught.value


def test_unreadable_old_files_say_why(saved, tmp_path):
    picture = saved("scan.doc", b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    assert _refused(picture, tmp_path).code == "format_mismatch"
    head = bytearray(1500)
    struct.pack_into("<HH", head, 0, 0xA5EC, 0xC1)
    struct.pack_into("<H", head, 10, 0x0100)
    locked = _refused(saved("locked.doc", cfb({"WordDocument": bytes(head).ljust(4096, b"\0"), "0Table": b"\0" * 64})), tmp_path)
    assert locked.code == "encrypted" and "암호" in str(locked)
    struct.pack_into("<HHH", head, 0, 0xA5DC, 0x65, 0)
    struct.pack_into("<H", head, 10, 0)
    assert "이전 판" in str(_refused(saved("word6.doc", cfb({"WordDocument": bytes(head).ljust(4096, b"\0")})), tmp_path))
    broken = (HERE / "results.xls").read_bytes()
    assert _refused(saved("broken.xls", broken[:2600] + b"\xff" * 700 + broken[3300:]), tmp_path).code == "format_unrecognized"


def test_unexpected_reader_errors_become_a_damaged_file_message(saved, tmp_path, monkeypatch):
    def explode(data):
        raise struct.error("unpack requires a buffer of 4 bytes")
    monkeypatch.setattr("app.format_readers.ppt_to_pptx.convert", explode)
    problem = _refused(HERE / "slides.ppt", tmp_path)
    assert problem.code == "format_unrecognized" and "손상" in str(problem) and "unpack" not in str(problem)


def test_a_slide_whose_saved_place_is_lost_is_found_or_reported(tmp_path):
    """자리표에서 슬라이드 하나의 자리가 지워진 파일: 파일 안에 남은 슬라이드를 찾아 쓴다."""
    from app.format_readers.ppt_to_pptx import PptFile
    data = (HERE / "slides.ppt").read_bytes()
    whole = PptFile(data)

    class Lost(PptFile):
        def _places(self, edit):
            places = super()._places(edit)
            slides = [number for number in places if self._atom(places[number], 0x03EE)]
            del places[slides[1]]
            return places
    found = Lost(data)
    assert len(found.slides) == len(whole.slides) and not found.missing_slides


def test_a_missing_style_table_does_not_lose_cell_text():
    from openpyxl import Workbook
    from openpyxl.styles.cell_style import StyleArray
    from app.format_readers.xls_to_xlsx import _Styles, _rich

    class Book:
        xf_list, font_list, colour_map, format_map = [], [], {}, {}
    styles = _Styles(Book, Workbook().active)
    assert styles.get(21) == StyleArray() and _rich(Book, "10-6", [(2, 5)], 0, styles) == "10-6"


def test_the_source_view_shows_the_copy_the_parser_read(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as client:
        ids = {}
        for name in ("results.xls", "plan.doc", "slides.ppt"):
            ids[name] = client.post("/api/live/documents", **raw(name, (HERE / name).read_bytes())).json()["id"]
        view = client.get(f"/api/live/documents/{ids['results.xls']}/source-preview").json()
        shown = str(view)
        assert "시험 결과" in shown and "0,1,3,5" in shown
        for name, folder in (("plan.doc", b"word/document.xml"), ("slides.ppt", b"ppt/presentation.xml")):
            body = client.get(f"/api/live/documents/{ids[name]}/source?view=display").content
            assert body[:2] == b"PK" and folder in body
            assert client.get(f"/api/live/documents/{ids[name]}/source").content == (HERE / name).read_bytes()
