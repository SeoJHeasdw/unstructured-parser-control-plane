"""느린 PC 점검 스크립트: 이름을 드러내지 않고, 잰 값에 맞는 안내를 고른다."""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "speed-check.py"
spec = importlib.util.spec_from_file_location("speed_check", SCRIPT)
speed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(speed)

FINE = {"cores": 8, "memory": 16, "free": 8, "days": 1, "cpu": 10}
QUICK = {"folders": 1, "files": 1, "seconds": 0.1, "partial": False}


def test_advice_names_each_slow_part():
    assert len(speed.advice(FINE, 1, QUICK, 20, [])) == 1 and "보이지 않습니다" in speed.advice(FINE, 1, QUICK, 20, [])[0]
    slow = speed.advice({**FINE, "free": 1, "days": 30, "cpu": 95}, 120, {**QUICK, "seconds": 9}, 900, ["업무 자료 읽기 3/9"])
    assert len(slow) == 7
    unknown = dict.fromkeys(FINE)
    assert "보이지 않습니다" in speed.advice(unknown, 1, QUICK, None, [])[0]


def test_measuring_leaves_the_folder_as_it_was(tmp_path):
    (tmp_path / "가").mkdir()
    (tmp_path / "가" / "자료.txt").write_text("1", encoding="utf-8")
    assert speed.write_ms(tmp_path, count=2) > 0
    found = speed.folder_scan(tmp_path)
    assert (found["folders"], found["files"], found["partial"]) == (1, 1, False)
    assert sorted(p.name for p in tmp_path.rglob("*")) == ["가", "자료.txt"]
