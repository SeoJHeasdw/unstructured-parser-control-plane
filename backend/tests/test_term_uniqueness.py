"""용어명과 영문 약어는 각각 하나뿐이고, 한 용어에 여러 원천을 잇되 원천 컬럼 하나는 한 용어에만 잇는다."""
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from app.standards.dictionary import exceeds
from app.standards.xlsx import workbook
from tests.test_shared_governance import client, review
from tests.test_standards_governance import ROOT, KEY, entries, propose, decide
from tests.test_shared_modeling import master, request

HEADER = "용어 ID\t용어\t영문명\t영문 약어\t원천 매핑 현황\t용어 설명\t도메인\n"
FIRST = "T1\t고객 번호\tCustomer Number\tCUST_NO\tCRM.A.C\t식별 번호\t번호 V10"
OTHER = "T2\t주문 번호\tOrder Number\tORD_NO\tCRM.B.C\t식별 번호\t번호 V10"


def check_file(client, *rows):
    data = workbook([("용어", HEADER.strip().split("\t"), [r.split("\t") for r in rows])])
    uploaded = client.post(ROOT + "/file?filename=terms.xlsx", content=data, headers={"content-type": "application/octet-stream"})
    text = uploaded.json()["sheets"][0]["text"]
    return text, client.post(ROOT + "/dictionary/terms/preview", json={"text": text}).json()


@pytest.mark.parametrize("second,label", [
    (OTHER.replace("주문 번호", "고객번호"), "영문명"),
    (FIRST.replace("CRM.A.C", "CRM.B.C").replace("식별 번호", "등급을 매기는 번호"), "용어 설명"),
    (FIRST.replace("CRM.A.C", "CRM.B.C").replace("V10", "V20"), "도메인"),
    (FIRST.replace("CRM.A.C", "CRM.B.C").replace("CUST_NO", "CUST_ID"), "영문 약어"),
    (OTHER.replace("ORD_NO", "cust_no"), "영문 약어"),
    (OTHER.replace("CRM.B.C", "CRM.A.C"), "원천"),
    (OTHER.replace("CRM.B.C", "crm.b.c, crm.a.c"), "원천"),
])
def test_workbook_rejects_one_term_with_two_meanings_and_one_source_with_two_terms(client, second, label):
    text, result = check_file(client, FIRST, second)
    assert label in (result["blocking_error"] or "")
    for mode in ("merge", "replace"):
        error = propose(client, "terms", mode=mode, text=text)
        assert error.status_code in (409, 422) and label in error.json()["detail"]
    assert not client.get(ROOT + "/batches").json()


def test_workbook_joins_rows_and_cells_of_one_term(client):
    """원천마다 줄을 나눠 적어도, 한 칸에 쉼표로 적어도 용어 한 건이 된다. 빈칸은 다른 줄의 값으로 채운다."""
    rows = [FIRST.replace("식별 번호", ""), FIRST.replace("T1", "T0009").replace("CRM.A.C", "CRM.B.C, CRM.D.C").replace("고객 번호", "고객번호").replace("번호 V10", "V10"), OTHER.replace("CRM.B.C", "CRM.E.C")]
    text, result = check_file(client, *rows)
    assert result["blocking_error"] is None and result["count"] == 2 and result["issue_counts"]["joined_term"] == 1
    decide(client, propose(client, "terms", text=text).json())
    first, _ = entries(client, "terms")
    assert (first["name"], first["description"]) == ("고객 번호", "식별 번호")
    assert [source["table"] for source in first["sources"]] == ["A", "B", "D"]


def test_import_adds_sources_to_an_approved_term_and_replace_follows_the_file(client, publish_standard):
    publish_standard(client, "terms", HEADER + FIRST + "\n" + OTHER)
    decide(client, propose(client, "terms", text="용어\t원천 매핑 현황\n고객번호\tCRM.X.C").json())
    assert [source["table"] for source in entries(client, "terms")[0]["sources"]] == ["A", "X"]
    same = propose(client, "terms", text="용어\t원천 매핑 현황\n고객 번호\tCRM.X.C, CRM.A.C")
    assert same.status_code == 422 and "달라진 항목이 없습니다" in same.json()["detail"]
    changed = propose(client, "terms", text="용어\t원천 매핑 현황\t용어 설명\n고객 번호\tCRM.Y.C\t고객 등급").json()
    [change] = client.get(ROOT + "/changes", params={"batch": changed["batch"]}).json()["items"]
    assert any("용어 설명도 바뀜" in note for note in change["warnings"])
    decide(client, changed, "rejected")
    only = propose(client, "terms", mode="replace", text="용어\t영문명\t영문 약어\t원천 매핑 현황\n고객 번호\tCustomer Number\tCUST_NO\tCRM.X.C\n주문 번호\tOrder Number\tORD_NO\tCRM.A.C").json()
    decide(client, only)
    assert [[source["table"] for source in term["sources"]] for term in entries(client, "terms")] == [["X"], ["A"]]


def test_names_and_sources_are_reserved_while_pending_and_after_approval(client):
    first = propose(client, "terms", text=HEADER + FIRST).json()
    for state in ("승인 대기", "승인"):
        for change, label in ((("주문 번호", "고객번호"), "용어명 중복"), (("ORD_NO", "cust_no"), "영문 약어 중복"), (("CRM.B.C", "crm.a.c"), "원천 중복")):
            error = propose(client, "terms", mode="add", text=HEADER + OTHER.replace(*change))
            assert error.status_code == 409 and label in error.json()["detail"] and state in error.json()["detail"]
        if state == "승인 대기":
            decide(client, first)
    decide(client, propose(client, "terms", text=HEADER + OTHER).json())
    assert len(entries(client, "terms")) == 2


def test_same_english_is_allowed_with_a_caution(client):
    label = "영문명이"
    decide(client, propose(client, "terms", text=HEADER + FIRST).json())
    text = HEADER + OTHER.replace("Order Number", "CUSTOMER number")
    base = client.get(ROOT + "/dictionary").json()["terms"]["fingerprint"]
    check = client.post(ROOT + "/dictionary/terms/check", json={"text": text, "base": base}).json()
    assert check["conflict"] == "" and label in check["notice"] and "고객 번호" in check["notice"]
    receipt = propose(client, "terms", mode="add", text=text).json()
    [item] = client.get(ROOT + "/changes", params={"batch": receipt["batch"]}).json()["items"]
    assert sum(label in note for note in item["warnings"]) == 1
    decide(client, receipt)
    later = propose(client, "terms", mode="cells", edits=[{"line": 3, "values": {"description": "새 설명"}}]).json()
    [item] = client.get(ROOT + "/changes", params={"batch": later["batch"]}).json()["items"]
    assert not any(label in note for note in item["warnings"])


def test_edit_correction_and_restore_follow_the_same_rule(client, publish_standard):
    publish_standard(client, "terms", HEADER + FIRST + "\n" + OTHER + "\nT3\t매출\nT4\t수량")
    for values in ({"name": "고객번호"}, {"abbr": "CUST_NO"}, {"sources": "CRM.B.C, CRM.A.C"}):
        assert propose(client, "terms", mode="cells", edits=[{"line": 3, "values": values}]).status_code == 409
    receipt = propose(client, "terms", mode="cells", edits=[{"line": 3, "values": {"description": "주문 식별용"}}]).json()
    change = client.get(ROOT + f"/batches/{receipt['batch']}/pending").json()[0]["id"]
    body = {"batch": receipt["batch"], "ids": [change], "corrections": {str(change): {"name": "고객 번호"}}}
    for patch in ({"name": "고객 번호"}, {"abbr": "CUST_NO"}):
        assert client.post(ROOT + "/review/impact", json={**body, "corrections": {str(change): patch}}).status_code == 409
    corrected = client.post(ROOT + "/review/impact", json={**body, "corrections": {str(change): {"english": "Customer Number"}}}).json()["corrected"][str(change)]
    assert any("영문명이" in note for note in corrected["warnings"])
    decide(client, receipt)
    decide(client, propose(client, "terms", mode="delete", original="고객 번호").json())
    decide(client, propose(client, "terms", mode="cells", edits=[{"line": 3, "values": {"sources": "CRM.B.C, CRM.A.C"}}]).json())
    error = client.post(ROOT + "/dictionary/terms/restore", headers=KEY, json={"reviewer": "관리", "lines": [2]})
    assert error.status_code == 409 and "원천 중복" in error.json()["detail"]
    assert len(entries(client, "terms")) == 3


def test_terms_that_already_overlap_can_still_be_edited_and_cascaded(client, publish_standard):
    """예전에 같은 이름이나 같은 원천으로 승인된 용어가 있어도 다른 칸의 수정과 단어 변경을 막지 않는다."""
    publish_standard(client, "words", "단어\t영문명\t약어\n고객\tCustomer\tCU\n번호\tNumber\tNO")
    publish_standard(client, "terms", "용어\t영문명\t약어\t원천 매핑 현황\n고객 번호\tCustomer Number\tCU_NO\tCRM.A.C\n주문 번호\tOrder Number\tORD_NO\tCRM.B.C")
    with client.app.state.standards.session(write=True) as db:
        data = json.loads(db.execute("SELECT payload FROM published WHERE kind='terms'").fetchone()[0])
        data["entries"][1].update(name="고객 번호", english="Customer Number", abbr="CU_NO")
        data["entries"][1]["sources"].append(data["entries"][0]["sources"][0])
        db.execute("UPDATE published SET payload=?,revision='overlap' WHERE kind='terms'", (json.dumps(data, ensure_ascii=False),))
    decide(client, propose(client, "terms", mode="cells", edits=[{"line": 2, "values": {"description": "고침"}}]).json())
    decide(client, propose(client, "words", mode="cells", edits=[{"line": 2, "values": {"abbr": "CUST", "name": "거래처"}}]).json())
    assert [(term["name"], term["abbr"], term["description"]) for term in entries(client, "terms")] == [
        ("거래처 번호", "CUST_NO", "고침"), ("거래처 번호", "CUST_NO", "")]
    assert propose(client, "terms", mode="add", text="용어\n거래처번호").status_code == 409


def test_word_change_that_makes_two_abbreviations_alike_is_blocked(client, publish_standard):
    publish_standard(client, "words", "단어\t영문명\t약어\n고객\tCustomer\tCU\n번호\tNumber\tNO")
    publish_standard(client, "terms", "용어\t영문명\t약어\n고객 번호\tCustomer Number\tCU_NO\n주문 번호\tOrder Number\tORD_NO")
    english = propose(client, "words", mode="cells", edits=[{"line": 2, "values": {"english": "Order"}}]).json()
    impact = client.post(ROOT + "/review/impact", json={"batch": english["batch"], "all_pending": 1}).json()
    assert impact["cautions"] == ["‘고객 번호’ 영문명이 다른 용어와 같음 · Order Number · 주문 번호"]
    decide(client, english, "rejected")
    receipt = propose(client, "words", mode="cells", edits=[{"line": 2, "values": {"abbr": "ORD"}}]).json()
    blocked = client.post(ROOT + "/review/impact", json={"batch": receipt["batch"], "all_pending": 1})
    assert blocked.status_code == 409 and "영문 약어 중복" in blocked.json()["detail"]
    assert review(client, receipt).status_code == 409
    assert entries(client, "terms")[0]["abbr"] == "CU_NO"


def test_master_joins_rows_of_one_term_and_holds_only_rows_that_differ(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n고객\tCU\n주문\tORD\n번호\tNO")
    d = master(client, "OPS\t\tA\tC\t고객 번호\nOPS\t\tB\tC\t고객 번호\nOPS\t\tC\tC\t주문 번호\nOPS\t\tD\tC\t주문 번호\nOPS\t\tE\tC\t고객 번호")
    rows = client.get(f"{ROOT}/designs/{d}").json()["rows"]
    texts = {1: "고객을 구별하는 번호", 3: "주문을 구별하는 번호", 4: "주문 줄의 번호"}
    client.patch(f"{ROOT}/designs/{d}", json={"edits": [{"line": n, "version": rows[n - 1]["version"], "values": {"definition": text}} for n, text in texts.items()]}).raise_for_status()
    body = request(client, d, 1, 2, 3, 4)
    url = f"{ROOT}/designs/{d}/requests"
    check = client.post(url + "/check", json=body).json()
    assert check["held_lines"] == [3, 4] and (check["ready"], check["terms"]) == (2, 1)
    assert "용어 설명 값이 다릅니다" in check["conflicts"][0]["message"] and check["conflicts"][0]["fields"][0]["total"] == 2
    assert client.post(url, json=body).status_code == 409
    decide(client, client.post(url, json={**body, "held": 2, "held_lines": [3, 4]}).json())
    [term] = entries(client, "terms")
    assert (term["abbr"], term["description"], len(term["sources"])) == ("CU_NO", "고객을 구별하는 번호", 2)
    row = client.get(f"{ROOT}/designs/{d}").json()["rows"][4]
    client.patch(f"{ROOT}/designs/{d}", json={"edits": [{"line": 5, "version": row["version"], "values": {"definition": "고객 등급의 번호"}}]}).raise_for_status()
    error = client.post(url, json=request(client, d, 5))
    assert error.status_code == 409 and "승인된 ‘고객 번호’ 용어와 용어 설명(승인 ‘고객을 구별하는 번호’ · 이 행 ‘고객 등급의 번호’) 값이 다릅니다" in error.json()["detail"]
    client.post(f"{ROOT}/designs/{d}/rows?apply=true", json={"text": "시스템\t테이블\t컬럼\t기존 한글명\nOPS\tF\tC\t고객 번호"}).raise_for_status()
    check = client.post(url + "/check", json=request(client, d, 5, 6)).json()
    assert check["held_lines"] == [5] and (check["ready"], check["terms"]) == (1, 1)
    row = client.get(f"{ROOT}/designs/{d}").json()["rows"][4]
    client.patch(f"{ROOT}/designs/{d}", json={"edits": [{"line": 5, "version": row["version"], "values": {"definition": "고객을 구별하는 번호"}}]}).raise_for_status()
    decide(client, client.post(url, json=request(client, d, 5)).json())
    assert len(entries(client, "terms")[0]["sources"]) == 3


def test_master_holds_rows_whose_abbreviation_belongs_to_another_term(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n고객\tCU\n주문\tORD\n번호\tNO")
    publish_standard(client, "terms", "용어\t영문 약어\t원천 매핑 현황\n고객 번호\tCU_NO\tOPS.Z.C")
    d = master(client, "OPS\t\tA\tC\t주문 번호\nOPS\t\tB\tC\t고객 번호\nOPS\t\tC\tC\t주문\nOPS\t\tD\tC\t고객")
    rows = client.get(f"{ROOT}/designs/{d}").json()["rows"]
    client.patch(f"{ROOT}/designs/{d}", json={"edits": [{"line": n, "version": rows[n - 1]["version"], "values": {"abbr": abbr}}
                                                       for n, abbr in ((1, "cu_no"), (3, "SAME"), (4, "SAME"))]}).raise_for_status()
    check = client.post(f"{ROOT}/designs/{d}/requests/check", json=request(client, d, 1, 2, 3, 4)).json()
    assert check["held_lines"] == [1, 3, 4] and check["ready"] == 1
    assert all("영문 약어 중복" in item["message"] for item in check["conflicts"])


@pytest.mark.parametrize("kind,prefix,label", [("terms", "T", "용어"), ("words", "W", "단어")])
def test_stable_ids_assigned_on_approval_and_sync(client, kind, prefix, label):
    text = f"{label} ID\t{label}\t약어\n" + "\n".join(
        f"{given}\t항목{i}\tN{i}" for i, given in enumerate(["",prefix+"0007","  ",prefix+"0007","BAD",prefix+"0002", prefix+"0000"]))
    receipt = propose(client, kind, text=text).json()
    assert receipt["count"] == 7
    decide(client, receipt)
    expected = [prefix + f"{n:04d}" for n in (8, 7, 9, 10, 11, 2, 12)]
    assert [r["id"] for r in entries(client, kind)] == expected
    decide(client, propose(client, kind, mode="delete", original="항목6").json())
    a, b = [propose(client, kind, mode="add", text=f"{label}\t약어\n추가{i}\tA{i}").json() for i in (1, 2)]
    decide(client, b)
    decide(client, a)
    client.post(ROOT + "/dictionary/sync").raise_for_status()
    assert [r["id"] for r in entries(client, kind)] == expected[:-1] + [prefix+"0013", prefix+"0014"]
    assert entries(client, kind, deleted="only")[0]["id"] == expected[-1]
    assert client.post(ROOT + f"/dictionary/{kind}/restore", headers=KEY, json={"reviewer": "관리", "lines": [8]}).is_success
    assert [r["id"] for r in entries(client, kind)][:7] == expected


def test_existing_term_ids_repaired_even_when_repeated(client, publish_standard):
    publish_standard(client, "terms", "용어\n가항목\n나항목\n다항목\n라항목")
    with client.app.state.standards.session(write=True) as db:
        data = json.loads(db.execute("SELECT payload FROM published WHERE kind='terms'").fetchone()[0])
        for entry, given in zip(data["entries"], ["T0062", "T0062", " ", "T123"]):
            entry["id"] = given
        db.execute("UPDATE published SET revision='old',payload=? WHERE kind='terms'", (json.dumps(data),))
    for _ in range(2):
        client.post(ROOT + "/dictionary/sync").raise_for_status()
        assert [r["id"] for r in entries(client, "terms")] == ["T0062", "T0063", "T0064", "T0065"]


def test_mixed_5000_terms_renumbered_once_on_approval(client):
    lines = [[f"T{i:04d}" if i % 2 == 0 else "", f"식별 번호{i}", f"Identifier {i}", f"ID_{i}"] for i in range(1, 5001)]
    data = workbook([("용어", ["용어 ID", "용어", "영문명", "영문 약어"], lines)])
    response = client.post(ROOT + "/file?filename=terms.xlsx", content=data, headers={"content-type": "application/octet-stream"})
    text = response.json()["sheets"][0]["text"]
    preview = client.post(ROOT + "/dictionary/terms/preview", json={"text": text}).json()
    assert preview["count"] == 5000 and not preview["blocking_error"]
    batch = propose(client, "terms", text=text).json()
    assert batch["count"] == 5000
    decide(client, batch)
    ids = [term.id for term in client.app.state.standards.items("terms")]
    assert len(set(ids)) == 5000
    assert ids[::2] == [f"T{i:04d}" for i in range(5001, 7501)]
    assert ids[1::2] == [f"T{i:04d}" for i in range(2, 5001, 2)]


def test_partial_approval_reserves_imported_ids_and_checks_limit(client):
    batch = propose(client, "terms", text="용어 ID\t용어\n\t상품\nT9998\t가격").json()
    pending = client.get(ROOT + f"/batches/{batch['batch']}/pending").json()
    for row in sorted(pending, key=lambda r: r["name"] != "상품"):
        review(client, batch, ids=[row["id"]]).raise_for_status()
    before = entries(client, "terms")
    assert {row["name"]: row["id"] for row in before} == {"상품": "T9999", "가격": "T9998"}
    other = propose(client, "terms", text="용어\n수량").json()
    assert review(client, other).status_code == 409
    assert entries(client, "terms") == before


def test_sync_refreshes_word_ids_in_open_term_checker(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n고객\tCU\n번호\tNO")
    store = client.app.state.standards
    with store.session(write=True) as db:
        data = json.loads(db.execute("SELECT payload FROM published WHERE kind='words'").fetchone()[0])
        for entry in data["entries"]:
            entry["id"] = ""
        db.execute("UPDATE published SET revision='no_ids',payload=? WHERE kind='words'", (json.dumps(data),))

    def ids():
        return client.post(ROOT + "/terms/check", json={"text": "용어\t단어 조합\n고객 번호\t고객+번호"}).json()["rows"][0]["word_ids"]

    assert ids() == ""
    client.post(ROOT + "/dictionary/sync").raise_for_status()
    assert ids() == "W0001+W0002"


def test_concurrent_imports_with_same_id_keep_both_terms_and_approval_history(client):
    first = propose(client, "terms", text=HEADER + FIRST.replace("T1", "T0011")).json()
    second = propose(client, "terms", text=HEADER + OTHER.replace("T2", "T0011")).json()
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda batch: review(client, batch), (first, second)))
    assert all(r.is_success for r in results)
    approved = {r["name"]: r["id"] for r in entries(client, "terms")}
    assert set(approved.values()) == {"T0011", "T0012"}
    history = client.get(ROOT + "/changes?kind=terms&status=history").json()["items"]
    assert {r["name"]: r["after"]["id"] for r in history} == approved


def test_term_check_finds_english_only_conflicts_and_excludes_own_row(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n번호\tNO")
    base = publish_standard(client, "terms", HEADER + FIRST)["fingerprint"]
    raw = HEADER + OTHER.replace("Order Number", "CUSTOMERNUMBER")
    check = client.post(ROOT + "/dictionary/terms/check", json={"text": raw, "base": base}).json()
    assert check["conflict"] == "" and "영문명이" in check["notice"]
    assert not client.post(ROOT + "/dictionary/terms/check", json={"base": base, "original_line": 2, "text": HEADER + FIRST}).json()["conflict"]
    rows = client.post(ROOT + "/terms/check", json={"text": raw + "\nT3\t매출 번호\tCustomer Number\tSALE_NO"}).json()["rows"]
    assert all({"duplicate_english", "registered_english"} <= set(r["codes"]) for r in rows)


def test_type_length_is_compared_only_when_both_are_known():
    fits = [("VARCHAR(10)", "V10"), ("VARCHAR2(8 BYTE)", "V10"), ("CHAR(20)", "V"), ("VARCHAR(20)", "N10"), ("DATE", "V8"), ("", "V10"), ("NUMBER(10,2)", "N(12,2)"), ("NUMBER(20)", "I10")]
    longer = [("VARCHAR(20)", "V10"), ("VARCHAR2(20 CHAR)", "번호 V10"), ("VARCHAR(40)", "IDV32"), ("CHAR(11)", "C10"), ("NUMBER(12)", "N(12,2)"), ("DECIMAL(12,3)", "N(12,2)")]
    for expected, pairs in ((False, fits), (True, longer)):
        for datatype, domain in pairs:
            assert exceeds(datatype, domain) is expected, (datatype, domain)


COLUMNS = "시스템\t테이블\t컬럼\t자료형\t기존 한글명\n"


@pytest.fixture
def lengths(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\t분류어 여부\n고객\tCU\tN\n주문\tORD\tN\n번호\tNO\tY")
    publish_standard(client, "domains", "분류어\t표준도메인\n번호\tV10")
    publish_standard(client, "terms", "용어\t영문 약어\t도메인\t원천 매핑 현황\n고객 번호\tCU_NO\t번호 V10\tCRM.A.C")
    design = client.get(ROOT + "/designs/master").json()["design"]
    client.post(f"{ROOT}/designs/{design}/rows?apply=true", json={"text": COLUMNS + "\n".join([
        "CRM\tA\tC\tVARCHAR(10)\t고객 번호", "ERP\tB\tC\tVARCHAR(8)\t고객 번호", "WMS\tC\tC\tVARCHAR(20)\t고객 번호",
        "ERP\tD\tC\tVARCHAR(10)\t주문 번호", "WMS\tE\tC\tVARCHAR(20)\t주문 번호"])}).raise_for_status()
    return client, design


def test_master_holds_a_source_longer_than_the_domain_and_recommends_another_term(lengths):
    """도메인 칸이 비어 용어의 규격이 채워져도 원천 자료형이 더 길면 잇지 않는다."""
    client, design = lengths
    url = f"{ROOT}/designs/{design}/requests"
    check = client.post(url + "/check", json=request(client, design, 2, 3, 4, 5)).json()
    assert check["held_lines"] == [3, 5] and (check["ready"], check["terms"]) == (2, 2)
    assert all("VARCHAR(20)이 도메인 번호 V10보다 깁니다" in item["message"] and "더 큰 도메인을 먼저 신청" in item["message"] for item in check["conflicts"])
    for code in ("V50", "V20"):
        decide(client, propose(client, "domains", mode="add", text=f"분류어\t표준도메인\n번호\t{code}").json())
    held = client.post(url + "/check", json=request(client, design, 3)).json()["conflicts"][0]["message"]
    assert "도메인이 번호 V20인 다른 용어를 만들어 연결하세요" in held and "‘고객 번호’의 도메인을 넓히세요(번호 V20)" in held


def test_a_widened_domain_or_another_term_takes_the_longer_source(lengths):
    client, design = lengths
    url = f"{ROOT}/designs/{design}/requests"
    decide(client, propose(client, "domains", mode="add", text="분류어\t표준도메인\n번호\tV20").json())
    decide(client, propose(client, "terms", mode="cells", edits=[{"line": 2, "values": {"domain": "번호 V20"}}]).json())
    client.post(ROOT + "/dictionary/sync").raise_for_status()
    decide(client, client.post(url, json=request(client, design, 2, 3)).json())
    assert len(entries(client, "terms")[0]["sources"]) == 3
    narrow = propose(client, "terms", mode="cells", edits=[{"line": 2, "values": {"domain": "번호 V10"}}])
    assert narrow.status_code == 409 and "WMS.C.C" in narrow.json()["detail"]
    widened = min(item["id"] for item in client.get(ROOT + "/changes", params={"status": "history", "kind": "terms"}).json()["items"] if item["action"] == "edit")
    seen = client.post(ROOT + "/undo/preview", json={"change": widened}).json()
    assert seen["ready"] == 0 and "WMS.C.C" in seen["blocked"][0]["blocked"]
    other = propose(client, "terms", mode="add", text="용어\t영문 약어\t도메인\t원천 매핑 현황\n고객 주문 번호\tCU_ORD_NO\t번호 V20\tWMS.E.C")
    decide(client, other.json())
    assert [term["name"] for term in entries(client, "terms")] == ["고객 번호", "고객 주문 번호"]


def test_excel_and_domain_changes_are_blocked_when_a_known_source_is_longer(lengths):
    client, _ = lengths
    text = "용어\t원천 매핑 현황\n고객 번호\tWMS.C.C, ERP.B.C"
    blocked = propose(client, "terms", text=text)
    assert blocked.status_code == 409 and "WMS.C.C" in blocked.json()["detail"] and "추천 ·" in blocked.json()["detail"]
    assert client.post(ROOT + "/dictionary/terms/preview", json={"text": text}).json()["blocking_error"] == blocked.json()["detail"]
    receipt = propose(client, "domains", mode="cells", edits=[{"line": 2, "values": {"domain": "V8", "length": "8"}}]).json()
    impact = client.post(ROOT + "/review/impact", json={"batch": receipt["batch"], "all_pending": 1})
    assert impact.status_code == 409 and "CRM.A.C" in impact.json()["detail"]


def test_sources_linked_before_the_rule_do_not_block_other_edits(lengths):
    client, _ = lengths
    with client.app.state.standards.session(write=True) as db:
        data = json.loads(db.execute("SELECT payload FROM published WHERE kind='terms'").fetchone()[0])
        data["entries"][0]["sources"].append({"system": "WMS", "table": "C", "column": "C"})
        db.execute("UPDATE published SET payload=?,revision='long' WHERE kind='terms'", (json.dumps(data, ensure_ascii=False),))
    decide(client, propose(client, "terms", mode="cells", edits=[{"line": 2, "values": {"description": "설명"}}]).json())
    assert entries(client, "terms")[0]["description"] == "설명"


def test_term_check_tells_shared_sources_from_added_ones(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n번호\tNO")
    publish_standard(client, "terms", HEADER + FIRST)
    rows = client.post(ROOT + "/terms/check", json={"text": HEADER + "\n".join([
        OTHER, OTHER.replace("CRM.B.C", "CRM.D.C"), OTHER.replace("CRM.B.C", "CRM.D.C"), OTHER.replace("주문 번호", "계약 번호"),
        OTHER.replace("주문 번호", "신청 번호").replace("CRM.B.C", "CRM.A.C")])}).json()["rows"]
    codes = [set(row["codes"]) & {"added_source", "duplicate_name", "duplicate_source", "registered_source"} for row in rows]
    assert codes == [{"duplicate_source"}, {"added_source"}, {"duplicate_name"}, {"duplicate_source"}, {"registered_source"}]


def test_another_pending_import_does_not_advance_the_approved_sequence(client):
    decide(client, propose(client, "terms", text="ID\t용어\nT0020\t고객 번호").json())
    late = propose(client, "terms", text="ID\t용어\nT9000\t제품 번호").json()
    decide(client, propose(client, "terms", text="용어\n신청 번호").json())
    assert entries(client, "terms")[-1]["id"] == "T0021"
    decide(client, late)
    assert entries(client, "terms")[-1]["id"] == "T9000"
