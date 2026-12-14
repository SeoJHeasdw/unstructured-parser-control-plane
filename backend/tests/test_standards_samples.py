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
