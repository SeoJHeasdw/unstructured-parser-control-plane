"""OCR 모델 연결 확인용 합성 문서(samples/ocr-check). 그림 속에만 있는 글자를 경로별로 다르게 넣는다.

실행: backend/.venv/bin/python samples/fixture_builder/ocr_check.py   (macOS의 Apple SD Gothic Neo 글꼴 사용)
"""
from __future__ import annotations

import io
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parents[1] / "ocr-check"
FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
ANSWERS: list[dict] = []


def font(size: int, bold: bool = False):
    return ImageFont.truetype(FONT, size, index=6 if bold else 0)


def sheet(title: str, lines: list[str], table: list[list[str]], size=(1240, 900)) -> Image.Image:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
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


def add(file: str, route: str, expect: list[str], note: str = "") -> None:
    ANSWERS.append({"file": file, "route": route, "expect": expect, **({"note": note} if note else {})})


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
    add("03_엑셀_속_그림.xlsx", "XLSX 셀 + 그림", ["1.8 bar", "압력계 명판", "PG-63K", "88-20417", "2.5 MPa", "2027-03-10"], "1.8 bar는 셀 글자라 OCR 없이도 나와야 함")

    import docx
    from docx.shared import Inches
    doc = docx.Document()
    doc.add_heading("현장 점검 보고", 1)
    doc.add_paragraph("본문 글자: 점검 구역은 B동 3층이다.")
    doc.add_picture(io.BytesIO(png(sheet("보관 조건 안내", ["품목: 동결건조 바이알", "보관 온도: -25 ~ -15 °C", "담당 부서: 품질보증팀"], [["구분", "수량"], ["입고", "1,240개"], ["출고", "385개"]], (900, 560)))), width=Inches(5))
    doc.save(OUT / "04_워드_속_그림.docx")
    add("04_워드_속_그림.docx", "DOCX 본문 + 그림", ["B동 3층", "보관 조건 안내", "동결건조 바이알", "-25 ~ -15 °C", "품질보증팀", "1,240개", "385개"], "B동 3층은 본문 글자라 OCR 없이도 나와야 함")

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
    add("06_글자와_그림이_섞인.pdf", "글자 층 + 큰 그림 PDF", ["REV 14", "VALVE SET", "6.5 bar"], "REV 14는 글자 층이라 OCR 없이도 나와야 함")

    (OUT / "answers.json").write_text(json.dumps(ANSWERS, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["# OCR 모델 연결 확인용 합성 문서", "",
             "모두 지어낸 내용입니다. 콘솔에 OCR 모델을 연결한 뒤 이 문서들을 파싱해, 아래 글자가 결과에 있는지 봅니다. 자동으로 세려면 `scripts/ocr-check.py`를 실행합니다.", "",
             "| 파일 | 보는 경로 | 결과에 있어야 할 글자 | 참고 |", "|---|---|---|---|"]
    lines += [f"| {a['file']} | {a['route']} | {' · '.join(a['expect'])} | {a.get('note', '')} |" for a in ANSWERS]
    (OUT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
