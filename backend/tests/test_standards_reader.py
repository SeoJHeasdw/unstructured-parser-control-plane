from pathlib import Path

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
    app = create_app(Settings(runtime_dir=tmp_path))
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
    (folder.parent / "프로그램.exe").write_bytes(b"x")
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


def test_a_moved_file_keeps_its_id_links_and_pinned_evidence_and_a_deleted_one_leaves_nothing(client, tmp_path):
    sheet = upload(client, "4_원천컬럼.xlsx", "원천/정의서")
    note = upload(client, "5_업무메모.txt", "인터뷰")
    assert client.post(f"{ROOT}/{sheet}/links", json={"target": note, "enabled": True}).is_success
    (LIBRARY(tmp_path) / "설비관리" / "코드").mkdir()
    (LIBRARY(tmp_path) / "기타").mkdir()
    url = f"{ROOT}/{sheet}/move"
    assert client.post(url, json={"domain": "설비관리", "folder": "코드"}).json()["moved"]
    listed = {s["id"]: s for s in client.get(ROOT).json()["sources"]}
    assert (listed[sheet]["domain"], listed[sheet]["folder"], listed[sheet]["links"]) == ("설비관리", "코드", 1)
    assert (LIBRARY(tmp_path) / "설비관리" / "코드" / "4_원천컬럼.xlsx").is_file()
    assert not (LIBRARY(tmp_path) / "설비관리" / "원천" / "정의서" / "4_원천컬럼.xlsx").exists()
    assert client.get(f"{ROOT}/{sheet}/original").content == SAMPLE["4_원천컬럼.xlsx"].read_bytes()
    assert not client.post(url, json={"domain": "설비관리", "folder": "코드"}).json()["moved"]
    assert client.post(url, json={"domain": "기타", "folder": ""}).is_success
    assert client.get(ROOT).json()["sources"] and {s["id"]: s["domain"] for s in client.get(ROOT).json()["sources"]}[sheet] == "기타"
    assert upload(client, "4_원천컬럼.xlsx", "코드") != sheet
    assert client.post(url, json={"domain": "설비관리", "folder": "코드"}).status_code == 409
    assert client.post(url, json={"domain": "설비관리", "folder": "없는폴더"}).status_code == 404
    assert client.post(url, json={"domain": "../밖", "folder": ""}).status_code == 422
    assert client.post(f"{ROOT}/9999/move", json={"domain": "기타", "folder": ""}).status_code == 404

    assert client.delete(f"{ROOT}/{note}", params={"digest": listed[note]["digest"]}).json() == {"removed": 1}
    assert note not in {s["id"] for s in client.get(ROOT).json()["sources"]}
    assert not (LIBRARY(tmp_path) / "설비관리" / "인터뷰" / "5_업무메모.txt").exists()
    assert client.get(f"{ROOT}/{sheet}/links").status_code == 200
    assert client.get(f"{ROOT}/{sheet}/reader").json()["item"]["links"] == 0
    assert client.delete(f"{ROOT}/{note}").status_code == 404
    assert {s["id"] for s in client.get(ROOT).json()["sources"]} >= {sheet}


def test_copies_get_their_own_id_and_folders_move_or_rename_with_every_file_inside(client, tmp_path):
    sheet = upload(client, "4_원천컬럼.xlsx", "원천/정의서")
    note = upload(client, "5_업무메모.txt", "원천/정의서/부록")
    assert client.post(f"{ROOT}/{sheet}/links", json={"target": note, "enabled": True}).is_success
    library = LIBRARY(tmp_path)
    (library / "설비관리" / "코드").mkdir()
    twice = [client.post(f"{ROOT}/{sheet}/copy", json={"domain": "설비관리", "folder": "원천/정의서"}) for _ in range(2)]
    assert [r.json()["path"] for r in twice] == ["설비관리/원천/정의서/4_원천컬럼 (2).xlsx", "설비관리/원천/정의서/4_원천컬럼 (3).xlsx"]
    copied = twice[0].json()["id"]
    assert copied not in (sheet, note) and client.get(f"{ROOT}/{copied}/reader").json()["sheets"][0]["rows"]
    assert client.post(f"{ROOT}/{sheet}/copy", json={"domain": "설비관리", "folder": "없음"}).status_code == 404

    move = "/api/standards/folders/move"
    assert client.post(move, json={"domain": "설비관리", "path": "원천", "to_domain": "설비관리", "to_path": "코드/원천"}).json()["moved"]
    listed = {s["id"]: s for s in client.get(ROOT).json()["sources"]}
    assert (listed[sheet]["folder"], listed[note]["folder"], listed[sheet]["links"]) == ("코드/원천/정의서", "코드/원천/정의서/부록", 1)
    assert not (library / "설비관리" / "원천").exists()
    assert client.get(f"{ROOT}/{note}/original").content == SAMPLE["5_업무메모.txt"].read_bytes()
    assert client.post(move, json={"domain": "설비관리", "path": "코드", "to_domain": "설비관리", "to_path": "코드/원천/새"}).status_code == 422
    assert client.post(move, json={"domain": "설비관리", "path": "코드/원천", "to_domain": "설비관리", "to_path": "코드/원천"}).json()["moved"] is False
    (library / "설비관리" / "기존").mkdir()
    assert client.post(move, json={"domain": "설비관리", "path": "코드", "to_domain": "설비관리", "to_path": "기존"}).status_code == 409
    assert client.post(move, json={"domain": "설비관리", "path": "코드", "to_domain": "설비관리", "to_path": "없음/하위"}).status_code == 404
    assert client.post(move, json={"domain": "설비관리", "path": "", "to_domain": "설비", "to_path": "아래"}).status_code == 404
    assert client.post(move, json={"domain": "설비관리", "path": "", "to_domain": "설비", "to_path": ""}).json()["moved"]
    listed = {s["id"]: s for s in client.get(ROOT).json()["sources"]}
    assert (listed[sheet]["domain"], listed[sheet]["folder"]) == ("설비", "코드/원천/정의서")
    assert upload(client, "4_원천컬럼.xlsx", "코드/원천/정의서", domain="설비") == sheet


def test_word_hangul_and_image_files_are_kept_as_originals_without_being_read(client, tmp_path):
    names = {"설명서.docx": b"PK-docx", "발표.pptx": b"PK-pptx", "공문.hwp": b"hwp", "예전.xls": b"xls", "현장.JPG": b"\xff\xd8\xff-jpeg", "도면.png": b"\x89PNG-bytes"}
    ids = {}
    for name, data in names.items():
        response = client.post(ROOT + "/file", params={"filename": name, "domain": "설비관리", "folder": "원본"}, content=data, headers=HEADERS)
        assert response.status_code == 200, (name, response.text)
        assert response.json()["error"] == "" and response.json()["size"] == 0
        ids[name] = response.json()["id"]
    assert client.post(ROOT + "/file", params={"filename": "프로그램.exe", "domain": "설비관리"}, content=b"x", headers=HEADERS).status_code == 422
    listed = {s["title"]: s for s in client.get(ROOT).json()["sources"]}
    assert {listed[n]["format"] for n in names} == {"docx", "pptx", "hwp", "xls", "jpg", "png"}
    assert all(listed[n]["size"] == 0 and not listed[n]["error"] for n in names)
    assert client.get(f"{ROOT}/{ids['설명서.docx']}/reader").json()["sheets"] == []
    assert client.get(f"{ROOT}/{ids['설명서.docx']}/original").content == b"PK-docx"
    shown = client.get(f"{ROOT}/{ids['도면.png']}/original", params={"inline": "true"})
    assert shown.headers["content-type"] == "image/png" and shown.headers["content-disposition"].startswith("inline")
    assert "sandbox" in shown.headers["content-security-policy"]
    assert client.get(f"{ROOT}/{ids['설명서.docx']}/original", params={"inline": "true"}).headers["content-disposition"].startswith("attachment")
    assert client.post(f"{ROOT}/{ids['설명서.docx']}/move", json={"domain": "설비관리", "folder": ""}).json()["moved"]
    assert client.get("/api/standards/evidence", params={"domain": "설비관리", "q": "docx"}).json() == []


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


def test_top_folder_can_be_nested_promoted_and_trashed_only_after_confirming_its_files(client, tmp_path):
    sheet = upload(client, "4_원천컬럼.xlsx", "정의서")
    note = upload(client, "5_업무메모.txt", "")
    client.post(f"{ROOT}/{sheet}/links", json={"target": note, "enabled": True}).raise_for_status()
    folders = "/api/standards/folders"
    client.post(folders, json={"domain": "보관", "note": "기존 설명"}).raise_for_status()
    assert client.post(folders, json={"domain": "보관", "note": None}).json()["note"] == "기존 설명"
    origin = {"domain": "설비관리", "path": ""}
    client.post(folders + "/move", json={**origin, "to_domain": "보관", "to_path": "설비관리"}).raise_for_status()
    rows = {s["id"]: s for s in client.get(ROOT).json()["sources"]}
    assert (rows[sheet]["domain"], rows[sheet]["folder"], rows[note]["links"]) == ("보관", "설비관리/정의서", 1)
    client.post(folders + "/move", json={"domain": "보관", "path": "설비관리", "to_domain": "설비관리", "to_path": ""}).raise_for_status()
    trash = folders + "/trash"
    assert client.post(trash, json={**origin, "sources": [sheet]}).status_code == 409
    disk = LIBRARY(tmp_path) / "설비관리"
    assert disk.is_dir()
    change = disk / "추가.txt"
    change.write_text("새 자료", encoding="utf-8")
    confirmed = {**origin, "sources": [sheet, note]}
    assert client.post(trash, json=confirmed).status_code == 409
    assert change.is_file()
    more = next(s["id"] for s in client.get(ROOT).json()["sources"] if s["title"] == change.name)
    confirmed["sources"].append(more)
    response = client.post(trash, json=confirmed)
    assert response.is_success, response.text
    assert not disk.exists()
    assert (LIBRARY(tmp_path) / response.json()["trash"] / "정의서" / "4_원천컬럼.xlsx").read_bytes() == SAMPLE["4_원천컬럼.xlsx"].read_bytes()
    assert client.get(ROOT).json()["sources"] == []
    assert [f["domain"] for f in client.get(ROOT).json()["folders"]] == ["보관"]


def test_workbook_upload_indexes_the_readable_saved_file(client, tmp_path, monkeypatch):
    target = LIBRARY(tmp_path) / "설비관리" / "표.xlsx"
    body = b"unavailable-in-upload"
    workbook = SAMPLE["4_원천컬럼.xlsx"].read_bytes()
    raw = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda path: workbook if path == target and path.exists() else raw(path))
    result = client.post(ROOT + "/file", params={"domain": "설비관리", "filename": target.name},
                         content=body, headers=HEADERS).json()
    assert not result["error"] and result["size"] > 0
    assert raw(target) == body
    [row] = client.get(ROOT).json()["sources"]
    assert row["bytes"] == len(body) and not row["error"]
    assert row["size"] == result["size"]


@pytest.mark.parametrize("retry", ["reader", "refresh", "duplicate"])
def test_failed_workbook_recovers_without_timestamp_change(client, tmp_path, monkeypatch, retry):
    target = LIBRARY(tmp_path) / "설비관리" / "표.xlsx"
    workbook = SAMPLE["4_원천컬럼.xlsx"].read_bytes()
    raw = Path.read_bytes
    unavailable = b"not available"
    monkeypatch.setattr(Path, "read_bytes", lambda path: unavailable if path == target else raw(path))
    def put(data):
        return client.post(ROOT + "/file", params={"domain": "설비관리", "filename": target.name},
                           content=data, headers=HEADERS).json()
    result = put(unavailable)
    source = result["id"]
    assert result["error"] and not result["size"]
    monkeypatch.setattr(Path, "read_bytes", lambda path: workbook if path == target else raw(path))
    assert client.get(ROOT).json()["sources"][0]["error"]
    if retry == "reader":
        doc = client.get(f"{ROOT}/{source}/reader").json()
        assert doc["sheets"] and not doc["item"]["error"]
    elif retry == "refresh":
        client.get(ROOT, params={"retry_errors": True}).raise_for_status()
    else:
        assert put(workbook)["duplicate"]
    [row] = client.get(ROOT).json()["sources"]
    assert not row["error"] and row["size"] > 0 and row["id"] == source
    hits = client.get("/api/standards/evidence", params={"domain": "설비관리", "q": "EQNO"}).json()
    assert hits and hits[0]["source"] == source


def test_failed_workbook_keeps_original_access_without_guessing_cause(client):
    raw = b"not a workbook"
    result = client.post(ROOT + "/file", params={"domain": "설비관리", "filename": "표.xlsx"},
                         content=raw, headers=HEADERS).json()
    assert result["error"] and "DRM" not in result["error"] and "8바이트" not in result["error"]
    url = f"{ROOT}/{result['id']}"
    doc = client.get(url + "/reader").json()
    assert doc["item"]["error"] and not doc["sheets"]
    assert client.get(url + "/original").content == raw
