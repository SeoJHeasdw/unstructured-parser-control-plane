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
        assert {r["title"] for r in client.get(base + "/sources").json()["sources"]} == {"06_원천.xlsx", "07_고장분류.txt"}
        items = client.get(base + "/dictionary/terms/entries", params={"q": "고장 코드"}).json()["entries"]
        items = [r for r in items if r["name"] == "고장 코드"]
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
