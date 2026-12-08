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

WORKBOOKS = frozenset({"XLSX", "XLSM"})
PICTURE_FORMATS = frozenset({"PDF", "DOCX", "DOCM", "PPTX", "XLSX", "XLSM", *IMAGE_FORMATS})
HTML_FORMATS = frozenset({"HTM", "HTML", "MHT", "MHTML"})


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
    Policy("xlsx_hidden", "숨긴 행·열", "Excel", WORKBOOKS, "통합문서(XLSX·XLSM)",
           (Choice("exclude", "빼기 — Excel 화면에 보이는 칸만"), Choice("include", "넣기 — 숨긴 칸도 결과에")),
           "exclude", "Excel 화면에 보이는 칸이 사람이 확인한 값이다. 숨긴 칸은 이전 값·계산용 열인 경우가 많다.", legacy="include"),
    Policy("pptx_notes", "발표자 메모", "PowerPoint", frozenset({"PPTX"}), "발표 파일(PPTX)",
           (Choice("include", "넣기 — 슬라이드 내용 끝에 '> 발표자 메모(슬라이드 N):'"), Choice("exclude", "빼기 — 슬라이드 화면의 글만")),
           "include", "메모에 검토 의견·근거 수치가 자주 있다. 이름표로 본문과 구분된다.", legacy="include"),
    Policy("html_details", "접힌 상세 영역(<details>)", "HTML", HTML_FORMATS, "웹 문서(HTM·HTML·MHT)",
           (Choice("keep", "넣기 — 펼치면 보이는 글까지"), Choice("drop", "빼기 — 처음 연 화면(요약 줄)만")),
           "keep", "닫힌 상세 영역은 숨긴 글이 아니라 눌러서 펼치는 글이다. 숨긴 요소(display:none·hidden)는 이 설정과 관계없이 뺀다.",
           legacy="keep"),
    Policy("mail_body", "메일 본문(텍스트·HTML 대체 본문)", "메일", frozenset({"EML"}), "메일(EML)",
           (Choice("auto", "자동 — HTML에만 있는 글이 있으면 HTML, 같으면 텍스트"), Choice("html", "HTML 우선 — 메일 프로그램 화면"),
            Choice("plain", "텍스트 우선 — 표 꾸밈 없이")),
           "auto", "메일 프로그램은 HTML 본문을 보여 준다. 두 본문의 글이 같으면 표 꾸밈 없는 텍스트 본문이 깔끔하다. 내지 않은 본문의 글은 "
           "판정 근거(정책으로 뺀 곳)나 의심점으로 알린다.", legacy="plain"),
    Policy("image_description", "그림 설명(모델 생성)", "그림", PICTURE_FORMATS, "그림을 읽는 형식(PDF·Office·이미지)",
           (Choice("off", "넣지 않음 — 그림 속 글자만"), Choice("on", "넣기 — 모델이 만든 설명을 결과·검색에")),
           "off", "모델이 만든 설명은 원본 글자가 아니라 검색·근거에 섞이면 가르기 어렵다. 그림 속 글자는 OCR 모델로 읽는다.", source=False),
)
BY_KEY = {policy.key: policy for policy in POLICIES}


def policies_for(fmt: str) -> list[Policy]:
    return [policy for policy in POLICIES if fmt.upper() in policy.formats]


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
