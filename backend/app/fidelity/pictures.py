"""Office·SVG 문서가 실제로 참조하는 그림의 글자를 OCR 모델로 읽는 세션(같은 그림은 한 번만 읽는다)."""
from hashlib import sha256
from io import BytesIO

from app.adapters.base import ParserError
from app.adapters.ocr import TRUNCATED_WARNING, ImageBudget, ModelOcr, iter_frames
from app.ocr_model import THINKING_ONLY


class PictureOcr:
    def __init__(self, ocr: ModelOcr, describe: bool = False):
        self.ocr = ocr
        self.describing = describe  # 그림 설명(모델 생성)도 만든다
        self.descriptions: dict[bytes, str] = {}
        self.budget = ImageBudget()
        self.cache = {}
        self.stats = {"attempted": 0, "recognized": 0, "empty": 0, "failed": 0, "low_confidence": 0}
        self.errors: list[str] = []
        self.truncated: list[str] = []  # 답이 끊긴 그림의 위치

    @property
    def applied(self) -> bool:
        return bool(self.stats["recognized"] or self.stats["empty"])

    def read(self, data: bytes, location: str):
        key = sha256(data).digest()
        if key not in self.cache:
            try:
                readings = [self.ocr.read(frame) for _, frame in iter_frames(BytesIO(data), self.budget)]
                frames, cut = [reading.text.strip() for reading in readings], any(reading.truncated for reading in readings)
                self.cache[key] = (frames, THINKING_ONLY if cut and not any(frames) else None, cut)
            except Exception as exc:  # noqa: BLE001 — 그림 하나의 실패로 문서 전체를 멈추지 않는다
                reason = str(exc) if isinstance(exc, ParserError) else "그림 OCR 처리 실패"
                self.cache[key] = ([], reason, False)
        self.stats["attempted"] += 1
        frames, error, cut = self.cache[key]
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

    def describe(self, data: bytes) -> str:
        """그림 설명(모델 생성). 같은 그림은 한 번만 묻는다. 여러 프레임이면 첫 프레임만."""
        key = sha256(data).digest()
        if key not in self.descriptions:
            try:
                frame = next(iter_frames(BytesIO(data), self.budget), None)
                self.descriptions[key] = self.ocr.describe(frame[1]) if frame else ""
            except Exception:  # noqa: BLE001 — 설명은 보조다
                self.descriptions[key] = ""
        return self.descriptions[key]

    def notes(self) -> list[str]:
        notes = self.ocr.notes()
        if self.truncated:
            notes.append(TRUNCATED_WARNING + ", ".join(self.truncated))
        return notes
