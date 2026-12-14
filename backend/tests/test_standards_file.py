"""데이터 표준에 올린 Excel·CSV 파일: 시트마다 붙여넣기와 같은 글로 바꾸고, 시트 맨 위 제목 줄 아래의 머리글도 찾는다. 값은 모두 합성이다."""
import io
import zipfile

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.standards.dictionary import TERM_FIELDS
from app.standards.naming import NAME_FIELDS
from app.standards.sheet_file import SheetFileError, read_file, read_xlsx
from app.standards.table import read_pasted
from app.standards.xlsx import workbook
from main import create_app

MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
REL = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def hand_made(sheet_xml: str, *, shared: str = "", styles: str = "", second: str | None = None, date1904: bool = False) -> bytes:
    """Excel이 쓰는 모양(공유 문자열·스타일·숨긴 시트)의 최소 통합문서."""
    sheets = '<sheet name="용어" sheetId="1" r:id="rId1"/>' + ('<sheet name="숨김" sheetId="2" state="hidden" r:id="rId2"/>' if second else "")
    rels = ('<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="/xl/worksheets/sheet2.xml"/>')
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        properties = '<workbookPr date1904="1"/>' if date1904 else "<workbookPr/>"
        archive.writestr("xl/workbook.xml", f"<workbook {MAIN} {REL}>{properties}<sheets>{sheets}</sheets></workbook>")
        archive.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>')
        archive.writestr("xl/worksheets/sheet1.xml", f"<worksheet {MAIN}><sheetData>{sheet_xml}</sheetData></worksheet>")
        if second:
            archive.writestr("xl/worksheets/sheet2.xml", f"<worksheet {MAIN}><sheetData>{second}</sheetData></worksheet>")
        if shared:
            archive.writestr("xl/sharedStrings.xml", f"<sst {MAIN}>{shared}</sst>")
        if styles:
            archive.writestr("xl/styles.xml", f"<styleSheet {MAIN}>{styles}</styleSheet>")
    return out.getvalue()


def test_shared_strings_rich_text_numbers_dates_and_gaps_read_like_excel_shows():
    shared = ("<si><t>용어</t></si><si><t>약어</t></si><si><r><t>고객 </t></r><r><t>번호</t></r><rPh><t>읽는 법</t></rPh></si>"
              "<si><t>등록 일자</t></si>")
    styles = ('<numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy&quot;년&quot;mm&quot;월&quot;"/></numFmts>'
              '<cellXfs count="3"><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/></cellXfs>')
    data = hand_made(
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="inlineStr"><is><t>LEN</t></is></c></row>'
        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2" t="str"><f>UPPER("cust_no")</f><v>CUST_NO</v></c><c r="C2"><v>2</v></c></row>'
        '<row r="4"><c r="A4" t="s"><v>3</v></c><c r="C4" s="1"><v>45640</v></c><c r="D4" s="2"><v>45640.5</v></c><c r="E4"><v>0.1</v></c>'
        '<c r="F4" t="b"><v>1</v></c><c r="G4" s="0"/></row>',
        shared=shared, styles=styles)
    [sheet] = read_xlsx(data)
    assert sheet.rows == [["용어", "약어", "LEN", "", "", ""], ["고객 번호", "CUST_NO", "2", "", "", ""], [""] * 6,
                          ["등록 일자", "", "2024-12-14", "2024-12-14 12:00", "0.1", "TRUE"]]


def test_hidden_sheets_are_listed_and_marked_and_1904_dates_count_from_1904():
    data = hand_made('<row r="1"><c r="A1" s="1"><v>0</v></c></row>', styles='<cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs>',
                     second='<row r="1"><c r="A1" t="inlineStr"><is><t>숨긴 시트</t></is></c></row>', date1904=True)
    sheets = read_xlsx(data)
    assert [(sheet.name, sheet.hidden, sheet.rows) for sheet in sheets] == [("용어", False, [["1904-01-01"]]), ("숨김", True, [["숨긴 시트"]])]


def test_cells_with_line_breaks_and_tabs_survive_the_round_trip_through_text():
    data = workbook([("용어 사전", ["용어", "용어 설명"], [["고객 번호", "고객을 식별한다.\n두 번째 줄\t탭"], ["계약 번호", "=1+1"]])])
    [(name, hidden, text)] = read_file("사전.xlsx", data)
    pasted = read_pasted(text, TERM_FIELDS)
    assert (name, hidden) == ("용어 사전", False)
    assert [pasted.cell(row, "description") for _, row in pasted.rows] == ["고객을 식별한다.\n두 번째 줄\t탭", "=1+1"]


def test_csv_in_utf8_or_the_korean_windows_encoding_is_read():
    for encoding in ("utf-8-sig", "cp949"):
        [(name, _, text)] = read_file("단어.csv", "단어명,영문약어명\n고객,CUST\n".encode(encoding))
        assert name == "단어" and text.splitlines()[1] == "고객,CUST"


@pytest.mark.parametrize("filename, data, message", [
    ("old.xls", b"\xd0\xcf\x11\xe0" + b"\0" * 100, "xlsx"),
    ("broken.xlsx", b"PK\x03\x04broken", "손상"),
    ("memo.docx", b"hello", "xlsx·csv"),
])
def test_files_it_cannot_read_say_what_to_do(filename, data, message):
    with pytest.raises(SheetFileError, match=message):
        read_file(filename, data)


def test_xml_declarations_that_could_expand_are_refused():
    data = hand_made('<row r="1"><c r="A1"><v>1</v></c></row>')
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w") as target:
        for item in source.infolist():
            body = source.read(item)
            if item.filename == "xl/workbook.xml":
                body = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>' + body
            target.writestr(item, body)
    with pytest.raises(SheetFileError, match="XML 선언"):
        read_xlsx(out.getvalue())


def test_a_title_row_above_the_header_is_skipped_and_line_numbers_stay_excel_rows():
    pasted = read_pasted("표준 용어 사전\n\nID\t용어\t약어\n1\t고객 번호\tCUST_NO\n", TERM_FIELDS)
    assert pasted.header_line == 3 and pasted.columns["name"] == 1 and pasted.columns["abbr"] == 2
    assert pasted.rows == [(4, ["1", "고객 번호", "CUST_NO"])]


def test_a_single_column_value_that_looks_like_a_header_is_not_taken_as_one():
    pasted = read_pasted("고객번호\n약어\n계약일자\n", NAME_FIELDS)
    assert not pasted.has_header and [line for line, _ in pasted.rows] == [1, 2, 3]


def upload(client, filename: str, data: bytes):
    return client.post("/api/standards/file", params={"filename": filename}, content=data, headers={"Content-Type": "application/octet-stream"})


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as instance:
        yield instance


def test_api_reads_an_uploaded_workbook_into_sheets_and_picks_the_first_visible_one(publish_standard, client):
    data = workbook([("빈 시트", ["a"], []), ("단어", ["단어명", "영문약어명"], [["고객", "CUST"], ["번호", "NO"]])])
    response = upload(client, "표준사전.xlsx", data)
    body = response.json()
    assert response.status_code == 200 and body["filename"] == "표준사전.xlsx"
    assert [(sheet["name"], sheet["lines"]) for sheet in body["sheets"]] == [("빈 시트", 1), ("단어", 3)]
    assert body["selected"] == 0 and body["sheets"][1]["text"] == "단어명\t영문약어명\n고객\tCUST\n번호\tNO\n"
    saved = publish_standard(client, "words", body["sheets"][1]["text"])
    assert saved["count"] == 2
    refused = upload(client, "old.xls", b"\xd0\xcf\x11\xe0" + b"\0" * 10)
    assert refused.status_code == 422 and "xlsx" in refused.json()["detail"]


def test_the_upload_is_the_raw_file_body_not_a_multipart_or_json_transfer(client):
    response = upload(client, "단어 목록.csv", "단어명,영문약어명\n고객,CUST\n".encode("utf-8-sig"))
    assert response.json()["filename"] == "단어 목록.csv" and response.json()["sheets"][0]["lines"] == 2
    assert client.post("/api/standards/file", params={"filename": "단어.csv"}, files={"file": ("단어.csv", b"a,b\n")}).status_code == 415
    assert client.post("/api/standards/file", params={"filename": "단어.csv"}, json={"data": "YSxi"}).status_code == 415
    assert client.post("/api/standards/file", content=b"a,b\n", headers={"Content-Type": "application/octet-stream"}).status_code == 422


def test_an_upload_over_the_size_limit_is_refused_while_reading(client, monkeypatch):
    import app.routers.standards as router
    monkeypatch.setattr(router, "MAX_FILE_BYTES", 10)
    response = upload(client, "큰.csv", b"a,b\n" * 10)
    assert response.status_code == 422 and "너무 큽니다" in response.json()["detail"]


def test_an_xlsx_that_is_not_a_zip_says_it_may_be_locked_and_shows_its_first_bytes(client):
    for header in (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"DRMHEAD\x00"):
        with pytest.raises(SheetFileError, match=f"{header.hex(' ')}.*문서 보안"):
            read_file("표준사전.xlsx", header + b"\0" * 64)
    with pytest.raises(SheetFileError, match="빈 파일"):
        read_file("표준사전.xlsx", b"")
    response = upload(client, "표준사전.xlsx", b"DRMHEAD\x00" * 4)
    assert response.status_code == 422 and "문서 보안(DRM)" in response.json()["detail"]


def test_the_import_folder_lists_table_files_only_and_never_reads_outside_it(tmp_path):
    from app.standards.folder import FolderError, configured, listing, resolve
    root = tmp_path / "가져올 폴더"
    (root / "12월" / "깊이" / "더 깊이").mkdir(parents=True)
    for name in ("용어사전.xlsx", "~$용어사전.xlsx", ".숨김.xlsx", "메모.docx", "12월/단어.csv", "12월/깊이/x.xlsx", "12월/깊이/더 깊이/y.xlsx"):
        (root / name).write_bytes(b"x")
    (tmp_path / "밖.xlsx").write_bytes(b"x")
    files, truncated = listing([root])
    assert [item["path"] for item in files] == ["용어사전.xlsx", "12월/단어.csv", "12월/깊이/x.xlsx"] and not truncated
    assert resolve([root], 0, "12월/단어.csv") == (root / "12월" / "단어.csv").resolve()
    for folder, path in ((0, "../밖.xlsx"), (0, "~$용어사전.xlsx"), (0, "메모.docx"), (0, "없음.xlsx"), (1, "용어사전.xlsx")):
        with pytest.raises(FolderError):
            resolve([root], folder, path)
    assert configured(tmp_path, f" {root} ; ") == [root]
    assert configured(tmp_path, "") == [tmp_path / "standards" / "inbox"]
    assert configured(tmp_path, "", files=tmp_path / "표준") == [tmp_path / "표준", tmp_path / "standards" / "inbox"]


def test_api_lists_the_default_import_folder_and_reads_a_file_from_it(tmp_path, monkeypatch):
    monkeypatch.delenv("DOCOPS_STANDARDS_FOLDERS", raising=False)
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as client:
        listed = client.get("/api/standards/folder").json()
        files, inbox = tmp_path / "standards" / "files", tmp_path / "standards" / "inbox"
        assert listed == {"folders": [{"index": 0, "path": str(files), "exists": True}, {"index": 1, "path": str(inbox), "exists": True}],
                          "files": [], "truncated": False}
        (inbox / "단어사전.xlsx").write_bytes(workbook([("단어", ["단어명", "영문약어명"], [["고객", "CUST"]])]))
        [item] = client.get("/api/standards/folder").json()["files"]
        assert (item["folder"], item["path"], item["name"]) == (1, "단어사전.xlsx", "단어사전.xlsx")
        read = client.post("/api/standards/folder/read", json={"folder": 1, "path": "단어사전.xlsx"}).json()
        assert read["filename"] == "단어사전.xlsx" and read["sheets"][0]["text"] == "단어명\t영문약어명\n고객\tCUST\n"
        assert client.post("/api/standards/folder/read", json={"folder": 0, "path": "../words.json"}).status_code == 404
