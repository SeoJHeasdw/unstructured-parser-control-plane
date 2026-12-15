"""PDF 원본 쪽 그림과 그 쪽 안의 찾은 글자 상자(원문 대조의 텍스트 찾기). 합성 PDF·임시 저장소만 쓴다."""
import io

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.pdf_find import find_on_page, render_page
from main import create_app
from tests.pdf_fixtures import raster_pdf
from tests.test_parse_policy import _one_pdf_page
from tests.test_parser_structure import text_pdf
from tests.raw_upload import raw

pytest.importorskip("pypdfium2")


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as test_client:
        yield test_client


def _upload(client, name: str, data: bytes, kind="application/pdf") -> str:
    return client.post("/api/live/documents", **raw(name, data)).json()["id"]


def _ink(png: bytes, box) -> int:
    from PIL import Image
    image = Image.open(io.BytesIO(png)).convert("L")
    width, height = image.size
    crop = image.crop((int(box[0] * width), int(box[1] * height), int(box[2] * width) + 1, int(box[3] * height) + 1))
    return sum(1 for value in crop.tobytes() if value < 128)


def test_page_image_and_found_boxes_follow_the_source_find(client):
    doc_id = _upload(client, "절차서.pdf", text_pdf([["Calibration limit 30", "limit check: Limit"], ["Other page"]]))
    image = client.get(f"/api/live/documents/{doc_id}/source-page", params={"page": 1})
    assert image.status_code == 200 and image.headers["content-type"] == "image/png" and image.headers["x-page-count"] == "2"
    found = client.get(f"/api/live/documents/{doc_id}/source-page-find", params={"page": 1, "find": "LIMIT"}).json()
    assert found["page"] == 1 and found["pages"] == 2 and not found["more"]
    lines = client.get(f"/api/live/documents/{doc_id}/source-text", params={"find": "LIMIT"}).json()["hits"]
    assert len(found["hits"]) == sum(hit["count"] for hit in lines if hit["page"] == 1) == 3  # 대소문자 무시·한 줄에 둘
    for boxes in found["hits"]:
        assert all(0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1 for box in boxes)
        assert _ink(image.content, boxes[0]) > 20  # 상자 안에 실제로 그린 글자가 있다
    first, second = found["hits"][0][0], found["hits"][1][0]
    assert first[1] < second[1]  # 문서 순서(위 → 아래)
    spaced = client.get(f"/api/live/documents/{doc_id}/source-page-find",
                        params={"page": 1, "find": "limitcheck", "ignore_spaces": "true"}).json()
    assert len(spaced["hits"]) == 1
    assert client.get(f"/api/live/documents/{doc_id}/source-page-find", params={"page": 2, "find": "limit"}).json()["hits"] == []
    assert client.get(f"/api/live/documents/{doc_id}/source-page", params={"page": 3}).status_code == 409
    other = _upload(client, "a.txt", b"limit", "text/plain")
    assert client.get(f"/api/live/documents/{other}/source-page").status_code == 409
    assert client.get(f"/api/live/documents/{other}/source-page-find", params={"find": "limit"}).status_code == 409


def test_hidden_text_on_the_page_is_not_painted(tmp_path):
    """가린 글자·CropBox 밖 글자는 화면에 없으니 원본 글자 찾기처럼 칠하지 않는다."""
    path = tmp_path / "덮개.pdf"
    path.write_bytes(_one_pdf_page("BT /F1 12 Tf 40 640 Td (Approved limit: 30.0 C) Tj ET\nBT /F1 12 Tf 40 600 Td (Draft limit: 36.0 C) Tj ET\n"
                                   "0 0 0 rg 35 595 200 20 re f\nBT /F1 12 Tf 560 400 Td (GUTTER limit) Tj ET\n", "/CropBox [0 0 541 842]"))
    assert len(find_on_page(path, 1, "limit")["hits"]) == 1
    assert find_on_page(path, 1, "Draft")["hits"] == [] and find_on_page(path, 1, "GUTTER")["hits"] == []


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_boxes_land_on_the_drawn_text_of_rotated_pages(tmp_path, rotate):
    path = tmp_path / "회전.pdf"
    path.write_bytes(raster_pdf("x", visible="HELLO world", rotate=rotate, image=False))
    png, total = render_page(path, 1)
    (boxes,) = find_on_page(path, 1, "world")["hits"]
    assert total == 1 and _ink(png, boxes[0]) > 100
