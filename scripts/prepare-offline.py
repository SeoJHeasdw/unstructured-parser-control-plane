"""Build and verify a Windows x64 bundle from a checkout or a source ZIP.

--models-only: PDF 모델만 묶는다(offline/docling-pdf-models.zip). huggingface.co에 접속되는 PC에서 만들고,
막힌 PC에서는 setup --models <ZIP>으로 검증해 설치한다. 화면 빌드·휠은 만들지 않는다.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from console import (ROOT, BACKEND, BUILD_STAMP, FRONTEND, OFFLINE, SetupError, content_digest, frontend_ready,
                     locked_versions, offline_pip_env, read_stamp, stamp_frontend)

CORE_PY = ("3.12", "3.13", "3.14", "3.15")
DOCLING_PY = "3.12"
sys.path.insert(0, str(BACKEND))
from app.docling_models import LAYOUT_DIR, TABLE_DIR, missing_files
from app.model_bundle import BundleError, pack


def npm_build(from_cache):
    npm_name = "npm.cmd" if os.name == "nt" else "npm"
    if not shutil.which(npm_name):
        raise SetupError("Node.js / npm is required on the computer building the ZIP.")
    npm = [os.environ.get("ComSpec", "cmd.exe"), "/d", "/c", "npm"] if os.name == "nt" else ["npm"]
    if from_cache:
        if not (FRONTEND / "node_modules" / "vite").is_dir():
            raise SetupError("--from-cache needs the frontend's installed node_modules.")
    else:
        subprocess.run([*npm, "ci", "--no-audit", "--no-fund", "--fetch-retries=1",
                        "--fetch-timeout=15000"], cwd=FRONTEND, check=True, timeout=300)
    subprocess.run([*npm, "run", "build"], cwd=FRONTEND, check=True, timeout=180)
    if not frontend_ready(FRONTEND / "dist"):
        raise SetupError("Frontend build did not produce a complete frontend/dist directory.")
    # setup --offline 은 이 기록이 ZIP 안의 화면 소스와 맞는 빌드만 쓴다.
    stamp_frontend(FRONTEND / "dist")


def pip_download(requirements, target, python_version, caches, from_cache):
    abi = "cp" + python_version.replace(".", "")
    command = [sys.executable, "-m", "pip", "download", "--disable-pip-version-check",
               "--only-binary=:all:", "--no-deps", "--retries", "1", "--timeout", "15",
               "--platform", "win_amd64", "--implementation", "cp", "--abi", abi,
               "--python-version", python_version, "--dest", str(target), "-r", str(requirements)]
    for path in caches:
        if path.is_dir():
            command.extend(["--find-links", str(path)])
    if from_cache:
        command.append("--no-index")
    subprocess.run(command, env=offline_pip_env() if from_cache else None, check=True, timeout=1800)


def write_pins(path, pins):
    path.write_text("".join(f"{name}=={version}\n" for name, version in pins.items()), encoding="utf-8")


def model_source():
    value = os.environ.get("DOCOPS_DOCLING_ARTIFACTS") or os.environ.get("DOCLING_ARTIFACTS_PATH")
    root = Path(value).expanduser() if value else Path.home() / ".cache" / "docling" / "models"
    missing = missing_files(root)
    if missing:
        raise SetupError(f"Docling PDF model files missing in {root}: {', '.join(missing)}. "
                         "Run setup (or docling-tools models download layout tableformer) on a PC that can reach huggingface.co.")
    return root


def models_only():
    """PDF 모델만 담은 ZIP. 가중치와 파일별 SHA-256(manifest.json)이 들어간다."""
    source = model_source()
    try:
        from importlib.metadata import version
        docling = version("docling")
    except Exception:
        docling = None
    OFFLINE.mkdir(exist_ok=True)
    output = OFFLINE / "docling-pdf-models.zip"
    print(f"[1/1] Packing PDF models from {source}", flush=True)
    try:
        manifest = pack(source, output, docling)
    except BundleError as exc:
        raise SetupError(str(exc)) from exc
    print(f"{output} ({output.stat().st_size / 1024**2:.1f} MiB, {len(manifest['files'])} files)")
    print("다음: 이 ZIP을 huggingface.co가 막힌 PC로 옮긴 뒤 그 PC의 프로젝트 폴더에서 "
          "setup.cmd --models <ZIP 경로>  (macOS·Linux·Git Bash: ./setup.sh --models <ZIP 경로>)")


def tree_files(top, suffixes=None):
    for path in sorted(top.rglob("*")):
        hidden = any(part.startswith(".") or part in {"__pycache__", "node_modules"}
                     for part in path.relative_to(top).parts)
        if not hidden and path.is_file() and (suffixes is None or path.suffix.lower() in suffixes):
            yield path


STANDARD_SAMPLES = (
    "실습/01_단어.xlsx", "실습/02_도메인.xlsx", "실습/03_용어.xlsx", "실습/04_용어_신청.xlsx", "실습/05_단어_정제.xlsx",
    "실습/06_원천.xlsx", "실습/07_고장분류.txt", "실습/09_정비인터뷰.md", "실습/10_시험메모.txt",
    "README.md", "사전/1_단어사전.xlsx", "사전/2_용어사전.xlsx", "신청/3_컬럼용어_신청분.xlsx", "신청/3_신청분_기대결과.tsv",
    "업무자료/설비관리/.설명.txt", "업무자료/설비관리/설계/.설명.txt", "업무자료/설비관리/설계/원천/.설명.txt",
    "업무자료/설비관리/설계/원천/4_원천컬럼.xlsx", "업무자료/설비관리/인터뷰/.설명.txt", "업무자료/설비관리/인터뷰/5_업무메모.txt",
    "업무자료/설비관리/정의서/.설명.txt", "업무자료/설비관리/코드/.설명.txt",
)


def source_files():
    fixed = (
        "setup.cmd", "run.cmd", "reset.cmd", "gov_reset.cmd", "setup.sh", "run.sh", "reset.sh", "gov_reset.sh", "opencode-workspace/AGENTS.md", ".env.example", "README.md", "AGENTS.md", ".gitattributes", ".gitignore",
        "backend/main.py", "backend/launch_local.py", "backend/check_local.py", "backend/docops.py", "backend/README.md", "frontend/index.html", "frontend/standards.html",
        "frontend/package.json", "frontend/package-lock.json", "frontend/tsconfig.json",
        "frontend/vite.config.ts", "scripts/console.py", "scripts/source-files.txt", "scripts/prepare-offline.py",
        "scripts/prepare-offline.sh", "samples/GPT_SAMPLE_GENERATION_PROMPT.md", "samples/agent-check/AI 연결 점검.md",
    )
    yield from (ROOT / name for name in fixed)
    yield from sorted(BACKEND.glob("requirements*.txt"))
    yield from tree_files(BACKEND / "app", {".py"})
    yield from tree_files(BACKEND / "tests", {".py"})
    # 화면 소스는 빌드 기록(frontend_sources)과 같은 범위를 통째로 넣는다. 빠지면 고객사 PC에서 빌드 기록과 맞지 않는다.
    yield from tree_files(FRONTEND / "src")
    yield from tree_files(FRONTEND / "dist")
    yield from tree_files(ROOT / "docs", {".md"})
    yield from tree_files(ROOT / "mock-data", {".json"})
    # 데이터 표준 기준 폴더의 합성 표본(.gitignore가 허용한 것만). 그 폴더에 올린 자료·결과는 넣지 않는다.
    yield from (ROOT / "samples" / "standards" / name for name in STANDARD_SAMPLES)
    for phase in (1, 2, 3):
        sample = ROOT / "samples" / "generated" / f"corpus_phase{phase}.zip"
        if sample.is_file():
            yield sample


def build_archive(path, wheelhouses, models):
    prefix = "unstructured-parser-control-plane"
    required = {
        "setup.cmd", "run.cmd", "reset.cmd", "gov_reset.cmd", "gov_reset.sh", "scripts/console.py", "scripts/source-files.txt", "backend/main.py", "backend/requirements.lock.txt",
        "frontend/dist/index.html", "frontend/dist/standards.html", f"frontend/dist/{BUILD_STAMP}", "mock-data/vectordb-example.json",
        "backend/docops.py", "backend/app/agent/diagnostics.py", "opencode-workspace/AGENTS.md", "samples/agent-check/AI 연결 점검.md",
    }
    with ZipFile(path, "w", ZIP_DEFLATED, compresslevel=3) as archive:
        for source in source_files():
            name = source.relative_to(ROOT).as_posix()
            archive.write(source, f"{prefix}/{name}")
        for directory in wheelhouses:
            for wheel in sorted(directory.glob("*.whl")):
                archive.write(wheel, f"{prefix}/offline/{directory.name}/{wheel.name}")
        if models:
            for directory in (LAYOUT_DIR, TABLE_DIR):
                for source in tree_files(models / directory):
                    name = source.relative_to(models).as_posix()
                    archive.write(source, f"{prefix}/offline/docling-models/{name}")
    with ZipFile(path) as archive:
        names = {name.removeprefix(prefix + "/") for name in archive.namelist()}
        missing = required - names
        broken = archive.testzip()
        if missing or broken:
            raise SetupError(f"Bundle validation failed. Missing: {sorted(missing)}. Corrupt entry: {broken}.")
        stamp = read_stamp(FRONTEND / "dist") or {"sources": {}}
        drift = [name for name, digest in stamp["sources"].items()
                 if f"frontend/{name}" not in names or content_digest(archive.read(f"{prefix}/frontend/{name}")) != digest]
        if not stamp["sources"] or drift:
            raise SetupError(f"Bundle validation failed: frontend/dist does not match the bundled frontend sources {drift[:5]}.")


def prepare(args):
    models = model_source() if args.with_docling_models else None
    docling = args.with_docling or args.with_docling_models
    name = "unstructured-parser-control-plane-windows"
    if models:
        name += "-docling-models"
    elif docling:
        name += "-docling"
    output = OFFLINE / f"{name}.zip"
    OFFLINE.mkdir(exist_ok=True)
    print("[1/3] Building the frontend", flush=True)
    npm_build(args.from_cache)

    with tempfile.TemporaryDirectory(prefix=".prepare-", dir=OFFLINE) as temporary:
        temp = Path(temporary)
        print("[2/3] Collecting Windows x64 binary wheels", flush=True)
        core_lock = temp / "core.txt"
        core_pins = locked_versions(BACKEND / "requirements.lock.txt")
        write_pins(core_lock, core_pins)
        core = temp / "wheels"
        for python in CORE_PY:
            pip_download(core_lock, core, python, [OFFLINE / "wheels"], args.from_cache)
        wheelhouses = [core]
        if docling:
            target = temp / "wheels-docling"
            extended_pins = locked_versions(BACKEND / "requirements-docling.lock.txt")
            extended = temp / "docling.txt"
            write_pins(extended, {name: version for name, version in extended_pins.items() if name not in core_pins})
            pip_download(extended, target, DOCLING_PY, [OFFLINE / "wheels-docling"], args.from_cache)
            wheelhouses.append(target)

        print("[3/3] Writing and checking the ZIP", flush=True)
        archive = temp / output.name
        build_archive(archive, wheelhouses, models)
        for folder in wheelhouses:
            cached = OFFLINE / folder.name
            cached.mkdir(exist_ok=True)
            for wheel in folder.glob("*.whl"):
                if not (cached / wheel.name).is_file():
                    shutil.copy2(wheel, cached / wheel.name)
        archive.replace(output)
    print(f"{output.relative_to(ROOT)} ({output.stat().st_size / 1024**2:.1f} MiB)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--with-docling", action="store_true", help="Include Python 3.12 wheels for PDF/Office parsing")
    parser.add_argument("--with-docling-models", action="store_true", help="Include Docling wheels and the local PDF model files")
    parser.add_argument("--from-cache", action="store_true", help="Build with installed node_modules and existing offline wheel directories")
    parser.add_argument("--models-only", action="store_true",
                        help="Pack only the local PDF model files into offline/docling-pdf-models.zip (for PCs that cannot reach huggingface.co)")
    try:
        args = parser.parse_args()
        if args.models_only:
            models_only()
        else:
            prepare(args)
    except (SetupError, OSError, subprocess.SubprocessError) as exc:
        print(f"[error] Packaging failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
