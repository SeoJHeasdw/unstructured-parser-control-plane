"""문서별 QC 조회 범위(E9). 처리 깔때기는 전체 문서를 읽고, 문서함 한 쪽·ID 조회는 그 문서들의 원장과 검수 요청만 읽는다.
빈 ID 목록은 0건이다. 같은 문서의 값은 어느 쪽으로 읽어도 같다. 합성 행만 쓴다(파일 없음)."""
from contextlib import contextmanager
from uuid import uuid4

import pytest

from app.repository import DocumentRepository, now

KEY, OLD_KEY = "rules-now", "rules-before"
T = now()


def _id() -> str:
    return uuid4().hex


def _doc(conn, status: str = "completed", run: str | None = None) -> str:
    doc_id = _id()
    conn.execute("INSERT INTO documents (id,name,format,size_bytes,status,created_at,updated_at,source_file,result_file,seq) "
                 "VALUES (?,?,?,?,?,?,?,?,?,(SELECT COALESCE(MAX(seq), 0) + 1 FROM documents))",
                 (doc_id, f"{doc_id}.pdf", "PDF", 1, status, T, T, doc_id, f"{doc_id}-{run}.md" if run else None))
    return doc_id


def _ledger(conn, doc_id: str, run: str, key: str = KEY, state: str = "done", findings: tuple[str, ...] = (),
            settled: str | None = None) -> None:
    conn.execute("INSERT INTO qc_runs (document_id, run_id, rule_version, state, machine_state, settled, spots_total, high, blocking, "
                 "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                 (doc_id, run, key, state, ("needs_review" if findings else "no_findings") if state == "done" else None, settled,
                  len(findings) if state == "done" else None, 0, 0, T, T))
    conn.executemany("INSERT INTO qc_findings (document_id, run_id, rule_version, seq, finding_id, rank, severity, kind, data) "
                     "VALUES (?,?,?,?,?,?,?,?,?)",
                     [(doc_id, run, key, seq, finding, seq - 1, "high", "changed", "{}") for seq, finding in enumerate(findings, 1)])


def _review(conn, doc_id: str, run: str | None, status: str, finding: str | None = None) -> None:
    conn.execute("INSERT INTO review_requests (document_id, run_id, created_at, updated_at, origin, kind, note, status, finding_id) "
                 "VALUES (?,?,?,?,?,?,?,?,?)", (doc_id, run, T, T, "qc", "changed", "합성", status, finding))


@pytest.fixture
def repo(tmp_path):
    repository = DocumentRepository(tmp_path / "documents.sqlite3")
    repository.initialize()
    return repository


@pytest.fixture
def world(repo):
    """최신 성공본 기준으로 세는 경우를 한 벌씩: 이전 실행의 판정, 처리 중인 이전 성공본, 결과 없는 실패, 규칙 변경 대기, 원장 없음."""
    a1, a2, b1, d1, e1 = (_id() for _ in range(5))
    with repo.connect() as conn:
        docs = {"A": _doc(conn, run=a2), "B": _doc(conn, "processing", b1), "C": _doc(conn, "failed"),
                "D": _doc(conn, run=d1), "E": _doc(conn, run=e1)}
        a, b, c, d = docs["A"], docs["B"], docs["C"], docs["D"]
        _ledger(conn, a, a2, findings=("F1", "F2", "F3"))
        _ledger(conn, a, a1, findings=("F1",))
        for status, finding in (("correct", "F1"), ("wrong", "F2"), ("open", None), ("unclear", "F9")):
            _review(conn, a, a2, status, finding)
        _review(conn, a, a1, "wrong", "F1")             # 이전 실행의 판정은 세지 않는다
        _ledger(conn, b, b1, settled="no_findings")
        _review(conn, b, b1, "open")
        _review(conn, c, None, "open")                  # 실행이 없는 검수 요청
        _ledger(conn, d, d1, state="pending")
        _ledger(conn, d, d1, key=OLD_KEY, findings=("F1",))
        _review(conn, d, d1, "wrong", "F1")             # 지금 원장에 없는 의심점: 해결로 세지 않는다
    return docs


def test_an_empty_id_list_reads_no_document(repo, world):
    assert repo.qc_overview_for(KEY, []) == []
    assert len(repo.qc_overview_all(KEY)) == len(world)


def test_counts_follow_the_latest_success_of_each_document(repo, world):
    rows = {row["id"]: row for row in repo.qc_overview_all(KEY)}
    a, b, c, d, e = (rows[world[name]] for name in "ABCDE")
    assert (a["qc_state"], a["spots_total"], a["stale"]) == ("done", 3, 0)
    assert a["reviews"] == {"correct": 1, "wrong": 1, "open": 1, "unclear": 1} and a["resolved"] == 2
    assert (b["status"], b["qc_state"], b["settled"], b["reviews"], b["resolved"]) == ("processing", "done", "no_findings", {"open": 1}, 0)
    assert (c["qc_state"], c["reviews"], c["resolved"]) == (None, {}, 0)
    assert (d["qc_state"], d["stale"], d["reviews"], d["resolved"]) == ("pending", 1, {"wrong": 1}, 0)
    assert (e["qc_state"], e["stale"], e["reviews"]) == (None, 0, {})


def test_a_page_reads_only_its_documents_with_the_same_values(repo, world):
    everything = {row["id"]: row for row in repo.qc_overview_all(KEY)}
    page = repo.qc_overview_for(KEY, [world["A"], world["D"], _id(), world["A"]])   # 없는 ID·중복 ID
    assert sorted(row["id"] for row in page) == sorted([world["A"], world["D"]])
    for row in page:
        assert row == everything[row["id"]]


def test_a_long_id_list_is_read_in_parts(repo, world, monkeypatch):
    monkeypatch.setattr(DocumentRepository, "_IDS_PER_QUERY", 2)
    ids = [_id(), *world.values(), _id()]
    assert sorted(repo.qc_overview_for(KEY, ids), key=lambda row: row["id"]) == sorted(repo.qc_overview_all(KEY), key=lambda row: row["id"])


def _vm_steps(repo, call) -> int:
    """질의가 SQLite 가상 머신에서 실행한 명령 수. 시간과 달리 장비·부하에 따라 흔들리지 않는다."""
    steps = 0
    real = repo.connect

    @contextmanager
    def counting():
        with real() as conn:
            def tick():
                nonlocal steps
                steps += 1
                return 0
            conn.set_progress_handler(tick, 1)
            yield conn

    repo.connect = counting
    try:
        call()
    finally:
        del repo.connect
    return steps


def _unrelated(repo, count: int) -> None:
    rows = [(_id(), _id()) for _ in range(count)]
    with repo.connect() as conn:
        conn.executemany("INSERT INTO documents (id,name,format,size_bytes,status,created_at,updated_at,source_file,result_file) "
                         "VALUES (?,?,'PDF',1,'completed',?,?,?,?)", [(doc, f"{doc}.pdf", T, T, doc, f"{doc}-{run}.md") for doc, run in rows])
        conn.executemany("INSERT INTO qc_runs (document_id, run_id, rule_version, state, spots_total, high, blocking, created_at, updated_at) "
                         "VALUES (?,?,?,'done',1,0,0,?,?)", [(doc, run, KEY, T, T) for doc, run in rows])
        conn.executemany("INSERT INTO review_requests (document_id, run_id, created_at, updated_at, origin, kind, note, status) "
                         "VALUES (?,?,?,?,'qc','changed','합성','open')", [(doc, run, T, T) for doc, run in rows])


def test_one_document_lookup_does_not_grow_with_unrelated_reviews(repo, world):
    one = lambda: repo.qc_overview_for(KEY, [world["A"]])   # noqa: E731
    everything = lambda: repo.qc_overview_all(KEY)          # noqa: E731
    _unrelated(repo, 200)
    small, small_all = _vm_steps(repo, one), _vm_steps(repo, everything)
    _unrelated(repo, 4000)
    large, large_all = _vm_steps(repo, one), _vm_steps(repo, everything)
    assert large_all > small_all * 10            # 재는 방법이 행 수를 느낀다
    assert large <= small * 1.2, (small, large)  # 관계없는 문서·검수 요청이 20배가 되어도 한 문서 조회는 그대로


def test_sampling_skips_old_results_and_goes_to_the_unjudged_finding(repo, world):
    result = repo.qc_sample(KEY, limit=10, mode="priority", seed=1)
    assert result["population"] == 1
    [item] = result["items"]
    assert item["id"] == world["A"] and item["check"] == "F3"
    assert item["severity"] == "high" and item["kind"] == "changed"
    with repo.connect() as conn:
        _review(conn, item["id"], item["run_id"], "correct", "F3")
    assert not repo.qc_sample(KEY, limit=10, mode="priority", seed=1)["items"]
    assert repo.qc_sample(KEY, limit=10, mode="random", seed=1)["population"] == 1


def test_priority_sampling_spreads_risks_and_keeps_blind_checks(repo):
    with repo.connect() as conn:
        for i in range(100):
            run = _id()
            doc = _doc(conn, run=run)
            if i < 10:
                _ledger(conn, doc, run, settled="no_findings")
            else:
                _ledger(conn, doc, run, findings=("F1",))
                if i > 10:
                    conn.execute("UPDATE qc_findings SET severity='medium', kind='image_unread' WHERE document_id=?", (doc,))
    result = repo.qc_sample(KEY, limit=5, mode="priority", seed=123)
    assert result["population"] == 100 and result["high"] == 1
    items = result["items"]
    assert len({r["id"] for r in items}) == 5
    assert items[0]["kind"] == "changed"
    assert sum(i["kind"] == "no_findings" for i in items) == 1
    assert {i["group_size"] for i in items if i["kind"] == "image_unread"} == {89}
    assert result == repo.qc_sample(KEY, limit=5, mode="priority", seed=123)
    assert result["items"] != repo.qc_sample(KEY, limit=5, mode="priority", seed=124)["items"]
    assert len(repo.qc_sample(KEY, limit=100, mode="random", seed=1)["items"]) == 100


def test_all_finding_types_include_secondary_spots_and_linked_verdicts(repo, world):
    with repo.connect() as conn:
        conn.execute("UPDATE qc_findings SET kind='image_unread',severity='medium' WHERE document_id=? AND finding_id='F3'", (world["A"],))
        run = _id()
        doc = _doc(conn, run=run)
        _ledger(conn, doc, run, findings=("F4", "F5", "F6"))
        _review(conn, doc, run, "open", "F4")
        _review(conn, doc, run, "unclear", "F6")
        conn.execute("UPDATE qc_runs SET spots_total=5 WHERE document_id=?", (doc,))
    result = repo.qc_patterns(KEY, seed=7)
    assert (result["documents"], result["affected"], result["omitted"]) == (2, 2, 2)
    assert result["spots"] == 6
    changed, picture = result["groups"]
    assert (changed["kind"], changed["documents"], changed["open_documents"]) == ("changed", 2, 1)
    assert [changed[k] for k in ("open", "correct", "wrong", "unclear")] == [2, 1, 1, 1]
    assert picture["kind"] == "image_unread" and picture["open"] == 1
    assert picture["examples"]["open"][0]["check"] == "F3"
    assert changed["examples"]["wrong"][0]["check"] == "F2"
    assert all("name" not in item and "data" not in item for item in changed["examples"]["open"])
    assert len(changed["examples"]["open"]) == 1


def test_pattern_examples_are_bounded_and_reproducible(repo):
    with repo.connect() as conn:
        for _ in range(45):
            run = _id()
            doc = _doc(conn, run=run)
            _ledger(conn, doc, run, findings=("F1", "F2"))
    result = repo.qc_patterns(KEY, seed=8)
    group, = result["groups"]
    assert (group["documents"], group["open"]) == (45, 90)
    assert len({x["id"] for x in group["examples"]["open"]}) == 5
    assert repo.qc_patterns(KEY, seed=8) == result
    assert repo.qc_patterns(KEY, seed=9)["groups"] != result["groups"]
