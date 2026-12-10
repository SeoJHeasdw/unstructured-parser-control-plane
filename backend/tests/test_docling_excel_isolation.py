"""Excel 셀 표시 형식(앞자리 0·단위 글자)은 콘솔이 만든 Docling 변환기에서만 쓴다.
같은 프로세스에서 Docling을 직접 부르는 코드는 콘솔 변환 전후·동시 호출 모두 Docling 그대로의 값을 받는다."""
import threading

import pytest

pytest.importorskip("docling.document_converter")
openpyxl = pytest.importorskip("openpyxl")

from app.adapters.docling import DoclingAdapter  # noqa: E402
from app.config import Settings  # noqa: E402


@pytest.fixture(scope="module")
def workbook(tmp_path_factory):
    path = tmp_path_factory.mktemp("xlsx") / "교정 번호.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["설비", "성적서 번호", "압력"])
    sheet.append(["PX-01", 7, 0])
    sheet["B2"].number_format = "00000"
    sheet["C2"].number_format = '0.00" bar"'
    book.save(path)
    return path


def _plain(path) -> str:
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import DocumentConverter
    return DocumentConverter(allowed_formats=[InputFormat.XLSX]).convert(path).document.export_to_markdown()


def _console(path, runtime) -> str:
    return DoclingAdapter(Settings(runtime_dir=runtime)).parse(path, "XLSX").markdown


def test_plain_docling_is_the_same_before_and_after_a_console_conversion(workbook, tmp_path):
    before = _plain(workbook)
    assert "00007" not in before and "0.00 bar" not in before
    console = _console(workbook, tmp_path)
    assert "00007" in console and "0.00 bar" in console
    assert _plain(workbook) == before


def test_plain_and_console_conversions_at_the_same_time_keep_their_own_values(workbook, tmp_path):
    baseline = _plain(workbook)
    results: dict[str, list[str]] = {"plain": [], "console": []}
    errors: list[BaseException] = []
    start = threading.Barrier(4)

    def run(kind: str) -> None:
        try:
            start.wait(10)
            for _ in range(3):
                results[kind].append(_plain(workbook) if kind == "plain" else _console(workbook, tmp_path))
        except BaseException as exc:   # 스레드 안 실패를 시험 실패로 넘긴다
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(kind,)) for kind in ("plain", "console", "plain", "console")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not errors, errors
    assert len(results["plain"]) == 6 and all(text == baseline for text in results["plain"])
    assert len(results["console"]) == 6 and all("00007" in text and "0.00 bar" in text for text in results["console"])
