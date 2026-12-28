"""합성 반례: 겉으로는 정상 완료인데 값·연결·접수·검색 결과가 틀리던 상황을 한 번씩 만든다. 고객 자료와 외부 서비스를 쓰지 않는다."""
import errno
import io
import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import embedding, search
from app.adapters.ocr import ModelOcr
from app.agent.ops import Ops
from app.agent.runner import ServiceApi
from app.config import Settings
from app.ocr_model import OcrConnection, Reading
from app.source_ledger import Interrupted
from app.standards import designs, library, usage
from main import create_app
from tests.raw_upload import raw
from tests.test_chunk_vectors import _document
from tests.test_parse_policy import _parse, _one_pdf_page
from tests.test_search import _indexed, _search, _wait
from tests.test_source_ledger import apply, documents, make_source, scan, settle
from tests.test_standards_designs import review
from tests.test_standards_mapping_list import COLUMNS, KEY, ROOT
from tests.test_standards_register import setup as setup_terms


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", KEY["X-Standards-Key"])
    monkeypatch.setenv("DOCOPS_STANDARDS_RUNNER", "0")
    monkeypatch.setenv("DOCOPS_AGENT_ROOTS", str(tmp_path.resolve()))
    monkeypatch.delenv("MILVUS_URI", raising=False)
    return Settings(runtime_dir=tmp_path / "rt", standards_files=tmp_path / "files", ocr_enabled=False)


@pytest.fixture
def client(config):
    with TestClient(create_app(config)) as c:
        yield c


def ok(response):
    assert response.is_success, (response.status_code, response.text[:300])
    return response.json()


def publish(c, kind, text):
    base = (ok(c.get(ROOT + "/dictionary"))[kind] or {}).get("fingerprint")
    receipt = ok(c.post(f"{ROOT}/dictionary/{kind}/proposals",
                        json={"text": text, "saved_by": "실습", "base": base}))
    return ok(review(c, receipt))


def test_schema_identity(client):
    publish(client, "words", "단어\t약어\t분류어\n고객\tCUST\tN\n주문\tORD\tN\n번호\tNO\tY")
    publish(client, "domains", "분류어\t표준도메인\n번호\tV10")
    design = ok(client.get(ROOT + "/designs/master"))["design"]
    url = f"{ROOT}/designs/{design}"
    text = COLUMNS + "SYS\tA\tITEM\tID\t고객번호\nSYS\tB\tITEM\tID\t주문번호"
    ok(client.post(url + "/rows?apply=true", json={"text": text}))
    page = ok(client.get(url))
    assert (page["rows"][1]["korean"], page["rows"][1]["name"]) == ("주문번호", "주문 번호")
    batch = ok(client.post(url + "/requests", json={"author": "실습", "lines": [1], "revision": page["design"]["revision"]}))
    ok(review(client, batch))
    usage.sync(client.app.state.standards)
    other = ok(client.get(url))["rows"][1]
    assert (other["name"], other["state"]) == ("주문 번호", "ready")


def test_sync_completion(client):
    setup_terms(client, publish)
    store = client.app.state.standards
    with patch.object(designs, "refresh", side_effect=OSError("중단")):
        with pytest.raises(OSError):
            usage.sync(store)
    with store.session() as db:
        assert usage.state(store, db)["stale"]


def test_folder_read_error_keeps_links(client):
    _, source, peer = setup_terms(client, publish)
    ok(client.post(f"{ROOT}/sources/{source}/links", json={"target": peer, "enabled": True}))
    store = client.app.state.standards

    def counts():
        with store.session() as db:
            return tuple(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("sources", "source_links"))

    assert counts() == (2, 1)
    with patch.object(library.os, "scandir", side_effect=PermissionError("일시 오류")):
        try:
            library.sync(store)
        except PermissionError:
            pass
    library.sync(store)
    assert counts() == (2, 1)


def register(client):
    design, first, last = setup_terms(client, publish)
    rid = ok(client.post(f"{ROOT}/designs/{design}/registrations", json={"lines": [1]}))["id"]
    return f"{ROOT}/registrations/{rid}", first, last


def remove_material(client, source):
    rows = ok(client.get(ROOT + "/sources"))["sources"]
    digest = next(s["digest"] for s in rows if s["id"] == source)
    ok(client.delete(f"{ROOT}/sources/{source}", params={"digest": digest}))


def test_selected_file_cannot_be_replaced_by_another(client):
    url, _, last = register(client)
    ok(client.put(url, json={"documents": [last]}))
    remove_material(client, last)
    fresh = ok(client.post(ROOT + "/sources/note", json={
        "domain": "다른 영역", "title": "다른 파일", "text": "EQNO는 재고 기준일입니다."}))
    loaded = ok(client.get(url))
    assert fresh["id"] not in loaded["documents"]


def test_definition_cannot_inherit_obsolete_quote(client):
    url, old, _ = register(client)
    row_url = url + "/rows/1"
    work = ok(client.get(url))
    reply = {"standard": [], "nonstandard": [{"name": "설비 자산 번호", "definition": "설비를 식별하는 번호",
                                              "id": 1, "quote": "순서대로 부여하는 번호"}]}
    client.app.state.standards_chat = lambda: lambda *a, **kw: json.dumps(reply)
    candidate = ok(client.post(row_url + "/suggest", json={"version": 1, "compact": True}))["nonstandard"][0]
    saved = ok(client.post(row_url + "/choose", json={**candidate, "line": 1, "version": 1, "context": work["context"]}))
    assert saved["citation"]
    remove_material(client, old)
    refreshed = ok(client.get(url))
    reply = {"definition": "기존 설비를 임의로 분류하는 번호"}
    final = ok(client.post(row_url + "/finalize", json={"version": saved["version"], "context": refreshed["context"]}))
    receipt = client.post(url + "/submit", json={"author": "실습", "lines": [1], "versions": {1: final["version"]},
                                                  "context": refreshed["context"]})
    if receipt.status_code == 409:
        return
    ok(receipt)
    pending = ok(client.get(ROOT + "/changes", params={"kind": "terms"}))["items"][0]
    assert saved["citation"] not in pending["warnings"], (final["notice"], pending["warnings"])


def folder(tmp_path):
    docs = tmp_path.resolve() / "SYS_A"
    docs.mkdir()
    for i in range(4):
        (docs / f"Doc{i}.txt").write_text(f"input {i}", encoding="utf-8")
    return docs


def agent(config, c, docs):
    return Ops(config.runtime_dir, api=ServiceApi(c.app.state.documents, c.app.state.sources),
               roots=[docs.parent], server=True, wait_seconds=0)


def register_folder(op, c, docs):
    with patch.object(op, "_ensure_pump"), patch.object(op, "_await", return_value="test"):
        op.parse(str(docs))
        settle(c)


def test_folder_journal_recovery(config, tmp_path):
    docs = folder(tmp_path)
    with TestClient(create_app(config)) as c:
        op = agent(config, c, docs)
        register_folder(op, c, docs)
        with patch.object(op, "_enqueue_item", side_effect=OSError("일시 오류")):
            op.pump_once()
        op.close()
    with TestClient(create_app(config)) as c:
        op = agent(config, c, docs)
        try:
            for _ in range(50):
                op.pump_once()
                if not op.has_unfinished():
                    break
                time.sleep(0.05)
            assert [d["status"] for d in documents(c)] == ["completed"] * 4
        finally:
            op.close()


def test_disk_full_must_not_finish_batch(client, config, tmp_path):
    docs = folder(tmp_path)
    op = agent(config, client, docs)
    try:
        with patch("app.agent.ops.shutil.disk_usage", return_value=SimpleNamespace(free=10)), \
             patch.object(client.app.state.documents, "store_local", side_effect=OSError(errno.ENOSPC, "disk full")):
            register_folder(op, client, docs)
            op.pump_once()
            assert op.has_unfinished(), op._batch(1)["ledger"]
    finally:
        op.close()


def test_unreadable_batch_list_is_not_taken_for_an_empty_one(client, config, tmp_path):
    """묶음 목록을 잠깐 읽지 못했을 때 빈 목록으로 보고 다시 저장하면 진행하던 묶음이 사라진다."""
    docs = folder(tmp_path)
    op = agent(config, client, docs)
    try:
        register_folder(op, client, docs)
        before = op.store._path("batches").read_bytes()
        assert b"SYS_A" in before
        with patch.object(Path, "read_text", side_effect=PermissionError("잠김")), pytest.raises(OSError):
            op.store.load("batches", {})
        assert op.store._path("batches").read_bytes() == before
    finally:
        op.close()


def test_queue_after_apply_restart(config, tmp_path):
    folder(tmp_path)
    with TestClient(create_app(config)) as c:
        source = make_source(c)
        job = scan(c, source)
        with patch.object(c.app.state.sources, "_queue", side_effect=Interrupted()):
            apply(c, source, job, parse=True)
    with TestClient(create_app(config)) as c:
        time.sleep(1)
        after = ok(c.get(f"/api/live/sources/{source['id']}/scans/{job['id']}"))
        assert after["state"] != "applied" or any(row["status"] != "uploaded" for row in documents(c))


def test_partial_cover(client):
    data = _one_pdf_page("BT /F1 18 Tf 40 690 Td (Original limit: 15.75 mg) Tj ET\n"
                         "0 0 0 rg 147 678 120 38 re f\nBT /F1 18 Tf 40 610 Td (Current limit: 8.50 mg) Tj ET")
    stored, qc = _parse(client, "part.pdf", data)
    assert "8.50 mg" in stored["markdown"]
    assert "15.75" not in stored["markdown"] or qc["spots"]


def test_mixed_pdf_text_layers(client):
    data = _one_pdf_page("BT /F1 12 Tf 40 720 Td (Current limit: 55 mg) Tj ET\n"
                         "BT /F1 12 Tf 3 Tr 40 720 Td (Draft limit: 40 mg) Tj ET\n"
                         "BT /F1 12 Tf 3 Tr 40 520 Td (Last limit: 97 mg) Tj ET")
    stored, qc = _parse(client, "layers.pdf", data)
    assert "Current limit: 55 mg" in stored["markdown"] and "97 mg" not in stored["markdown"], (stored["markdown"], qc["spots"])


def test_excel_number_format_color(client):
    pytest.importorskip("docling.document_converter")
    import openpyxl
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Code", "Individual qty", "Total qty"])
    sheet.append(["TEST-001", 120, 125])
    sheet.append(["TEST-002", 5, 12])
    sheet["B2"].font = openpyxl.styles.Font(color="FFFFFFFF")
    sheet["B2"].number_format = "[Red]0"
    buf = io.BytesIO()
    book.save(buf)
    stored, qc = _parse(client, "color.xlsx", buf.getvalue())
    assert "120" in stored["markdown"], (stored["markdown"], qc["gate"]["state"])


def test_search_after_reparse(config):
    data = _one_pdf_page("BT /F1 12 Tf 40 740 Td (Current 54) Tj ET\n"
                         "BT /F1 12 Tf 1 1 1 rg 40 640 Td (Archived 65432) Tj ET")
    from dataclasses import replace
    with TestClient(create_app(replace(config, chunk_index=False))) as c:
        doc = ok(c.post("/api/live/documents", **raw("test.pdf", data)))
        url = "/api/live/documents/" + doc["id"]
        for option in ("include", "exclude"):
            ok(c.post(url + "/process", json={"pdf_unseen": option}))
            _wait(lambda: c.get(url).json(), lambda d: d["status"] == "completed")
            if option == "include":
                ok(c.post(url + "/chunks"))
                assert _search(c, "65432")["results"]
        assert "65432" not in ok(c.get(url + "/result"))["markdown"]
        hits = _search(c, "65432")["results"]
        assert not hits or all(hit["is_stale"] for hit in hits)


def test_search_temperature_sign(client):
    _indexed(client, "positive.txt", "보관 70 ℃")
    _indexed(client, "negative.txt", "보관 -70 ℃ 장기 보존 별도 설명 문단 시험")
    hits = _search(client, "-70 ℃")["results"]
    assert hits[0]["name"] == "negative.txt"
    assert all(h["exact"] < h["exact_total"] for h in hits if h["name"] == "positive.txt")


def test_unit_case():
    assert search.text_key("기준 1 MPa") != search.text_key("기준 1 mPa")


def test_phrase_score_sign():
    assert not embedding.phrase_in("70 ℃", embedding.fold_text("-70 ℃"))


def test_ocr_provider_identity(config):
    image = Image.new("RGB", (128, 128))
    for name in ("first", "second"):
        conn = OcrConnection(name, f"http://{name}.invalid", "", "alias", mode="page")
        ocr = ModelOcr(config, conn)
        with patch.object(ocr, "_ask", return_value=Reading(name, model=name)):
            assert ocr._reading(image, "prompt", 1, "page").text == name


def reply(values):
    return io.BytesIO(json.dumps({"data": [{"index": i, "embedding": v} for i, v in values]}).encode())


def test_vector_indices():
    env = dict(EMBED_BASE_URL="http://example.invalid", EMBED_MODELS="synthetic")
    conn = embedding.find_connection("embed", env).for_model("synthetic")
    with patch.object(embedding.request, "urlopen", return_value=reply([(0, [1, 2]), (0, [3, 4])])):
        with pytest.raises(embedding.EmbedError):
            embedding.embed_batch(conn, ["a", "b"])


def test_vector_retry(client, monkeypatch):
    monkeypatch.setenv("EMBED_BASE_URL", "http://example.invalid")
    monkeypatch.setenv("EMBED_MODELS", "synthetic")
    doc, body = _document(client, "value.txt", "열 관리")
    url = f"/api/retrieval/workspace/{doc}/embed"
    body["model"] = "synthetic"
    with patch.object(embedding.request, "urlopen", side_effect=[reply([(0, [0, 0])]), reply([(0, [1, 2])])]) as gateway:
        assert not client.post(url, json=body).is_success
        retry = client.post(url, json=body)
        assert retry.is_success, (retry.text, gateway.call_count)


def test_every_conflict_is_listed_before_a_request_and_can_be_held(client):
    """필터에 걸린 행 전체를 신청할 때 어긋난 행 하나가 나머지까지 막던 상황."""
    publish(client, "words", "단어\t약어\t분류어\n고객\tCUST\tN\n주문\tORD\tN\n설비\tEQ\tN\n번호\tNO\tY")
    publish(client, "domains", "분류어\t표준도메인\n번호\tV10")
    design = ok(client.get(ROOT + "/designs/master"))["design"]
    url = f"{ROOT}/designs/{design}"
    names = ["고객번호", "주문번호", "고객번호", "설비번호", "설비번호", "설비번호"]
    ok(client.post(url + "/rows?apply=true", json={"text": COLUMNS + "\n".join(f"SYS\tA\tT{k}\tC{k}\t{name}" for k, name in enumerate(names))}))
    rows = ok(client.get(url))["rows"]
    texts = {1: "거래 고객을 구별하는 번호", 3: "고객 등급을 매기는 번호", 2: "주문을 구별하는 번호", 4: "설비 대장의 번호", 5: "설비 대장의 번호", 6: "설비 점검 번호"}
    ok(client.patch(url, json={"edits": [{"line": row["line"], "version": row["version"], "values": {"definition": texts[row["line"]]}} for row in rows]}))
    page = ok(client.get(url))
    base = {"revision": page["design"]["revision"], "filters": {}, "count": page["ready"]}
    assert base["count"] == 6
    found = ok(client.post(url + "/requests/check", json=base))
    assert (found["rows"], found["ready"], found["terms"], found["held"]) == (6, 1, 1, 5)
    assert found["held_lines"] == [1, 3, 4, 5, 6]
    assert [(item["name"], item["lines"]) for item in found["conflicts"]] == [("고객 번호", [1, 3]), ("설비 번호", [4, 5, 6])]
    assert found["conflicts"][1]["fields"] == [{"label": "용어 설명", "total": 2, "values": [
        {"value": "설비 대장의 번호", "count": 2, "line": 4}, {"value": "설비 점검 번호", "count": 1, "line": 6}]}]
    assert client.post(url + "/requests", json={**base, "author": "실습"}).status_code == 409
    assert client.post(url + "/requests", json={**base, "author": "실습", "held": 4}).status_code == 409
    receipt = ok(client.post(url + "/requests", json={**base, "author": "실습", "held": 5, "held_lines": found["held_lines"]}))
    assert receipt["held"] == 5
    assert [row["line"] for row in ok(client.get(url))["rows"] if row["state"] == "pending"] == [2]
