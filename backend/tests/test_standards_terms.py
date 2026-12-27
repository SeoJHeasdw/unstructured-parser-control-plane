"""용어 사전 점검: 거버넌스팀 용어 사전 시트를 그대로 붙여 넣어 단어 사전과 맞춰 보고, 빈 칸만 채운 시트를 돌려준다. 값은 모두 합성이다."""
import io
import xml.etree.ElementTree as ET
import zipfile

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.standards.dictionary import WORD_FIELDS, Term, build_words
from app.standards.naming import Lexicon
from app.standards.table import read_pasted
from app.standards.term_check import CHECK_FIELDS, check, sheet
from main import create_app

WORDS = "\n".join([
    "단어 ID\t단어명\t영문약어명\t영문명\t단어 정의\t이음동의어\t금칙어",
    "W01\t고객\tCUST\tCustomer\t상품을 사는 사람\t손님\t",
    "W02\t번호\tNO\tNumber\t차례를 나타내는 수\t\t",
    "W03\t계약\tCTRT\tContract\t서로 맺는 약속\t\t",
    "W04\t상위\tUP\tUpper\t위쪽\t\t",
    "W05\t참조\tREF\tReference\t살펴 비춤\t\t",
    "W06\t일자\tDT\tDate\t날짜\t\t날짜",
    "W07\t가\tGA\t\t\t\t",
    "W08\t가나\tGANA\t\t\t\t",
    "W09\t나다\tNADA\t\t\t\t",
    "W10\t다\tDA\t\t\t\t",
])
HEADER = "ID\t용어\t단어 조합\tLEN\t유형\t영문명\t약어\t용어 설명\t발생_빈도\t용례_예시\t구성_단어_ID\t구성_단어_정의(단어사전)"


def term_sheet(*rows: str) -> str:
    return "\n".join([HEADER, *rows]) + "\n"


def lexicon() -> Lexicon:
    return Lexicon(build_words(read_pasted(WORDS, WORD_FIELDS))[0])


def run(text: str) -> tuple:
    pasted = read_pasted(text, CHECK_FIELDS)
    return pasted, check(pasted, lexicon())


def by_line(rows: list[dict]) -> dict[int, dict]:
    return {row["line"]: row for row in rows}


def test_the_governance_term_sheet_layout_maps_every_column_without_picking():
    pasted, _ = run(term_sheet("1\t고객 번호\t고객+번호\t2\t\tCustomer Number\tCUST_NO\t설명\t\t\t\t"))
    assert pasted.columns == {"name": 1, "words": 2, "length": 3, "english": 5, "abbr": 6, "description": 7, "id": 0,
                              "word_ids": 10, "word_definitions": 11, "domain": None,
                              "sources": None, "system": None, "schema": None, "table": None, "column": None,
                              "note": None, "deleted": None, "systems": None}


def test_word_dictionary_keeps_ids_and_definitions():
    words, issues = build_words(read_pasted(WORDS, WORD_FIELDS))
    assert (words[0].id, words[0].description) == ("W01", "상품을 사는 사람") and not issues


def test_each_term_is_checked_against_the_word_dictionary():
    _, rows = run(term_sheet(
        "1\t고객 번호\t고객+번호\t2\t\tCustomer Number\tCUST_NO\t\t\t\t\t",
        "2\t상위 계약 참조 번호\t상위+계약+참조+번호\t4\t\tUpper Contract Reference Number\tUP_CTRT_FT_NO\t\t\t\t\t",
        "3\t계약 일자\t계약+일자\t3\t\tContract Day\tCTRT_DT\t\t\t\t\t",
        "4\t손님 등급\t손님+등급\t2\t\t\tCUST_GRD\t\t\t\t\t",
        "5\t계약 참조\t계약+번호\t2\t\t\tCTRT_REF\t\t\t\t\t",
        "6\t계약 날짜\t계약+날짜\t2\t\t\tCTRT_DT\t\t\t\t\t",
        "7\t계약번호\t\t\t\t\t\t\t\t\t\t",
    ))
    rows = by_line(rows)
    assert rows[2]["status"] == "ok" and rows[2]["codes"] == []
    assert rows[3]["codes"] == ["abbr_differs"] and rows[3]["abbr"] == "UP_CTRT_REF_NO"
    assert rows[3]["abbr_diff"] == [{"word": "참조", "given": "FT", "expected": "REF"}]
    assert rows[4]["codes"] == ["length_differs", "english_differs"] and rows[4]["english"] == "Contract Date"
    assert rows[5]["status"] == "person" and rows[5]["codes"] == ["unknown_word", "synonym"]
    assert rows[6]["status"] == "person" and rows[6]["codes"] == ["combo_mismatch"]
    # 금칙어를 표준단어로 바꾸면 3줄과 같은 용어다(약어가 같아도 다른 용어로 보지 않는다).
    assert rows[7]["codes"] == ["forbidden", "duplicate_name"] and rows[7]["words"] == "계약+일자"
    assert rows[8]["codes"] == ["missing_abbr"] and rows[8]["abbr"] == "CTRT_NO" and rows[8]["words"] == "계약+번호"


def test_an_abbreviation_used_by_two_different_terms_is_flagged_on_both():
    _, rows = run(term_sheet(
        "1\t고객 번호\t고객+번호\t2\t\t\tCUST_NO\t\t\t\t\t",
        "2\t고객 일자\t고객+일자\t2\t\t\tCUST_NO\t\t\t\t\t",
        "3\t손님 번호\t손님+번호\t2\t\t\tCUST_NO\t\t\t\t\t",
    ))
    assert [row["codes"] for row in rows] == [["duplicate_abbr"], ["abbr_differs", "duplicate_abbr"], ["synonym", "duplicate_name", "duplicate_abbr"]]
    assert rows[0]["notes"] == ["약어 CUST_NO가 3줄과 같음"]


REGISTERED = [Term("고객번호", "CUST_NO", id="T1"), Term("계약 일자", "CTRT_DT", id="T2")]


def check_registered(*rows: str) -> list[dict]:
    words = build_words(read_pasted(WORDS, WORD_FIELDS))[0]
    return check(read_pasted(term_sheet(*rows), CHECK_FIELDS), Lexicon(words, REGISTERED))


def test_a_requested_term_that_is_already_registered_is_flagged():
    rows = check_registered(
        "R1\t고객 번호\t\t\t\t\tCUST_NO\t\t\t\t\t",
        "R2\t계약 날짜\t\t\t\t\t\t\t\t\t\t",
        "\t계약 일자\t\t\t\t\tCTRT_DT\t\t\t\t\t",
    )
    assert rows[0]["codes"] == ["registered_name"] and rows[0]["status"] == "warn"
    assert rows[0]["notes"] == ["승인된 용어 사전에 있음: 고객번호 (약어 CUST_NO)"]
    assert "registered_name" in rows[1]["codes"] and "registered_name" in rows[2]["codes"]
    assert not any("registered_abbr" in row["codes"] for row in rows)


def test_an_abbreviation_owned_by_another_registered_term_is_flagged():
    rows = check_registered(
        "R1\t고객 일자\t\t\t\t\tCUST_NO\t\t\t\t\t",
        "R2\t계약 번호\t\t\t\t\tCTRT_NO\t\t\t\t\t",
    )
    assert rows[0]["codes"] == ["abbr_differs", "registered_abbr"]
    assert rows[0]["notes"][-1] == "약어 CUST_NO는 승인된 용어 고객번호가 씀"
    assert rows[1]["codes"] == []


def test_checking_the_registered_dictionary_sheet_again_does_not_flag_itself():
    rows = check_registered("T1\t고객 번호\t\t\t\t\tCUST_NO\t\t\t\t\t", "T2\t계약 일자\t\t\t\t\tCTRT_DT\t\t\t\t\t")
    assert [row["codes"] for row in rows] == [[], []]


def test_only_blank_cells_are_filled_and_what_was_given_stays():
    _, rows = run(term_sheet(
        "1\t계약 일자\t계약+일자\t3\t\t\tCTRT_DT\t\t\t\tW99\t",
        "2\t계약번호\t\t\t\t\t\t\t\t\t\t",
    ))
    rows = by_line(rows)
    assert rows[2]["fill"] == {"word_definitions": "계약: 서로 맺는 약속\n일자: 날짜"}
    assert rows[3]["fill"] == {"words": "계약+번호", "length": 2, "word_ids": "W03+W02", "word_definitions": "계약: 서로 맺는 약속\n번호: 차례를 나타내는 수"}


def test_a_doubtful_split_is_never_filled():
    _, rows = run(term_sheet("1\t가나다\t\t\t\t\t\t\t\t\t\t", "2\t고객 등급\t\t\t\t\t\t\t\t\t\t"))
    rows = by_line(rows)
    assert "ambiguous" in rows[2]["codes"] and rows[2]["fill"] == {} and "가+나다 / 가나+다" in rows[2]["notes"][0]
    assert "unknown_word" in rows[3]["codes"] and rows[3]["fill"] == {}


def test_result_sheet_is_the_pasted_sheet_with_blanks_filled_and_check_columns_added():
    pasted, rows = run(term_sheet(
        '1\t계약 일자\t계약+일자\t3\t\t\tCTRT_DT\t"계약한 날이다.\n두 줄 설명"\t\t\tW99\t',
        "",
        "2\t계약번호\t\t\t\t\t\t\t\t\t\t",
    ))
    headers, values = sheet(pasted, rows)
    assert headers == HEADER.split("\t") + ["점검 상태", "점검 내용", "사전으로 만든 약어", "사전으로 만든 영문명"]
    assert values[0][:12] == [1, "계약 일자", "계약+일자", 3, "", "", "CTRT_DT", "계약한 날이다.\n두 줄 설명", "", "", "W99", "계약: 서로 맺는 약속\n일자: 날짜"]
    assert values[0][12:] == ["주의", "LEN 3 ≠ 단어 2개", "CTRT_DT", "Contract Date"]
    assert values[1] == [""] * 12 + ["", "", "", ""]
    assert values[2][:4] == [2, "계약번호", "계약+번호", 2] and values[2][10] == "W03+W02" and values[2][12] == "주의"


def test_fill_columns_missing_from_the_sheet_are_added_at_the_end():
    pasted, rows = run("용어\t약어\n계약 번호\tCTRT_NO\n")
    headers, values = sheet(pasted, rows)
    assert headers[:2] == ["용어", "약어"] and headers[2:6] == ["단어 조합", "단어 수(LEN)", "구성 단어 ID", "구성 단어 정의"]
    assert values[0][:6] == ["계약 번호", "CTRT_NO", "계약+번호", 2, "W03+W02", "계약: 서로 맺는 약속\n번호: 차례를 나타내는 수"]


SHEET = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _cells(data: bytes, part: str) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = ET.fromstring(archive.read(part))
    return {cell.get("r"): "".join(cell.itertext()) for cell in root.iter(f"{SHEET}c")}


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as instance:
        yield instance


def test_api_checks_a_pasted_term_sheet_and_returns_the_filled_workbook(publish_standard, client):
    text = term_sheet("1\t고객 등급\t고객+등급\t2\t\t\tCUST_GRD\t\t\t\t\t", "2\t계약번호\t\t\t\t\t\t\t\t\t\t")
    assert client.post("/api/standards/terms/check", json={"text": text}).status_code == 409
    publish_standard(client, "words", WORDS)
    result = client.post("/api/standards/terms/check", json={"text": text}).json()
    assert result["columns"]["word_definitions"] == 11 and [row["status"] for row in result["rows"]] == ["person", "warn"]
    assert result["counts"]["filled"] == 1 and [item["text"] for item in result["new_words"]] == ["등급"]
    download = client.post("/api/standards/terms/check/xlsx", json={"text": text, "filename": "용어점검.xlsx"})
    assert download.status_code == 200 and "filename*=UTF-8''%EC%9A%A9%EC%96%B4%EC%A0%90%EA%B2%80.xlsx" in download.headers["content-disposition"]
    first, second = _cells(download.content, "xl/worksheets/sheet1.xml"), _cells(download.content, "xl/worksheets/sheet2.xml")
    assert first["B2"] == "고객 등급" and first["M1"] == "점검 상태" and first["M2"] == "확인 필요" and first["C3"] == "계약+번호"
    assert second["A1"] == "사전에 없는 말" and second["A2"] == "등급"
