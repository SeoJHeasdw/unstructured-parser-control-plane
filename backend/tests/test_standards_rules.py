"""표준 규칙(app/standards/rules.py): 화면에 보이는 규칙마다 근거 시험이 있고, 사전 점검 코드와 원천 매핑 상태가 빠짐없이 설명된다."""
import ast
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.standards import designs, naming, rules, term_check
from app.standards.dictionary import FORMATS, ISSUES, KINDS, TERM_ABBR, read_items
from app.standards.table import read_pasted
from main import create_app

ROOT = Path(__file__).resolve().parents[2]
TESTS = Path(__file__).resolve().parent
URL = "/api/standards"


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as session:
        yield session


def _test_names(file):
    tree = ast.parse((TESTS / file).read_text(encoding="utf-8"))
    return {node.name for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")}


def test_catalog_entries_name_real_tests_and_known_codes():
    ids = [rule.id for rule in rules.RULES]
    assert len(ids) == len(set(ids))
    names = {}
    for rule in rules.RULES:
        assert rule.group in rules.GROUPS and rule.keep in rules.KEEPS, rule.id
        assert rule.title.strip() and rule.meaning.strip() and rule.how.strip(), rule.id
        assert set(rule.issues) <= set(ISSUES) and set(rule.states) <= set(designs.STATES), rule.id
        assert rule.tests or rule.keep == "agree", f"{rule.id}: 규칙을 지키는 시험이 없습니다"
        for ref in rule.tests:
            file, _, name = ref.partition("::")
            if file not in names:
                names[file] = _test_names(file)
            assert name in names[file], f"{rule.id}: {ref} 시험이 없습니다"
    assert {group for group in rules.GROUPS} == {rule.group for rule in rules.RULES}


def test_shared_business_scenarios_are_linked_to_the_catalog():
    refs = {test for rule in rules.RULES for test in rule.tests}
    for file in ("test_shared_governance.py", "test_shared_modeling.py"):
        missing = {f"{file}::{name}" for name in _test_names(file)} - refs
        assert not missing, f"표준 규칙에 연결되지 않은 공유 업무 시험: {sorted(missing)}"


def test_rules_api_covers_every_name_and_term_check_in_its_own_scope(client):
    items = client.get(URL + "/rules").json()["rules"]
    checks = [check for rule in items for check in rule["checks"]]
    assert {(c["scope"], c["code"], c["label"]) for c in checks} == {
        (scope, code, label) for scope, codes in (("이름 변환", naming.CODES), ("용어 점검", term_check.CODES))
        for code, label in codes.items()}
    assert len(checks) == len(naming.CODES) + len(term_check.CODES)
    single = next(rule for rule in items if rule["id"] == "single-syllable")
    assert single["group"] == "이름 규칙" and "단어 경계 확인" in single["how"]
    assert len(single["steps"]) == 4 and any("연속성" in example for example in single["examples"])


def test_domain_match_requires_a_unique_compatible_type_and_length():
    choices = [{"name": "명", "domain": "V10"}, {"name": "명", "domain": "V50"}]
    assert designs.matching_domain(choices, "VARCHAR2(50)") == "명 V50"
    assert not designs.matching_domain(choices, "CHAR(50)")
    assert not designs.matching_domain(choices, "VARCHAR(20)")
    numeric = [{"name": "수", "domain": code} for code in ("N10", "I10")]
    assert not designs.matching_domain(numeric, "NUMBER(10)")


def test_word_cannot_forbid_its_own_name():
    from app.standards import workflow
    from fastapi import HTTPException

    with pytest.raises(HTTPException, match="자기 이름"):
        workflow.check_words([{"name": "표기", "forbidden": ["표 기"]}], {"표기"})


def _issues(kind, text):
    return {issue.code for issue in read_items(kind, read_pasted(text, KINDS[kind][0]))[1]}


def test_every_dictionary_check_can_be_triggered_and_is_explained():
    """새 점검 코드를 더하면 그 코드를 일으키는 입력과, 화면에서 뜻을 설명하는 규칙을 함께 둔다."""
    words = _issues("words", "\n".join([
        "단어명\t영문 약어\t동의어\t유의어\t분류어 여부\tDEL_YN",
        "\tXX\t\t\t\t", "고객\t\t\t\t\t", "주문\tA-B\t\t\t\t", "번호\tNO\t\t\tX\t", "번호\tNUM\t\t\t\t",
        "명\tNM\t\t\t\t", "명\tNM\t\t\t\t", "이름\tNM\t\t\t\t", "설비\tEQUIP\t명\t\t\t", "자산\tAST\t\t없는말\t\tQ",
        "접수\tRCV\t\t등록\t\t", "등록\tREG\t\t\t\t"]))
    domains = _issues("domains", "도메인 그룹\t표준 도메인\t형식\tTYPE\tLENGTH\n코드\t\t\t\t\n코드\t\tX\t\t10\n명\tV10\tC\t\t")
    terms = _issues("terms", "\n".join([
        "용어 ID\t용어\t영문 약어\t원천 매핑 현황\t용어 설명\t시스템\t영문명",
        "T1\t고객 번호\tCUST_NO\tA..B\t고객\t\tCustomer Number", "T2\t주문 번호\tORD_NO\tORD.ORD_NO\t주문\t\tcustomer number",
        "T3\t설비 명\tEQUIP_NM\tMNT.EQ.NM, MNT.HIS.NM\t설비\t", "T3\t설비 명\tEQUIP_NM\tMNT.EQ.NM\t다른 설명\t",
        "T4\t설비 번호\tEQUIP_NO\t\t설비\tMNT", "\t설비 번호\tEQUIP_NO\tMNT.EQ.NO\t\t", "T6\t장비 명\tEQUIP_NM\tMNT.EQ.NM\t장비\t", "T5\t사본 명\tCPY_NM\tVLT.CPY.kind.name\t사본\t"]))
    assert words | domains | terms == set(ISSUES)
    explained = {code for rule in rules.RULES for code in rule.issues}
    assert explained == set(ISSUES), set(ISSUES) - explained


def test_each_mapping_state_follows_its_rule():
    """원천 매핑 상태마다 뜻을 설명한 규칙이 있고, 화면의 이름표가 서버와 같다."""
    base = {"name": "설비 번호", "abbr": "EQUIP_NO", "table": "EQ", "basis": "단어 조합"}
    assert designs.state(base) == "ready"
    assert designs.state({**base, "basis": "원천 매핑 일치"}) == "linked"
    assert designs.state({**base, "reviewed": True}) == "reviewed"
    assert designs.state({**base, "draft": {"name": "x"}}) == "ai"
    assert designs.state({**base, "deleted": "Y"}) == "deleted"
    for missing in ({"name": ""}, {"abbr": ""}, {"abbr": "eq-no"}, {"table": ""}):
        assert designs.state({**base, **missing}) == "missing"
    assert not TERM_ABBR.fullmatch("eq-no")
    explained = {code for rule in rules.RULES for code in rule.states}
    assert explained == set(designs.STATES)
    screen = (ROOT / "frontend/src/standards/designs.ts").read_text(encoding="utf-8")
    labels = dict(re.findall(r"(\w+):'([^']+)'", re.search(r"export const states = \{([^}]*)\}", screen).group(1)))
    assert labels == designs.STATES


def test_rules_api_lists_formats_and_the_current_classifiers_and_domain_groups(publish_standard, client):
    publish_standard(client, "words", "단어명\t영문 약어\t분류어 여부\n설비\tEQUIP\tN\n번호\tNO\tY")
    publish_standard(client, "domains", "도메인 그룹\t표준 도메인\n번호\tV25\n번호\tV10")
    body = client.get(URL + "/rules").json()
    assert body["groups"] == list(rules.GROUPS) and body["issues"] == ISSUES and body["states"] == designs.STATES
    assert [item["code"] for item in body["formats"]] == list(FORMATS)
    assert body["classifiers"] == ["번호"]
    assert body["domain_groups"] == [{"name": "번호", "domains": ["V10", "V25"]}]
    assert next(rule for rule in body["rules"] if rule["id"] == "similar")["examples"] == ["접수 ↔ 등록", "상차 ↔ 적재"]


def test_the_row_templates_have_the_fixed_columns_and_read_back(client):
    from app.standards.sheet_file import read_file
    from app.standards import columns
    for mode in ("add", "remove"):
        response = client.get(URL + "/designs/template", params={"mode": mode})
        assert response.is_success
        sheets = read_file("양식.xlsx", response.content)
        assert sheets[0][0] == "원천 행" and sheets[0][2].splitlines()[0].split("\t") == list(designs.TEMPLATE[mode])
    screen = (ROOT / "frontend/src/standards/DesignImport.tsx").read_text(encoding="utf-8")
    shown = re.search(r"const TEMPLATE = \{add:\[([^\]]*)\], remove:\[([^\]]*)\]\}", screen)
    assert [re.findall(r"'([^']+)'", part) for part in shown.groups()] == [list(designs.TEMPLATE["add"]), list(designs.TEMPLATE["remove"])]
    pasted = read_pasted("\t".join(designs.TEMPLATE["add"]) + "\nMNT\tEQ\tEQNO\tVARCHAR2(20)\t설비 번호\t설비를 구별하는 번호",
                         columns.FIELDS)
    row = pasted.rows[0][1]
    assert [pasted.cell(row, key) for key in ("system", "table", "column", "datatype", "korean", "definition")] == [
        "MNT", "EQ", "EQNO", "VARCHAR2(20)", "설비 번호", "설비를 구별하는 번호"]
