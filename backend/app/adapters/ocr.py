"""이미지 파일과 문서 속 그림의 글자를 문서 OCR 모델(app.ocr_model)로 읽는다. 연결이 없으면 parser_unavailable.

- region 방식: 이미 설치된 Docling 레이아웃 모델로 영역(문단·제목·표·그림)을 나눠 영역마다 호출한다.
  Docling이나 레이아웃 모델이 없으면 그림 전체를 한 번 호출한다.
- page 방식: 그림(쪽) 전체를 한 번 호출한다(레이아웃까지 내는 쪽 단위 모델).
"""
from __future__ import annotations

from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import base64
from dataclasses import dataclass, replace
from importlib.util import find_spec
import io
import logging
import re
import threading
import time

from app import ocr_model
from app.adapters.base import ParsedDocument, ParserError
from app.config import Settings
from app.connection_store import stored_environ
from app.docling_models import LAYOUT_FILES, missing_files
from app.formats import IMAGE_FORMATS
from app.models import ResultLocation
from app.notices import notice
from app.ocr_model import MAX_TOKENS, TEST_PNG, THINKING_ONLY, OcrConnection, OcrError, choose_method, cut_repetition, load_models, normalize, recognize
from app.ocr_reuse import Readings, reading_key
from app.ocr_slots import slot
from app.ocr_timing import OcrCall, timing_summary
from app.parse_policy import BY_KEY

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


# 문서 속 그림을 범용 비전 모델로 읽을 때 쪽 지시문 뒤에 붙인다. 쪽 전체 스캔에는 붙이지 않는다: 지시문이 길어지면 일반 글자를 다르게 읽는 일이 있다.
LINKS_PROMPT = (" 상자나 기호가 선·화살표로 이어진 도식(흐름도·구성도·계통도·조직도)이 있을 때만, 글자를 다 적은 뒤 마지막에 '[연결]'이라고 한 줄 쓰고 그 아래에 "
                "그려진 연결을 'A → B' 형식으로 한 줄에 하나씩 적으세요. 선 위에 글자가 있으면 'A →(예) B'처럼 적으세요. 그려지지 않은 연결은 적지 마세요. "
                "도식이 없으면 '[연결]'을 쓰지 마세요.")
_LINKS_LINE = re.compile(r"^\W*\[연결\]\W*$", re.M)
_ARROW = re.compile(r"\s*(?:→|->|⟶|➔|➜)\s*")
_ARROW_LABEL = re.compile(r"^\([^()]*\)\s*(?=\S)")
_UNREADABLE = re.compile(r"(?:\[\?\]\s*)+")  # 읽을 수 없다는 표시뿐인 답


def description_mode(settings: Settings, options: dict | None) -> str:
    """그림 설명(파싱 옵션 image_description): off(글자만) · diagram(도식이면 그려진 연결도) · on(그림마다 설명). 없으면 서버 기본값."""
    value = (options or {}).get("image_description")
    return value if value in BY_KEY["image_description"].values else "on" if settings.image_description else BY_KEY["image_description"].default


def wants_description(settings: Settings, options: dict | None) -> bool:
    return description_mode(settings, options) == "on"


def split_links(text: str) -> tuple[str, list[str]]:
    """모델 답 → (그림 속 글자, 도식의 연결). 연결은 양 끝 글자가 모두 읽은 글자에 있는 줄만 남긴다.
    이어진 곳이 하나뿐이면 버린다: 도식이 아닌 사진·화면 캡처에서 모델이 하나쯤 지어낸다."""
    mark = _LINKS_LINE.search(text)
    if not mark:
        return text, []
    body = text[:mark.start()].strip()
    seen = re.sub(r"[\s|]", "", body)
    links, joints = [], 0
    for line in text[mark.end():].splitlines():
        line = line.strip().lstrip("-*•").strip()
        ends = _ARROW.split(line)
        if len(ends) > 1 and all((end := re.sub(r"[\s|]", "", part)) and (end in seen or re.sub(r"[\s|]", "", _ARROW_LABEL.sub("", part)) in seen)
                                 for part in ends) and line not in links:
            links.append(line)
            joints += len(ends) - 1
    return body, links if joints > 1 else []


def description_block(text: str) -> str:
    """'> [그림 설명 · 모델 생성] …' 한 줄(여러 줄은 ' / '로 잇는다). 표시가 줄마다 있어야 대조·검색이 원본 글자와 가른다."""
    lines = [line.strip().lstrip("-*• ").strip() for line in text.strip().splitlines() if line.strip()]
    return f"> {DESCRIPTION_LABEL} " + " / ".join(line for line in lines if line)


RENDER_PIXELS = 32_000_000  # 이보다 큰 PDF 쪽·화면 그림은 거절하지 않고 이 크기로 줄여 그린다
MAX_SIDE = 2400  # 모델에 보내기 전 긴 변 상한(전송량·처리 시간). 영역 자르기는 원본 해상도에서 한다.
PAD = 8


def fit_pixels(image, pixels: int):
    """화소 수가 pixels를 넘으면 비율을 지켜 줄인다."""
    if image.width * image.height > pixels:
        ratio = (pixels / (image.width * image.height)) ** 0.5
        return image.resize((max(1, int(image.width * ratio)), max(1, int(image.height * ratio))))
    return image


def _backdrop(rgba) -> str:
    """투명 배경 뒤에 깔 색. 흰 글자·선으로 그린 그림(어두운 화면에서 내보낸 도식)은 흰 바탕에서 사라진다."""
    alpha = rgba.getchannel("A")
    if alpha.getextrema()[0] > 127:
        return "white"
    shades = rgba.convert("L").histogram(alpha.point(lambda value: 255 if value > 127 else 0))
    drawn = sum(shades)
    if not drawn or sum(shades[225:]) < 0.1 * drawn:
        return "white"
    return "#303030" if sum(shades[:96]) < 0.01 * drawn else "#808080"  # 검은 것과 흰 것이 섞였으면 둘 다 보이는 회색


def _rgb(image):
    from PIL import Image
    if image.mode == "RGB":
        return image
    rgba = image.convert("RGBA")
    flat = Image.new("RGB", rgba.size, _backdrop(rgba))
    flat.paste(rgba, mask=rgba.getchannel("A"))
    return flat


def _scan_channels(image):
    red, green, blue = image.split()
    return red if red == green == blue else image


def _png(image, *, scan: bool = False) -> bytes:
    image = _rgb(image)
    longest = max(image.size)
    if longest > MAX_SIDE:
        ratio = MAX_SIDE / longest
        image = image.resize((max(1, round(image.width * ratio)), max(1, round(image.height * ratio))))
    if scan:
        image = _scan_channels(image)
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
    links: str = ""  # 도식의 연결(모델이 읽은 것). 줄마다 하나


class PictureUnread(ParserError):
    """게이트웨이는 답하는데 이 그림만 읽지 못했다(시간 초과, 거절). 문서의 나머지는 그대로 쓴다."""


FRESH_OCR = "ocr_fresh"  # 사람이 화면에서 다시 파싱한 문서: 남겨 둔 답을 쓰지 않고 모델에 새로 묻는다(파서에 넘기는 옵션)
PROBE_SECONDS = 60


class ModelOcr:
    """한 문서를 처리하는 동안 쓰는 OCR 세션. 연결 설정은 만들 때 한 번 읽는다."""

    def __init__(self, settings: Settings, conn: OcrConnection | None = None, options: dict | None = None):
        self.settings = settings
        # conn: 비전 모델(도식 연결·표·설명·다시 읽기). reader: 글자를 읽는 모델(문서 OCR 모델을 따로 연결하지 않았으면 conn).
        self.conn, self.reader = (conn, conn) if conn else load_models(stored_environ(settings.runtime_dir))
        self.split = self.reader is not self.conn
        self.method = choose_method(self.reader, layout_ready(settings))
        self.calls = 0
        self._timings: list[OcrCall] = []
        self.served: dict[str, set[str]] = {}  # 설정한 모델 ID → 게이트웨이가 응답에 적은 모델 이름
        self.described = 0             # 만든 그림 설명 수
        self.describe_failed = 0
        self.links_failed = 0
        # 쪽·그림·영역을 여러 스레드에서 읽어도 게이트웨이로 동시에 나가는 요청은 연결의 동시 호출 수까지다.
        self.width = self.reader.concurrency
        self._slots = threading.BoundedSemaphore(self.width)
        self._count = threading.Lock()
        self._readings = Readings(settings.runtime_dir) if settings.ocr_reuse else None
        self._fresh = bool((options or {}).get(FRESH_OCR))
        self.reads_links = self.conn.kind == "general" and description_mode(settings, options) == "diagram"
        self.reused = 0                # 남겨 둔 답을 쓴 그림 수
        self.unread: list[tuple[int | None, str]] = []  # 이 그림만 읽지 못한 쪽과 이유
        self._probe = threading.Lock()
        self._answered: dict[OcrConnection, float] = {}  # 모델마다 마지막으로 답한 시각
        self._down: OcrError | None = None

    @property
    def configured(self) -> bool:
        return self.reader.configured

    @property
    def version(self) -> str:
        return f"{self.name[:100]}/{self.method.mode}"

    @property
    def name(self) -> str:
        """글자를 읽는 모델의 ID. 게이트웨이가 다른 이름으로 답했으면 '설정 ID → 응답 모델'."""
        return self._label(self.reader)

    @property
    def judge_name(self) -> str:
        """표·도식·설명·다시 읽기를 맡는 모델의 ID."""
        return self._label(self.conn)

    def _label(self, conn: OcrConnection) -> str:
        asked = conn.model_id.rsplit("/", 1)[-1]
        others = sorted({name.rsplit("/", 1)[-1] for name in self.served.get(conn.model_id, ())} - {asked})
        return f"{asked} → {', '.join(others)}" if others else asked

    def notes(self) -> list[str]:
        """이 세션으로 실제로 읽은 결과에 붙일 모델 관련 경고."""
        notes = [GENERAL_WARNING] if self.reader.kind == "general" and self.calls else []
        if self.described:
            notes.append(notice("other", DESCRIPTION_NOTE.format(count=self.described)))
        if self.describe_failed:
            notes.append(notice("other", f"그림 설명 {self.describe_failed}개는 모델 호출이 실패해 만들지 못했습니다."))
        if self.links_failed:
            notes.append(notice("other", f"도식 연결 {self.links_failed}개 그림은 모델 호출이 실패해 만들지 못했습니다."))
        return notes

    def timing_evidence(self) -> dict:
        if not self.configured and not self._timings:
            return {}
        timing = timing_summary(self._timings, self.width) if self._timings else {"calls": 0}
        return {"ocr_timing": {**timing, "reused": self.reused} if self.reused else timing}

    def unread_notes(self, what: str) -> list[str]:
        """이 그림만 읽지 못한 쪽·프레임의 경고. what: 'PDF 쪽'처럼 번호가 가리키는 것."""
        if not self.unread:
            return []
        places = ", ".join(map(str, sorted({page for page, _ in self.unread if page is not None})))
        return [notice("ocr-fail", f"OCR 모델이 읽지 못한 {what}: {places} ({len(self.unread)}건). 게이트웨이는 답하는데 그 그림에서만 실패했습니다: "
                       f"{self.unread[-1][1]} 그 그림의 글자는 결과에 없으니 원본에서 확인해 주세요.")]

    def _alive(self, since: float, conn: OcrConnection) -> bool:
        """since 뒤에 다른 요청이 답을 받았거나 작은 확인 그림에 답하면 게이트웨이는 살아 있다."""
        with self._probe:
            if self._answered.get(conn, float("-inf")) < since:
                try:
                    recognize(conn, base64.b64decode(TEST_PNG), choose_method(conn, False).prompt, max_tokens=16, attempts=1, timeout=PROBE_SECONDS)
                except OcrError:
                    return False
                self._answered[conn] = time.monotonic()
            return True

    def _failure(self, exc: OcrError, since: float, page: int | None, quiet: bool = False, conn: OcrConnection | None = None) -> ParserError:
        """게이트웨이 장애면 남은 그림도 묻지 않고 문서를 멈춘다. 이 그림만의 실패면 PictureUnread로 적고 문서를 이어 간다.
        quiet: 답이 없어도 빠지는 글이 없는 물음이라 읽지 못한 쪽으로 적지 않는다."""
        if self._down is None and self._alive(since, conn or self.reader):
            if ocr_model.is_transient(exc.status):
                ocr_model.blame_picture()
            if not quiet:
                with self._count:
                    self.unread.append((page, str(exc)))
            return PictureUnread(str(exc), code="parse_failed")
        self._down = self._down or exc
        return ParserError(str(exc), code="parse_failed")

    def _reading(self, image, prompt: str, page: int | None, kind: str, conn: OcrConnection | None = None) -> ocr_model.Reading:
        conn = conn or self.reader
        png = _png(image, scan=page is not None and kind == "page")
        key = reading_key(conn, prompt, MAX_TOKENS[conn.kind], png) if self._readings else ""
        reading = None
        if self._readings and not self._fresh:
            reading = self._readings.get(key) or self._readings.earlier(conn, reading_key(conn, prompt, MAX_TOKENS[conn.kind], png, address=False))
        if reading is None:
            reading = self._ask(png, prompt, page, kind, conn)
            if self._readings:
                self._readings.put(key, reading)
        else:
            with self._count:
                self.reused += 1
        if reading.model:
            with self._count:
                self.served.setdefault(conn.model_id, set()).add(reading.model)
        return reading

    def _call(self, image, prompt: str, page: int | None = None, kind: str = "page", conn: OcrConnection | None = None) -> OcrText:
        reading = self._reading(image, prompt, page, kind, conn or self.reader)
        with self._count:
            self.calls += 1
        text, repeated = cut_repetition(normalize(reading.text))
        return OcrText("" if _UNREADABLE.fullmatch(text) else text, 1, repeated, reading.truncated)

    def _ask(self, png: bytes, prompt: str, page: int | None, kind: str, conn: OcrConnection) -> ocr_model.Reading:
        trace = OcrCall(page, kind) if page is not None else None
        with self._slots, slot(self.settings.work, self.width, ocr_model.on_attempt):
            if self._down:
                raise self._down
            try:
                reading = recognize(conn, png, prompt, trace=trace)
            finally:
                if trace and trace.attempts:
                    with self._count:
                        self._timings.append(trace)
        self._answered[conn] = time.monotonic()
        return reading

    def describe(self, image, *, page: int | None = None) -> str:
        """그림 설명(모델 생성). 장식뿐이거나 호출이 실패하면 빈 글(설명은 보조라 문서 처리를 멈추지 않고 notes에 센다)."""
        try:
            text = self._call(_rgb(image), DESCRIBE_PROMPT, page, "description", self.conn).text.strip()
        except OcrError:
            with self._count:
                self.describe_failed += 1
            return ""
        if not text or _DECORATIVE.match(text):
            return ""
        with self._count:
            self.described += 1
        return text

    def table(self, image, *, page: int | None = None) -> str:
        """표 그림을 읽은 모델의 답 그대로. 줄과 칸을 나누는 데만 쓰므로 실패하거나 끊겨도 문서 처리를 멈추지 않고 빈 글을 낸다."""
        whole = any(name in self.conn.model_id.lower() for name in ocr_model.PAGE_MODELS)
        started = time.monotonic()
        try:
            reading = self._reading(_rgb(image), self.conn.page_prompt if whole else self.conn.table_prompt, page, "table", self.conn)
        except OcrError as exc:
            self._failure(exc, started, None, quiet=True, conn=self.conn)
            return ""
        return "" if reading.truncated else reading.text

    def _links(self, image, text: str, page: int | None) -> str:
        """비전 모델이 본 도식의 연결. 양 끝 글자가 문서 OCR 모델이 읽은 글자에 있는 것만 남긴다."""
        try:
            answer = self._call(image, choose_method(self.conn, False).prompt + LINKS_PROMPT, page, "description", self.conn).text
        except OcrError:
            with self._count:
                self.links_failed += 1
            return ""
        mark = _LINKS_LINE.search(answer)
        links = split_links(text + "\n" + answer[mark.start():])[1] if mark else []
        if links:
            with self._count:
                self.described += 1
        return "도식 연결: " + "\n".join(links) if links else ""

    def reread(self, image) -> OcrText:
        """의심점의 자리를 다시 읽는다. 문서 OCR 모델을 따로 연결했으면 글을 읽지 않은 비전 모델에 묻는다."""
        if not self.split:
            return self.read(image, kind="reread")
        started = time.monotonic()
        try:
            return self._call(_rgb(image), choose_method(self.conn, False).prompt, None, "reread", self.conn)
        except OcrError as exc:
            raise self._failure(exc, started, None, conn=self.conn) from exc

    def read(self, image, *, page: int | None = None, kind: str = "page") -> OcrText:
        """그림 한 장(쪽 하나)을 읽는다. 호출 실패는 ParserError, 이 그림만의 실패는 PictureUnread."""
        started = time.monotonic()
        image = _rgb(image)
        links_apart = self.split and self.reads_links and kind == "picture"
        try:
            if not self.split and self.method.mode == "page" and self.reads_links and kind == "picture":
                found = self._call(image, self.method.prompt + LINKS_PROMPT, page, kind)
                text, links = split_links(found.text)
                if links:
                    with self._count:
                        self.described += 1
                return replace(found, text=text, links="도식 연결: " + "\n".join(links) if links else "")
            found = self._read(image, page, kind)
        except OcrError as exc:
            raise self._failure(exc, started, page) from exc
        if links_apart and found.text.strip():
            return replace(found, links=self._links(image, found.text, page))
        return found

    def _read(self, image, page: int | None, kind: str) -> OcrText:
        if self.method.mode == "page":
            return self._call(image, self.method.prompt, page, kind)
        layout = Layout.get(self.settings)
        regions = layout.regions(image) if layout else []
        if not regions:
            return self._call(image, self.method.prompt, page, kind)
        crops = []
        for label, (left, top, right, bottom) in regions:
            crop = image.crop((max(0, left - PAD), max(0, top - PAD), min(image.width, right + PAD), min(image.height, bottom + PAD)))
            crops.append((crop, self.reader.table_prompt if label == "table" else self.reader.text_prompt))
        with ThreadPoolExecutor(min(self.width, len(crops))) as pool:
            results = list(pool.map(lambda job: self._call(*job, page=page, kind=kind), crops))
        parts = [result.text for result in results if result.text.strip()]
        return OcrText("\n\n".join(parts), len(crops), any(result.repeated for result in results), any(result.truncated for result in results))

    def read_or_skip(self, image, *, page: int | None = None, kind: str = "page") -> OcrText:
        """read와 같지만 이 그림만의 실패는 빈 글로 두고 unread에 남긴다."""
        try:
            return self.read(image, page=page, kind=kind)
        except PictureUnread:
            return OcrText("", 0, False)


def ordered_map(fn, items, width: int):
    """PDFium 렌더링은 스레드에 안전하지 않아 호출한 스레드에서만 한다.
    끝난 작업 자리에 다음 그림을 넣고, 입력 그림을 뺀 결과와 예외는 원본 순서로 낸다."""
    if width <= 1:
        yield from map(fn, items)
        return
    pool = ThreadPoolExecutor(width, thread_name_prefix="ocr")
    pending = set()
    ordered = deque()
    try:
        for item in items:
            future = pool.submit(fn, item)
            pending.add(future)
            ordered.append(future)
            if len(pending) >= width + 1:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                if any(task.exception() for task in done):
                    break
                while ordered and ordered[0].done():
                    yield ordered.popleft().result()
        for future in ordered:
            yield future.result()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def iter_frames(source, expected: str | None = None):
    """(쪽 번호, PIL 그림). 확장자와 실제 형식이 다르면 format_mismatch."""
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
                yield index + 1, ImageOps.exif_transpose(image).copy()
                index += 1
                try:
                    image.seek(index)
                except EOFError:
                    break
    except ParserError:
        raise
    except (ValueError, OSError, SyntaxError) as exc:
        raise ParserError("이미지 형식 또는 프레임을 읽을 수 없습니다.", code="format_unrecognized") from exc


def parse_image(path, extension: str, settings: Settings, options: dict | None = None) -> ParsedDocument:
    ocr = ModelOcr(settings, options=options)
    if not ocr.configured:
        raise ParserError(MODEL_HELP, code="parser_unavailable")
    describe = wants_description(settings, options)
    parts, locations, empty, repeated, truncated = [], [], [], [], []
    line = 1
    for page, frame in iter_frames(path, IMAGE_FORMATS[extension]):
        result = ocr.read_or_skip(frame, page=page, kind="frame" if extension in ("TIF", "TIFF") else "picture")
        if result.repeated:
            repeated.append(page)
        if result.truncated:
            truncated.append(page)
        text = result.text.strip()
        if not text:
            empty.append(page)
        if describe or result.links:
            summary = result.links or ocr.describe(frame)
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
        if ocr.unread:
            raise ParserError(ocr.unread[-1][1], code="parse_failed")
        raise ParserError("이미지에서 글자를 찾지 못했습니다.", code="no_text")
    warnings = [OCR_READ_WARNING, *ocr.notes(), *ocr.unread_notes("프레임")]
    if truncated:
        warnings.append(notice("ocr-cut", TRUNCATED_WARNING + "프레임 " + ", ".join(map(str, truncated))))
    if empty:
        warnings.append(notice("ocr-empty", "글자를 인식하지 못한 프레임: " + ", ".join(map(str, empty))))
    if repeated:
        warnings.append(REPEAT_WARNING)
    evidence = {"kind": "image", "image_description": description_mode(settings, options)}
    return ParsedDocument("\n\n".join(parts), "ocr-model", ocr.version, True, locations, warnings, evidence=evidence)
