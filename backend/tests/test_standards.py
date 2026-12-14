"""데이터 표준 도구: 붙여 넣은 표 읽기, 사전 검사, 한글명 → 영문 약어, 컬럼명 → 한글 후보, API, 문서 처리와의 경계."""
import ast
import io
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.standards.dictionary import TERM_FIELDS, WORD_FIELDS, build_terms, build_words
from app.standards.naming import COLUMN_FIELDS, NAME_FIELDS, Lexicon, abbreviate_one, interpret_one, mark_duplicates, new_words
from app.standards.table import TableError, read_pasted, read_rows
from app.standards.xlsx import column, sheet_names, workbook
from main import create_app

APP = Path(__file__).resolve().parents[1] / "app"
WORDS = "\n".join([
    "표준단어명\t영문약어명\t영문명\t이음동의어\t금칙어",
    "고객\tCUST\tCustomer\t손님\t",
    "번호\tNO\tNumber\t\t",
    "명\tNM\tName\t\t",
    "사업자\tBIZR\tBusiness Person\t\t",
    "등록\tREG\tRegistration\t\t",
    "사업자등록\tBRN\tBusiness Registration\t\t",
    "주소\tADDR\tAddress\t\t",
    "일자\tDT\tDate\t\t날짜",
    "가입\tJOIN\tJoin\t\t",
    "코드\tCD\tCode\t\t",
    "가\tGA\t\t\t",
    "가나\tGANA\t\t\t",
    "나다\tNADA\t\t\t",
    "다\tDA\t\t\t",
])
TERMS = "용어명\t용어영문약어명\t도메인명\n고객번호\tCUST_NO\t번호V20\n고객명\tCUST_NM\t명V100\n"


def lexicon(words: str = WORDS, terms: str = TERMS) -> Lexicon:
    return Lexicon(build_words(read_pasted(words, WORD_FIELDS))[0], build_terms(read_pasted(terms, TERM_FIELDS))[0] if terms else [])


def abbreviate(*names: str, **options) -> list[dict]:
    lex = lexicon()
    rows = []
    for line, name in enumerate(names, 1):
        row = abbreviate_one(name, lex, **options)
        row["line"] = line
        rows.append(row)
    mark_duplicates(rows)
    return rows


def test_excel_copy_keeps_cells_with_line_breaks_and_tabs_together():
    rows = read_rows('용어명\t설명\r\n고객번호\t"고객을 가르는\n번호"\r\n주소\t"탭\t""포함"""\r\n\r\n')
    assert rows == [["용어명", "설명"], ["고객번호", "고객을 가르는\n번호"], ["주소", '탭\t"포함"']]


def test_one_name_per_line_has_no_header_and_keeps_blank_lines_for_paste_back():
    pasted = read_pasted("고객번호\n\n고객명\n", NAME_FIELDS)
    assert not pasted.has_header and pasted.columns == {"name": 0, "given": None}
    assert [(line, row) for line, row in pasted.rows] == [(1, ["고객번호"]), (2, []), (3, ["고객명"])]


def test_header_names_may_change_and_columns_can_be_chosen():
    pasted = read_pasted("NO\t한글 용어명(논리)\t물리명\n1\t고객번호\tCUST_NO\n", NAME_FIELDS)
    assert pasted.has_header and pasted.columns == {"name": 1, "given": 2}
    chosen = read_pasted("가\t나\n고객\tCUST\n", NAME_FIELDS, has_header=True, columns={"name": 1})
    assert chosen.columns == {"name": 1, "given": None} and chosen.cell(chosen.rows[0][1], "name") == "CUST"
    with pytest.raises(TableError):
        read_pasted("가\t나\n", NAME_FIELDS, columns={"name": 5})
    with pytest.raises(TableError):
        read_pasted("가\t나\n", NAME_FIELDS, columns={"name": None})


def test_word_dictionary_reports_its_own_problems():
    words, issues = build_words(read_pasted("\n".join([
        "단어명\t영문약어명\t이음동의어",
        "고객\tCUST\t",
        "고객\tCSTM\t",       # 같은 이름, 다른 약어
        "번호\tNO\t",
        "번호\tNO\t",          # 같은 항목 반복
        "넘버\tNO\t",          # 다른 단어와 약어가 같음
        "명\t\t",              # 빈 약어
        "코드\tC-D\t",         # 형식
        "\tX\t",               # 이름 없음
        "손님\tGUEST\t고객",    # 이음동의어가 표준단어
    ]), WORD_FIELDS))
    assert [word.name for word in words] == ["고객", "번호", "넘버", "명", "코드", "손님"]
    assert {(issue.line, issue.code) for issue in issues} == {
        (3, "duplicate_name"), (5, "repeated"), (6, "shared_abbr"), (7, "missing_abbr"), (8, "abbr_format"), (9, "missing_name"), (10, "alias_is_word")}


def test_fewest_words_win_and_numbers_attach_to_the_previous_abbreviation():
    rows = abbreviate("사업자등록번호", "주소1", "고객 번호", "고객_명")
    assert [row["abbr"] for row in rows] == ["BRN_NO", "ADDR1", "CUST_NO", "CUST_NM"]
    assert [piece["name"] for piece in rows[0]["pieces"]] == ["사업자등록", "번호"]
    assert all(row["codes"] == [] for row in rows)


def test_two_equally_good_splits_go_to_a_person_with_both_options():
    row, = abbreviate("가나다")
    assert "ambiguous" in row["codes"]
    assert sorted(option["abbr"] for option in row["options"]) == ["GANA_DA", "GA_NADA"]


def test_synonyms_and_forbidden_words_become_standard_words_and_say_so():
    synonym, forbidden = abbreviate("손님명", "가입날짜")
    assert (synonym["abbr"], synonym["standard_name"], synonym["codes"]) == ("CUST_NM", "고객명", ["synonym"])
    assert (forbidden["abbr"], forbidden["standard_name"], forbidden["codes"]) == ("JOIN_DT", "가입일자", ["forbidden"])


def test_unknown_words_leave_the_abbreviation_blank_and_name_the_gap():
    row, = abbreviate("고객등급코드")
    assert row["abbr"] == "" and row["codes"] == ["unknown_word"]
    assert [(piece["text"], piece["kind"]) for piece in row["pieces"]] == [("고객", "word"), ("등급", "unknown"), ("코드", "word")]


def test_duplicates_compare_standard_names_not_spelling():
    rows = abbreviate("손님명", "고객명", "고객번호", "고객번호")
    assert all("duplicate" not in row["codes"] for row in rows)
    lex = Lexicon(build_words(read_pasted("단어명\t영문약어명\n고객\tCUST\n번호\tNO\n넘버\tNO\n", WORD_FIELDS))[0])
    rows = [abbreviate_one(name, lex) | {"line": line} for line, name in ((1, "고객번호"), (2, "고객넘버"))]
    mark_duplicates(rows)
    assert [(row["codes"], row["duplicate_of"]) for row in rows] == [(["duplicate"], [2]), (["duplicate"], [1])]


def test_existing_abbreviation_and_length_limit_are_checked():
    given, long = abbreviate("고객번호", "사업자등록번호", max_length=5)
    assert given["given_source"] == "terms" and given["codes"] == ["too_long"]
    assert long["codes"] == ["too_long"]
    differs, = [abbreviate_one("고객명", lexicon(), given="cust_name")]
    assert differs["given"] == "CUST_NAME" and differs["codes"] == ["differs"]


@pytest.mark.parametrize("column, status, names, codes", [
    ("CUST_NO", "term", ["고객번호"], []),
    ("custNo", "term", ["고객번호"], []),
    ("TB_X.CUST_NM", "term", ["고객명"], []),
    ("CUSTNM", "term", ["고객명"], ["joined", "term_differs"]),
    ("ADDR1", "words", ["주소1"], []),
    ("BIZR_REG_NO", "words", ["사업자등록번호"], []),
    ("XX_NO", "partial", ["XX번호"], ["unknown_word"]),
    ("ZZZ", "unknown", [], ["unknown_word"]),
])
def test_column_names_turn_into_korean_candidates(column, status, names, codes):
    row = interpret_one(column, lexicon())
    assert (row["status"], [candidate["name"] for candidate in row["candidates"]], row["codes"]) == (status, names, codes)


def test_a_term_found_by_its_korean_name_shows_when_its_abbreviation_differs():
    row = interpret_one("CUST_NM", lexicon(terms="용어명\t용어영문약어명\n고객명\tCUST_NAME\n"))
    assert (row["status"], row["candidates"][0]["evidence"], row["codes"]) == ("term", "term_name", ["term_differs"])


def test_an_abbreviation_shared_by_two_words_gives_both_candidates():
    lex = Lexicon(build_words(read_pasted("단어명\t영문약어명\n번호\tNO\n넘버\tNO\n고객\tCUST\n", WORD_FIELDS))[0])
    row = interpret_one("CUST_NO", lex)
    assert row["status"] == "ambiguous" and sorted(candidate["name"] for candidate in row["candidates"]) == ["고객넘버", "고객번호"]


def test_unknown_pieces_become_new_word_candidates_by_how_often_they_appear():
    rows = abbreviate("고객등급코드", "고객계약번호", "고객등급", "주소1", "가입경로", "계약등급")
    assert [(item["text"], item["count"], item["names"], item["lines"]) for item in new_words(rows)] == [
        ("등급", 2, ["고객등급코드", "고객등급"], [1, 3]), ("계약", 1, ["고객계약번호"], [2]), ("경로", 1, ["가입경로"], [5]),
        ("계약등급", 1, ["계약등급"], [6])]  # 사전에 없는 말이 이어지면 경계를 알 수 없어 한 후보다


SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _cells(data: bytes, part: str = "xl/worksheets/sheet1.xml") -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = ET.fromstring(archive.read(part))
    return {cell.get("r"): "".join(cell.itertext()) for cell in root.iter(f"{SHEET}c")}


def test_workbook_keeps_text_as_text_and_numbers_as_numbers():
    data = workbook([("약어 결과", ["줄", "한글명", "영문 약어"], [[2, "고객번호", "CUST_NO"], [3, "=SUM(A1)", None], [4, "줄\n바꿈 \x01<&>", "X" * 40000]])])
    cells = _cells(data)
    assert cells["A1"] == "줄" and cells["A2"] == "2" and cells["B3"] == "=SUM(A1)" and "C3" not in cells
    assert cells["B4"] == "줄\n바꿈 <&>" and len(cells["C4"]) == 32_767
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    assert '<c r="A2"><v>2</v></c>' in sheet and "<f>" not in sheet and 'state="frozen"' in sheet and 'autoFilter ref="A1:C4"' in sheet
    assert [column(index) for index in (0, 25, 26, 701, 702)] == ["A", "Z", "AA", "ZZ", "AAA"]
    assert sheet_names(["a/b", "A B", "가" * 40, "가" * 40]) == ["a b", "A B (2)", "가" * 31, "가" * 27 + " (2)"]


def test_workbook_opens_in_openpyxl_like_excel_would():
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.load_workbook(io.BytesIO(workbook([("결과", ["줄", "한글명"], [[2, "고객번호"]]), ("신규 단어 후보", ["후보"], [["등급"]])])))
    assert book.sheetnames == ["결과", "신규 단어 후보"]
    assert [[cell.value for cell in row] for row in book["결과"].iter_rows()] == [["줄", "한글명"], [2, "고객번호"]]
    assert book["결과"].freeze_panes == "A2" and book["결과"]["A1"].font.b


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as instance:
        yield instance


def test_api_previews_saves_and_uses_the_dictionary(publish_standard, client, tmp_path):
    assert client.post("/api/standards/abbreviate", json={"text": "고객번호"}).status_code == 409
    preview = client.post("/api/standards/dictionary/words/preview", json={"text": WORDS}).json()
    assert preview["count"] == 14 and preview["has_header"] and preview["columns"]["abbr"] == 1 and len(preview["sample"]) == 14
    assert not (tmp_path / "standards").exists()
    saved = publish_standard(client, "words", WORDS, "합성 판")
    assert saved["count"] == 14 and saved["fingerprint"] == preview["fingerprint"] and saved["label"] == "합성 판"
    publish_standard(client, "terms", TERMS)
    summary = client.get("/api/standards/dictionary").json()
    assert summary["words"]["fingerprint"] == saved["fingerprint"] and summary["terms"]["count"] == 2
    assert client.get("/api/standards/dictionary/words/entries", params={"q": "cust"}).json()["matched"] == 1

    result = client.post("/api/standards/abbreviate", json={"text": "용어명\n고객번호\n\n손님명\n고객등급"}).json()
    assert [(row["line"], row["abbr"]) for row in result["rows"]] == [(2, "CUST_NO"), (3, ""), (4, "CUST_NM"), (5, "")]
    assert result["counts"] == {"total": 3, "ok": 2, "person": 1, "warn": 0, "synonym": 1, "unknown_word": 1}
    assert result["dictionary"]["words"] == saved["fingerprint"]
    whole = client.post("/api/standards/abbreviate", json={"source": "terms"}).json()
    assert [(row["name"], row["given_source"], row["codes"]) for row in whole["rows"]] == [("고객번호", "input", []), ("고객명", "input", [])]
    columns = client.post("/api/standards/interpret", json={"text": "COLUMN_NAME\nCUST_NO\nZZZ"}).json()
    assert columns["has_header"] and [row["status"] for row in columns["rows"]] == ["term", "unknown"]

    assert [item["text"] for item in result["new_words"]] == ["등급"]
    download = client.post("/api/standards/xlsx", json={"filename": "약어/결과", "sheets": [{"name": "결과", "headers": ["한글명"], "rows": [["고객번호"], [None]]}]})
    assert download.status_code == 200 and download.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert "filename*=UTF-8''%EC%95%BD%EC%96%B4_%EA%B2%B0%EA%B3%BC.xlsx" in download.headers["content-disposition"]
    assert _cells(download.content)["A2"] == "고객번호"
    words_xlsx = client.get("/api/standards/dictionary/words/xlsx")
    assert words_xlsx.status_code == 200 and _cells(words_xlsx.content)["B2"] == "고객"
    assert client.get("/api/standards/dictionary/terms/xlsx").status_code == 200
    assert client.post("/api/standards/xlsx", json={"sheets": []}).status_code == 422

    assert client.post("/api/standards/dictionary/words/proposals", json={"text": "단어명\n", "saved_by": "나", "base": saved["fingerprint"]}).status_code == 422
    assert client.post("/api/standards/abbreviate", json={"text": "가\t나", "columns": {"name": 9}}).status_code == 422
    assert client.get("/api/standards/dictionary/other/entries").status_code == 404
    assert client.get("/api/standards/dictionary").json()["words"]["count"] == 14


def _imports(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
        elif isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)


def test_standards_and_document_processing_do_not_import_each_other():
    standards = sorted((APP / "standards").glob("*.py"))
    assert standards
    shared = {"app.filelock"}  # 운영체제와 상관없는 파일 잠금만 함께 쓴다
    reaching_out = {path.name: [module for module in _imports(path)
                                if module.startswith("app.") and not module.startswith("app.standards") and module not in shared]
                    for path in standards}
    assert all(not modules for modules in reaching_out.values()), reaching_out
    allowed = {APP / "routers" / "standards.py"}
    reaching_in = [str(path.relative_to(APP)) for path in APP.rglob("*.py")
                   if path.parent != APP / "standards" and path not in allowed
                   and any(module == "app.standards" or module.startswith("app.standards.") for module in _imports(path))]
    assert reaching_in == []
    router = [module for module in _imports(APP / "routers" / "standards.py") if module.startswith("app.") and not module.startswith("app.standards")]
    assert router == []
