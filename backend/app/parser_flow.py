"""파서 플로우: 형식마다 원본이 결과가 되고 확인되기까지의 단계. 화면(문서 처리 › 파서 플로우)이 이 목록을 그대로 그린다.

단계의 차례는 실제 호출 순서이고, 장면의 결과 글은 합성 표본을 실제로 파싱한 글이다. 둘 다 시험이 코드와 대조한다.
레인: 규칙이 정하는 큰 길에서, 규칙으로 정할 수 없는 곳만 모델이나 사람에게 간다.
"""
from __future__ import annotations

from dataclasses import dataclass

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
             scene: Scene | None = None, basis: str = "", looks: tuple = ()) -> Stage:
    return Stage("witness", "독립 검증", headline, does, ("qc-shared-mistake",) + cases, (*((code,) if code else ()), "witness/__init__.py::look"), limit=limit,
                 formats=formats, absent=absent, phase="check", scene=scene, basis=basis, looks=looks)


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
    _witness("글자가 아니라 화면에 그려진 모습으로 한 번 더 봅니다",
             "쪽을 그림으로 그려 표의 선, 글자의 자국, 숫자의 모양, 읽는 순서를 파서와 다른 방법으로 확인합니다. 결과는 고치지 않고 어긋난 자리만 알립니다.",
             "witness/pdf_sight.py::inspect", ("pdf-wrong-character-map", "pdf-scan-read-in-part", "pdf-scan-misread-digit", "pdf-table-written-as-lines"),
             "글이 놓인 자리는 파서와 같은 글자 층에서 얻습니다. 스캔에서 잘못 읽은 한글, 되풀이된 행 일부, 글꼴 안에서 한두 글자만 틀린 경우는 아직 보지 못합니다.",
             basis="쪽을 그림으로 그려, 파서의 읽기 함수 없이 화면의 모습을 봅니다",
             looks=(("표의 칸", ("table_grid", "table_place")), ("그려진 글자", ("drawn_text",)), ("숫자", ("result_values", "digit_shape")), ("글자 모양", ("glyph_shape",)),
                    ("읽는 순서", ("reading_order",)), ("스캔 쪽", ("scan_volume", "scan_digits"))),
             scene=Scene(("화면에 그려진 숫자: 7",), ("의심점 · 높음", "글자로는 9인데 화면의 모양은 7에 가깝습니다."), ("파서 9 = 대조 9 → 일치",),
                         "글꼴의 문자표가 틀리면 화면은 7인데 저장된 글자는 9입니다. 앞 단계는 둘 다 9를 봅니다.",
                         test="test_witness.py::test_digits_whose_drawn_shape_differs_from_the_text_layer")),
    _verdict(jobs=("reread",)),
), (("twice", ""), ("twice", "선이 없는 표는 글자의 자리로"), ("twice", ""), ("twice", "어느 단이 먼저인지는 보지 않음"), ("person", "글의 분량과 숫자 모양만 기계가 봄")))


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
    _witness("파일에 저장된 칸을 다른 방법으로 다시 셉니다",
             "Excel 파일의 저장 내용을 파서가 쓰는 라이브러리를 거치지 않고 직접 읽어 칸의 값, 화면에 보이는 숫자, 숨김 여부를 확인합니다.",
             "witness/xlsx_cells.py::inspect", formats=frozenset({"XLSX", "XLSM"}), absent="구형 XLS에는 없습니다. 사본과 한 번 대조한 뒤 사람이 원본을 봅니다.",
             basis="파일에 저장된 XML을, 파서의 읽기 함수 없이 직접 셉니다", looks=(("저장된 칸", ("raw_cells",)), ("보이는 숫자", ("shown_numbers",)), ("글자 칸", ("cell_texts",))),
             scene=Scene(("저장된 칸: 120",), ("의심점 · 높음", "저장된 칸의 값이 대조 기준에서 사라졌습니다."), ("파서 없음 = 대조 없음 → 일치",),
                         "파서와 대조가 함께 놓친 칸도 파일에는 남아 있습니다.", test="test_witness.py::test_a_value_dropped_before_the_comparison_is_reported")),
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
    _witness("파일에 저장된 글과 표를 다른 방법으로 다시 셉니다",
             "Word·PowerPoint 파일의 저장 내용을 파서의 읽기 함수를 거치지 않고 직접 읽어 낱말 수, 표의 행·열, 결과에 적힌 숫자를 확인합니다.",
             "witness/office_parts.py::inspect", formats=frozenset({"DOCX", "DOCM", "PPTX"}), absent="구형 파일에는 없습니다. 사본과 한 번 대조한 뒤 사람이 원본을 봅니다.",
             basis="파일에 저장된 XML을, 파서의 읽기 함수 없이 직접 셉니다", looks=(("저장된 글", ("raw_words",)), ("표의 행·열", ("raw_tables",)), ("결과의 숫자", ("result_values",))),
             limit="숨김이나 변경 추적처럼 보일지 정할 수 없는 글은 ‘확인 못 함’으로 셉니다."),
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
        "questions": list(QUESTIONS), "levels": LEVELS, "measures": list(MEASURES),
    }
