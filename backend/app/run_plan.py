"""처리 한 번의 조건: 접수할 때 옵션을 형식에 대해 검증하고 파싱 설정을 해석해 실행에 묶는다(RunPlan).
그 실행의 판정 근거로 원본 글자를 다시 읽을 조건(source_dialect)도 여기서 정한다. 콘솔 서비스와 콘솔 밖 소비자가 같이 쓴다."""
from __future__ import annotations

from dataclasses import dataclass

from app import parse_policy
from app.formats import TEXT_FORMATS
from app.textnorm import display_name


class OptionError(ValueError):
    """형식에 맞지 않거나 모르는 처리 옵션(사용자에게 보일 문구)."""


@dataclass(frozen=True)
class RunPlan:
    """접수할 때 한 번 정한 실행 조건. 대기하는 동안 파싱 설정을 바꿔도 이 실행은 접수한 때의 값으로 파싱한다.
    explicit: 사용자가 이 문서에 고른 값(실행의 options), options: 파서에 넘길 값, policies: 이 실행이 쓰는 파싱 설정(evidence.policies)."""
    explicit: dict | None
    options: dict
    policies: dict


def file_name(filename: str) -> str:
    """받은 파일 이름에서 폴더와 제어 글자를 걷은 표시 이름. 형식은 이 이름의 확장자다(formats.extension_of)."""
    name = filename.replace("\\", "/").split("/")[-1]
    return display_name("".join(c for c in name if ord(c) >= 32 and ord(c) != 127)).strip()


def policy_store(settings) -> parse_policy.PolicyStore:
    """콘솔 서비스와 같은 순서(화면 저장값 > .env > 추천 기본값)로 파싱 설정을 읽는다. 서버 설정이 이미 읽은 두 값은 그대로 넘긴다."""
    return parse_policy.PolicyStore(settings.runtime_dir, {
        "xlsx_hidden": settings.xlsx_hidden, **({"image_description": "on"} if settings.image_description else {})})


def check_options(fmt: str, options: dict) -> None:
    """형식에 맞지 않거나 모르는 파싱 옵션은 접수하지 않는다(조용히 무시하면 사용자가 바꾼 줄 안다)."""
    for key, value in options.items():
        if key in ("encoding", "csv_delimiter"):
            if fmt not in TEXT_FORMATS:
                raise OptionError("구분자·인코딩 지정은 텍스트·CSV 문서에만 쓸 수 있습니다.")
            if key == "csv_delimiter" and fmt != "CSV":
                raise OptionError("구분자 지정은 CSV 문서에만 쓸 수 있습니다.")
        elif key in parse_policy.BY_KEY:
            problem = parse_policy.check(fmt, key, value)
            if problem:
                raise OptionError(problem)
        else:
            raise OptionError(f"알 수 없는 파싱 옵션입니다: {key}")


def options_for(fmt: str, options: dict | None) -> dict:
    """여러 형식에 한꺼번에 주는 옵션(묶음 처리)에서 이 형식에 쓰는 것만. 모르는 항목·값은 OptionError(조용히 넘기지 않는다)."""
    out = {}
    for key, value in (options or {}).items():
        if key in parse_policy.BY_KEY:
            policy = parse_policy.BY_KEY[key]
            if value not in policy.values:
                raise OptionError(f"{key} 값은 {' · '.join(policy.values)} 중 하나여야 합니다.")
            if fmt in policy.formats:
                out[key] = value
        elif key in ("encoding", "csv_delimiter"):
            if fmt == "CSV" or (key == "encoding" and fmt in TEXT_FORMATS):
                out[key] = value
        else:
            raise OptionError(f"알 수 없는 파싱 옵션입니다: {key}")
    return out


def resolve(fmt: str, options: dict | None, store: parse_policy.PolicyStore) -> RunPlan:
    """문서별로 고른 값 > 파싱 설정 화면 저장값 > .env > 추천 기본값. 형식에 맞지 않는 옵션은 OptionError."""
    explicit = {key: value for key, value in (options or {}).items() if value not in (None, "")}
    check_options(fmt, explicit)
    resolved, applied = store.effective(fmt, explicit)
    return RunPlan(explicit or None, resolved, applied)


def source_dialect(fmt: str, evidence: dict | None) -> dict | None:
    """그 실행을 만든 조건(인코딩·구분자·숨긴 칸·파싱 설정)대로 원본 글자를 읽을 조건."""
    evidence = evidence or {}
    dialect: dict = {"encoding": evidence.get("encoding"), "delimiter": evidence.get("delimiter")} if evidence.get("encoding") else {}
    if fmt in parse_policy.WORKBOOKS:
        # 숨긴 행·열 정책이 생기기 전 실행은 숨긴 칸까지 결과에 넣었다(include).
        dialect["hidden"] = evidence.get("hidden") or "include"
    policies = parse_policy.source_dialect(fmt, evidence)
    if fmt == "PDF" and "tables" not in evidence:
        policies["pdf_tables"] = "lines"  # 표를 칸으로 읽지 않은 실행(Docling 모델 경로 포함)은 원본도 줄 글자로 대조한다
    if policies:
        dialect["policies"] = policies
    if fmt == "PDF" and evidence.get("model_tables"):
        dialect["model_tables"] = evidence["model_tables"]
    if fmt == "PDF" and evidence.get("reading"):
        dialect["reading"] = evidence["reading"]
    return dialect or None


def basis(fmt: str, run_id: str | None, evidence: dict | None) -> dict:
    """원본 글자를 어떤 조건으로 읽었는지(화면·작업 도구가 보인다). run_id가 없으면 문서 기본 보기(추천 기본값).
    legacy: 그 실행에 기록이 없어 그 항목이 생기기 전 동작으로 읽은 파싱 설정."""
    if run_id is None:
        return {"run_id": None, "policies": {policy.key: policy.default for policy in parse_policy.policies_for(fmt) if policy.source}, "legacy": []}
    dialect = source_dialect(fmt, evidence) or {}
    recorded = (evidence or {}).get("policies") or {}
    policies = dialect.get("policies") or {}
    out = {"run_id": run_id, "policies": policies,
           "legacy": sorted(key for key in policies if recorded.get(key) not in parse_policy.BY_KEY[key].values)}
    out.update({key: dialect[key] for key in ("encoding", "delimiter", "hidden") if dialect.get(key)})
    return out
