"""변경 이력에서 승인된 변경을 되돌리기: 이력은 남기고, 그 변경이 바꾼 칸만, 관리자 키로 바로 되돌린다."""
import pytest

from app.standards.dictionary import source_path
from tests.test_shared_governance import client
from tests.test_standards_governance import ROOT, KEY, WORDS, TERMS, decide, entries, propose

DOMAINS = "도메인 그룹\t표준 도메인\n번호\tV10\n번호\tV20"


def history(client, **params):
    return client.get(ROOT + "/changes", params={"status": "history", **params}).json()["items"]


def find(client, name, action, **params):
    return next(item for item in history(client, **params) if (item["name"], item["action"]) == (name, action))


def look(client, change, whole=False):
    response = client.post(ROOT + "/undo/preview", json={"change": change["id"], "whole": whole})
    assert response.is_success, response.text
    return response.json()


def undo(client, change, whole=False, headers=KEY, **body):
    return client.post(ROOT + "/undo", headers=headers, json={
        "change": change["id"], "whole": whole, "version": look(client, change, whole)["version"], "reviewer": "관리자", **body})


def term(client, name="설비 번호", **params):
    return next(entry for entry in entries(client, "terms", **params) if entry["name"] == name)


def edit(client, kind, line, **values):
    decide(client, propose(client, kind, mode="cells", edits=[{"line": line, "values": values}]).json())


@pytest.fixture
def ready(client, publish_standard):
    publish_standard(client, "words", WORDS)
    publish_standard(client, "domains", DOMAINS)
    publish_standard(client, "terms", TERMS)
    return client


def test_undo_needs_the_admin_key_and_keeps_the_original_history(ready):
    edit(ready, "terms", 2, description="잘못 고친 설명")
    change = find(ready, "설비 번호", "edit")
    seen = look(ready, change)
    assert (seen["ready"], seen["held"], seen["items"][0]["after"]["description"]) == (1, 0, "설비마다 매긴 번호")
    assert undo(ready, change, headers={}).status_code == 403
    assert term(ready)["description"] == "잘못 고친 설명"
    result = undo(ready, change, note="설명이 틀림").json()
    assert result["count"] == 1 and term(ready)["description"] == "설비마다 매긴 번호"
    after, before = history(ready, kind="terms", action="edit")
    assert (after["label"], after["reviewer"], after["note"], after["undone"]) == (f"요청 #{change['batch']} 되돌리기", "관리자", "설명이 틀림", None)
    assert before["id"] == change["id"] and before["undone"] == result["batch"] and before["after"]["description"] == "잘못 고친 설명"
    again = ready.post(ROOT + "/undo/preview", json={"change": change["id"]})
    assert again.status_code == 409 and "이미 되돌린" in again.json()["detail"]


def test_only_the_columns_of_that_change_go_back(ready):
    """월요일에 설명을, 화요일에 비고를 고쳤으면 월요일 것을 되돌려도 화요일 비고는 남는다."""
    edit(ready, "terms", 2, description="월요일 설명", domain="번호 V10")
    monday = find(ready, "설비 번호", "edit")
    edit(ready, "terms", 2, note="화요일 비고", domain="번호 V20")
    seen = look(ready, monday)["items"][0]
    assert seen["kept"] == ["domain"]
    assert undo(ready, monday).is_success
    row = term(ready)
    assert (row["description"], row["note"], row["domain"]) == ("설비마다 매긴 번호", "화요일 비고", "번호 V20")
    edit(ready, "terms", 3, note="처음")
    first = find(ready, "자산 번호", "edit")
    edit(ready, "terms", 3, note="나중")
    seen = look(ready, first)
    assert seen["ready"] == 0 and "그 뒤에 다시" in seen["blocked"][0]["blocked"]
    assert undo(ready, first).status_code == 409 and term(ready, "자산 번호")["note"] == "나중"


def test_undo_of_an_addition_deletes_and_undo_of_a_deletion_revives(ready):
    decide(ready, propose(ready, "terms", mode="delete", original="자산 번호").json())
    assert undo(ready, find(ready, "자산 번호", "delete")).is_success
    assert term(ready, "자산 번호")["sources"] == [{"system": "ERP", "table": "ASSET", "column": "AST_NO"}]
    added = find(ready, "자산 번호", "add")
    assert undo(ready, added).is_success
    assert [e["name"] for e in entries(ready, "terms")] == ["설비 번호"]
    assert term(ready, "자산 번호", deleted="only")["deleted"] == "Y"
    assert [i["action"] for i in history(ready, q="자산 번호", kind="terms")] == ["delete", "restore", "delete", "add"]


def test_an_undo_can_be_undone(ready):
    edit(ready, "terms", 2, note="메모")
    change = find(ready, "설비 번호", "edit")
    first = undo(ready, change).json()
    redo = next(item for item in history(ready, kind="terms") if item["batch"] == first["batch"])
    assert undo(ready, redo).is_success and term(ready)["note"] == "메모"
    states = {item["id"]: item["undone"] for item in history(ready, kind="terms", action="edit")}
    assert states[change["id"]] is None and states[redo["id"]]
    assert undo(ready, change).is_success and term(ready)["note"] == ""


def test_undoing_a_word_takes_its_terms_along(ready):
    edit(ready, "words", 2, abbr="EQP")
    assert term(ready)["abbr"] == "EQP_NO"
    follower = find(ready, "설비 번호", "edit", kind="terms")
    change = find(ready, "설비", "edit", kind="words")
    assert follower["cascade"] == change["batch"] and change["cascade"] is None
    refused = ready.post(ROOT + "/undo/preview", json={"change": follower["id"]})
    assert refused.status_code == 409 and f"(요청 #{change['batch']})을 되돌리면" in refused.json()["detail"]
    seen = look(ready, change)
    assert [(row["before"]["abbr"], row["after"]["abbr"]) for row in seen["impact"]["terms"]] == [("EQP_NO", "EQUIP_NO")]
    assert undo(ready, change).json()["terms"] == 1
    assert term(ready)["abbr"] == "EQUIP_NO"
    assert find(ready, "설비 번호", "edit", kind="terms")["cascade"] == find(ready, "설비", "edit", kind="words")["batch"]


def test_words_and_domains_in_use_are_held_or_need_a_replacement(ready):
    word = find(ready, "설비", "add")
    assert "용어 1개가 쓰는 단어" in look(ready, word)["blocked"][0]["blocked"]
    edit(ready, "terms", 2, domain="번호 V10")
    domain = find(ready, "번호", "add", kind="domains", q="V10")
    seen = look(ready, domain)
    assert seen["impact"]["choices"] == {"번호 V10": ["번호 V20"]}
    assert undo(ready, domain).status_code == 409
    assert undo(ready, domain, replacements={2: "번호 V20"}).is_success
    assert term(ready)["domain"] == "번호 V20" and [d["domain"] for d in entries(ready, "domains")] == ["V20"]


def test_a_whole_batch_goes_back_except_what_changed_later(ready):
    """Excel을 잘못 올려 승인한 묶음: 그 뒤에 고친 항목만 빼고 한 번에 되돌린다."""
    text = "용어\t단어 조합\t영문 약어\t용어 설명\n" + "\n".join(f"설비 번호{n}\t설비+번호+{n}\tEQUIP_NO{n}\t잘못 {n}" for n in range(1, 6))
    decide(ready, propose(ready, "terms", text=text).json())
    edit(ready, "terms", 5, note="그 뒤에 고침")
    change = find(ready, "설비 번호1", "add")
    single, whole = look(ready, change), look(ready, change, True)
    assert (single["ready"], single["whole"]) == (1, 5)
    assert (whole["ready"], whole["held"]) == (4, 1) and "다른 변경" in whole["blocked"][0]["blocked"]
    assert undo(ready, change, True).json()["count"] == 4
    assert [e["name"] for e in entries(ready, "terms")] == ["설비 번호", "자산 번호", "설비 번호2"]


def test_paired_word_changes_go_back_together(ready):
    decide(ready, propose(ready, mode="add", text="단어\t영문\t약어\t단어 정의\n장비\tDevice\tDEV\t측정 도구").json())
    assert next(w for w in entries(ready) if w["name"] == "설비")["synonyms"] == []
    seen = look(ready, find(ready, "장비", "add"))
    assert {item["name"] for item in seen["items"]} == {"장비", "설비"} and "함께 되돌립니다" in seen["items"][0]["notes"][0]
    assert undo(ready, find(ready, "장비", "add")).json()["count"] == 2
    words = {w["name"]: w for w in entries(ready)}
    assert "장비" not in words and words["설비"]["synonyms"] == ["장비"]


def test_undo_moves_only_the_sources_of_that_change(ready):
    """원천을 더한 요청을 되돌리면 그 원천만 빠지고, 그 뒤에 더한 원천은 남는다."""
    paths = lambda: [source_path(source) for source in term(ready)["sources"]]
    first = paths()
    edit(ready, "terms", 2, sources=", ".join([*first, "NEW.T.A"]))
    added = find(ready, "설비 번호", "edit")
    edit(ready, "terms", 2, sources=", ".join([*first, "NEW.T.A", "NEW.T.B"]))
    seen = look(ready, added)["items"][0]
    assert seen["kept"] == [] and len(seen["after"]["sources"]) == len(first) + 1
    assert undo(ready, added).is_success and paths() == [*first, "NEW.T.B"]
    edit(ready, "terms", 2, sources="NEW.T.B")
    removed = find(ready, "설비 번호", "edit")
    decide(ready, propose(ready, "terms", mode="add", text=f"용어\t원천 매핑 현황\n점검 번호\t{first[0]}").json())
    seen = look(ready, removed)
    assert seen["ready"] == 0 and "원천 중복" in seen["blocked"][0]["blocked"]


def test_undo_does_not_take_a_name_or_abbreviation_in_use(ready):
    edit(ready, "terms", 2, name="설비 식별자", words="설비+식별자", abbr="EQUIP_IDF", english="Equipment Identifier")
    change = find(ready, "설비 식별자", "edit")
    decide(ready, propose(ready, "terms", mode="add", text="용어\t단어 조합\t영문 약어\t원천 매핑 현황\n설비 번호\t설비+번호\tEQUIP_NO\tNEW.T.C").json())
    seen = look(ready, change)
    assert seen["ready"] == 0 and "중복" in seen["blocked"][0]["blocked"]
    edit(ready, "terms", 3, abbr="AST_SN")
    change = find(ready, "자산 번호", "edit")
    decide(ready, propose(ready, "terms", mode="add", text="용어\t영문 약어\n별표 번호\tAST_NO").json())
    assert "영문 약어 중복" in look(ready, change)["blocked"][0]["blocked"]
    edit(ready, "words", 3, abbr="ASS")
    word = find(ready, "자산", "edit", kind="words")
    decide(ready, propose(ready, mode="add", text="단어\t약어\n별표\tAST").json())
    assert "영문 약어가 같습니다" in look(ready, word)["blocked"][0]["blocked"]


def test_a_renamed_term_follows_the_current_word_dictionary(ready):
    """이름을 되돌릴 때 약어가 단어 변경으로 따라 바뀐 것이면 지금 단어 사전으로 다시 맞추고, 손으로 바꾼 것이면 멈춘다."""
    edit(ready, "terms", 2, name="설비 식별자", words="설비+식별자", abbr="EQUIP_IDF", english="Equipment Identifier")
    change = find(ready, "설비 식별자", "edit")
    edit(ready, "words", 2, abbr="EQP")
    item = look(ready, change)["items"][0]
    assert (item["after"]["name"], item["after"]["abbr"], item["kept"]) == ("설비 번호", "EQP_NO", [])
    edit(ready, "terms", 2, abbr="MANUAL")
    assert "따로 바뀌어" in look(ready, change)["blocked"][0]["blocked"]


def test_a_changed_dictionary_after_the_preview_stops_the_undo(ready):
    edit(ready, "terms", 2, description="고침")
    change = find(ready, "설비 번호", "edit")
    version = look(ready, change)["version"]
    edit(ready, "terms", 3, note="다른 사람")
    body = {"change": change["id"], "version": version, "reviewer": "관리자"}
    stale = ready.post(ROOT + "/undo", headers=KEY, json=body)
    assert stale.status_code == 409 and "미리 본 뒤" in stale.json()["detail"]
    assert term(ready)["description"] == "고침"


def test_pending_requests_and_missing_entries_are_told(ready):
    edit(ready, "terms", 2, description="고침")
    change = find(ready, "설비 번호", "edit")
    waiting = propose(ready, "terms", mode="cells", edits=[{"line": 2, "values": {"note": "대기"}}]).json()
    assert f"신청(요청 #{waiting['batch']})은 반려하고" in look(ready, change)["items"][0]["notes"][0]
    pending = ready.get(ROOT + "/changes", params={"batch": waiting["batch"]}).json()["items"][0]
    assert ready.post(ROOT + "/undo/preview", json={"change": pending["id"]}).status_code == 409
    assert ready.post(ROOT + "/undo/preview", json={"change": 9999}).status_code == 409
    with ready.app.state.standards.session(write=True) as db:
        db.execute("DELETE FROM published WHERE kind='terms'")
    assert "지금 사전에 없는" in look(ready, change)["blocked"][0]["blocked"]


def test_sync_after_undo_releases_the_source_row_and_keeps_it(ready):
    ready.post(ROOT + "/dictionary/sync").raise_for_status()
    url = f"{ROOT}/designs/{ready.get(ROOT + '/designs/master').json()['design']}"
    assert [r["state"] for r in ready.get(url).json()["rows"]] == ["linked", "linked"]
    assert undo(ready, find(ready, "자산 번호", "add")).is_success
    assert ready.get(ROOT + "/dictionary/sync").json()["stale"]
    assert ready.post(ROOT + "/dictionary/sync").json()["master"]["unlinked"] == 1
    assert [(r["column"], r["state"]) for r in ready.get(url).json()["rows"]] == [("EQNO", "linked"), ("AST_NO", "ready")]
