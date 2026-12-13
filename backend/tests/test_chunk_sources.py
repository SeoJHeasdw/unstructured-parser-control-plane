"""청크 출처(source_spans)와 청크에 붙는 검수 항목(E5).

청크의 start·end는 하이라이트로 옮겨 갈 범위다. 청크 글에 실제로 들어간 결과 Markdown 구간은 source_spans에 따로 있다:
복사해 넣은 표 머리행도 출처이고, 버린 그림 줄은 출처가 아니다. 자동 대조·검수 항목은 이 구간과 겹칠 때만 그 청크에 붙는다.
"""
import re
import time

import pytest
from fastapi.testclient import TestClient

from app.chunk_qc import annotate
from app.chunking import SAMPLES, STRATEGY_KINDS, Source, run_strategy
from app.config import Settings
from main import create_app

TABLE = "# 보관 조건\n\n| 항목 | 값 |\n|---|---|\n| 온도 | -70 |\n| 습도 | 40 |\n| 압력 | 1.0 |\n"
HEADER_LINE = 3   # '| 항목 | 값 |'
PICTURE = "첫 문단 글입니다.\n\n<!-- image -->\n\n둘째 문단 글입니다.\n"
PICTURE_LINE = 3


def _wrong(line: int, line_end: int | None = None, fid: str = "Fa1b2c3d4e5f6") -> dict:
    return {"key": "S1", "id": fid, "severity": "high", "kind": "changed", "message": "틀림", "line": line, "line_end": line_end or line,
            "review": {"id": 1, "status": "wrong"}}


def _counts(text: str, spec: dict, findings: list[dict]) -> list[int]:
    result = run_strategy(Source(text), spec)
    annotate([result], text, findings, [])
    return [chunk.get("qc_total", 0) for chunk in result["chunks"]]


# ---------------------------------------------------------------- E5 두 정답

def test_e5_a_wrong_header_row_reaches_every_chunk_that_copied_it():
    spec = {"kind": "element", "params": {"table": "rows", "table_rows": 1}}
    result = run_strategy(Source(TABLE), spec)
    rows = [chunk for chunk in result["chunks"] if chunk["kind"] == "table"]
    assert len(rows) == 3 and all("| 항목 | 값 |\n|---|---|" in chunk["text"] for chunk in rows)
    assert _counts(TABLE, spec, [_wrong(HEADER_LINE)])[-3:] == [1, 1, 1]


def test_e5_a_dropped_picture_line_is_not_charged_to_the_surrounding_text():
    spec = {"kind": "element", "params": {"image": "drop"}}
    result = run_strategy(Source(PICTURE), spec)
    assert len(result["chunks"]) == 1 and "image" not in result["chunks"][0]["text"]
    assert _counts(PICTURE, spec, [_wrong(PICTURE_LINE)]) == [0]
    assert _counts(PICTURE, spec, [_wrong(1)]) == [1]   # 남은 본문의 판정은 그대로 붙는다


def test_a_kept_picture_still_carries_its_finding():
    spec = {"kind": "element", "params": {"image": "caption"}}
    text = PICTURE.replace("<!-- image -->", "![배치도 A-3](a.png)")
    assert sum(_counts(text, spec, [_wrong(PICTURE_LINE)])) == 1


def test_markdown_table_split_copies_the_header_and_its_findings():
    rows = "\n".join(f"| 항목{i:02d} | 값 {i * 7} |" for i in range(60))
    text = f"# 큰 표\n\n| 항목 | 값 |\n|---|---|\n{rows}\n"
    spec = {"kind": "markdown", "params": {"size": 300}}
    result = run_strategy(Source(text), spec)
    tables = [chunk for chunk in result["chunks"] if "table-split" in chunk["flags"]]
    assert len(tables) > 2
    counts = _counts(text, spec, [_wrong(3)])
    assert all(counts[chunk["index"]] == 1 for chunk in tables), counts


def test_one_finding_counts_once_in_a_chunk_even_across_two_spans():
    spec = {"kind": "element", "params": {"table": "rows", "table_rows": 1}}
    result = run_strategy(Source(TABLE), spec)
    annotate([result], TABLE, [_wrong(HEADER_LINE, HEADER_LINE + 2)], [])   # 머리행부터 첫 행까지
    first = [chunk for chunk in result["chunks"] if chunk["kind"] == "table"][0]
    assert first["qc_total"] == 1 and len(first["qc"]) == 1 and first["qc_counts"] == {"wrong": 1, "unclear": 0, "open": 0}


def test_chunks_without_spans_fall_back_to_their_range_and_say_it_is_approximate():
    result = run_strategy(Source(PICTURE), {"kind": "element", "params": {"image": "drop"}})
    for chunk in result["chunks"]:
        del chunk["source_spans"]   # 출처 구간이 생기기 전 결과
    annotate([result], PICTURE, [_wrong(PICTURE_LINE)], [])
    chunk = result["chunks"][0]
    assert chunk["qc_total"] == 1 and chunk["qc_approx"] is True


def test_regions_come_from_the_spans_too():
    """버린 그림만 있는 쪽은 청크가 덮는 쪽이 아니다."""
    text = "첫 문단 글입니다.\n\n<!-- image -->\n\n둘째 문단 글입니다.\n"
    locations = [{"start_line": 1, "end_line": 1, "page": 1}, {"start_line": 3, "end_line": 3, "page": 2},
                 {"start_line": 5, "end_line": 5, "page": 3}]
    result = run_strategy(Source(text), {"kind": "element", "params": {"image": "drop"}})
    annotate([result], text, [], locations)
    assert result["chunks"][0]["regions"] == [{"page": 1}, {"page": 3}]


# ---------------------------------------------------------------- 출처 계약: 모든 전략·합성 예시

def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


@pytest.mark.parametrize("sample", sorted(SAMPLES))
@pytest.mark.parametrize("kind", STRATEGY_KINDS)
def test_every_chunk_names_the_markdown_it_was_made_from(sample, kind):
    text = SAMPLES[sample]["text"]
    params = {"size": 300} | ({"table": "rows", "table_rows": 2} if kind in ("element", "parent_child", "page") else {})
    result = run_strategy(Source(text), {"kind": kind, "params": params}, embed=lambda texts: [[1, 0] for _ in texts],
                          context=lambda src, units, options: (set(), "test"))
    for chunk in result["chunks"]:
        spans = chunk["source_spans"]
        assert spans, chunk
        body = _norm(chunk["text"])
        for span in spans:
            assert 0 <= span["start"] < span["end"] <= len(text) and span["role"] in ("body", "header", "caption", "image", "derived"), span
            assert chunk["start"] <= span["start"] or span["role"] in ("header", "caption"), (span, chunk["start"])
            if span["role"] in ("body", "header", "caption"):
                piece = "\n".join(line.strip() for line in text[span["start"]:span["end"]].split("\n"))
                assert _norm(piece) in body, (span, piece, chunk["text"])
        assert [span["start"] for span in spans] == sorted(span["start"] for span in spans)


# ---------------------------------------------------------------- API: 저장된 실행·검수 요청으로 끝까지

@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as test_client:
        yield test_client


def _upload(client, name: str, data: bytes, options: dict | None = None) -> tuple[str, str]:
    doc = client.post("/api/live/documents", files={"file": (name, data, "application/octet-stream")}).json()
    assert client.post(f"/api/live/documents/{doc['id']}/process", json=options).status_code == 202
    for _ in range(300):
        if client.get(f"/api/live/documents/{doc['id']}").json()["status"] != "processing":
            break
        time.sleep(0.05)
    return doc["id"], client.get(f"/api/live/documents/{doc['id']}/runs").json()["runs"][0]["run_id"]


def test_e5_through_the_api_a_review_on_the_header_reaches_every_row_chunk(client):
    doc_id, run_id = _upload(client, "보관 조건.md", TABLE.encode("utf-8"))
    review = client.post("/api/live/reviews", json={"document_id": doc_id, "run_id": run_id, "line": HEADER_LINE, "note": "머리행 단위 틀림"})
    assert review.status_code in (200, 201), review.text
    assert client.patch(f"/api/live/reviews/{review.json()['id']}", json={"status": "wrong"}).status_code == 200
    body = client.post("/api/retrieval/chunk", json={"source": {"doc_id": doc_id},
                                                     "strategies": [{"kind": "element", "params": {"table": "rows", "table_rows": 1}}]}).json()
    assert body["source"]["run_id"] == run_id
    tables = [chunk for chunk in body["results"][0]["chunks"] if chunk["kind"] == "table"]
    assert [chunk.get("qc_counts", {}).get("wrong") for chunk in tables] == [1, 1, 1]
    assert all({"start", "end", "role"} <= set(span) for chunk in tables for span in chunk["source_spans"])


def test_a_chosen_run_pins_text_spans_and_findings_to_that_run(client):
    doc_id, first = _upload(client, "메모.txt", "첫 판 LOT-1\n".encode("utf-8"))
    client.post(f"/api/live/documents/{doc_id}/process", json=None)
    for _ in range(300):
        if client.get(f"/api/live/documents/{doc_id}").json()["status"] != "processing":
            break
        time.sleep(0.05)
    runs = [run["run_id"] for run in client.get(f"/api/live/documents/{doc_id}/runs").json()["runs"]]
    assert first in runs and len(runs) == 2
    spec = [{"kind": "fixed", "params": {"size": 64}}]
    latest = client.post("/api/retrieval/chunk", json={"source": {"doc_id": doc_id}, "strategies": spec}).json()["source"]
    pinned = client.post("/api/retrieval/chunk", json={"source": {"doc_id": doc_id, "run_id": first}, "strategies": spec}).json()["source"]
    assert latest["run_id"] == runs[0] and pinned["run_id"] == first and pinned["is_stale"] is True and latest["is_stale"] is False
    for run in ("0" * 32, "not-a-run"):
        response = client.post("/api/retrieval/chunk", json={"source": {"doc_id": doc_id, "run_id": run}, "strategies": spec})
        assert response.status_code == 404 and "실행" in response.json()["detail"]
