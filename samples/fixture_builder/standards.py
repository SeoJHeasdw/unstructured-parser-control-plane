"""데이터 표준 시나리오용 합성 자료(samples/standards)를 만든다. openpyxl이 필요하다."""
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "standards"
AREA = OUT / "업무자료" / "설비관리"
FOLDER_NOTES = {
    AREA: "생산 설비의 자산 등록과 정비 작업",
    AREA / "설계": "시스템 설계 산출물",
    AREA / "설계" / "원천": "원천 테이블·컬럼 목록과 표본 값. 컬럼명이 처음 나오는 곳",
    AREA / "인터뷰": "담당자 구두 설명. 확정 전이라 정의서와 다르면 확인",
    AREA / "정의서": "확정된 업무 정의서·규정. 가장 믿을 만한 설명",
    AREA / "코드": "코드값의 뜻(A=사용, I=미사용 같은 표)",
}
for folder, note in FOLDER_NOTES.items():
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".설명.txt").write_text(note + "\n", encoding="utf-8")
(OUT / "사전").mkdir(exist_ok=True)
(OUT / "신청").mkdir(exist_ok=True)

# 단어 | 약어 | 영문명 | 이음동의어 | 금칙어 | 정의
WORD_TABLE = """
설비|EQUIP|Equipment|장비|기기|제조와 지원 업무에 쓰는 기계&장치&시설
자산|AST|Asset|||조직이 소유하고 관리 대상으로 등록한 것
번호|NO|Number||넘버|대상을 구분하려고 부여하는 값
상위|PAR|Parent|||계층에서 한 단계 위에 있는 것
참조|FT|Reference|||다른 대상을 가리키는 것
제조업체|MFR|Manufacturer|제조사,메이커||물품을 만든 회사
일련|SRL|Serial|||순서대로 이어지는 것
식별자|ID|Identifier||아이디|대상을 하나로 특정하는 값
작업|WRK|Work|||사람이 수행하는 일
지시|ORD|Order|||해야 할 일을 알리는 것
작업지시|WO|Work Order|||정비 작업의 내용과 대상을 적어 내리는 지시
작업자|WKR|Worker|||작업을 수행하는 사람
자원|RSRC|Resource|||작업에 투입하는 인력&자재&도구
원|KRW|Won|||대한민국 통화 단위
코드|CD|Code|||정해진 값 목록에서 고르는 부호
명|NM|Name|명칭,이름||대상을 부르는 말
유형|TYP|Type||타입|성질이 같은 것끼리 나눈 갈래
상태|STS|Status|||어느 시점의 형편
일자|DT|Date|날짜||연&월&일
일시|DTM|Datetime|||연&월&일과 시&분&초
시작|STRT|Start|||어떤 일의 처음
종료|END|End|||어떤 일의 끝
계획|PLAN|Plan|||앞으로 할 일을 미리 정한 것
실적|ACTL|Actual|||실제로 수행한 결과
정비|MNT|Maintenance|보전||설비의 성능을 유지&회복하는 활동
예방|PREV|Preventive|||고장이 나기 전에 막는 것
고장|FAIL|Failure|||설비가 제 기능을 하지 못하는 것
원인|CAUS|Cause|||어떤 일이 일어난 까닭
조치|ACTN|Action|||문제를 해결하려고 한 일
위치|LOC|Location|||대상이 놓인 곳
부서|DEPT|Department|||조직의 업무 단위
담당자|PIC|Person In Charge|||업무를 맡은 사람
설치|INSTL|Installation|||설비를 자리에 놓아 쓸 수 있게 하는 것
폐기|DSPS|Disposal|||더 쓰지 않기로 하여 없애는 것
취득|ACQ|Acquisition|||자산을 사거나 넘겨받는 것
금액|AMT|Amount|||돈의 액수
수량|QTY|Quantity|||셀 수 있는 양
단위|UNIT|Unit|||양을 재는 기준
자재|MTRL|Material|||생산&정비에 쓰는 물품
창고|WHS|Warehouse|||자재를 보관하는 곳
재고|INVT|Inventory|||보관 중인 물품
입고|RCPT|Receipt|||창고에 물품이 들어오는 것
출고|ISSU|Issue|||창고에서 물품이 나가는 것
점검|INSP|Inspection|||이상이 있는지 살피는 것
주기|CYCL|Cycle|||되풀이되는 간격
보증|WRNT|Warranty|||제조업체가 품질을 책임지는 것
만료|EXPR|Expiration|||정해진 기간이 끝나는 것
교정|CALB|Calibration|||계측 값을 표준에 맞추는 것
검증|VALD|Validation|||요구한 대로 동작하는지 확인하는 것
배치|BTCH|Batch|||한 번에 함께 생산하는 묶음
제품|PROD|Product|||생산하여 내보내는 물품
공정|PRCS|Process|||제품을 만드는 단계
품질|QLTY|Quality|||요구 사항을 만족하는 정도
시험|TEST|Test|||성질을 확인하려고 해 보는 것
결과|RSLT|Result|||어떤 일로 생긴 값
승인|APRV|Approval|||권한자가 허락하는 것
등록|REG|Registration|||시스템에 올리는 것
변경|CHG|Change|||바꾸는 것
이력|HIST|History|||지나온 기록
설명|DESC|Description|||내용을 풀어 적은 글
여부|YN|Yes No|||그러한지 아닌지를 Y/N으로 적는 값
순번|SEQ|Sequence|||차례대로 매긴 번호
우선|PRIR|Priority|||다른 것보다 먼저 하는 것
순위|RNK|Rank|||차례를 매긴 자리
모델|MDL|Model|||제조업체가 붙인 기종
가동|OPER|Operation|||설비가 움직여 일하는 것
중요도|CRTC|Criticality|||업무에 미치는 영향의 크기
"""

WORDS = {}
for number, line in enumerate(WORD_TABLE.strip().splitlines(), 1):
    name, abbr, english, synonyms, forbidden, definition = line.split("|")
    WORDS[name] = dict(id=f"W{number:04d}", name=name, abbr=abbr, english=english,
                       synonyms=synonyms, forbidden=forbidden, definition=definition)

EAM_ASSET = "설비 자산은 설비관리 시스템에서 정비 대상으로 관리하는 기계&장치&시설이다. 주로 설비관리 시스템의 설비 자산 마스터(EQUIPMENT) 테이블에서 사용된다."
EAM_WO = "작업지시는 설비관리 시스템에서 정비 작업을 요청하고 실행하는 단위이다. 주로 설비관리 시스템의 작업지시(WORK_REQUEST) 테이블에서 사용된다."

# 단어 조합 | 설명 | 원천 근거가 붙는 테이블(A=자산, W=작업지시, 빈칸)
TERM_TABLE = """
설비+자산+번호|설비 자산을 식별하기 위해 순차 부여하는 식별 번호이다.|A
상위+설비+자산+참조+번호|상위 설비 자산을 가리키는 참조 번호이다.|A
설비+제조업체+일련+번호|설비 자산 제조업체의 일련 번호이다(원천 : 제조사 시리얼 번호).|A
설비+자산+명|설비 자산을 부르는 이름이다.|A
설비+자산+설명|설비 자산의 용도와 특징을 적은 글이다.|A
설비+자산+유형+코드|설비 자산을 성질에 따라 나눈 갈래의 코드이다.|A
설비+자산+상태+코드|설비 자산의 현재 상태를 나타내는 코드이다.|A
설비+위치+코드|설비가 놓인 곳을 나타내는 코드이다.|A
설비+위치+명|설비가 놓인 곳의 이름이다.|A
설비+모델+번호|제조업체가 붙인 설비 기종의 번호이다.|A
설비+제조업체+명|설비를 만든 회사의 이름이다.|A
설비+설치+일자|설비를 설치한 날짜이다.|A
설비+폐기+일자|설비를 폐기한 날짜이다.|A
설비+취득+일자|설비를 취득한 날짜이다.|A
설비+취득+금액|설비를 취득할 때 든 금액이다.|A
설비+보증+시작+일자|제조업체 보증이 시작되는 날짜이다.|A
설비+보증+종료+일자|제조업체 보증이 끝나는 날짜이다.|A
설비+중요도+코드|설비가 생산에 미치는 영향의 크기를 나타내는 코드이다.|A
설비+담당자+식별자|설비를 맡은 사람을 특정하는 값이다.|A
설비+담당자+명|설비를 맡은 사람의 이름이다.|
설비+부서+코드|설비를 관리하는 부서의 코드이다.|A
작업지시+번호|작업지시를 구분하는 번호이다.|W
작업지시+유형+코드|작업지시를 예방&고장 등으로 나눈 코드이다.|W
작업지시+상태+코드|작업지시의 진행 상태를 나타내는 코드이다.|W
작업지시+설명|작업지시의 내용을 적은 글이다.|W
작업지시+등록+일시|작업지시를 등록한 일시이다.|W
작업지시+승인+일시|작업지시를 승인한 일시이다.|W
작업지시+우선+순위|작업지시를 처리하는 차례이다.|W
작업+계획+시작+일시|작업을 시작하기로 정한 일시이다.|W
작업+계획+종료+일시|작업을 끝내기로 정한 일시이다.|W
작업+실적+시작+일시|작업을 실제로 시작한 일시이다.|W
작업+실적+종료+일시|작업을 실제로 끝낸 일시이다.|W
작업자+식별자|작업을 수행하는 사람을 특정하는 값이다.|W
작업자+명|작업을 수행하는 사람의 이름이다.|W
고장+일시|설비 고장이 발생한 일시이다.|W
고장+원인+코드|고장이 일어난 까닭을 분류한 코드이다.|W
고장+조치+설명|고장에 대해 한 일을 적은 글이다.|W
예방+정비+주기|예방 정비를 되풀이하는 간격이다.|
정비+부서+코드|정비를 수행하는 부서의 코드이다.|
정비+이력+순번|정비 기록에 차례대로 매긴 번호이다.|
설비+점검+일자|설비를 점검한 날짜이다.|
설비+점검+결과+코드|설비 점검의 판정을 나타내는 코드이다.|
설비+교정+일자|설비를 교정한 날짜이다.|
설비+교정+만료+일자|교정의 유효 기간이 끝나는 날짜이다.|
설비+검증+상태+코드|설비 검증의 진행 상태를 나타내는 코드이다.|
설비+가동+시작+일시|설비가 가동을 시작한 일시이다.|
자재+번호|자재를 구분하는 번호이다.|
자재+명|자재를 부르는 이름이다.|
자재+단위+코드|자재 수량을 재는 단위의 코드이다.|
자재+재고+수량|창고에 보관 중인 자재의 수량이다.|
자재+입고+일자|자재가 창고에 들어온 날짜이다.|
자재+출고+일자|자재가 창고에서 나간 날짜이다.|
창고+코드|창고를 구분하는 코드이다.|
창고+명|창고를 부르는 이름이다.|
제품+코드|제품을 구분하는 코드이다.|
배치+번호|생산 배치를 구분하는 번호이다.|
공정+코드|생산 공정을 구분하는 코드이다.|
품질+시험+결과+코드|품질 시험의 판정을 나타내는 코드이다.|
변경+이력+순번|변경 기록에 차례대로 매긴 번호이다.|
설비+가동+여부|설비가 가동 중인지를 나타내는 값이다.|
"""


def compose(combo):
    parts = [WORDS[name] for name in combo.split("+")]
    return ("_".join(word["abbr"] for word in parts), " ".join(word["english"] for word in parts), len(parts))


TERM_HEADER = ["ID", "용어", "단어 조합", "LEN", "유형", "영문명", "약어", "용어 설명",
               "발생_빈도", "용례_예시", "구성_단어_ID", "구성_단어_정의(단어사전)"]

terms = []
for number, line in enumerate(TERM_TABLE.strip().splitlines(), 1):
    combo, description, source = line.split("|")
    abbr, english, length = compose(combo)
    if source == "A":
        description += " " + EAM_ASSET
    elif source == "W":
        description += " " + EAM_WO
    terms.append([f"T{number:04d}", combo.replace("+", " "), combo, length, "단순" if length <= 2 else "",
                  english, abbr, description, "", "", "", ""])


def request(name, combo="", length="", kind="", english="", abbr="", description=""):
    return [name, combo, length, kind, english, abbr, description]


def clean(combo, description, blank=False, **override):
    abbr, english, length = compose(combo)
    row = request(combo.replace("+", " "), "" if blank else combo, "" if blank else length,
                  "단순" if length <= 2 else "", english, abbr, description)
    for key, value in override.items():
        row[{"name": 0, "combo": 1, "length": 2, "english": 4, "abbr": 5}[key]] = value
    return row


# (행, 기대 결과)
REQUESTS = [
    (clean("설비+자산+상태+변경+일자", "설비 자산의 상태가 바뀐 날짜이다.", blank=True), "확정 · 빈 칸 채움"),
    (clean("설비+설치+위치+코드", "설비를 설치한 곳의 코드이다."), "확정"),
    (clean("예방+정비+계획+일자", "예방 정비를 하기로 정한 날짜이다.", blank=True), "확정 · 빈 칸 채움"),
    (clean("설비+자산+폐기+일자", "설비 자산을 폐기한 날짜이다.", length=3), "주의 · LEN이 단어 수와 다름(3 ≠ 4)"),
    (clean("설비+자산+취득+금액", "설비 자산의 취득 금액이다.", abbr="EQUIP_ASSET_ACQ_AMT"), "주의 · 약어 다름(ASSET → AST)"),
    (clean("작업지시+종료+일시", "작업지시를 마감한 일시이다.", blank=True), "확정 · 빈 칸 채움"),
    (clean("고장+원인+설명", "고장이 일어난 까닭을 적은 글이다.", english="Failure Reason Description"), "주의 · 영문명 다름"),
    (request("컨베이어 설비 번호", english="Conveyor Equipment Number", abbr="CNVY_EQUIP_NO",
             description="컨베이어 설비를 구분하는 번호이다."), "확인 필요 · 사전에 없는 단어 '컨베이어'(신규 단어 후보)"),
    (request("기기 위치 코드", abbr="EQUIP_LOC_CD", description="기기가 놓인 곳의 코드이다."), "주의 · 금칙어 '기기' → '설비', 이미 등록된 용어(설비 위치 코드)"),
    (request("장비 담당자 식별자", abbr="EQUIP_PIC_ID", description="장비를 맡은 사람을 특정하는 값이다."), "주의 · 이음동의어 '장비' → '설비', 이미 등록된 용어(설비 담당자 식별자)"),
    (request("정비 담당 부서 코드", abbr="MNT_PIC_DEPT_CD", description="정비를 맡은 부서의 코드이다."), "확인 필요 · 사전에 없는 단어 '담당'"),
    (request("작업자원 코드", abbr="WRK_RSRC_CD", description="작업에 투입하는 자원의 코드이다."), "확인 필요 · 나누는 방법이 여럿(작업+자원 / 작업자+원)"),
    (clean("설비+점검+주기", "설비 점검을 되풀이하는 간격이다.", abbr=""), "주의 · 약어가 빈 용어"),
    (clean("설비+교정+일자", "설비를 교정한 날짜이다."), "주의 · 이미 등록된 용어, 아래 '설비 교정 일시' 줄과 약어가 같음"),
    (clean("설비+교정+일시", "설비를 교정한 일시이다.", abbr="EQUIP_CALB_DT"), "주의 · 약어 다름, 위 줄과 약어 중복, 약어가 기존 용어(설비 교정 일자)와 겹침"),
    (clean("상위+설비+자산+예방+정비+계획+시작+일자", "상위 설비 자산의 예방 정비 계획이 시작되는 날짜이다."), "주의 · 약어 30자 넘음"),
    (clean("자재+수량", "보관 중인 자재의 수량이다.", name="자재 재고 수량"), "확인 필요 · 단어 조합이 용어와 다름"),
    (clean("설비+보증+만료+일자", "설비 보증이 끝나는 날짜이다.", blank=True), "확정 · 빈 칸 채움"),
    (clean("품질+시험+결과+설명", "품질 시험 결과를 적은 글이다."), "확정"),
    (clean("배치+공정+시작+일시", "배치의 공정이 시작된 일시이다.", blank=True), "확정 · 빈 칸 채움"),
    (clean("자재+출고+수량", "창고에서 나간 자재의 수량이다."), "확정"),
    (clean("설비+중요도+순위", "중요도에 따라 매긴 설비의 차례이다."), "확정"),
    (clean("자재+입고+일자", "자재가 들어온 날짜이다."), "주의 · 이미 등록된 용어"),
    (clean("자재+입고+일자", "자재를 받은 날짜이다."), "주의 · 이미 등록된 용어, 같은 용어가 다시 나옴"),
    (request("설비 자산 참조 넘버", abbr="EQUIP_AST_FT_NO", description="설비 자산을 가리키는 번호이다."), "주의 · 금칙어 '넘버' → '번호'"),
    (request("", abbr="EQUIP_REG_DT", description="용어 칸을 비운 줄이다."), "확인 필요 · 용어가 빈 줄"),
]

requests = [[f"R{number:05d}", *row, "", "", "", ""] for number, (row, _) in enumerate(REQUESTS, 1)]


def save(filename, sheet, header, rows, widths):
    book = Workbook()
    page = book.active
    page.title = sheet
    page.append(header)
    for row in rows:
        page.append([None if value == "" else value for value in row])
    for cell in page[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDEBF7")
        cell.alignment = Alignment(vertical="center")
    for index, width in enumerate(widths):
        page.column_dimensions[chr(ord("A") + index)].width = width
    page.freeze_panes = "A2"
    page.auto_filter.ref = page.dimensions
    (OUT / filename).parent.mkdir(parents=True, exist_ok=True)
    book.save(OUT / filename)


TERM_WIDTHS = [10, 30, 34, 6, 8, 44, 34, 80, 10, 10, 14, 26]
save("사전/1_단어사전.xlsx", "단어사전", ["단어 ID", "단어명", "영문약어명", "영문명", "이음동의어", "금칙어", "단어 정의"],
     [[w["id"], w["name"], w["abbr"], w["english"], w["synonyms"], w["forbidden"], w["definition"]] for w in WORDS.values()],
     [10, 14, 12, 20, 14, 10, 52])
save("사전/2_용어사전.xlsx", "용어사전", TERM_HEADER, terms, TERM_WIDTHS)
save("신청/3_컬럼용어_신청분.xlsx", "컬럼용어", TERM_HEADER, requests, TERM_WIDTHS)

# 테이블 | 컬럼 | 자료형 | 표본
SOURCE = [line.split("|") for line in """
EQUIPMENT|EQNO|VARCHAR(25)|EQ-10001 · EQ-10002
EQUIPMENT|UPPER_EQNO|VARCHAR(25)|EQ-10000
EQUIPMENT|MFR_SERNO|VARCHAR(64)|SN-A7731 · SN-B0042
EQUIPMENT|EQUIP_AST_NO|VARCHAR(25)|EQ-10001
EQUIPMENT|EQUIP_AST_STS_CD|VARCHAR(20)|OPERATING · DECOMMISSIONED
EQUIPMENT|EQUIP_INSTL_DT|DATE|2024-03-11 · 2025-07-02
EQUIPMENT|EQUIP_LOC_CD|VARCHAR(12)|PLT1-U201
EQUIPMENT|MFR_NM|VARCHAR(100)|가나정밀 · 다라기계
WORK_REQUEST|WO_NO|VARCHAR(10)|WO000123
WORK_REQUEST|WO_STS_CD|VARCHAR(16)|WAPPR · INPRG · COMP
WORK_REQUEST|FAIL_CAUS_CD|VARCHAR(8)|SEAL · SENSOR
WORK_REQUEST|WRK_PLAN_STRT_DTM|DATETIME|2026-10-01 09:00
WORK_REQUEST|WKPRIOR|NUMBER(2)|1 · 2 · 3
WORK_REQUEST|EQUIP_XYZ_FLG|CHAR(1)|Y · N
""".strip().splitlines()]
save("업무자료/설비관리/설계/원천/4_원천컬럼.xlsx", "원천컬럼", ["테이블명", "컬럼명", "자료형", "표본값"], SOURCE, [14, 24, 16, 34])

(AREA / "인터뷰" / "5_업무메모.txt").write_text("""설비관리 인터뷰 메모 (합성 자료)

EQUIPMENT 테이블의 EQNO는 설비 자산 번호이며 설비관리 시스템에서 설비 자산을 처음 등록할 때 순차 부여한다.
EQUIPMENT 테이블의 UPPER_EQNO는 상위 설비 자산 참조 번호이며 같은 테이블의 EQNO를 가리킨다.
EQUIPMENT 테이블의 MFR_SERNO는 설비 제조업체 일련 번호이며 제조사 명판의 시리얼 번호를 옮겨 적는다.
WORK_REQUEST 테이블의 WKPRIOR는 작업지시 우선 순위이며 숫자가 작을수록 먼저 처리한다.
""", encoding="utf-8")

(OUT / "신청" / "3_신청분_기대결과.tsv").write_text(
    "줄\t용어\t기대 결과\n" + "".join(f"{i}\t{row[0]}\t{expected}\n" for i, (row, expected) in enumerate(REQUESTS, 2)),
    encoding="utf-8-sig")

print(len(WORDS), "단어", len(terms), "용어", len(requests), "신청", len(SOURCE), "원천 컬럼")

specs = {
    "코드": ["V10", "V8", "V20"], "명": ["V50", "V10", "V100"], "번호": ["V25", "V64"],
    "일시": ["DTM23,3", "C14"], "여부": ["C1"], "일자": ["D8"], "설명": ["V500"], "식별자": ["V32"],
    "금액": ["N16,2"], "순위": ["N2"], "주기": ["N4"], "순번": ["N8"], "수량": ["N12,3"],
}
word_header = ["삭제여부", "단어 ID", "단어", "영문약어", "영문명", "분류어 여부", "이음동의어", "금칙어", "단어 정의"]
word_width = [12, 12, 16, 15, 24, 16, 18, 14, 60]
word_rows = [["N", w["id"], name, w["abbr"], w["english"], "Y" if name in specs else "N",
              w["synonyms"], w["forbidden"], w["definition"]] for name, w in WORDS.items()]
save("실습/01_단어.xlsx", "단어", word_header, word_rows, word_width)
save("실습/02_도메인.xlsx", "도메인", ["분류어", "표준도메인"],
     [[name, code] for name, codes in specs.items() for code in codes], [20, 25])

term_header = ["용어 ID", "용어", "도메인", "원천 매핑", "단어 조합", "영문약어", "영문명", "용어 설명"]
term_width = [12, 32, 18, 64, 32, 34, 44, 85]


def mapped(key, combo, domain, origins, definition):
    abbr, english, _ = compose(combo)
    return [key, combo.replace("+", " "), domain, origins, combo, abbr, english, definition]


catalog = [
    mapped("T0061", "고장+코드", "코드 V8", "MNT.REPAIR.FAULT_CD, MNT.INSPECTION.FAULT_CD",
           "설비 고장 유형을 구분한다. 정비 요청과 점검 결과가 같은 코드표를 사용한다."),
    mapped("T0062", "시험+고장+코드", "코드 V10", "LAB.TEST_RUN.ERR_CD",
           "시험 장비의 측정 실패 사유를 구분한다. 시험을 중단한 경우에만 기록한다."),
]
for i, (key, name, combo, _, _, english, abbr, description, *rest) in enumerate(terms, 1):
    table = ("MNT.EQUIPMENT" if i <= 21 or i == 60 else "MNT.WORK_REQUEST" if i <= 38
             else "LAB.INSPECTION" if i <= 46 else "INV.STOCK" if i <= 54 else "LAB.PRODUCTION")
    path = {1: "MNT.EQUIPMENT.EQNO, MNT.WORK_REQUEST.EQNO", 2: "MNT.EQUIPMENT.UPPER_EQNO",
            3: "MNT.EQUIPMENT.MFR_SERNO", 36: "MNT.WORK_REQUEST.FAIL_CAUS_CD"}.get(i, table + "." + abbr)
    last = combo.split("+")[-1]
    code = {3: "V64", 7: "V20", 8: "V8", 11: "V100", 36: "V8"}.get(i, specs[last][0])
    catalog.append(mapped(key, combo, last + " " + code, path, description))
save("실습/03_용어.xlsx", "용어", term_header, catalog, term_width)
pending = [
    mapped("T0063", "고장+등록+일시", "일시 DTM23,3", "MNT.REPAIR.REPORTED_AT", "정비 담당자가 고장을 접수한 시각이다."),
    mapped("T0064", "작업+승인+여부", "여부 C1", "WORK_REQUEST.APPROVED", "관리자가 작업 진행을 허가했는지 나타낸다."),
    mapped("T0065", "설비+점검+주기", "일자 D8", "MNT.INSPECTION.INTERVAL_DAYS", "정기 점검을 반복하는 간격을 일 단위로 기록한다."),
    mapped("T0004", "설비+자산+명", "명 V100", "MNT.EQUIPMENT.EQUIP_AST_NM", catalog[5][-1]),
]
save("실습/04_용어_신청.xlsx", "용어 신청", term_header, pending, term_width)
save("실습/05_단어_정제.xlsx", "단어", word_header, [
    ["Y", "W101", "옛번호", "OLDNO", "Old Number", "N", "", "", "폐기 대상"],
    ["N", "W102", "진동", "VIB", "Vibration", "N", "", "", "(12/11 검토 요청 - 정의 수정) 설비가 반복해서 흔들리는 현상"],
    ["N", "W103", "진폭", "AMP", "Amplitude", "Y", "", "", "진동의 중심에서 벗어난 최대 거리(mm)"],
], word_width)
save("실습/06_원천.xlsx", "원천", ["시스템", "테이블명", "컬럼명", "자료형", "한글명"],
     [[*path.split("."), row[2].split(" ")[1], row[1]] for row in catalog + pending[:1] for path in row[3].split(", ")],
     [14, 22, 40, 15, 32])
(OUT / "실습" / "07_고장분류.txt").write_text("""고장 분류 기준 (합성 자료)

MNT의 REPAIR.FAULT_CD와 INSPECTION.FAULT_CD는 같은 설비 고장 코드표를 사용한다.
SEAL은 밀봉 불량, SENSOR는 센서 고장을 뜻한다. 최대 8자리다.
LAB의 TEST_RUN.ERR_CD는 시험 중단 사유다. TIMEOUT은 장비 응답 시간 초과를 뜻한다.
REPAIR.REPORTED_AT은 고장을 접수한 시각이다. 실제 발생 시각과 구분한다.
INSPECTION.INTERVAL_DAYS는 점검 주기이며 단위는 일이다.
""", encoding="utf-8")
