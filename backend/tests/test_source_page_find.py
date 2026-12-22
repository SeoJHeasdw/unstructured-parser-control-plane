"""PDF 원본 쪽 그림과 그 쪽 안의 찾은 글자 상자(원문 대조의 텍스트 찾기). 합성 PDF·임시 저장소만 쓴다."""
import io

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.pdf_find import find_on_page, render_page
from main import create_app
from tests.pdf_fixtures import Page, drawn_pdf, raster_pdf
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


def _locate(client, doc_id: str, **params) -> list:
    answer = client.get(f"/api/live/documents/{doc_id}/source-page-locate", params={"page": 1, **params})
    assert answer.status_code == 200, answer.text
    return answer.json()["hits"]


@pytest.fixture
def table_id(client):
    page = Page()
    for number, row in enumerate([("Asset", "Low", "High"), ("EQ-101", "PASS", "PASS"), ("EQ-102", "PASS", "FAIL"), ("EQ-103", "Leak check\nafter repair", "PASS")]):
        for x, text in zip((60, 200, 340), row):
            for wrapped, line in enumerate(text.split("\n")):
                page.text(x, 100 + 40 * number + 12 * wrapped, line)
    return _upload(client, "점검표.pdf", drawn_pdf(page))


def test_a_result_cell_is_located_in_its_own_row_and_column(client, table_id):
    """판정처럼 여러 번 나오는 값은 같은 행의 다른 칸과 차례로 자리를 정한다. 다른 행에 표시하면 맞는 값을 틀렸다고 보게 된다."""
    def spot(**params):
        ((box,),) = _locate(client, table_id, **params)
        return box

    height = {name: spot(text=name)[1] for name in ("EQ-101", "EQ-102", "EQ-103")}
    low, high = spot(text="Low")[0], spot(text="High")[0]
    for name, nth, left in (("EQ-101", 0, low), ("EQ-101", 1, high), ("EQ-102", 0, low), ("EQ-103", 0, high)):
        box = spot(text="PASS", near=[name], nth=nth)
        assert box[1] == pytest.approx(height[name], abs=0.01) and box[0] == pytest.approx(left, abs=0.01), (name, nth)
    assert _locate(client, table_id, text="EQ-999") == []


def test_a_cell_wrapped_over_two_lines_is_marked_line_by_line(client, table_id):
    (boxes,) = _locate(client, table_id, text="Leak check after repair", near=["EQ-103"])
    assert len(boxes) == 2 and boxes[0][3] <= boxes[1][1] and boxes[0][0] == pytest.approx(boxes[1][0], abs=0.01)


def test_a_spot_box_becomes_a_fraction_of_the_page(client, table_id):
    ((box,),) = _locate(client, table_id, text="EQ-102")
    png = client.get(f"/api/live/documents/{table_id}/source-page", params={"page": 1}).content
    left, top, right, base = box[0] * 595, box[1] * 842 - 842, box[2] * 595, box[3] * 842 - 842
    ((again,),) = _locate(client, table_id, box=",".join(map(str, (left, top, right, base))))
    assert again == pytest.approx(box, abs=0.001) and _ink(png, again) > 20
    for wrong in ("1,2,3", "a,b,c,d", "nan,1,2,3", ""):
        assert client.get(f"/api/live/documents/{table_id}/source-page-locate", params={"page": 1, "box": wrong}).status_code == 409
    assert client.get(f"/api/live/documents/{table_id}/source-page-locate", params={"page": 9, "text": "PASS"}).status_code == 409
