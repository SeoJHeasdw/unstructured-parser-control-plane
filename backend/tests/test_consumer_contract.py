"""콘솔 밖 소비자 계약(docops-consumer/1): QC 요약, 파싱 조건 지문, SQLite 없는 변환.

WDI 노드가 콘솔 원장의 필드를 잘못 읽어 '대조 안 함'·'의심점 없음'·'검수 필요'를 모두 {"spots": null, "state": null}로 냈고(E7),
파싱 설정이 바뀌어도 이전 결과를 재사용했다(E6). 계약은 콘솔 쪽에서 상태를 명시적으로 바꾸고, 재사용 판정에 쓸 입력을 낸다.
"""
import ast
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import consumer, qc
from app.config import Settings
from app.run_plan import OptionError, options_for
from main import create_app
from tests.test_parse_policy import _mail, _parse

APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture(autouse=True)
def _no_model_connections(monkeypatch):
    for name in ("OCR_BASE_URL", "OCR_MODEL", "OCR_API_KEY", "OCR_MODE", "OCR_KIND", "DOCOPS_RECIPE_GENERATION", "DOCOPS_MAIL_BODY"):
        monkeypatch.delenv(name, raising=False)


def _source(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / "in" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _settings(tmp_path: Path, **values) -> Settings:
    return Settings(runtime_dir=tmp_path / "consumer", **values)


# ---------------------------------------------------------------- QC 요약: 대조를 마친 0과 대조하지 못함을 가른다

@pytest.mark.parametrize("report, state", [
    ({"spots_total": 1, "reasons": [qc.reason("no_contract", "")]}, "needs_review"),
    ({"spots_total": 0, "reasons": [qc.reason("no_contract", "")]}, "no_findings"),
    ({"spots_total": 0, "reasons": [qc.reason("scan", "")]}, "undetermined"),
    ({"spots_total": 0, "reasons": [qc.reason("supplement", "", blocking=False)]}, "pass_candidate"),
    ({"spots_total": 2, "reasons": [], "gate": {"state": "pass_candidate"}}, "pass_candidate"),  # 사람이 의심점을 모두 '맞음'으로 확인
])
def test_public_qc_takes_the_console_state_and_spot_count(report, state):
    public = consumer.public_qc({**report, "rule_version": "verify-x+abc"})
    assert public["state"] == state and public["spots"] == report["spots_total"] and public["rule_version"] == "verify-x+abc"
    assert public["reasons"] == sorted(r["code"] for r in report["reasons"] if r["blocking"]) and public["detail"] is None


@pytest.mark.parametrize("report", [
    {"spots": None, "state": None},                                           # WDI가 예전에 낸 모양
    {"total": 1, "state": "needs_review", "reasons": [], "rule_version": "r"},  # 콘솔에 없는 필드 이름
    {"spots_total": None, "reasons": [], "rule_version": "r"},
    {"spots_total": True, "reasons": [], "rule_version": "r"},
    {"spots_total": -1, "reasons": [], "rule_version": "r"},
    {"spots_total": 0, "reasons": None, "rule_version": "r"},
    {"spots_total": 0, "reasons": [{"message": "코드 없음"}], "rule_version": "r"},
    {"spots_total": 0, "reasons": []},
    {"spots_total": 0, "reasons": [], "rule_version": "r", "gate": {"state": "pending"}},
    [],
])
def test_an_incomplete_report_is_a_contract_error_not_a_clean_result(report):
    with pytest.raises(consumer.ContractError):
        consumer.public_qc(report)


def test_not_done_states_have_no_spot_count():
    for state in consumer.QC_NOT_DONE:
        public = consumer.qc_not_done(state, "사유")
        assert public["spots"] is None and public["state"] == state and public["detail"] == "사유"
    assert consumer.qc_not_done("not_run", "")["rule_version"] is None
    with pytest.raises(ValueError):
        consumer.qc_not_done("no_findings", "대조를 마친 상태는 public_qc로")
    assert not set(consumer.QC_DONE) & set(consumer.QC_NOT_DONE)
    assert set(consumer.QC_DONE) == set(qc.STATE_LABELS) - {"pending", "unavailable"}


# ---------------------------------------------------------------- 변환: 콘솔 원장과 같은 결과·QC

def test_e7_the_mail_body_setting_reaches_the_qc_summary(tmp_path):
    """같은 메일: 텍스트 본문이면 HTML에만 있는 줄 1곳 검수 필요, HTML 본문이면 의심점 없음."""
    path = _source(tmp_path, "정정.eml", _mail())
    plain = consumer.convert(path, _settings(tmp_path), {"mail_body": "plain"})
    html = consumer.convert(path, _settings(tmp_path), {"mail_body": "html"})
    assert (plain["qc"]["state"], plain["qc"]["spots"]) == ("needs_review", 1)
    assert (html["qc"]["state"], html["qc"]["spots"]) == ("no_findings", 0)
    assert plain["evidence"]["policies"] == {"mail_body": "plain", "attached_files": "read", "symbol_forms": "unify"} and html["policies"] == {**plain["policies"], "mail_body": "html"}
    assert plain["options"] == {"mail_body": "plain"} and "부적합" in html["markdown"] and "부적합" not in plain["markdown"]
    assert plain["recipe"]["key"] != html["recipe"]["key"]
    assert not (tmp_path / "consumer" / "documents.sqlite3").exists()
    assert list((tmp_path / "consumer" / "work").iterdir()) == []   # 임시 사본은 남기지 않는다


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt"))) as test_client:
        yield test_client


def _same_as_the_console(client, tmp_path: Path, name: str, data: bytes, options: dict | None = None) -> dict:
    stored, report = _parse(client, name, data, options)
    out = consumer.convert(_source(tmp_path, name, data), _settings(tmp_path), options)
    assert out["contract"] == consumer.CONTRACT and out["status"] == "completed"
    assert out["markdown"] == stored["markdown"] and out["locations"] == stored["locations"]
    assert out["warnings"] == stored["warnings"] and out["evidence"] == stored["evidence"] and out["fidelity"] == stored["fidelity"]
    assert (out["parser"], out["parser_version"]) == (stored["parser"], stored["parser_version"]) and out["options"] == stored["options"]
    assert out["qc"] == consumer.public_qc(report)   # 콘솔 verify 응답(gate·spots_total)을 같은 상태로 읽는다
    return out


def test_the_consumer_matches_the_console_for_mail_text_and_csv(client, tmp_path):
    _same_as_the_console(client, tmp_path, "정정.eml", _mail(), {"mail_body": "plain"})
    _same_as_the_console(client, tmp_path, "메모.txt", "시험 메모 LOT-77\r\n두 번째 줄\r\n".encode("utf-8"))
    out = _same_as_the_console(client, tmp_path, "표.csv", "항목;값\n온도;-70\n".encode("cp949"), {"csv_delimiter": ";", "encoding": "cp949"})
    assert out["qc"]["state"] == "pass_candidate" and out["qc"]["spots"] == 0


def test_the_consumer_matches_the_console_for_office_with_policies(client, tmp_path):
    pytest.importorskip("docling.document_converter")
    from tests.test_parse_policy import _hidden_sheet_with_text_box, _policy_book
    _same_as_the_console(client, tmp_path, "필터.xlsx", _policy_book("filtered", "=700+37"), {"xlsx_screened": "exclude"})
    _same_as_the_console(client, tmp_path, "숨긴 시트.xlsx", _hidden_sheet_with_text_box(), {"xlsx_hidden_sheets": "include"})


def test_failures_keep_the_console_codes_and_are_not_compared(tmp_path):
    settings = _settings(tmp_path)
    unsupported = consumer.convert(_source(tmp_path, "도면.xyz", b"data"), settings)
    assert (unsupported["status"], unsupported["error_code"]) == ("unsupported", "unsupported_format")
    assert unsupported["qc"]["state"] == "not_run" and unsupported["qc"]["spots"] is None and unsupported["markdown"] is None
    mismatch = consumer.convert(_source(tmp_path, "보고서.docx", "그냥 글".encode("utf-8")), settings)
    assert (mismatch["status"], mismatch["error_code"]) == ("failed", "format_mismatch") and mismatch["qc"]["state"] == "not_run"
    with pytest.raises(FileNotFoundError):   # 부르는 쪽 파일 문제는 문서 처리 결과가 아니다
        consumer.convert(tmp_path / "없는 파일.txt", settings)
    with pytest.raises(OptionError):          # 콘솔 처리 요청과 같은 옵션 검증
        consumer.convert(_source(tmp_path, "메모.txt", b"x"), settings, {"mail_body": "html"})


def test_a_qc_that_could_not_run_is_reported_beside_a_kept_parse(tmp_path, monkeypatch):
    path = _source(tmp_path, "메모.txt", "LOT-1 합격".encode("utf-8"))
    settings = _settings(tmp_path)
    clean = consumer.convert(path, settings)
    assert clean["status"] == "completed" and clean["qc"]["spots"] == 0

    from app.source_text import SourceUnavailable

    def unreadable(*args, **kwargs):
        raise SourceUnavailable("원본을 읽을 수 없습니다(시험).")

    monkeypatch.setattr(consumer, "read_source", unreadable)
    out = consumer.convert(path, settings)
    assert out["status"] == "completed" and out["markdown"] == clean["markdown"]
    assert out["qc"] == {"state": "unavailable", "spots": None, "rule_version": qc.rule_key(), "reasons": [], "detail": "원본을 읽을 수 없습니다(시험)."}
    monkeypatch.undo()

    monkeypatch.setattr(consumer, "verify_result", lambda *args, **kwargs: {"spots": None, "state": None})
    broken = consumer.convert(path, settings)
    assert broken["status"] == "completed" and broken["qc"]["state"] == "failed" and broken["qc"]["spots"] is None
    assert "계약" in broken["qc"]["detail"]

    monkeypatch.setattr(consumer, "verify_result", lambda *args, **kwargs: 1 / 0)
    crashed = consumer.convert(path, settings)
    assert crashed["qc"]["state"] == "failed" and "ZeroDivisionError" in crashed["qc"]["detail"]
    skipped = consumer.convert(path, settings, verify=False)
    assert skipped["qc"]["state"] == "not_run" and skipped["markdown"] == clean["markdown"]


# ---------------------------------------------------------------- 파싱 조건 지문: 결과를 바꾸는 입력만, 비밀값 없이

def test_the_recipe_is_stable_and_follows_every_layer_of_the_parse_setting(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    first = consumer.recipe(settings, "정정.eml")
    assert first == consumer.recipe(settings, "다른 이름.EML") and len(first["key"]) == 64
    assert first["inputs"]["options"] == {"mail_body": "auto", "attached_files": "read", "symbol_forms": "unify"} and first["inputs"]["parser"] == "python-eml"
    assert consumer.recipe(settings, "정정.eml", {"mail_body": "auto"})["key"] == first["key"]   # 기본값을 문서에 고른 것과 같다
    explicit = consumer.recipe(settings, "정정.eml", {"mail_body": "html"})
    monkeypatch.setenv("DOCOPS_MAIL_BODY", "html")                                            # .env 층
    assert consumer.recipe(settings, "정정.eml")["key"] == explicit["key"] != first["key"]
    monkeypatch.delenv("DOCOPS_MAIL_BODY")
    (settings.runtime_dir / "settings").mkdir(parents=True)
    (settings.runtime_dir / "settings" / "parsing.json").write_text(json.dumps({"mail_body": "plain"}), encoding="utf-8")   # 화면 저장값 층
    assert consumer.recipe(settings, "정정.eml")["inputs"]["options"]["mail_body"] == "plain"
    assert consumer.recipe(settings, "정정.eml", generation="2")["key"] != consumer.recipe(settings, "정정.eml")["key"]
    assert consumer.recipe(Settings(runtime_dir=tmp_path / "x", ooxml_prepare=False), "a.docx")["key"] != consumer.recipe(settings, "a.docx")["key"]


def test_the_recipe_names_the_ocr_model_but_not_its_address_or_key(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    before = {name: consumer.recipe(settings, name)["key"] for name in ("스캔.pdf", "보고서.docx", "사진.png", "메모.txt", "정정.eml")}
    monkeypatch.setenv("OCR_BASE_URL", "https://user:SECRET-PASS@gateway.invalid/v1")
    monkeypatch.setenv("OCR_MODEL", "doc-ocr-model")
    monkeypatch.setenv("OCR_API_KEY", "SECRET-KEY-VALUE")
    after = {name: consumer.recipe(settings, name) for name in before}
    for name in ("스캔.pdf", "보고서.docx", "사진.png"):
        assert after[name]["key"] != before[name] and after[name]["inputs"]["ocr"]["model"] == "doc-ocr-model"
    for name in ("메모.txt", "정정.eml"):   # OCR을 부르지 않는 형식
        assert after[name]["key"] == before[name] and after[name]["inputs"]["ocr"] is None
    text = json.dumps(after, ensure_ascii=False)
    assert "SECRET" not in text and "gateway.invalid" not in text and str(tmp_path) not in text
    monkeypatch.setenv("OCR_MODEL", "doc-ocr-model-2")
    assert consumer.recipe(settings, "스캔.pdf")["key"] != after["스캔.pdf"]["key"]


def test_the_recipe_fingerprints_pdf_model_files_by_content(tmp_path):
    from app.docling_models import PDF_FILES
    models = tmp_path / "models"
    for name in PDF_FILES:
        (models / name).parent.mkdir(parents=True, exist_ok=True)
        (models / name).write_bytes(b"A" * 64)
    settings = Settings(runtime_dir=tmp_path / "rt", docling_artifacts=models)
    first = consumer.recipe(settings, "a.pdf")
    assert first["inputs"]["parser"] == "docling" and str(models) not in json.dumps(first)
    weights = models / PDF_FILES[-1]
    weights.write_bytes(b"B" * 64)   # 같은 크기, 다른 가중치
    assert consumer.recipe(settings, "a.pdf")["key"] != first["key"]
    assert consumer.recipe(settings, "a.txt")["inputs"]["models"] is None


def test_the_recipe_code_covers_the_parse_path_and_not_the_console_or_the_rules():
    modules = {name for name, _ in consumer._closure(APP)}
    assert {"parsing", "run_plan", "consumer", "parse_policy", "adapters.docling", "adapters.eml", "adapters.text", "fidelity.probe",
            "fidelity.reveal", "format_readers.ooxml", "xlsx_layout"} <= modules
    assert not modules & {"service", "repository", "chunking", "retrieval_jobs", "verify", "source_text", "qc", "lineage"}
    assert not any(name.startswith(("routers", "agent", "witness", "verify_rules")) for name in modules)


def test_the_code_that_checks_tables_joins_the_recipe_only_when_it_can_change_the_result(tmp_path, monkeypatch):
    monkeypatch.setenv("OCR_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OCR_MODEL", "any")
    settings = Settings(runtime_dir=tmp_path / "rt")
    codes = [consumer.recipe(settings, name, {"pdf_model_tables": choice} if name.endswith("pdf") else None)["inputs"]["code"] for name, choice in (("a.pdf", "leave"), ("a.pdf", "ask"), ("a.docx", ""))]
    assert codes[0] == codes[2] != codes[1]
    assert "witness.pdf_tables" in {name for name, _ in consumer._closure(APP, True)}


def test_the_consumer_does_not_need_the_console_store_or_web_layer():
    tree = ast.parse((APP / "consumer.py").read_text(encoding="utf-8"))
    imported = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module]
    imported += [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    upward = [name for name in imported if name.split(".")[0] in ("fastapi", "starlette", "sqlite3")
              or name.startswith(("app.service", "app.repository", "app.routers", "app.agent", "main"))]
    assert not upward, upward


# ---------------------------------------------------------------- 묶음 처리: 형식마다 쓰는 옵션만, 모르는 값은 거절

def test_batch_options_keep_only_what_each_format_uses():
    batch = {"mail_body": "html", "xlsx_hidden": "include", "encoding": "cp949", "csv_delimiter": ";"}
    assert options_for("EML", batch) == {"mail_body": "html"}
    assert options_for("XLSX", batch) == {"xlsx_hidden": "include"}
    assert options_for("CSV", batch) == {"encoding": "cp949", "csv_delimiter": ";"}
    assert options_for("TXT", batch) == {"encoding": "cp949"}
    assert options_for("PDF", batch) == {}
    with pytest.raises(OptionError):
        options_for("EML", {"mail_body": "htlm"})
    with pytest.raises(OptionError):
        options_for("EML", {"mail_bdy": "html"})


# ---------------------------------------------------------------- 소비자의 재사용: 원본 해시 + 지문 (E6)

def test_e6_reuse_by_source_hash_and_recipe_follows_a_setting_change(tmp_path, monkeypatch):
    """plain → html → html: 두 번째는 다시 파싱하고(설정이 바뀜) 세 번째는 재사용한다. 결과 지문이 바뀌면 다음 단계도 다시 한다."""
    import hashlib
    path = _source(tmp_path, "정정.eml", _mail())
    settings = _settings(tmp_path)
    cache: dict = {}
    calls = {"parse": 0, "embed": 0}
    vectors: dict = {}

    def parse(body: str) -> dict:
        monkeypatch.setenv("DOCOPS_MAIL_BODY", body)   # 묶음 처리의 .env 층
        key = (hashlib.sha256(path.read_bytes()).hexdigest(), consumer.recipe(settings, path.name)["key"])
        if key not in cache:
            calls["parse"] += 1
            cache[key] = consumer.convert(path, settings)
        return cache[key]

    def embed(parsed: dict) -> list:
        output = hashlib.sha256((parsed["markdown"] + json.dumps(parsed["locations"])).encode("utf-8")).hexdigest()
        if output not in vectors:
            calls["embed"] += 1
            vectors[output] = [1, 0] if "부적합" not in parsed["markdown"] else [0, 1]
        return vectors[output]

    assert embed(parse("plain")) == [1, 0] and calls == {"parse": 1, "embed": 1}
    assert embed(parse("html")) == [0, 1] and calls == {"parse": 2, "embed": 2}
    assert embed(parse("html")) == [0, 1] and calls == {"parse": 2, "embed": 2}
