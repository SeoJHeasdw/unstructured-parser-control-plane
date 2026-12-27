"""Configuration for the local-only processing service."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path

from app import capacity
from app.docling_models import missing_files
from app.format_readers.signature import DrmSignature, parse_signatures
from app.llm import ModelConnection, load_connections
from app.netenv import normalize_no_proxy

_PROJECT = Path(__file__).resolve().parents[2]


def load_dotenv(path: Path = _PROJECT / ".env") -> None:
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        lines = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value
    normalize_no_proxy()

@dataclass(frozen=True)
class Settings:
    runtime_dir: Path
    docling_artifacts: Path | None = None
    models: tuple[ModelConnection, ...] = ()
    static_dir: Path | None = None
    drm_signatures: tuple[DrmSignature, ...] = ()
    ooxml_prepare: bool = True
    qc_reverify: bool = True
    # 최신 성공 실행을 저장 청크 전략으로 나누는 백그라운드 작업(외부 호출 없음). 끄면 문서마다 '지금 나누기'로만 만든다.
    chunk_index: bool = True
    # 파서를 별도 프로세스에서 돌릴지, 그 프로세스가 진행 없이 버틸 수 있는 시간(분, 0이면 제한 없음).
    isolate_parser: bool = False
    parse_stall_minutes: int = 60
    # 함께 파싱할 문서 수. 파서를 별도 프로세스에서 돌릴 때만 1보다 크게 쓴다(서버 프로세스 안에서는 하나씩).
    parse_workers: int = 1
    waiting_workers: int = 0  # OCR 동시 호출 수에 맞춰 늘릴 수 있는 상한(parse_workers보다 작으면 늘리지 않는다)
    # 같은 그림을 같은 OCR 모델·지시문으로 읽은 결과를 다시 쓸지.
    ocr_reuse: bool = True
    # 작업 도구가 만든 묶음을 콘솔 서버가 이어서 등록·접수할지.
    batch_runner: bool = False
    # 한 ZIP에서 꺼낼 파일 수와 푼 크기의 한도. 넘으면 일부만 풀지 않고 통째로 남긴다(app/contained.py).
    zip_max_files: int = 200
    zip_max_mb: int = 300
    # 파싱 옵션의 기본값(문서마다 다시 파싱할 때 바꿀 수 있다). 숨긴 행·열: exclude·include, 그림 설명: 그림마다 모델이 만든 설명을 결과에 넣을지(False면 파싱 설정의 값).
    xlsx_hidden: str = "exclude"
    image_description: bool = False

    ocr_enabled: bool = True
    # 데이터 표준의 기준 폴더(업무자료·사전·결과). 비우면 데이터 폴더의 standards/files.
    standards_files: Path | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        runtime = Path(os.environ.get("DOCOPS_RUNTIME_DIR", str(_PROJECT / "runtime"))).expanduser().resolve()
        artifacts = os.environ.get("DOCOPS_DOCLING_ARTIFACTS") or os.environ.get("DOCLING_ARTIFACTS_PATH")
        bundled_models = _PROJECT / "offline" / "docling-models"
        default_cache = Path.home() / ".cache" / "docling" / "models"
        if artifacts:
            artifact_path = Path(artifacts).expanduser().resolve()
        else:
            artifact_path = next((path for path in (bundled_models, default_cache) if path.is_dir()), None)
        static = Path(os.environ.get("DOCOPS_STATIC_DIR", str(_PROJECT / "frontend" / "dist"))).expanduser().resolve()
        prepare = os.environ.get("DOCOPS_OOXML_PREPARE", "1").strip().lower() not in ("0", "false", "no", "off")
        stall = os.environ.get("DOCOPS_PARSE_STALL_MINUTES", "").strip()
        zip_files, zip_mb = (os.environ.get(name, "").strip() for name in ("DOCOPS_ZIP_MAX_FILES", "DOCOPS_ZIP_MAX_MB"))
        workers = (os.environ.get("DOCOPS_PARSE_WORKERS"), bool(artifact_path) and not missing_files(artifact_path))
        return cls(runtime_dir=runtime, docling_artifacts=artifact_path, models=load_connections(), static_dir=static if (static / "index.html").is_file() else None,
                   ocr_enabled=os.getenv("DOCOPS_OCR", "1").strip().lower() not in {"0", "false", "no", "off"},
                   drm_signatures=parse_signatures(os.environ.get("DOCOPS_DRM_SIGNATURES")), ooxml_prepare=prepare,
                   qc_reverify=os.environ.get("DOCOPS_QC_REVERIFY", "1").strip().lower() not in ("0", "false", "no", "off"),
                   chunk_index=os.environ.get("DOCOPS_CHUNK_INDEX", "1").strip().lower() not in ("0", "false", "no", "off"),
                   isolate_parser=os.environ.get("DOCOPS_PARSE_ISOLATE", "1").strip().lower() not in ("0", "false", "no", "off"),
                   parse_stall_minutes=int(stall) if stall.isdecimal() else 60, parse_workers=capacity.parse_workers(workers[0], pdf_models=workers[1]),
                   waiting_workers=capacity.waiting_workers(workers[0], pdf_models=workers[1]),
                   ocr_reuse=os.environ.get("DOCOPS_OCR_REUSE", "1").strip().lower() not in ("0", "false", "no", "off"),
                   zip_max_files=int(zip_files) if zip_files.isdecimal() else 200, zip_max_mb=int(zip_mb) if zip_mb.isdecimal() else 300,
                   batch_runner=os.environ.get("DOCOPS_BATCH_RUNNER", "1").strip().lower() not in ("0", "false", "no", "off"),
                   xlsx_hidden="include" if os.environ.get("DOCOPS_XLSX_HIDDEN", "").strip().lower() == "include" else "exclude",
                   image_description=os.environ.get("DOCOPS_IMAGE_DESCRIPTION", "0").strip().lower() in ("1", "true", "yes", "on"),
                   standards_files=Path(os.environ.get("DOCOPS_STANDARDS_ROOT", "").strip() or _PROJECT / "samples" / "standards").expanduser().resolve())

    @property
    def runtime_id(self) -> str:
        """실행기와 작업 도구(MCP)가 같은 저장소의 서버를 찾을 때 비교하는 표식."""
        return runtime_id(self.runtime_dir)

    @property
    def uploads(self) -> Path:
        return self.runtime_dir / "uploads"

    @property
    def results(self) -> Path:
        return self.runtime_dir / "results"

    @property
    def structures(self) -> Path:
        return self.runtime_dir / "structure"

    @property
    def work(self) -> Path:
        return self.runtime_dir / "work"

    @property
    def database(self) -> Path:
        return self.runtime_dir / "documents.sqlite3"


def runtime_id(runtime_dir: Path) -> str:
    return hashlib.sha256(os.fsencode(os.path.normcase(runtime_dir))).hexdigest()
