"""웹 문서·메일의 HTML에서 글꼴·정렬·양식 칸·배치용 표 때문에 값이 다른 글자로 읽히거나 사라지지 않는다."""
from email.message import EmailMessage

import pytest

from app.adapters.eml import choose_body, html_text, parse_eml
from app.adapters.msg import parse_msg
from app.config import Settings
from app.format_readers.html_flow import open_markup
from app.source_text import read_source
from app.verify import verify
from tests.synthetic_files import outlook_msg


def shown(markup: str) -> str:
    return " ".join(html_text(f"<body><p>{markup}</p></body>").split())


@pytest.mark.parametrize("markup, text", [
    ('5 <font face="Symbol">m</font>g/mL', "5 μg/mL"),
    ('<span style="font-family:Symbol">a</span>-글로불린, <FONT FACE=Symbol>&sup3;</FONT> 95%', "α-글로불린, ≥ 95%"),
    ("방향 <span style='font-family:Wingdings;mso-char-type:symbol'>&agrave;</span> 다음, <font face=Wingdings>&#254;</font> 적합", "방향 → 다음, ☑ 적합"),
    ('<font face="Symbol, serif">한글 <font face="Arial">m</font></font>', "한글 m"),
    ("10<sup><b>6</b></sup>, 10<sup>&minus;6</sup>, 10<sup>&ndash;2</sup>, CO<sub><span>2</span></sub>", "10⁶, 10⁻⁶, 10⁻², CO₂"),
    ('10<span style="vertical-align: super; font-size:8pt">-6</span> mol, H<span style="vertical-align:sub">2</span>O', "10⁻⁶ mol, H₂O"),
    ('참고<sup><a href="#n1">1)</a></sup>', "참고¹⁾"),
    ("25<sup>o</sup>C, 25<sup><u>o</u></sup>&nbsp;C, 2<sup>0</sup> 회", "25°C, 25° C, 2⁰ 회"),
    ("n<sup>th</sup> &lt;0.5&gt; A&amp;B", "nth <0.5> A&B"),
    ('<input type=checkbox checked>적합 <input type="checkbox">부적합 <input type=radio checked>예 <input type=hidden value=비밀>', "☑ 적합 ☐ 부적합 ◉ 예"),
    ('담당 <input value="홍길동"> <textarea>첫 줄\n둘째</textarea>', "담당 홍길동 첫 줄 둘째"),
    ("<select><option>가<option selected>나</select> <select><option>선택<option>다</select> <select multiple><option selected>라<option selected>마</select>", "나 선택 라, 마"),
])
def test_text_is_what_the_browser_draws(markup, text):
    assert shown(markup).replace("µ", "μ") == text


def test_class_rules_in_the_style_block_are_followed():
    page = "<style>.s1, p.s2 {font-family: Symbol} .up {vertical-align:super} td.x {vertical-align:super}</style>"
    assert open_markup(page + '<span class="s1">b</span>10<b class=up>5</b><table><tr><td class=x>칸 2</td></tr></table>')[0].startswith(page + '<span class="s1">β</span>10⁵')
    assert "칸 2" in open_markup(page + "<table><tr><td class=x>칸 2</td></tr></table>")[0]


def test_untouched_markup_is_returned_byte_for_byte():
    page = '<!DOCTYPE html>\r\n<!-- <sup>2</sup> --><script>if (a<b) x="<sub>2</sub>"</script><![if !x]><P CLASS=a >글 &nbsp;&unknown; &#xAC00;</P><![endif]><br/>'
    assert open_markup(page)[0] == page


LAYOUT = """<table width="100%"><tr><td colspan="2"><h2>성적서</h2></td></tr><tr><td>메뉴<td>
<table border="1"><tr><th>Step</th><th>Days</th></tr><tr><td rowspan="2">HCCF</td><td>0,1,3,5</td></tr><tr><td>7</td></tr></table>
<p>비고: 이상 없음</p></td></tr><tr style="display:none"><td>숨긴 줄</td></tr></table>"""
DATA = """<table border="1"><tr><th>항목</th><th>값</th></tr><tr><td>A</td><td><table><tr><td>안1</td><td>안2</td></tr></table></td></tr>
<tr><td>B</td><td>2</td></tr><tr><td>C</td><td>3</td></tr></table>"""


def test_a_layout_table_is_opened_and_a_data_table_stays_a_table():
    text = html_text(LAYOUT)
    assert "| HCCF | 0,1,3,5 |\n| HCCF | 7 |" in text and "비고: 이상 없음" in text and "숨긴 줄" not in text and "| 메뉴" not in text
    assert "| A | 안1 안2 |\n| B | 2 |" in html_text(DATA)


def test_rowspan_zero_reaches_the_end_of_the_row_group():
    markup = '<table><tbody><tr><td rowspan="0">묶음</td><td>1</td></tr><tr><td>2</td></tr><tr><td>3</td></tr></tbody></table>'
    assert 'rowspan="3"' in open_markup(markup)[0]


def _spots(path, fmt: str, parsed, settings, body: str) -> list[dict]:
    source = read_source(path, fmt, settings, {"policies": {"mail_body": body, "symbol_forms": "keep"}})
    return verify(source, parsed.markdown, [], parsed.parser, fmt, parsed.evidence)["spots"]


BODY = f'<html><body><p>농도 5 <font face="Symbol">m</font>g/mL, 10<sup>6</sup></p>{LAYOUT}<ol start="3"><li>칭량</li><li>혼합</li></ol></body></html>'


@pytest.mark.parametrize("fmt", ["EML", "MSG"])
def test_mail_bodies_read_the_same_html_rules(tmp_path, fmt):
    settings, path = Settings(runtime_dir=tmp_path), tmp_path / f"mail.{fmt.lower()}"
    if fmt == "EML":
        message = EmailMessage()
        message["Subject"], message["From"] = "시험", "a@example.com"
        message.set_content("농도 5 ug/mL, 106")
        message.add_alternative(BODY, subtype="html")
        path.write_bytes(message.as_bytes())
        parse = parse_eml
    else:
        path.write_bytes(outlook_msg("시험", sender=("김검사", "kim@example.com"), body="농도 5 ug/mL, 106", html=BODY.encode("utf-8")))
        parse = parse_msg
    parsed = parse(path, settings, {"mail_body": "auto"})
    text = parsed.markdown.replace("µ", "μ")
    for part in ("농도 5 μg/mL, 10⁶", "| HCCF | 7 |", "3. 칭량", "4. 혼합"):
        assert part in text, part
    assert not _spots(path, fmt, parsed, settings, "auto")
    plain = parse(path, settings, {"mail_body": "plain"})
    assert "농도 5 ug/mL, 106" in plain.markdown and "HCCF" not in plain.markdown
    assert [spot["kind"] for spot in _spots(path, fmt, plain, settings, "plain")] == ["alternative_only"]


def test_the_plain_body_is_used_when_the_html_says_nothing_more():
    assert choose_body("값 7.0", "<p>값 <b>7.0</b></p>") == "plain" and choose_body("값", "<p>값</p><p>정정 7.1</p>") == "html"
    assert choose_body("", "<p>값</p>") == "html" and choose_body("값", "") == "plain" and choose_body("값 1", "<p>값 2</p>", "plain") == "plain"


def test_text_after_the_closing_body_tag_is_still_part_of_the_page():
    pages = "<html><head><title>1</title></head><body><p>첫 장</p></body></html>\n<html><body><p>둘째 장</p></body></html>\n"
    assert open_markup(pages)[0] == "<html><head><title>1</title></head><body><p>첫 장</p>\n<p>둘째 장</p>\n"
    alone = "<html><body><p>한 장</p></body></html>\n"
    assert open_markup(alone)[0] == alone


def test_html_files_use_the_same_rules_end_to_end(tmp_path):
    pytest.importorskip("docling.document_converter")
    from app.adapters.html import parse_html
    settings, path = Settings(runtime_dir=tmp_path), tmp_path / "page.html"
    path.write_text(f'<html><meta charset="utf-8">{BODY}{DATA}</html>', encoding="utf-8")
    parsed = parse_html(path, "HTML", settings)
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in parsed.markdown.split("\n") if line.startswith("|") and "--" not in line]
    assert rows == [["Step", "Days"], ["HCCF", "0,1,3,5"], ["HCCF", "7"], ["항목", "값"], ["A", "안1 안2"], ["B", "2"], ["C", "3"]]
    assert "10⁶" in parsed.markdown and parsed.evidence["symbols_converted"] == 1
    assert not verify(read_source(path, "HTML", settings, {"policies": {"symbol_forms": "keep"}}), parsed.markdown, [], parsed.parser, "HTML", parsed.evidence)["spots"]
