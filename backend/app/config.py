"""Configuration for the local-only processing service."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path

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
    max_upload_bytes: int = 100 * 1024 * 1024
    max_text_bytes: int = 100 * 1024 * 1024
    max_csv_rows: int = 1_000_000
    max_pending_jobs: int = 64
    docling_artifacts: Path | None = None
    models: tuple[ModelConnection, ...] = ()
    static_dir: Path | None = None
    drm_signatures: tuple[DrmSignature, ...] = ()
    ooxml_prepare: bool = True
    qc_reverify: bool = True
    # 최신 성공 실행을 저장 청크 전략으로 나누는 백그라운드 작업(외부 호출 없음). 끄면 문서마다 '지금 나누기'로만 만든다.
    chunk_index: bool = True
    # 파싱 옵션의 기본값(문서마다 다시 파싱할 때 바꿀 수 있다). 숨긴 행·열: exclude·include, 그림 설명: 모델이 만든 설명을 결과에 넣을지.
    xlsx_hidden: str = "exclude"
    image_description: bool = False

    max_csv_output_bytes: int = 100 * 1024 * 1024
    ocr_enabled: bool = True
    ocr_model_dir: Path | None = None
    standards_share: bool = False
    standards_allow: str = ""
    standards_host: str = "0.0.0.0"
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
        return cls(runtime_dir=runtime, docling_artifacts=artifact_path, models=load_connections(), static_dir=static if (static / "index.html").is_file() else None,
                   ocr_enabled=os.getenv("DOCOPS_OCR", "1").strip().lower() not in {"0", "false", "no", "off"},
                   ocr_model_dir=Path(os.environ["DOCOPS_OCR_MODELS"]).expanduser() if os.getenv("DOCOPS_OCR_MODELS") else None,
                   drm_signatures=parse_signatures(os.environ.get("DOCOPS_DRM_SIGNATURES")), ooxml_prepare=prepare,
                   qc_reverify=os.environ.get("DOCOPS_QC_REVERIFY", "1").strip().lower() not in ("0", "false", "no", "off"),
                   chunk_index=os.environ.get("DOCOPS_CHUNK_INDEX", "1").strip().lower() not in ("0", "false", "no", "off"),
                   xlsx_hidden="include" if os.environ.get("DOCOPS_XLSX_HIDDEN", "").strip().lower() == "include" else "exclude",
                   image_description=os.environ.get("DOCOPS_IMAGE_DESCRIPTION", "0").strip().lower() in ("1", "true", "yes", "on"),
                   standards_share=os.environ.get("DOCOPS_STANDARDS_SHARE", "1").strip().lower() not in ("0", "false", "no", "off"),
                   standards_allow=os.environ.get("DOCOPS_STANDARDS_ALLOW", ""),
                   standards_host=os.environ.get("DOCOPS_STANDARDS_HOST", "").strip() or "0.0.0.0",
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
