"""EML 파서. 합성 메일과 임시 저장소만 쓴다."""
import time
from email.message import EmailMessage

from fastapi.testclient import TestClient

from app.adapters.eml import parse_eml
from app.config import Settings
from app.source_text import read_source
from app.verify import verify
from main import create_app
from tests.raw_upload import raw


def _mail() -> bytes:
    message = EmailMessage()
    message["Subject"] = "QC 결과 보고 | 배치 B-17"
    message["From"] = "qc@example.com"
    message["To"] = "lead@example.com"
    message["Date"] = "Fri, 27 Nov 2026 10:00:00 +0900"
    message.set_content("압력 17 bar 확인\n보관 2~8℃")
    message.add_alternative("<html><head><style>p{}</style></head><body><p>압력 <b>17 bar</b> 확인</p><script>x()</script>"
                            "<table><tr><td>항목</td><td>값</td></tr><tr><td>pH</td><td>6.1</td></tr></table></body></html>", subtype="html")
    message.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf", filename="COA.pdf")
    inner = EmailMessage()
    inner["Subject"] = "원 메일"
    inner.set_content("원 메일 본문 21 mL")
    message.add_attachment(inner)
    return bytes(message)


def test_the_html_body_is_chosen_once_when_it_has_text_the_plain_body_lacks(tmp_path):
    """HTML 본문에만 'pH 6.1' 표가 있다: 메일 프로그램이 보여 주는 HTML 하나만 낸다(텍스트 본문에만 있는 글은 화면에 없다)."""
    path = tmp_path / "보고.eml"
    path.write_bytes(_mail())
    settings = Settings(runtime_dir=tmp_path / "rt")
    parsed = parse_eml(path, settings)
    text = parsed.markdown
    assert text.startswith("# QC 결과 보고 | 배치 B-17") and "| 보낸 사람 | qc@example.com |" in text
    assert text.count("17 bar") == 1 and "| pH | 6.1 |" in text and "x()" not in text and "2~8℃" not in text
    assert "| COA.pdf | application/pdf | 13 B | 1.2 |" in text and "%PDF" not in text  # 첨부는 목록만
    assert "## 첨부 메일 (위치 1.3): 원 메일" in text and "원 메일 본문 21 mL" in text
    assert parsed.evidence == {"kind": "eml", "bodies": 2, "attachments": 1, "nested": 1, "inline_images": 0}
    assert parsed.warnings[0].startswith("첨부 1개:")
    source = read_source(path, "EML", settings)
    assert ["pH", "6.1"] in [line.columns for line in source.unit("body").lines]  # 원본도 HTML 표를 행·칸으로 따로 읽는다
    hidden = source.unit("plain-alternative")  # 텍스트 본문에만 있는 글은 숨긴 슬라이드처럼 정책으로 뺀 곳으로 남긴다
    assert hidden.kind == "hidden" and [line.text for line in hidden.lines] == ["보관 2~8℃"]
    result = verify(source, text, [], parsed.parser, "EML", parsed.evidence)
    assert result["spots"] == [] and next(u for u in result["units"] if u["key"] == "body")["coverage"] == 1.0
    assert "hidden_excluded" in [reason["code"] for reason in result["reasons"]]


def test_the_plain_body_stays_when_the_html_says_the_same(tmp_path):
    """인용 표시·굵게·문장 부호·그림 대체 글만 다른 HTML이면 표 꾸밈 없는 텍스트 본문을 낸다."""
    message = EmailMessage()
    message["Subject"] = "회신"
    message.set_content("압력 17 bar 확인\n담당: QC 김O준\n\n> 이전 메일: 보관 2~8℃ 유지")
    message.add_alternative("<p>압력 <b>17 bar</b> 확인</p><p>담당 - QC 김O준</p><img src='http://example.invalid/logo.png' alt='회사 로고'>"
                            "<blockquote>이전 메일 : 보관 2~8℃ 유지</blockquote>", subtype="html")
    path = tmp_path / "회신.eml"
    path.write_bytes(bytes(message))
    settings = Settings(runtime_dir=tmp_path / "rt")
    parsed = parse_eml(path, settings)
    assert "담당: QC 김O준" in parsed.markdown and "담당 - QC" not in parsed.markdown
    source = read_source(path, "EML", settings)
    assert all(unit.kind != "alternative" for unit in source.units)
    assert verify(source, parsed.markdown, [], parsed.parser, "EML", parsed.evidence)["spots"] == []


def test_html_only_body_keeps_tables_and_drops_scripts(tmp_path):
    message = EmailMessage()
    message["Subject"] = "HTML 메일"
    message.set_content("<p>압력 <b>17 bar</b></p><script>steal()</script><table><tr><td>항목</td><td>값</td></tr><tr><td>pH</td><td>6.1</td></tr></table>",
                        subtype="html")
    path = tmp_path / "h.eml"
    path.write_bytes(bytes(message))
    parsed = parse_eml(path, Settings(runtime_dir=tmp_path / "rt"))
    assert "압력 17 bar" in parsed.markdown and "steal" not in parsed.markdown
    assert "| 항목 | 값 |\n|---|---|\n| pH | 6.1 |" in parsed.markdown


def test_attachment_only_mail_is_not_a_failure_and_unsupported_formats_say_why(tmp_path):
    message = EmailMessage()
    message["Subject"] = "첨부만"
    message.add_attachment(b"data", maintype="application", subtype="octet-stream", filename="raw.bin")
    with TestClient(create_app(Settings(runtime_dir=tmp_path / "runtime"))) as client:
        doc_id = client.post("/api/live/documents", **raw("첨부만.eml", bytes(message))).json()["id"]
        client.post(f"/api/live/documents/{doc_id}/process")
        for _ in range(100):
            if client.get(f"/api/live/documents/{doc_id}").json()["status"] != "processing":
                break
            time.sleep(0.05)
        assert client.get(f"/api/live/documents/{doc_id}").json()["status"] == "completed"
        result = client.get(f"/api/live/documents/{doc_id}/result").json()
        assert "_(본문 없음)_" in result["markdown"] and any("본문이 없는 메일" in w for w in result["warnings"])
        zipped = client.post("/api/live/documents", **raw("묶음.zip", b"PK\x05\x06" + b"\0" * 18)).json()["id"]
        client.post(f"/api/live/documents/{zipped}/process")
        for _ in range(100):
            if client.get(f"/api/live/documents/{zipped}").json()["status"] != "processing":
                break
            time.sleep(0.05)
        doc = client.get(f"/api/live/documents/{zipped}").json()
        assert doc["status"] == "unsupported" and "구조 분석" in doc["error"] and "암호·보호 여부는 확인하지 않았습니다" in doc["error"]


def _dashboard_mail(with_plain: bool) -> bytes:
    """같은 계기판 그림(CID)을 HTML 본문에 넣은 메일. with_plain이면 글 본문 대체 표현을 더한다."""
    from email.message import EmailMessage
    message = EmailMessage()
    message["Subject"] = "계기판 확인"
    if with_plain:
        message.set_content("계기판 그림을 확인해 주세요.")
        message.add_alternative('<p>계기판 그림: <img src="cid:gauge@x"></p>', subtype="html")
        html_part = message.get_payload()[1]
    else:
        message.set_content('<p>계기판 그림: <img src="cid:gauge@x"></p>', subtype="html")
        html_part = message
    html_part.add_related(b"\x89PNG\r\n\x1a\nfake-gauge", maintype="image", subtype="png", cid="<gauge@x>")
    return bytes(message)


def test_pictures_in_the_html_alternative_are_listed_even_when_plain_text_is_shown(tmp_path):
    """글 본문 대체 표현이 있어도 HTML 쪽 그림을 '그림 0개·경고 없음'으로 잃지 않는다."""
    settings = Settings(runtime_dir=tmp_path / "rt")
    results = {}
    for with_plain in (False, True):
        path = tmp_path / f"mail-{with_plain}.eml"
        path.write_bytes(_dashboard_mail(with_plain))
        parsed = parse_eml(path, settings)
        results[with_plain] = parsed
        assert parsed.evidence["inline_images"] == 1, with_plain
        assert any(w.startswith("본문 안 그림 1개는 읽지 않았습니다") for w in parsed.warnings), with_plain
        assert "본문 그림 1개 (읽지 않음)" in parsed.markdown and "cid:gauge@x" in parsed.markdown
        check = verify(read_source(path, "EML", settings), parsed.markdown, [], parsed.parser, "EML", parsed.evidence)
        # 그림 속 글자(계기판 값)는 읽지 않았다: 텍스트 본문을 냈어도 메일 프로그램은 HTML과 그림을 보여 주므로 사람이 본다.
        assert [(spot["kind"], spot["line"]) for spot in check["spots"]] == [
            ("image_unread", parsed.markdown.split("\n").index(next(l for l in parsed.markdown.split("\n") if "cid:gauge@x" in l)) + 1)]
    plain = results[True]
    assert "계기판 그림을 확인해 주세요." in plain.markdown and "계기판 그림:" not in plain.markdown  # 대표 본문은 하나
    assert "표시하지 않은 대체 본문(HTML 등)" in plain.markdown and "(표시하지 않은 대체 본문)" in plain.warnings[-1]
    assert "| 표시한 본문 |" in results[False].markdown


def test_mail_nested_past_the_depth_limit_is_unread_in_the_source_not_missing(tmp_path):
    inner = EmailMessage()
    inner["Subject"] = "가장 안쪽"
    inner.set_content("가장 안쪽 본문 pH 6.1")
    for depth in range(4, 0, -1):
        outer = EmailMessage()
        outer["Subject"] = f"{depth}단계"
        outer.set_content(f"{depth}단계 본문")
        outer.add_attachment(inner)
        inner = outer
    path = tmp_path / "깊은.eml"
    path.write_bytes(bytes(inner))
    settings = Settings(runtime_dir=tmp_path / "rt")
    parsed = parse_eml(path, settings)
    assert "가장 안쪽 본문" not in parsed.markdown
    result = verify(read_source(path, "EML", settings), parsed.markdown, [], parsed.parser, "EML", parsed.evidence)
    assert result["spots"] == []
    unread = [r for r in result["reasons"] if r["code"] == "source_unread"]
    assert unread and "깊이 한도" in unread[0]["message"]
