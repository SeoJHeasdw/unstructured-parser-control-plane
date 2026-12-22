"""RTF(업무 시스템이 .doc로 내려 준 것 포함)와 Outlook의 압축 RTF 본문을 표·첨자·한글까지 그대로 읽는다."""
import io
import re
import struct
import zipfile

import pytest

from app import parse_policy
from app.adapters.msg import parse_msg
from app.config import Settings
from app.format_readers.rtf_to_docx import convert, decompress, message_html
from app.parsing import ParseEngine
from app.run_plan import source_dialect
from app.source_text import read_source
from app.verify import verify
from tests.edge_case_files import png
from tests.synthetic_files import outlook_msg

HEAD = (rb"{\rtf1\ansi\ansicpg949\uc1\deff0{\fonttbl{\f0\fnil\fcharset129 \'b1\'bc\'b8\'b2;}{\f1\froman\fcharset2 Symbol;}{\f2\fswiss\fcharset0 Arial;}"
        rb"{\f3\fnil\fcharset2 Wingdings;}}{\colortbl;\red0\green0\blue0;}{\stylesheet{\ql \snext0 Normal;}{\s1\outlinelevel0 \sbasedon0 heading 1;}{\*\cs10 Default Font;}}"
        rb"{\info{\author secret}}")


def ansi(text: str) -> bytes:
    """Word처럼 한글을 cp949 16진 바이트로 적는다."""
    return b"".join(bytes([byte]) if byte < 0x80 else b"\\'%02x" % byte for byte in text.encode("cp949"))


def cells(*texts: str, look: bytes) -> bytes:
    return b"\\trowd\\trleft-108" + look + b"\\pard\\intbl " + b"".join(b"{" + ansi(text) + b"\\cell }" for text in texts) + b"\\pard\\intbl {\\row }\n"


PLAN = ["Step", "Days", "온도"]
MERGED = (HEAD + rb"\pard\plain\s1 " + ansi("1. 시험 계획") + rb"\par \pard\plain "
          + cells(*PLAN, look=rb"\cellx1000\cellx2000\cellx3000")
          + cells("HCCF", "0,1,3,5", "17~25", look=rb"\clvmgf\cellx1000\clvmgf\cellx2000\clvmgf\cellx3000")
          + cells("", "", "", look=rb"\clvmrg\cellx1000\clvmrg\cellx2000\clvmrg\cellx3000")
          + cells("DS", "7", "", look=rb"\cellx1000\cellx2000\clvmrg\cellx3000")
          + cells("비고", "", "x", look=rb"\clmgf\cellx1000\clmrg\cellx2000\cellx3000")
          + rb"\pard\plain " + ansi("농도 5 ") + rb"{\f1 m}g/mL, 10{\super \'2d6}, H{\sub 2}O, 25{\super o}C, {\f3 \u-3872?} {\f2 1\'b5S \u8804?0.5}\par }")


@pytest.fixture
def parse(tmp_path):
    pytest.importorskip("docling.document_converter")

    def run(data: bytes, name: str = "report.doc", options: dict | None = None):
        path, fmt = tmp_path / name, name.rsplit(".", 1)[1].upper()
        path.write_bytes(data)
        settings = Settings(runtime_dir=tmp_path)
        settings.work.mkdir(parents=True, exist_ok=True)
        chosen = {**{policy.key: policy.default for policy in parse_policy.policies_for(fmt)}, **(options or {})}
        out = io.StringIO()
        done = ParseEngine(settings).convert(path, fmt, chosen, chosen, out)
        source = read_source(path, fmt, settings, source_dialect(fmt, done.evidence))
        spots = verify(source, out.getvalue(), [], done.parser, fmt, done.evidence)["spots"]
        rows = [[" ".join(cell.split()) for cell in line.strip("|").split("|")] for line in out.getvalue().split("\n") if line.startswith("|") and not re.fullmatch(r"[|\s:-]+", line)]
        return out.getvalue().replace("µ", "μ"), rows, [spot for spot in spots if spot["kind"] != "image_unread"], done
    return run


@pytest.mark.parametrize("name", ["report.doc", "report.rtf"])
def test_merged_tables_scripts_and_symbols(parse, name):
    text, rows, spots, done = parse(MERGED, name)
    assert rows == [PLAN, ["HCCF", "0,1,3,5", "17~25"], ["HCCF", "0,1,3,5", "17~25"], ["DS", "7", "17~25"], ["비고", "", "x"]]
    assert "## 1. 시험 계획" in text and "농도 5 μg/mL, 10⁻⁶, H₂O, 25°C, → 1μS ≤0.5" in text and "secret" not in text and not spots
    assert done.evidence["read_as"] == "DOCX" and any("RTF" in line for line in done.warnings) is (name == "report.doc")


def test_changes_hidden_text_fields_notes_and_text_boxes(parse):
    data = (HEAD + rb"\pard\plain {\revised " + ansi("새 값") + rb"}{\deleted " + ansi("옛 값") + rb"} {\v " + ansi("숨긴 글") + rb"}" + ansi("끝") + rb"\par "
            rb'{\field{\*\fldinst HYPERLINK "https://intranet.example/sop"}{\fldrslt SOP-1}} {\field{\*\fldinst SYMBOL 254 \\f "Wingdings"}{\fldrslt x}}'
            rb"{\field{\*\fldinst FORMCHECKBOX {\*\formfield{\fftype1\ffres25\ffdefres1{\*\ffname c1}}}}{\fldrslt }} " + ansi("적합") + rb"\par "
            rb"{\listtext 1.\tab}" + ansi("칭량") + rb"\par {\listtext\f1 \'b7\tab}" + ansi("완충액") + rb"\par "
            + ansi("각주") + rb"{\super \chftn}{\footnote \pard {\super \chftn} " + ansi("25 도에서 측정") + rb"}\par "
            + ansi("메모") + rb"{\*\atnid QA}{\*\atnauthor " + ansi("검토자") + rb"}\chatn{\*\annotation{\*\atnref 1}\pard " + ansi("근거 확인") + rb"\par}\par "
            rb"{\shp{\*\shpinst\shpleft1{\sp{\sn shapeType}{\sv 202}}{\shptxt \pard " + ansi("글상자 0.08") + rb"\par}}{\shprslt x}}" + ansi("옆 문단") + rb"\par "
            rb"{\upr{" + ansi("옛 글") + rb"}{\*\ud{\u44032?\u45208?}}}\par {\*\unknown hidden}{\header \pard " + ansi("문서번호 SOP-1") + rb"\par}}")
    text, _, spots, _ = parse(data)
    for part in ("새 값", "끝", "[SOP-1](https://intranet.example/sop)", "☑", "☒ 적합", "1. 칭량", "- 완충액", "글상자 0.08", "옆 문단", "가나", "메모 1(검토자): 근거 확인",
                 "25 도에서 측정", "문서번호 SOP-1"):
        assert part in text, part
    assert not any(part in text for part in ("옛 값", "숨긴 글", "옛 글", "hidden", "202")) and not spots
    assert "옛 값" in parse(data, options={"docx_changes": "original"})[0] and "숨긴 글" in parse(data, options={"docx_hidden_text": "include"})[0]


def test_nested_tables_and_pictures(parse):
    data = (HEAD + rb"\trowd\cellx1000\cellx4000\pard\intbl A\cell \pard\intbl\itap1 " + ansi("바깥") + rb"\par "
            rb"\pard\intbl\itap2 n1\nestcell n2\nestcell{\*\nesttableprops\trowd\cellx500\cellx900\nestrow}{\nonesttables\par}\pard\intbl\itap1\cell\row\pard "
            rb"{\*\shppict{\pict\pngblip " + png(20, 20).hex().encode() + rb"}}{\nonshppict{\pict\wmetafile8 00}}\par}")
    copy, reader = convert(data)
    with zipfile.ZipFile(io.BytesIO(copy)) as archive:
        assert archive.read("word/media/image1.png") == png(20, 20) and reader.missing_pictures == 0
    text, rows, spots, _ = parse(data)
    assert rows == [["A", "바깥 n1 n2"]] and "<!-- image -->" in text and not spots


@pytest.mark.parametrize("body, text", [
    (rb"{\f0 " + ansi("한글") + rb"} {\f2 " + ansi("한글") + rb"}", "한글 한글"),          # 글꼴 표시가 서유럽인 한글
    (rb"{\f2 caf\'e9 5\'b5S}", "caf\u00e9 5\u00b5S"),
    (rb"\u-10179?\u-8703? \uc2\u44032\'b0\'a1b \uc0\u44033c", "\U0001f601 \uac00b \uac01c"),
    (rb"a\~b\_c\-d {\*\unknown x}\{y\}\\", "a\u00a0b-cd {y}\\"),
])
def test_characters(body, text):
    copy, _ = convert(HEAD + rb"\pard " + body + rb"\par}")
    with zipfile.ZipFile(io.BytesIO(copy)) as archive:
        document = archive.read("word/document.xml").decode("utf-8")
    assert "".join(re.findall(r"<w:t [^>]*>([^<]*)</w:t>", document)) == text


def test_compressed_bodies_follow_the_published_examples():
    simple = bytes.fromhex("2d0000002b0000004c5a4675f1c5c7a703000a007263706731323542320af32068656c090020627705b06c647d0a800fa0")
    crossing = bytes.fromhex("1a0000001c0000004c5a4675e2d44b51410004205758595a0d6e7d010eb0")
    assert decompress(simple) == b"{\\rtf1\\ansi\\ansicpg1252\\pard hello world}\r\n"
    assert decompress(crossing) == b"{\\rtf1 WXYZWXYZWXYZWXYZWXYZ}"


def packed(rtf: bytes) -> bytes:
    return struct.pack("<II4sI", len(rtf) + 12, len(rtf), b"MELA", 0) + rtf


def test_html_kept_inside_rtf_is_restored():
    rtf = (rb"{\rtf1\ansi\ansicpg949\fromhtml1 \deff0{\fonttbl{\f0\fswiss Arial;}{\f2\fnil\fcharset129 \'b8\'bc\'c0\'ba;}}{\*\htmltag19 <html>}{\*\htmltag64 <p>}\htmlrtf {\htmlrtf0 "
           rb"\f2 " + ansi("허용") + rb" {\*\htmltag84 &lt;}\htmlrtf <\htmlrtf0  10{\*\htmltag148 <sup>}\htmlrtf {\super \htmlrtf0 6\htmlrtf }\htmlrtf0{\*\htmltag156 </sup>}\htmlrtf\par}\htmlrtf0{\*\htmltag72 </p>}}")
    assert message_html(packed(rtf)) == "<html><p>허용 &lt; 10<sup>6</sup></p>"


def test_an_outlook_message_with_only_a_rich_text_body(tmp_path):
    settings, path = Settings(runtime_dir=tmp_path), tmp_path / "mail.msg"
    path.write_bytes(outlook_msg("결과", rtf=MERGED))
    parsed = parse_msg(path, settings)
    assert "| HCCF | 0,1,3,5 | 17~25 |\n| HCCF | 0,1,3,5 | 17~25 |" in parsed.markdown and "10⁻⁶, H₂O, 25°C" in parsed.markdown
    source = read_source(path, "MSG", settings, {"policies": {"symbol_forms": "keep"}})
    assert not verify(source, parsed.markdown, [], parsed.parser, "MSG", parsed.evidence)["spots"]
