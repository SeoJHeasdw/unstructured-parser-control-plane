"""백엔드 코드 지문. 실행 중인 콘솔이 디스크의 코드와 같은 판으로 떠 있는지 대조한다."""
from hashlib import sha256
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def code_version() -> str:
    digest = sha256()
    for path in sorted([BACKEND / "main.py", *(BACKEND / "app").rglob("*.py")]):
        digest.update(path.relative_to(BACKEND).as_posix().encode("utf-8") + b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]
