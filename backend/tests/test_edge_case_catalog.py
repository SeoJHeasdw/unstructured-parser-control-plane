"""엣지 케이스 목록(app/edge_cases.py): 화면에 보이는 처리마다 그 처리를 고정한 시험·표본·파싱 설정이 실제로 있는지."""
import ast
from pathlib import Path

from fastapi.testclient import TestClient

from app import edge_cases, parse_policy
from app.config import Settings
from main import create_app

ROOT = Path(__file__).resolve().parents[2]
TESTS = Path(__file__).resolve().parent


def _test_names(file: str) -> set[str]:
    tree = ast.parse((TESTS / file).read_text(encoding="utf-8"))
    return {node.name for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")}


def test_every_case_names_existing_tests_samples_and_settings():
    ids = [case.id for case in edge_cases.CASES]
    assert len(ids) == len(set(ids))
    names: dict[str, set[str]] = {}
    for case in edge_cases.CASES:
        assert case.group in edge_cases.GROUPS and case.kind in edge_cases.KINDS, case.id
        assert case.title.strip() and case.trap.strip() and case.failure.strip() and case.handling.strip(), case.id
        assert case.tests, f"{case.id}: 처리를 고정한 시험이 없습니다"
        for ref in case.tests:
            file, _, name = ref.partition("::")
            if file not in names:
                assert (TESTS / file).is_file(), f"{case.id}: {file} 없음"
                names[file] = _test_names(file)
            assert name in names[file], f"{case.id}: {ref} 시험이 없습니다"
        for sample in case.samples:
            assert (ROOT / sample).is_file(), f"{case.id}: 표본 {sample} 없음"
        assert (case.kind == "setting") == (case.policy is not None), case.id
        assert case.policy is None or case.policy in parse_policy.BY_KEY, case.id


def test_every_parse_setting_is_explained_as_an_edge_case():
    """파싱 설정에 항목을 더하면 엣지 케이스 화면에도 왜 갈리는지 적는다."""
    assert {case.policy for case in edge_cases.CASES if case.policy} == set(parse_policy.BY_KEY)


def test_the_catalog_api_carries_the_current_setting(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as client:
        assert client.put("/api/live/parse-settings", json={"values": {"docx_comments": "exclude"}}).status_code == 200
        body = client.get("/api/live/edge-cases").json()
    assert body["groups"] == list(edge_cases.GROUPS) and set(body["kinds"]) == {"rule", "setting", "person"}
    comments = next(case for case in body["cases"] if case["id"] == "docx-comments")
    assert comments["policy"]["key"] == "docx_comments" and comments["policy"]["value"] == "exclude"
    assert comments["policy"]["default"] == "include" and comments["tests"] and comments["kind"] == "setting"
    assert next(case for case in body["cases"] if case["id"] == "xlsx-number-format")["policy"] is None


def test_each_parse_setting_names_its_edge_cases(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as client:
        listed = client.get("/api/live/parse-settings").json()["policies"]
        saved = client.put("/api/live/parse-settings", json={"values": {"docx_comments": "exclude"}}).json()["policies"]
    for policies in (listed, saved):
        by_key = {item["key"]: item["edge_cases"] for item in policies}
        assert set(by_key) == set(parse_policy.BY_KEY) and all(by_key.values())
        assert {"id": "docx-comments", "title": edge_cases.BY_ID["docx-comments"].title} in by_key["docx_comments"]
