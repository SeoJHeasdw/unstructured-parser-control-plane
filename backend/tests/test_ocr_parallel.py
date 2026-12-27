"""OCR 모델 호출의 동시 처리: 스캔 쪽·문서 속 그림을 OCR_CONCURRENCY개까지 동시에 묻고, 결과는 원본 순서 그대로 둔다."""
import io
import threading
import time
from urllib import error

import pytest

from app.adapters.ocr import ModelOcr, ordered_map
from app.adapters.pdf_text import parse_pdf_text
from app.config import Settings
from app.fidelity.pictures import PictureOcr
from app.fidelity.probe import probe
from app.ocr_model import Reading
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


def test_text_only_pdf_records_zero_ocr_calls_with_a_connection(tmp_path, monkeypatch):
    pytest.importorskip("pypdfium2")
    path = tmp_path / "text.pdf"
    path.write_bytes(raster_pdf(visible="TEXT", image=False))
    monkeypatch.setenv("OCR_MODEL", "fake")
    monkeypatch.setenv("OCR_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setattr("app.adapters.ocr.recognize", lambda *args, **kwargs: pytest.fail("unexpected OCR"))
    parsed = parse_pdf_text(path, Settings(tmp_path))
    assert parsed.ocr_enabled and parsed.evidence["ocr_timing"] == {"calls": 0}


def test_gray_scan_sends_smaller_png_with_identical_pixels(tmp_path, monkeypatch):
    pytest.importorskip("pypdfium2")
    from PIL import Image
    from app.adapters.docling import _render

    path = tmp_path / "gray.pdf"
    path.write_bytes(raster_pdf("LOT A-104     17.8 bar"))
    _, expected = next(_render(path, [1]))
    rgb = io.BytesIO()
    expected.convert("RGB").save(rgb, format="PNG")
    received = []

    def recognize(conn, png, prompt, **kwargs):
        received.append(png)
        return Reading("LOT A-104     17.8 bar")

    monkeypatch.setenv("OCR_MODEL", "fake")
    monkeypatch.setenv("OCR_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setattr("app.adapters.ocr.recognize", recognize)
    parsed = parse_pdf_text(path, Settings(tmp_path))
    assert parsed.markdown == "LOT A-104     17.8 bar" and parsed.locations[0].page == 1
    assert len(received) == 1
    with Image.open(io.BytesIO(received[0])) as sent:
        assert sent.mode == "L" and sent.size == expected.size
        assert sent.convert("RGB").tobytes() == expected.convert("RGB").tobytes()
    assert len(received[0]) < len(rgb.getvalue())


@pytest.mark.parametrize("mark", [(254, 255, 255), (255, 254, 255), (255, 255, 254)])
def test_scan_with_even_one_colored_pixel_keeps_rgb(tmp_path, monkeypatch, mark):
    from PIL import Image
    image = Image.new("RGB", (400, 500), "white")
    image.putpixel((399, 499), mark)

    def recognize(conn, png, prompt, **kwargs):
        with Image.open(io.BytesIO(png)) as sent:
            assert sent.mode == "RGB" and sent.tobytes() == image.tobytes()
        return Reading("OK")

    monkeypatch.setattr("app.adapters.ocr.recognize", recognize)
    assert ModelOcr(Settings(tmp_path)).read(image, page=1).text == "OK"


def test_pdf_jobs_stop_rendering_on_failure_and_keep_the_first_error():
    later = threading.Event()
    rendered = []

    def items():
        for i in range(100):
            rendered.append(i)
            yield i

    def job(i):
        if i == 0:
            assert later.wait(3)
            raise ValueError("first")
        later.set()
        raise ValueError("later")

    with pytest.raises(ValueError, match="first"):
        list(ordered_map(job, items(), 2))
    assert len(rendered) <= 3


@pytest.mark.parametrize("hidden", [None, "HIDDEN"])
def test_slow_first_pdf_request_does_not_block_later_pages(tmp_path, monkeypatch, hidden):
    pdfium = pytest.importorskip("pypdfium2")
    path = tmp_path / "uneven.pdf"
    count = 22
    with pdfium.PdfDocument.new() as pdf:
        for number in range(1, count + 1):
            with pdfium.PdfDocument(raster_pdf(f"SCAN {number}", hidden=hidden, width=240 + 5 * number)) as page:
                pdf.import_pages(page)
        pdf.save(path)
    ninth = threading.Event()

    def recognize(conn, png, prompt, **kwargs):
        number = round((_width(png) * 72 / 200 - 240) / 5)
        if number == 1:
            assert ninth.wait(3), "1쪽의 응답을 기다리느라 9쪽 요청이 멈췄습니다"
        if number == 9:
            ninth.set()
        return Reading(f"SCAN {number}")

    monkeypatch.setenv("OCR_MODEL", "fake")
    monkeypatch.setenv("OCR_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("OCR_CONCURRENCY", "4")
    monkeypatch.setattr("app.adapters.ocr.recognize", recognize)
    parsed = parse_pdf_text(path, Settings(tmp_path))
    assert [line for line in parsed.markdown.splitlines() if line.startswith("SCAN")] == [f"SCAN {i}" for i in range(1, count + 1)]
    assert [location.page for location in parsed.locations] == list(range(1, count + 1))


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
    timing = parsed.evidence["ocr_timing"]
    assert timing["calls"] == timing["page_calls"] == 6 and timing["concurrency"] == 3
    assert timing["retries"] == timing["picture_calls"] == timing["description_calls"] == 0
    assert 1 < timing["peak"] <= 3
    assert 0 < timing["median_ms"] <= timing["slowest_ms"] <= timing["request_ms"] <= round(elapsed * 1000)


def test_pdf_ocr_timing_counts_retries_without_keeping_payloads(tmp_path, monkeypatch):
    pytest.importorskip("pypdfium2")
    path = tmp_path / "scan.pdf"
    path.write_bytes(raster_pdf())
    monkeypatch.setenv("OCR_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("OCR_MODEL", "fake")
    replies = iter([error.URLError(TimeoutError()), b'{"error":{"code":503}}',
                    b'{"choices":[{"message":{"content":"PRIVATE","reasoning":"THOUGHT"}}]}'])

    def reply(*args, **kwargs):
        response = next(replies)
        if isinstance(response, Exception):
            raise response
        return io.BytesIO(response)

    monkeypatch.setattr("app.ocr_model.request.urlopen", reply)
    monkeypatch.setattr("app.ocr_model.time.sleep", lambda _: None)
    timing = parse_pdf_text(path, Settings(tmp_path)).evidence["ocr_timing"]
    assert timing["calls"] == timing["page_calls"] == timing["slowest_page"] == 1
    assert timing["retries"] == 2 and timing["timeouts"] == timing["server_errors"] == timing["thoughts"] == 1
    assert timing["rate_limited"] == 0 and all(type(value) is int for value in timing.values())


def test_ocr_timing_counts_overlapping_requests_once():
    from app.ocr_timing import OcrCall, timing_summary

    calls = [OcrCall(9, "picture", [(3, 5)]), OcrCall(1, "page", [(1, 4), (6, 8)]), OcrCall(9, "description", [(11, 12)])]
    timing = timing_summary(calls, 4)
    assert timing["calls"] == 3 and timing["retries"] == 1 and timing["peak"] == 2
    assert timing["request_ms"] == 7000 and timing["active_ms"] == 8000
    assert timing["slowest_ms"] == 7000 and timing["slowest_page"] == 1 and timing["median_ms"] == 2000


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
    assert elapsed < len(posts) * gauge.delay  # 하나씩 묻는 것보다 짧다


def test_office_ocr_does_not_queue_every_decoded_image_when_service_is_slow(tmp_path, monkeypatch):
    from app.adapters.ocr import OcrText

    session = ModelOcr(Settings(tmp_path))
    session.width = 2
    def slow_read(image, **_):
        time.sleep(0.04)
        return OcrText(str(image.width), 1, False)

    monkeypatch.setattr(session, "read", slow_read)
    pictures = PictureOcr(session)
    try:
        keys = [pictures.start(files.png(size, 10)) for size in range(8, 20)]
        assert sum(not job.done() for job in pictures.cache.values()) <= session.width
        assert [pictures.finish(key, "슬라이드 1") for key in keys] == [str(i) for i in range(8, 20)]
    finally:
        pictures.close()
