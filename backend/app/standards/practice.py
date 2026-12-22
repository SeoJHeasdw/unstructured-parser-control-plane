"""합성 자료를 복사해 별도의 승인본과 신청 내역을 준비한다."""
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace

from fastapi import HTTPException

from app.standards import practice_sources, workflow
from app.standards.dictionary import KINDS
from app.standards.sheet_file import read_file
from app.standards.store import StandardsStore
from app.standards.table import read_pasted

SAMPLES = Path(__file__).resolve().parents[3] / "samples" / "standards"
FILES = ("01_단어.xlsx", "02_도메인.xlsx", "03_용어.xlsx", "04_용어_신청.xlsx", "05_단어_정제.xlsx",
         "06_원천.xlsx", "07_고장분류.txt")
CHECK_FILE = SAMPLES / "신청" / "3_컬럼용어_신청분.xlsx"
LOCK = Lock()


class PracticeStore(StandardsStore):
    def __init__(self, runtime):
        super().__init__(runtime / "standards-practice")
        self.folders = [self.files]

    def admin_key(self):
        return "practice"


def available():
    return CHECK_FILE.is_file() and all((SAMPLES / "실습" / name).is_file() for name in FILES)


def _seed(store):
    store.files.mkdir(parents=True)
    area = store.library / "설비관리"
    area.mkdir(parents=True)
    for name in FILES:
        copyfile(SAMPLES / "실습" / name, (area if name in FILES[-2:] else store.files) / name)
    copyfile(CHECK_FILE, store.files / "08_용어_점검.xlsx")

    def sheet(number):
        path = store.files / FILES[number]
        return read_file(path.name, path.read_bytes())[0][2]

    def request(kind, text, label, author, *, mode="merge", original=None):
        current = store.read(kind) or {}
        body = SimpleNamespace(mode=mode, label=label, saved_by=author, base=current.get("fingerprint"),
                               prefixes={}, original=(original or {}).get("name", ""), original_line=(original or {}).get("line"))
        pasted = read_pasted(text, KINDS[kind][0]) if text else None
        return workflow.propose(store, kind, body, pasted, "practice")

    for i, kind in enumerate(("words", "domains", "terms")):
        receipt = request(kind, sheet(i), FILES[i], "표준팀")
        workflow.review(store, SimpleNamespace(batch=receipt["batch"], ids=[], all_pending=receipt["count"],
                        decision="approved", note="실습 기초 사전", reviewer="표준팀", impact="", replacements={}, corrections={}), "practice")
    request("terms", sheet(3), "정비 접수 화면 개편과 자산명 길이 확대", "정비팀")
    request("words", "단어\t영문약어\n자산\tASST", "자산 약어를 설비 대장 표기와 통일", "자산관리팀")
    domains = {f"{r['name']} {r['domain']}": r for r in store.read("domains")["entries"]}
    request("domains", "", "8자리 코드 폐지 후 사용처별 규격 재지정", "표준팀",
            mode="delete", original=domains["코드 V8"])
    request("domains", "분류어\t표준도메인\n번호\tV30", "자산 번호에 사업장 식별 문자 추가", "자산관리팀",
            mode="edit", original=domains["번호 V25"])


NOTES = {"09_정비인터뷰.md": "설비관리/인터뷰/정비", "10_시험메모.txt": "설비관리/시험/메모"}


def _add_notes(store):
    marker = store.root / ".practice-notes"
    if marker.exists():
        return
    for name, folder in NOTES.items():
        src = SAMPLES / "실습" / name
        dst = store.library / folder / name
        if not src.is_file():
            return
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            with dst.open("xb") as out:
                out.write(src.read_bytes())
    marker.touch()


def _add_sources(store):
    """원천 매핑 현황에 합성 원천을 한 번 채운다. 실습 중에 지운 행은 다시 넣지 않는다."""
    marker = store.root / ".practice-sources"
    if marker.exists():
        return
    practice_sources.fill(store)
    marker.touch()


def prepare(store: PracticeStore):
    with LOCK:
        if store.database.is_file():
            _add_notes(store)
            _add_sources(store)
            return
        if not available():
            raise HTTPException(404, "실습용 Excel을 찾지 못했습니다.")
        if store.root.exists():
            raise HTTPException(409, "실습 폴더에 기존 파일이 있습니다. 폴더를 확인하세요.")
        store.root.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=store.root.parent) as folder:
            staging = PracticeStore(Path(folder))
            _seed(staging)
            _add_notes(staging)
            _add_sources(staging)
            staging.root.rename(store.root)
