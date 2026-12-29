"""samples/standards 합성 자료가 안내(README·기대결과)대로 판정되는지 본다."""
from collections import Counter
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from main import create_app

ROOT = "/api/standards"
SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "standards"
SAMPLE = {path.name: path for path in SAMPLES.rglob("*") if path.is_file()}
STATUS = {"확정": "ok", "확인 필요": "person", "주의": "warn"}


def text_of(client, name):
    response = client.post(f"{ROOT}/file", params={"filename": name}, content=SAMPLE[name].read_bytes(),
                           headers={"content-type": "application/octet-stream"})
    assert response.status_code == 200, response.text
    out = response.json()
    return out["sheets"][out["selected"]]["text"]


def test_sample_requests_get_the_documented_results(tmp_path, publish_standard):
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as client:
        words = publish_standard(client, "words", text_of(client, "1_단어사전.xlsx"))
        terms = publish_standard(client, "terms", text_of(client, "2_용어사전.xlsx"))
        assert (words["count"], words["issues"], terms["count"], terms["issues"]) == (67, [], 60, [])

        def check(name):
            response = client.post(f"{ROOT}/terms/check", json={"text": text_of(client, name)})
            assert response.status_code == 200, response.text
            return response.json()["rows"]

        assert {row["status"] for row in check("2_용어사전.xlsx")} == {"ok"}
        requests = check("3_컬럼용어_신청분.xlsx")
        lines = SAMPLE["3_신청분_기대결과.tsv"].read_text(encoding="utf-8-sig").splitlines()[1:]
        expected = {int(line): STATUS[result.split(" · ")[0].split(" (")[0]] for line, _, result in (row.split("\t") for row in lines)}
        assert {row["line"]: row["status"] for row in requests} == expected
        assert Counter(expected.values()) == {"ok": 9, "person": 5, "warn": 12}

        columns = client.post(f"{ROOT}/columns", json={"text": text_of(client, "4_원천컬럼.xlsx")}).json()["rows"]
        assert [row["column"] for row in columns if not row["name"]] == ["EQNO", "UPPER_EQNO", "MFR_SERNO", "WKPRIOR", "EQUIP_XYZ_FLG"]


def test_practice_uses_real_workflow_and_stays_separate(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCOPS_STANDARDS_ADMIN_KEY", "different-key")
    monkeypatch.setenv("DOCOPS_STANDARDS_FOLDERS", str(tmp_path / "private"))
    app = create_app(Settings(runtime_dir=tmp_path))
    base = ROOT + "/practice"
    with TestClient(app, client=("127.0.0.1", 5000)) as client:
        assert client.get(ROOT + "/dictionary").json()["practice_available"]
        assert client.get(base + "/dictionary").status_code == 409
        assert client.post(base + "/start", headers={"Origin":"https://example.org"}).status_code == 403
        assert client.post(base + "/start").status_code == 200
        data = client.get(base + "/dictionary").json()
        assert [data[k]["count"] for k in ("words", "domains", "terms")] == [67, 19, 62]
        assert not data["practice_available"]
        assert not client.get(base + "/ai/status").json()["configured"]
        assert client.get(base + "/dictionary/terms/xlsx").content.startswith(b"PK")
        files = client.get(base + "/folder").json()
        assert len(files["folders"]) == 1 and "standards-practice" in files["folders"][0]["path"]
        assert {r["title"] for r in client.get(base + "/sources").json()["sources"]} == {"06_원천.xlsx", "07_고장분류.txt", "09_정비인터뷰.md", "10_시험메모.txt"}
        items = client.get(base + "/dictionary/terms/entries", params={"q": "고장 코드"}).json()["entries"]
        items = [r for r in items if r["name"] in ("고장 코드", "시험 고장 코드")]
        assert [len(r["sources"]) for r in items] == [2, 1]
        assert items[0]["sources"][0]["system"] != items[1]["sources"][0]["system"]
        assert client.get(base + "/changes", params={"action":"warning"}).json()["total"] == 2
        pending = client.get(base + "/changes").json()
        assert pending["total"] == 7
        assert {r["name"]: r["linked_terms"] for r in pending["items"] if "linked_terms" in r} == {"코드":3, "자산":6, "번호":6}
        change = next(r for r in pending["items"] if r["action"] == "delete")
        target = {"batch": change["batch"], "ids": [change["id"]]}
        impact = client.post(base + "/review/impact", json=target).json()
        assert len(impact["terms"]) == 3
        body = {**target, "decision":"approved", "reviewer":"검토자", "impact":impact["version"],
                "replacements":{str(row["before"]["line"]):"코드 V20" for row in impact["terms"]}}
        headers = {"X-Standards-Key": "practice"}
        assert client.post(ROOT + "/review", headers=headers, json=body).status_code == 403
        assert client.post(base + "/review", headers=headers, json=body).status_code == 200
        assert client.post(base + "/start").status_code == 200
        assert client.get(base + "/changes").json()["total"] == 6
        assert client.get(base + "/dictionary").json()["domains"]["count"] == 18
        assert client.get(ROOT + "/dictionary").json()["terms"] is None
        assert client.get(ROOT + "/changes").json()["total"] == 0
    with TestClient(app, client=("10.20.30.9", 5000)) as other:
        assert other.get(ROOT + "/dictionary").json()["practice_available"]
        assert other.post(base + "/start").status_code == 200
        assert other.get(base + "/dictionary").status_code == 200


def test_practice_relations_are_bidirectional_and_grounded(tmp_path):
    base = ROOT + "/practice"
    with TestClient(create_app(Settings(runtime_dir=tmp_path))) as client:
        assert client.post(base + "/start").is_success

        def graph(kind, line, **kwargs):
            result = client.get(base + "/relations", params=dict(kind=kind, line=line, **kwargs))
            assert result.is_success, result.text
            return result.json()

        term = graph("terms", 2)
        assert {n["kind"] for n in term["nodes"]} == {"words", "domains", "source", "origin"}
        assert not any(n["via"] == "동명 용어" and "LAB." in n["meta"] for n in term["nodes"])
        domain = next(n for n in term["nodes"] if n["kind"] == "domains")
        uses = graph("domains", domain["line"])
        assert sum(n["kind"] == "terms" for n in uses["nodes"]) == 3
        source = next(n["line"] for n in term["nodes"] if n["label"].endswith(".md"))
        related = client.get(f"{base}/sources/{source}/links").json()
        sheet = next(d for d in related if d["title"].endswith(".xlsx"))
        assert sheet["matches"][0]["token"] == "FAULT_CD"
        assert sheet["matches"][0]["origin_location"] == "9~16줄"
        assert not any("ERR_CD" in h["quote"] for h in term["hits"])
        assert any("FAULT_CD" in h["quote"] and h["title"].endswith(".xlsx") for h in term["hits"])
        hit = next(h for h in term["hits"] if h["title"].endswith(".md") and "REPAIR." in h["quote"])
        origin = graph("origin", 0, path="MNT.REPAIR.FAULT_CD")
        assert any(n["via"] == "같은 테이블" for n in graph("origin", 0, path="MNT.EQUIPMENT.EQNO")["nodes"])
        assert all("REPAIR" in h["quote"] or h["rank"] >= 3 for h in origin["hits"])
        pin = {k: hit[k] for k in ("source", "passage", "digest", "quote")}
        pin.update(line=2, version=term["focus"]["version"], enabled=True)
        url = base + "/relations/evidence"
        for field in ("version", "quote", "digest"):
            assert client.post(url, json={**pin, field: "틀린 값"}).status_code == 409
        assert client.post(url, json=pin).is_success
        assert graph("terms", 2)["hits"][0]["saved"]
        reverse = graph("source", hit["source"])
        assert [n["line"] for n in reverse["nodes"] if n["via"] == "직접 연결"] == [2]
        assert client.post(url, json={**pin, "enabled": False}).is_success
        assert not any(h["saved"] for h in graph("terms", 2)["hits"])
        assert client.post(url, json=pin).is_success
        path = next(tmp_path.rglob(hit["title"]))
        path.write_text("새 정비 기준 MNT.REPAIR.FAULT_CD", encoding="utf-8")
        assert not any(h["saved"] for h in graph("terms", 2)["hits"])
        assert client.post(url, json=pin).status_code == 409
        note = {"domain":"설비관리", "folder":"인터뷰", "title":"현장.md", "text":"# 오늘의 확인\nMNT.REPAIR.FAULT_CD"}
        response = client.post(base + "/sources/note", json=note)
        assert response.is_success
        assert any(h["title"] == "현장.md" for h in graph("terms", 2)["hits"])
        assert client.get(ROOT + "/relations", params={"kind": "terms", "line": 2}).status_code == 409
