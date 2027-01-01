"""파서 플로우 목록(app/parser_flow.py): 화면에 그린 단계·차례·장면이 실제 코드와 같은지."""
import ast
import io
from pathlib import Path
import re
import sys
import zipfile

from fastapi.testclient import TestClient
import pytest

from app import contained, edge_cases, parse_policy, parser_flow
from app.adapters.ocr import ModelOcr
from app.adapters.registry import PARSER_BY_EXTENSION
from app.config import Settings
from app.ocr_model import OcrConnection
from app.parsing import ParseEngine
from app.source_text import read_source
from app.verify import verify
from tests.fake_ocr import FakeOcr
from main import create_app
from tests.test_edge_case_catalog import _test_names

APP = Path(parser_flow.__file__).resolve().parent
ROOT = APP.parents[1]
STAGES = [(flow, stage) for flow in parser_flow.FLOWS for stage in flow.stages]
PLATE = "PRESSURE GAUGE\nPG-018\nRANGE 0-25 bar"


def _parse(path: Path, tmp_path: Path):
    fmt = path.suffix[1:].upper()
    settings, output = Settings(runtime_dir=tmp_path / "rt"), io.StringIO()
    settings.work.mkdir(parents=True, exist_ok=True)
    values = {policy.key: policy.default for policy in parse_policy.POLICIES if fmt in policy.formats}
    done = ParseEngine(settings).convert(path, fmt, dict(values), values, output)
    return fmt, settings, output.getvalue(), done


def test_every_parsed_format_has_one_flow_and_every_edge_case_a_stage():
    formats = [fmt for flow in parser_flow.FLOWS for fmt in flow.formats]
    assert len(formats) == len(set(formats)) and set(formats) == set(PARSER_BY_EXTENSION)
    placed = {case for _, stage in STAGES for case in stage.cases}
    assert placed.isdisjoint(parser_flow.OUTSIDE) and placed | set(parser_flow.OUTSIDE) == set(edge_cases.BY_ID)


def test_every_stage_names_code_that_exists():
    for flow, stage in STAGES:
        assert stage.code, (flow.id, stage.id)
        for ref in stage.code:
            file, _, name = ref.partition("::")
            tree = ast.parse((APP / file).read_text(encoding="utf-8"))
            assert not name or name in {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}, ref


def test_the_second_look_is_drawn_only_where_it_runs():
    """app/witness/look가 고르는 형식과 화면의 '독립 검증'이 같다."""
    source = (APP / "witness" / "__init__.py").read_text(encoding="utf-8")
    seen = {fmt for group in re.findall(r"(?:el)?if fmt (?:==|in) (.+?)(?: and |:)", source) for fmt in re.findall(r'"([A-Z]+)"', group)}
    for flow in parser_flow.FLOWS:
        stage = next(stage for stage in flow.stages if stage.id == "witness")
        shown = set(flow.formats) if stage.formats is None else set(stage.formats)
        assert shown == seen & set(flow.formats), flow.id
        assert len(flow.checks) == len(parser_flow.QUESTIONS) and {level for level, _ in flow.checks} <= set(parser_flow.LEVELS)
        assert shown or "twice" not in {level for level, _ in flow.checks}, flow.id


def test_the_lanes_name_what_the_checks_really_look_at():
    """대조 줄은 대조 규칙이 내는 의심점 종류를, 독립 검증 줄은 검증기의 항목을 빠짐없이 적는다."""
    rules = "\n".join(path.read_text(encoding="utf-8") for path in (APP / "verify_rules").glob("*.py"))
    for flow in parser_flow.FLOWS:
        compare, witness = (next(stage for stage in flow.stages if stage.id == name) for name in ("compare", "witness"))
        for stage in (compare, witness):
            if stage.formats is None or stage.formats:
                assert stage.basis and stage.looks, (flow.id, stage.id)
        for _, kinds in compare.looks:
            assert all(f'"{kind}"' in rules for kind in kinds), (flow.id, kinds)
        if witness.looks:
            tallies = re.findall(r'Tally\("([a-z_]+)"', (APP / witness.code[0].partition("::")[0]).read_text(encoding="utf-8"))
            assert sorted(item for _, items in witness.looks for item in items) == sorted(tallies), flow.id


def test_each_witness_button_opens_a_tested_comparison():
    listing = parser_flow.listing({})
    assert [entry["label"] for entry in listing["outcomes"]] == ["일치", "어긋남", "확인 못 함", "제외"]
    for flow in listing["flows"]:
        stage = next(item for item in flow["stages"] if item["id"] == "witness")
        examples = stage["examples"]
        assert bool(examples) == bool(stage["formats"])
        if examples:
            assert "파서와 다른 방법" in stage["does"] and "원본과 대조" in stage["does"]
        assert [item["label"] for item in examples] == stage["looks"]
        assert len(set(stage["looks"])) == len(examples)
        for item in examples:
            file, _, name = item["test"].partition("::")
            assert name in _test_names(file)
            assert item["checks"] and item["original"] != item["parsed"]
            assert all(item[k] for k in ("question", "method", "original", "parsed", "finding", "review", "limit"))


def test_the_model_jobs_match_what_each_kind_of_model_is_asked(tmp_path):
    jobs = {job.id: job for job in parser_flow.JOBS}
    assert {job for _, stage in STAGES for job in stage.jobs} == set(jobs)
    assert all(bool(stage.jobs) or stage.branch is None or stage.branch.to != "model" for _, stage in STAGES)
    for job in jobs.values():
        file, _, name = job.code.partition("::")
        assert f" {name}(" in (APP / file).read_text(encoding="utf-8") or f"class {name}" in (APP / file).read_text(encoding="utf-8"), job.id
        assert job.policy is None or job.value in parse_policy.BY_KEY[job.policy].values
    for kind in ("document", "general"):
        ocr = ModelOcr(Settings(runtime_dir=tmp_path / "rt"), OcrConnection("", "http://127.0.0.1:9/v1", "", "m", kind=kind), {"image_description": "diagram"})
        assert ocr.reads_links is getattr(jobs["links"], kind), kind
    on = {value: {job["id"]: job["on"] for job in parser_flow.listing({"pdf_model_tables": value})["jobs"]} for value in ("leave", "ask")}
    assert not on["leave"]["again"] and on["ask"]["again"] and on["leave"]["read"]
    rereads = [flow.id for flow, stage in STAGES if "reread" in stage.jobs]
    assert rereads == ["pdf"]       # 의심점의 자리를 오려 다시 읽는 것은 PDF뿐이다(service.reread)


def test_every_setting_is_offered_in_the_flow_of_its_formats():
    flows = {flow["id"]: flow for flow in parser_flow.listing({})["flows"]}
    for flow in parser_flow.FLOWS:
        offered = {policy["key"] for stage in flows[flow.id]["stages"] for policy in stage["policies"]}
        assert offered == {policy.key for policy in parse_policy.POLICIES if policy.formats & set(flow.formats)}, flow.id


def test_scenes_show_what_the_parser_really_writes(tmp_path, monkeypatch):
    fake = FakeOcr(lambda prompt, png: PLATE)
    fake.env(monkeypatch)
    names, results = {}, {}
    try:
        for flow, stage in STAGES:
            scene = stage.scene
            if scene is None:
                continue
            where = (flow.id, stage.id)
            assert bool(scene.sample) != bool(scene.test), where
            if scene.test:
                file, _, name = scene.test.partition("::")
                assert name in names.setdefault(file, _test_names(file)), scene.test
                continue
            if scene.sample not in results:
                results[scene.sample] = _parse(ROOT / scene.sample, tmp_path)[2].split("\n")
            lines = results[scene.sample]
            assert all(line in lines for line in scene.result), (where, scene.result)
            assert not scene.naive or any(line not in lines for line in scene.naive), where
    finally:
        fake.close()


def test_scene_boxes_mark_the_text_they_talk_about():
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(ROOT / parser_flow.FLOW_PDF) as pdf:
        page = pdf[0]
        width, height = page.get_size()
        text = page.get_textpage()
        for stage in parser_flow.PDF.stages:
            if stage.scene and stage.scene.box and stage.id != "pictures":
                left, top, right, bottom = stage.scene.box
                inside = re.sub(r"\s", "", text.get_text_bounded(left * width, height * (1 - bottom), right * width, height * (1 - top)))
                for line in stage.scene.result:
                    for word in re.sub(r"[|\s]+", " ", line).split():
                        assert word in inside, (stage.id, word)
                if stage.scene.hidden:
                    hidden, (left, top, right, bottom) = stage.scene.hidden
                    under = text.get_text_bounded(left * width, height * (1 - bottom), right * width, height * (1 - top))
                    assert re.sub(r"\s", "", under) == re.sub(r"\s", "", hidden), stage.id
                    assert any(hidden in line for line in stage.scene.naive) and not any(hidden in line for line in stage.scene.result)
        text.close()
        page.close()


@pytest.mark.parametrize("sample", [parser_flow.FLOW_PDF, parser_flow.SHEET, parser_flow.TRACKED, parser_flow.HTML_SAMPLE, parser_flow.MAIL_SAMPLE, parser_flow.CSV_SAMPLE, "보관.zip"])
def test_stages_are_drawn_in_the_order_they_run(tmp_path, monkeypatch, sample):
    """단계마다 첫 함수가 처음 불린 차례가 화면의 차례와 같다."""
    path = ROOT / sample
    if sample == "보관.zip":
        path = tmp_path / sample
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("기록.txt", "시험 번호 TR-0091")
    flow = parser_flow.FLOW_OF[path.suffix[1:].upper()]
    drawn = [stage for stage in flow.stages if stage.formats is None or path.suffix[1:].upper() in stage.formats]
    wanted = {}
    for stage in drawn:
        file, _, name = stage.code[0].partition("::")
        wanted[(str(APP / file), name)] = stage.id
    order: list[str] = []

    def watch(frame, event, _):
        if event != "call":
            return
        stage = wanted.get((frame.f_code.co_filename, frame.f_code.co_name))
        if stage is None and frame.f_code.co_name in ("parse", "encoding_info"):       # 단계의 첫 함수가 클래스일 때
            stage = wanted.get((frame.f_code.co_filename, type(frame.f_locals.get("self")).__name__))
        if stage and stage not in order:
            order.append(stage)

    fake = FakeOcr(lambda prompt, png: PLATE)
    fake.env(monkeypatch)
    before = sys.getprofile()
    sys.setprofile(watch)
    try:
        fmt, settings, markdown, done = _parse(path, tmp_path)
        if fmt in contained.CONTAINERS:
            (tmp_path / "out").mkdir()
            contained.unpack(path, fmt, tmp_path / "out", contained.Limits())
        source = read_source(path, fmt, settings)
        verify(source, markdown, [location.model_dump() for location in done.locations], done.parser, fmt, done.evidence)
    finally:
        sys.setprofile(before)
        fake.close()
    assert order == [stage.id for stage in drawn if stage.id in order]
    skipped = {stage.id for stage in drawn} - set(order)
    assert skipped <= {"body"}, skipped     # HTML의 표 풀기는 첫 코드가 모듈이라 부른 함수로 짚지 않는다


def test_measured_numbers_are_the_ones_written_in_the_decisions():
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    for measure in parser_flow.MEASURES:
        assert re.search(rf"{measure['total']}건 중 {measure['found']}건", decisions), measure


def test_the_api_carries_the_current_settings_and_model_state(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as client:
        assert client.put("/api/live/parse-settings", json={"values": {"pdf_covered": "include"}}).status_code == 200
        body = client.get("/api/live/parser-flow").json()
    assert body["model"]["configured"] is False and body["pdf_layout_model"] is False
    pdf = next(flow for flow in body["flows"] if flow["id"] == "pdf")
    visible = next(stage for stage in pdf["stages"] if stage["id"] == "visible")
    assert next(policy for policy in visible["policies"] if policy["key"] == "pdf_covered")["value"].startswith("넣기")
    assert body["questions"] and all(len(flow["checks"]) == len(body["questions"]) for flow in body["flows"])
