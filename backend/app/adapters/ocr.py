"""이미지 파일과 문서 속 그림의 글자를 문서 OCR 모델로 읽는다.

OCR은 문서 OCR 모델만 쓴다. 라이브러리 OCR은 설치하지도 부르지도 않는다(tests/test_no_library_ocr.py).
- 모델 연결: app.ocr_model(OpenAI 호환 비전 API, 고객사 게이트웨이). 연결이 없으면 parser_unavailable.
- region 방식: 이미 설치된 Docling 레이아웃 모델로 영역(문단·제목·표·그림)을 나눠 영역마다 호출한다.
  Docling이나 레이아웃 모델이 없으면 그림 전체를 한 번 호출한다.
- page 방식: 그림(쪽) 전체를 한 번 호출한다(레이아웃까지 내는 쪽 단위 모델).
OCR 결과는 모델이 읽은 것이므로 항상 원본 대조가 필요하다는 경고를 남긴다(품질을 부풀리지 않는다).
"""
from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from importlib.util import find_spec
import io
import logging
import re
import threading

from app.adapters.base import ParsedDocument, ParserError
from app.config import Settings
from app.connection_store import stored_environ
from app.docling_models import LAYOUT_FILES, missing_files
from app.formats import IMAGE_FORMATS
from app.models import ResultLocation
from app.notices import notice
from app.ocr_model import THINKING_ONLY, OcrConnection, OcrError, choose_method, cut_repetition, load_ocr, normalize, recognize

logger = logging.getLogger(__name__)

MODEL_HELP = ("OCR 모델이 연결되지 않았습니다. 라이브러리 OCR(EasyOCR 등)은 쓰지 않으며, 콘솔 '모델 연결'이나 "
              ".env의 OCR_BASE_URL·OCR_MODEL로 문서 OCR 모델을 연결하면 스캔·그림 글자를 읽습니다.")
OCR_READ_WARNING = notice("ocr-read", "OCR 모델로 읽은 결과입니다. 모델이 읽은 글자는 원본과 대조가 필요합니다.")
REPEAT_WARNING = notice("ocr-repeat", "OCR 결과에서 같은 구절이 되풀이되는 부분을 잘라냈습니다. 원본과 대조가 필요합니다.")
TRUNCATED_WARNING = "OCR 모델의 답이 출력 한도에서 끊겨 뒷부분이 빠졌을 수 있습니다: "
GENERAL_WARNING = notice("ocr-general", "문서 OCR 전용이 아닌 범용 비전 모델로 읽었습니다. 그럴듯한 값을 지어낼 수 있어 숫자·단위를 원본과 대조해야 합니다.")
# 그림 설명(파싱 옵션 image_description): 모델이 만든 글이라 원본 글자와 섞지 않고 표시를 붙인다.
DESCRIPTION_LABEL = "[그림 설명 · 모델 생성]"
DESCRIBE_PROMPT = ("이 그림을 문서 검색에 쓸 수 있게 짧게 설명하세요. 보이는 것만 쓰고 추측·판단·평가(정상, 양호 등)는 쓰지 마세요. "
                   "그림 속 글자를 그대로 옮겨 적는 일은 따로 하므로 설명에 꼭 필요한 이름만 쓰세요. "
                   "사진이면 무엇이 찍혔는지 한두 문장으로. 도식·흐름도면 상자와 연결을 'A → B' 형식으로 한 줄에 하나씩. "
                   "차트면 종류, 축 이름, 계열 이름. 로고·아이콘·장식뿐이면 '장식'이라고만 쓰세요.")
DESCRIPTION_NOTE = ("그림 설명 {count}개는 모델이 만든 글입니다(원본 글자가 아님). '" + DESCRIPTION_LABEL
                    + "'로 표시했고 자동 대조의 숫자 검사에서 뺍니다. 검색에 쓰기 전에 원본 그림과 대조해 주세요.")
DESCRIPTION_UNAVAILABLE = notice("other", "그림 설명을 켰지만 OCR 모델이 연결되지 않아 만들지 않았습니다.")
_DECORATIVE = re.compile(r"^[\s'\"“”‘’(]*장식[\s.。'\"“”‘’)]*$")


def wants_description(settings: Settings, options: dict | None) -> bool:
    """파싱 옵션(image_description)이 있으면 그것, 없으면 서버 기본값."""
    value = (options or {}).get("image_description")
    return value == "on" if value in ("on", "off") else settings.image_description


def description_block(text: str) -> str:
    """'> [그림 설명 · 모델 생성] …' 한 줄(여러 줄은 ' / '로 잇는다). 표시가 줄마다 있어야 대조·검색이 원본 글자와 가른다."""
    lines = [line.strip().lstrip("-*• ").strip() for line in text.strip().splitlines() if line.strip()]
    return f"> {DESCRIPTION_LABEL} " + " / ".join(line for line in lines if line)


MAX_FRAME_PIXELS = 32_000_000
MAX_PIXELS = 160_000_000
MAX_FRAMES = 128
MAX_SIDE = 2400  # 모델에 보내기 전 긴 변 상한(전송량·처리 시간). 영역 자르기는 원본 해상도에서 한다.
PAD = 8


@dataclass
class ImageBudget:
    frames: int = 0
    pixels: int = 0

    def charge(self, width: int, height: int) -> None:
        area = width * height
        if area > MAX_FRAME_PIXELS or self.frames >= MAX_FRAMES or self.pixels + area > MAX_PIXELS:
            raise ParserError("이미지 프레임 또는 전체 픽셀 수가 OCR 처리 한도를 초과했습니다.", code="limit_exceeded")
        self.frames += 1
        self.pixels += area


def _rgb(image):
    from PIL import Image
    if image.mode == "RGB":
        return image
    rgba = image.convert("RGBA")
    flat = Image.new("RGB", rgba.size, "white")
    flat.paste(rgba, mask=rgba.getchannel("A"))
    return flat


def _png(image) -> bytes:
    image = _rgb(image)
    longest = max(image.size)
    if longest > MAX_SIDE:
        ratio = MAX_SIDE / longest
        image = image.resize((max(1, round(image.width * ratio)), max(1, round(image.height * ratio))))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def layout_ready(settings: Settings) -> bool:
    """레이아웃 모델을 쓸 수 있는지(파일과 패키지만 본다, 모델을 올리지 않음)."""
    return find_spec("docling") is not None and not missing_files(settings.docling_artifacts, LAYOUT_FILES)


class Layout:
    """Docling 레이아웃 모델(오프라인)만 돌려 영역을 얻는다. 글자는 읽지 않는다."""

    _shared: dict = {}
    _guard = threading.Lock()

    def __init__(self, settings: Settings):
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import LayoutOptions, PdfPipelineOptions
        from docling.document_converter import DocumentConverter, ImageFormatOption
        options = PdfPipelineOptions(artifacts_path=settings.docling_artifacts, do_ocr=False, do_table_structure=False,
                                     enable_remote_services=False, allow_external_plugins=False,
                                     layout_options=LayoutOptions(keep_empty_clusters=True, skip_cell_assignment=True))
        self.converter = DocumentConverter(allowed_formats=[InputFormat.IMAGE],
                                           format_options={InputFormat.IMAGE: ImageFormatOption(pipeline_options=options)})
        self.lock = threading.Lock()

    @classmethod
    def get(cls, settings: Settings) -> "Layout | None":
        if missing_files(settings.docling_artifacts, LAYOUT_FILES):
            return None
        with cls._guard:
            key = str(settings.docling_artifacts)
            if key not in cls._shared:
                try:
                    cls._shared[key] = cls(settings)
                except Exception as exc:  # noqa: BLE001 — Docling이 없으면 그림 전체 호출로 대신한다
                    logger.warning("Layout model unavailable (%s)", type(exc).__name__)
                    cls._shared[key] = None
            return cls._shared[key]

    def regions(self, image) -> list[tuple[str, tuple[int, int, int, int]]]:
        """(종류, 원본 픽셀 상자) 목록. 큰 영역에 대부분 들어가는 작은 영역은 뺀다(표 안 글자 중복 방지)."""
        from docling.datamodel.base_models import DocumentStream
        buffer = io.BytesIO()
        _rgb(image).save(buffer, format="PNG")
        buffer.seek(0)
        with self.lock:
            page = self.converter.convert(DocumentStream(name="page.png", stream=buffer)).pages[0]
        scale = image.width / page.size.width
        boxes = []
        for cluster in page.predictions.layout.clusters:
            box = cluster.bbox
            boxes.append((str(getattr(cluster.label, "value", cluster.label)),
                          (int(box.l * scale), int(box.t * scale), int(box.r * scale), int(box.b * scale))))
        return _ordered(_drop_contained(boxes), image.width)


def _area(box) -> int:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _drop_contained(boxes):
    kept = []
    for index, (label, box) in enumerate(boxes):
        area = _area(box)
        inside = False
        for other_index, (_, other) in enumerate(boxes):
            if other_index == index or _area(other) <= area:
                continue
            overlap = _area((max(box[0], other[0]), max(box[1], other[1]), min(box[2], other[2]), min(box[3], other[3])))
            if area and overlap / area > 0.8:
                inside = True
                break
        if not inside and area:
            kept.append((label, box))
    return kept


def _ordered(boxes, width: int):
    """단 구분 읽기 순서: 폭 60%를 넘는 영역은 띠 경계, 그 사이 좁은 영역은 왼쪽 단 → 오른쪽 단."""
    result, band = [], []

    def flush():
        band.sort(key=lambda item: (0 if (item[1][0] + item[1][2]) / 2 < width / 2 else 1, item[1][1]))
        result.extend(band)
        band.clear()

    for item in sorted(boxes, key=lambda item: (item[1][1], item[1][0])):
        if item[1][2] - item[1][0] > 0.6 * width:
            flush()
            result.append(item)
        else:
            band.append(item)
    flush()
    return result


@dataclass
class OcrText:
    text: str
    regions: int
    repeated: bool
    truncated: bool = False


class ModelOcr:
    """한 문서를 처리하는 동안 쓰는 OCR 세션. 연결 설정은 만들 때 한 번 읽는다."""

    def __init__(self, settings: Settings, conn: OcrConnection | None = None):
        self.settings = settings
        self.conn = conn or load_ocr(stored_environ(settings.runtime_dir))
        self.method = choose_method(self.conn, layout_ready(settings))
        self.calls = 0
        self.served: set[str] = set()  # 게이트웨이가 응답에 적은 모델 이름
        self.described = 0             # 만든 그림 설명 수
        self.describe_failed = 0
        # 쪽·그림·영역을 여러 스레드에서 읽어도 게이트웨이로 동시에 나가는 요청은 연결의 동시 호출 수까지다.
        self.width = self.conn.concurrency
        self._slots = threading.BoundedSemaphore(self.width)
        self._count = threading.Lock()

    @property
    def configured(self) -> bool:
        return self.conn.configured

    @property
    def version(self) -> str:
        return f"{self.name[:100]}/{self.method.mode}"

    @property
    def name(self) -> str:
        """설정한 모델 ID. 게이트웨이가 다른 이름으로 답했으면 '설정 ID → 응답 모델'."""
        asked = self.conn.model_id.rsplit("/", 1)[-1]
        others = sorted(name.rsplit("/", 1)[-1] for name in self.served if name.rsplit("/", 1)[-1] != asked)
        return f"{asked} → {', '.join(others)}" if others else asked

    def notes(self) -> list[str]:
        """이 세션으로 실제로 읽은 결과에 붙일 모델 관련 경고."""
        notes = [GENERAL_WARNING] if self.conn.kind == "general" and self.calls else []
        if self.described:
            notes.append(notice("other", DESCRIPTION_NOTE.format(count=self.described)))
        if self.describe_failed:
            notes.append(notice("other", f"그림 설명 {self.describe_failed}개는 모델 호출이 실패해 만들지 못했습니다."))
        return notes

    def _call(self, image, prompt: str) -> OcrText:
        png = _png(image)
        with self._slots:
            reading = recognize(self.conn, png, prompt)
        with self._count:
            self.calls += 1
            if reading.model:
                self.served.add(reading.model)
        text, repeated = cut_repetition(normalize(reading.text))
        return OcrText(text, 1, repeated, reading.truncated)

    def describe(self, image) -> str:
        """그림 설명(모델 생성). 장식뿐이거나 호출이 실패하면 빈 글(설명은 보조라 문서 처리를 멈추지 않고 notes에 센다)."""
        try:
            text = self._call(_rgb(image), DESCRIBE_PROMPT).text.strip()
        except OcrError:
            with self._count:
                self.describe_failed += 1
            return ""
        if not text or _DECORATIVE.match(text):
            return ""
        with self._count:
            self.described += 1
        return text

    def read(self, image) -> OcrText:
        """그림 한 장(쪽 하나)을 읽는다. 호출 실패는 ParserError로 바꾼다."""
        image = _rgb(image)
        try:
            if self.method.mode == "page":
                return self._call(image, self.method.prompt)
            layout = Layout.get(self.settings)
            regions = layout.regions(image) if layout else []
            if not regions:
                return self._call(image, self.method.prompt)
            crops = []
            for label, (left, top, right, bottom) in regions:
                crop = image.crop((max(0, left - PAD), max(0, top - PAD), min(image.width, right + PAD), min(image.height, bottom + PAD)))
                crops.append((crop, self.conn.table_prompt if label == "table" else self.conn.text_prompt))
            with ThreadPoolExecutor(min(self.width, len(crops))) as pool:
                results = list(pool.map(lambda job: self._call(*job), crops))
            parts = [result.text for result in results if result.text.strip()]
            return OcrText("\n\n".join(parts), len(crops), any(result.repeated for result in results), any(result.truncated for result in results))
        except OcrError as exc:
            raise ParserError(str(exc), code="parse_failed") from exc


def ordered_map(fn, items, width: int):
    """items를 호출한 스레드에서 차례로 꺼내(pdfium 렌더링은 스레드에 안전하지 않다) fn을 width개까지 동시에 돌리고,
    넣은 순서대로 (항목, 결과)를 낸다. 앞선 항목의 예외는 그 자리에서 다시 던지고 아직 시작하지 않은 일은 취소한다."""
    if width <= 1:
        for item in items:
            yield item, fn(item)
        return
    pool = ThreadPoolExecutor(width, thread_name_prefix="ocr")
    pending: deque = deque()
    try:
        for item in items:
            pending.append((item, pool.submit(fn, item)))
            if len(pending) >= width * 2:  # 렌더링한 쪽 그림이 메모리에 쌓이지 않게 앞에서부터 받는다
                first, future = pending.popleft()
                yield first, future.result()
        while pending:
            first, future = pending.popleft()
            yield first, future.result()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def iter_frames(source, budget: ImageBudget, expected: str | None = None):
    """(쪽 번호, PIL 그림). 확장자와 실제 형식이 다르면 format_mismatch, 한도를 넘으면 limit_exceeded."""
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ParserError("이미지를 읽으려면 Docling 환경(Pillow)이 필요합니다.", code="parser_unavailable") from exc
    try:
        with Image.open(source, formats=list(set(IMAGE_FORMATS.values()))) as image:
            if expected and image.format != expected:
                raise ParserError("확장자와 실제 이미지 형식이 다릅니다.", code="format_mismatch")
            index = 0
            while True:
                budget.charge(*image.size)
                yield index + 1, ImageOps.exif_transpose(image).copy()
                index += 1
                try:
                    image.seek(index)
                except EOFError:
                    break
    except ParserError:
        raise
    except Image.DecompressionBombError as exc:
        raise ParserError("이미지 해상도가 처리 한도를 초과했습니다.", code="limit_exceeded") from exc
    except (ValueError, OSError, SyntaxError) as exc:
        raise ParserError("이미지 형식 또는 프레임을 읽을 수 없습니다.", code="format_unrecognized") from exc


def parse_image(path, extension: str, settings: Settings, options: dict | None = None) -> ParsedDocument:
    ocr = ModelOcr(settings)
    if not ocr.configured:
        raise ParserError(MODEL_HELP, code="parser_unavailable")
    describe = wants_description(settings, options)
    parts, locations, empty, repeated, truncated = [], [], [], [], []
    line = 1
    for page, frame in iter_frames(path, ImageBudget(), IMAGE_FORMATS[extension]):
        result = ocr.read(frame)
        if result.repeated:
            repeated.append(page)
        if result.truncated:
            truncated.append(page)
        text = result.text.strip()
        if not text:
            empty.append(page)
        if describe:
            summary = ocr.describe(frame)
            if summary:
                text = (text or "_(그림 속 글자 없음)_") + "\n\n" + description_block(summary)
        if not text:
            continue
        end = line + text.count("\n")
        locations.append(ResultLocation(start_line=line, end_line=end, page=page))
        parts.append(text)
        line = end + 2
    if not parts:
        if truncated:  # 글자 없는 사진과 구별한다: 모델이 답을 끝내지 못한 실패
            raise ParserError(THINKING_ONLY, code="parse_failed")
        raise ParserError("이미지에서 글자를 찾지 못했습니다.", code="no_text")
    warnings = [OCR_READ_WARNING, *ocr.notes()]
    if truncated:
        warnings.append(notice("ocr-cut", TRUNCATED_WARNING + "프레임 " + ", ".join(map(str, truncated))))
    if empty:
        warnings.append(notice("ocr-empty", "글자를 인식하지 못한 프레임: " + ", ".join(map(str, empty))))
    if repeated:
        warnings.append(REPEAT_WARNING)
    evidence = {"kind": "image", "image_description": "on" if describe else "off"}
    return ParsedDocument("\n\n".join(parts), "ocr-model", ocr.version, True, locations, warnings, evidence=evidence)
