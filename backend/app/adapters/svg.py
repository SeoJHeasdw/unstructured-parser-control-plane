"""Read SVG text nodes and inline pictures without rendering or fetching resources."""
import platform
from pathlib import Path

from app.adapters.base import ParsedDocument, ParserError
from app.adapters.ocr import MODEL_HELP, ModelOcr
from app.config import Settings
from app.fidelity.pictures import PictureOcr
from app.fidelity.probe import Inventory, read_svg_picture
from app.notices import notice


def parse_svg(path: Path, settings: Settings) -> ParsedDocument:
    ocr = ModelOcr(settings)
    pictures = PictureOcr(ocr) if ocr.configured else None
    inv = Inventory("SVG", pictures)
    try:
        if not read_svg_picture(inv, None, "", path.read_bytes(), "SVG", {}):
            raise ParserError("SVG 원본을 읽을 수 없습니다.", code="format_unrecognized")
        inv.settle()
    finally:
        if pictures:
            pictures.close()
    warnings = inv.notes.copy()
    used = bool(pictures and pictures.applied)
    if inv.images["raster_in_svg"]:
        attempted = pictures.stats["attempted"] if pictures else 0
        skipped = inv.images["raster_in_svg"] - attempted
        if skipped:
            warnings.append(notice("svg", f"SVG 내부 그림 {skipped}개를 읽지 못했습니다. 외부 참조와 OCR 모델 연결 상태를 확인해 주세요."))
        if pictures:
            warnings.extend(notice("svg", text) for text in pictures.errors)
            warnings.extend(pictures.notes())
            if pictures.stats["empty"] or pictures.stats["low_confidence"]:
                warnings.append(notice("svg", "SVG 내부 그림 일부에서 글자를 찾지 못했습니다."))
    if not inv.items:
        if not pictures and inv.images["raster_in_svg"]:
            raise ParserError(MODEL_HELP, code="parser_unavailable")
        raise ParserError("SVG에서 글자를 추출하지 못했습니다.", code="no_text")
    return ParsedDocument("\n".join(i["text"] for i in inv.items), "python-svg", f"stdlib-{platform.python_version()}",
                          used if inv.images["raster_in_svg"] else None, warnings=warnings)
