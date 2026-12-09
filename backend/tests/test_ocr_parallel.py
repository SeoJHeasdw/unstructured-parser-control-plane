"""OCR 모델 호출의 동시 처리: 스캔 쪽·문서 속 그림을 OCR_CONCURRENCY개까지 동시에 묻고, 결과는 원본 순서 그대로 둔다."""
import io
import threading
import time

import pytest

from app.adapters.ocr import ModelOcr
from app.adapters.pdf_text import parse_pdf_text
from app.config import Settings
from app.fidelity.pictures import PictureOcr
from app.fidelity.probe import probe
from tests import edge_case_files as files
from tests.fake_ocr import FakeOcr
from tests.pdf_fixtures import raster_pdf

pytest.importorskip("PIL.Image")


class Gauge:
    """요청마다 잠깐 붙잡아 동시에 몇 개가 들어왔는지 잰다."""

    def __init__(self, delay: float = 0.25):
        self.delay, self.now, self.peak = delay, 0, 0
        self.lock = threading.Lock()

    def __call__(self, answer: str) -> str:
        with self.lock:
            self.now += 1
            self.peak = max(self.peak, self.now)
        time.sleep(self.delay)
        with self.lock:
            self.now -= 1
        return answer


def _width(png: bytes) -> int:
    from PIL import Image
    return Image.open(io.BytesIO(png)).size[0]


def test_scanned_pages_are_read_concurrently_and_kept_in_page_order(tmp_path, monkeypatch):
    pdfium = pytest.importorskip("pypdfium2")
    gauge = Gauge()
    widths = [300 + 20 * index for index in range(6)]  # 쪽마다 폭을 달리해 어느 쪽 그림인지 안다
    fake = FakeOcr(lambda prompt, png: gauge(f"PAGE-{_width(png)}"))
    fake.env(monkeypatch, mode="page")
    monkeypatch.setenv("OCR_CONCURRENCY", "3")
    path = tmp_path / "scan.pdf"
    with pdfium.PdfDocument.new() as pdf:
        for width in widths:
            with pdfium.PdfDocument(raster_pdf("SCAN", width=width)) as page:
                pdf.import_pages(page)
        pdf.save(path)
    try:
        started = time.perf_counter()
        parsed = parse_pdf_text(path, Settings(tmp_path))
        elapsed = time.perf_counter() - started
    finally:
        fake.close()
    read = [int(block.removeprefix("PAGE-")) for block in parsed.markdown.split("\n\n")]
    assert len(read) == 6 and read == sorted(read) and all(abs(got - width * 200 / 72) < 2 for got, width in zip(read, widths))
    assert [location.page for location in parsed.locations] == [1, 2, 3, 4, 5, 6]
    assert 1 < gauge.peak <= 3
    assert elapsed < 6 * gauge.delay  # 하나씩 묻던 때(쪽 수 × 응답 시간)보다 짧다


def test_office_pictures_and_descriptions_run_concurrently_once_per_picture(tmp_path, monkeypatch):
    gauge = Gauge()

    def reply(prompt, png):
        size = _width(png)
        return gauge(f"설명 {size}" if "설명하세요" in prompt else f"글 {size}")
    fake = FakeOcr(reply)
    fake.env(monkeypatch, mode="page")
    monkeypatch.setenv("OCR_CONCURRENCY", "4")
    sizes = [3, 5, 7, 9]
    body = "".join(files.para(files.picture(index + 1, f"rImg{index}")) for index in range(len(sizes)))
    body += files.para(files.picture(9, "rImg0"))  # 같은 그림을 한 번 더 놓아도 모델에는 한 번만 묻는다
    media = {f"rImg{index}": (f"p{index}.png", files.png(size, size, (10 * index, 20, 30))) for index, size in enumerate(sizes)}
    path = tmp_path / "pictures.docx"
    path.write_bytes(files.docx(body, media))
    pictures = PictureOcr(ModelOcr(Settings(tmp_path)), describe=True)
    try:
        started = time.perf_counter()
        inventory = probe(path, "DOCX", pictures)
        elapsed = time.perf_counter() - started
    finally:
        fake.close()
    found = [(item["kind"], item["text"]) for item in inventory["items"] if item["kind"] in ("image_ocr", "image_description")]
    expected = [pair for size in [*sizes, sizes[0]] for pair in (("image_ocr", f"글 {size}"), ("image_description", f"설명 {size}"))]
    assert found == expected  # 문서 순서, 그림마다 글자 다음 설명
    posts = [request for request in fake.requests if request["prompt"] != "GET /models"]
    assert len(posts) == 2 * len(sizes)  # 그림마다 글자 읽기 한 번 + 설명 한 번
    assert inventory["ocr"]["attempted"] == len(sizes) + 1 and inventory["ocr"]["recognized"] == len(sizes) + 1
    assert 1 < gauge.peak <= 4
    assert elapsed < len(posts) * gauge.delay / 2
