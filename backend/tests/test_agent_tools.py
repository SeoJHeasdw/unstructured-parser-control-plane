"""작업 에이전트 도구(MCP·CLI): 실제 HTTP 서버를 임시 저장소로 띄워 합성 파일로 검증한다."""
import io
import json
import hashlib
import os
from contextlib import contextmanager
from pathlib import Path
import re
import threading
import time
import unicodedata

import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.agent import codes
from app.agent.client import Api, ApiError, ServerDown
from app.agent.mcp import TOOLS, serve
from app.agent.ops import TOOL_ARGS, Ops
from app.config import Settings
from app.parsing import FIDELITY_FAILED_WARNING, PDF_OCR_WARNING, PREPARE_FALLBACK_WARNING
from main import create_app
from tests.raw_upload import raw

DOCS = Path(__file__).resolve().parents[2] / "docs"


@contextmanager
def _test_server(runtime, monkeypatch):
    app = create_app(Settings(runtime_dir=runtime))
    if os.environ.get("DOCOPS_TEST_TRANSPORT") == "asgi":
        # 같은 API·multipart·워커를 쓰되, loopback bind가 제한된 환경에서만 전송을 바꾼다.
        url = "http://127.0.0.1:18888"
        with TestClient(app) as client:
            def send(api, method, target, body=None, headers=None, timeout=None, digest=False):
                if not target.startswith(url + "/"):
                    raise ConnectionRefusedError()
                response = client.request(method, target[len(url):], content=body, headers=headers)
                if response.is_error:
                    raise ApiError(response.status_code, response.json().get("detail", ""))
                data = hashlib.sha256(response.content).hexdigest() if digest else response.content
                return response.status_code, response.headers, data
            monkeypatch.setattr(Api, "_send", send)
            yield url
        return
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


@pytest.fixture()
def live(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    docs = tmp_path / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / "a.txt").write_text("교정 주기는 12개월이다.\n허용 오차 ±0.5 °C\n", encoding="utf-8")
    (docs / "sub" / "온도기록.csv").write_text("시각,온도\n09:00,-70.1\n10:00,-69.8\n", encoding="utf-8")
    (docs / "~$잠금.docx").write_bytes(b"lock")
    (docs / "empty.txt").write_bytes(b"")
    (docs / "보고서.hwp").write_bytes(b"HWP Document File")
    outside = tmp_path / "outside.txt"
    outside.write_text("밖", encoding="utf-8")
    with _test_server(runtime, monkeypatch) as url:
        ops = Ops(runtime, api=Api(base_url=url), roots=[docs], wait_seconds=20)
        try:
            yield {"ops": ops, "docs": docs, "outside": outside, "runtime": runtime, "url": url}
        finally:
            ops.close()


def _forget_qc(runtime) -> None:
    import sqlite3
    with sqlite3.connect(runtime / "documents.sqlite3") as conn:
        conn.execute("DELETE FROM qc_findings")
        conn.execute("DELETE FROM qc_runs")


def call(ops: Ops, name: str, **args) -> str:
    text, _ = ops.call(name, args)
    return text


def test_warning_codes_follow_backend_messages():
    pairs = codes.warning_codes([PDF_OCR_WARNING, FIDELITY_FAILED_WARNING, PREPARE_FALLBACK_WARNING,
                                 "본문 글자나 표가 추출되지 않은 PDF 페이지: 3, 5", "알 수 없는 경고"], None)
    assert pairs == [("ocr-off", ""), ("fid-skip", ""), ("prep-fallback", ""), ("empty-pg", "p3 p5"), ("other", "")]
    fidelity = {"findings": [{"code": "merged_cells", "severity": "warning", "message": "병합 셀 2개"},
                             {"code": "hidden_sheets", "severity": "info", "message": "숨긴 시트 1개"}]}
    assert codes.warning_codes(["병합 셀 2개"], fidelity) == [("merged", "")]
    assert codes.verdict("completed", [("ocr-off", "")]) == "warn"
    assert codes.verdict("completed", []) == "ok"


def test_code_tables_are_documented():
    contract = (DOCS / "API_AND_DATA_CONTRACT.md").read_text(encoding="utf-8")
    guide = (DOCS / "AGENT_TOOLS.md").read_text(encoding="utf-8")
    for backend_code, short in codes.ERROR_CODES.items():
        assert f"`{backend_code}`" in contract
        assert f"`{short}`" in guide, short
    for short in [*codes.FIDELITY_CODES.values(), *(s for _, s in codes._WARNING_PREFIXES), *codes.SKIP_CODES]:
        assert f"`{short}`" in guide, short
    # 모델이 코드를 추측해 풀지 않도록 모든 실패·경고 코드에 한 줄 설명이 있어야 한다
    for short in [*codes.ERROR_CODES.values(), "unknown", *codes.FIDELITY_CODES.values(), *(s for _, s in codes._WARNING_PREFIXES), "svg", "other"]:
        assert short in codes.MEANINGS, short
    # 사람이 옮겨 치는 코드: ASCII 소문자·숫자·하이픈만
    for short in [*codes.ERROR_CODES.values(), *codes.FIDELITY_CODES.values(), *codes.SKIP_CODES]:
        assert re.fullmatch(r"[a-z][a-z0-9-]*", short), short


def test_runtime_marker_on_every_response(tmp_path):
    settings = Settings(runtime_dir=tmp_path)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/health").headers["x-docops-runtime"] == settings.runtime_id
        refused = client.get("/api/live/documents", headers={"Origin": "http://evil.example"})
        assert refused.status_code == 403
        assert refused.headers["x-docops-runtime"] == settings.runtime_id
        # 작업 에이전트 기록도 로컬 화면에서만 읽는다
        assert client.get("/api/agent/activity", headers={"Origin": "http://evil.example"}).status_code == 403
        assert client.get("/api/agent/activity", headers={"Origin": "http://127.0.0.1:5173"}).status_code == 200


def test_discovery_matches_runtime(live):
    settings_id = Settings(runtime_dir=live["runtime"]).runtime_id
    port = int(live["url"].rsplit(":", 1)[1])
    api = Api(runtime_id=settings_id)
    api_ports = range(port, port + 1)
    import app.agent.client as client_module
    original = client_module.PORTS
    client_module.PORTS = api_ports
    try:
        assert api.discover() == live["url"]
        with pytest.raises(ServerDown):  # 다른 저장소의 서버는 고르지 않는다
            Api(runtime_id="0" * 64).discover()
    finally:
        client_module.PORTS = original


def test_parse_folder_summary_and_drilldown(live):
    ops, docs = live["ops"], live["docs"]
    status = call(ops, "status")
    assert "서버:" in status and "한 번에 12,000자" in status
    listing = call(ops, "files")
    assert "처리 가능한 파일 2개" in listing
    assert "lock1" in listing and "empty1" in listing and "ext-hwp1" in listing

    first = call(ops, "parse", target=str(docs))
    assert first.startswith("결과: B1 끝 — 2건: 경고 없음 2"), first
    assert "verify" in first.splitlines()[1]  # 다음 할 일은 원본 대조
    assert "건너뜀: " in first and "처리 경로 없는 확장자 hwp 1" in first and "Office 잠금 파일 1" in first
    assert "D1 txt 경고 없음 · a.txt" in first and "D2 csv 경고 없음 · 온도기록.csv" in first
    assert "타이핑용" not in first

    again = call(ops, "parse", path=str(docs))  # 인자 이름 변형도 받는다
    assert "이미 처리해 다시 하지 않은 문서 2건" in again
    assert len(ops.documents()) == 2  # 같은 파일을 다시 올리지 않는다

    reparsed = call(ops, "parse", target="D1")
    assert "이전 실행과 비교: 1건 중 같음 1, 바뀜 0" in reparsed
    assert "두 실행의 본문과 경고가 같습니다" in call(ops, "compare", id="d-1")

    detail = call(ops, "doc", document_id="1")
    assert detail.startswith("결과: D1 경고 없음")
    assert "원문 대조: http://127.0.0.1:" in detail and "review=source" in detail
    by_name = call(ops, "doc", id="온도기록")
    assert by_name.startswith("결과: D2")
    found = call(ops, "read", id="D1", find="허용 오차")
    assert "\n2: 허용 오차 ±0.5 °C" in found

    gone = call(ops, "report")
    assert gone.startswith("결과: 실패 (bad-arg)") and "verdicts" in gone  # 보고서 도구는 없앴다


def test_errors_are_coded_and_logged(live):
    ops = live["ops"]
    outside = call(ops, "parse", target=str(live["outside"]))
    assert outside.startswith("결과: 실패 (outside)")
    assert call(ops, "doc", id="D99").startswith("결과: 실패 (not-found)")
    assert call(ops, "parse").startswith("결과: 실패 (bad-arg)")
    assert call(ops, "nonexistent").startswith("결과: 실패 (bad-arg)")
    call(ops, "doc", id="D99")
    repeated = call(ops, "doc", id="D99")  # 바로 앞과 같은 호출: 막거나 경고하지 않고 기록에만 남긴다
    assert repeated.startswith("결과: 실패 (not-found)")
    entries = [json.loads(line) for line in (live["runtime"] / "agent" / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    kinds = [entry["kind"] for entry in entries]
    assert kinds == ["outside", "not-found", "bad-arg", "bad-arg", "not-found", "not-found"]
    assert entries[-1]["repeat"] is True
    assert entries[-1]["text"] == repeated and entries[-1]["session"] == ops.session and entries[-1]["docs"] == []


def test_many_files_start_without_asking(live):
    ops, folder = live["ops"], live["docs"] / "많음"
    folder.mkdir()
    for index in range(60):
        (folder / f"{index:02}.txt").write_text(f"문서 {index}", encoding="utf-8")
    ops.wait_seconds = 60
    started = call(ops, "parse", target=str(folder), confirm="false")  # 이전 안내를 따르는 모델이 보내도 시작한다
    assert started.startswith("결과: B1 끝 — 60건")


def test_folder_parse_keeps_the_source_ledger(live, monkeypatch):
    """폴더를 parse 하면 콘솔이 그 폴더를 원천으로 지난번과 비교·반영하고, 그 문서들을 파싱한다."""
    ops, docs = live["ops"], live["docs"]
    monkeypatch.setenv("DOCOPS_AGENT_ROOTS", str(docs))
    first = call(ops, "parse", target=str(docs))
    lines = first.splitlines()
    assert lines[0].startswith("결과: B1 끝 — 2건: 경고 없음 2"), first
    assert lines[2] == "원천 장부: 'docs' 비교 #1 — 추가 4", first  # ~$잠금 파일은 원천 장부에도 넣지 않는다
    assert "처리 경로 없는 확장자 hwp 1" in first and "0바이트 1" in first
    assert "D1 txt 경고 없음 · a.txt" in first

    (docs / "a.txt").write_text("교정 주기는 6개월이다.\n", encoding="utf-8")
    (docs / "새 문서.txt").write_text("새로 받은 문서", encoding="utf-8")
    second = call(ops, "parse", target=str(docs))
    assert "원천 장부: 'docs' 비교 #2 — 추가 1, 변경 1, 그대로 3" in second, second
    assert "이미 처리해 다시 하지 않은 문서 1건 포함" in second and "3건" in second.splitlines()[0]

    (docs / "sub" / "온도기록.csv").unlink()
    third = call(ops, "parse", target=str(docs))
    assert "사라짐 1" in third and "주의: 사라진 파일 1건(지난번 5건의 20%)은 삭제로 기록하지 않았습니다" in third, third

    (docs / "sub" / "다른.txt").write_text("하위 폴더", encoding="utf-8")
    nested = call(ops, "parse", target=str(docs / "sub"))
    assert "원천 장부: 원천 'docs' 폴더의 하위 폴더라 장부와 비교하지 않고 파싱합니다" in nested, nested
    pattern = call(ops, "parse", target="*.txt")
    assert "원천 장부" not in pattern


def test_folder_ledger_does_not_fail_when_the_compare_was_applied_meanwhile(tmp_path):
    """비교가 ready로 보인 뒤 반영 요청 전에 다른 쪽이 반영하면(400) 묶음을 실패로 끝내지 않고 다음 회차에 결과를 본다."""
    class Stub:
        base, fixed = None, True

        def __init__(self):
            self.states = ["ready", "applied"]

        def get(self, path, **params):
            assert path == "/api/live/sources/a/scans/s1", path
            return {"state": self.states.pop(0), "counts": {"missing_alert": False}, "base_scan_id": None}

        def post(self, path, payload=None, timeout=None):
            raise ApiError(400, "판정이 끝난 비교만 반영할 수 있습니다.")

    ops = Ops(tmp_path, api=Stub(), roots=[tmp_path])
    batch = {"items": [], "reparse": False, "ledger": {"path": str(tmp_path), "source": "a", "name": "A", "scan": "s1", "seq": 1,
                                                       "state": "comparing", "tries": 0, "progress": {}, "waiting": ""}}
    ops._ledger_step(batch)
    assert batch["ledger"]["state"] == "comparing" and not batch["items"]


def test_decomposed_korean_names_are_reused(live):
    ops, docs = live["ops"], live["docs"]
    name = unicodedata.normalize("NFD", "분해형_이름.txt")
    (docs / name).write_text("본문", encoding="utf-8")
    call(ops, "parse", target=name)
    assert unicodedata.is_normalized("NFC", ops.documents()[-1]["name"])
    call(ops, "parse", target="*.txt")
    assert len(ops.documents()) == 2  # a.txt + 분해형 이름(다시 올리지 않음)


def test_mcp_stdio_protocol(live):
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "docs", "arguments": "{\"state\": \"전체\"}"}},
        {"jsonrpc": "2.0", "id": 4, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}},
        {"jsonrpc": "2.0", "id": 5, "method": "resources/list"},
    ]
    stdin = io.BytesIO(b"".join(json.dumps(r, ensure_ascii=False).encode("utf-8") + b"\n" for r in requests) + b"not json\n")
    stdout = io.BytesIO()
    serve(live["ops"], stdin, stdout)
    replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert [reply.get("id") for reply in replies] == [1, 2, 3, 4, 5, None]
    assert replies[0]["result"]["protocolVersion"] == "2025-06-18"
    assert [tool["name"] for tool in replies[1]["result"]["tools"]] == list(TOOL_ARGS)
    assert replies[2]["result"]["content"][0]["text"].startswith("결과: '") or "문서" in replies[2]["result"]["content"][0]["text"]
    assert replies[3]["result"]["protocolVersion"] == "2025-11-25"
    assert replies[4]["error"]["code"] == -32601
    assert replies[5]["error"]["code"] == -32700


def test_tool_schemas_stay_flat():
    """중형 모델용: 인자는 한 단계, 필수 1개 이하, 형식은 string·integer·boolean만."""
    for tool in TOOLS:
        schema = tool["inputSchema"]
        assert len(schema.get("required", [])) <= 1, tool["name"]
        for prop in schema["properties"].values():
            assert prop["type"] in ("string", "integer", "boolean"), tool["name"]
        assert list(schema["properties"]) == TOOL_ARGS[tool["name"]]


def test_interrupted_upload_is_not_sent_again(tmp_path, monkeypatch):
    api = Api()
    monkeypatch.setattr(api, "discover", lambda: "http://127.0.0.1:8000")
    methods = []

    def lose_response(method, *args):
        methods.append(method)
        raise ConnectionResetError()

    monkeypatch.setattr(api, "_send", lose_response)
    source = tmp_path / "one.txt"
    source.write_bytes(b"one")
    with pytest.raises(ServerDown, match="완료 여부"):
        api.upload(source, source.name)
    assert methods == ["POST"]
    with pytest.raises(ServerDown):
        api.get("/api/health")
    assert methods == ["POST", "GET", "GET"]


def test_activity_tail_handles_split_utf8_and_partial_records(tmp_path):
    from app.routers.agent import _calls

    path = tmp_path / "calls.jsonl"
    rows = [json.dumps({"tool": "first"}), json.dumps({"tool": "중간" * 30000}, ensure_ascii=False),
            "null", json.dumps({"tool": "latest"}), '{"unfinished":']
    path.write_bytes("\r\n".join(rows).encode("utf-8"))
    assert [entry["tool"] for entry in _calls(path, 2)] == ["latest", "중간" * 30000]


def test_locked_state_write_reports_failure_and_unlocks(tmp_path, monkeypatch):
    import app.agent.ops as ops_module
    from app.agent.ops import Store

    store = Store(tmp_path)
    with store.locked():
        store.save("batches", {"n": 1})
        with monkeypatch.context() as patch:
            def denied(*args):
                raise PermissionError("locked")
            patch.setattr(ops_module.os, "replace", denied)
            patch.setattr(ops_module.time, "sleep", lambda _: None)
            with store.locked(), pytest.raises(PermissionError):
                store.save("batches", {"n": 2})
    assert store.load("batches", {}) == {"n": 1}
    with store.locked():
        store.save("batches", {"n": 3})
    assert store.load("batches", {}) == {"n": 3}


def test_same_name_size_and_mtime_still_require_matching_bytes(live):
    import os
    ops, docs = live["ops"], live["docs"]
    first = docs / "결과.txt"
    second = docs / "sub" / first.name
    first.write_bytes(b"sample A")
    second.write_bytes(b"sample B")
    # First source was uploaded via the UI, so the agent has no registry entry for it.
    ops.api.upload(first, first.name)
    call(ops, "parse", target=str(second))
    rows = ops.documents()
    assert len(rows) == 2
    assert ops.api.get(f"/api/live/documents/{rows[1]['id']}/result")["markdown"] == "sample B"
    call(ops, "parse", target=str(second))
    assert len(ops.documents()) == 2
    stamp = second.stat()
    second.write_bytes(b"sample C")
    os.utime(second, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    call(ops, "parse", target=str(second))
    rows = ops.documents()
    assert len(rows) == 3
    assert ops.api.get(f"/api/live/documents/{rows[2]['id']}/result")["markdown"] == "sample C"


def test_named_batches_summarize_and_resume_once(live, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    ops = live["ops"]
    second = Ops(live["runtime"], api=Api(base_url=live["url"]), roots=ops.roots, wait_seconds=10)
    try:
        # Two CLI processes can submit before either connection gets a worker.
        with monkeypatch.context() as pause:
            pause.setattr(Ops, "_ensure_pump", lambda self: None)
            pause.setattr(ops, "wait_seconds", 0)
            pause.setattr(second, "wait_seconds", 0)
            assert "진행 중 B1" in call(ops, "parse", target="a.txt")
            assert "진행 중 B1" in call(second, "parse", target="a.txt")
            assert "진행 중 B2" in call(second, "parse", target="*.csv")
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(ops.wait, "B1")
            last = pool.submit(second.wait, "B2")
            assert first.result(timeout=15).startswith("결과: B1 끝 — 1건")
            assert last.result(timeout=15).startswith("결과: B2 끝 — 1건")
        assert len(ops.documents()) == 2
        assert all(len(ops.runs(d["id"])) == 1 for d in ops.documents())
        call(ops, "parse", target="D1")
        again = second.wait("B1")
        assert again.startswith("참고: 이미 끝난 묶음입니다") and "결과: B1 끝" in again
        assert ops.call("wait", {"batch": "B999"})[1]
    finally:
        second.close()


def test_uncertain_request_is_recovered_without_replaying(live):
    ops = live["ops"]
    item = {"path": str(live["docs"] / "a.txt"), "doc": None, "state": "file", "note": ""}
    batch = {"n": 1, "target": "a.txt", "started": "2026-01-01T00:00:00+00:00", "finished": None, "reparse": False,
             "items": [item], "skips": {}, "error": ""}
    ops.store.save("batches", {"next": 2, "items": [batch]})
    marker = {**item, "state": "error", "note": "upload-unknown"}
    (ops.store.dir / "pump.jsonl").write_text(json.dumps([1, 0, marker]) + "\n[1,", encoding="utf-8")
    text = ops.wait("B1")
    assert text.startswith("결과: B1 끝 — 0건 / 등록·처리 요청 오류 1건")
    assert "요청 오류: upload-unknown 1" in text
    assert ops.documents() == []


def test_file_resolution_and_paging(live):
    ops, docs = live["ops"], live["docs"]
    for n in range(32):
        (docs / "sub" / f"[합성] {n:02}.txt").write_text("샘플", encoding="utf-8")
    assert len(ops.resolve("sub/[합성] 01.txt")[0]) == 1
    assert len(ops.resolve("**/*.txt")[0]) == 34
    assert "offset=30" in ops.files("sub")
    assert "[합성] 30.txt" in ops.files("sub", 30)
    # A misspelled path containing directories must never be replaced with a same-name file elsewhere.
    assert ops.call("parse", {"target": "typo/a.txt"})[1]
    assert ops.call("parse", {"target": "a.txt", "preview_only": True})[1]
    assert len(ops.documents()) == 0
    call(ops, "parse", target="a.txt")
    call(ops, "parse", target="*.csv")


def test_folder_link_cannot_register_an_outside_file(live):
    link = live["docs"] / "연결.txt"
    try:
        link.symlink_to(live["outside"])
    except OSError:
        pytest.skip("파일 링크 생성 권한 없음")
    ops = live["ops"]
    assert ops.call("parse", {"target": str(link)})[1]
    assert link.name not in ops.files()
    item = {"path": str(link), "doc": None, "state": "file", "note": ""}
    ops._register_item(item, {"roots": [str(live["docs"])]}, {})
    assert item["note"] == "outside" and ops.documents() == []


def test_long_line_match_chunk_stats_and_probe(live):
    ops = live["ops"]
    receipt = ops.status(check="connection")
    assert re.fullmatch("DOCOPS-CHECK-[0-9a-f]{12}", receipt)
    assert receipt != ops.status(check="connection")
    (live["docs"] / "long.md").write_text("가" * 5000 + "구매 승인 번호 759\n\n|A|B|\n|---|---|\n|12|17|", encoding="utf-8")
    call(ops, "parse", target="long.md")
    assert "구매 승인 번호 759" in ops.read("D1", find="구매 승인")
    assert "가" * 100 in ops.read("D1")
    assert ops.call("read", {"id": "D1", "find": "가", "page": 1})[1]
    lines = ops.chunk("D1", size=64).splitlines()
    assert lines[0] == "결과: D1 청킹 비교(목표 64 추정 토큰)"
    assert [line.split(":")[0] for line in lines[2:]] == ["fixed", "recursive", "element"]
    assert all("나뉜 표" in line for line in lines[2:])
    assert ops.call("chunk", {"id": "D1", "strategy": "semantic"})[1]
    assert ops.call("chunk", {"id": "D1", "size": 0})[1]


def test_model_evidence_requires_result_from_tool_and_exact_final_text():
    from app.agent.diagnostics import model_evidence

    receipt = "DOCOPS-CHECK-aabbccddeeff"
    used = {"part": {"type": "tool", "tool": "docops_status",
                     "state": {"status": "completed", "input": {"check": "connection"}, "output": receipt}}}
    say = {"part": {"type": "text", "text": receipt}}
    def run(*events):
        return model_evidence("\n".join(json.dumps(e) for e in events))[0]
    assert run(used, say)
    assert not run(say)
    assert not run(say, used)
    assert not run(used, used, say)
    assert not run(used, {"part": {"type": "text", "text": "확인했어요"}})
    assert not run(used, say, {"type": "error"})
    error = {"type": "error", "error": {"data": {"statusCode": 503, "message": "internal-secret"}}}
    ok, message = model_evidence(json.dumps(error))
    assert not ok and "503" in message and "internal-secret" not in message


def test_workspace_and_real_stdio_doctor_stages(tmp_path, monkeypatch, capsys):
    import sys
    from docops import init_workspace
    from app.agent.diagnostics import doctor

    workspace = tmp_path / "한글 작업"
    workspace.mkdir()
    entry = DOCS.parent / "backend" / "docops.py"
    config = workspace / "opencode.json"
    config.write_text(json.dumps({"model": "company/test", "provider": {"company": {"name": "test"}}}), encoding="utf-8")
    (workspace / "AGENTS.md").write_text("현장 지침", encoding="utf-8")
    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("DOCOPS_API_URL", "http://127.0.0.1:1")
    assert init_workspace([str(workspace), "--roots", str(tmp_path)]) == 0
    before = json.loads(config.read_text(encoding="utf-8"))
    assert init_workspace([str(workspace)]) == 0
    assert json.loads(config.read_text(encoding="utf-8")) == before
    assert before["model"] == "company/test" and before["provider"]["company"]["name"] == "test"
    assert before["mcp"]["docops"]["command"] == [sys.executable, str(entry), "mcp"]
    assert (workspace / "AGENTS.md").read_text(encoding="utf-8") == "현장 지침"
    assert before["instructions"] == ["DOCOPS_GUIDE.md"]
    assert doctor([str(workspace)], entry) == 1
    message = capsys.readouterr().out
    assert "[PASS mcp]" in message and "[FAIL console]" in message


def test_large_batch_runs_all_upload_rounds(live, monkeypatch):
    monkeypatch.setattr("app.agent.ops.UPLOADS_PER_ROUND", 20)
    ops = live["ops"]
    folder = live["docs"] / "묶음"
    folder.mkdir()
    for index in range(75):
        (folder / f"{index:03}.txt").write_text(f"합성 문서 {index}", encoding="utf-8")
    ops.wait_seconds = 60
    summary = ops.parse(str(folder))
    assert summary.startswith("결과: B1 끝 — 75건: 경고 없음 75")
    assert "… 외 25건은 docs 로 보세요." in summary
    assert len(ops.documents()) == 75
    assert "before=D36" in ops.docs()
    assert "D35 " in ops.docs(before="D36")


def test_page_read_excludes_interleaved_locations(live, monkeypatch):
    ops = live["ops"]
    call(ops, "parse", target="a.txt")
    monkeypatch.setattr(ops, "run_detail", lambda *args: {
        "markdown": "첫 쪽 제목\n둘째 쪽 내용\n첫 쪽 보충",
        "locations": [{"page": 1, "start_line": 1, "end_line": 1},
                      {"page": 1, "start_line": 3, "end_line": 3}]
    })
    excerpt = ops.read("D1", page=1)
    assert "\n1: 첫 쪽 제목" in excerpt and "\n3: 첫 쪽 보충" in excerpt and "둘째 쪽 내용" not in excerpt


def test_verify_source_flag_and_verdicts_close_the_review_loop(live):
    """에이전트가 원본과 대조해 사람이 볼 곳을 올리고, 사람이 판정한 결과를 다시 읽는다."""
    ops = live["ops"]
    call(ops, "parse", target="a.txt")
    clean = call(ops, "verify", id="D1")
    assert clean.startswith("결과: D1 원본 대조 — 의심 0곳, 원본 글자의 100%를 결과에서 찾음"), clean
    # 파서가 기호를 잃은 상황을 결과 파일로 흉내 낸다(임시 저장소).
    result = next((live["runtime"] / "results").glob("*.md"))
    result.write_text(result.read_text(encoding="utf-8").replace("±0.5", "0.5"), encoding="utf-8")
    call(ops, "parse", target="D1")  # 다시 파싱하면 원래대로 돌아오므로, 새 실행 결과를 다시 흉내 낸다
    latest = max((live["runtime"] / "results").glob("*.md"), key=lambda path: path.stat().st_mtime)
    latest.write_text(latest.read_text(encoding="utf-8").replace("±0.5", "0.5"), encoding="utf-8")
    _forget_qc(live["runtime"])  # 파싱 직후 만든 원장은 바꾸기 전 결과로 계산됐다: 원장을 비워 바꾼 결과로 다시 대조하게 한다
    flagged = call(ops, "verify", id="D1")
    assert "의심 1곳(높음 1" in flagged and "S1 [높음] 2줄 → 결과 줄 2" in flagged, flagged
    assert "원본: 허용 오차 ±0.5 °C" in flagged and "결과: 허용 오차 0.5 °C" in flagged
    original = call(ops, "source", id="D1", find="±0.5")
    assert "[2줄] 허용 오차 ±0.5 °C" in original
    paired = call(ops, "source", id="D1")
    assert "\n2줄: 허용 오차 ±0.5 °C" in paired and 'read(id="D1")' in paired
    missing = call(ops, "read", id="D1", find="±")
    assert "결과 본문에 '±'가 없습니다" in missing and 'source(id="D1", find="±")' in missing

    created = call(ops, "flag", id="D1", spot="s1", note="±가 결과에서 빠짐")
    assert created.startswith("결과: 검수 요청을 올렸습니다 — V1 · D1 결과 줄 2"), created
    assert "check=V1" in created and "line=2" in created
    assert call(ops, "flag", id="D1", spot="S1").startswith("결과: 이미 올린 검수 요청 V1입니다")
    assert call(ops, "flag", id="D1").startswith("결과: 실패 (bad-arg)")
    assert call(ops, "flag", id="D1", spot="S9").startswith("결과: 실패 (not-found)")
    call(ops, "parse", target="*.csv")
    manual = call(ops, "flag", id="D2", line=3, note="09:00 행의 온도 부호 확인", source_text="-70.1", result_text="-70.1")
    assert "V2 · D2 결과 줄 3" in manual
    assert "S1 [높음]" in call(ops, "verify", id="D1") and "[이미 V1 확인 전]" in call(ops, "verify", id="D1")

    opened = call(ops, "verdicts")
    assert opened.startswith("결과: 검수 요청 확인 전 2")
    ops.api._call("PATCH", "/api/live/reviews/1", json.dumps({"status": "wrong", "comment": "± 손실 맞음"}).encode(),
                  {"Content-Type": "application/json"})
    wrong = call(ops, "verdicts", state="틀림")
    assert wrong.startswith("결과: 검수 요청 틀림 1건 (전체: 확인 전 1, 틀림 1)") and "V1 D1 줄 2 [틀림]" in wrong and "사람 메모: ± 손실 맞음" in wrong
    assert "V2" not in wrong
    assert call(ops, "verdicts", id="D2").startswith("결과: D2 검수 요청 확인 전 1")

    activity = ops.api.get("/api/agent/activity")
    handled = {item["seq"]: item for item in activity["documents"]}
    assert handled[1]["reviews"] == {"open": 0, "correct": 0, "wrong": 1, "unclear": 0} and handled[2]["reviews"]["open"] == 1
    assert "reports" not in activity
    verify_call = next(entry for entry in activity["calls"] if entry["tool"] == "verify")
    assert verify_call["docs"] == [1] and verify_call["text"].startswith("결과: D1 원본 대조") and verify_call["session"] == ops.session


def test_source_errors_point_to_human_review(live):
    ops = live["ops"]
    image = live["docs"] / "명판.png"
    from tests.edge_case_files import png
    image.write_bytes(png())
    call(ops, "parse", target="명판.png")
    text = call(ops, "source", id="D1")
    assert text.startswith("결과: 실패 (no-source)") and "flag" in text
    assert call(ops, "verify", id="D1").startswith("결과: 실패 (no-source)")  # 파싱 실패(OCR 미연결)라 대조할 결과가 없다
    call(ops, "parse", target="a.txt")
    assert call(ops, "source", id="D2", page=3).startswith("결과: 실패 (not-found)")
    assert call(ops, "source", id="D2", page="p1", sheet="x").startswith("결과: 실패 (bad-arg)")



def test_source_reads_the_run_that_read_shows(live):
    """원본 글자는 read 가 읽는 실행(마지막 성공본)을 만든 파싱 설정으로 읽는다: 변경 전 글로 파싱한 결과를 최종본 원본과 대조하지 않는다."""
    pytest.importorskip("docling.document_converter")
    from tests.test_parse_policy import _word_with_hidden_changes_and_comment
    ops = live["ops"]
    (live["docs"] / "검토본.docx").write_bytes(_word_with_hidden_changes_and_comment())
    call(ops, "parse", target="검토본.docx")
    assert "'OLD-DEL-8'" in call(ops, "source", id="D1", find="OLD-DEL-8") and "없습니다" in call(ops, "source", id="D1", find="OLD-DEL-8")
    doc_id = ops.find_doc("D1")["id"]
    ops.api.post(f"/api/live/documents/{doc_id}/process", {"docx_changes": "original"})
    for _ in range(300):
        if ops.api.get(f"/api/live/documents/{doc_id}")["status"] != "processing":
            break
        time.sleep(0.05)
    assert "OLD-DEL-8" in call(ops, "read", id="D1", find="OLD-DEL-8")
    found = call(ops, "source", id="D1", find="OLD-DEL-8")
    assert "원본에서 'OLD-DEL-8' 1곳" in found and "파싱 설정으로 읽음" in found, found
    assert "없습니다" in call(ops, "source", id="D1", find="NEW-INS-9")

def test_activity_dates_each_document_by_its_own_work(tmp_path):
    """폴더 묶음: 문서마다 서버가 그 문서를 끝낸 시각이고, 묶음 요약(parse·wait)이 전체 문서에 같은 시각을 찍지 않는다."""
    import sqlite3
    runtime = tmp_path / "runtime"
    with TestClient(create_app(Settings(runtime_dir=runtime))) as client:
        ids = [client.post("/api/live/documents", **raw(f"합성{n}.txt", f"본문 {n}\n".encode())).json()["id"]
               for n in range(1, 6)]
        d1, d2, d3, d4, d5 = ids
        connection = sqlite3.connect(runtime / "documents.sqlite3")
        with connection:  # 서버는 UTC, 작업 도구는 PC 현지 시각(+09:00)으로 남긴다
            for doc_id, when, status in ((d3, "2026-11-30T00:30:00+00:00", "completed"), (d1, "2026-11-30T01:01:10+00:00", "completed"),
                                         (d2, "2026-11-30T01:03:20+00:00", "failed"), (d5, "2026-11-30T01:21:00+00:00", "completed")):
                connection.execute("INSERT INTO document_events (document_id, created_at, status, message) VALUES (?, ?, ?, '합성')", (doc_id, when, status))
        connection.close()
        agent = runtime / "agent"
        agent.mkdir()
        (agent / "batches.json").write_text(json.dumps({"next": 3, "items": [
            {"n": 1, "target": "폴더", "reparse": False, "started": "2026-11-30T10:00:00+09:00", "finished": "2026-11-30T10:05:00+09:00",
             "items": [{"doc": d1, "state": "done", "note": "new"}, {"doc": d2, "state": "done", "note": "new"},
                       {"doc": d3, "state": "done", "note": "reuse"}]},
            {"n": 2, "target": "폴더2", "reparse": False, "started": "2026-11-30T10:20:00+09:00", "finished": None,
             "items": [{"doc": d4, "state": "queued", "note": "new"}, {"doc": d5, "state": "queued", "note": "new"}]},
        ]}), encoding="utf-8")
        calls = [{"ts": "2026-11-30T10:05:01+09:00", "tool": "wait", "args": {}, "docs": [d1, d2, d3]},
                 {"ts": "2026-11-30T10:06:00+09:00", "tool": "verify", "args": {"id": "D1"}, "docs": [d1]},
                 {"ts": "2026-11-30T10:07:00+09:00", "tool": "source", "args": {"id": "D2"}, "docs": [d2]}]
        (agent / "calls.jsonl").write_text("".join(json.dumps(call) + "\n" for call in calls), encoding="utf-8")
        review, _ = client.app.state.documents.repo.create_review(d2, {"origin": "agent", "kind": "manual", "note": "합성"})
        connection = sqlite3.connect(runtime / "documents.sqlite3")
        with connection:  # 10:10 현지 = 01:10 UTC: 문자열로 비교하면 10:07 호출보다 앞선 것으로 잘못 본다
            connection.execute("UPDATE review_requests SET created_at='2026-11-30T01:10:00+00:00' WHERE id=?", (review["id"],))
        connection.close()

        activity = client.get("/api/agent/activity").json()
    rows = {row["id"]: row for row in activity["documents"]}
    assert (rows[d1]["last_agent_at"], rows[d1]["last_action"], rows[d1]["calls"]) == ("2026-11-30T10:06:00+09:00", "verify", 1)
    assert (rows[d2]["last_agent_at"], rows[d2]["last_action"], rows[d2]["calls"]) == ("2026-11-30T01:10:00+00:00", "flag", 1)
    assert (rows[d3]["last_agent_at"], rows[d3]["last_action"], rows[d3]["calls"]) == ("2026-11-30T10:00:00+09:00", "linked", 0)
    assert (rows[d4]["last_agent_at"], rows[d4]["last_action"], rows[d4]["waiting_batch"]) == (None, None, 2)
    assert (rows[d5]["last_agent_at"], rows[d5]["last_action"], rows[d5]["waiting_batch"]) == ("2026-11-30T01:21:00+00:00", "parsed", None)
    assert [row["id"] for row in activity["documents"]] == [d5, d4, d2, d1, d3]
    assert next(call for call in activity["calls"] if call["tool"] == "wait")["docs"] == [1, 2, 3]


def test_activity_parse_time_of_a_folder_batch_comes_from_each_document(live):
    ops = live["ops"]
    call(ops, "parse", target=".")
    activity = ops.api.get("/api/agent/activity")
    assert len(activity["documents"]) == 2
    for row in activity["documents"]:
        ends = [event for event in ops.api.get(f"/api/live/documents/{row['id']}/history")["history"]
                if event["status"] in ("completed", "failed", "unsupported")]
        assert row["last_agent_at"] == ends[-1]["created_at"] and row["calls"] == 0, row
        assert row["last_action"] == {"completed": "parsed", "failed": "parse-failed", "unsupported": "unsupported"}[ends[-1]["status"]]


def test_pump_waiting_on_processing_asks_only_for_those_documents(tmp_path):
    """처리만 기다리는 동안 작업 도구는 전체 문서 목록이 아니라 기다리는 문서만 묻고, 2초 간격으로 묻는다."""
    from app.agent.ops import WAIT_POLL_SECONDS

    class Recording:
        def __init__(self):
            self.calls = []

        def get(self, path, **params):
            self.calls.append((path, params))
            ids = params.get("ids", "").split(",")
            return {"documents": [{"id": doc_id, "status": "completed" if doc_id.startswith("a") else "processing"} for doc_id in ids if doc_id]}

    api = Recording()
    ops = Ops(tmp_path / "runtime", api=api, roots=[tmp_path], wait_seconds=0)
    done, running = "a" * 32, "b" * 32
    ops.store.save("batches", {"next": 2, "items": [{"n": 1, "target": "x", "reparse": False, "started": "", "finished": None,
                                                      "roots": [str(tmp_path)], "skips": {}, "error": "",
                                                      "items": [{"path": None, "doc": done, "state": "queued", "note": ""},
                                                                {"path": None, "doc": running, "state": "queued", "note": ""}]}]})
    assert ops._pump_once() == WAIT_POLL_SECONDS >= 2
    assert api.calls == [("/api/live/documents", {"ids": f"{done},{running}"})]
    states = [item["state"] for item in ops.store.load("batches", {})["items"][0]["items"]]
    assert states == ["done", "queued"]


def _waiting_batch(tmp_path, monkeypatch, first_state: str) -> Ops:
    """B1: 문서 D5(첫 상태 first_state)와 처리 중인 D6. 작업자는 띄우지 않는다."""
    done, running = "a" * 32, "b" * 32

    class Listing:
        def get(self, path, **params):
            return {"documents": [{"id": running, "seq": 6, "status": "processing"}, {"id": done, "seq": 5, "status": "completed"}]}

    monkeypatch.setattr(Ops, "_ensure_pump", lambda self: None)
    ops = Ops(tmp_path / "runtime", api=Listing(), roots=[tmp_path], wait_seconds=0)
    ops.store.save("batches", {"next": 2, "items": [{"n": 1, "target": "x", "reparse": False, "started": "", "finished": None,
                                                      "roots": [str(tmp_path)], "skips": {}, "error": "",
                                                      "items": [{"path": None, "doc": done, "state": first_state, "note": ""},
                                                                {"path": None, "doc": running, "state": "queued", "note": ""}]}]})
    return ops


def test_wait_hands_back_finished_documents_and_tells_the_model_to_keep_going(tmp_path, monkeypatch):
    """진행 알림을 받는 클라이언트에는 길게 기다리며 알림을 보내고, 새로 끝난 문서가 생기면 대조할 문서와 다음 wait를 지시한다."""
    from app.agent import ops as ops_module
    from app.agent.ops import Waiter

    monkeypatch.setattr(ops_module, "FRESH_WAIT_SECONDS", 0.3)
    monkeypatch.setattr(ops_module, "PROGRESS_SECONDS", 0.05)
    ops = _waiting_batch(tmp_path, monkeypatch, "done")
    ops.long_wait_seconds = 1.0
    notes: list[str] = []
    started = time.monotonic()
    text, error = ops.call("wait", {"batch": "B1"}, Waiter(notify=notes.append))
    assert not error and 0.3 <= time.monotonic() - started < 1.0
    assert "새로 끝난 문서 1건: 처리됨 D5" in text and 'verify(id="D5")' in text and "wait(batch='B1')" in text
    assert "아직 끝나지 않았습니다" in text and "멈추면" in text
    assert notes and notes[0] == "B1 끝남 1/2"

    notes.clear()  # 이미 알린 문서는 다시 알리지 않고 시간 제한까지 기다린다
    started = time.monotonic()
    text, _ = ops.call("wait", {"batch": "B1"}, Waiter(notify=notes.append))
    assert time.monotonic() - started >= 1.0 and len(notes) >= 3
    assert "새로 끝난" not in text and "곧바로 wait(batch='B1')를 다시 부르세요" in text

    ops.long_wait_seconds = 30  # 다음 요청·취소가 오면 곧바로 비켜 준다
    started = time.monotonic()
    text, _ = ops.call("wait", {"batch": "B1"}, Waiter(notify=notes.append, interrupted=lambda: True))
    assert time.monotonic() - started < 1 and text.startswith("결과: 진행 중 B1")

    started = time.monotonic()  # 진행 알림을 못 받는 클라이언트·CLI는 짧은 대기(wait_seconds)
    text, _ = ops.call("wait", {"batch": "B1"})
    assert time.monotonic() - started < 1 and text.startswith("결과: 진행 중 B1")


def test_mcp_wait_sends_progress_only_to_opencode_and_yields_to_the_next_request(tmp_path, monkeypatch):
    from app.agent import ops as ops_module

    monkeypatch.setattr(ops_module, "PROGRESS_SECONDS", 0.05)
    ops = _waiting_batch(tmp_path, monkeypatch, "queued")
    ops.long_wait_seconds = 30
    stdin_read, stdin_write = os.pipe()
    stdout_read, stdout_write = os.pipe()
    writer, reader = os.fdopen(stdin_write, "wb"), os.fdopen(stdout_read, "rb")
    lines: list[dict] = []
    collector = threading.Thread(target=lambda: lines.extend(json.loads(row) for row in reader), daemon=True)
    collector.start()
    server = threading.Thread(target=serve, args=(ops, os.fdopen(stdin_read, "rb"), os.fdopen(stdout_write, "wb")), daemon=True)
    server.start()

    def send(message):
        writer.write(json.dumps(message).encode("utf-8") + b"\n")
        writer.flush()

    def until(check):
        deadline = time.monotonic() + 10
        while not check():
            assert time.monotonic() < deadline, lines
            time.sleep(0.02)

    def progress(token):
        return [line["params"]["progress"] for line in list(lines)
                if line.get("method") == "notifications/progress" and line["params"]["progressToken"] == token]

    def wait_call(message_id):
        return {"jsonrpc": "2.0", "id": message_id, "method": "tools/call",
                "params": {"name": "wait", "arguments": {"batch": "B1"}, "_meta": {"progressToken": f"t{message_id}"}}}

    send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
          "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "opencode", "version": "1.18.31"}}})
    send(wait_call(2))
    until(lambda: len(progress("t2")) >= 3)
    send({"jsonrpc": "2.0", "id": 3, "method": "ping"})
    until(lambda: any(line.get("id") == 3 for line in list(lines)))
    send(wait_call(4))
    until(lambda: progress("t4"))
    send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 4, "reason": "사용자 중단"}})
    send({"jsonrpc": "2.0", "id": 5, "method": "ping"})
    until(lambda: any(line.get("id") == 5 for line in list(lines)))
    writer.close()
    server.join(timeout=10)
    collector.join(timeout=10)

    assert [line["id"] for line in lines if "id" in line] == [1, 2, 3, 5]  # 취소한 요청에는 답하지 않는다
    ticks = progress("t2")
    assert ticks == sorted(set(ticks))  # 진행 값은 늘기만 한다
    reply = next(index for index, line in enumerate(lines) if line.get("id") == 2)
    assert max(index for index, line in enumerate(lines) if line.get("method") == "notifications/progress"
               and line["params"]["progressToken"] == "t2") < reply
    assert lines[reply]["result"]["content"][0]["text"].startswith("결과: 진행 중 B1")

    other = io.BytesIO()  # 진행 알림으로 시간 제한을 늘리는지 모르는 클라이언트에는 알림 없이 짧게 기다린다
    serve(ops, io.BytesIO(b"".join(json.dumps(m).encode("utf-8") + b"\n" for m in (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "other-client"}}}, wait_call(2)))), other)
    replies = [json.loads(row) for row in other.getvalue().splitlines()]
    assert [reply.get("id") for reply in replies] == [1, 2] and "진행 중 B1" in replies[1]["result"]["content"][0]["text"]


def test_doctor_selects_the_model_in_the_requested_workspace(tmp_path, monkeypatch):
    from subprocess import CompletedProcess
    from app.agent import diagnostics

    workspace = tmp_path / "한글 작업"
    workspace.mkdir()
    monkeypatch.setenv("PWD", str(tmp_path))
    monkeypatch.setattr(diagnostics, "workspace_server", lambda folder: {})
    monkeypatch.setattr(diagnostics, "_local_check", lambda *args: True)
    monkeypatch.setattr(diagnostics.shutil, "which", lambda name: name)
    receipt = "DOCOPS-CHECK-aabbccddeeff"

    def run(args, **kwargs):
        if "--help" in args:
            return CompletedProcess(args, 0, stdout=b"", stderr=b"--standalone")
        assert kwargs["cwd"] == workspace.resolve()
        assert kwargs["env"]["PWD"] == str(workspace.resolve())
        assert kwargs["env"]["DOCOPS_AGENT_PROBE_ONLY"] == "1"
        assert "--standalone" in args
        tool = {"type": "tool", "tool": "docops_status",
                "state": {"status": "completed", "input": {"check": "connection"}, "output": receipt}}
        events = [tool, {"type": "text", "text": receipt}]
        return CompletedProcess(args, 0, stdout=b"\n".join(json.dumps({"part": event}).encode() for event in events))

    monkeypatch.setattr(diagnostics.subprocess, "run", run)
    assert diagnostics.doctor([str(workspace), "--model", "test/model"], Path(__file__)) == 0
    assert os.environ["PWD"] == str(tmp_path)


def test_open_agent_uses_saved_ocr_for_next_parse(live, monkeypatch):
    import base64
    from app.ocr_model import TEST_PNG
    from tests.fake_ocr import FakeOcr

    ops = live["ops"]
    image = live["docs"] / "scan.png"
    image.write_bytes(base64.b64decode(TEST_PNG))
    fake = FakeOcr(lambda prompt, png: "OCR TEST 12.5 mg/mL")
    try:
        monkeypatch.delenv("OCR_BASE_URL", raising=False)
        assert "OCR 모델 미연결" in call(ops, "status")
        for index, (kind, label) in enumerate([("document", "문서 OCR"), ("general", "범용 비전 모델")]):
            patch = {"model_kind": kind, "model_id": "alias-" + kind, "base_url": fake.url, "api_key": "test-" + kind}
            ops.api._call("PUT", "/api/models/ocr", json.dumps(patch).encode(), {"Content-Type": "application/json"})
            status = call(ops, "status")
            assert label in status and "OCR 모델 미연결" not in status
            assert len(fake.requests) == index
            call(ops, "parse", target=image.name, reparse=True)
            assert len(fake.requests) == index + 1
            assert fake.requests[-1]["model"] == patch["model_id"]
            assert fake.requests[-1]["auth"] == "Bearer " + patch["api_key"]
            assert ("chat_template_kwargs" in fake.requests[-1]["body"]) == (kind == "general")
    finally:
        fake.close()


def test_folder_ledger_reports_byte_duplicates_but_parses_each_format(live, monkeypatch):
    ops, docs = live["ops"], live["docs"]
    monkeypatch.setenv("DOCOPS_AGENT_ROOTS", str(docs))
    data = (docs / "sub" / "온도기록.csv").read_bytes()
    (docs / "copy.txt").write_bytes(data)
    (docs / "more.TXT").write_bytes(data)
    first = call(ops, "parse", target=str(docs))
    assert "끝 — 3건" in first and "같은 내용 2" in first
    second = call(ops, "parse", target=str(docs))
    assert "이미 처리해 다시 하지 않은 문서 3건 포함" in second and "같은 내용 2" in second


def test_skipped_files_page_independently_and_keep_the_batch_snapshot(live, monkeypatch):
    ops, docs = live["ops"], live["docs"]
    monkeypatch.setenv("DOCOPS_AGENT_ROOTS", str(docs))
    folder = docs / "sub"
    for number in range(33):
        (folder / f"skip{number:02d}.bin").write_bytes(b"unsupported")
    listing = call(ops, "files", folder="sub")
    assert "건너뜀 33개" in listing and "sub/skip00.bin" in listing
    assert 'files(folder="sub", state="skipped")' in listing
    skipped = call(ops, "files", folder="sub", state="skipped")
    assert "처리 경로 없는 확장자 bin" in skipped and "sub/skip29.bin" in skipped
    assert "skip30.bin" not in skipped and "온도기록.csv" not in skipped
    assert 'files(folder="sub", state="skipped", offset=30)' in skipped
    second = call(ops, "files", folder="sub", state="skipped", offset=30)
    assert "skip30.bin" in second and "skip32.bin" in second and "skip29.bin" not in second
    assert "다음 목록" not in second
    assert not ops.documents()
    parsed = call(ops, "parse", target=str(folder))
    assert 'files(batch="B1")' in parsed and "skip00.bin" in parsed
    (folder / "skip31.bin").rename(folder / "changed.bin")
    assert 'files(batch="B1", offset=30)' in call(ops, "files", batch="B1")
    snapshot = call(ops, "files", batch="B1", offset=30)
    assert "skip31.bin" in snapshot and "changed.bin" not in snapshot
    assert "changed.bin" in call(ops, "files", folder="sub", state="skipped")
    assert len(ops.documents()) == 1


def test_files_shows_reasons_and_explicit_paging_for_ready_and_skipped(live):
    ops, docs = live["ops"], live["docs"]
    for i in range(31):
        (docs / f"valid{i:02d}.txt").write_bytes(b"a")
    assert 'files(offset=30)' in call(ops, "files")
    skipped = call(ops, "files", state="skipped")
    assert "0바이트" in skipped and "empty.txt" in skipped and "Office 잠금 파일" in skipped and "~$잠금.docx" in skipped
    assert "보고서.hwp" in skipped and "a.txt" not in skipped
    assert "bad-arg" in call(ops, "files", state="wrong")
    result = call(ops, "parse", target=str(docs))
    assert "empty.txt" in result and "보고서.hwp" in result
    assert "empty.txt" in call(ops, "files", batch="B1")
    assert "bad-arg" in call(ops, "files", batch="B1", folder="sub")


def test_skipped_files_use_recorded_ledger_for_older_batches(live, monkeypatch):
    ops, docs = live["ops"], live["docs"]
    monkeypatch.setenv("DOCOPS_AGENT_ROOTS", str(docs))
    call(ops, "parse", target=str(docs))
    batches = ops.store.load("batches", {})
    batch = batches["items"][0]
    batch.pop("skip_files")
    ops.store.save("batches", batches)
    (docs / "empty.txt").write_bytes(b"now has text")
    report = call(ops, "files", batch="B1")
    assert "empty.txt" in report and "보고서.hwp" in report and "~$잠금.docx" not in report
    batch.pop("ledger")
    ops.store.save("batches", batches)
    fallback = call(ops, "files", batch="B1")
    assert "기록이 없습니다" in fallback and 'state="skipped"' in fallback
