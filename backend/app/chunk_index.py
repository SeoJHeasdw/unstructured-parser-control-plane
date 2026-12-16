"""문서마다 저장하는 청크: 최신 성공 실행의 결과 Markdown을 청킹 설정의 전략으로 나눈다.

검수 의심점은 저장하지 않고 읽을 때 원장에서 붙인다.
"""
from __future__ import annotations

from bisect import bisect_right
import hashlib
import json
import os
from pathlib import Path
import threading

from app.chunk_qc import annotate, text_hash
from app.chunking import STRATEGY_LABELS, ChunkingError, Source, line_pages, normalize_strategy, run_strategy, whole_document
from app.qc import code_fingerprint
from app.search import text_key

# 배포 파이프라인 일꾼(sbl_chunk_embed)의 기본 전략과 같다.
DEFAULT_STRATEGY = {"kind": "element", "params": {"unit": "tokens", "size": 400}}
KEEP = ("index", "text", "start", "end", "heading_path", "kind", "chars", "est_tokens", "flags", "page", "parent",
        "source_spans", "regions", "element_kinds")
_CODE = ("chunking.py", "chunk_index.py", "search.py")
_code_key: str | None = None


def clean_strategy(spec) -> dict:
    """자동 청킹 설정용 전략을 정규화한다."""
    strategy = normalize_strategy(spec)
    if strategy["params"].get("table") == "columns" and strategy["kind"] != "element":
        raise ChunkingError("열 기준은 요소 단위에서만 사용할 수 있습니다.")
    if strategy["kind"] in ("context", "hybrid"):
        raise ChunkingError("생성 모델은 청크 작업에서 직접 실행하세요.")
    if strategy["kind"] == "semantic":
        raise ChunkingError("문서마다 저장하는 청크에는 임베딩 모델을 부르는 의미 기반 전략을 쓸 수 없습니다. 청크 작업에서 직접 실행하세요.")
    return {"kind": strategy["kind"], "name": strategy["name"], "params": strategy["params"]}


def strategy_label(strategy: dict) -> str:
    params = strategy.get("params") or {}
    size = params.get("size")
    unit = "토큰" if params.get("unit") == "tokens" else "자"
    base = STRATEGY_LABELS.get(strategy.get("kind"), strategy.get("kind") or "")
    if params.get("table") in ("columns", "rows", "row_text"):
        base = {"columns": "열 기준", "rows": "행 묶음", "row_text": "행 문장화"}[params["table"]]
    return f"{base} · {size}{unit}" if size else base


def _code() -> str:
    global _code_key
    if _code_key is None:
        root = Path(__file__).resolve().parent
        digest = hashlib.sha256()
        for name in _CODE:
            digest.update(name.encode())
            digest.update(code_fingerprint((root / name).read_bytes()))
        _code_key = digest.hexdigest()[:10]
    return _code_key


def strategy_key(strategy: dict) -> str:
    """전략 값과 청킹·검색 색인 코드(실행 구조)의 지문. 둘 중 하나가 바뀌면 문서를 다시 나누고 색인한다."""
    body = json.dumps({"kind": strategy["kind"], "params": strategy["params"]}, sort_keys=True, ensure_ascii=False)
    return f"{hashlib.sha256(body.encode()).hexdigest()[:10]}+{_code()}"


def build(markdown: str, locations: list | None, strategy: dict) -> list[dict]:
    """결과 Markdown을 나눈 청크. 청크마다 덮는 쪽·시트(regions)와 원문 대조로 갈 결과 줄(line·line_end)을 붙인다."""
    with whole_document():  # 문서가 길어도 저장 청크는 만든다(검색에서 빠지지 않게)
        source = Source(markdown, line_pages(locations, markdown))
        result = run_strategy(source, strategy)
    return prepare(markdown, locations, result["chunks"])


def prepare(markdown: str, locations: list | None, chunks: list[dict]) -> list[dict]:
    annotate([{"chunks": chunks}], markdown, [], locations)
    starts = [0] + [index + 1 for index, ch in enumerate(markdown) if ch == "\n"]
    out = []
    for chunk in chunks:
        item = {key: chunk[key] for key in KEEP if chunk.get(key) is not None}
        spans = chunk.get("source_spans") or []
        first = spans[0]["start"] if spans else chunk["start"]
        last = max((span["end"] for span in spans), default=chunk["end"])
        item["line"] = bisect_right(starts, first)
        item["line_end"] = bisect_right(starts, max(first, last - 1))
        item["text_key"] = text_key(item["text"])
        out.append(item)
    return out


class ChunkSettings:
    """설정 화면에서 고른 저장 청크 전략. 데이터 초기화(reset)는 settings/를 남긴다."""

    def __init__(self, root: Path):
        self.path = root / "settings" / "chunking.json"
        self.lock = threading.Lock()

    def current(self) -> tuple[dict, str]:
        """(전략, 출처: saved·default). 저장값을 읽을 수 없으면 기본 전략."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return clean_strategy(data["strategy"]), "saved"
        except (OSError, ValueError, KeyError, TypeError, ChunkingError):
            return clean_strategy(DEFAULT_STRATEGY), "default"

    def update(self, spec: dict | None) -> dict:
        """spec이 None이면 저장값을 지워 기본 전략으로 돌린다. 쓸 수 없는 전략은 ChunkingError."""
        strategy = None if spec is None else clean_strategy(spec)
        with self.lock:
            if strategy is None:
                self.path.unlink(missing_ok=True)
            else:
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps({"strategy": strategy}, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, self.path)
        return self.current()[0]

    def listing(self) -> dict:
        strategy, origin = self.current()
        default = clean_strategy(DEFAULT_STRATEGY)
        return {"strategy": strategy, "label": strategy_label(strategy), "origin": origin, "key": strategy_key(strategy),
                "default": default, "default_label": strategy_label(default)}


__all__ = ["DEFAULT_STRATEGY", "ChunkSettings", "build", "clean_strategy", "strategy_key", "strategy_label", "text_hash"]
