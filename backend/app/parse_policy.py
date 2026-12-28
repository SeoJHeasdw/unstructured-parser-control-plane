"""파싱 설정: 고객·문서마다 답이 갈릴 수 있는 처리(숨김·접힘·메모·대체 본문 등)를 한 목록으로 둔다.

- 항목마다 고를 값, 추천 기본값과 그 이유, 해당 형식을 적는다. 화면(파싱 설정·문서별 다시 파싱)은 이 목록을 그대로 그린다.
- 기본값 순서: 문서별로 고른 값 > 파싱 설정 화면에 저장한 값(`settings/parsing.json`) > .env > 추천 기본값.
- 실행마다 실제로 쓴 값을 판정 근거(`evidence.policies`)에 남기고, 원본 글자(자동 대조)도 그 값으로 읽는다.
  목록이 생기기 전의 실행은 `legacy` 값으로 읽는다(그때의 동작).
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import threading

from app.formats import IMAGE_FORMATS

WORKBOOKS = frozenset({"XLSX", "XLSM", "XLS"})
WORD_FORMATS = frozenset({"DOCX", "DOCM", "DOC", "RTF"})
SLIDE_FORMATS = frozenset({"PPTX", "PPT"})
PICTURE_FORMATS = frozenset({"PDF", *WORD_FORMATS, *SLIDE_FORMATS, *WORKBOOKS, *IMAGE_FORMATS})
OFFICE_FORMATS = frozenset({"DOCX", "DOCM", "DOC", *SLIDE_FORMATS, *WORKBOOKS})
HTML_FORMATS = frozenset({"HTM", "HTML", "MHT", "MHTML"})
# 결과 글자를 내는 모든 형식
TEXT_RESULT_FORMATS = frozenset({"PDF", *WORD_FORMATS, *SLIDE_FORMATS, *WORKBOOKS, "TXT", "CSV", "MD", "LOG", "EML", "MSG", "SVG", *HTML_FORMATS, *IMAGE_FORMATS})


@dataclass(frozen=True)
class Choice:
    value: str
    label: str


@dataclass(frozen=True)
class Policy:
    key: str
    label: str
    group: str
    formats: frozenset[str]
    where: str                      # 오류 문구용 형식 이름
    choices: tuple[Choice, ...]
    default: str                    # 추천안
    reason: str                     # 추천 이유(화면에 보인다)
    legacy: str | None = None       # 이 항목이 생기기 전 실행의 동작(다시 대조할 때 원본 읽기 기준)
    source: bool = True             # 원본 글자(자동 대조)도 이 값을 따른다

    @property
    def values(self) -> tuple[str, ...]:
        return tuple(choice.value for choice in self.choices)


POLICIES: tuple[Policy, ...] = (
    Policy("xlsx_hidden", "숨긴 행·열", "Excel", WORKBOOKS, "통합문서(XLSX·XLSM·XLS)",
           (Choice("exclude", "빼기 — Excel 화면에 보이는 칸만"), Choice("include", "넣기 — 숨긴 칸도 결과에")),
           "exclude", "Excel 화면에 보이는 칸이 사람이 확인한 값이다. 숨긴 칸은 이전 값·계산용 열인 경우가 많다.", legacy="include"),
    Policy("xlsx_screened", "필터·그룹 접기로 가려진 행·열", "Excel", WORKBOOKS, "통합문서(XLSX·XLSM·XLS)",
           (Choice("include", "넣기 — 저장할 때 화면 상태일 뿐인 데이터"), Choice("exclude", "빼기 — 저장된 화면에 보이는 칸만")),
           "include", "필터·그룹 접기는 보는 사람이 잠시 가린 것이라 데이터의 일부다(숨기기와 다르다).", legacy="include"),
    Policy("xlsx_hidden_sheets", "숨긴 시트(매우 숨김 포함)", "Excel", WORKBOOKS, "통합문서(XLSX·XLSM·XLS)",
           (Choice("exclude", "빼기 — 시트 탭에 보이는 시트만"), Choice("include", "넣기 — 숨긴 시트도 결과에")),
           "exclude", "숨긴 시트는 계산용·이전 판·기준표인 경우가 많고 사람이 확인한 화면이 아니다. 숨긴 시트 이름은 판정 근거에 남는다.",
           legacy="exclude"),
    Policy("pptx_hidden_slides", "숨긴 슬라이드", "PowerPoint", SLIDE_FORMATS, "발표 파일(PPTX·PPT)",
           (Choice("exclude", "빼기 — 발표 화면에 나오는 슬라이드만"), Choice("include", "넣기 — 숨긴 슬라이드와 그 메모도")),
           "exclude", "숨긴 슬라이드는 초안·예비 자료인 경우가 많아 확정 슬라이드와 값이 다를 수 있다.", legacy="exclude"),
    Policy("pptx_covered", "가린 글자·숨긴 도형", "PowerPoint", SLIDE_FORMATS, "발표 파일(PPTX·PPT)",
           (Choice("exclude", "빼기 — 화면에 보이는 글만(경고로 알림)"), Choice("include", "넣기 — 가려지거나 숨긴 도형의 글도")),
           "exclude", "뒤에 그린 불투명 도형에 가린 글은 이전 값·초안을 덮은 경우가 많다. 뺀 글은 경고에 남는다.", legacy="exclude"),
    Policy("pdf_covered", "PDF 덮개로 가린 글자", "PDF", frozenset({"PDF"}), "PDF",
           (Choice("exclude", "빼기 — 화면에 보이는 글만(경고로 알림)"), Choice("include", "넣기 — 가려진 글도")),
           "exclude", "덮개(검은 상자·흰 상자)로 가린 글은 지운 값·개인정보인 경우가 많다. 뺀 글은 경고에 남는다.", legacy="exclude"),
    Policy("pdf_cropped", "PDF 잘라 낸 영역(CropBox) 밖 글자", "PDF", frozenset({"PDF"}), "PDF",
           (Choice("exclude", "빼기 — 쪽의 보이는 범위만"), Choice("include", "넣기 — 잘린 영역 밖 글도(글자 층 파서 경로)")),
           "exclude", "잘라 낸 영역 밖은 인쇄·화면에 나오지 않는다. Docling PDF 모델 경로는 Docling이 보이는 범위를 정한다.", legacy="exclude"),
    Policy("pdf_unseen", "PDF 흰 글자·투명 글자", "PDF", frozenset({"PDF"}), "PDF",
           (Choice("exclude", "빼기 — 화면에 보이는 글만(경고로 알림)"), Choice("include", "넣기 — 보이지 않는 글도")),
           "exclude", "투명하거나 바탕과 같은 색의 글은 원본 화면에서 확인할 수 없는 값이다. 색 띠 위의 흰 제목처럼 보이는 글은 빼지 않고, "
           "스캔 그림 위의 투명한 글자 층은 그 쪽의 유일한 글자라 남기고 따로 알린다. 뺀 글은 경고에 남는다.", legacy="include"),
    Policy("pdf_tables", "PDF 표", "PDF", frozenset({"PDF"}), "PDF",
           (Choice("cells", "칸으로 읽기 — 괘선으로 그린 표(글자 층 파서 경로)"), Choice("lines", "줄 글자로 두기 — 표도 쪽에 적힌 줄 순서대로")),
           "cells", "병합한 칸의 값이 어느 행의 값인지 줄 글자에서는 알 수 없다. 상자·화살표 그림을 표로 잘못 읽은 문서만 줄 글자로 다시 파싱한다. "
           "Docling PDF 모델 경로는 모델이 표를 읽는다.", legacy="lines"),
    Policy("pdf_aligned_tables", "선으로 다 나뉘지 않은 PDF 표", "PDF", frozenset({"PDF"}), "PDF",
           (Choice("cells", "칸으로 읽기 — 글자가 놓인 자리로 열과 행을 나눔(글자 층 파서 경로)"), Choice("lines", "나누지 않기 — 선이 있는 곳만 칸으로")),
           "cells", "선이 없거나 머리글 아래에만 선이 있는 표는 줄 글자로는 빈 칸의 자리가 사라지고, 세로선만 있는 표는 여러 행이 한 행으로 합쳐진다. "
           "자리로 정할 수 없는 표는 줄 글자로 두고 자동 대조가 사람에게 알린다. ‘PDF 표’를 줄 글자로 두면 이 설정은 쓰지 않는다.", legacy="lines"),
    Policy("pdf_model_tables", "확인하지 못한 PDF 표", "PDF", frozenset({"PDF"}), "PDF",
           (Choice("ask", "OCR 모델에 줄과 칸을 묻기 — 글자는 PDF에 저장된 것을 씀(글자 층 파서 경로)"), Choice("leave", "그대로 두기 — 규칙으로 나눈 칸을 쓰고 ‘확인 못 함’으로 셈")),
           "ask", "쪽 그림으로 칸을 확인하지 못했거나 어긋난 표를 연결한 OCR 모델에 보인다. 모델대로 나눈 표가 화면과 더 잘 맞을 때만 바꾸고, 다르기만 하면 결과를 두고 의심점으로 알린다. "
           "모델이 좋아질수록 맞게 고치는 표가 는다. 그런 표마다 모델을 한 번 부르고, 모델을 연결하지 않았으면 묻지 않는다. ‘표 구조’ 헛경보가 많으면 ‘그대로 두기’로 바꾼다.", legacy="leave", source=False),
    Policy("docx_hidden_text", "Word 숨김 글자", "Word", WORD_FORMATS, "Word 문서(DOCX·DOCM·DOC·RTF)",
           (Choice("exclude", "빼기 — 화면·인쇄에 보이는 글만"), Choice("include", "넣기 — 숨김 서식 글자도")),
           "exclude", "숨김 서식 글자는 작성자 메모·이전 문구인 경우가 많고 인쇄본에 없다.", legacy="exclude"),
    Policy("docx_changes", "Word 변경 추적", "Word", WORD_FORMATS, "Word 문서(DOCX·DOCM·DOC·RTF)",
           (Choice("final", "최종본 — 변경을 모두 받아들인 글"), Choice("original", "원본 — 변경 전 글(삽입은 빼고 삭제는 되살림)")),
           "final", "최종본이 결재·배포되는 내용이다. 원본은 무엇이 바뀌었는지 볼 때 다시 파싱해 비교한다.", legacy="final"),
    Policy("docx_comments", "Word 메모(댓글)", "Word", WORD_FORMATS, "Word 문서(DOCX·DOCM·DOC·RTF)",
           (Choice("include", "넣기 — 본문 뒤에 '> 메모 N(작성자):'"), Choice("exclude", "빼기 — 본문만")),
           "include", "메모에 검토 의견·근거가 자주 있다. 이름표로 본문과 구분된다. 붙은 글의 위치는 원본에서 확인한다.", legacy="exclude"),
    Policy("pptx_comments", "슬라이드 댓글", "PowerPoint", SLIDE_FORMATS, "발표 파일(PPTX·PPT)",
           (Choice("include", "넣기 — 슬라이드 내용 끝에 '> 댓글(슬라이드 N, 작성자):'"), Choice("exclude", "빼기 — 슬라이드 화면의 글만")),
           "include", "댓글에 검토 의견·수정 근거가 자주 있다. 이름표로 본문과 구분된다.", legacy="exclude"),
    Policy("xlsx_comments", "셀 메모·댓글", "Excel", WORKBOOKS, "통합문서(XLSX·XLSM·XLS)",
           (Choice("include", "넣기 — 시트 내용 끝에 '> 셀 메모 D3(작성자):'"), Choice("exclude", "빼기 — 칸의 값만")),
           "include", "셀 메모에 재시험 값·판정 근거가 자주 있다. 칸 주소와 이름표로 칸의 값과 구분된다.", legacy="exclude"),
    Policy("pptx_notes", "발표자 메모", "PowerPoint", SLIDE_FORMATS, "발표 파일(PPTX·PPT)",
           (Choice("include", "넣기 — 슬라이드 내용 끝에 '> 발표자 메모(슬라이드 N):'"), Choice("exclude", "빼기 — 슬라이드 화면의 글만")),
           "include", "메모에 검토 의견·근거 수치가 자주 있다. 이름표로 본문과 구분된다.", legacy="include"),
    Policy("html_details", "접힌 상세 영역(<details>)", "HTML", HTML_FORMATS, "웹 문서(HTM·HTML·MHT)",
           (Choice("keep", "넣기 — 펼치면 보이는 글까지"), Choice("drop", "빼기 — 처음 연 화면(요약 줄)만")),
           "keep", "닫힌 상세 영역은 숨긴 글이 아니라 눌러서 펼치는 글이다. 숨긴 요소(display:none·hidden)는 이 설정과 관계없이 뺀다.",
           legacy="keep"),
    Policy("mail_body", "메일 본문(텍스트·HTML 대체 본문)", "메일", frozenset({"EML", "MSG"}), "메일(EML·MSG)",
           (Choice("auto", "자동 — HTML에만 있는 글이 있으면 HTML, 같으면 텍스트"), Choice("html", "HTML 우선 — 메일 프로그램 화면"),
            Choice("plain", "텍스트 우선 — 표 꾸밈 없이")),
           "auto", "메일 프로그램은 HTML 본문을 보여 준다. 두 본문의 글이 같으면 표 꾸밈 없는 텍스트 본문이 깔끔하다. 내지 않은 본문의 글은 "
           "판정 근거(정책으로 뺀 곳)나 의심점으로 알린다.", legacy="plain"),
    Policy("attached_files", "메일 첨부와 ZIP 속 파일", "메일", frozenset({"EML", "MSG", "ZIP"}), "메일(EML·MSG)과 ZIP",
           (Choice("read", "읽기 — 파일마다 별도 문서로 등록해 파싱(ZIP은 한 겹만)"), Choice("list", "목록만 — 이름·크기만 남기기")),
           "read", "내용이 첨부에만 있는 메일이 많다. 첨부는 별도 문서라 원본 보기·대조·검수를 그대로 쓰고, 같은 파일은 한 번만 파싱한다. "
           "읽지 않은 첨부가 있는 메일은 '판정 불가'로 남는다.", legacy="list", source=False),
    Policy("image_description", "그림 설명(모델 생성)", "그림", PICTURE_FORMATS, "그림을 읽는 형식(PDF·Office·이미지)",
           (Choice("diagram", "도식의 연결만 — 흐름도·구성도의 상자 사이를 'A → B'로(범용 비전 모델, 추가 호출 없음)"), Choice("off", "넣지 않음 — 그림 속 글자만"),
            Choice("on", "모두 넣기 — 그림마다 모델이 만든 설명을 결과·검색에(그림마다 한 번 더 호출)")),
           "diagram", "도식은 글자만 옮기면 무엇이 무엇으로 이어지는지 사라진다. 글자를 읽는 호출에서 그려진 연결도 함께 묻고, 양 끝 글자가 읽은 글자에 있는 연결만 "
           "'모델 생성' 표시를 붙여 넣는다. 사진 설명처럼 원본에 없는 글은 검색·근거에 섞이면 가르기 어려워 넣지 않는다.", legacy="off", source=False),
    Policy("office_unseen", "Office 흰 글자(바탕과 같은 색)", "글자", OFFICE_FORMATS, "Office 문서(DOCX·DOCM·DOC·PPTX·PPT·XLSX·XLSM·XLS)",
           (Choice("exclude", "빼기 — 화면에 보이는 글만(경고로 알림)"), Choice("include", "넣기 — 보이지 않는 글도")),
           "exclude", "글자색이 바탕과 같은 글은 원본 화면에서 확인할 수 없는 값이다. 그림·도형 위나 표 스타일이 칠한 칸처럼 바탕을 정할 수 없는 글은 남긴다. "
           "뺀 글은 경고에 남는다.", legacy="include"),
    Policy("symbol_forms", "모양만 다른 같은 뜻 글자(화살표·전각·단위 묶음 등)", "글자", TEXT_RESULT_FORMATS, "글자를 내는 형식",
           (Choice("unify", "통일 — ➔·➡·⇨는 →, ＡＢＣ１２３은 ABC123, ㎖는 mL, 보이지 않는 서식 글자는 빼기"),
            Choice("keep", "원문 글자 그대로")),
           "unify", "결과는 검색·임베딩·답변에 쓰인다. 같은 뜻이 모양 때문에 다른 글자가 되면 같은 낱말로 찾아지지 않는다. "
           "뜻이 다른 기호(☑·☐, ●·○·◎, ✓·✗, ≤·<, →·⇒, ①, ²)는 그대로 두고, 원래 모양은 원본 보기로 확인한다.", legacy="keep"),
)
BY_KEY = {policy.key: policy for policy in POLICIES}


def policies_for(fmt: str) -> list[Policy]:
    return [policy for policy in POLICIES if fmt.upper() in policy.formats]


def chosen(values: dict | None, key: str) -> str:
    """values(실행에 넘긴 옵션)의 그 항목 값. 없거나 고를 수 없는 값이면 추천 기본값."""
    policy = BY_KEY[key]
    value = (values or {}).get(key)
    return value if value in policy.values else policy.default


def check(fmt: str, key: str, value: str) -> str | None:
    """형식·값이 맞지 않으면 사용자에게 보일 문구."""
    policy = BY_KEY[key]
    if fmt.upper() not in policy.formats:
        return f"{policy.label} 옵션은 {policy.where}에만 쓸 수 있습니다."
    if value not in policy.values:
        return f"{key} 값은 {' · '.join(policy.values)} 중 하나여야 합니다."
    return None


def source_dialect(fmt: str, evidence: dict | None) -> dict:
    """그 실행이 쓴 값(없으면 이 목록이 생기기 전 동작)으로 원본 글자를 읽는다."""
    recorded = (evidence or {}).get("policies") or {}
    out = {}
    for policy in policies_for(fmt):
        if policy.source:
            value = recorded.get(policy.key)
            out[policy.key] = value if value in policy.values else (policy.legacy or policy.default)
    return out


class PolicyStore:
    """파싱 설정 화면에서 저장한 기본값. 데이터 초기화(reset)는 settings/를 남긴다."""

    def __init__(self, root: Path, startup: dict | None = None, environ: dict | None = None):
        """startup: 서버 설정(.env)이 이미 읽은 값(xlsx_hidden·image_description). 나머지 항목은 DOCOPS_<항목> 환경변수."""
        self.path = root / "settings" / "parsing.json"
        self.lock = threading.Lock()
        self.startup = dict(startup or {})
        self.environ = {k: v for k, v in (os.environ if environ is None else environ).items() if k.startswith("DOCOPS_")}

    def saved(self) -> dict[str, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {key: value for key, value in data.items() if key in BY_KEY and value in BY_KEY[key].values}

    def _env(self, policy: Policy) -> str | None:
        if policy.key in self.startup:
            value = self.startup[policy.key]
            return value if value in policy.values and value != policy.default else None
        raw = self.environ.get(f"DOCOPS_{policy.key.upper()}", "").strip().lower()
        return raw if raw in policy.values else None

    def current(self) -> dict[str, tuple[str, str]]:
        """항목별 (값, 출처: saved·env·default)."""
        saved = self.saved()
        out = {}
        for policy in POLICIES:
            if policy.key in saved:
                out[policy.key] = (saved[policy.key], "saved")
            elif (env := self._env(policy)) is not None:
                out[policy.key] = (env, "env")
            else:
                out[policy.key] = (policy.default, "default")
        return out

    def update(self, values: dict) -> None:
        """값이 None이면 저장값을 지워 .env·추천 기본값으로 돌린다. 모르는 항목·값은 ValueError."""
        for key, value in values.items():
            if key not in BY_KEY:
                raise ValueError(f"알 수 없는 파싱 설정입니다: {key}")
            if value is not None and value not in BY_KEY[key].values:
                raise ValueError(f"{key} 값은 {' · '.join(BY_KEY[key].values)} 중 하나여야 합니다.")
        with self.lock:
            data = self.saved()
            for key, value in values.items():
                if value is None:
                    data.pop(key, None)
                else:
                    data[key] = value
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)

    def effective(self, fmt: str, explicit: dict | None) -> tuple[dict, dict]:
        """(파서에 넘길 옵션, 이 실행이 쓴 정책 값). 문서별로 고른 값이 먼저다."""
        options = dict(explicit or {})
        current = self.current()
        applied = {}
        for policy in policies_for(fmt):
            value = options.get(policy.key) or current[policy.key][0]
            options[policy.key] = applied[policy.key] = value
        return options, applied

    def listing(self) -> list[dict]:
        current = self.current()
        return [{"key": policy.key, "label": policy.label, "group": policy.group, "formats": sorted(policy.formats),
                 "choices": [{"value": choice.value, "label": choice.label} for choice in policy.choices],
                 "default": policy.default, "reason": policy.reason, "value": current[policy.key][0], "origin": current[policy.key][1],
                 "checked_by_source": policy.source} for policy in POLICIES]
