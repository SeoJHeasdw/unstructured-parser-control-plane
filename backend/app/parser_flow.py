"""파서 플로우: 형식마다 원본이 결과가 되고 확인되기까지의 단계. 화면(문서 처리 › 파서 플로우)이 이 목록을 그대로 그린다.

단계의 차례는 실제 호출 순서이고, 장면의 결과 글은 합성 표본을 실제로 파싱한 글이다. 둘 다 시험이 코드와 대조한다.
레인: 규칙이 정하는 큰 길에서, 규칙으로 정할 수 없는 곳만 모델이나 사람에게 간다.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from app import edge_cases, parse_policy
from app.formats import IMAGE_FORMATS, MODERN


@dataclass(frozen=True)
class Branch:
    to: str                         # model · person
    title: str
    when: str                       # 언제 이리로 가나
    then: str                       # 가면 무엇을 하나


@dataclass(frozen=True)
class Scene:
    """합성 표본의 한 자리: 원본에 보이는 것, 그대로 읽으면 생기는 결과, 콘솔의 결과."""
    source: tuple[str, ...]         # 원본에 있는 것(표는 '|'로 나눈 행)
    result: tuple[str, ...]         # 콘솔 결과의 줄 그대로
    naive: tuple[str, ...] = ()     # 그대로 읽었을 때
    note: str = ""                  # 원본에서 눈여겨볼 곳
    sample: str | None = None       # 결과를 만든 표본
    test: str | None = None         # 표본 대신 이 장면을 고정한 시험
    box: tuple[float, float, float, float] | None = None    # 표본 쪽 그림에서 짚을 자리(왼쪽, 위, 오른쪽, 아래, 쪽 크기에 대한 비율)
    hidden: tuple[str, tuple[float, float, float, float]] | None = None     # 화면에는 안 보이지만 파일에 남은 글과 그것을 덮은 자리


@dataclass(frozen=True)
class Job:
    """모델이 맡는 일 하나. 모델 연결은 하나이고, document·general은 그 종류를 연결했을 때 이 일을 하는지다."""
    id: str
    title: str
    short: str                      # 흐름도의 이름
    when: str
    guard: str                      # 답을 쓰기 전에 확인하거나 제한하는 것
    code: str
    document: bool = True
    general: bool = True
    policy: str | None = None       # 이 파싱 설정이 value일 때만 한다
    value: str = ""


JOBS = (
    Job("read", "스캔과 그림 속 글자 옮겨 적기", "글자 읽기", "저장된 글자가 없거나 깨진 쪽과 그림",
        "되풀이하거나 끊긴 답은 경고로 남기고, 읽은 글은 늘 사람 확인 대상으로 둡니다.", "adapters/ocr.py::ModelOcr"),
    Job("links", "도식의 연결 읽기(A → B)", "도식의 연결", "그림의 글자를 읽는 같은 호출에서",
        "양 끝의 글이 모두 읽은 글자에 있는 연결만 ‘모델 생성’ 표시를 붙여 넣습니다.", "adapters/ocr.py::split_links", document=False, policy="image_description", value="diagram"),
    Job("grid", "PDF 표의 줄과 칸 나누기", "표의 줄과 칸", "글자의 자리만으로 칸을 정할 수 없는 표",
        "글자는 PDF에 저장된 것을 쓰고, 글자의 자리와 맞는 답만 따릅니다.", "pdf_model_grid.py::fit"),
    Job("again", "확인 못 한 PDF 표 다시 묻기", "표 다시 묻기", "독립 검증이 확인하지 못했거나 어긋난 표",
        "모델대로 나눈 표를 독립 검증이 더 잘 확인할 때만 바꿉니다.", "witness/pdf_tables.py::PageTables", policy="pdf_model_tables", value="ask"),
    Job("reread", "의심점 다시 읽기", "의심점 다시 읽기", "사람이 의심점에서 누를 때",
        "파서의 값을 알려 주지 않고 묻습니다. 답은 참고로만 보이고 결과는 고치지 않습니다.", "reread.py::compare"),
    Job("describe", "그림 설명 만들기", "그림 설명", "그림마다 한 번 더",
        "원본에 없는 글이라 ‘모델 생성’ 표시를 붙이고, 고르지 않으면 만들지 않습니다.", "adapters/ocr.py::description_block", policy="image_description", value="on"),
)
PICTURE_JOBS = ("read", "links", "describe")


@dataclass(frozen=True)
class WitnessExample:
    label: str
    checks: tuple[str, ...]
    question: str
    method: str
    original: tuple[str, ...]
    parsed: tuple[str, ...]
    finding: str
    review: str
    limit: str
    test: str


OUTCOMES = (
    ("일치", "이 항목에서 견준 부분만 맞습니다."),
    ("어긋남", "의심점을 남깁니다. 원문 대조에서 사람이 판단합니다."),
    ("확인 못 함", "근거가 부족합니다. 이것만으로 의심점이 생기지는 않습니다."),
    ("제외", "숨긴 칸처럼 이번에 읽을 범위에서 뺀 곳입니다."),
)


PDF_EXAMPLES = (
    WitnessExample("숫자", ("result_values", "digit_shape"), "화면에는 7인데 왜 9가 맞다고 나왔을까요?",
                   "PDF에 저장된 숫자가 9라서 파서도 9를 쓰고 원본 대조도 일치로 봅니다. 독립 검증은 같은 자리에 그려진 숫자의 모양을 확인합니다.",
                   ("화면에 그려진 모양", "7"), ("원본과 대조에서도 일치", "9"), "숫자 모양 다름",
                   "화면의 모양이 7에 가깝습니다. 원본에서 해당 숫자를 확인하세요.",
                   "숫자의 모양이 흐리거나 다른 글자와 겹치면 구별하기 어렵습니다.",
                   "test_witness.py::test_digits_whose_drawn_shape_differs_from_the_text_layer"),
    WitnessExample("표의 칸", ("table_grid", "table_place"), "13.5는 하한일까요, 상한일까요?",
                   "결과와 대조 기준에서 같은 칸이 밀릴 수 있습니다. 쪽 그림의 선으로 칸을 다시 나누고, 선이 없으면 위아래 행의 글자 위치를 견줍니다.",
                   ("Low | High", "| 13.5 |  |"), ("Low | High", "|  | 13.5 |"), "화면의 표와 다름",
                   "하한에 있는 13.5가 상한으로 옮겨졌습니다. 원본에서 열 제목과 값의 위치를 확인하세요.",
                   "글자 값과 좌표는 PDF 글자 층을 함께 씁니다. 열 위치를 정할 근거가 적으면 확인을 보류합니다.",
                   "test_witness_reach.py::test_a_value_moved_into_the_empty_cell_beside_it_is_reported"),
    WitnessExample("그려진 글자", ("drawn_text",), "파일에 남은 옛 값도 화면에 보일까요?",
                   "저장된 글자 자리에서 실제로 글자 자국이 보이는지 살핍니다. 화면에 보이는 글이 결과에서 빠진 경우도 찾습니다.",
                   ("Now 17", "End"), ("Now 17", "Draft 71", "End"), "화면에 없는 글",
                   "덮개 아래의 Draft 71까지 결과에 들어왔습니다. 화면에서 옛 값이 가려졌는지 확인하세요.",
                   "글자가 있어도 이 PC에 글꼴이 없으면 화면에 그려지지 않을 수 있습니다.",
                   "test_witness.py::test_text_the_page_does_not_show_is_reported_when_the_layer_check_misses_it"),
    WitnessExample("글자 모양", ("glyph_shape",), "글꼴 때문에 단어 전체가 다르게 읽혔을까요?",
                   "같은 글꼴로 그린 여러 글자의 모양과 저장된 글자를 견줍니다. 대응이 글꼴 전체에서 어긋나는지 살핍니다.",
                   ("Quality",), ("Rvbmjuz",), "글자 모양 다름",
                   "이 글꼴로 쓴 영문이 여러 곳에서 맞지 않습니다. 같은 글꼴을 쓴 본문도 확인하세요.",
                   "한두 글자만 틀리면 놓칠 수 있습니다. 견줄 한글 글꼴이 없는 PC에서는 한글 모양을 확인하지 못합니다.",
                   "test_witness_reach.py::test_a_font_whose_letters_say_something_else_is_reported_without_digits"),
    WitnessExample("읽는 순서", ("reading_order",), "두 단의 글이 한 줄씩 섞였을까요?",
                   "화면에서 같은 단의 바로 아랫줄을 찾습니다. 두 줄 사이에 다른 단의 글이 끼어드는지, 문단 순서가 바뀌는지 확인합니다.",
                   ("왼쪽 첫 줄", "왼쪽 둘째 줄"), ("왼쪽 첫 줄", "오른쪽 첫 줄", "왼쪽 둘째 줄"), "읽는 순서 다름",
                   "왼쪽 문장 중간에 오른쪽 첫 줄이 끼었습니다. 원본에서 문장이 어디로 이어지는지 확인하세요.",
                   "짧은 글이나 같은 문장이 반복되는 곳은 결과에서 자리를 정하기 어렵습니다.",
                   "test_witness_reach.py::test_lines_of_one_paragraph_stay_together_in_the_result"),
    WitnessExample("스캔 쪽", ("scan_volume", "scan_digits"), "스캔 뒷부분을 통째로 놓쳤을까요?",
                   "그림에서 글줄이 차지하는 넓이로 분량을 추정해 읽은 글과 견줍니다. 숫자는 같은 문서의 다른 숫자 모양과도 비교합니다.",
                   ("24줄이 보이는 쪽",), ("앞 6줄만 읽음",), "스캔에서 읽은 글이 적음",
                   "읽은 글이 추정 분량의 절반에 못 미칩니다. 쪽 아래나 옆 단이 빠졌는지 확인하세요.",
                   "글의 분량이 비슷해도 잘못 읽은 한글·영문이나 매번 똑같이 잘못 읽은 숫자는 놓칩니다.",
                   "test_witness_reach.py::test_a_scan_the_model_read_only_in_part_is_reported"),
    WitnessExample("스캔 표", ("scan_cells",), "검사 전 값이 검사 후 칸으로 밀렸을까요?",
                   "스캔에는 견줄 글자가 없습니다. 그림의 선으로 칸을 나누고 글자 자국이 있는 칸과 결과에서 값이 든 칸을 맞춥니다.",
                   ("Before | After", "| 12.5 |  |"), ("Before | After", "|  | 12.5 |"), "스캔 표 빈칸 차이",
                   "그림은 왼쪽, 결과는 오른쪽에 값이 있습니다. 두 칸을 원본에서 함께 확인하세요.",
                   "빈칸 위치만 봅니다. 표가 여럿이거나 병합이 있거나 행·열 수가 다르면 확인하지 못합니다.",
                   "test_witness_reach.py::test_a_scanned_grid_checks_which_cells_are_filled"),
)

EXCEL_EXAMPLES = (
    WitnessExample("보이는 숫자", ("shown_numbers",), "성적서 번호 00047이 47로 줄었다면?",
                   "저장값만 비교하면 양쪽 모두 47입니다. 독립 검증은 원본의 다섯 자리 표시 형식까지 적용해 00047이 남았는지 확인합니다.",
                   ("00047",), ("47",), "셀 표시값 차이",
                   "앞의 0 세 개가 빠졌습니다. 원본에서 번호의 자릿수를 확인하세요.",
                   "필수 자릿수·백분율·단위는 단순한 서식에서 확인합니다. 날짜나 복잡한 조건부 표시는 직접 확인하세요.",
                   "test_witness_reach.py::test_a_number_can_be_right_but_its_display_wrong"),
    WitnessExample("저장된 칸", ("raw_cells",), "대조 기준에서도 B2가 빠졌다면?",
                   "보정 전 파일에서 칸 주소와 저장값, 글자색과 배경색을 읽습니다. 화면에 보이는 칸이 대조 기준에서 함께 사라졌는지 봅니다.",
                   ("B2", "120"), ("B2", "빈칸"), "셀 누락",
                   "표시 형식이 글자를 빨갛게 바꿔 120이 보입니다. 원본 B2를 확인하세요.",
                   "조건부 서식이나 그림이 덮은 자리에서는 실제로 어떤 색이 보이는지 확정하기 어렵습니다.",
                   "test_witness.py::test_a_value_dropped_before_the_comparison_is_reported"),
    WitnessExample("글자 칸", ("cell_texts",), "같은 칸의 식별자가 달라졌을까요?",
                   "파일에 저장된 문자열을 칸 주소로 찾아 대조 기준의 글과 견줍니다. 결과와 대조 기준이 같은 오자를 낸 경우도 찾습니다.",
                   ("A3", "LOT-102"), ("A3", "LOT-201"), "셀 표시값 차이",
                   "A3에 저장된 글은 LOT-102입니다. 원본에서 끝 세 자리의 순서를 확인하세요.",
                   "첨자나 기호 글꼴, 체크 표시가 함께 있는 칸은 다른 글자로 보일 수 있습니다.",
                   "test_witness_reach.py::test_a_text_cell_that_differs_from_the_stored_text_is_reported"),
)

OFFICE_EXAMPLES = (
    WitnessExample("항목별 수", ("paragraph_values",), "두 시간 값이 서로 바뀌었을까요?",
                   "15와 30이 모두 있어도 어느 항목에 붙었는지에 따라 뜻이 달라집니다. 독립 검증은 원본 파일에서 각 문단을 직접 열어 항목명과 수를 함께 확인합니다.",
                   ("Mixing time 15 min", "Holding time 30 min"), ("Mixing time 30 min", "Holding time 15 min"), "문단 간 수치 뒤바뀜",
                   "혼합 시간과 유지 시간이 바뀌었습니다. 원본에서 두 항목을 함께 확인하세요.",
                   "수가 하나인 문단을 봅니다. 같은 항목이 반복되면 어느 줄과 짝지을지 정하지 않습니다.",
                   "test_witness_reach.py::test_values_swapped_between_named_paragraphs"),
    WitnessExample("저장된 글", ("raw_words",), "온도 앞의 빼기 기호가 빠졌을까요?",
                   "파일의 문단과 표에서 낱말과 그 횟수를 직접 셉니다. 부호가 붙은 값이 결과에도 같은 형태로 있는지 봅니다.",
                   ("held at -70 C",), ("held at 70 C",), "저장된 글을 뺌",
                   "저장된 −70이 결과에서 보이지 않습니다. 원본에서 온도의 부호를 확인하세요.",
                   "숨김 서식이나 변경 추적이 있는 글은 보일지 확실하지 않으면 누락으로 단정하지 않습니다.",
                   "test_witness_reach.py::test_an_office_mistake_the_source_text_shares_is_reported"),
    WitnessExample("표의 행·열", ("raw_tables",), "두 측정값의 열이 뒤바뀌었을까요?",
                   "파일에 저장된 행과 열, 병합 범위로 표를 다시 구성합니다. 값이 원래 행과 열에 남아 있는지 결과 표와 비교합니다.",
                   ("Assay | Water", "98.70 | 0.31"), ("Assay | Water", "0.31 | 98.70"), "화면의 표와 다름",
                   "같은 행의 두 값이 서로 다른 열에 놓였습니다. 열 제목과 값을 원본에서 확인하세요.",
                   "칸 안에 표나 자동 번호가 있으면 결과와 같은 행을 찾기 어렵습니다.",
                   "test_witness_reach.py::test_an_office_mistake_the_source_text_shares_is_reported"),
    WitnessExample("결과의 숫자", ("result_values",), "결과의 84가 파일에 있는 수일까요?",
                   "결과에 적힌 두 자리 이상의 수가 원본 파일 안에 저장돼 있는지 거꾸로 찾습니다.",
                   ("48 hours",), ("84 hours",), "화면에 없는 글",
                   "파일 어디에도 84가 없습니다. 원본에서 시간 값을 확인하세요.",
                   "다른 곳에도 같은 수가 있으면 이 검사만으로는 잘못 적힌 자리를 구별하지 못합니다.",
                   "test_witness_reach.py::test_an_office_mistake_the_source_text_shares_is_reported"),
)


@dataclass(frozen=True)
class Stage:
    id: str
    title: str
    headline: str                   # 이 단계의 결론 한 문장
    does: str
    cases: tuple[str, ...]          # 이 단계가 맡는 엣지 케이스
    code: tuple[str, ...]           # 모듈::함수. 첫 번째가 이 단계를 시작하는 함수다
    limit: str = ""                 # 이 단계가 못 하는 것
    branch: Branch | None = None
    scene: Scene | None = None
    formats: frozenset[str] | None = None       # 이 형식만 거친다(None이면 모두)
    absent: str = ""                # 거치지 않는 형식에 보일 이유
    phase: str = "read"             # read 읽기 · check 확인
    basis: str = ""                 # 확인 단계가 무엇을 근거로 보는지 한 줄
    looks: tuple[tuple[str, tuple[str, ...]], ...] = ()     # 확인 단계가 찾는 것: (화면 이름, 의심점 종류나 검증 항목의 id)
    jobs: tuple[str, ...] = ()      # 이 단계에서 모델이 맡는 일(JOBS)
    examples: tuple[WitnessExample, ...] = ()


@dataclass(frozen=True)
class Flow:
    id: str
    label: str
    formats: tuple[str, ...]
    summary: str
    stages: tuple[Stage, ...]
    checks: tuple[tuple[str, str], ...]         # QUESTIONS 차례대로 (수준, 덧붙이는 말)


QUESTIONS = ("글이 빠지거나 바뀌지 않았나", "표의 값이 제 칸에 있나", "숫자가 화면에 보이는 그대로인가", "읽는 순서가 맞나", "그림·스캔 속 글자가 맞나")
LEVELS = {"twice": "두 번 확인", "once": "한 번 확인", "person": "사람이 확인", "unread": "읽지 않음", "none": "해당 없음"}

FLOW_PDF = "samples/parser-flow/교정성적서_한쪽.pdf"
EDGE = edge_cases.EDGE
B1 = edge_cases.B1

GATE_CASES = ("file-drm", "file-mismatch", "file-old-extension", "file-main-part", "file-names")
TEXT_CASES = ("text-same-forms",)
COMPARE_CASES = ("qc-verdict-prefix", "qc-table-boundary", "qc-number-appended", "qc-swapped-cells", "qc-values-swapped", "qc-shifted-table", "qc-joined-numbers",
                 "qc-page-edge-lookalike", "qc-repeated-text", "qc-short-label", "qc-same-meaning")
VERDICT_CASES = ("qc-unread-files", "qc-nested-unread")
TEXT_LOOKS = (("빠진 글", ("missing",)), ("덧붙은 글", ("added", "extra_number")), ("달라진 값", ("changed",)), ("뒤바뀐 칸", ("cell_moved", "cell_swapped")), ("바뀐 순서", ("moved", "row_moved")))


def _gate(extra: tuple[str, ...] = ()) -> Stage:
    return Stage(
        "gate", "파일 확인", "열 수 없는 파일은 빈 결과로 넘기지 않고 이유를 알립니다",
        "확장자가 아니라 파일 내용을 보고 형식을 정합니다. 암호나 문서 보안이 걸린 파일, 이름과 내용이 다른 파일은 여기서 멈춥니다.",
        GATE_CASES + extra, ("format_gate.py::check",),
        branch=Branch("person", "이유를 알림", "열 수 없는 파일", "문서함에 실패로 남기고 까닭을 적습니다. 보안을 푼 사본을 넣으면 처리합니다."),
        scene=Scene(("교정기록.xlsx", "내용: 문서 보안으로 잠긴 데이터"), ("처리 실패 · 문서 보안", "DRM을 해제한 사본이 필요합니다."), ("(빈 결과가 ‘완료’로 저장됨)",),
                    "이름은 Excel이지만 내용은 읽을 수 없습니다.", test="test_edge_cases.py::test_drm_files_fail_with_stable_codes_without_reaching_the_parser"))


def _save(cases: tuple[str, ...] = (), scene: Scene | None = None) -> Stage:
    return Stage(
        "save", "결과 저장", "글과 함께 어디서 왔는지, 무엇을 뺐는지도 남깁니다",
        "모양만 다르고 뜻이 같은 기호를 하나로 맞추고 Markdown으로 저장합니다. 줄마다 원본의 쪽·시트·칸 위치를, 문서마다 뺀 글과 읽지 못한 곳을 함께 적습니다.",
        TEXT_CASES + cases, ("parsing.py::unify_result", "parsing.py::ParseEngine"),
        scene=scene or Scene(("압력 ➔ 상승", "용량 12 ㎖"), ("압력 → 상승", "용량 12 mL"), ("압력 ➔ 상승", "용량 12 ㎖"), "눈에는 같아도 검색에서는 서로 다른 글자입니다.",
                             test="test_symbol_forms.py::test_same_forms_are_unified_but_symbols_with_different_meanings_stay_apart"))


def _compare(does: str, formats: frozenset[str] | None = None, absent: str = "", cases: tuple[str, ...] = (), limit: str = "", code: tuple[str, ...] = (),
             basis: str = "", looks: tuple = TEXT_LOOKS) -> Stage:
    return Stage(
        "compare", "원본과 대조", "원본의 글을 결과에서, 결과의 글을 원본에서 찾아봅니다",
        does, COMPARE_CASES + cases, ("verify.py::verify", "source_text.py::read_source", *code), limit=limit, formats=formats, absent=absent, phase="check", basis=basis, looks=looks,
        scene=Scene(("판정: 적합",), ("의심점 · 높음", "‘부적합’의 ‘부’는 원본에 없습니다."), ("원본의 ‘적합’이 결과 ‘부적합’ 안에 있으니 통과",),
                    "결과가 ‘부적합’으로 잘못 나왔을 때입니다. 한쪽 방향으로만 찾으면 놓칩니다.",
                    test="test_verify_two_way.py::test_a_verdict_prefixed_in_the_result_is_caught_although_the_source_line_is_inside_it"))


def _attached(formats: frozenset[str] | None, does: str, cases: tuple[str, ...], absent: str = "") -> Stage:
    return Stage(
        "attached", "안에 든 파일 꺼내기", "첨부와 압축 속 파일은 각각 따로 문서가 됩니다", does,
        cases, ("contained.py::unpack", "service.py::DocumentService"), formats=formats, absent=absent,
        limit="ZIP은 한 겹만 풉니다. ZIP 안의 ZIP, 암호가 걸린 압축, 한글(HWP)처럼 처리 경로가 없는 형식은 이름과 이유만 남깁니다.",
        branch=Branch("person", "읽지 않은 파일", "열지 않았거나 읽지 못한 파일이 있으면", "메일이나 ZIP을 ‘판정 불가’로 두고 어떤 파일을 왜 읽지 않았는지 적습니다."),
        scene=Scene(("첨부: 성적서.txt, 보고서.hwp",), ("성적서.txt → 별도 문서로 파싱", "보고서.hwp(처리 경로가 없는 형식)", "메일 판정: 판정 불가"), ("메일 판정: 의심점 없음",),
                    "본문만 보고 넘기면 읽지 않은 첨부가 있다는 것을 아무도 모릅니다.", test="test_contained.py::test_a_mail_with_an_unread_attachment_is_not_reported_as_clean"))


def _verdict(cases: tuple[str, ...] = (), jobs: tuple[str, ...] = ()) -> Stage:
    return Stage(
        "verdict", "판정", "확인하지 못한 것은 ‘통과’가 아니라 ‘확인 못 함’으로 남깁니다",
        "의심점을 중요한 순서로 세우고 문서를 검수 필요, 판정 불가, 의심점 없음, 통과 후보로 나눕니다. 점수 하나로 합치지 않습니다. 점수에 묻히면 확인하지 못한 곳이 보이지 않기 때문입니다.",
        cases, ("qc.py::finalize", "qc.py::gate"), phase="check", jobs=jobs,
        limit="‘의심점 없음’은 맞다는 증명이 아닙니다. 그래서 의심점이 없던 문서도 일부를 뽑아 사람이 봅니다.",
        branch=Branch("person", "원문 대조", "의심점·확인 못 한 곳", "원본과 결과를 나란히 놓고 짚은 자리를 봅니다. 맞음·틀림 판정은 사람만 남깁니다."),
        scene=Scene(("의심점 0곳", "스캔 1쪽은 견줄 원본 글자가 없음"), ("판정 불가", "스캔 쪽은 원본 그림과 사람이 대조해야 합니다."), ("의심점 0곳 → 통과",),
                    "의심점이 없어도 확인하지 못한 쪽이 있으면 통과가 아닙니다.", test="test_verify.py::test_image_results_always_need_human_eyes"))


NO_WITNESS = "이 형식에는 없습니다. 원본과 한 번 대조한 것이 전부입니다."


def _witness(headline: str, does: str, code: str | None = None, cases: tuple[str, ...] = (), limit: str = "", formats: frozenset[str] | None = None, absent: str = NO_WITNESS,
             basis: str = "", examples: tuple[WitnessExample, ...] = ()) -> Stage:
    looks = tuple((item.label, item.checks) for item in examples)
    first = examples[0] if examples else None
    scene = Scene(first.original, (first.finding, first.review), first.parsed, first.method, test=first.test) if first else None
    if examples:
        does = "파서와 다른 방법으로 원본을 확인해 ‘원본과 대조’에서 놓칠 수 있는 오류를 찾습니다. " + does
    return Stage("witness", "독립 검증", headline, does, ("qc-shared-mistake",) + cases, (*((code,) if code else ()), "witness/__init__.py::look"), limit=limit,
                 formats=formats, absent=absent, phase="check", scene=scene, basis=basis, looks=looks, examples=examples)


NONE = frozenset()
LEGACY = frozenset(MODERN)


def _modern(formats: frozenset[str], cases: tuple[str, ...] = ()) -> Stage:
    return Stage(
        "modern", "새 형식 사본", "옛 형식은 원본을 두고 새 형식 사본을 만들어 읽습니다",
        "Office 프로그램 없이 파일 구조를 직접 풀어 같은 뜻의 새 형식으로 옮깁니다. 원본은 바꾸지 않습니다.",
        ("file-old-office",) + cases, ("legacy_office.py::modern_copy",), formats=formats, absent="처음부터 새 형식이라 거치지 않습니다.",
        limit="사본으로 옮긴 것이 맞는지는 기계가 확인하지 못합니다. 옮기지 못한 그림·개체는 경고로 남기고 사람이 원본을 봅니다.")


PDF = Flow("pdf", "PDF", ("PDF",), "PDF에는 표도 문단도 저장되어 있지 않습니다. 글자의 자리만 보고 다시 만듭니다.", (
    _gate(),
    Stage("letters", "글자 읽기", "쪽마다 저장된 글자를 자리와 함께 읽습니다",
          "글자 하나하나의 위치·크기·그려진 차례를 읽습니다. 스캔 위에 얹은 보이지 않는 글자 층, 글자가 그림으로 그려진 쪽도 여기서 알아봅니다.",
          ("pdf-hidden-layer", "pdf-no-model-fallback", "pdf-form-fields", "pdf-symbol-font", "pdf-unnamed-glyph", "pdf-lost-marks", "pdf-drawn-twice", "pdf-text-shadow", "pdf-scripts-and-hyphens"),
          ("pdf_layers.py::observe", "pdf_glyphs.py::Chars", "pdf_forms.py::form_lines"),
          limit="글자 층이 화면과 다른 값을 담고 있으면 이 단계는 알 수 없습니다. ‘독립 검증’이 봅니다.",
          scene=Scene(("성적서 번호 CAL-2026-0417",), ("성적서 번호 CAL-2026-0417",), note="글자마다 자리가 있어 뒤 단계가 줄과 표를 만들 수 있습니다.",
                      sample=FLOW_PDF, box=(.09, .13, .36, .17))),
    Stage("visible", "보이는 글만", "덮개 아래 남은 옛 값을 결과에 넣지 않습니다",
          "흰 상자로 덮은 글, 잘라 낸 영역 밖의 글, 바탕과 같은 색의 글은 파일에 그대로 남아 있습니다. 화면에 보이는 글만 남기고, 뺀 글은 경고에 적습니다.",
          ("pdf-covered", "pdf-redrawn-over-cover", "pdf-written-over-cover", "pdf-figure-coordinates", "pdf-unseen-text", "pdf-one-shape-borders", "pdf-see-through-watermark", "pdf-clipped-shape", "pdf-cropped"),
          ("pdf_layers.py::hidden_chars",),
          scene=Scene(("기준값 10.5 bar",), ("기준값 10.5 bar",), ("기준값 10.5 bar 15.0 bar (개정 13)",), "빈자리로 보이는 곳에 옛 값 ‘15.0 bar (개정 13)’이 흰 상자로 덮여 있습니다.",
                      sample=FLOW_PDF, box=(.085, .305, .635, .375),
                      hidden=("15.0 bar (개정 13)", (.336, .312, .621, .368)))),
    Stage("tables", "표 나누기", "선이 없어도 글자가 놓인 자리로 행과 열을 나눕니다",
          "선이 있으면 선으로, 없으면 글자의 세로줄과 줄 간격으로 칸을 정합니다. 칸 안에서 접힌 글과 병합한 칸도 자리로 가립니다.",
          ("pdf-ruled-table", "pdf-aligned-table", "pdf-spread-label", "pdf-sheet-alignment", "pdf-unconfirmed-table", "pdf-underlined-subheading", "pdf-lone-line", "pdf-faint-rules", "pdf-model-grid", "pdf-inner-table",
           "pdf-open-corner-cell", "pdf-group-ruled", "pdf-shaded-paragraphs", "pdf-listing", "pdf-level-rows", "pdf-folded-cells", "pdf-items-in-step", "pdf-tall-cells",
           "pdf-head-ruled-columns", "pdf-head-ruled-table", "pdf-tinted-schedule", "pdf-note-over-table", "pdf-cut-words", "pdf-values-in-one-cell"),
          ("pdf_page.py::_tables", "pdf_rulings.py::collect", "pdf_aligned.py", "pdf_model_grid.py", "adapters/pdf_tables.py::ask"),
          limit="색으로만 표시한 일정표처럼 글이 없는 칸은 읽지 못합니다. 사람에게 알립니다.",
          jobs=("grid", "again"), branch=Branch("model", "줄과 칸만 묻기", "칸을 정할 수 없으면", "모델은 줄과 칸의 경계만 정하고, 글자는 PDF에 저장된 것을 씁니다. 모델의 답이 글자의 자리와 맞는 표만 따릅니다."),
          scene=Scene(("점검 지점 | 기준 | 실측 | 판정", "3 | 15.0 bar | 15.4 bar | 부적합"), ("| 점검 지점 | 기준 | 실측 | 판정 |", "| 3 | 15.0 bar | 15.4 bar | 부적합 |"),
                      ("점검 지점 기준 실측 판정", "3 15.0 bar 15.4 bar 부적합"), "선이 하나도 없는 표입니다. 줄글이 되면 어느 값이 실측인지 알 수 없습니다.",
                      sample=FLOW_PDF, box=(.085, .415, .86, .685))),
    Stage("order", "순서·문단 잇기", "쪽 너비 때문에 끊긴 줄을 한 문장으로 잇습니다",
          "여러 단은 왼쪽 단부터 읽고, 쪽 너비에서 바뀐 줄은 문단으로 잇습니다. 분수처럼 위아래로 쌓인 식은 한 줄로 풀어 씁니다.",
          ("pdf-numbered-columns", "pdf-interleaved-columns", "pdf-small-lines-beside-title", "pdf-two-pages-in-one", "pdf-wrapped-lines", "pdf-joined-screen-lines", "pdf-stored-order", "pdf-formula",
           "pdf-drawing", "text-page-number", "text-footnote-letter"),
          ("pdf_paragraphs.py::joined", "pdf_page.py::_by_sight", "pdf_equation.py::flatten", "pdf_links.py::page_links"),
          limit="줄마다 번갈아 저장된 두 단은 순서를 바꾸지 않고 의심점으로 알립니다. 행렬은 풀지 못합니다.",
          scene=Scene(("이 성적서는 … 다음 교정일까지 이 자리에", "그대로 게시한다."), ("이 성적서는 상온에서 네 지점을 차례로 잰 결과이며 다음 교정일까지 이 자리에 그대로 게시한다.",),
                      ("이 성적서는 상온에서 네 지점을 차례로 잰 결과이며 다음 교정일까지 이 자리에", "그대로 게시한다."), "끊긴 채로 두면 문장 중간에서 검색 조각이 나뉩니다.",
                      sample=FLOW_PDF, box=(.085, .2, .84, .285))),
    Stage("pictures", "스캔·그림 읽기", "글자가 없는 곳만 모델이 읽고, 모델이 읽었다고 적습니다",
          "글자 층이 없거나 깨진 쪽은 쪽 전체를, 글자가 있는 쪽은 그 안의 큰 그림만 모델에 보냅니다. 저장된 글자가 있는 곳은 모델에 맡기지 않습니다.",
          ("pdf-scanned-page", "pdf-gray-scan", "pdf-slow-ocr", "pdf-big-picture", "pdf-sliced-picture", "pdf-garbled-font", "pdf-drawn-text", "pdf-partial-picture", "pdf-blank-page",
           "image-description", "ocr-one-picture-fails", "ocr-wide-gap", "ocr-truncated"),
          ("adapters/docling.py::ocr_pictures", "adapters/docling.py::ocr_pages", "adapters/ocr.py::ModelOcr"),
          limit="모델은 그럴듯하게 고쳐 읽을 수 있습니다. 모델이 읽은 글은 늘 사람 확인 대상으로 남깁니다.",
          jobs=PICTURE_JOBS, branch=Branch("model", "그림 속 글자 읽기", "글자가 없거나 깨졌으면", "쪽이나 그림을 연결한 모델에 보내 글자를 받습니다. 연결한 모델이 없으면 읽지 않은 곳으로 알립니다."),
          scene=Scene(("PRESSURE GAUGE", "PG-018", "RANGE 0-25 bar"), ("[그림 속 글자]", "PRESSURE GAUGE", "PG-018", "RANGE 0-25 bar"), ("(명판의 설비 번호가 결과에 없음)",),
                      "명판은 사진이라 저장된 글자가 없습니다.", sample=FLOW_PDF, box=(.09, .715, .67, .935))),
    _save(),
    _compare("원본의 글자 층을 다시 읽어 결과와 양쪽으로 맞춰 봅니다. 빠진 글, 덧붙은 글, 칸이 밀린 표, 뒤바뀐 숫자를 찾습니다.",
             limit="PDF는 파서와 대조가 같은 글자 층을 봅니다. 함께 틀리면 일치로 나오므로 ‘독립 검증’이 따로 있습니다.",
             basis="글자 층을 다시 읽어 결과와 양쪽으로 맞춥니다"),
    _witness("같은 글자로 읽어도 화면과 다를 수 있습니다",
             "PDF는 화면에 그려진 선과 글자 모양을 봅니다.",
             "witness/pdf_sight.py::inspect", ("pdf-wrong-character-map", "pdf-scan-read-in-part", "pdf-scan-misread-digit", "pdf-scan-empty-cell", "pdf-table-written-as-lines"),
             "글자의 위치와 값은 PDF 글자 층을 함께 씁니다. 스캔은 그림으로만 확인합니다.",
             basis="쪽 그림과 결과를 견줍니다. 항목을 눌러 근거를 확인하세요.", examples=PDF_EXAMPLES),
    _verdict(jobs=("reread",)),
), (("twice", ""), ("twice", "선이 없는 표는 글자의 자리로"), ("twice", ""), ("twice", "이어진 줄과 긴 문단의 앞뒤"), ("person", "분량·숫자 모양·표의 빈칸만 확인")))


EXCEL_FORMATS = ("XLSX", "XLSM", "XLS")
SHEET = EDGE + "02_교정대장_숨김과표시값.xlsx"
FORM = EDGE + "01_협력사실사_다중체크.xlsx"
EXCEL = Flow("excel", "Excel", EXCEL_FORMATS, "저장된 값과 화면에 보이는 값이 다릅니다. 사람이 Excel에서 보는 쪽을 따릅니다.", (
    _gate(("xlsm-macros",)),
    _modern(LEGACY & {"XLS"}),
    Stage("visible", "보이는 칸만", "숨겨 둔 이전 값이 검색에 나오지 않게 합니다",
          "숨긴 시트·행·열과 바탕과 같은 색의 글은 화면에 보이지 않습니다. 기본은 빼고, 어디서 몇 칸을 뺐는지 경고에 적습니다.",
          ("xlsx-hidden-rows", "xlsx-filtered-rows", "xlsx-hidden-sheets", "xlsx-supplement-follows-policy", "xlsx-format-blank", "xlsx-format-colour", "text-unseen-office"),
          ("unseen_office.py::unseen_copy", "fidelity/reveal.py::reveal_copy", "xlsx_layout.py::read_layouts"),
          scene=Scene(("설비 | 성적서 | 이전 값(숨긴 열) | 실측값", "PX-01 | 00047 | OLD-047 | 0.00 bar"), ("| 설비 | 성적서 | 실측값 | 상태 | 편차 | 검토 메모 |", "| PX-01 | 00047 | 0.00 bar | 유효 | 0.04% |  |"),
                      ("| PX-01 | 47 | OLD-047 | 0 | 유효 | 0.0004 |",), "D열은 숨겨 둔 열입니다. Excel 화면에는 보이지 않습니다.", sample=SHEET)),
    Stage("cells", "칸 읽기", "저장된 47이 아니라 화면의 00047로 적습니다",
          "표시 형식을 적용해 화면에 나오는 글자로 바꾸고, 병합한 칸과 빈 줄로 띄운 표를 한 표로 잇습니다. 시트마다 따로 나눠 적습니다.",
          ("xlsx-number-format", "xlsx-korean-builtin-date", "xlsx-merged-cells", "xlsx-spaced-table", "xlsx-mixed-sheets", "xlsx-uncached-formula", "xlsx-many-sheets", "xlsx-rich-text", "xlsx-sparse",
           "text-struck", "text-table-padding"),
          ("adapters/docling.py::DoclingAdapter", "xlsx_numfmt.py", "xlsx_tables.py", "adapters/excel_display.py::excel_format_option"),
          limit="계산 결과가 저장되지 않은 수식은 계산하지 않고 수식 그대로 적습니다.",
          scene=Scene(("성적서 칸의 저장값 47 · 표시 형식 00000", "실측값 칸의 저장값 0 · 표시 형식 0.00 “bar”"), ("| PX-01 | 00047 | 0.00 bar | 유효 | 0.04% |  |",), ("| PX-01 | 47 | 0 | 유효 | 0.0004 |",),
                      "47로 저장하면 성적서 번호 00047로 찾을 수 없습니다.", sample=SHEET)),
    Stage("objects", "떠 있는 것 넣기", "셀 위에 떠 있는 체크 표시를 제 칸에 돌려놓습니다",
          "체크박스, 옵션 단추, 글상자, 메모는 칸 안이 아니라 시트 위에 떠 있습니다. 놓인 자리를 계산해 그 칸의 글로 넣습니다.",
          ("xlsx-floating-checkbox", "xlsx-cell-checkbox", "xlsx-text-box", "xlsx-comments", "xlsx-picture-over-cell"),
          ("xlsx_controls.py::read_controls", "xlsx_controls.py::read_text_boxes", "adapters/office_comments.py"),
          scene=Scene(("장비 목록이 최신입니까? | (칸은 비어 있음)", "그 위에 떠 있는 양식: ☑ Yes  ☐ No"), ("| 장비 목록이 최신입니까? | ☑ Yes ☐ No | INV-038 |",), ("| 장비 목록이 최신입니까? |  | INV-038 |",),
                      "답이 칸에 없으므로 그대로 읽으면 빈칸입니다.", sample=FORM)),
    Stage("supplement", "빠진 글·그림", "파서가 놓친 글을 원본에서 다시 찾아 채웁니다",
          "원본 파일을 한 번 더 훑어 결과에 없는 글을 끝에 보충합니다. 셀 안 그림과 붙여 넣은 그림은 모델이 읽습니다.",
          ("xlsx-print-header", "xlsx-picture-address", "xlsx-picture-in-cell", "image-description", "image-metafile", "image-transparent-ink", "shape-links", "ocr-one-picture-fails"),
          ("fidelity/probe.py::probe", "fidelity/report.py::assess", "fidelity/pictures.py"),
          limit="보충한 글은 원래 자리가 아니라 결과 끝에 있습니다. 모델이 읽은 글은 늘 사람 확인 대상입니다.",
          jobs=PICTURE_JOBS, branch=Branch("model", "그림 속 글자 읽기", "시트에 그림이 있으면", "그림을 연결한 모델에 보내 글자를 받고, 그림이 놓인 칸 자리에 넣습니다.")),
    _save(),
    _compare("칸 주소마다 원본의 값과 결과의 값을 맞춰 봅니다. 빠진 시트·행·칸, 뒤바뀐 값, 차트의 숫자와 원본 칸의 차이를 찾습니다.",
             cases=("xlsx-chart-cache",), code=("verify_rules/cells.py::CellRule", "verify_rules/chart.py::check_chart"),
             limit="저장된 값 자체가 맞는지는 알 수 없습니다. 빠지거나 옮겨진 것만 찾습니다.", basis="저장된 값을 칸 주소마다 결과와 맞춥니다",
             looks=(("빠진 값", ("cell_missing",)), ("덧붙은 값", ("cell_added",)), ("달라진 값", ("cell_changed",)), ("옮겨진 칸", ("cell_moved",)), ("차트의 수", ("chart_conflict",)))),
    _witness("보정 전 파일에서 칸의 값과 표시 형식을 읽습니다",
             "Excel은 파일에 저장된 칸의 값과 표시 형식을 직접 읽습니다.",
             "witness/xlsx_cells.py::inspect", ("xlsx-display-loss", "xlsx-builtin-verify"), formats=frozenset({"XLSX", "XLSM"}), absent="구형 XLS에는 없습니다. 사본과 한 번 대조한 뒤 사람이 원본을 봅니다.",
             basis="원본의 칸과 서식을 직접 봅니다. 항목을 눌러 근거를 확인하세요.", examples=EXCEL_EXAMPLES),
    _verdict(("xlsx-view-format", "xlsx-view-drawings")),
), (("twice", ""), ("once", "칸 주소로 대조"), ("twice", "표시 형식까지"), ("once", "행 순서"), ("person", "")))


OFFICE_FORMATS = ("DOCX", "DOCM", "PPTX", "DOC", "RTF", "PPT")
TRACKED = EDGE + "11_교정절차_변경추적과중첩표.docx"
OFFICE = Flow("office", "Word·PowerPoint", OFFICE_FORMATS, "최종본에 없는 글이 파일에는 남아 있습니다. 인쇄하면 보이는 글을 따릅니다.", (
    _gate(("docm-macros",)),
    _modern(LEGACY & set(OFFICE_FORMATS)),
    Stage("visible", "보이는 글만", "변경 추적으로 지운 옛 값을 되살리지 않습니다",
          "숨김 글자, 흰 글자, 변경 추적에서 삭제한 글, 숨긴 슬라이드, 다른 그림에 가린 글은 최종 화면에 없습니다. 기본은 빼고 무엇을 뺐는지 알립니다.",
          ("docx-hidden-text", "docx-tracked-changes", "pptx-hidden-slides", "pptx-covered", "text-unseen-office"),
          ("unseen_office.py::unseen_copy", "fidelity/reveal.py::reveal_copy", "pptx_layers.py::covered_by_slide"),
          scene=Scene(("승인 후 기준: ~~15.0 bar~~ 10.5 bar",), ("승인 후 기준: 10.5 bar",), ("승인 후 기준: 15.0 bar10.5 bar",), "15.0은 변경 추적에서 지운 값입니다. 파일에는 남아 있습니다.", sample=TRACKED)),
    Stage("prepare", "기호·첨자 지키기", "파서가 버리는 기호와 첨자를 미리 풀어 둡니다",
          "기호 글꼴로 넣은 체크 표시, 위·아래 첨자, 수식은 파서가 그대로 읽으면 사라지거나 다른 글자가 됩니다. 사본에서 보통 글자로 바꾼 뒤 읽습니다.",
          ("docx-symbol-fonts", "docx-table-symbol-codes", "docx-symbol-field", "docx-implicit-scripts", "docx-equations", "docx-drawn-text", "docx-form-fields", "docx-wrapped-text", "pptx-wrapped-shapes",
           "pptx-footer", "smart-art"),
          ("fidelity/prepare.py::prepare_copy", "format_readers/word_flow.py", "format_readers/slide_flow.py"),
          scene=Scene(("승인 기준 ≤ 10 ppm", "교정 승인 ☑ Yes ☐ No"), ("2.2 승인 기준 ≤ 10 ppm", "2.3 교정 승인 ☑ Yes ☐ No"), ("승인 기준 10 ppm", "교정 승인 Yes No"),
                      "기호가 빠지면 상한인지, 어느 쪽에 표시했는지 알 수 없습니다.", sample=B1 + "01_교정절차_최종표시.docx")),
    Stage("body", "본문·표 읽기", "자동 번호와 병합 칸까지 글로 적습니다",
          "제목·문단·목록·표를 문서 차례대로 읽습니다. ‘가.’, ‘제1항’ 같은 자동 번호는 저장되지 않으므로 계산해서 적고, 메모와 발표자 메모는 본문과 구분해 붙입니다.",
          ("docx-comments", "docx-korean-numbering", "docx-vertical-merge", "docx-broken-merge", "docx-cell-numbers", "docx-list-inside-table", "docx-table-after-list", "pptx-notes", "pptx-comments",
           "pptx-slide-order", "pptx-500-slides", "text-run-marks", "text-struck", "text-markdown-escapes", "text-table-padding"),
          ("adapters/docling.py::DoclingAdapter", "adapters/word_numbering.py", "adapters/pptx_notes.py", "adapters/docx_comments.py"),
          scene=Scene(("(발표자 메모) 발표자 확인용 메모 NOTE-QA-0301",), ("> 발표자 메모(슬라이드 3): 발표자 확인용 메모 NOTE-QA-0301",), ("(발표자 메모가 결과에 없음)",),
                      "메모는 슬라이드 화면에 없으므로 어디서 온 글인지 함께 적습니다.", sample=B1 + "06_품질회의_발표순서.pptx")),
    Stage("supplement", "빠진 글·그림", "파서가 놓친 글을 원본에서 다시 찾아 채웁니다",
          "원본 파일을 한 번 더 훑어 머리말·꼬리말·각주·글상자처럼 결과에 없는 글을 끝에 보충합니다. 붙여 넣은 그림은 모델이 읽습니다.",
          ("docx-footnotes", "docx-scan-overlay", "pptx-chart-cache", "pptx-cropped-picture", "pptx-large-picture", "image-description", "image-metafile", "image-transparent-ink", "shape-links",
           "ocr-one-picture-fails"),
          ("fidelity/probe.py::probe", "fidelity/report.py::assess", "fidelity/pictures.py"),
          limit="보충한 글은 원래 자리가 아니라 결과 끝에 있습니다. 모델이 읽은 글은 늘 사람 확인 대상입니다.",
          jobs=PICTURE_JOBS, branch=Branch("model", "그림 속 글자 읽기", "문서에 그림이 있으면", "그림을 연결한 모델에 보내 글자를 받습니다. 연결한 모델이 없으면 읽지 않은 그림 수를 알립니다."),
          scene=Scene(("(쪽 아래 꼬리말) Controlled copy CAL-WO-119",), ("- [꼬리말] Controlled copy CAL-WO-119",), ("(꼬리말의 관리 번호가 결과에 없음)",), "본문만 읽으면 관리본 번호가 사라집니다.", sample=TRACKED)),
    _save(),
    _compare("원본의 문단과 표 행을 결과에서 찾고, 결과에만 있는 글도 거꾸로 찾습니다. 뒤바뀐 칸, 빠진 행, 달라진 순서를 알립니다.",
             basis="문단과 표의 행을 다시 읽어 결과와 양쪽으로 맞춥니다"),
    _witness("파일에 저장된 문단과 표를 직접 읽습니다",
             "Word와 PowerPoint는 파일에 저장된 문단과 표를 직접 읽습니다.",
             "witness/office_parts.py::inspect", ("qc-xml-swapped",), formats=frozenset({"DOCX", "DOCM", "PPTX"}), absent="구형 파일에는 없습니다. 사본과 한 번 대조한 뒤 사람이 원본을 봅니다.",
             basis="저장된 문단과 표를 직접 봅니다. 항목을 눌러 근거를 확인하세요.", examples=OFFICE_EXAMPLES),
    _verdict(),
), (("twice", ""), ("twice", "병합 칸까지"), ("twice", ""), ("once", "슬라이드는 표의 행만"), ("person", "")))


WEB_FORMATS = ("HTML", "HTM", "MHT", "MHTML", "EML", "MSG")
PAGES = frozenset({"HTML", "HTM", "MHT", "MHTML"})
MAILS = frozenset({"EML", "MSG"})
HTML_SAMPLE = B1 + "10_보관조건_병합과접힘.html"
MAIL_SAMPLE = EDGE + "20_본문초안과_PDF·엑셀첨부.eml"
WEB = Flow("web", "웹·메일", WEB_FORMATS, "한 파일에 본문이 여러 벌 들어 있을 수 있습니다. 화면에 나오는 한 벌을 고릅니다.", (
    _gate(),
    Stage("page", "웹 본문 풀기", "묶음 파일에서 대표 페이지를 찾아 맞는 문자로 엽니다",
          "문서에 적힌 문자 인코딩으로 HTML을 열고, 처음부터 숨겨 둔 요소는 뺍니다. 외부 그림이나 링크는 열지 않습니다.",
          ("html-hidden", "html-details", "html-word-saved", "html-symbol-fonts"), ("adapters/html.py::read_markup", "adapters/html.py::drop_closed_details"),
          formats=PAGES, absent="메일은 다음 단계에서 본문을 고릅니다.",
          scene=Scene(("▸ 2. 검토 이력 펼치기 (접혀 있음)",), ("2. 검토 이력 펼치기", "초안 저장값 54 %RH"), ("(접힌 부분의 값이 결과에 없음)",), "눌러야 펼쳐지는 부분입니다. 기본은 넣고, 설정으로 뺄 수 있습니다.", sample=HTML_SAMPLE)),
    Stage("mail", "메일 본문 고르기", "같은 메일의 두 본문 가운데 더 온전한 쪽을 씁니다",
          "메일에는 텍스트와 HTML 본문이 함께 들어 있습니다. HTML에만 있는 글이 있으면 HTML을, 같으면 텍스트를 씁니다. 메일 안에 첨부한 메일은 3단계까지 차례대로 폅니다.",
          ("mail-alternative", "mail-quoted-lines", "mail-nested", "mail-attachment-only", "msg-outlook"), ("adapters/eml.py::parse_eml", "adapters/eml.py::choose_body", "adapters/msg.py::parse_msg"),
          formats=MAILS, absent="웹 문서는 본문이 하나입니다.",
          limit="본문에 넣은 그림 속 글자는 읽지 않고 그림이 몇 개 있었는지 알립니다.",
          scene=Scene(("첨부 2개: 상장묶음.pdf, 협력사 실사표.xlsx",), ("## 첨부 2개", "| 협력사 실사표.xlsx | application/vnd.openxmlformats-officedocument.spreadsheetml.sheet | 6.5 KB | 1.3 |"), ("(첨부가 있었다는 사실이 결과에 없음)",),
                      "본문이 첨부를 가리키므로 무엇이 붙어 있었는지는 남깁니다.", sample=MAIL_SAMPLE)),
    Stage("body", "글·표 읽기", "병합한 칸의 값을 행마다 채워 뜻이 끊기지 않게 합니다",
          "제목·목록·표를 문서 차례대로 옮깁니다. 여러 줄인 머리글과 병합 칸은 행마다 읽어도 뜻이 통하게 폅니다.",
          ("html-stacked-headers", "html-table-spans", "html-layout-tables", "text-table-padding", "text-markdown-escapes"), ("adapters/table_spans.py", "format_readers/html_flow.py", "adapters/eml.py::html_text"),
          formats=PAGES, absent="메일 본문의 표는 앞 단계에서 함께 옮깁니다.",
          scene=Scene(("제1공장 (두 행 병합) | EQ-COOL-02 | 2-8 °C", "  | EQ-COOL-07 | -25 °C"), ("| 제1공장 | EQ-COOL-02 | 2-8 °C | 적합 |", "| 제1공장 | EQ-COOL-07 | -25 °C | 부적합 |"), ("| 제1공장 | EQ-COOL-02 | 2-8 °C | 적합 |", "|  | EQ-COOL-07 | -25 °C | 부적합 |"),
                      "둘째 행만 떼어 보면 어느 공장인지 알 수 없습니다.", sample=HTML_SAMPLE)),
    _save(),
    _attached(MAILS, "메일에 붙은 PDF·Excel·Word·ZIP을 꺼내 문서함에 따로 등록하고 바로 파싱합니다. 메일과 첨부는 서로 이어져 있고, 같은 파일이 여러 메일에 붙어 있으면 한 번만 읽습니다.",
              ("mail-attached-files", "zip-layers"), "웹 문서에는 첨부가 없습니다."),
    _compare("원본의 문단과 표 행을 결과에서 찾고, 결과에만 있는 글도 거꾸로 찾습니다. 메일은 쓰지 않은 본문에만 있던 글도 알립니다.", code=("verify_rules/mail_alternative.py::check_alternative",),
             basis="보이는 문단과 표를 다시 읽어 결과와 양쪽으로 맞춥니다"),
    _witness("화면을 그려 보는 확인은 아직 없습니다", "PDF와 Office 문서만 다른 방법으로 한 번 더 봅니다.", formats=NONE),
    _verdict(VERDICT_CASES),
), (("once", ""), ("once", ""), ("once", ""), ("once", ""), ("unread", "본문 그림")))


ARCHIVE = Flow("archive", "ZIP", ("ZIP",), "ZIP은 문서가 아니라 묶음입니다. 한 겹을 풀어 파일마다 따로 읽습니다.", (
    _gate(),
    Stage("list", "목록 읽기", "무엇이 들어 있었는지부터 남깁니다",
          "ZIP을 풀지 않고 목차에서 파일 이름과 크기를 읽습니다. 표시 없이 저장된 한글 이름은 UTF-8, CP949 차례로 풀고, 운영체제가 넣은 숨김 파일은 뺍니다.",
          ("zip-names",), ("adapters/zip_list.py::parse_zip", "format_readers/zip_list.py::entries"),
          scene=Scene(("제조기록.txt (CP949로 저장한 이름)",), ("제조기록.txt",), ("Á¦Á¶±â·Ï.txt",), "압축 파일은 이름을 어떤 문자로 적었는지 알려 주지 않는 일이 많습니다.",
                      test="test_contained.py::test_locked_broken_and_korean_named_entries")),
    _save(),
    _attached(None, "파일마다 꺼내 문서함에 따로 등록하고 바로 파싱합니다. 파일이 200개를 넘거나 풀어서 300MB가 넘으면 일부만 풀지 않고 통째로 남깁니다.", ("mail-attached-files", "zip-layers")),
    _compare("결과의 이름과 크기를 ZIP 목차와 맞춰 봅니다. 파일의 내용은 꺼낸 문서마다 따로 대조합니다.", basis="ZIP 목차의 이름과 크기를 결과와 맞춥니다",
             looks=(("빠진 파일", ("missing",)), ("덧붙은 파일", ("added",)), ("달라진 크기", ("changed",)))),
    _witness("다시 볼 화면이 없습니다", "PDF와 Office 문서만 다른 방법으로 한 번 더 봅니다.", formats=NONE),
    _verdict(VERDICT_CASES),
), (("once", "이름과 크기"), ("none", ""), ("none", ""), ("none", ""), ("none", "")))


CSV_SAMPLE = B1 + "11_교대기록_로캘혼합.csv"
TEXT = Flow("text", "텍스트·CSV", ("CSV", "TXT", "MD", "LOG"), "파일에 문자 종류도 구분 기호도 적혀 있지 않습니다. 내용 전체를 보고 정합니다.", (
    _gate(),
    Stage("encoding", "문자 알아내기", "끝까지 읽어 보고 문자를 정합니다",
          "한글이 UTF-8인지 CP949인지 파일 전체로 가립니다. 끝까지 읽을 수 없으면 반쪽 결과를 내지 않고 실패로 알립니다.",
          ("text-late-cp949", "text-bom"), ("adapters/text.py::TextAdapter", "text_encoding.py::encodings"),
          scene=Scene(("제1공장 (CP949로 저장)",), ("| Fabrikam Bio(가상) 제1공장 |  |  |  |  |",), ("Á¦1°øÀå",), "문자를 잘못 고르면 한글이 모두 깨집니다.", sample=CSV_SAMPLE)),
    Stage("columns", "칸 나누기", "쉼표가 소수점일 때도 칸을 지킵니다",
          "쉼표·세미콜론·탭 가운데 행마다 칸 수가 고른 것을 구분 기호로 봅니다. 칸 안의 줄바꿈은 지키고, 정하기 어려우면 경고로 알려 사람이 지정합니다.",
          ("csv-multiline",), ("adapters/text.py::sniff_csv",), formats=frozenset({"CSV"}), absent="칸이 없는 글이라 거치지 않습니다.",
          scene=Scene(("2026A031;EQ-COOL-02;0,08 bar;PASS;“오전 인계⏎밸브; 잠금 확인”",), ("| 2026A031 | EQ-COOL-02 | 0,08 bar | PASS | 오전 인계<br>밸브; 잠금 확인 |",), ("| 2026A031;EQ-COOL-02;0 | 08 bar;PASS;오전 인계 |",),
                      "0,08의 쉼표는 소수점이고, 칸 안에 세미콜론과 줄바꿈이 있습니다.", sample=CSV_SAMPLE)),
    _save(),
    _compare("CSV는 칸 하나하나를 주소로, 글은 줄마다 원본과 양쪽으로 맞춰 봅니다.", code=("verify_rules/csv_grid.py::check_csv_grid",),
             limit="아주 큰 파일은 앞부분만 대조하고, 대조하지 않은 줄 수를 알립니다.", basis="줄과 칸을 다시 읽어 결과와 양쪽으로 맞춥니다"),
    _witness("원본이 곧 글자라 다시 볼 화면이 없습니다", "PDF와 Office 문서만 다른 방법으로 한 번 더 봅니다.", formats=NONE),
    _verdict(),
), (("once", ""), ("once", "CSV는 칸마다"), ("once", ""), ("once", ""), ("none", "")))


PICTURES = frozenset(IMAGE_FORMATS)
IMAGE = Flow("image", "그림", (*sorted(PICTURES), "SVG"), "저장된 글자가 없습니다. 모델이 읽고 사람이 확인합니다.", (
    _gate(),
    Stage("frames", "그림 펴기", "여러 쪽 스캔과 돌아간 사진을 바로 세웁니다",
          "여러 장이 든 TIFF는 장마다 나누고, 사진에 적힌 회전 정보를 적용합니다. 투명한 바탕은 글자가 보이는 색으로 채웁니다.",
          ("image-frames", "image-transparent-ink"), ("adapters/ocr.py::parse_image", "adapters/ocr.py::iter_frames"), formats=PICTURES, absent="SVG는 다음 단계에서 글자를 바로 꺼냅니다."),
    Stage("vector", "SVG 글자 꺼내기", "글자로 저장된 도면은 모델 없이 읽습니다",
          "SVG에는 글자가 글자로 들어 있습니다. 그대로 꺼내고, 안에 붙인 사진만 모델에 보냅니다.",
          ("svg-text",), ("adapters/svg.py::parse_svg",), formats=frozenset({"SVG"}), absent="사진·스캔에는 꺼낼 글자가 없습니다."),
    Stage("pictures", "글자 읽기", "글자는 모델이 읽고, 읽지 못한 곳은 지어내지 않습니다",
          "연결한 모델에 그림을 보내 글자를 받습니다. 같은 말을 되풀이하거나 중간에 끊긴 답은 경고로 남깁니다. 글자가 없는 사진은 ‘글자 없음’으로 둡니다.",
          ("image-human", "image-description", "ocr-wide-gap", "ocr-truncated"), ("adapters/ocr.py::ModelOcr", "ocr_model.py"),
          limit="번진 글자를 그럴듯하게 채워 넣을 수 있습니다. 사람이 원본 그림과 대조하기 전에는 통과로 두지 않습니다.",
          jobs=PICTURE_JOBS, branch=Branch("model", "그림 속 글자 읽기", "그림마다", "그림을 연결한 모델에 보냅니다. 연결한 모델이 없으면 처리하지 못한 것으로 알립니다.")),
    _save(),
    _compare("견줄 원본 글자가 없습니다.", formats=NONE, absent="그림에는 저장된 글자가 없어 기계가 대조할 수 없습니다."),
    _witness("견줄 저장 내용이 없습니다", "PDF와 Office 문서만 다른 방법으로 한 번 더 봅니다.", formats=NONE, absent="이 형식에는 없습니다. 사람이 원본 그림과 대조합니다."),
    _verdict(),
), (("person", ""), ("person", ""), ("person", ""), ("person", ""), ("person", "")))


FLOWS = (PDF, EXCEL, OFFICE, WEB, ARCHIVE, TEXT, IMAGE)
FLOW_OF = {fmt: flow for flow in FLOWS for fmt in flow.formats}
# 파서가 아니라 문서끼리의 관계에서 다루는 사례
OUTSIDE = {"lineage-draft": "문서의 판 비교"}

# 검증기의 성적. 합성 오류와 공개 문서로 잰 값이고 고객 문서의 정확도가 아니다.
MEASURES = (
    {"label": "PDF 본문: 파서와 대조가 함께 틀리게 심은 오류를 독립 검증이 짚은 수", "found": 381, "total": 406},
    {"label": "PDF 표: 파서와 대조가 함께 틀리게 심은 오류를 독립 검증이 짚은 수", "found": 410, "total": 478},
    {"label": "스캔: 한 자리를 잘못 읽은 수를 숫자 모양으로 짚은 수(모의 스캔)", "found": 122, "total": 388},
)


def _case(key: str) -> dict:
    case = edge_cases.BY_ID[key]
    return {"id": case.id, "title": case.title, "kind": case.kind}


def _stage(stage: Stage, flow: Flow, values: dict[str, str]) -> dict:
    formats = [fmt for fmt in flow.formats if stage.formats is None or fmt in stage.formats]
    policies = []
    for key in dict.fromkeys(edge_cases.BY_ID[case].policy for case in stage.cases):
        policy = parse_policy.BY_KEY.get(key) if key else None
        if policy and policy.formats & set(flow.formats):
            value = values.get(policy.key, policy.default)
            policies.append({"key": policy.key, "label": policy.label, "value": next((c.label for c in policy.choices if c.value == value), value)})
    scene = stage.scene
    return {
        "id": stage.id, "title": stage.title, "headline": stage.headline, "does": stage.does, "limit": stage.limit, "phase": stage.phase,
        "examples": [asdict(item) for item in stage.examples],
        "basis": stage.basis if formats else "", "looks": [name for name, _ in stage.looks] if formats else [], "jobs": list(stage.jobs),
        "formats": formats, "absent": stage.absent, "policies": policies, "cases": [_case(key) for key in stage.cases], "code": list(stage.code),
        "branch": {"to": stage.branch.to, "title": stage.branch.title, "when": stage.branch.when, "then": stage.branch.then} if stage.branch else None,
        "scene": {"source": list(scene.source), "result": list(scene.result), "naive": list(scene.naive), "note": scene.note, "box": list(scene.box) if scene.box else None,
                  "hidden": [scene.hidden[0], list(scene.hidden[1])] if scene.hidden else None, "sample": scene.sample, "test": scene.test} if scene else None,
    }


def listing(values: dict[str, str]) -> dict:
    """화면용 목록. values: 파싱 설정의 지금 값."""
    return {
        "flows": [{"id": flow.id, "label": flow.label, "formats": list(flow.formats), "summary": flow.summary,
                   "stages": [_stage(stage, flow, values) for stage in flow.stages],
                   "checks": [{"level": level, "note": note} for level, note in flow.checks]} for flow in FLOWS],
        "jobs": [{"id": job.id, "title": job.title, "short": job.short, "when": job.when, "guard": job.guard, "document": job.document, "general": job.general, "policy": job.policy,
                  "on": job.policy is None or values.get(job.policy, parse_policy.BY_KEY[job.policy].default) == job.value} for job in JOBS],
        "outcomes": [{"label": label, "detail": detail} for label, detail in OUTCOMES],
        "questions": list(QUESTIONS), "levels": LEVELS, "measures": list(MEASURES),
    }
