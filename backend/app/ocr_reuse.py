"""한 번 읽은 그림의 OCR 답을 데이터 폴더에 남겨 다시 쓴다: 문서마다 되풀이되는 로고·양식·도식, 다시 시도하거나 다시 파싱하는 문서.

모델에 보내는 그림(PNG 바이트)·지시문·모델 ID·출력 한도가 모두 같을 때만 같은 그림으로 본다. 모델의 답을 정리하기 전 그대로 두어
정리 규칙이 바뀌면 다시 파싱할 때 새 규칙으로 정리한다. 여러 파서 프로세스가 함께 쓴다.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import sqlite3
import time

from app.ocr_model import OcrConnection, Reading

logger = logging.getLogger(__name__)
FILE = "ocr-readings.sqlite3"


def reading_key(conn: OcrConnection, prompt: str, limit: int, png: bytes) -> str:
    digest = hashlib.sha256("\0".join((conn.model_id, conn.kind, str(limit), prompt, "")).encode("utf-8"))
    digest.update(png)
    return digest.hexdigest()


class Readings:
    def __init__(self, runtime_dir: Path):
        self.path = runtime_dir / FILE

    def _open(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("CREATE TABLE IF NOT EXISTS readings (key TEXT PRIMARY KEY, text TEXT NOT NULL, model TEXT NOT NULL, read_at REAL NOT NULL) WITHOUT ROWID")
        return connection

    def get(self, key: str) -> Reading | None:
        if not self.path.is_file():
            return None
        try:
            connection = self._open()
            try:
                row = connection.execute("SELECT text, model FROM readings WHERE key=?", (key,)).fetchone()
            finally:
                connection.close()
        except sqlite3.Error as exc:
            logger.warning("Saved OCR readings unavailable (%s)", type(exc).__name__)
            return None
        return Reading(row[0], model=row[1]) if row else None

    def put(self, key: str, reading: Reading) -> None:
        """끊긴 답은 남기지 않는다: 다음에는 끝까지 읽을 수 있다."""
        if reading.truncated:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = self._open()
            try:
                with connection:
                    connection.execute("INSERT OR REPLACE INTO readings VALUES (?, ?, ?, ?)", (key, reading.text, reading.model, time.time()))
            finally:
                connection.close()
        except (sqlite3.Error, OSError) as exc:
            logger.warning("OCR reading was not saved (%s)", type(exc).__name__)
