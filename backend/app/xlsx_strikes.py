"""통합문서 칸의 취소선: 칸 글꼴(styles.xml)과 칸 안에서 일부 글자에만 그은 취소선(공유 문자열·칸 안 문자열의 글자 묶음)."""
from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile

from app.format_readers.ooxml import q, read_part, typed_target
from app.xlsx_layout import cell_ref, sheet_parts

Pieces = list[tuple[str, bool]]     # (글, 취소선)


def _on(node: ET.Element | None) -> bool:
    return node is not None and node.get("val", "1") not in ("0", "false")


def _struck_styles(archive: zipfile.ZipFile) -> set[int]:
    root = read_part(archive, "xl/styles.xml")
    fonts, formats = (root.find(q("x", name)) if root is not None else None for name in ("fonts", "cellXfs"))
    if fonts is None or formats is None:
        return set()
    struck = {str(number) for number, font in enumerate(fonts.findall(q("x", "font"))) if _on(font.find(q("x", "strike")))}
    return {number for number, form in enumerate(formats.findall(q("x", "xf"))) if form.get("fontId", "0") in struck}


def _pieces(node: ET.Element) -> list[tuple[str, bool | None]] | None:
    """글자 묶음(r)마다 (글, 취소선). 글꼴을 따로 적지 않은 묶음은 None(칸 글꼴을 따른다). 묶음이 없으면 None."""
    runs = node.findall(q("x", "r"))
    if not runs:
        return None
    return [("".join(part.text or "" for part in run.findall(q("x", "t"))),
             _on(props.find(q("x", "strike"))) if (props := run.find(q("x", "rPr"))) is not None else None) for run in runs]


def struck_cells(path) -> dict[str, dict[tuple[int, int], Pieces | None]]:
    """{시트: {(행, 열)(1부터): 글 묶음}}: 취소선이 있는 칸만. 칸 전체에 그었으면 None."""
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        return {}
    found: dict[str, dict[tuple[int, int], Pieces | None]] = {}
    with archive:
        names = set(archive.namelist())
        styles = _struck_styles(archive)
        shared: dict[int, list[tuple[str, bool | None]]] = {}
        part = typed_target(archive, "xl/workbook.xml", "sharedStrings")
        if part in names and b"strike" in (data := archive.read(part)):
            number = -1
            for _, element in ET.iterparse(io.BytesIO(data), events=("end",)):
                if element.tag == q("x", "si"):
                    number += 1
                    pieces = _pieces(element)
                    if pieces and any(struck for _, struck in pieces):
                        shared[number] = pieces
                    element.clear()
        for title, sheet in sheet_parts(archive):
            if sheet not in names:
                continue
            data = archive.read(sheet)
            if not (shared or b"strike" in data or styles and any(re.search(rb'\bs="%d"' % style, data) for style in styles)):
                continue
            cells = {}
            for _, element in ET.iterparse(io.BytesIO(data), events=("end",)):
                if element.tag == q("x", "row"):
                    element.clear()
                if element.tag != q("x", "c"):
                    continue
                ref, whole = cell_ref(element.get("r", "")), int(element.get("s", "0") or 0) in styles
                value, inline = element.find(q("x", "v")), element.find(q("x", "is"))
                if ref is None or value is None and inline is None:
                    continue
                pieces = shared.get(int(value.text)) if element.get("t") == "s" and value is not None and (value.text or "").isdigit() else \
                    _pieces(inline) if inline is not None else None
                if pieces is None and not whole:
                    continue
                known = [(text, whole if struck is None else struck) for text, struck in pieces or []]
                if not pieces or all(struck for text, struck in known if text.strip()):
                    if whole or pieces:
                        cells[ref] = None
                elif any(struck for text, struck in known if text.strip()):
                    cells[ref] = known
            if cells:
                found[title] = cells
    return found
