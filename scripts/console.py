"""비정형 관리 콘솔 설치(setup)·실행(run)·초기화(reset).

setup·run·reset·gov_reset은 Windows에서 .cmd, macOS·Linux·Git Bash에서 .sh로 실행한다. 래퍼는 Python을 찾아 이 파일을 부른다.

setup  backend/.venv, Python 패키지, 화면 빌드, .env, 자체 점검. 네트워크를 쓴다(--offline이면 묶음 안의 파일만).
       기본은 Docling(PDF·Office 파싱)까지 넣는 전체 모드(Python 3.12). --lite는 Docling 없이 TXT·CSV·MD·LOG만(3.12~3.15).
       PDF 모델(레이아웃·표)은 기본으로 받지 않는다(없으면 PDF는 글자 층만 읽는다). 받으려면 --fetch-models(huggingface.co),
       막힌 PC는 다른 PC에서 만든 모델 ZIP을 --models <ZIP 또는 폴더>로 넣는다.
       끝나면 backend/.venv/docops-setup.json에 모드와 설치 기준(잠금 파일 지문)을 남기고,
       설치되지 않은 것(주의)과 일부러 넣지 않은 것(안내)을 마지막 요약에 다시 보여 준다.
       화면을 빌드하면 frontend/dist/docops-build.json에 그 빌드를 만든 화면 소스의 파일별 지문을 남긴다.
       기록이 없거나 지금 소스와 다른 빌드는 다시 빌드한다.
       소스 폴더에 이번 버전에 없는 낡은 파일(덮어쓰기 복사로 남은 것)이 있으면 마지막 요약에 알린다. 지우지는 않는다.
run    그 기록들과 지금 코드가 맞는지만 확인하고 서버를 띄운다. 설치하지 않고 네트워크도 쓰지 않는다.
       같은 망의 다른 PC도 이 PC의 IP로 접속해 콘솔 전체를 똑같이 쓴다(launch_local.py).
manifest  (개발자용) 소스 폴더의 파일 목록(scripts/source-files.txt)을 git 기준으로 다시 쓴다. 파일을 더하거나 지우면 실행한다.
reset  데이터 폴더의 문서·파싱 결과·검수 요청·에이전트 작업 이력을 지운다(RESET_ITEMS). 콘솔이 꺼져 있어야 하고,
       지울 목록을 보여 준 뒤 yes 를 받아야 지운다. 설치, .env, 모델 연결 설정(settings/), 원래 문서 폴더는 남긴다.

gov-reset  일반 사전 한 종류의 승인본을 비운다. 설치된 가상환경에서 표준 저장소를 불러온다.

설치 전 진입점은 Python 3.9 이상과 표준 라이브러리만 쓴다.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
OFFLINE = ROOT / "offline"
VENV = BACKEND / ".venv"
STATE = VENV / "docops-setup.json"
BASE_LOCK = BACKEND / "requirements.lock.txt"
FULL_LOCK = BACKEND / "requirements-docling.lock.txt"
FULL_PY = ("3.12",)
LITE_PY = ("3.12", "3.13", "3.14", "3.15")
STATE_VERSION = 1
WINDOWS = os.name == "nt"
SETUP_CMD = "setup.cmd" if WINDOWS else "./setup.sh"
PYTHON_INSTALL = ("winget install --exact --id Python.Python.3.12 --architecture x64" if WINDOWS
                  else "Python 3.12 설치 (macOS 예: brew install python@3.12)")
NODE_INSTALL = "winget install --exact --id OpenJS.NodeJS.LTS" if WINDOWS else "Node.js 22 LTS 설치"
# 화면 빌드 결과(frontend/dist)를 바꾸는 입력(과 src 아래 전부). 바뀌면 run이 setup을 다시 하라고 알린다.
FRONTEND_INPUTS = ("package.json", "package-lock.json", "index.html", "standards.html", "vite.config.ts", "tsconfig.json")
# frontend/dist 안의 빌드 기록. 오프라인 ZIP에도 들어간다(숨김 파일이면 ZIP에서 빠지므로 점으로 시작하지 않는다).
BUILD_STAMP = "docops-build.json"
CONSOLE_PORTS = range(8000, 8020)
RUNTIME_HEADER = "x-docops-runtime"
PROBE = """\
import importlib.metadata
import json
import sys
import fastapi, pydantic_core, python_multipart, uvicorn

for name, version in json.loads(sys.argv[1]).items():
    if importlib.metadata.version(name) != version:
        raise SystemExit(f"Expected {name}=={version}.")
"""


class SetupError(Exception):
    pass


def say(message, prefix="setup"):
    print(f"[{prefix}] {message}", flush=True)


def run(command, *, cwd=ROOT, env=None, timeout=None):
    subprocess.run([str(part) for part in command], cwd=cwd, env=env, timeout=timeout, check=True)


# ---------------------------------------------------------------- 잠금 파일과 지문

def lock_entries(requirements):
    """평평한 잠금 파일의 (이름, 버전, Windows 전용 여부). `-r` 포함 파일도 읽는다."""
    entries = []
    for line_number, line in enumerate(requirements.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("-r "):
            entries.extend(lock_entries(requirements.parent / line[3:].strip()))
            continue
        match = re.fullmatch(r'([\w.-]+)==([^\s;]+)(\s*;\s*sys_platform\s*==\s*"win32")?', line)
        if not match:
            raise SetupError(f"Unsupported lock entry: {requirements.name}:{line_number}")
        entries.append((match.group(1), match.group(2), bool(match.group(3))))
    return entries


def locked_versions(requirements):
    """Windows 전용 항목까지 모든 고정 버전(오프라인 묶음 만들기용)."""
    return {name: version for name, version, _ in lock_entries(requirements)}


def installed_pins(requirements):
    """이 운영체제에 실제로 설치되는 고정 버전."""
    return {name: version for name, version, windows_only in lock_entries(requirements) if WINDOWS or not windows_only}


def _normalized(data):
    # 줄바꿈만 다른 사본(Git autocrlf, ZIP)은 같은 것으로 본다.
    return data.replace(b"\r\n", b"\n")


def _digest(paths):
    digest = hashlib.sha256()
    for name, path in paths:
        digest.update(name.encode("utf-8") + b"\0")
        if path.is_file():
            digest.update(_normalized(path.read_bytes()))
        digest.update(b"\0")
    return digest.hexdigest()


def content_digest(data):
    return hashlib.sha256(_normalized(data)).hexdigest()


def lock_hash(full):
    locks = [FULL_LOCK, BASE_LOCK] if full else [BASE_LOCK]
    return _digest((path.name, path) for path in locks)


def frontend_sources():
    """화면 빌드에 들어가는 소스 {frontend 기준 상대 경로: 경로}: 설정 파일과 src 아래 전부(숨김 제외)."""
    files = {name: FRONTEND / name for name in FRONTEND_INPUTS if (FRONTEND / name).is_file()}
    source = FRONTEND / "src"
    if source.is_dir():
        for path in source.rglob("*"):
            relative = path.relative_to(FRONTEND).as_posix()
            if path.is_file() and not any(part.startswith(".") for part in relative.split("/")):
                files[relative] = path
    return dict(sorted(files.items()))


def stamp_frontend(dist):
    """빌드 직후 그 빌드를 만든 소스의 파일별 지문과 시각을 dist에 남긴다."""
    sources = {name: content_digest(path.read_bytes()) for name, path in frontend_sources().items()}
    stamp = {"version": 1, "built_at": datetime.now().astimezone().isoformat(timespec="seconds"), "sources": sources}
    (dist / BUILD_STAMP).write_text(json.dumps(stamp, ensure_ascii=False, indent=1), encoding="utf-8")


def read_stamp(dist):
    try:
        stamp = json.loads((dist / BUILD_STAMP).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(stamp, dict) or not isinstance(stamp.get("sources"), dict) or not stamp["sources"]:
        return None
    return stamp


def frontend_drift(dist):
    """빌드 기록과 내용이 다르거나 없어진 화면 소스 목록. 기록이 없으면 None.

    기록이 없는 빌드는 어느 코드로 만들었는지 알 수 없다(이전 실행기나 직접 npm run build로 만든 것).
    기록에 없는 새 파일은 세지 않는다. 같은 폴더에 새 코드를 덮어쓰면 옛 파일이 남는데, 그 때문에 맞는 빌드를 거부하면 안 된다.
    새 파일이 빌드에 들어가려면 다른 소스가 그 파일을 불러야 하고, 그 소스가 바뀌므로 여기서 잡힌다.
    """
    stamp = read_stamp(dist)
    if stamp is None:
        return None
    current = frontend_sources()
    return [name for name, digest in stamp["sources"].items()
            if name not in current or content_digest(current[name].read_bytes()) != digest]


def stale_reason(drift):
    if drift is None:
        return ("frontend/dist 를 어느 코드로 만들었는지 기록이 없습니다"
                "(이전 실행기나 직접 npm run build 로 만든 빌드). 그대로 쓰면 옛 화면이 뜰 수 있습니다.")
    return f"frontend/dist 가 지금 화면 코드로 만든 빌드가 아닙니다(달라진 소스: {changed_files(drift)})."


def changed_files(drift):
    return ", ".join(drift[:3]) + (f" 외 {len(drift) - 3}개" if len(drift) > 3 else "")


def read_state():
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) and state.get("version") == STATE_VERSION else {}


def write_state(state):
    STATE.write_text(json.dumps({"version": STATE_VERSION, **state}, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- Python

def venv_python():
    return VENV / ("Scripts/python.exe" if WINDOWS else "bin/python")


def interpreter_info(python):
    """("3.12", "win-amd64") 같은 (버전, 플랫폼). 실행할 수 없으면 None."""
    code = "import sys, sysconfig; print('%d.%d' % sys.version_info[:2]); print(sysconfig.get_platform())"
    try:
        result = subprocess.run([str(python), "-c", code], capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = result.stdout.split()
    return (lines[0], lines[1]) if result.returncode == 0 and len(lines) == 2 else None


def usable(info, versions):
    # Windows 휠은 win_amd64만 고정해 두었다.
    return info is not None and info[0] in versions and (not WINDOWS or info[1] == "win-amd64")


def find_python(versions):
    """가상환경을 만들 Python. 지금 Python이 맞으면 그대로 쓰고, 아니면 py -3.12(Windows)나 python3.12를 찾는다."""
    if usable(("%d.%d" % sys.version_info[:2], sysconfig.get_platform()), versions):
        return Path(sys.executable)
    for version in versions:
        for command in ([["py", f"-{version}"]] if WINDOWS else []) + [[f"python{version}"]]:
            if not shutil.which(command[0]):
                continue
            try:
                result = subprocess.run([*command, "-c", "import sys; print(sys.executable)"],
                                        capture_output=True, text=True, timeout=60, check=False)
            except (OSError, subprocess.SubprocessError):
                continue
            path = result.stdout.strip()
            if result.returncode == 0 and path and usable(interpreter_info(path), versions):
                return Path(path)
    return None


def packages_ready(python, requirements):
    command = [str(python), "-c", PROBE, json.dumps(installed_pins(requirements))]
    return subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False).returncode == 0


def offline_pip_env():
    # Ignore configured find-links URLs as well as package indexes.
    return {key: value for key, value in os.environ.items() if not key.upper().startswith("PIP_")} | {
        "PIP_CONFIG_FILE": os.devnull,
    }


def ensure_python(full, offline):
    versions = FULL_PY if full else LITE_PY
    requirements = FULL_LOCK if full else BASE_LOCK
    python = venv_python()
    if python.is_file():
        info = interpreter_info(python)
        if not usable(info, versions):
            found = info[0] if info else "알 수 없음"
            if full and info and info[0] in LITE_PY:
                raise SetupError(f"backend/.venv 는 Python {found} 입니다. Docling에는 Python 3.12가 필요합니다.\n"
                                 f"  backend/.venv 이름을 바꾸고(예: .venv-py{found.replace('.', '')}) {SETUP_CMD} 를 다시 실행하세요.\n"
                                 f"  Docling 없이 쓰려면: {SETUP_CMD} --lite")
            raise SetupError(f"backend/.venv 를 쓸 수 없습니다(Python {found}). 이름을 바꾸고 {SETUP_CMD} 를 다시 실행하세요.")
        if packages_ready(python, requirements):
            say("Python 패키지: 이미 준비됨")
            return python

    wheel_dirs = [OFFLINE / "wheels"] + ([OFFLINE / "wheels-docling"] if full else [])
    have_wheels = all(any(directory.glob("*.whl")) for directory in wheel_dirs)
    if offline and not have_wheels:
        if full and any((OFFLINE / "wheels").glob("*.whl")):
            raise SetupError(f"이 묶음에는 Docling 휠이 없습니다. {SETUP_CMD} --offline --lite 로 설치하거나, "
                             "PDF·Office 파싱이 필요하면 -docling 묶음을 쓰세요.")
        raise SetupError("오프라인 설치용 휠(offline/wheels)이 없습니다. 준비된 Windows ZIP인지 확인하세요.")

    created = False
    if not python.is_file():
        base = find_python(versions)
        if base is None:
            if full:
                raise SetupError(f"Docling(PDF·Office 파싱)에는 Python 3.12가 필요합니다.\n  {PYTHON_INSTALL}\n"
                                 f"  설치 후 새 터미널에서 다시 실행하세요. Docling 없이 쓰려면: {SETUP_CMD} --lite")
            raise SetupError(f"Python 3.12~3.15가 필요합니다.\n  {PYTHON_INSTALL}\n  설치 후 새 터미널에서 다시 실행하세요.")
        say(f"가상환경 만드는 중: backend/.venv (Python {interpreter_info(base)[0]})")
        try:
            run([base, "-m", "venv", VENV], timeout=180)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            shutil.rmtree(VENV, ignore_errors=True)  # 이번에 만들다 만 폴더만 지운다.
            raise SetupError("가상환경을 만들지 못했습니다. Debian·Ubuntu라면 python3.12-venv 패키지가 필요합니다.") from exc
        created = True

    pip = [python, "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:",
           "--retries", "1", "--timeout", "15", "-r", requirements]
    if have_wheels:
        say("Python 패키지 설치 중 (묶음 안의 휠, 오프라인)")
        pip.append("--no-index")
        for directory in wheel_dirs:
            pip.extend(["--find-links", directory])
    else:
        say("Python 패키지 설치 중" + (" (Docling 포함이라 처음에는 몇 분 걸립니다)" if full else ""))
        for directory in wheel_dirs:
            if directory.is_dir():
                pip.extend(["--find-links", directory])
    try:
        run(pip, env=offline_pip_env() if have_wheels else None, timeout=1800 if full else 300)
        run([python, "-m", "pip", "check"], timeout=120)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        hint = "" if have_wheels else " 사내 인증서 문제면 PIP_CERT, 사내 미러는 PIP_INDEX_URL 을 설정하세요."
        raise SetupError("Python 패키지 설치에 실패했습니다. 위 pip 메시지를 확인하고 다시 실행하세요"
                         f"(이미 받은 패키지는 남아 이어서 설치합니다).{hint}") from exc
    if not packages_ready(python, requirements):
        raise SetupError("설치한 패키지를 불러오지 못했습니다. Python 종류(64비트)와 패키지 버전을 확인하세요.")
    if created:
        say("가상환경 준비 완료")
    return python


# ---------------------------------------------------------------- 화면(frontend)

def frontend_ready(path, page="index.html"):
    index = path / page
    if not index.is_file():
        return False
    assets = re.findall(r"""(?:src|href)=["']/assets/([^'"]+)["']""", index.read_text(encoding="utf-8"))
    return bool(assets) and all((path / "assets" / asset).is_file() for asset in assets)


def npm_command():
    if WINDOWS:
        return [os.environ.get("ComSpec", "cmd.exe"), "/d", "/c", "npm"] if shutil.which("npm.cmd") else None
    return ["npm"] if shutil.which("npm") else None


def ensure_frontend(offline):
    """frontend/dist를 지금 화면 소스로 만든 빌드로 맞춘다. 빌드 기록이 지금 소스와 같을 때만 다시 빌드하지 않는다."""
    custom = os.environ.get("DOCOPS_STATIC_DIR")
    if custom:
        if not frontend_ready(Path(custom).resolve()):
            raise SetupError("DOCOPS_STATIC_DIR 에 완성된 화면 빌드가 없습니다.")
        say("화면: DOCOPS_STATIC_DIR 사용")
        return
    dist = FRONTEND / "dist"
    present = frontend_ready(dist)
    drift = frontend_drift(dist) if present else None
    if present and drift == []:
        say("화면: 이미 준비됨 (지금 코드로 만든 빌드)")
        return
    stale = stale_reason(drift) if present else None
    if offline:
        raise SetupError(f"{stale}\n  --offline 은 ZIP 안의 화면 빌드만 씁니다. 같은 코드로 만든 Windows ZIP을 쓰세요." if stale
                         else "화면 빌드(frontend/dist)가 없습니다. 준비된 Windows ZIP을 쓰세요.")
    npm = npm_command()
    if npm is None:
        raise SetupError((f"{stale}\n" if stale else "")
                         + f"화면을 빌드하려면 Node.js(20.19 이상 또는 22.12 이상)가 필요합니다.\n  {NODE_INSTALL}\n"
                         "  설치 후 새 터미널에서 다시 실행하세요. 인터넷이 없는 PC는 이 코드로 만든 Windows ZIP을 씁니다.")
    if stale:
        say(f"화면: {stale} 다시 빌드합니다.")
    say("화면 빌드 중 (npm ci → npm run build)")
    try:
        run([*npm, "ci", "--prefer-offline", "--no-audit", "--no-fund", "--fetch-retries=1", "--fetch-timeout=15000"],
            cwd=FRONTEND, timeout=600)
        run([*npm, "run", "build"], cwd=FRONTEND, timeout=300)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise SetupError("화면 빌드에 실패했습니다. 위 npm 메시지를 확인하세요. 인증서 오류(UNABLE_TO_VERIFY_LEAF_SIGNATURE)면 "
                         "NODE_EXTRA_CA_CERTS=<사내 루트 CA 파일>, 사내 미러는 npm_config_registry 를 설정하세요.\n"
                         "  EBUSY·EPERM(파일 잠금)이면: 남은 node 프로세스를 끝내고(Windows: taskkill /F /IM node.exe), "
                         "탐색기·에디터에서 frontend 폴더를 닫고, 백신 실시간 검사에서 이 폴더를 빼 보세요. "
                         "그 뒤 frontend 의 node_modules 를 지우고 다시 실행하세요.") from exc
    if not frontend_ready(dist):
        raise SetupError("화면 빌드 결과(frontend/dist)가 완전하지 않습니다.")
    stamp_frontend(dist)


# ---------------------------------------------------------------- 낡은 소스 파일

# 덮어쓰기 복사는 새 버전에서 지워진 파일을 지우지 못한다. 이 폴더 안에서 목록에 없는 파일을 낡은 것으로 본다.
SOURCE_DIRS = ("frontend/src", "backend/app", "backend/tests")
SOURCE_LIST = "scripts/source-files.txt"
JUNK_NAMES = ("Thumbs.db", "desktop.ini")


def is_source_file(relative):
    parts = relative.split("/")
    return (not any(part.startswith(".") or part == "__pycache__" for part in parts)
            and parts[-1] not in JUNK_NAMES and not parts[-1].endswith(".pyc"))


def tracked_sources():
    """git이 아는(추가했지만 아직 커밋 전인 것 포함) 소스 폴더의 파일. 개발 PC에서만 쓴다."""
    command = ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *SOURCE_DIRS]
    output = subprocess.run(command, cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    return sorted(name for name in output.split("\0") if name and is_source_file(name) and (ROOT / name).is_file())


def listed_sources():
    """소스 파일 목록. 목록 파일이 없으면 None."""
    try:
        lines = (ROOT / SOURCE_LIST).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None
    return {line.strip() for line in lines if line.strip()}


def stale_sources():
    """소스 폴더에 있지만 이번 버전 목록에 없는 파일. 목록 파일이 없으면 None."""
    listed = listed_sources()
    if listed is None:
        return None
    found = []
    for folder in SOURCE_DIRS:
        top = ROOT / folder
        for path in top.rglob("*") if top.is_dir() else ():
            relative = path.relative_to(ROOT).as_posix()
            if path.is_file() and is_source_file(relative) and relative not in listed:
                found.append(relative)
    return sorted(found)


def stale_notice(stale):
    sep = "\\" if WINDOWS else "/"
    shown = ", ".join(name.replace("/", sep) for name in stale[:5]) + (f" 외 {len(stale) - 5}개" if len(stale) > 5 else "")
    folders = ", ".join(name.replace("/", sep) for name in SOURCE_DIRS)
    return [f"[주의] 이번 버전에 없는 낡은 소스 파일이 {len(stale)}개 남아 있습니다(덮어쓰기 복사로 지워진 파일이 남은 것): {shown}",
            "       화면 빌드는 이 파일을 쓰지 않지만, 코드 판별 번호(build_id)와 시험에 섞일 수 있습니다.",
            f"       해결: 이 파일을 지우거나 {folders} 를 비우고 새 ZIP에서 다시 복사하세요. runtime, .env, backend{sep}.venv 는 건드리지 마세요."]


def manifest(args):
    names = tracked_sources()
    with (ROOT / SOURCE_LIST).open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("".join(f"{name}\n" for name in names))
    say(f"{SOURCE_LIST}: {len(names)}개 파일", "manifest")
    return 0


# ---------------------------------------------------------------- setup

def dotenv_value(key):
    """루트 .env의 값(app.config.load_dotenv와 같은 규칙). 환경변수가 우선한다."""
    if os.environ.get(key):
        return os.environ[key]
    try:
        lines = (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = (part.strip() for part in line.split("=", 1))
        if name == key:
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            return value or None
    return None


def runtime_folder():
    """콘솔 서버가 쓰는 데이터 폴더. 상대 경로는 서버처럼 backend 폴더 기준이다(launch_local.py가 backend에서 돈다)."""
    value = dotenv_value("DOCOPS_RUNTIME_DIR")
    return (BACKEND / Path(value).expanduser()).resolve() if value else ROOT / "runtime"


def try_lock(handle):
    """app/filelock.py와 같은 방식. 다른 프로세스가 잡고 있으면 OSError."""
    handle.seek(0)
    if WINDOWS:
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def unlock(handle):
    handle.seek(0)
    if WINDOWS:
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def lock_held(path):
    """다른 프로세스가 이 잠금 파일을 잡고 있는지."""
    if not path.is_file():
        return False
    try:
        with path.open("a+") as handle:
            try_lock(handle)
            unlock(handle)
    except OSError:
        return True
    return False


def data_folder_in_use():
    """콘솔 서버가 데이터 폴더의 server.lock을 잡고 있으면 그 폴더. 포트와 상관없이 알 수 있다."""
    folder = runtime_folder()
    return folder if lock_held(folder / "server.lock") else None


def running_console():
    """기본 포트 범위에서 응답하는 콘솔의 포트(다른 데이터 폴더를 쓰는 콘솔도 찾는다)."""
    def probe(port):
        conn = HTTPConnection("127.0.0.1", port, timeout=0.3)
        try:
            conn.request("GET", "/api/health")
            with conn.getresponse() as response:
                return port if response.getheader(RUNTIME_HEADER) else None
        except (OSError, HTTPException):
            return None
        finally:
            conn.close()
    with ThreadPoolExecutor(len(CONSOLE_PORTS)) as pool:
        return next((port for port in pool.map(probe, CONSOLE_PORTS) if port), None)


def model_bundle(value, full):
    """--models 값 확인. 설치는 가상환경의 check_local.py가 한다(그쪽이 콘솔과 같은 규칙으로 모델 폴더를 정한다)."""
    if value is None:
        return None
    if not full:
        raise SetupError("--models 는 PDF 모델용이라 전체 모드에서만 씁니다(--lite 와 함께 쓸 수 없음).")
    path = Path(value).expanduser().resolve()  # check_local.py는 backend 폴더에서 돈다.
    if not path.exists():
        raise SetupError(f"--models 로 지정한 ZIP이나 폴더가 없습니다: {path}")
    return path


def setup(args):
    full = not args.lite
    bundle = model_bundle(args.models, full)  # 오래 걸리는 설치 전에 경로부터 확인한다.
    if args.fetch_models and (not full or bundle is not None or args.offline):
        raise SetupError("--fetch-models 는 전체 모드에서 인터넷으로 받을 때만 씁니다(--lite·--offline·--models 와 함께 쓸 수 없음).")
    say("모드: " + ("전체 (Docling: PDF·DOCX·DOCM·PPTX·XLSX·XLSM·HTM·MHT 파싱 포함)" if full else "lite (Docling 없음: TXT·CSV·MD·LOG만)"))
    # 실행 중에 패키지를 바꾸면 Windows에서는 파일 잠금으로 설치가 중간에 깨진다.
    folder, port = data_folder_in_use(), running_console()
    if folder or port:
        where = f"http://127.0.0.1:{port}/" if port else f"데이터 폴더 {folder}"
        raise SetupError(f"콘솔이 실행 중입니다({where}). 실행 창에서 Ctrl+C로 끈 뒤 다시 실행하세요.")
    stale = stale_sources() or []
    say("1/3 Python 환경")
    python = ensure_python(full, args.offline)
    say("2/3 화면")
    ensure_frontend(args.offline)
    env_file, example = ROOT / ".env", ROOT / ".env.example"
    if not env_file.exists() and example.is_file():
        shutil.copyfile(example, env_file)
        say(".env 를 .env.example 에서 만들었습니다. 모델 주소는 화면의 설정 › 모델 연결에서 넣어도 됩니다.")
    run([python, "docops.py", "init-workspace", ROOT / "OpenCode"], cwd=BACKEND, timeout=60)
    say("3/3 " + ("PDF 모델 확인과 자체 점검" if full else "자체 점검"))
    with tempfile.TemporaryDirectory() as temp:
        report = Path(temp) / "check.json"
        check = [python, "check_local.py", "--report", report]
        if full:
            check += ["--docling"] + (["--models-from", bundle] if bundle else ["--fetch-models"] if args.fetch_models else [])
        try:
            run(check, cwd=BACKEND, timeout=3600)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise SetupError("자체 점검에 실패했습니다. 위 메시지를 확인하세요.") from exc
        try:
            warnings = json.loads(report.read_text(encoding="utf-8")).get("warnings", [])
        except (OSError, ValueError):
            warnings = []
    write_state({"mode": "full" if full else "lite", "packages": lock_hash(full), "warnings": warnings})
    print(summary(full, warnings, stale), flush=True)
    return 0


def summary(full, warnings, stale=()):
    """setup의 마지막 몇 줄. 설치되지 않은 것이 있으면 여기서 다시 보여 준다(중간 로그는 지나가 버린다)."""
    mode = "전체 (Docling: PDF·DOCX·DOCM·PPTX·XLSX·XLSM·HTM·MHT 파싱 포함)" if full else "lite (Docling 없음: PDF·Office 파싱 안 함)"
    lines = ["", "=" * 72]
    problems = [item for item in warnings if item.get("level") != "info"]
    if problems:
        lines.append(f"[주의] 설치는 끝났지만 준비되지 않은 것이 {len(problems)}건 있습니다. 모드: {mode}")
        for item in problems:
            lines += [f"  - {item.get('item')}: {item.get('problem')}",
                      f"    영향: {item.get('effect')}",
                      f"    해결: {item.get('fix')}"]
    else:
        lines.append(f"[ok] 설치 완료. 모드: {mode}")
    for item in warnings:
        if item.get("level") == "info":
            lines += [f"[안내] {item.get('item')}: {item.get('problem')}. {item.get('effect')}",
                      f"       넣으려면: {item.get('fix')}"]
    if stale:
        lines += stale_notice(stale)
    lines += [f"이제 {'run.cmd' if WINDOWS else './run.sh'} 로 실행하세요.", "=" * 72]
    return "\n".join(lines)


# ---------------------------------------------------------------- run

STOPPED = (0, 130, -2, 3221225786)  # 정상 종료, Ctrl+C(POSIX·Windows)
STARTUP_FAILED = 1                  # launch_local이 서버를 띄우지 못하고 끝낸 코드
STARTUP_SECONDS = 30
MAX_RESTARTS_PER_HOUR = 5

def check_ready():
    """setup 기록과 지금 코드가 맞는지 본다. 맞으면 전체 모드 여부를 돌려준다."""
    state = read_state()
    if not venv_python().is_file() or not state:
        raise SetupError(f"아직 설치되지 않았습니다. 먼저 {SETUP_CMD} 를 실행하세요.")
    full = state.get("mode") == "full"
    again = f"{SETUP_CMD}{'' if full else ' --lite'} 를 다시 실행하세요."
    if state.get("packages") != lock_hash(full):
        raise SetupError(f"Python 패키지 목록이 바뀌었습니다(코드 업데이트). {again}")
    custom = os.environ.get("DOCOPS_STATIC_DIR")
    if custom:
        if not frontend_ready(Path(custom).resolve()):
            raise SetupError("DOCOPS_STATIC_DIR 에 완성된 화면 빌드가 없습니다.")
    elif not frontend_ready(FRONTEND / "dist"):
        raise SetupError(f"화면 빌드(frontend/dist)가 없습니다. {again}")
    else:
        drift = frontend_drift(FRONTEND / "dist")
        if drift is None:
            raise SetupError(f"{stale_reason(None)} {again}")
        if drift:
            raise SetupError(f"화면 코드가 바뀌었습니다(코드 업데이트: {changed_files(drift)}). {again}")
    if not frontend_ready(Path(custom).resolve() if custom else FRONTEND / "dist", "standards.html"):
        raise SetupError(f"화면 빌드에 데이터 표준 화면(standards.html)이 없습니다. {again}")
    return full


def start(args):
    full = check_ready()
    say("모드: " + ("전체 (Docling)" if full else "lite (Docling 없음: TXT·CSV·MD·LOG만)"), "run")
    stale = stale_sources()
    if stale:
        say(f"이번 버전에 없는 낡은 소스 파일 {len(stale)}개가 남아 있습니다. {SETUP_CMD} 를 실행하면 목록을 보여 줍니다.", "run")
    stamp = None if os.environ.get("DOCOPS_STATIC_DIR") else read_stamp(FRONTEND / "dist")
    if stamp and stamp.get("built_at"):
        # 고객사에서 어떤 화면이 떴는지 바로 대조할 수 있게 빌드 시각을 보여 준다.
        say(f"화면 빌드: {stamp['built_at']}", "run")
    return keep_running([str(venv_python()), "launch_local.py", str(args.port), "0" if args.no_browser else "1"])


STOP_WAIT_SECONDS = 30  # Ctrl+C 뒤 서버가 진행 중인 작업을 정리하는 시간. 넘기면 강제로 끈다.
QUIET_STOP_SECONDS = 1  # 이 안에 끝나면 아무 말 없이 끝낸다
USER_STOP = 130


def stop_child(process, wait_seconds=STOP_WAIT_SECONDS, quiet_seconds=QUIET_STOP_SECONDS):
    """Ctrl+C 뒤에는 서버가 스스로 정리하도록 기다린다. 두 번째 Ctrl+C나 시간 초과면 강제로 끈다."""
    try:
        try:
            return process.wait(timeout=quiet_seconds)
        except subprocess.TimeoutExpired:
            say(f"콘솔을 끄는 중입니다. 진행 중인 작업을 정리합니다(최대 {wait_seconds}초). 바로 끄려면 Ctrl+C를 한 번 더 누르세요.", "run")
            return process.wait(timeout=wait_seconds - quiet_seconds)
    except subprocess.TimeoutExpired:
        say("정리 시간이 지나 강제로 끕니다. 다음 시작 때 남은 작업을 이어서 처리합니다.", "run")
    except KeyboardInterrupt:
        say("바로 끕니다. 다음 시작 때 남은 작업을 이어서 처리합니다.", "run")
    process.kill()
    process.wait()
    return USER_STOP


def keep_running(command, *, popen=None, clock=time.monotonic, sleep=time.sleep):
    """서버가 처리 중에 죽으면 다시 띄운다. 남은 파싱은 다음 서버가 이어서 처리한다."""
    restarts = []
    while True:
        started = clock()
        process = (popen or subprocess.Popen)(command, cwd=BACKEND)
        try:
            code = process.wait()
        except KeyboardInterrupt:
            return stop_child(process)
        # 정상 종료·Ctrl+C, 또는 뜨지 못하는 설정 문제는 그대로 끝낸다. 죽은 것은 뜬 직후여도 다시 띄운다(횟수 상한 있음).
        if code in STOPPED or (code == STARTUP_FAILED and clock() - started < STARTUP_SECONDS):
            return code
        restarts = [at for at in restarts if clock() - at < 3600] + [clock()]
        if len(restarts) > MAX_RESTARTS_PER_HOUR:
            say("콘솔이 한 시간에 여러 번 종료되어 다시 시작하지 않습니다. 위 오류를 확인하세요.", "run")
            return code
        say(f"콘솔이 비정상 종료되었습니다(코드 {code}). 5초 뒤 다시 시작하며, 남은 파싱은 이어서 처리합니다.", "run")
        command = [*command[:-1], "0"]  # 브라우저는 다시 열지 않는다
        sleep(5)


# ---------------------------------------------------------------- reset

# 데이터 폴더 안에서 reset이 지우는 항목. 목록에 없는 것(settings/ 모델 연결, server.lock, 모르는 파일)은 남긴다.
RESET_ITEMS = (
    ("documents.sqlite3", "문서 목록·파싱 이력·자동 대조 원장·검수 요청(V번호)과 판정·원천 장부"),
    ("documents.sqlite3-journal", None),
    ("documents.sqlite3-wal", None),
    ("documents.sqlite3-shm", None),
    ("uploads", "올리거나 가져온 원본의 사본(원래 폴더의 파일은 그대로)"),
    ("results", "파싱 결과"),
    ("structure", "구조 분석 결과"),
    ("ocr-readings.sqlite3", "OCR 모델이 읽은 글(같은 그림을 다시 묻지 않으려고 남긴 것)"),
    ("ocr-readings.sqlite3-journal", None),
    ("ocr-readings.sqlite3-wal", None),
    ("ocr-readings.sqlite3-shm", None),
    ("work", "처리 중 임시 파일"),
    ("agent", "에이전트 호출 기록·묶음(B번호)·원본 경로 대응"),
    ("retrieval", "청킹·임베딩 평가 결과·평가 질문·임베딩 캐시"),
)
RESET_MARKERS = ("server.lock", "documents.sqlite3")
TRASH_PREFIX = ".reset-"
KEPT = ("모델 연결 설정(runtime/settings), 데이터 표준 사전(runtime/standards), .env, OpenCode 작업 폴더 설정, "
        "설치(backend/.venv·화면 빌드·PDF 모델), 허용 폴더·samples 의 원래 파일")


def folder_size(path):
    if path.is_file():
        return path.stat().st_size
    total = 0
    for parent, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(parent, name)).st_size
            except OSError:
                pass
    return total


def human_size(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


def database_counts(path):
    """(문서 수, 검수 요청 수). 읽지 못하면 None. 이름 바꾸기 전에 연결을 닫는다(Windows는 열린 파일을 옮기지 못한다)."""
    import sqlite3
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1)
        try:
            return tuple(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                         for table in ("documents", "review_requests"))
        finally:
            connection.close()
    except (sqlite3.Error, ValueError):
        return None


def line_count(path):
    try:
        with path.open("rb") as handle:
            return sum(chunk.count(b"\n") for chunk in iter(lambda: handle.read(1 << 20), b""))
    except OSError:
        return None


def describe(folder, name, label):
    path = folder / name
    detail = label
    if name == "documents.sqlite3":
        counts = database_counts(path)
        if counts:
            detail = f"문서 {counts[0]:,}건 · 검수 요청 {counts[1]:,}건 — {label}"
    elif name == "agent":
        calls = line_count(path / "calls.jsonl")
        if calls:
            detail = f"호출 기록 {calls:,}건 — {label}"
    return f"  - {name:<18} {human_size(folder_size(path)):>9}  {detail}"


def remove_tree(path):
    """읽기 전용 파일(Windows)도 지운다. 지우지 못한 것이 있으면 False."""
    def retry(function, target, _):
        try:
            if function not in (os.unlink, os.remove, os.rmdir):
                raise OSError
            os.chmod(target, 0o700)
            function(target)
        except OSError:
            failed.append(target)
    failed = []
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)
    return not failed and not path.exists()


def confirm_reset(args):
    if args.yes:
        return True
    if not sys.stdin or not sys.stdin.isatty():
        raise SetupError("확인 입력을 받을 수 없는 창입니다. 지우려면 --yes 를 붙여 다시 실행하세요. 아무것도 지우지 않았습니다.")
    try:
        answer = input("되돌릴 수 없습니다. 지우려면 yes 를 입력하세요: ")
    except (EOFError, KeyboardInterrupt):
        print()
        answer = ""
    return answer.strip().lower() == "yes"


def move_aside(folder, names):
    """지울 항목을 한 폴더로 옮긴다. 하나라도 못 옮기면 옮긴 것을 되돌린다(반쯤 지운 상태를 남기지 않는다)."""
    trash = folder / f"{TRASH_PREFIX}{datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}"
    trash.mkdir()
    moved = []
    for name in names:
        try:
            os.replace(folder / name, trash / name)
        except OSError as exc:
            try:
                for done in reversed(moved):
                    os.replace(trash / done, folder / done)
                trash.rmdir()
            except OSError:
                raise SetupError(f"{name} 을(를) 옮기지 못했고, 이미 옮긴 항목을 되돌리지도 못했습니다.\n"
                                 f"  {trash} 안의 항목을 {folder} 로 직접 옮겨 두거나, reset 을 다시 실행하세요.") from exc
            raise SetupError(f"{name} 을(를) 지우지 못했습니다({exc.strerror or exc}). 아무것도 지우지 않았습니다.\n"
                             "  OpenCode, 이 폴더를 연 탐색기·편집기, 백신 검사처럼 파일을 쓰는 프로그램을 닫고 다시 실행하세요.") from exc
        moved.append(name)
    return trash


@contextmanager
def stopped_console(folder):
    with (folder / "server.lock").open("a+") as server_lock:
        try:
            try_lock(server_lock)  # 지우는 동안 콘솔이 같은 폴더로 시작하지 못하게 잡아 둔다.
        except OSError:
            raise SetupError("콘솔이 실행 중입니다. 실행 창에서 Ctrl+C로 끈 뒤 다시 실행하세요.") from None
        try:
            if lock_held(folder / "agent" / "pump.lock"):
                raise SetupError("에이전트 묶음 작업(OpenCode의 parse·wait)이 진행 중입니다. OpenCode를 닫은 뒤 다시 실행하세요.")
            yield
        finally:
            unlock(server_lock)


GOV_KINDS = {"words": "단어", "terms": "용어", "domains": "도메인"}


def gov_reset(args):
    import sqlite3
    sys.path.insert(0, str(BACKEND))
    try:
        from app.standards.store import StandardsStore
    finally:
        sys.path.pop(0)

    folder = runtime_folder()
    label = GOV_KINDS[args.kind]
    say(f"일반 사전 · {label} · {folder / 'standards'}", "gov_reset")

    def confirm(active, deleted):
        print(f"{label} 사전 전체 {active + deleted:,}건을 지웁니다(사용 중 {active:,}건, 삭제 상태 {deleted:,}건).")
        if args.kind in ("words", "terms"):
            print("단어별 관련 시스템과 연결 용어 수의 동기화 결과도 비웁니다.")
        print("다른 사전·승인 이력·원천 매핑·업무 자료·원본 Excel은 유지합니다.")
        print("연결된 항목은 다시 확인해야 합니다. 초기화한 항목은 화면에서 복원할 수 없습니다.", flush=True)
        return confirm_reset(args)

    count = 0
    store = StandardsStore(folder)
    if store.database.is_file() or (store.root / f"{args.kind}.json").is_file():
        with stopped_console(folder):
            try:
                count = store.reset_dictionary(args.kind, confirm)
            except (ValueError, sqlite3.Error) as exc:
                raise SetupError(f"{label} 사전 초기화를 중단했습니다. {exc}") from exc
    if count is None:
        say("취소했습니다. 아무것도 지우지 않았습니다.", "gov_reset")
        return 1
    say(f"{label} 사전 {count:,}건을 초기화했습니다." if count else "지울 것이 없습니다.", "gov_reset")
    return 0


def reset(args):
    folder = runtime_folder()
    say(f"데이터 폴더: {folder}", "reset")
    if not folder.is_dir():
        say("데이터 폴더가 없습니다. 지울 것이 없습니다.", "reset")
        return 0
    if not any((folder / marker).exists() for marker in RESET_MARKERS):
        raise SetupError(f"이 폴더에 콘솔 데이터 표식({', '.join(RESET_MARKERS)})이 없어 지우지 않았습니다. "
                         "DOCOPS_RUNTIME_DIR 설정이 맞는지 확인하세요.")
    with stopped_console(folder):
        names = [name for name, _ in RESET_ITEMS if (folder / name).exists()]
        leftovers = sorted(path for path in folder.glob(f"{TRASH_PREFIX}*") if path.is_dir())
        if not names and not leftovers:
            say("지울 것이 없습니다(이미 초기화된 상태).", "reset")
            return 0
        if names:
            print("\n지울 것:", flush=True)
            for name, label in RESET_ITEMS:
                if name in names and label:
                    print(describe(folder, name, label), flush=True)
        if leftovers:
            print(f"  - 지난 초기화에서 남은 폴더 {len(leftovers)}개", flush=True)
        print(f"남기는 것: {KEPT}\n", flush=True)
        if not confirm_reset(args):
            say("취소했습니다. 아무것도 지우지 않았습니다.", "reset")
            return 1
        trash = move_aside(folder, names) if names else None
        if "agent" in names:
            (folder / "agent").mkdir()  # 켜 둔 OpenCode의 MCP 서버가 이 폴더에 이어서 기록한다.
        remaining = [path for path in ([trash] if trash else []) + leftovers if not remove_tree(path)]
    say("초기화했습니다. 문서·묶음·검수 요청 번호(D·B·V)는 1부터 다시 매깁니다.", "reset")
    for path in remaining:
        say(f"[주의] 사용 중이라 다 지우지 못한 파일이 {path} 에 남았습니다. 콘솔에는 보이지 않고, 다음 reset 때 다시 지웁니다.", "reset")
    say("OpenCode는 새 세션으로 시작하세요. 이전 대화의 D·B·V번호는 이제 다른 문서를 가리킬 수 있습니다.", "reset")
    say(f"이제 {'run.cmd' if WINDOWS else './run.sh'} 로 실행하세요.", "reset")
    return 0


# ---------------------------------------------------------------- 명령줄

SETUP_ONLY = {"--lite", "--offline", "--models", "--fetch-models"}
SHARE_HOWTO = "콘솔을 실행하면 같은 망의 다른 PC에서도 열립니다. run.cmd 만 실행하세요."


def parse_args(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["run"] and SETUP_ONLY.intersection(argv):
        raise SetupError(f"run 에는 {', '.join(sorted(SETUP_ONLY.intersection(argv)))} 옵션이 없습니다. "
                         f"모드와 오프라인 설치는 setup 에서 정합니다(예: {SETUP_CMD} --lite).")
    if argv[:1] == ["run"] and "--standards" in argv:
        raise SetupError(f"run --standards 는 없어졌습니다(서버 두 개를 띄우지 않음). {SHARE_HOWTO}")
    parser = argparse.ArgumentParser(prog="console.py", description="비정형 관리 콘솔 설치(setup)·실행(run)·초기화(reset)")
    commands = parser.add_subparsers(dest="command", required=True)
    setup_parser = commands.add_parser("setup", help="설치·갱신과 자체 점검. 코드 업데이트 뒤에도 실행")
    setup_parser.add_argument("--lite", action="store_true",
                              help="Docling 없이 설치: TXT·CSV·MD·LOG만, Python 3.12~3.15")
    setup_parser.add_argument("--offline", action="store_true", help="준비된 ZIP 안의 휠과 화면 빌드만 사용")
    setup_parser.add_argument("--fetch-models", action="store_true",
                              help="빠진 PDF 모델(레이아웃·표)을 huggingface.co(또는 HF_ENDPOINT 사내 미러)에서 받기. 기본은 받지 않음")
    setup_parser.add_argument("--models", metavar="ZIP", help="PDF 모델을 받지 않고 이 ZIP(또는 폴더)에서 검증해 설치. "
                              "huggingface.co가 막힌 PC용. ZIP은 다른 PC에서 prepare-offline.py --models-only 로 만든다")
    run_parser = commands.add_parser("run", help="서버 실행 (설치하지 않음)")
    run_parser.add_argument("port", nargs="?", type=int, default=8000, help="시작 포트 (기본 8000, 쓰고 있으면 다음 빈 포트)")
    run_parser.add_argument("--no-browser", action="store_true", help="브라우저를 열지 않음")
    commands.add_parser("manifest", help="(개발자용) 소스 폴더의 파일 목록을 git 기준으로 다시 씀")
    reset_parser = commands.add_parser("reset", help="문서·파싱 결과·검수 요청·에이전트 작업 이력 지우기 "
                                       "(설치·.env·모델 연결 설정·원래 문서 폴더는 남김)")
    reset_parser.add_argument("--yes", action="store_true", help="지울 목록을 보여 준 뒤 묻지 않고 지움")
    gov = commands.add_parser("gov-reset", allow_abbrev=False, help="일반 사전 한 종류의 승인본 초기화",
                              description="콘솔 종료 후 사전 하나를 선택하세요. 삭제 상태 항목도 지우며 화면에서 복원할 수 없습니다.")
    target = gov.add_mutually_exclusive_group(required=True)
    for kind, label in GOV_KINDS.items():
        target.add_argument("--" + label, "--" + kind, action="store_const", const=kind, dest="kind", help=label + " 사전 비우기")
    gov.add_argument("--yes", action="store_true", help="건수를 보여 준 뒤 묻지 않고 지움")
    args = parser.parse_args(argv)
    if args.command == "run" and not 1 <= args.port <= 65535:
        parser.error("포트는 1~65535 사이여야 합니다.")
    return args


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except AttributeError:
            pass
    try:
        args = parse_args(argv)
        return {"setup": setup, "run": start, "reset": reset, "gov-reset": gov_reset, "manifest": manifest}[args.command](args)
    except (SetupError, OSError, subprocess.SubprocessError) as exc:
        print(f"[error] {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
