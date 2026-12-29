from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier

import pytest

from tests.test_shared_governance import client, review
from tests.test_standards_governance import ROOT, KEY, WORDS, TERMS, decide, entries, propose
from tests.test_standards_mapping_list import COLUMNS, page


def master(c, text, **kw):
    d = c.get(ROOT + "/designs/master").json()["design"]
    c.post(f"{ROOT}/designs/{d}/rows?apply=true", json={"text": COLUMNS + text, **kw}).raise_for_status()
    return d


def request(c, d, *lines, **kw):
    return {"revision": page(c, d)["design"]["revision"], "author": "담당자", "lines": lines, **kw}


def test_delete_preview_uses_defaults_and_freezes_input_and_revision(client):
    d = master(client, "MNT\tA\tTOT\tEQNO\t\n\tA\tTOT\tEQNO\t")
    url = f"{ROOT}/designs/{d}/rows/remove"
    body = {"text": COLUMNS + "\tA\t\tEQNO\t\n\tA\t\tEQID\t", "system": "MNT", "table": "TOT"}
    preview = client.post(url, json=body).json()
    assert preview["found"] == 1
    params = {"apply": True, "author": "합성", "preview": preview["preview"]}
    assert client.post(url, params=params, json={**body, "system": ""}).status_code == 409
    master(client, "MNT\tA\tTOT\tEQID\t")
    assert client.post(url, params=params, json=body).status_code == 409
    assert len(page(client, d)["rows"]) == 3
    params["preview"] = client.post(url, json=body).json()["preview"]
    assert client.post(url, params=params, json=body).json()["found"] == 2
    assert [r["system"] for r in page(client, d)["rows"]] == [""]


def test_moving_to_existing_origin_rolls_back_every_edit(client):
    d = master(client, "MNT\tA\tT\tC\t\nMNT\tA\tU\tC\t")
    result = client.patch(f"{ROOT}/designs/{d}", json={"edits": [
        {"line": 1, "version": 1, "values": {"definition": "취소될 값"}},
        {"line": 2, "version": 1, "values": {"table": "t"}}]})
    assert result.status_code == 409
    assert page(client, d)["rows"][0]["definition"] == ""


def test_search_and_save_proof_use_the_area_of_the_origin(client):
    client.post(ROOT + "/sources/note", json={"domain": "자산", "title": "메모", "text": "TR_NO 거래 번호다."}).raise_for_status()
    d = master(client, "SYS\tA\tT\tTR_NO\t거래 번호", area="자산")
    body = {"domain": "자산", "system": "SYS", "schema": "A", "table": "T", "column": "TR_NO"}
    hit = client.post(ROOT + "/advice", json=body).json()["hits"][0]
    patch = {"line": 1, "version": 1, "values": {"definition": "거래 번호"},
             "target": {"source": hit["source"], "passage": hit["id"], "token": "TR_NO"}}
    client.patch(f"{ROOT}/designs/{d}", json={"edits": [patch]}).raise_for_status()
    assert page(client, d)["rows"][0]["target"]["source"] == hit["source"]


@pytest.mark.parametrize("together", [True, False])
def test_schema_ambiguity_is_independent_of_import_order_and_name(client, publish_standard, together):
    publish_standard(client, "words", WORDS)
    publish_standard(client, "terms", TERMS)
    a, b = "MNT\tA\tEQUIPMENT\tEQNO\t설비 번호", "MNT\tB\tEQUIPMENT\tEQNO\t설비 번호"
    d = master(client, a + "\n" + b if together else a)
    if not together:
        assert page(client, d)["rows"][0]["state"] == "linked"
        url = f"{ROOT}/designs/{d}/registrations"
        work = client.post(url, json={"lines": [1]}).json()
        assert client.get(url).json()
        assert client.get(f"{ROOT}/registrations/{work['id']}").json()["rows"][0]["revisit"]
        master(client, b)
    for _ in range(2):
        assert [r["basis"] for r in page(client, d)["rows"]] == ["스키마 확인 필요"] * 2
        client.post(ROOT + "/dictionary/sync").raise_for_status()


def test_rejected_row_keeps_the_review_after_sync(client, publish_standard):
    publish_standard(client, "words", WORDS)
    publish_standard(client, "terms", TERMS)
    d = master(client, "MNT\t\tEQUIPMENT\tEQNO\t")
    url = f"{ROOT}/designs/{d}"
    client.patch(url, json={"edits": [{"line": 1, "version": 1, "values": {"definition": "개별 설명"}}]}).raise_for_status()
    receipt = client.post(url + "/requests", json=request(client, d, 1)).json()
    review(client, receipt, decision="rejected", note="다시 확인").raise_for_status()
    client.post(ROOT + "/dictionary/sync").raise_for_status()
    row = page(client, d)["rows"][0]
    assert (row["state"], row["note"], row["definition"]) == ("rejected", "다시 확인", "개별 설명")


def test_held_set_must_match_even_if_count_is_same(client, publish_standard):
    publish_standard(client, "words", "단어\t약어\n설비\tEQUIP\n번호\tNO")
    d = master(client, "OPS\tA\tT\tC1\t설비 번호\nOPS\tA\tT\tC2\t점검 번호")
    url = f"{ROOT}/designs/{d}"
    client.patch(url, json={"edits": [{"line": 2, "version": 1, "values": {"abbr": "CHK_NO"}}]}).raise_for_status()
    body = request(client, d, 1, 2)
    checked = client.post(url + "/requests/check", json=body).json()
    assert checked["held_lines"] == [2]
    decide(client, propose(client, "words", text="단어\t약어\n점검\tCHK", mode="edit", original="설비", original_line=2).json())
    assert client.post(url + "/requests/check", json=body).json()["held_lines"] == [1]
    assert client.post(url + "/requests", json={**body, "held": 1, "held_lines": [2]}).status_code == 409
    assert client.post(url + "/requests", json={**body, "held": 1, "held_lines": [1],
                       "dictionary_version": checked["dictionary_version"]}).status_code == 409


def test_new_mapping_does_not_revert_a_newer_approved_description(client, publish_standard):
    publish_standard(client, "words", WORDS)
    publish_standard(client, "terms", TERMS)
    d = master(client, "LAB\t\tNEW\tF1\t설비 번호")
    body = request(client, d, 1)
    decide(client, propose(client, "terms", text="용어 ID\t용어\t용어 설명\nT1\t설비 번호\t새 공식 설명").json())
    result = client.post(f"{ROOT}/designs/{d}/requests", json=body)
    assert result.status_code == 409
    assert entries(client, "terms")[0]["description"] == "새 공식 설명"


def test_second_origin_is_blocked_during_and_after_approval(client, publish_standard):
    publish_standard(client, "words", WORDS)
    d = master(client, "LAB\t\tT\tC\t설비 번호\nLAB\t\tU\tC\t설비 번호")
    url = f"{ROOT}/designs/{d}/requests"
    receipt = client.post(url, json=request(client, d, 1)).json()
    assert client.post(url, json=request(client, d, 2)).status_code == 409
    decide(client, receipt)
    result = client.post(url, json=request(client, d, 2))
    assert result.status_code == 409 and "용어명 중복" in result.json()["detail"]
    assert len(entries(client, "terms")) == 1 and len(entries(client, "terms")[0]["sources"]) == 1


def test_restore_and_resubmit_after_term_deletion(client, publish_standard):
    publish_standard(client, "words", WORDS)
    d = master(client, "MNT\t\tT\tC\t설비 번호")
    url = f"{ROOT}/designs/{d}"
    decide(client, client.post(url + "/requests", json=request(client, d, 1)).json())
    client.post(url + "/remove", json=request(client, d, 1)).raise_for_status()
    decide(client, propose(client, "terms", mode="delete", original="설비번호").json())
    client.post(ROOT + "/dictionary/sync").raise_for_status()
    client.post(url + "/restore", headers=KEY, json={"lines": [1]}).raise_for_status()
    assert page(client, d)["rows"][0]["state"] == "ready"
    body = request(client, d, 1)
    assert "복원" in client.post(url + "/requests/check", json=body).json()["conflicts"][0]["message"]
    assert client.post(url + "/requests", json=body).status_code == 409


def test_moving_origin_invalidates_all_worksheets_and_replacing_manual_needs_consent(client, publish_standard):
    publish_standard(client, "words", WORDS)
    d = master(client, "LAB\t\tT\tC\t설비 번호\nLAB\t\tU\tC\t설비 번호")
    url = f"{ROOT}/designs/{d}"
    work = client.post(url + "/registrations", json={"lines": [1]}).json()["id"]
    base = f"{ROOT}/registrations/{work}"
    line = base + "/rows/1"
    client.app.state.standards_chat = lambda: lambda *args, **kw: json.dumps(
        {"standard": [], "nonstandard": [{"name": "설비 번호", "definition": "추천 설명"}]})
    proposal = client.post(line + "/suggest", json={"version": 1, "compact": True}).json()
    item = proposal["nonstandard"][0]
    body = {**item, "line": 1, "context": proposal["context"], "version": 2}
    client.patch(line, json={"version": 1, "field": "definition", "value": "수동 설명"}).raise_for_status()
    assert client.post(line + "/choose", json=body).status_code == 409
    client.patch(url, json={"edits": [{"line": 1, "version": 2, "values": {"system": "NEW"}}]}).raise_for_status()
    assert not client.get(base).json()["rows"][0]["proposal"]
    assert client.post(line + "/choose", json={**body, "version": 3, "confirm_replace": True}).status_code == 409


def test_finalizing_keeps_each_chosen_source_and_quote(client, publish_standard):
    publish_standard(client, "words", WORDS)
    publish_standard(client, "domains", "도메인 그룹\t표준 도메인\n번호\tV10\n번호\tV20")
    ids = []
    for key in ("ORDER_NO", "INVOICE_NO"):
        note = {"domain": "OPS", "title": key, "text": key + " 전용 번호이며 외부 공유 금지"}
        ids.append(client.post(ROOT + "/sources/note", json=note).json()["id"])
    design = master(client, "S\tA\tORDERS\tORDER_NO\t\nS\tA\tINVOICES\tINVOICE_NO\t")
    work = client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": [1, 2]}).json()["id"]
    url = f"{ROOT}/registrations/{work}"
    context = client.put(url, json={"documents": ids}).json()["context"]

    def fake(prompt, data, **kw):
        payload = json.loads(data)
        key = payload["컬럼"]["컬럼"]
        return json.dumps({"standard": [], "nonstandard": [{"name": "설비 번호", "definition": key + "에 대한 개별 설명",
                           "quote": key + " 전용 번호", "id": payload["근거"][0]["id"]}]}, ensure_ascii=False)

    client.app.state.standards_chat = lambda: fake
    for line, source in enumerate(ids, 1):
        base = f"{url}/rows/{line}"
        result = client.post(base + "/suggest", json={"compact": True, "context": context, "version": 1})
        candidate = result.json()["nonstandard"][0]
        picked = client.post(base + "/choose", json={**candidate, "line": line, "version": 1, "context": context}).json()
        assert picked["target"]["source"] == source
        client.patch(base, json={"version": 2, "field": "domain", "value": f"번호 V{line*10}"}).raise_for_status()
    for line, source in enumerate(ids, 1):
        row = client.post(f"{url}/rows/{line}/finalize", json={"version": 3, "context": context}).json()
        assert row["target"]["source"] == source and row["column"] in row["definition"]


def test_concurrent_requests_from_different_workbooks_serialize(client, publish_standard):
    publish_standard(client, "words", WORDS)
    design = master(client, "OPS\tA\tT\tC1\t설비 번호\nOPS\tA\tT\tC2\t설비 번호")
    work = {n: client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": [n]}).json()["id"] for n in (1, 2)}
    start = Barrier(2)

    def send(line):
        start.wait(timeout=5)
        return client.post(f"{ROOT}/registrations/{work[line]}/submit", json={
            "author": f"담당자 {line}", "lines": [line], "versions": {line: 1}})

    with ThreadPoolExecutor(2) as pool:
        submitted = list(pool.map(send, (1, 2)))
    assert sorted(r.status_code for r in submitted) == [200, 409]
    assert sorted(row["state"] for row in page(client, design)["rows"]) == ["pending", "ready"]
    receipt = next(r.json() for r in submitted if r.is_success)
    start = Barrier(2)

    def resolve(decision):
        start.wait(timeout=5)
        return review(client, receipt, decision=decision, note="확인")

    with ThreadPoolExecutor(2) as pool:
        decided = list(pool.map(resolve, ("approved", "rejected")))
    assert sorted(r.status_code for r in decided) == [200, 409]
    assert len(entries(client, "terms")) == int(decided[0].is_success)


def test_concurrent_list_and_cell_changes_do_not_overwrite_each_other(client):
    design = master(client, "OPS\tA\tT\tC1\t설비 번호")
    url = f"{ROOT}/designs/{design}"
    body = {"text": COLUMNS + "OPS\tA\tT\tC1\t"}
    remove = url + "/rows/remove"
    preview = client.post(remove, json=body).json()["preview"]
    start = Barrier(2)

    def change(action):
        start.wait(timeout=5)
        if action == "delete":
            return client.post(remove, params={"apply": True, "author": "담당자", "preview": preview}, json=body)
        return client.patch(url, json={"edits": [{"line": 1, "version": 1, "values": {"definition": "동시 편집"}}]})

    with ThreadPoolExecutor(2) as pool:
        removed, edited = pool.map(change, ("delete", "edit"))
    assert sorted([removed.status_code, edited.status_code]) == [200, 409]
    rows = page(client, design)["rows"]
    if removed.is_success:
        assert not rows
    else:
        assert rows[0]["definition"] == "동시 편집"
