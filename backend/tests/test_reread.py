"""의심점 자리를 모델로 다시 읽기. 가짜 OCR 서버와 합성 PDF만 쓴다."""
import io

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.reread import compare, values
from main import create_app
from tests.fake_ocr import FakeOcr
from tests.pdf_fixtures import drawn_pdf
from tests.raw_upload import raw
from tests.test_search import _wait
from tests.test_witness import damaged, put, sheet

pytest.importorskip("pypdfium2")


def test_a_model_that_respells_a_value_is_shown_as_a_difference():
    """모델이 숫자·부호·단위·식별자를 다르게 적으면 같은 값으로 접지 않는다."""
    found = compare("AA_01 70 15.75 MPa PASS 보관 5 C", "AA_01 | -70 | 15.75 | mPa | PASS | 5 ℃", "AA_01 | 70 | 15.75 | MPa | PASS")
    assert found["result_absent"] == [] and {"-70"} <= set(found["source_absent"])
    assert any("mPa" in value for value in found["source_absent"]) and any("℃" in value for value in found["source_absent"])
    assert values("AA_01 | < 12 | 설비 번호") == ["AA_01", "< 12", "설비", "번호"]


@pytest.fixture
def parsed(tmp_path, monkeypatch):
    fake = FakeOcr(lambda prompt, png: "| BB_02 | -20 | 23.80 | kPa | > 15 | FAIL |")
    monkeypatch.delenv("OCR_BASE_URL", raising=False)
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt", ocr_enabled=False))) as client:
        with damaged(put(2, 1, "-21")):
            doc = client.post("/api/live/documents", **raw("표.pdf", drawn_pdf(sheet()))).json()
            url = "/api/live/documents/" + doc["id"]
            client.post(url + "/process")
            _wait(lambda: client.get(url).json(), lambda d: d["status"] == "completed")
            spot = next(spot for spot in client.get(url + "/verify").json()["spots"] if spot["kind"] == "grid_conflict")
        yield client, url, spot, fake, monkeypatch
    fake.close()


def test_a_spot_is_read_again_without_telling_the_model_what_was_read(parsed):
    from PIL import Image
    client, url, spot, fake, monkeypatch = parsed
    before = client.get(url + "/result").json()["markdown"]
    refused = client.post(f"{url}/verify/spots/{spot['id']}/reading")
    assert refused.status_code == 409 and "OCR 모델이 연결되지 않았습니다" in refused.json()["detail"] and not fake.requests
    fake.env(monkeypatch)
    reading = client.post(f"{url}/verify/spots/{spot['id']}/reading").json()
    assert reading["text"].count("-20") == 1 and reading["result_absent"] == ["-21"] and not reading["same_model"]
    sent = [request for request in fake.requests if request["model"]]
    assert len(sent) == 1 and not any(value in sent[0]["prompt"] for value in ("-20", "-21", "BB_02"))
    import base64
    image = Image.open(io.BytesIO(base64.b64decode(sent[0]["body"]["messages"][0]["content"][1]["image_url"]["url"].split(",", 1)[1])))
    assert image.width > 5 * image.height                       # 쪽 전체가 아니라 그 행만 보낸다
    dark = [sum(image.convert("L").crop((0, y, image.width, y + 1)).histogram()[:160]) / image.width for y in range(image.height)]
    ruled = [y for y, share in enumerate(dark) if share > 0.8]
    assert ruled and max([*dark[:ruled[0]], *dark[ruled[-1] + 1:]], default=0) < 0.05        # 위아래로는 세로선 끝만 보이고 옆 행의 글은 걸리지 않는다
    assert client.get(url + "/result").json()["markdown"] == before
    again = next(item for item in client.get(url + "/verify").json()["spots"] if item["id"] == spot["id"])
    assert again["reading"]["text"] == reading["text"] and client.get("/api/live/reviews").json()["reviews"] == []
    client.post(f"{url}/verify/spots/{spot['id']}/reading")
    assert len([request for request in fake.requests if request["model"]]) == 2     # 남겨 둔 답을 다시 쓰지 않는다


def test_a_model_failure_changes_nothing(parsed):
    client, url, spot, fake, monkeypatch = parsed
    fake.env(monkeypatch)
    fake.reply = lambda prompt, png: (400, {"error": {"message": "거절"}})
    answer = client.post(f"{url}/verify/spots/{spot['id']}/reading")
    assert answer.status_code == 409 and "reading" not in next(item for item in client.get(url + "/verify").json()["spots"] if item["id"] == spot["id"])
