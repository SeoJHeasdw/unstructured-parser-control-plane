"""모델 연결의 마지막 확인 결과. 확인할 때 쓴 값(주소·키·모델·방식)과 지금 값이 같을 때만 보여 준다."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import threading

USED = ("base_url", "api_key", "model_id", "reasoning", "protocol", "mode", "kind", "text_prompt", "table_prompt", "page_prompt")
KEPT = 16  # 자리마다 남기는 수. 임베딩은 모델마다 하나씩 쓴다.


def digest(conn) -> str:
    """응답에 영향을 주는 값의 지문. 이름과 동시 호출 수는 바꿔도 다시 확인할 필요가 없다."""
    return hashlib.sha256(json.dumps([getattr(conn, name, None) for name in USED]).encode()).hexdigest()


class CheckStore:
    def __init__(self, root: Path):
        self.path = root / "settings" / "checks.json"
        self.lock = threading.Lock()

    def read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def record(self, slot: str, conn, result: dict) -> dict:
        """결과를 남기고 그대로 돌려준다. 남기지 못해도 확인 결과는 보여야 하므로 쓰기 오류는 넘긴다."""
        key = digest(conn)
        with self.lock:
            data = self.read()
            items = data.get(slot) if isinstance(data.get(slot), dict) else {}
            items.pop(key, None)
            items[key] = {**result, "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            data[slot] = dict(list(items.items())[-KEPT:])
            tmp = self.path.with_suffix(".tmp")
            try:
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
            except OSError:
                pass
        return result

    def last(self, slot: str, conn) -> dict | None:
        items = self.read().get(slot)
        found = items.get(digest(conn)) if isinstance(items, dict) else None
        return found if isinstance(found, dict) else None
