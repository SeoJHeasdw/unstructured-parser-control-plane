from pathlib import Path
import hashlib
import json

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.standards.store import StandardsStore
from main import create_app

ROOT = "/api/standards/sources"
SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "standards"
SAMPLE = {path.name: path for path in SAMPLES.rglob("*") if path.is_file()}
HEADERS = {"content-type": "application/octet-stream"}


def LIBRARY(tmp_path):
    return tmp_path / "standards" / "files" / "업무자료"


@pytest.fixture
def client(tmp_path):
    app = create_app(Settings(runtime_dir=tmp_path, standards_share=True))
    with TestClient(app, client=("10.20.0.2", 5000)) as c:
        yield c


def upload(client, name, folder="", domain="설비관리"):
    response = client.post(ROOT + "/file", params={"filename": name, "domain": domain, "folder": folder},
                           content=SAMPLE[name].read_bytes(), headers=HEADERS)
    assert response.is_success, response.text
    return response.json()["id"]


def test_real_sheet_to_interview_and_back(client):
    sheet = upload(client, "4_원천컬럼.xlsx", "원천/정의서")
    note = upload(client, "5_업무메모.txt", "인터뷰")
    other = upload(client, "5_업무메모.txt", domain="기타")
    assert upload(client, "4_원천컬럼.xlsx", "원천/정의서") == sheet
    url = f"{ROOT}/{sheet}"
    view = client.get(url + "/reader").json()
    assert view["item"]["folder"] == "원천/정의서"
    assert len(view["sheets"][0]["rows"]) == 15
    assert any("EQNO" in r for r in view["sheets"][0]["rows"])
    assert client.get(url + "/original").content == SAMPLE["4_원천컬럼.xlsx"].read_bytes()
    link, = client.get(url + "/links?focus=EQNO").json()
    assert link["id"] == note and not link["saved"]
    match = link["matches"][0]
    assert match["token"] == "EQNO"
    target = f"{ROOT}/{note}/reader?passage={match['passage']}"
    assert "설비 자산 번호" in client.get(target).json()["focus"]["body"]
    assert client.get(url + "/reader?passage=" + str(match["passage"])).status_code == 404
    for invalid in [other, sheet]:
        assert client.post(url + "/links", json={"target": invalid, "enabled": True}).status_code == 422
    for _ in range(2):
        assert client.post(url + "/links", json={"target": note, "enabled": True}).is_success
    assert client.get(f"{ROOT}/{note}/links").json()[0]["saved"]
    assert client.get(url + "/reader").json()["item"]["links"] == 1
    assert client.post(f"{ROOT}/{note}/links", json={"target": sheet, "enabled": False}).is_success
    assert not client.get(url + "/links").json()[0]["saved"]
    assert upload(client, "5_업무메모.txt", "원천") != note


def test_folder_validation_disk_versions_and_hidden_db_only_rows(client, tmp_path):
    params = {"domain": "자료", "filename": "a.txt"}
    for path in ["../a", "a//b", "/data", "C:/Data", "a/..", r"a\b", "a?", "끝."]:
        response = client.post(ROOT + "/file", params={**params, "folder": path}, content=b"EQNO", headers=HEADERS)
        assert response.status_code == 422
    for domain in ("../밖", "a/b"):
        assert client.post(ROOT + "/file", params={**params, "domain": domain}, content=b"EQNO", headers=HEADERS).status_code == 422
    store = StandardsStore(tmp_path)
    with store.session(write=True) as db:
        db.execute("INSERT INTO sources VALUES(1,'자료','a.txt','','db-only',4)")
        db.execute("INSERT INTO passages VALUES(1,1,'1~1줄','EQNO')")
    assert client.get(ROOT).json()["sources"] == []
    assert client.get("/api/standards/evidence", params={"domain": "자료", "q": "EQNO"}).json() == []
    assert client.get(ROOT + "/1/reader").json()["sheets"][0]["rows"] == [["1~1줄", "EQNO"]]
    assert client.get(ROOT + "/1/original").status_code == 404
    first, second = (client.post(ROOT + "/file", params=params, content=data, headers=HEADERS).json() for data in (b"EQNO", b"EQNO\n"))
    assert (first["path"], second["path"]) == ("자료/a.txt", "자료/a (2).txt") and first["id"] != second["id"]
    assert (LIBRARY(tmp_path) / "자료" / "a (2).txt").read_bytes() == b"EQNO\n"
    assert client.get(f"{ROOT}/{second['id']}/original").content == b"EQNO\n"
    assert client.get(f"{ROOT}/{first['id']}/pages/1").status_code == 404
    assert [s["title"] for s in client.get(ROOT).json()["sources"]] == ["a (2).txt", "a.txt"]


def test_files_put_in_the_folder_are_indexed_reread_and_forgotten(client, tmp_path):
    folder = LIBRARY(tmp_path) / "설비관리" / "인터뷰"
    folder.mkdir(parents=True)
    (folder / "메모.txt").write_text("EQNO는 설비 자산 번호", encoding="utf-8")
    (folder / "~$잠금.xlsx").write_bytes(b"x")
    (folder.parent / "그림.png").write_bytes(b"x")
    (LIBRARY(tmp_path) / "영역 밖.txt").write_text("EQNO", encoding="utf-8")
    [item] = client.get(ROOT).json()["sources"]
    assert (item["domain"], item["folder"], item["title"], item["error"]) == ("설비관리", "인터뷰", "메모.txt", "")
    assert client.get("/api/standards/evidence", params={"domain": "설비관리", "q": "EQNO"}).json()[0]["source"] == item["id"]
    (folder / "메모.txt").write_text("WKPRIOR는 작업지시 우선 순위입니다", encoding="utf-8")
    (folder / "깨짐.xlsx").write_bytes(b"not a workbook")
    listed = {s["title"]: s for s in client.get(ROOT).json()["sources"]}
    assert listed["메모.txt"]["id"] == item["id"] and listed["깨짐.xlsx"]["error"]
    assert client.get("/api/standards/evidence", params={"domain": "설비관리", "q": "EQNO"}).json() == []
    assert client.get("/api/standards/evidence", params={"domain": "설비관리", "q": "WKPRIOR"}).json()
    (folder / "메모.txt").unlink()
    assert [s["title"] for s in client.get(ROOT).json()["sources"]] == ["깨짐.xlsx"]


def test_workbooks_are_also_saved_in_the_results_folder(client, tmp_path):
    from urllib.parse import unquote
    body = {"filename": "컬럼설계.xlsx", "sheets": [{"name": "설계", "headers": ["컬럼"], "rows": [["EQNO"]]}]}
    first, again = (client.post("/api/standards/xlsx", json=body) for _ in range(2))
    saved = unquote(first.headers["x-standards-saved"])
    assert saved == unquote(again.headers["x-standards-saved"]) == "결과/컬럼설계.xlsx"
    assert (tmp_path / "standards" / "files" / saved).read_bytes() == first.content


def test_render_pdf_page(client):
    pytest.importorskip("pypdfium2")
    pytest.importorskip("PIL")
    from tests.pdf_fixtures import raster_pdf
    pdf = raster_pdf(visible="ACCOUNT_NO", image=False)
    params = {"domain": "자료", "filename": "a.pdf"}
    key = client.post(ROOT + "/file", params=params, headers=HEADERS, content=pdf).json()["id"]
    assert client.get(f"{ROOT}/{key}/pages/1").content.startswith(b"\x89PNG")
    assert client.get(f"{ROOT}/{key}/pages/2").status_code == 404


def test_scan_can_be_kept_for_visual_review_without_searchable_text(client):
    pytest.importorskip("pypdfium2")
    from tests.pdf_fixtures import raster_pdf
    pdf = raster_pdf(image=False)
    params = {"domain": "자료", "filename": "scan.pdf", "allow_scan": True}
    response = client.post(ROOT + "/file", params=params, headers=HEADERS, content=pdf)
    key = response.json()["id"]
    item = client.get(f"{ROOT}/{key}/reader").json()["item"]
    assert item["pages"] == 1 and item["size"] == 0
    assert client.get(f"{ROOT}/{key}/original").content == pdf
    assert client.get("/api/standards/evidence", params={"domain": "자료", "source": key}).json() == []


def test_mcp_lookup_supplies_reader_url(client, monkeypatch):
    from app.standards import mcp
    idx = upload(client, "5_업무메모.txt")
    monkeypatch.setenv("DOCOPS_STANDARDS_URL", "http://localhost:8000")
    monkeypatch.setattr(mcp, "api", lambda path: client.get("/api/standards/" + path).json())
    output = mcp.call("lookup", {"domain": "설비관리", "query": "EQNO"})
    assert f"http://localhost:8000/?view=evidence&source={idx}&passage=1" in output


def test_original_view_draws_workbooks_and_marks_pdf_pages(client):
    sheet = upload(client, "4_원천컬럼.xlsx", "원천")
    note = upload(client, "5_업무메모.txt", "인터뷰")
    drawn = client.get(f"{ROOT}/{sheet}/sheet", params={"cell": "A3"}).json()
    assert drawn["kind"] == "sheet" and drawn["cell"] == "A3"
    assert any("EQNO" in value for row in drawn["rows"] for value in row)
    assert client.get(f"{ROOT}/{sheet}/sheet", params={"sheet": "없는 시트"}).status_code == 409
    assert client.get(f"{ROOT}/{sheet}/media", params={"part": "xl/media/없음.png"}).status_code == 409
    assert client.get(f"{ROOT}/{note}/sheet").status_code == 409
    assert client.get(f"{ROOT}/{sheet}/original").headers["content-disposition"].startswith("attachment")
    pytest.importorskip("pypdfium2")
    from tests.pdf_fixtures import raster_pdf
    pdf = raster_pdf(visible="ACCOUNT_NO", image=False)
    key = client.post(ROOT + "/file", params={"domain": "자료", "filename": "a.pdf"}, headers=HEADERS, content=pdf).json()["id"]
    found = client.get(f"{ROOT}/{key}/pages/1/find", params={"text": "account_no"}).json()
    assert found["pages"] == 1 and len(found["hits"]) == 1
    assert client.get(f"{ROOT}/{key}/pages/2/find", params={"text": "x"}).status_code == 409
    inline = client.get(f"{ROOT}/{key}/original", params={"inline": True})
    assert inline.headers["content-type"] == "application/pdf" and inline.headers["content-disposition"].startswith("inline")
    assert inline.content == pdf
