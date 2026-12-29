"""용어 신청 경로와 승인 시점에 같은 유일성 규칙을 적용한다."""
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from app.standards.xlsx import workbook
from tests.test_shared_governance import client, review
from tests.test_standards_governance import ROOT, KEY, entries, propose, decide
from tests.test_shared_modeling import master, request

HEADER = "용어 ID\t용어\t영문명\t영문 약어\t원천 매핑 현황\t용어 설명\t도메인\n"
FIRST = "T1\t고객 번호\tCustomer Number\tCUST_NO\tCRM.A.C\t식별 번호\t번호 V10"
OTHER = "T2\t주문 번호\tOrder Number\tORD_NO\tCRM.B.C\t식별 번호\t번호 V10"


@pytest.mark.parametrize("second,label", [
    (OTHER.replace("주문 번호", "고객번호"), "용어명"),
    (OTHER.replace("Order Number", "customerNUMBER"), "영문명"),
    (OTHER.replace("ORD_NO", "cust_no"), "영문 약어"),
    (FIRST, "중복"),
    (FIRST.replace("CRM.A.C", "CRM.B.C"), "중복"),
    (OTHER.replace("CRM.B.C", "CRM.B.C, CRM.D.C"), "원천"),
])
def test_workbook_preview_and_both_import_modes_reject_duplicates(client, second, label):
    data = workbook([("용어", HEADER.strip().split("\t"), [r.split("\t") for r in (FIRST, second)])])
    uploaded = client.post(ROOT + "/file?filename=terms.xlsx", content=data, headers={"content-type": "application/octet-stream"})
    text = uploaded.json()["sheets"][0]["text"]
    result = client.post(ROOT + "/dictionary/terms/preview", json={"text": text}).json()
    assert label in (result["blocking_error"] or "")
    for mode in ("merge", "replace"):
        error = propose(client, "terms", mode=mode, text=text)
        assert error.status_code == 422 and label in error.json()["detail"]
    assert not client.get(ROOT + "/batches").json()


@pytest.mark.parametrize("change, label", [
    (("주문 번호", "고객번호"), "용어명"),
    (("Order Number", "CUSTOMER number"), "영문명"),
    (("ORD_NO", "CUST_NO"), "영문 약어"),
])
def test_pending_and_approved_terms_reserve_each_field(client, change, label):
    first = propose(client, "terms", text=HEADER + FIRST).json()
    text = HEADER + OTHER.replace(*change)
    for state in ("대기", "승인"):
        error = propose(client, "terms", mode="add", text=text)
        assert error.status_code == 409 and label in error.json()["detail"] and state in error.json()["detail"]
        assert label in client.post(ROOT + "/dictionary/terms/preview", json={"text": text}).json()["blocking_error"]
        if state == "대기":
            decide(client, first)
    decide(client, propose(client, "terms", text=HEADER + OTHER).json())
    assert len(entries(client, "terms")) == 2


def test_edit_correction_restore_and_blank_values(client, publish_standard):
    publish_standard(client, "terms", HEADER + FIRST + "\n" + OTHER + "\nT3\t매출\nT4\t수량")
    assert propose(client, "terms", mode="cells", edits=[{"line": 3, "values": {"english": "CUSTOMERNUMBER"}}]).status_code == 409
    receipt = propose(client, "terms", mode="cells", edits=[{"line": 3, "values": {"description": "주문 식별용"}}]).json()
    change = client.get(ROOT + f"/batches/{receipt['batch']}/pending").json()[0]["id"]
    body = {"batch": receipt["batch"], "ids": [change], "corrections": {str(change): {"abbr": "CUST_NO"}}}
    assert client.post(ROOT + "/review/impact", json=body).status_code == 409
    decide(client, receipt)
    decide(client, propose(client, "terms", mode="delete", original="고객 번호").json())
    decide(client, propose(client, "terms", mode="cells", edits=[{"line": 3, "values": {"abbr": "CUST_NO"}}]).json())
    assert client.post(ROOT + "/dictionary/terms/restore", headers=KEY, json={"reviewer": "관리", "lines": [2]}).status_code == 409
    assert len(entries(client, "terms")) == 3


def test_derived_terms_checked_at_submission_and_cascade(client, publish_standard):
    publish_standard(client, "words", "단어\t영문명\t약어\n고객\tCustomer\tCU\n번호\tNumber\tNO")
    publish_standard(client, "terms", "용어\t영문명\t약어\n고객 번호\tCustomer Number\tCU_NO\n주문 번호\tOrder Number\tORD_NO")
    publish_standard(client, "words", "단어\t영문명\t약어\n계약\tContract\tCT",
                     base=client.get(ROOT + "/dictionary").json()["words"]["fingerprint"])
    decide(client, propose(client, "terms", text="용어\t영문명\t약어\n거래 번호\tContract Number\tTR_NO").json())
    error = propose(client, "terms", mode="add", text="용어\t단어조합\n계약 번호\t계약+번호")
    assert error.status_code == 409 and "영문명" in error.json()["detail"]
    receipt = propose(client, "words", text="단어\t영문명\t약어\n고객\tOrder\tORD").json()
    result = review(client, receipt)
    assert result.status_code == 409
    assert entries(client)[0]["abbr"] == "CU"
    assert entries(client, "terms")[0]["abbr"] == "CU_NO"


def test_master_holds_all_duplicate_rows_and_preserves_other_rows(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n고객\tCU\n주문\tORD\n번호\tNO")
    d = master(client, "OPS\t\tA\tC\t고객 번호\nOPS\t\tB\tC\t고객 번호\nOPS\t\tC\tC\t주문 번호")
    body = request(client, d, 1, 2, 3)
    url = f"{ROOT}/designs/{d}/requests"
    check = client.post(url + "/check", json=body).json()
    assert check["held_lines"] == [1, 2] and check["ready"] == check["terms"] == 1
    assert client.post(url, json=body).status_code == 409
    decide(client, client.post(url, json={**body, "held": 2, "held_lines": [1, 2]}).json())
    assert [t["abbr"] for t in entries(client, "terms")] == ["ORD_NO"]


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
    assert "영문명 중복" in check["conflict"]
    assert not client.post(ROOT + "/dictionary/terms/check", json={"base": base, "original_line": 2, "text": HEADER + FIRST}).json()["conflict"]
    rows = client.post(ROOT + "/terms/check", json={"text": raw + "\nT3\t매출 번호\tCustomer Number\tSALE_NO"}).json()["rows"]
    assert all({"duplicate_english", "registered_english"} <= set(r["codes"]) for r in rows)


def test_another_pending_import_does_not_advance_the_approved_sequence(client):
    decide(client, propose(client, "terms", text="ID\t용어\nT0020\t고객 번호").json())
    late = propose(client, "terms", text="ID\t용어\nT9000\t제품 번호").json()
    decide(client, propose(client, "terms", text="용어\n신청 번호").json())
    assert entries(client, "terms")[-1]["id"] == "T0021"
    decide(client, late)
    assert entries(client, "terms")[-1]["id"] == "T9000"
