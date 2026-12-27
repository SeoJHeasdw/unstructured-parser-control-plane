"""파서 플로우 화면이 따라가는 합성 PDF 한 쪽(samples/parser-flow)과 그 쪽을 그린 그림.

덮어 둔 이전 값, 쪽 너비에서 바뀐 줄, 선이 없는 표, 글자가 그림에만 있는 명판을 한 쪽에 모았다.
글꼴은 화면과 함께 배포하는 Pretendard를 쓴 만큼만 넣는다(어느 PC에서나 같게 보인다).

실행: backend/.venv/bin/python samples/fixture_builder/parser_flow.py   (Chrome 필요. 다른 곳에 있으면 CHROME으로 알려 준다)
"""
from __future__ import annotations

import base64
import io
import os
from pathlib import Path
import subprocess
import tempfile

from PIL import Image, ImageDraw, ImageFont
import pypdfium2 as pdfium

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "samples" / "parser-flow" / "교정성적서_한쪽.pdf"
SHOT = ROOT / "frontend" / "src" / "assets" / "parser-flow-page.png"
FONT = ROOT / "frontend" / "src" / "assets" / "fonts" / "PretendardVariable.woff2"
CHROME = os.environ.get("CHROME", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
WIDTH, HEIGHT = 560, 500         # pt
ROWS = (("점검 지점", "기준", "실측", "판정"), ("1", "5.0 bar", "5.1 bar", "적합"), ("2", "10.0 bar", "10.0 bar", "적합"),
        ("3", "15.0 bar", "15.4 bar", "부적합"), ("4", "20.0 bar", "20.1 bar", "적합"))


def plate() -> str:
    """글자가 그림으로만 있는 명판(PNG data URL)."""
    image = Image.new("RGB", (840, 270), (205, 209, 215))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((16, 16, 824, 254), 24, outline=(82, 88, 100), width=5)
    for x, y in ((44, 44), (796, 44), (44, 226), (796, 226)):
        draw.ellipse((x - 10, y - 10, x + 10, y + 10), fill=(128, 134, 146))
    draw.text((88, 40), "PRESSURE GAUGE", font=ImageFont.load_default(size=40), fill=(44, 50, 62))
    draw.text((88, 88), "PG-018", font=ImageFont.load_default(size=88), fill=(20, 24, 34))
    draw.text((88, 188), "RANGE 0-25 bar", font=ImageFont.load_default(size=40), fill=(44, 50, 62))
    file = io.BytesIO()
    image.save(file, "PNG")
    return "data:image/png;base64," + base64.b64encode(file.getvalue()).decode()


def markup() -> str:
    def at(x: float, y: float, text: str, size: float = 13, style: str = "") -> str:
        return f'<p style="left:{x}pt;top:{y}pt;font-size:{size}pt;{style}">{text}</p>'
    parts = [at(56, 34, "압력계 교정 성적서", 21, "font-weight:700"), at(56, 68, "성적서 번호 CAL-2026-0417", 11, "color:#444"),
             at(56, 104, "이 성적서는 상온에서 네 지점을 차례로 잰 결과이며 다음 교정일까지 이 자리에"), at(56, 123, "그대로 게시한다."),
             at(56, 160, "기준값 10.5 bar", 15), at(196, 160, "15.0 bar (개정 13)", 15), '<i style="left:188pt;top:156pt;width:160pt;height:28pt"></i>']
    for number, row in enumerate(ROWS):
        parts += [at(x, 210 + 27 * number, text, 13, "font-weight:600" if not number else "") for x, text in zip((56, 200, 310, 430), row)]
    parts.append(f'<img src="{plate()}" style="left:56pt;top:362pt;width:311pt;height:100pt">')
    return (f'<meta charset="utf-8"><title>압력계 교정 성적서</title><style>@page{{size:{WIDTH}pt {HEIGHT}pt;margin:0}}'
            f'@font-face{{font-family:P;font-weight:45 920;src:url("{FONT.as_uri()}")}}'
            'body{margin:0;font-family:P;color:#111}p,i,img{position:absolute;margin:0;white-space:nowrap;line-height:1.3}i{background:#fff}</style>' + "".join(parts))


if __name__ == "__main__":
    OUT.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "page.html"
        source.write_text(markup(), encoding="utf-8")
        subprocess.run([CHROME, "--headless=new", f"--user-data-dir={folder}/profile", "--no-pdf-header-footer", "--allow-file-access-from-files",
                        "--virtual-time-budget=4000", f"--print-to-pdf={OUT}", source.as_uri()], check=True, capture_output=True, timeout=90)
    with pdfium.PdfDocument(OUT) as pdf:
        assert len(pdf) == 1
        pdf[0].render(scale=2.4).to_pil().convert("RGB").quantize(96).save(SHOT, optimize=True)
    print(OUT.stat().st_size, SHOT.stat().st_size)
