"""XLSX 체크박스·옵션 단추(양식 컨트롤): 셀 위에 떠 있어 셀만 읽는 파서에서 빠지던 선택 상태를 칸 글자로."""
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.xlsx_controls import control_texts, read_controls
from main import create_app
from tests import edge_case_files as files

# 열, 열 안 px, 행, 행 안 px, 끝 열, px, 끝 행, px (0부터). Yes·No는 B2:C2 병합 칸 위에 나란히, Beacon은 B3:C3 위.
ROWS = {"A1": "항목", "B1": "결과", "D1": "비고", "A2": "전원 확인", "D2": "정상", "A3": "출력 장치", "D3": "확인"}
CONTROLS = [
    ("Yes", "Checkbox", 1, (1, 4, 1, 2, 1, 50, 1, 18)),
    ("No", "Checkbox", 0, (1, 56, 1, 2, 2, 30, 1, 18)),
    ("Beacon", "Checkbox", 1, (1, 4, 2, 2, 1, 60, 2, 18)),
    ("Single cell printer", "Checkbox", 0, (1, 66, 2, 2, 2, 60, 2, 18)),
]


def workbook(controls=CONTROLS, **options) -> bytes:
    return files.with_form_controls(files.xlsx(ROWS, merges=["B2:C2", "B3:C3"], sheet="점검"), controls, **options)


def test_checkboxes_become_cell_text_in_position_order_on_the_merged_cell(tmp_path):
    path = tmp_path / "점검표.xlsx"
    path.write_bytes(workbook())
    controls, unread = read_controls(path)
    assert unread == 0
    assert control_texts(controls["점검"]) == {(2, 2): "☑ Yes ☐ No", (3, 2): "☑ Beacon ☐ Single cell printer"}


def test_option_buttons_mixed_state_and_boxes_without_label(tmp_path):
    path = tmp_path / "점검표.xlsx"
    path.write_bytes(workbook([("예", "Radio", 1, (4, 2, 4, 2, 4, 30, 4, 18)), ("아니오", "Radio", 0, (4, 34, 4, 2, 4, 62, 4, 18)),
                               ("", "Checkbox", 2, (5, 2, 1, 2, 5, 20, 1, 18))]))
    controls, _ = read_controls(path)
    assert control_texts(controls["점검"]) == {(5, 5): "◉ 예 ○ 아니오", (2, 6): "▣"}


def test_controls_that_cannot_be_read_are_counted_not_dropped(tmp_path):
    path = tmp_path / "점검표.xlsx"
    path.write_bytes(workbook(activex=2, props_only=1))
    controls, unread = read_controls(path)
    assert unread == 3 and len(controls["점검"]) == 4
    plain = tmp_path / "보통.xlsx"
    plain.write_bytes(files.xlsx(ROWS))
    assert read_controls(plain) == ({}, 0)


def test_source_reader_and_preview_show_the_same_marks(tmp_path):
    pytest.importorskip("openpyxl")
    from app.source_preview import worksheet_preview
    from app.source_text import read_source
    path = tmp_path / "점검표.xlsx"
    path.write_bytes(workbook(CONTROLS + [("확인", "Checkbox", 1, (5, 2, 8, 2, 5, 40, 8, 18))]))
    source = read_source(path, "XLSX", Settings(runtime_dir=tmp_path / "rt"))
    cells = {cell["cell"]: cell["value"] for line in source.units[0].lines for cell in line.cells}
    assert cells["B2"] == "☑ Yes ☐ No" and cells["B3"] == "☑ Beacon ☐ Single cell printer" and cells["F9"] == "☑ 확인"
    assert [line.row for line in source.units[0].lines] == [1, 2, 3, 9]
    preview = worksheet_preview(path, "점검", "B2")  # 원본 보기는 컨트롤을 칸 값에 섞지 않고 원래 자리에 그린다
    assert preview["rows"][1][1] == "" and preview["rows"][2][1] == ""
    controls = [(item["at"], item["text"], item["from"]) for item in preview["drawings"] if item["kind"] == "control"]
    assert controls == [("B2", "☑ Yes", [1, 1, 2, 4]), ("B2", "☐ No", [1, 1, 2, 56]), ("B3", "☑ Beacon", [2, 1, 2, 4]),
                        ("B3", "☐ Single cell printer", [2, 1, 2, 66]), ("F9", "☑ 확인", [8, 5, 2, 2])]


def test_real_docling_result_keeps_checkbox_states_and_matches_the_source(tmp_path):
    pytest.importorskip("docling.document_converter")
    data = workbook(CONTROLS + [("확인", "Checkbox", 1, (5, 2, 8, 2, 5, 40, 8, 18))])  # 표 밖 F9
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as client:
        doc = client.post("/api/live/documents", files={"file": ("체크박스 점검표.xlsx", data, "application/octet-stream")}).json()
        assert client.post(f"/api/live/documents/{doc['id']}/process").status_code == 202
        for _ in range(300):
            if client.get(f"/api/live/documents/{doc['id']}").json()["status"] != "processing":
                break
            time.sleep(0.1)
        result = client.get(f"/api/live/documents/{doc['id']}/result").json()
        lines = result["markdown"].split("\n")
        assert any("| 전원 확인 | ☑ Yes ☐ No" in " ".join(line.split()) for line in lines), result["markdown"]
        assert any("| 출력 장치 | ☑ Beacon ☐ Single cell printer" in " ".join(line.split()) for line in lines)
        assert "체크박스 F9: ☑ 확인" in lines
        run = client.get(f"/api/live/documents/{doc['id']}/runs").json()["runs"][0]
        stored = client.get(f"/api/live/documents/{doc['id']}/runs/{run['run_id']}").json()
        located = next(loc for loc in stored["locations"] if loc.get("row") == 9)
        assert lines[located["start_line"] - 1] == "체크박스 F9: ☑ 확인" and located["column"] == 6
        assert any(w.startswith("체크박스·옵션 단추 5개의 선택 상태를 칸 글자로") for w in result["warnings"])
        for _ in range(100):
            report = client.get(f"/api/live/documents/{doc['id']}/verify").json()
            if "spots" in report:
                break
            time.sleep(0.2)
        touched = [spot for spot in report["spots"] if any(mark in spot["message"] for mark in "☑☐")]
        assert touched == [], touched
