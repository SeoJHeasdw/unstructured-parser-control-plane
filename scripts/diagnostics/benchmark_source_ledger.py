"""임시 SQLite에 합성 문서만 넣어 장부 처리 시간을 잰다. 저장소 루트에서 backend/.venv/bin/python scripts/diagnostics/benchmark_source_ledger.py."""
import argparse
import os
from pathlib import Path
import platform
import sqlite3
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.repository import DocumentRepository
from app.source_ledger import Found, classify, counts
from app.source_store import SourceStore


def measure(label, repeat, action):
    seconds = []
    for _ in range(repeat):
        start = perf_counter()
        action()
        seconds.append(perf_counter() - start)
    print(f"{label}: {median(seconds):.4f}s  " + " ".join(f"{t:.4f}" for t in seconds), flush=True)


def benchmark(database, size, distinct, repeat):
    DocumentRepository(database).initialize()
    store = SourceStore(database)
    store.initialize()
    source = store.create_source("SYS", "synthetic", "")
    with store.connect() as conn:
        conn.executemany("""INSERT INTO documents (seq, id, name, format, size_bytes, source_sha256, status, created_at, updated_at, source_file)
                         VALUES (?, ?, ?, 'TXT', 10, ?, 'uploaded', '', '', '')""",
                         ((i + 1, f"{i:032x}", f"{i}.txt", f"{i:064x}") for i in range(distinct)))
    found = [Found(f"dir/{i:06d}.txt", f"dir/{i:06d}.txt", 10, "", f"{i % distinct:064x}") for i in range(size)]
    links = {item.key: f"{i % distinct:032x}" for i, item in enumerate(found)}

    def prepare():
        current = store.source(source["id"])
        scan = store.create_scan(current, current["root"], "")
        previous = store.previous(source["id"])
        rows = classify(previous, found)
        store.finish_scan(scan["id"], rows, files=size, size=size * 10, seconds=0, previous_present=len(previous), counts=counts(rows))
        return scan

    def apply(scan):
        store.apply(scan, links, {}, record_missing=True, options={}, outcome={})

    def pages(scan, step):
        for offset in range(0, size, step):
            page = store.scan_items(scan["id"], verdict="present", offset=offset, limit=step)
            assert page["total"] == size and len(page["items"]) == min(step, size - offset)
            assert all(item["doc_id"] == links[item["key"]] for item in page["items"])

    def preview(scan, need=""):
        page = store.scan_items(scan["id"], need=need, limit=100)
        assert page["total"] == size and len(page["items"]) == min(size, 100)
        assert all(item["doc_id"] == links[item["key"]] for item in page["items"])

    first = prepare()
    measure("preview 100", repeat, lambda: preview(first))
    measure("unparsed 100", repeat, lambda: preview(first, "unparsed"))
    apply(first)
    measure("applied 500/page", repeat, lambda: pages(first, 500))
    scans = []
    for _ in range(repeat):
        scan = prepare()
        start = perf_counter()
        apply(scan)
        scans.append(perf_counter() - start)
    assert store.source(source["id"])["present"] == size
    print(f"apply unchanged: {median(scans):.4f}s  " + " ".join(f"{t:.4f}" for t in scans), flush=True)

    previous = {f"old/{i:06d}.txt": "same" for i in range(size)}
    for item in found:
        item.sha256 = "same"

    def moves():
        rows = classify(previous, found)
        assert len(rows) == size and len({row["moved_from"] for row in rows}) == size

    measure("moves, one hash", repeat, moves)


def benchmark_folder(root, size, distinct, repeat):
    from app.config import Settings
    from app.service import DocumentService
    from app.source_service import SourceService

    folder = root / "synthetic"
    folder.mkdir()
    for i in range(size):
        (folder / f"{i:06d}.txt").write_bytes(f"{i % distinct:016d}".encode().ljust(4096, b"x"))
    os.environ["DOCOPS_AGENT_ROOTS"] = str(folder)
    settings = Settings(runtime_dir=root / "runtime")
    settings.uploads.mkdir(parents=True)
    documents = DocumentService(settings)
    documents.repo.initialize()
    service = SourceService(documents)
    service.start()

    def run(expected):
        result = service.run_folder(str(folder))
        service._thread.join()
        scan = service.store.scan(result["scan"]["id"])
        assert scan["state"] == "applied" and scan["outcome"]["imported"] == expected
        assert scan["outcome"]["linked"] == size

    try:
        run(distinct)
        measure("rescan+apply 4KiB/file", repeat, lambda: run(0))
    finally:
        service.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=int, default=20000)
    parser.add_argument("--distinct", type=int, default=1000)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--files", action="store_true", help="임시 폴더에 4KiB 합성 파일을 만들어 재비교·반영까지 측정")
    args = parser.parse_args()
    if not 0 < args.distinct <= args.size or args.repeat < 1:
        parser.error("0 < distinct <= size, repeat >= 1")
    print(platform.system(), platform.machine(), platform.python_version(), sqlite3.sqlite_version, args)
    with TemporaryDirectory() as folder:
        benchmark(Path(folder) / "benchmark.sqlite3", args.size, args.distinct, args.repeat)
        if args.files:
            benchmark_folder(Path(folder).resolve(), args.size, args.distinct, args.repeat)
