"""Office·SVG 문서가 실제로 참조하는 그림의 글자를 OCR 모델로 읽는 세션(같은 그림은 한 번만 읽는다).

문서를 훑는 동안 start()로 그림을 맡기면 모델 호출은 OCR 연결의 동시 호출 수까지 동시에 나가고, 끝에 finish()·description()을
문서 순서대로 불러 결과를 받는다. 그림 풀기와 한도 계산은 맡긴 스레드에서 해 순서가 매번 같다.
"""
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from hashlib import sha256
from io import BytesIO

from app.adapters.base import ParserError
from app.adapters.ocr import TRUNCATED_WARNING, ModelOcr, iter_frames
from app.notices import notice
from app.ocr_model import THINKING_ONLY


def ocr_evidence(inventory: dict) -> dict | None:
    """실행 근거에 남길 Office 그림 OCR 통계(보낸 그림이 있을 때만). left: OCR로 보내지 않아 글자를 읽지 못한 그림 수."""
    stats, images = inventory.get("ocr") or {}, inventory.get("images") or {}
    if not stats.get("attempted"):
        return None
    raster = images.get("raster", 0) + images.get("raster_in_svg", 0) - (stats["attempted"] - images.get("metafile_ocr", 0))
    return {**{key: stats.get(key, 0) for key in ("attempted", "recognized", "empty", "failed")},
            "left": max(0, raster) + images.get("metafile_unread", 0)}


def _done(value) -> Future:
    future: Future = Future()
    future.set_result(value)
    return future


class PictureOcr:
    def __init__(self, ocr: ModelOcr, describe: bool = False):
        self.ocr = ocr
        self.describing = describe  # 그림 설명(모델 생성)도 만든다
        self.cache: dict[bytes, Future] = {}          # 그림 → (프레임 글들, 오류, 끊김, 도식 연결)
        self.descriptions: dict[bytes, Future] = {}   # 그림 → 그림 설명
        self.stats = {"attempted": 0, "recognized": 0, "empty": 0, "failed": 0, "low_confidence": 0}
        self.errors: list[str] = []
        self.truncated: list[str] = []  # 답이 끊긴 그림의 위치
        self._pool: ThreadPoolExecutor | None = None
        self._pending: set[Future] = set()

    @property
    def explains(self) -> bool:
        """글자 말고도 설명이나 도식의 연결을 묻는 설정인지."""
        return self.describing or self.ocr.reads_links

    @property
    def applied(self) -> bool:
        return bool(self.stats["recognized"] or self.stats["empty"])

    def _submit(self, fn, *args) -> Future:
        if self.ocr.width <= 1:
            future: Future = Future()
            try:
                future.set_result(fn(*args))
            except BaseException as exc:  # noqa: BLE001 — 결과를 받을 때 다시 던진다
                future.set_exception(exc)
            return future
        if self._pool is None:
            self._pool = ThreadPoolExecutor(self.ocr.width, thread_name_prefix="picture-ocr")
        if len(self._pending) >= self.ocr.width:
            _, self._pending = wait(self._pending, return_when=FIRST_COMPLETED)
        future = self._pool.submit(fn, *args)
        self._pending.add(future)
        return future

    def _read_frames(self, frames):
        try:
            readings = [self.ocr.read(frame, kind="picture") for frame in frames]
        except Exception as exc:  # noqa: BLE001 — 그림 하나의 실패로 문서 전체를 멈추지 않는다
            return [], str(exc) if isinstance(exc, ParserError) else "그림 OCR 처리 실패", False, ""
        texts, cut = [reading.text.strip() for reading in readings], any(reading.truncated for reading in readings)
        return texts, THINKING_ONLY if cut and not any(texts) else None, cut, "\n".join(reading.links for reading in readings if reading.links)

    def _describe(self, frame) -> str:
        try:
            return self.ocr.describe(frame)
        except Exception:  # noqa: BLE001 — 설명은 보조다
            return ""

    def start(self, data: bytes) -> bytes:
        """그림을 맡긴다(같은 그림은 한 번만). 돌려준 열쇠로 finish()·description()을 부른다."""
        key = sha256(data).digest()
        if key in self.cache:
            return key
        try:
            frames = [frame for _, frame in iter_frames(BytesIO(data))]
        except Exception as exc:
            self.cache[key] = _done(([], str(exc) if isinstance(exc, ParserError) else "그림 OCR 처리 실패", False, ""))
            self.descriptions[key] = _done("")
            return key
        self.cache[key] = self._submit(self._read_frames, frames)
        if self.describing:
            # 여러 프레임이면 첫 프레임만 설명한다. 글자 읽기와 따로 동시에 묻는다.
            self.descriptions[key] = self._submit(self._describe, frames[0]) if frames else _done("")
        return key

    def finish(self, key: bytes, location: str) -> str:
        """맡긴 그림의 글(프레임마다 한 줄). 문서 순서대로 불러야 통계·오류 목록의 순서가 같다."""
        self.stats["attempted"] += 1
        frames, error, cut, _ = self.cache[key].result()
        if error:
            self.stats["failed"] += 1
            if len(self.errors) < 10:
                self.errors.append(f"{location}: {error}")
            return ""
        if cut and len(self.truncated) < 10:
            self.truncated.append(location)
        text = "\n".join(value for value in frames if value)
        self.stats["recognized" if text else "empty"] += 1
        if any(not value for value in frames) and text and len(self.errors) < 10:
            self.errors.append(f"{location}: 일부 프레임에서 글자를 인식하지 못했습니다.")
        return text

    def description(self, key: bytes) -> str:
        """그림 설명, 없으면 글자를 읽으며 함께 읽은 도식의 연결."""
        future = self.descriptions.get(key)
        return (future.result() if future else "") or (self.cache[key].result()[3] if key in self.cache else "")

    def read(self, data: bytes, location: str) -> str:
        return self.finish(self.start(data), location)

    def describe(self, data: bytes) -> str:
        """그림 설명(모델 생성). 같은 그림은 한 번만 묻는다. 여러 프레임이면 첫 프레임만."""
        key = sha256(data).digest()
        if key not in self.descriptions:
            try:
                frame = next(iter_frames(BytesIO(data)), None)
            except Exception:  # noqa: BLE001 — 설명은 보조다
                frame = None
            self.descriptions[key] = self._submit(self._describe, frame[1]) if frame else _done("")
        return self.description(key)

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=True, cancel_futures=True)
            self._pool = None
            self._pending.clear()

    def notes(self) -> list[str]:
        notes = self.ocr.notes()
        if self.truncated:
            notes.append(notice("ocr-cut", TRUNCATED_WARNING + ", ".join(self.truncated)))
        return notes
