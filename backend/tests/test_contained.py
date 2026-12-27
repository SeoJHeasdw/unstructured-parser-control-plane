"""메일의 첨부와 ZIP 속 파일(app/contained.py): 꺼내 별도 문서로 등록하고, 읽지 않은 것이 남으면 판정을 막는다. 합성 파일과 임시 저장소만 쓴다."""
from email.message import EmailMessage
import io
import sqlite3
import time
import zipfile

from fastapi.testclient import TestClient
import pytest

from app import contained
from app.config import Settings
from app.consumer import convert
from app.format_readers.zip_list import entries
from main import create_app
from tests.raw_upload import raw
from tests.synthetic_files import raw_zip

NOTE = "시험 번호 TR-0091\n함량 99.2 %\n".encode()


def pack(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()


def mail(files: dict[str, bytes], subject: str = "첨부 송부", body: str = "첨부 참고 바랍니다.") -> bytes:
    message = EmailMessage()
    message["Subject"], message["From"] = subject, "qc@example.com"
    message.set_content(body)
    for name, data in files.items():
        message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    return bytes(message)


class Console:
    def __init__(self, client: TestClient):
        self.client = client

    def settle(self) -> None:
        for _ in range(400):
            if not any(doc["status"] == "processing" for doc in self.docs()):
                return
            time.sleep(0.025)
        raise AssertionError("처리가 끝나지 않았습니다")

    def docs(self) -> list[dict]:
        return self.client.get("/api/live/documents", params={"limit": 200, "sort": "recent"}).json()["documents"]

    def add(self, name: str, data: bytes) -> str:
        return self.client.post("/api/live/documents", **raw(name, data)).json()["id"]

    def parse(self, doc_id: str, **options) -> dict:
        assert self.client.post(f"/api/live/documents/{doc_id}/process", json=options or None).status_code == 202
        self.settle()
        return self.files(doc_id)

    def files(self, doc_id: str) -> dict:
        return self.client.get(f"/api/live/documents/{doc_id}/contained").json()

    def state(self, doc_id: str) -> str:
        """목록의 판정. 원문 대조 화면의 판정과 늘 같아야 한다."""
        listed = next(doc for doc in self.docs() if doc["id"] == doc_id)["qc"]["state"]
        assert self.gate(doc_id)["state"] == listed
        return listed

    def gate(self, doc_id: str) -> dict:
        return self.client.get(f"/api/live/documents/{doc_id}/verify").json()["gate"]


@pytest.fixture
def console(tmp_path):
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "rt", zip_max_files=5, zip_max_mb=1))) as client:
        yield Console(client)


def by_name(found: dict) -> dict[str, dict]:
    return {item["name"]: item for item in found["files"]}


def test_attachments_become_their_own_documents_linked_to_the_mail(console):
    doc_id = console.add("송부.eml", mail({"성적서.txt": NOTE, "빈 파일.txt": b""}))
    found = by_name(console.parse(doc_id))
    child = found["성적서.txt"]["document"]
    assert child["status"] == "completed" and not found["성적서.txt"]["unread"]
    assert "TR-0091" in console.client.get(f"/api/live/documents/{child['id']}/result").json()["markdown"]
    assert "TR-0091" not in console.client.get(f"/api/live/documents/{doc_id}/result").json()["markdown"]
    assert found["빈 파일.txt"]["document"] is None and found["빈 파일.txt"]["unread"] is False    # 읽을 것이 없다
    assert [parent["id"] for parent in console.files(child["id"])["inside"]] == [doc_id]
    assert next(doc for doc in console.docs() if doc["id"] == child["id"])["inside"]["id"] == doc_id
    assert console.state(doc_id) == "no_findings"


def test_a_mail_with_an_unread_attachment_is_not_reported_as_clean(console):
    doc_id = console.add("송부.eml", mail({"성적서.txt": NOTE, "보고서.hwp": b"HWP Document File"}))
    found = by_name(console.parse(doc_id))
    assert found["보고서.hwp"]["document"] is None and found["보고서.hwp"]["reason"] == contained.NOTES["unsupported"]
    assert console.state(doc_id) == "undetermined"
    reason = next(item for item in console.gate(doc_id)["reasons"] if item["code"] == "files_unread")
    assert reason["blocking"] and "보고서.hwp(처리 경로가 없는 형식)" in reason["message"] and "1개" in reason["message"]
    clean = console.client.get("/api/live/documents", params={"qc": "no_findings"}).json()
    assert doc_id not in [doc["id"] for doc in clean["documents"]]
    assert console.client.get("/api/live/qc-summary").json()["states"]["undetermined"] == 1
    sample = console.client.get("/api/live/qc-sample", params={"mode": "random"}).json()
    assert "undetermined" in str(sample)


def test_the_same_file_in_two_mails_is_parsed_once(console):
    first, second = console.add("1.eml", mail({"공용양식.txt": NOTE})), console.add("2.eml", mail({"사본.txt": NOTE}, "다른 메일"))
    one = console.parse(first)["files"][0]["document"]
    two = console.parse(second)["files"][0]["document"]
    assert one["id"] == two["id"] and len(console.docs()) == 3
    assert len(console.client.get(f"/api/live/documents/{one['id']}/runs").json()["runs"]) == 1
    assert [parent["id"] for parent in console.files(one["id"])["inside"]] == [first, second]


def test_a_zip_is_opened_one_layer_only(console):
    inner = pack({"깊은 기록.txt": b"deep"})
    doc_id = console.add("송부.eml", mail({"자료.zip": pack({"기록/시험.txt": NOTE, "기록/또묶음.zip": inner, "__MACOSX/x": b"1", "기록/Thumbs.db": b"1"})}))
    archive = by_name(console.parse(doc_id))["자료.zip"]
    assert archive["document"]["status"] == "completed" and archive["unread_inside"] == 1
    inside = by_name(console.files(archive["document"]["id"]))
    assert set(inside) == {"시험.txt", "또묶음.zip"}
    assert inside["시험.txt"]["document"]["status"] == "completed" and inside["시험.txt"]["address"] == "기록/시험.txt"
    assert inside["또묶음.zip"]["document"] is None and inside["또묶음.zip"]["note"] == "nested-zip"
    assert console.state(archive["document"]["id"]) == "undetermined" and console.state(doc_id) == "undetermined"   # 안쪽에 남은 것도 메일의 판정을 막는다
    assert not any("깊은" in doc["name"] or "또묶음" in doc["name"] for doc in console.docs())


def test_a_mail_inside_a_zip_gives_its_files_but_not_its_zip(console):
    letter = mail({"성적서.txt": NOTE, "안쪽.zip": pack({"a.txt": b"x"})})
    doc_id = console.add("보관.zip", pack({"메일/송부.eml": letter}))
    child = console.parse(doc_id)["files"][0]["document"]
    found = by_name(console.files(child["id"]))
    assert found["성적서.txt"]["document"]["status"] == "completed" and found["안쪽.zip"]["note"] == "nested-zip"


def test_mails_attached_to_mails_stop_after_a_few_levels(tmp_path):
    message = mail({"맨안쪽.txt": NOTE})
    path = tmp_path / "깊은 메일.eml"
    path.write_bytes(message)
    folder = tmp_path / "out"
    folder.mkdir()
    assert contained.unpack(path, "EML", folder, contained.Limits(deep=True))[0].note == "too-deep" and not list(folder.iterdir())


@pytest.mark.parametrize("files, note", [({f"{n}.txt": b"x" for n in range(6)}, "too-many"), ({"큰.txt": b"0" * (1024 * 1024 + 1)}, "too-big")])
def test_a_zip_over_the_limit_is_left_whole(console, files, note):
    doc_id = console.add("큰묶음.zip", pack(files))
    item, = console.parse(doc_id)["files"]
    assert item["note"] == note and item["unread"] and len(console.docs()) == 1 and console.state(doc_id) == "undetermined"


def test_locked_broken_and_korean_named_entries(tmp_path):
    data = raw_zip([("제조기록.txt".encode("cp949"), NOTE, 0), ("잠김.txt".encode("cp949"), NOTE, 1), ("맥.txt".encode(), NOTE, 0), ("깨짐.txt".encode("cp949"), b"0123456789", 0)])
    path = tmp_path / "a.zip"
    path.write_bytes(data.replace(b"0123456789", b"0123456780"))     # CRC가 맞지 않는 항목
    folder = tmp_path / "out"
    folder.mkdir()
    with zipfile.ZipFile(path) as archive:
        assert [entry.name for entry in entries(archive)[0]] == ["제조기록.txt", "잠김.txt", "맥.txt", "깨짐.txt"]
    assert [(item.name, item.note) for item in contained.unpack(path, "ZIP", folder, contained.Limits())] == [
        ("제조기록.txt", None), ("잠김.txt", "encrypted"), ("맥.txt", None), ("깨짐.txt", "broken")]
    assert sorted(file.name for file in folder.iterdir()) == ["0", "2"]


def test_the_setting_leaves_only_the_list(console):
    doc_id = console.add("송부.eml", mail({"성적서.txt": NOTE}))
    item, = console.parse(doc_id, attached_files="list")["files"]
    assert item["note"] == "setting" and len(console.docs()) == 1 and console.state(doc_id) == "undetermined"
    item, = console.parse(doc_id)["files"]                      # 다시 파싱하면 그때의 설정으로 읽는다
    assert item["document"]["status"] == "completed" and console.state(doc_id) == "no_findings"


def test_an_attachment_that_fails_keeps_the_reason_until_it_is_read(console):
    doc_id = console.add("송부.eml", mail({"성적서.pdf": b"not a pdf at all"}))
    item, = console.parse(doc_id)["files"]
    assert item["document"]["status"] == "failed" and item["unread"] and item["reason"] == "이름과 내용의 형식이 다름"
    assert console.state(doc_id) == "undetermined"


def test_a_zip_result_lists_the_files_and_is_checked(console):
    doc_id = console.add("보관.zip", pack({"기록/시험|1.txt": NOTE, "그림.xyz": b"1"}))
    console.parse(doc_id)
    markdown = console.client.get(f"/api/live/documents/{doc_id}/result").json()["markdown"]
    assert "| 기록/시험\\|1.txt | 36 B |" in markdown and "| 그림.xyz | 1 B |" in markdown
    report = console.client.get(f"/api/live/documents/{doc_id}/verify").json()
    assert report["spots_total"] == 0 and report["units"][0]["coverage"] == 1.0


@pytest.mark.parametrize("name, data, code", [("표.zip", b"%PDF-1.4 x", "format_mismatch"), ("깨짐.zip", b"PK\x03\x04broken", "format_unrecognized")])
def test_a_zip_that_is_not_one_fails_with_a_reason(console, name, data, code):
    doc_id = console.add(name, data)
    console.client.post(f"/api/live/documents/{doc_id}/process")
    console.settle()
    assert console.client.get(f"/api/live/documents/{doc_id}").json()["error_code"] == code


def test_mails_parsed_before_attachments_were_read_are_held(tmp_path):
    settings = Settings(runtime_dir=tmp_path / "rt")
    with TestClient(create_app(settings)) as client:
        console = Console(client)
        with_file, plain = console.add("송부.eml", mail({"성적서.txt": NOTE})), console.add("글만.eml", mail({}))
        console.parse(with_file)
        console.parse(plain)
    with sqlite3.connect(settings.database) as conn:
        conn.execute("DROP TABLE contained_files")
    with TestClient(create_app(settings)) as client:
        console = Console(client)
        item, = console.files(with_file)["files"]
        assert item["note"] == "older" and "다시 파싱" in item["reason"]
        assert console.state(with_file) == "undetermined" and console.state(plain) == "no_findings"


def test_outside_the_console_a_mail_with_attachments_is_not_reported_as_clean(tmp_path):
    settings = Settings(runtime_dir=tmp_path / "rt")
    states = {}
    for name, files in (("a.eml", {"성적서.txt": NOTE}), ("b.eml", {})):
        (tmp_path / name).write_bytes(mail(files))
        states[name] = convert(tmp_path / name, settings)["qc"]
    assert states["a.eml"]["state"] == "undetermined" and "files_unread" in states["a.eml"]["reasons"]
    assert states["b.eml"]["state"] == "no_findings"
