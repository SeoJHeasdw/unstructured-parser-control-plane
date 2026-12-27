"""OCR 모델 연결 확인용 합성 문서(samples/ocr-check). 그림 속에만 있는 글자를 경로별로 다르게 넣는다.

실행: backend/.venv/bin/python samples/fixture_builder/ocr_check.py   (macOS의 Apple SD Gothic Neo 글꼴 사용)
"""
from __future__ import annotations

import io
import json
import math
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parents[1] / "ocr-check"
FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
ANSWERS: list[dict] = []
WRITTEN: list[str] = []  # 지금 문서의 그림에 그린 글. 모델이 지어낸 숫자를 가르는 기준이 된다


def font(size: int, bold: bool = False):
    return ImageFont.truetype(FONT, size, index=6 if bold else 0)


def sheet(title: str, lines: list[str], table: list[list[str]], size=(1240, 900)) -> Image.Image:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    WRITTEN.extend([title, *lines, *(cell for row in table for cell in row)])
    draw.text((60, 44), title, font=font(48, True), fill="black")
    y = 130
    for line in lines:
        draw.text((60, y), line, font=font(30), fill="black")
        y += 52
    y += 16
    widths = [(size[0] - 120) // len(table[0])] * len(table[0])
    for row in table:
        x = 60
        for width, cell in zip(widths, row):
            draw.rectangle((x, y, x + width, y + 58), outline="black", width=2)
            draw.text((x + 14, y + 11), cell, font=font(28), fill="black")
            x += width
        y += 58
    return image


def png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def diagram(size: tuple[int, int], title: str, nodes: dict[str, tuple], links: list[tuple]) -> Image.Image:
    """nodes: 이름 → (글, x, y, 너비, 높이, 모양). links: (시작, 끝, 꺾이는 점들, 선 위의 글, 글 위치)."""
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    WRITTEN.extend([title, *(node[0] for node in nodes.values()), *(link[3] for link in links)])
    if title:
        draw.text((40, 30), title, font=font(40, True), fill="black")
    for text, x, y, w, h, shape in nodes.values():
        box = (x, y, x + w, y + h)
        if shape == "판단":
            draw.polygon([(x + w / 2, y), (x + w, y + h / 2), (x + w / 2, y + h), (x, y + h / 2)], outline="#223344", fill="#fff7e0", width=3)
        elif shape == "시작":
            draw.ellipse(box, outline="#223344", fill="#e8ffe8", width=3)
        else:
            draw.rectangle(box, outline="#223344", fill="#eef4ff", width=3)
        draw.multiline_text((x + w / 2, y + h / 2), text, font=font(32), fill="#111111", anchor="mm", align="center")
    for _, _, points, label, place in links:
        draw.line(points, fill="#334455", width=4)
        (x0, y0), (x1, y1) = points[-2:]
        angle = math.atan2(y1 - y0, x1 - x0)
        draw.polygon([(x1, y1), *((x1 - 24 * math.cos(angle + side), y1 - 24 * math.sin(angle + side)) for side in (-0.4, 0.4))], fill="#334455")
        if label:
            draw.text(place, label, font=font(26), fill="#aa0000")
    return image


def flow() -> tuple[Image.Image, list[list[str]]]:
    nodes = {"발견": ("일탈 발견", 550, 110, 400, 100, "시작"), "통보": ("QA 통보 (24시간 이내)", 520, 270, 460, 110, "처리"),
             "온도": ("온도 > 8 °C ?", 520, 440, 460, 220, "판단"), "격리": ("제품 격리\n(보류 라벨)", 1130, 490, 320, 120, "처리"),
             "종결": ("기록 후 종결", 50, 490, 320, 120, "처리"), "평가": ("안정성 평가\n(QC, 5영업일)", 1100, 760, 380, 120, "처리"),
             "판정": ("적합?", 1090, 990, 400, 220, "판단"), "출하": ("출하 승인", 560, 1040, 340, 120, "처리"), "폐기": ("폐기 · CAPA", 1130, 1330, 320, 110, "처리")}
    links = [("발견", "통보", [(750, 210), (750, 270)], "", None), ("통보", "온도", [(750, 380), (750, 440)], "", None),
             ("온도", "격리", [(980, 550), (1130, 550)], "예", (1030, 508)), ("온도", "종결", [(520, 550), (370, 550)], "아니오", (410, 508)),
             ("격리", "평가", [(1290, 610), (1290, 760)], "", None), ("평가", "판정", [(1290, 880), (1290, 990)], "", None),
             ("판정", "출하", [(1090, 1100), (900, 1100)], "적합", (970, 1058)), ("판정", "폐기", [(1290, 1210), (1290, 1330)], "부적합", (1305, 1250))]
    return diagram((1500, 1500), "그림 3. 온도 일탈 처리 흐름", nodes, links), [[nodes[a][0], nodes[b][0]] for a, b, *_ in links]


def systems() -> tuple[Image.Image, list[list[str]]]:
    nodes = {name: (name, x, y, 260, 110, "처리") for name, x, y in (
        ("시험 관리", 60, 380), ("생산 기록", 420, 120), ("품질 관리", 420, 640), ("데이터 허브", 800, 380), ("보고서 서버", 1180, 120), ("장기 보관소", 1180, 640))}
    links = [("시험 관리", "생산 기록", [(320, 420), (420, 190)], "시험 결과", (380, 300)), ("시험 관리", "품질 관리", [(320, 450), (420, 680)], "규격 이탈", (380, 548)),
             ("생산 기록", "데이터 허브", [(680, 180), (800, 410)], "배치 기록", (752, 270)), ("품질 관리", "데이터 허브", [(680, 690), (800, 460)], "일탈", (752, 570)),
             ("데이터 허브", "보고서 서버", [(1060, 410), (1180, 190)], "매일 06시", (1132, 290)), ("데이터 허브", "장기 보관소", [(1060, 460), (1180, 690)], "월 1회", (1132, 556))]
    return diagram((1500, 870), "", nodes, links), [[a, b] for a, b, *_ in links]


def numbers(texts: list[str]) -> list[str]:
    return sorted({found for text in texts for found in re.findall(r"\d+(?:[.,:]\d+)*", text)})


def add(file: str, route: str, expect: list[str], note: str = "", *, body: list[str] = (), links: list[list[str]] = (), exact: list[str] = ()) -> None:
    """body: 그림 밖에 글자로 적힌 글. exact: 적힌 그대로 옮겨야 하는 글(모델이 흔히 고쳐 쓴다)."""
    ANSWERS.append({"file": file, "route": route, "expect": expect, **({"links": [[" ".join(end.split()) for end in pair] for pair in links]} if links else {}),
                    "numbers": numbers([*WRITTEN, *body]), **({"exact": list(exact)} if exact else {}), **({"note": note} if note else {})})
    WRITTEN.clear()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    image = sheet("원료 입고 검사 성적서", ["문서번호: QC-IN-4471", "품명: 정제 완충액(인산염)", "판정: 적합  ·  검사자: 한지우"],
                  [["시험 항목", "기준", "결과"], ["수소이온농도(pH)", "7.2 ± 0.2", "7.31"], ["전기전도도", "≤ 15.0 mS/cm", "13.8 mS/cm"], ["엔도톡신", "< 0.25 EU/mL", "0.08 EU/mL"]])
    (OUT / "01_그림파일.png").write_bytes(png(image))
    add("01_그림파일.png", "이미지 파일", ["원료 입고 검사 성적서", "QC-IN-4471", "정제 완충액", "한지우", "수소이온농도", "전기전도도", "엔도톡신", "7.31", "13.8 mS/cm", "0.08 EU/mL", "7.2 ± 0.2"])

    first = sheet("세척 밸리데이션 기록", ["설비: 배양기 BR-207", "작업일: 2026-08-19", "잔류 총유기탄소: 312 ppb"],
                  [["채취 위치", "허용", "측정"], ["교반 날개 하단", "500 ppb", "287 ppb"], ["배출 밸브", "500 ppb", "341 ppb"]], (1240, 1754))
    second = sheet("일탈 및 조치 내용", ["일탈번호: DEV-0932", "2번 냉장고 온도가 9.4 °C까지 상승함", "조치: 문 고무 패킹 교체 후 재측정 4.1 °C"],
                   [["시각", "온도", "비고"], ["03:20", "9.4 °C", "경보 발생"], ["05:45", "4.1 °C", "정상 복귀"]], (1240, 1754))
    worn = [page.rotate(0.6, fillcolor="white").filter(ImageFilter.GaussianBlur(0.7)).convert("L") for page in (first, second)]
    worn[0].save(OUT / "02_스캔문서.pdf", "PDF", resolution=150, save_all=True, append_images=worn[1:])
    add("02_스캔문서.pdf", "글자 층 없는 스캔 PDF(2쪽)", ["세척 밸리데이션 기록", "배양기", "총유기탄소", "BR-207", "312 ppb", "교반 날개 하단", "341 ppb", "배출 밸브", "DEV-0932", "일탈 및 조치 내용", "경보 발생", "9.4 °C", "고무 패킹", "4.1 °C"], "0.6도 기울이고 흐리게 함")

    import openpyxl
    from openpyxl.drawing.image import Image as XlsxImage
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "점검"
    for row in (["점검 항목", "값"], ["필터 압력(셀에 적힌 값)", "1.8 bar"], ["사진", "아래 그림 참고"]):
        ws.append(row)
    xlsx_image = sheet("압력계 명판", ["모델: PG-63K", "제조번호: 88-20417", "측정 범위: 0 ~ 2.5 MPa"], [["교정일", "차기 교정일"], ["2026-03-11", "2027-03-10"]], (900, 520))
    ws.add_image(XlsxImage(io.BytesIO(png(xlsx_image))), "B6")
    book.save(OUT / "03_엑셀_속_그림.xlsx")
    add("03_엑셀_속_그림.xlsx", "XLSX 셀 + 그림", ["1.8 bar", "압력계 명판", "PG-63K", "88-20417", "2.5 MPa", "2027-03-10"], "1.8 bar는 셀 글자라 OCR 없이도 나와야 함", body=["1.8 bar"])

    import docx
    from docx.shared import Inches
    doc = docx.Document()
    doc.add_heading("현장 점검 보고", 1)
    doc.add_paragraph("본문 글자: 점검 구역은 B동 3층이다.")
    doc.add_picture(io.BytesIO(png(sheet("보관 조건 안내", ["품목: 동결건조 바이알", "보관 온도: -25 ~ -15 °C", "담당 부서: 품질보증팀"], [["구분", "수량"], ["입고", "1,240개"], ["출고", "385개"]], (900, 560)))), width=Inches(5))
    doc.save(OUT / "04_워드_속_그림.docx")
    add("04_워드_속_그림.docx", "DOCX 본문 + 그림", ["B동 3층", "보관 조건 안내", "동결건조 바이알", "-25 ~ -15 °C", "품질보증팀", "1,240개", "385개"], "B동 3층은 본문 글자라 OCR 없이도 나와야 함", body=["B동 3층"])

    from pptx import Presentation
    from pptx.util import Inches as PInches
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "분기 실적(제목은 글자)"
    slide.shapes.add_picture(io.BytesIO(png(sheet("배치별 수율", ["목표 수율: 92.5 %"], [["배치", "수율"], ["가동-01", "94.2 %"], ["가동-02", "89.7 %"]], (900, 460)))), PInches(1), PInches(1.6), width=PInches(7))
    deck.save(OUT / "05_파워포인트_속_그림.pptx")
    add("05_파워포인트_속_그림.pptx", "PPTX 제목 + 그림", ["분기 실적", "배치별 수율", "92.5 %", "가동-01", "94.2 %", "89.7 %"])

    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from tests.pdf_fixtures import raster_pdf
    (OUT / "06_글자와_그림이_섞인.pdf").write_bytes(raster_pdf("VALVE SET 6.5 bar", visible="Digital text line REV 14", width=520, height=200))
    add("06_글자와_그림이_섞인.pdf", "글자 층 + 큰 그림 PDF", ["REV 14", "VALVE SET", "6.5 bar"], "REV 14는 글자 층이라 OCR 없이도 나와야 함", body=["REV 14", "VALVE SET 6.5 bar"])

    image, links = flow()
    (OUT / "07_도식_흐름도.png").write_bytes(png(image))
    add("07_도식_흐름도.png", "도식 그림 파일", ["온도 일탈 처리 흐름", "일탈 발견", "QA 통보", "24시간 이내", "8 °C", "제품 격리", "보류 라벨", "기록 후 종결", "안정성 평가", "5영업일", "출하 승인", "부적합", "폐기", "CAPA"],
        "갈림길이 둘 있는 흐름도", links=links)

    image, links = systems()
    doc = docx.Document()
    doc.add_heading("시스템 연계 현황", 1)
    doc.add_paragraph("본문 글자: 연계 대상은 6개 시스템이다.")
    doc.add_picture(io.BytesIO(png(image)), width=Inches(6))
    doc.save(OUT / "08_도식이_든_워드.docx")
    add("08_도식이_든_워드.docx", "DOCX 속 도식", ["6개 시스템", "시험 관리", "생산 기록", "품질 관리", "데이터 허브", "보고서 서버", "장기 보관소", "시험 결과", "규격 이탈", "배치 기록", "매일 06시", "월 1회"],
        "선 위의 글까지 읽어야 함", body=["6개"], links=links)

    exact = ["설문폼 V1.2", "보관온돈", "시험성젹서", "SOP_QC-017", "-70 ℃", "2~8 ℃", "5 mPa·s", "0.50 MPa", "10⁻³", "1,234.50", "< 0.05", "0.0500"]
    rows = [["항목", "적힌 값", "비고"], ["문서", exact[0], ""], ["오타(그대로)", exact[1], exact[2]], ["문서번호", exact[3], exact[11]], ["보관 조건", exact[4], exact[5]],
            ["점도 / 압력", exact[6], exact[7]], ["균수 감소", exact[8], ""], ["함량 / 한도", exact[9], exact[10]]]
    image = sheet("표기 그대로 옮기기 확인", ["오타와 단위를 고치지 않고 적힌 대로 읽어야 합니다."], rows, size=(1240, 760))
    (OUT / "09_고쳐_쓰기_쉬운_표기.png").write_bytes(png(image))
    add("09_고쳐_쓰기_쉬운_표기.png", "이미지 파일 · 표기 보존", ["오타(그대로)", "보관 조건", "균수 감소"], "일부러 넣은 오타·위첨자·부호·자릿수·대소문자로 갈리는 단위", exact=exact)
    (OUT / "answers.json").write_text(json.dumps(ANSWERS, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["# OCR 모델 연결 확인용 합성 문서", "",
             "모두 지어낸 내용입니다. 콘솔에 OCR 모델을 연결한 뒤 이 문서들을 파싱해, 아래 글자가 결과에 있는지 봅니다. 자동으로 세려면 `scripts/ocr-check.py`를 실행합니다. 같은 게이트웨이의 두 모델을 견주려면 `--models`를 붙입니다.", "",
             "| 파일 | 보는 경로 | 결과에 있어야 할 글자 | 참고 |", "|---|---|---|---|"]
    lines += [f"| {a['file']} | {a['route']} | {' · '.join(a['expect'])} | {a.get('note', '')} |" for a in ANSWERS]
    lines += ["", "## 도식의 연결", "", "파싱 설정 '그림 설명'이 '도식의 연결만'일 때 결과의 '도식 연결:' 줄에 있어야 합니다. 선 위의 글은 있어도 되고 없어도 됩니다.", ""]
    lines += [f"- {a['file']}: " + " · ".join(f"{start} → {end}" for start, end in a["links"]) for a in ANSWERS if a.get("links")]
    (OUT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
