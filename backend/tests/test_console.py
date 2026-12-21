"""setup·run 진입점(scripts/console.py): 옵션, 모드, run이 설치 없이 준비 상태만 확인하는지."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "console.py"
spec = importlib.util.spec_from_file_location("console_under_test", SCRIPT)
console = importlib.util.module_from_spec(spec)
spec.loader.exec_module(console)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """임시 프로젝트: 잠금 파일·화면 소스·빌드·가상환경 Python 자리."""
    backend, frontend = tmp_path / "backend", tmp_path / "frontend"
    (backend / ".venv").mkdir(parents=True)
    (frontend / "src").mkdir(parents=True)
    (frontend / "dist" / "assets").mkdir(parents=True)
    (backend / "requirements.lock.txt").write_text("fastapi==1.0\ncolorama==0.4.6 ; sys_platform == \"win32\"\n", encoding="utf-8")
    (backend / "requirements-docling.lock.txt").write_text("-r requirements.lock.txt\ndocling==2.0\n", encoding="utf-8")
    (frontend / "package-lock.json").write_text("{}\n", encoding="utf-8")
    (frontend / "src" / "main.tsx").write_text("export {}\n", encoding="utf-8")
    for page in ("index.html", "standards.html"):
        (frontend / "dist" / page).write_text('<script src="/assets/app.js"></script>', encoding="utf-8")
    (frontend / "dist" / "assets" / "app.js").write_text("", encoding="utf-8")
    python = backend / ".venv" / ("Scripts/python.exe" if console.WINDOWS else "bin/python")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"")
    for name, value in {"ROOT": tmp_path, "BACKEND": backend, "FRONTEND": frontend, "OFFLINE": tmp_path / "offline",
                        "VENV": backend / ".venv", "STATE": backend / ".venv" / "docops-setup.json",
                        "BASE_LOCK": backend / "requirements.lock.txt",
                        "FULL_LOCK": backend / "requirements-docling.lock.txt"}.items():
        monkeypatch.setattr(console, name, value)
    monkeypatch.delenv("DOCOPS_STATIC_DIR", raising=False)
    return tmp_path


def record(full=True):
    """setup이 끝난 상태: 설치 기록과, 지금 화면 소스로 만든 빌드 기록."""
    console.write_state({"mode": "full" if full else "lite", "packages": console.lock_hash(full)})
    console.stamp_frontend(console.FRONTEND / "dist")


def fake_npm(monkeypatch):
    """npm ci → npm run build 대신 새 빌드를 쓴다(Vite처럼 dist를 비우고 다시 만든다)."""
    calls = []

    def run(command, **kwargs):
        step = "build" if command[1:] == ["run", "build"] else command[1]
        calls.append(step)
        if step == "build":
            dist = console.FRONTEND / "dist"
            shutil.rmtree(dist)
            (dist / "assets").mkdir(parents=True)
            for page in ("index.html", "standards.html"):
                (dist / page).write_text('<script src="/assets/new.js"></script>', encoding="utf-8")
            (dist / "assets" / "new.js").write_text("", encoding="utf-8")
    monkeypatch.setattr(console, "npm_command", lambda: ["npm"])
    monkeypatch.setattr(console, "run", run)
    return calls


# ---------------------------------------------------------------- 옵션

def test_setup_is_full_mode_by_default():
    args = console.parse_args(["setup"])
    assert args.command == "setup" and not args.lite and not args.offline


def test_setup_lite():
    assert console.parse_args(["setup", "--lite"]).lite


@pytest.mark.parametrize("flag", ["--base", "--docling", "--check"])
def test_old_setup_flags_are_gone(flag):
    with pytest.raises(SystemExit):
        console.parse_args(["setup", flag])


def test_run_takes_port_and_no_browser_only():
    args = console.parse_args(["run", "8010", "--no-browser"])
    assert (args.command, args.port, args.no_browser) == ("run", 8010, True)
    assert console.parse_args(["run"]).port == 8000
    with pytest.raises(console.SetupError, match="run.cmd 만"):
        console.parse_args(["run", "--standards"])
    with pytest.raises(console.SetupError, match="setup"):
        console.parse_args(["run", "--lite"])


def test_setup_models_bundle_option(tmp_path):
    bundle = tmp_path / "docling pdf models.zip"
    bundle.write_bytes(b"PK")
    args = console.parse_args(["setup", "--models", str(bundle)])
    assert console.model_bundle(args.models, full=True) == bundle.resolve()
    assert console.model_bundle(None, full=True) is None
    with pytest.raises(console.SetupError, match="lite"):
        console.model_bundle(str(bundle), full=False)
    with pytest.raises(console.SetupError, match="없습니다"):
        console.model_bundle(str(tmp_path / "missing.zip"), full=True)
    with pytest.raises(console.SetupError, match="setup"):
        console.parse_args(["run", "--models", str(bundle)])


# ---------------------------------------------------------------- setup

def test_setup_passes_bundle_to_check_instead_of_downloading(project, monkeypatch, tmp_path):
    bundle = tmp_path / "models.zip"
    bundle.write_bytes(b"PK")
    commands = []
    monkeypatch.setattr(console, "data_folder_in_use", lambda: None)
    monkeypatch.setattr(console, "running_console", lambda: None)
    monkeypatch.setattr(console, "ensure_python", lambda full, offline: Path("python"))
    monkeypatch.setattr(console, "ensure_frontend", lambda offline: None)
    monkeypatch.setattr(console, "run", lambda command, **kwargs: commands.append([str(part) for part in command]))
    console.setup(console.parse_args(["setup", "--models", str(bundle)]))
    assert ["python", "docops.py", "init-workspace", str(project / "OpenCode")] in commands
    assert commands[-1][-3:] == ["--docling", "--models-from", str(bundle.resolve())]
    console.setup(console.parse_args(["setup"]))
    assert commands[-1][-1] == "--docling"  # 기본은 huggingface.co에 가지 않는다
    console.setup(console.parse_args(["setup", "--fetch-models"]))
    assert commands[-1][-2:] == ["--docling", "--fetch-models"]


@pytest.mark.parametrize("extra", [["--lite"], ["--offline"], ["--models", "models.zip"]])
def test_fetch_models_is_only_for_online_full_setup(project, monkeypatch, tmp_path, extra):
    (tmp_path / "models.zip").write_bytes(b"PK")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(console, "ensure_python", lambda full, offline: pytest.fail("must stop before installing"))
    with pytest.raises(console.SetupError, match="--fetch-models"):
        console.setup(console.parse_args(["setup", "--fetch-models", *extra]))
    with pytest.raises(console.SetupError, match="--fetch-models"):
        console.parse_args(["run", "--fetch-models"])


def test_full_mode_without_python_312_points_to_lite(project, monkeypatch):
    shutil.rmtree(console.VENV)
    monkeypatch.setattr(console, "find_python", lambda versions: None)
    with pytest.raises(console.SetupError, match="--lite"):
        console.ensure_python(full=True, offline=False)
    assert not console.VENV.exists()


def test_offline_bundle_without_docling_wheels_asks_for_lite(project):
    shutil.rmtree(console.VENV)
    (project / "offline" / "wheels").mkdir(parents=True)
    (project / "offline" / "wheels" / "fastapi-1.0-py3-none-any.whl").write_bytes(b"")
    with pytest.raises(console.SetupError, match="--offline --lite"):
        console.ensure_python(full=True, offline=True)


def test_full_mode_rejects_other_python_venv(project, monkeypatch):
    monkeypatch.setattr(console, "interpreter_info", lambda python: ("3.13", "win-amd64" if console.WINDOWS else "linux-x86_64"))
    with pytest.raises(console.SetupError, match="Python 3.13"):
        console.ensure_python(full=True, offline=False)


def test_setup_stops_while_console_runs(monkeypatch):
    monkeypatch.setattr(console, "data_folder_in_use", lambda: None)
    monkeypatch.setattr(console, "running_console", lambda: 8001)
    with pytest.raises(console.SetupError, match="8001"):
        console.setup(console.parse_args(["setup"]))


def test_data_folder_lock_is_seen_on_any_port(project, monkeypatch):
    from app.filelock import try_lock, unlock
    runtime = project / "데이터 폴더"
    runtime.mkdir()
    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(runtime))
    assert console.data_folder_in_use() is None
    with (runtime / "server.lock").open("a+") as held:
        try_lock(held)
        try:
            assert console.data_folder_in_use() == runtime.resolve()
        finally:
            unlock(held)
    assert console.data_folder_in_use() is None


def test_runtime_folder_from_dotenv(project, monkeypatch):
    monkeypatch.delenv("DOCOPS_RUNTIME_DIR", raising=False)
    (project / ".env").write_text('# 주석\nDOCOPS_RUNTIME_DIR="C:/data/콘솔"\n', encoding="utf-8")
    assert console.dotenv_value("DOCOPS_RUNTIME_DIR") == "C:/data/콘솔"


def test_frontend_is_not_rebuilt_when_unchanged(project, monkeypatch):
    console.stamp_frontend(console.FRONTEND / "dist")
    monkeypatch.setattr(console, "npm_command", lambda: pytest.fail("npm must not run"))
    console.ensure_frontend(False)


def test_leftover_build_without_record_is_rebuilt(project, monkeypatch):
    """예전 실행기가 남긴 dist(기록 없음)를 '이미 준비됨'으로 쓰면 코드를 업데이트해도 옛 화면이 뜬다."""
    calls = fake_npm(monkeypatch)
    console.ensure_frontend(False)
    assert calls == ["ci", "build"]
    assert console.frontend_drift(console.FRONTEND / "dist") == []
    assert "new.js" in (console.FRONTEND / "dist" / "index.html").read_text(encoding="utf-8")


def test_build_from_other_code_is_rebuilt(project, monkeypatch):
    console.stamp_frontend(console.FRONTEND / "dist")
    (console.FRONTEND / "src" / "main.tsx").write_text("export const changed = 1\n", encoding="utf-8")
    calls = fake_npm(monkeypatch)
    console.ensure_frontend(False)
    assert calls == ["ci", "build"] and console.frontend_drift(console.FRONTEND / "dist") == []


def test_leftover_build_is_not_used_without_node(project, monkeypatch):
    monkeypatch.setattr(console, "npm_command", lambda: None)
    with pytest.raises(console.SetupError, match="기록이 없습니다(.|\n)*Node.js"):
        console.ensure_frontend(False)


def test_bundle_build_is_used_without_node(project, monkeypatch):
    """오프라인 ZIP을 --offline 없이 setup 해도 ZIP 안의 (기록 있는) 빌드를 쓴다."""
    console.stamp_frontend(console.FRONTEND / "dist")
    monkeypatch.setattr(console, "npm_command", lambda: None)
    console.ensure_frontend(False)


def test_offline_rejects_build_from_other_code(project, monkeypatch):
    console.stamp_frontend(console.FRONTEND / "dist")
    (console.FRONTEND / "src" / "main.tsx").write_text("export const changed = 1\n", encoding="utf-8")
    monkeypatch.setattr(console, "npm_command", lambda: pytest.fail("offline must not build"))
    with pytest.raises(console.SetupError, match="src/main.tsx(.|\n)*같은 코드로 만든 Windows ZIP"):
        console.ensure_frontend(True)


def test_offline_rejects_build_without_record(project):
    with pytest.raises(console.SetupError, match="기록이 없습니다"):
        console.ensure_frontend(True)


def test_files_left_over_from_overwrite_do_not_count(project):
    """같은 폴더에 새 코드를 덮어쓰면 지운 소스가 남는다. 그것만으로 맞는 빌드를 거부하지 않는다."""
    console.stamp_frontend(console.FRONTEND / "dist")
    (console.FRONTEND / "src" / "Removed.tsx").write_text("export {}\n", encoding="utf-8")
    assert console.frontend_drift(console.FRONTEND / "dist") == []
    console.ensure_frontend(True)


def write_source_list(project, names):
    (project / "scripts").mkdir(exist_ok=True)
    (project / console.SOURCE_LIST).write_text("".join(f"{name}\n" for name in names), encoding="utf-8")


def touch(project, name):
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x\n", encoding="utf-8")


def test_stale_sources_are_files_missing_from_the_source_list(project):
    """12/9 버전 위에 새 ZIP을 덮어쓴 PC: 새 버전에서 지워진 파일이 소스 폴더에 남는다."""
    for name in ("frontend/src/main.tsx", "backend/app/main.py", "frontend/src/flow/FlowDock.tsx", "backend/app/old_module.py"):
        touch(project, name)
    write_source_list(project, ["frontend/src/main.tsx", "backend/app/main.py"])
    assert console.stale_sources() == ["backend/app/old_module.py", "frontend/src/flow/FlowDock.tsx"]


def test_stale_sources_ignore_caches_hidden_files_and_other_folders(project):
    for name in ("backend/app/__pycache__/x.cpython-312.pyc", "backend/app/mod.pyc", "frontend/src/.DS_Store",
                 "frontend/src/Thumbs.db", "backend/runtime-note.txt", "docs/new.md"):
        touch(project, name)
    write_source_list(project, ["frontend/src/main.tsx"])
    assert console.stale_sources() == []


def test_without_a_source_list_nothing_is_judged(project):
    touch(project, "backend/app/anything.py")
    assert console.stale_sources() is None
    assert "낡은" not in console.summary(False, [], console.stale_sources() or [])


def test_summary_names_stale_files_and_does_not_hide_the_result():
    stale = [f"frontend/src/old{i}.tsx" for i in range(7)]
    text = console.summary(False, [], stale)
    assert "[ok] 설치 완료" in text and "낡은 소스 파일이 7개" in text and "외 2개" in text
    assert text.strip().splitlines()[-2].startswith("이제 ")


def test_run_only_mentions_stale_files(project, monkeypatch, capsys):
    record()
    touch(project, "backend/app/old_module.py")
    write_source_list(project, ["frontend/src/main.tsx"])

    class Process:
        def wait(self):
            return 0
    monkeypatch.setattr(console.subprocess, "Popen", lambda *a, **k: Process())
    assert console.start(type("Args", (), {"port": 8000, "no_browser": True})()) == 0
    assert "낡은 소스 파일 1개" in capsys.readouterr().out


def test_source_list_matches_git():
    """파일을 더하거나 지웠으면 `python scripts/console.py manifest` 로 목록을 다시 쓴다."""
    try:
        tracked = console.tracked_sources()
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git 저장소가 아니다")
    assert tracked, "git 이 소스 폴더의 파일을 하나도 모른다"
    assert sorted(console.listed_sources()) == tracked, "scripts/source-files.txt 가 낡았다: python scripts/console.py manifest"


def test_frontend_build_does_not_read_files_nothing_imports():
    """덮어쓰기로 남은 낡은 화면 파일이 빌드(tsc)를 깨지 않게 진입점에서 닿는 파일만 검사한다. 전체 검사는 npm run typecheck."""
    frontend = SCRIPT.parents[1] / "frontend"
    build = json.loads((frontend / "tsconfig.json").read_text(encoding="utf-8"))
    assert build["files"] == ["src/main.tsx", "src/standards/main.tsx"] and build["include"] == ["src/**/*.d.ts"]
    everything = json.loads((frontend / "tsconfig.test.json").read_text(encoding="utf-8"))
    assert everything["include"] == ["src"]
    scripts = json.loads((frontend / "package.json").read_text(encoding="utf-8"))["scripts"]
    assert scripts["typecheck"] == "tsc -p tsconfig.test.json" and scripts["build"].startswith("tsc -b")


def test_summary_repeats_what_was_not_installed():
    text = console.summary(True, [{"item": "PDF 모델", "problem": "받지 못했습니다(huggingface.co 접속 필요)",
                                   "effect": "PDF 파싱이 안 됩니다", "fix": "setup을 다시 실행"}])
    last = text.strip().splitlines()
    assert "[주의]" in text and "1건" in text and "PDF 모델: 받지 못했습니다" in text and "해결: setup을 다시 실행" in text
    assert last[-2].startswith("이제 ") and "[ok]" not in text


def test_skipped_pdf_models_are_a_note_not_a_problem():
    text = console.summary(True, [{"item": "PDF 모델", "level": "info", "problem": "넣지 않았습니다(setup은 기본으로 모델을 받지 않음)",
                                   "effect": "PDF는 글자 층만 읽습니다", "fix": "setup --fetch-models"}])
    assert "[ok] 설치 완료" in text and "[주의]" not in text
    assert "[안내] PDF 모델: 넣지 않았습니다" in text and "넣으려면: setup --fetch-models" in text


def test_summary_when_everything_is_ready():
    assert "[ok] 설치 완료. 모드: lite" in console.summary(False, [])


# ---------------------------------------------------------------- run

def test_run_before_setup_asks_for_setup(project):
    with pytest.raises(console.SetupError, match="먼저"):
        console.check_ready()


@pytest.mark.parametrize("full", [True, False])
def test_run_ready_after_setup(project, full):
    record(full)
    assert console.check_ready() is full


def test_run_notices_package_update(project):
    record(full=True)
    console.FULL_LOCK.write_text("-r requirements.lock.txt\ndocling==2.1\n", encoding="utf-8")
    with pytest.raises(console.SetupError, match="패키지 목록이 바뀌었습니다"):
        console.check_ready()


def test_run_notices_frontend_update(project):
    record(full=False)
    (console.FRONTEND / "src" / "main.tsx").write_text("export const changed = 1\n", encoding="utf-8")
    with pytest.raises(console.SetupError, match="화면 코드가 바뀌었습니다.*src/main.tsx.*--lite"):
        console.check_ready()


def test_run_rejects_build_without_record(project):
    """setup 기록은 맞아도 dist를 어느 코드로 만들었는지 모르면 띄우지 않는다(예: dist만 옛 것으로 바꿔 넣음)."""
    record(full=True)
    (console.FRONTEND / "dist" / console.BUILD_STAMP).unlink()
    with pytest.raises(console.SetupError, match="기록이 없습니다.*setup"):
        console.check_ready()


def test_run_shows_build_time(project, monkeypatch, capsys):
    record(full=True)
    monkeypatch.setattr(console.subprocess, "Popen", lambda *a, **k: type("P", (), {"wait": lambda self: 0})())
    assert console.start(console.parse_args(["run", "--no-browser"])) == 0
    assert "[run] 화면 빌드: " in capsys.readouterr().out


def test_run_needs_the_practice_page_in_the_build(project, monkeypatch):
    (console.FRONTEND / "dist" / "standards.html").unlink()
    record(full=True)
    with pytest.raises(console.SetupError, match="standards.html"):
        console.start(console.parse_args(["run", "--no-browser"]))

def test_line_endings_do_not_count_as_changes(project):
    record(full=True)
    for path in (console.BASE_LOCK, console.FRONTEND / "src" / "main.tsx"):
        data = path.read_bytes()  # Windows의 write_text는 이미 CRLF로 쓴다: 어느 쪽이든 반대로 바꾼다
        path.write_bytes(data.replace(b"\r\n", b"\n") if b"\r\n" in data else data.replace(b"\n", b"\r\n"))
    assert console.check_ready() is True


def test_windows_only_pins(project, monkeypatch):
    assert console.locked_versions(console.FULL_LOCK) == {"fastapi": "1.0", "colorama": "0.4.6", "docling": "2.0"}
    monkeypatch.setattr(console, "WINDOWS", False)
    assert "colorama" not in console.installed_pins(console.FULL_LOCK)
    monkeypatch.setattr(console, "WINDOWS", True)
    assert console.installed_pins(console.FULL_LOCK)["colorama"] == "0.4.6"


def test_current_python_is_used_when_it_matches(monkeypatch):
    version = "%d.%d" % sys.version_info[:2]
    monkeypatch.setattr(console, "WINDOWS", False)
    assert console.find_python((version,)) == Path(sys.executable)


# ---------------------------------------------------------------- reset

def fake_runtime(folder):
    """콘솔을 한동안 쓴 데이터 폴더(합성): 문서 DB·원본 사본·결과·에이전트 기록·평가와 모델 연결 설정."""
    import sqlite3
    for name in ("uploads", "results", "structure", "work/docops-prep-1", "agent/reports", "retrieval", "settings"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(folder / "documents.sqlite3")
    with connection:
        connection.execute("CREATE TABLE documents (id TEXT PRIMARY KEY)")
        connection.execute("CREATE TABLE review_requests (id INTEGER PRIMARY KEY)")
        connection.executemany("INSERT INTO documents VALUES (?)", [("a",), ("b",), ("c",)])
        connection.execute("INSERT INTO review_requests VALUES (1)")
    connection.close()
    (folder / "server.lock").write_text("", encoding="utf-8")
    (folder / "uploads" / "a.pdf").write_bytes(b"%PDF-1.7 synthetic")
    (folder / "results" / "a-r1.md").write_text("# 합성 결과\n", encoding="utf-8")
    (folder / "structure" / "a.json").write_text("{}", encoding="utf-8")
    (folder / "work" / "docops-prep-1" / "prepared.docx").write_bytes(b"PK")
    (folder / "agent" / "calls.jsonl").write_text('{"tool": "parse"}\n{"tool": "verify"}\n', encoding="utf-8")
    (folder / "agent" / "batches.json").write_text('{"next": 3}', encoding="utf-8")
    (folder / "agent" / "reports" / "old.txt").write_text("이전 보고서", encoding="utf-8")
    (folder / "retrieval" / "questions.json").write_text('{"questions": []}', encoding="utf-8")
    (folder / "settings" / "connections.json").write_text('{"model": "합성"}', encoding="utf-8")
    (folder / "메모.txt").write_text("콘솔이 만든 파일이 아님", encoding="utf-8")
    return folder


@pytest.fixture
def runtime(project, monkeypatch):
    folder = project / "데이터 폴더"
    folder.mkdir()
    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(folder))
    return fake_runtime(folder)


def reset(*options):
    return console.reset(console.parse_args(["reset", *options]))


def test_reset_options():
    assert console.parse_args(["reset"]).yes is False
    assert console.parse_args(["reset", "--yes"]).yes is True
    with pytest.raises(SystemExit):
        console.parse_args(["reset", "--lite"])


def test_reset_deletes_work_and_agent_history_but_keeps_settings(runtime, capsys):
    assert reset("--yes") == 0
    out = capsys.readouterr().out
    assert "문서 3건 · 검수 요청 1건" in out and "호출 기록 2건" in out and "남기는 것:" in out
    for name in ("documents.sqlite3", "uploads", "results", "structure", "work", "retrieval"):
        assert not (runtime / name).exists(), name
    assert list((runtime / "agent").iterdir()) == []
    assert (runtime / "settings" / "connections.json").read_text(encoding="utf-8") == '{"model": "합성"}'
    assert (runtime / "server.lock").is_file() and (runtime / "메모.txt").is_file()
    assert not list(runtime.glob(f"{console.TRASH_PREFIX}*"))


def test_reset_twice_has_nothing_to_delete(runtime, capsys):
    assert reset("--yes") == 0
    (runtime / "agent").rmdir()
    capsys.readouterr()
    assert reset("--yes") == 0
    assert "지울 것이 없습니다" in capsys.readouterr().out


def test_reset_asks_before_deleting(runtime, monkeypatch):
    monkeypatch.setattr(console.sys, "stdin", type("Tty", (), {"isatty": lambda self: True})())
    monkeypatch.setattr("builtins.input", lambda prompt: "아니요")
    assert reset() == 1
    assert (runtime / "documents.sqlite3").is_file() and (runtime / "uploads" / "a.pdf").is_file()
    monkeypatch.setattr("builtins.input", lambda prompt: "YES ")
    assert reset() == 0
    assert not (runtime / "uploads").exists()


def test_reset_without_terminal_needs_yes(runtime, monkeypatch):
    monkeypatch.setattr(console.sys, "stdin", type("Pipe", (), {"isatty": lambda self: False})())
    with pytest.raises(console.SetupError, match="--yes"):
        reset()
    assert (runtime / "documents.sqlite3").is_file()


def test_reset_stops_while_console_runs(runtime):
    from app.filelock import try_lock, unlock
    with (runtime / "server.lock").open("a+") as held:
        try_lock(held)
        try:
            with pytest.raises(console.SetupError, match="콘솔이 실행 중"):
                reset("--yes")
        finally:
            unlock(held)
    assert (runtime / "documents.sqlite3").is_file()


def test_reset_stops_while_agent_batch_runs(runtime):
    from app.filelock import try_lock, unlock
    with (runtime / "agent" / "pump.lock").open("a+b") as held:
        try_lock(held)
        try:
            with pytest.raises(console.SetupError, match="OpenCode"):
                reset("--yes")
        finally:
            unlock(held)
    assert (runtime / "agent" / "calls.jsonl").is_file()


def test_reset_refuses_folder_without_console_marker(project, monkeypatch):
    folder = project / "다른 폴더"
    (folder / "uploads").mkdir(parents=True)
    (folder / "uploads" / "내 파일.pdf").write_bytes(b"%PDF")
    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(folder))
    with pytest.raises(console.SetupError, match="표식"):
        reset("--yes")
    assert (folder / "uploads" / "내 파일.pdf").is_file() and not (folder / "server.lock").exists()


def test_reset_restores_everything_when_one_item_cannot_move(runtime, monkeypatch):
    real = console.os.replace

    def replace(source, target):
        if Path(source).name == "results" and Path(target).parent.name.startswith(console.TRASH_PREFIX):
            raise PermissionError(13, "사용 중")
        return real(source, target)
    monkeypatch.setattr(console.os, "replace", replace)
    with pytest.raises(console.SetupError, match="아무것도 지우지 않았습니다"):
        reset("--yes")
    for name in ("documents.sqlite3", "uploads/a.pdf", "results/a-r1.md", "agent/calls.jsonl"):
        assert (runtime / name).is_file(), name
    assert not list(runtime.glob(f"{console.TRASH_PREFIX}*"))


def test_reset_clears_what_an_earlier_reset_left(runtime):
    left = runtime / f"{console.TRASH_PREFIX}20261130-000000-1" / "uploads"
    left.mkdir(parents=True)
    (left / "잠겼던 파일.pdf").write_bytes(b"%PDF")
    assert reset("--yes") == 0
    assert not list(runtime.glob(f"{console.TRASH_PREFIX}*"))


def test_reset_removes_read_only_files(runtime):
    import stat
    locked = runtime / "results" / "읽기 전용.md"
    locked.write_text("x", encoding="utf-8")
    locked.chmod(stat.S_IREAD)
    assert reset("--yes") == 0
    assert not (runtime / "results").exists()


def test_open_agent_store_keeps_working_after_reset(runtime):
    from app.agent.ops import Store
    store = Store(runtime / "agent")
    assert reset("--yes") == 0
    with store.locked():
        store.save("batches", {"next": 1})
    store.append_call({"tool": "status"})
    assert store.load("batches", None) == {"next": 1} and len(store.calls(None)) == 1


def test_relative_runtime_folder_is_read_from_backend_like_the_server(project, monkeypatch):
    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", "../데이터")
    assert console.runtime_folder() == (project / "데이터").resolve()
    monkeypatch.delenv("DOCOPS_RUNTIME_DIR")
    assert console.runtime_folder() == project / "runtime"

@pytest.mark.parametrize("codes, ran, starts", [([-9, 0], 120, 2), ([-9, 0], 1, 2), ([0], 120, 1), ([130], 120, 1),
                                                 ([1], 1, 1), ([-11] * 9, 1, 6)])
def test_a_crashed_console_is_started_again(codes, ran, starts):
    """처리 중에 서버가 죽으면 다시 띄우고, 정상 종료·시작 실패·되풀이 종료에서는 멈춘다."""
    commands, clock = [], [0.0]

    def popen(command, cwd):
        commands.append(command)
        code = codes[len(commands) - 1]
        clock[0] += ran
        return SimpleNamespace(wait=lambda: code)

    assert console.keep_running(["py", "launch_local.py", "8000", "1"], popen=popen, clock=lambda: clock[0], sleep=lambda _: None) == codes[starts - 1]
    assert len(commands) == starts and [c[-1] for c in commands[1:]] == ["0"] * (starts - 1)


class FakeChild:
    """events: 'ctrl_c'는 wait가 Ctrl+C로 깨는 것, 'stuck'은 제한 시간이 있으면 시간 초과, 정수는 그 코드로 끝난 것."""

    def __init__(self, *events):
        self.events, self.kills, self.timeouts = list(events), 0, []

    def wait(self, timeout=None):
        self.timeouts.append(timeout)
        event = self.events.pop(0)
        if event == "ctrl_c":
            raise KeyboardInterrupt
        if event == "stuck":
            if timeout is None:
                raise AssertionError("Ctrl+C 뒤 제한 없이 기다렸다")
            raise console.subprocess.TimeoutExpired("launch_local.py", timeout)
        return event

    def kill(self):
        self.kills += 1


def test_ctrl_c_on_a_console_that_stops_quickly_is_quiet(capsys):
    child = FakeChild("ctrl_c", 0)
    assert console.keep_running(["py", "launch_local.py", "8000", "1"], popen=lambda command, cwd: child) == 0
    assert child.kills == 0 and child.timeouts == [None, console.QUIET_STOP_SECONDS]
    assert "끄는 중" not in capsys.readouterr().out


def test_a_console_that_does_not_finish_is_stopped_after_the_wait(capsys):
    child = FakeChild("ctrl_c", "stuck", "stuck", -9)
    assert console.keep_running(["py", "launch_local.py", "8000", "1"], popen=lambda command, cwd: child) == console.USER_STOP
    assert child.kills == 1 and child.timeouts == [None, console.QUIET_STOP_SECONDS, console.STOP_WAIT_SECONDS - console.QUIET_STOP_SECONDS, None]
    printed = capsys.readouterr().out
    assert "끄는 중" in printed and "강제로" in printed


def test_a_second_ctrl_c_stops_the_console_at_once(capsys):
    child = FakeChild("ctrl_c", "ctrl_c", -9)
    assert console.keep_running(["py", "launch_local.py", "8000", "1"], popen=lambda command, cwd: child) == console.USER_STOP
    assert child.kills == 1 and child.timeouts == [None, console.QUIET_STOP_SECONDS, None]
    assert "바로" in capsys.readouterr().out


@pytest.fixture
def dictionaries(runtime):
    from app.standards.store import StandardsStore
    from app.standards.workflow import now, publish
    from app.standards import usage

    store = StandardsStore(runtime)
    words = {i: {"line": i, "name": f"단어{i}", "abbr": f"W{i}", "deleted": "Y" if i == 1302 else ""}
             for i in range(1, 1303)}
    with store.session(write=True) as db:
        for kind, items in (("words", words), ("terms", {1: {"line": 1, "name": "단어1", "words": "단어1"}}),
                            ("domains", {1: {"line": 1, "name": "번호", "domain": "V10"}})):
            publish(db, kind, items, "", "작성자", "", now())
        db.execute("INSERT INTO batches(id,kind) VALUES(1,'words')")
        db.execute("INSERT INTO changes(batch,status) VALUES(1,'approved')")
        db.execute("INSERT INTO designs(id,label) VALUES(1,'원천')")
        db.execute("INSERT INTO sources(id,title) VALUES(1,'자료')")
    usage.sync(store)
    return store


@pytest.mark.parametrize("option,kind", [("--단어", "words"), ("--용어", "terms"), ("--도메인", "domains")])
def test_gov_reset_one_dictionary(runtime, dictionaries, option, kind, capsys):
    from app.standards.store import StandardsStore
    from app.standards import usage

    before = {k: dictionaries.read(k, deleted=True) for k in ("words", "terms", "domains")}
    assert console.main(["gov-reset", option, "--yes"]) == 0
    if kind == "words":
        output = capsys.readouterr().out
        assert "1,301" in output and "삭제 상태 1건" in output
    store = StandardsStore(runtime)
    for key, data in before.items():
        assert store.read(key, deleted=True) == (None if key == kind else data)
    with store.session() as db:
        assert bool(usage.state(store, db)["synced"]) == (kind == "domains")
        assert bool(usage.word_values(db)) == (kind == "domains")
        assert db.execute("SELECT status FROM changes").fetchone()[0] == "approved"
        assert db.execute("SELECT label FROM designs").fetchone()[0] == "원천"
        assert db.execute("SELECT title FROM sources").fetchone()[0] == "자료"
    assert (runtime / "uploads/a.pdf").is_file()
    assert console.main(["gov-reset", option, "--yes"]) == 0


def test_gov_reset_requires_explicit_single_kind():
    for options in ([], ["--yes"], ["--단어", "--용어"], ["--단"], ["--all"]):
        with pytest.raises(SystemExit):
            console.parse_args(["gov-reset", *options])


def test_gov_reset_cancellation_lock_and_pending(runtime, dictionaries, monkeypatch, capsys):
    monkeypatch.setattr(console.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr("builtins.input", lambda prompt: "no")
    assert console.main(["gov-reset", "--words"]) == 1
    assert "취소" in capsys.readouterr().out
    with (runtime / "server.lock").open("a+") as held:
        console.try_lock(held)
        try:
            assert console.main(["gov-reset", "--단어", "--yes"]) == 1
            assert "실행 중" in capsys.readouterr().err
        finally:
            console.unlock(held)
    with dictionaries.session(write=True) as db:
        db.execute("INSERT INTO changes(batch,status) VALUES(1,'pending')")
    assert console.main(["gov-reset", "--단어", "--yes"]) == 1
    assert "승인 대기" in capsys.readouterr().err
    assert dictionaries.read("words")["count"] == 1301


def test_gov_reset_legacy_file_cannot_repopulate_dictionary(runtime, dictionaries):
    from app.standards.store import StandardsStore

    legacy = dictionaries.root / "words.json"
    legacy.write_text(json.dumps(dictionaries.read("words", deleted=True)), encoding="utf-8")
    assert console.main(["gov-reset", "--단어", "--yes"]) == 0
    assert legacy.exists() and StandardsStore(runtime).read("words") is None


def test_gov_reset_platform_wrapper(runtime, dictionaries):
    wrapper = SCRIPT.parents[1] / ("gov_reset.cmd" if sys.platform == "win32" else "gov_reset.sh")
    result = subprocess.run([str(wrapper), "--단어", "--yes"], cwd=runtime, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert dictionaries.read("words") is None
    assert dictionaries.read("terms")["count"] == 1


def test_gov_reset_does_not_mark_an_unrelated_folder_as_runtime(project, monkeypatch):
    monkeypatch.setenv("DOCOPS_RUNTIME_DIR", str(project))
    assert console.main(["gov-reset", "--단어", "--yes"]) == 0
    assert not (project / "server.lock").exists()
    assert not (project / "standards").exists()


def test_gov_reset_rolls_back_dictionary_and_sync_on_failure(dictionaries):
    from app.standards import usage

    with dictionaries.session(write=True) as db:
        db.execute("""CREATE TRIGGER fail_sync BEFORE DELETE ON usage_sync
                      BEGIN SELECT RAISE(ABORT, 'failed'); END""")
    assert console.main(["gov-reset", "--terms", "--yes"]) == 1
    with dictionaries.session() as db:
        assert dictionaries.read("terms", db)["count"] == 1
        assert usage.word_values(db) and usage.state(dictionaries, db)["synced"]
