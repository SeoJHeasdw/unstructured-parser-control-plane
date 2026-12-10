"""pytest 플러그인: 시험이 Verifier에 넣는 입력(원본 글자·결과·위치·파서·형식·근거)을 모은다(같은 입력은 한 번). same_ledger.py가 쓴다.

  (backend에서) PYTHONPATH=../scripts/qc-eval CAPTURE_OUT=시험입력.pickle .venv/bin/python -m pytest -q -p capture_verify
"""
import hashlib
import os
import pickle

_seen: dict[str, bytes] = {}


def pytest_configure(config):
    from app import verify as module

    original = module.Verifier.__init__

    def init(self, source, markdown, locations, parser, fmt, evidence=None):
        blob = pickle.dumps((source, markdown, locations, parser, fmt, evidence))
        _seen.setdefault(hashlib.sha256(blob).hexdigest(), blob)
        original(self, source, markdown, locations, parser, fmt, evidence)

    module.Verifier.__init__ = init


def pytest_unconfigure(config):
    out = os.environ.get("CAPTURE_OUT")
    if out:
        with open(out, "wb") as handle:
            pickle.dump(list(_seen.values()), handle)
        print(f"\n대조 입력 {len(_seen):,}건 → {out}")
