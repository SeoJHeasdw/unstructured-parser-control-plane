"""합성 전송, 프로세스 종료와 복구 시 대량 추천의 원자성."""
from concurrent.futures import ThreadPoolExecutor
import json
import multiprocessing
import os
from threading import Event
from time import monotonic, sleep
from urllib.error import HTTPError

from fastapi.testclient import TestClient
import pytest

from app import llm
from app.config import Settings
from app.standards import library
from app.standards.recommendation_runner import recover
from main import create_app
from tests.test_recommendations import ROOT, draft, seed
from tests.test_registration_metrics import Gateway, harness


def create(client, *, lines=(1,), document=True, budget=None, large=False):
    design = client.get(ROOT + "/designs/master").json()["design"]
    url = f"{ROOT}/designs/{design}/recommendations"
    store = client.app.state.standards
    revision = seed(store, design, 50000 if large else 100)
    ids = []
    if document:
        ids.append(library.save(store, "합성", "", "설명.txt", "ORDER_LOG 순서대로 부여하는 번호".encode())["id"])
    scope = {"filters": {"system": "A", "column_filter": json.dumps({"table": {"mode": "values", "values": ["ORDER_LOG"]}})}} if large else {"lines": lines}
    body = draft(client, url, {"revision": revision, "documents": ids, **scope})
    response = client.post(url, json={**body, "budget": budget or {}})
    response.raise_for_status()
    return f"{ROOT}/recommendations/{response.json()['id']}"


def command(client, url, action="start", **extra):
    job = client.get(url).json()
    body = {"job_revision": job["job_revision"], "request_key": f"{action}-{job['job_revision']}", **extra}
    result = client.post(url + "/" + action, json=body)
    assert result.status_code == 202, result.text
    return result.json()


def until(client, url, status="completed", timeout=10):
    end = monotonic()+timeout
    while monotonic() < end:
        job = client.get(url).json()
        if job["status"] == status:
            return job
        assert job["status"] in ("running", "queued", "pausing"), job
        sleep(.05)
    pytest.fail(str(job))


@pytest.mark.parametrize("document,count", [(True, 732), (False, 489)])
def test_all_243_after_start_response(harness, document, count):
    client, gateway, _ = harness
    url = create(client, large=True, document=document)
    assert not gateway.sent
    body = {"job_revision": 1, "request_key": "once"}
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: client.post(url+"/start", json=body), range(2)))
    assert responses[0].json() == responses[1].json() and responses[0].status_code == 202
    assert client.post(url+"/start", json={**body, "request_key": "second"}).status_code == 409
    assert client.post(url+"/pause", json=body).status_code == 409
    sleep(.2)
    job = until(client, url, timeout=120)
    assert job["counts"] == {"completed": 243}
    assert job["estimate"]["logical_calls_before_retries"] == job["usage"]["attempts"] == len(gateway.sent) == count
    assert job["usage"]["prompt_tokens"] == count * 31
    assert job["usage"]["request_bytes"] == sum(map(len, gateway.sent))
    assert job["usage"]["reserved"] == 0
    detail = client.get(url+"/rows/328").json()
    assert detail["proposal"]["review"] == "확인 완료"
    assert not detail["proposal"]["standard"]
    assert sum("target" in c for c in detail["proposal"]["nonstandard"]) == int(document)
    assert detail["steps"][0]["status"] == ("done" if document else "no_evidence")
    events = client.get(url+"/events?after=2").json()
    assert [e["seq"] for e in events["events"]] == list(range(3, 203))
    assert events["after"] == 202 and "ITEM_" not in str(events)


@pytest.mark.parametrize("key,limit,expected", [("attempts", 1, 1), ("request_bytes", 1, 0)])
def test_reserve_including_option_fallback(harness, key, limit, expected):
    client, gateway, _ = harness
    gateway.reject = True
    url = create(client, budget={key: limit})
    command(client, url)
    job = until(client, url, "paused")
    assert job["reason"] == "budget_"+key and job["usage"]["attempts"] == len(gateway.sent) == expected
    command(client, url, "resume", budget={key: 100000})
    job = until(client, url)
    assert job["usage"]["attempts"] == len(gateway.sent) == 5
    assert job["usage"]["prompt_tokens"] is None


def block_standard(monkeypatch, gateway):
    entered, release = Event(), Event()

    def send(req, **kwargs):
        if "사전" in json.loads(json.loads(req.data)["messages"][1]["content"]):
            entered.set()
            assert release.wait(10)
        return gateway(req, **kwargs)

    monkeypatch.setattr(llm.request, "urlopen", send)
    return entered, release


def test_pause_during_standard_and_continue_after_saved_response(harness, monkeypatch):
    client, gateway, _ = harness
    entered, release = block_standard(monkeypatch, gateway)
    url = create(client)
    command(client, url)
    assert entered.wait(5)
    assert command(client, url, "pause")["status"] == "pausing"
    release.set()
    assert until(client, url, "paused")["usage"]["attempts"] == 2
    assert client.get(url+"/rows/1").json()["proposal"]["nonstandard"]
    command(client, url, "resume")
    assert until(client, url)["usage"]["attempts"] == len(gateway.sent) == 4


def test_fenced_late_response_and_explicit_retry(harness, monkeypatch):
    client, gateway, _ = harness
    entered, release = block_standard(monkeypatch, gateway)
    url = create(client)
    command(client, url)
    assert entered.wait(5)
    with client.app.state.standards.session(write=True) as db:
        recover(db)
    release.set()
    job = until(client, url, "paused")
    assert job["counts"] == {"unknown_delivery": 1}
    body = dict(job_revision=job["job_revision"], request_key="risk", group_id=1, stage="standard", line=1)
    assert client.post(url+"/retry", json=body).status_code == 409
    assert client.get(url+"/rows/1").json()["proposal"] is None
    command(client, url, "retry", group_id=1, stage="standard", line=1, confirm_delivery_risk=True)
    assert until(client, url)["usage"]["attempts"] == len(gateway.sent) == 5


def crash(settings, url, point):
    llm._context = lambda: None
    gateway = Gateway()

    def send(req, **kwargs):
        result = gateway(req, **kwargs)
        if "사전" in json.loads(json.loads(req.data)["messages"][1]["content"]):
            os._exit(17)
        return result

    llm.request.urlopen = send
    with TestClient(create_app(settings)) as client:
        if point == "before":
            client.app.state.recommendation_runner.chat = lambda *_: os._exit(17)
        command(client, url)
        sleep(8)


@pytest.mark.parametrize("point", ["before", "sent"])
def test_kill_and_restart(tmp_path, monkeypatch, point):
    conn = llm.ModelConnection("primary", "", "https://synthetic.invalid", "", "demo")
    settings = Settings(tmp_path, models=(conn,))
    with TestClient(create_app(settings)) as client:
        url = create(client)
    process = multiprocessing.get_context("spawn").Process(target=crash, args=(settings, url, point))
    process.start()
    process.join(25)
    assert process.exitcode == 17
    gateway = Gateway()
    monkeypatch.setattr(llm.request, "urlopen", gateway)
    monkeypatch.setattr(llm, "_context", lambda: None)
    with TestClient(create_app(settings)) as client:
        job = until(client, url, "paused")
        assert job["reason"] == "recovery" and not gateway.sent
        if point == "before":
            command(client, url, "resume")
            assert until(client, url)["usage"]["attempts"] == len(gateway.sent) == 4
        else:
            assert job["counts"] == {"unknown_delivery": 1} and job["usage"]["attempts"] == 2
            assert client.post(url+"/resume", json=dict(job_revision=job["job_revision"], request_key="resume")).status_code == 409
            command(client, url, "cancel")
            assert not gateway.sent


def test_timeout_and_model_change(harness):
    client, gateway, _ = harness
    url = create(client)
    gateway.fault = "timeout"
    command(client, url)
    job = until(client, url, "paused")
    assert job["counts"] == {"unknown_delivery": 1} and len(gateway.sent) == 2
    client.app.state.standards_model_revision = lambda: "new"
    body = dict(job_revision=job["job_revision"], request_key="retry", group_id=1, stage="standard",
                line=1, confirm_delivery_risk=True)
    assert client.post(url+"/retry", json=body).status_code == 409


def test_backoff_and_practice(harness, monkeypatch):
    client, gateway, _ = harness
    url = create(client)
    times = []

    def send(req, **kwargs):
        times.append(monotonic())
        if len(times) == 1:
            raise HTTPError(req.full_url, 429, "busy", {"Retry-After": "1"}, None)
        return gateway(req, **kwargs)

    monkeypatch.setattr(llm.request, "urlopen", send)
    command(client, url)
    assert until(client, url)["usage"]["attempts"] == 5
    assert times[1]-times[0] >= 1
    body = dict(job_revision=1, request_key="no")
    assert client.post(ROOT+"/practice/recommendations/1/start", json=body).status_code == 409


def test_concurrent_budget_and_elapsed(harness, monkeypatch):
    client, gateway, _ = harness
    entered, release = block_standard(monkeypatch, gateway)
    url = create(client, lines=[86, 87], budget={"attempts": 2, "seconds": 60})
    command(client, url)
    assert entered.wait(5)
    release.set()
    job = until(client, url, "paused")
    assert job["usage"]["attempts"] == len(gateway.sent) == 2
    with client.app.state.standards.session(write=True) as db:
        db.execute("UPDATE recommend_runs SET elapsed=61")
    command(client, url, "resume", budget={"attempts": 7})
    assert until(client, url, "paused")["reason"] == "budget_seconds"
    assert len(gateway.sent) == 2
    command(client, url, "resume", budget={"seconds": 120})
    assert until(client, url)["usage"]["attempts"] == 7


def test_input_changed_during_transfer(harness, monkeypatch):
    client, gateway, _ = harness
    entered, release = block_standard(monkeypatch, gateway)
    url = create(client)
    command(client, url)
    assert entered.wait(5)
    with client.app.state.standards.session(write=True) as db:
        db.execute("UPDATE design_rows SET version=version+1 WHERE line=1")
    release.set()
    assert until(client, url, "paused")["counts"] == {"stale": 1}
    assert len(gateway.sent) == 2
    assert client.get(url+"/rows/1").json()["proposal"] is None


def test_stop_does_not_wait_for_a_model_call_still_running(monkeypatch, tmp_path):
    """모델 응답을 기다리는 작업이 있어도 종료는 짧은 시간 안에 끝난다. 그 작업은 다음 시작의 recover가 대기열로 되돌린다."""
    from types import SimpleNamespace
    import app.standards.recommendation_runner as runner_module

    release, claimed = Event(), []

    def claim(store):
        if claimed:
            return None
        claimed.append(True)
        return {"job": "scratch"}

    monkeypatch.setattr(runner_module, "SLOTS", 1)
    monkeypatch.setattr(runner_module, "STOP_SECONDS", 0.2)
    monkeypatch.setattr(runner_module, "claim", claim)
    monkeypatch.setattr(runner_module, "perform", lambda runner, step: release.wait(30))
    runner = runner_module.Runner(SimpleNamespace(database=tmp_path / "absent.sqlite3"), None, None)
    runner.start()
    runner.wake()
    for _ in range(500):
        if claimed:
            break
        sleep(0.01)
    started = monotonic()
    try:
        runner.stop()
        assert monotonic() - started < 2
    finally:
        release.set()
