"""OOXML(DOCX·XLSX·PPTX) 패키지 판독: 압축 안전 검사, 부분(XML)·관계 읽기, 본문 부분, 도형 앵커 칸, 서식 글자."""
from __future__ import annotations

import posixpath
from pathlib import PurePosixPath, PureWindowsPath
import xml.etree.ElementTree as ET
import zipfile

from app.adapters.base import ParserError
from app.notices import notice
from app.textnorm import is_degree, map_drawing_run, map_symbol_font_text, reads_attached, to_script

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "v": "urn:schemas-microsoft-com:vml",
    "wpg": "http://schemas.microsoft.com/office/word/2010/wordprocessingGroup",
    "asvg": "http://schemas.microsoft.com/office/drawing/2016/SVG/main",
    "x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "xdr": "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
}

_FALLBACK_MAIN = ("word/document.xml", "xl/workbook.xml", "ppt/presentation.xml")


def q(prefix: str, local: str) -> str:
    return f"{{{NS[prefix]}}}{local}"


def check_archive(path) -> None:
    """파서·원본 판독에 넘기기 전의 압축 검사(압축 비율·위험 경로·암호 항목). 바이러스 검사가 아니다."""
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            seen = set()
            for entry in entries:
                name = entry.filename.replace("\\", "/")
                parts = PurePosixPath(name)
                if parts in seen or PureWindowsPath(name).drive or parts.is_absolute() or ".." in parts.parts or entry.flag_bits & 1:
                    raise ParserError("암호화되었거나 안전하지 않은 내부 경로가 있어 처리할 수 없습니다.", code="unsafe_archive")
                seen.add(parts)
                if entry.file_size > 5_000_000 and entry.file_size > max(1, entry.compress_size) * 1000:
                    raise ParserError("문서 내부 압축 비율이 제한을 초과했습니다.", code="limit_exceeded")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ParserError("Office 문서 형식을 확인할 수 없거나 파일이 손상되었습니다.", code="format_unrecognized") from exc


_STRICT = b"http://purl.oclc.org/ooxml/"
_TRANSITIONAL = ((b"wordprocessingml/main", b"wordprocessingml/2006/main"), (b"spreadsheetml/main", b"spreadsheetml/2006/main"),
                 (b"presentationml/main", b"presentationml/2006/main"), (b"drawingml/", b"drawingml/2006/"),
                 (b"officeDocument/relationships", b"officeDocument/2006/relationships"), (b"officeDocument/math", b"officeDocument/2006/math"))


def transitional(data: bytes) -> bytes:
    """엄격 형식(Strict Open XML)으로 저장한 부분의 이름공간을 보통 형식의 것으로 바꾼다. 요소 이름과 뜻은 같다."""
    if _STRICT not in data:
        return data
    for strict, usual in _TRANSITIONAL:
        data = data.replace(_STRICT + strict, b"http://schemas.openxmlformats.org/" + usual)
    return data


def read_xml(data: bytes) -> ET.Element | None:
    # OOXML 부분에는 DTD가 없다. DTD·엔터티 선언이 있으면 읽지 않는다(엔터티 확장 공격 방지).
    if b"<!DOCTYPE" in data[:4096] or b"<!ENTITY" in data:
        return None
    try:
        return ET.fromstring(transitional(data))
    except ET.ParseError:
        return None


def read_part(archive: zipfile.ZipFile, name: str, notes: list[str] | None = None) -> ET.Element | None:
    """부분 하나의 XML. 없거나 읽을 수 없으면 None(notes를 주면 이유를 남긴다)."""
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    root = read_xml(archive.read(info))
    if root is None and notes is not None:
        notes.append(notice("other", f"{name}: XML을 읽을 수 없어 점검 생략"))
    return root


def read_rels(archive: zipfile.ZipFile, part: str) -> dict[str, str]:
    """{관계 ID: 패키지 안 경로}. 외부 대상은 뺀다."""
    folder, base = posixpath.split(part)
    root = read_part(archive, posixpath.join(folder, "_rels", base + ".rels"))
    result = {}
    if root is None:
        return result
    for rel in root.iter(q("pr", "Relationship")):
        target = rel.get("Target", "")
        if rel.get("TargetMode") == "External":
            continue
        result[rel.get("Id", "")] = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
    return result


def typed_target(archive: zipfile.ZipFile, part: str, kind: str) -> str | None:
    """관계 종류(…/footnotes 등)로 찾은 내부 부분 경로."""
    folder, base = posixpath.split(part)
    root = read_part(archive, posixpath.join(folder, "_rels", base + ".rels"))
    for rel in root.iter(q("pr", "Relationship")) if root is not None else ():
        if rel.get("Type", "").rsplit("/", 1)[-1].lower() == kind.lower() and rel.get("TargetMode") != "External":
            target = rel.get("Target", "")
            return target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
    return None


def main_part(archive: zipfile.ZipFile, names: set[str]) -> str | None:
    """패키지 관계(_rels/.rels)가 가리키는 본문 부분. 이름이 word/document.xml이 아닐 수 있다."""
    if "_rels/.rels" in names:
        info = archive.getinfo("_rels/.rels")
        if not info.flag_bits & 1 and info.file_size <= 1024 * 1024:
            try:
                root = ET.fromstring(archive.read(info))
            except ET.ParseError:
                root = ()
            for rel in root:
                if rel.get("Type", "").endswith("/officeDocument") and rel.get("TargetMode") != "External":
                    part = rel.get("Target", "").lstrip("/")
                    if part in names:
                        return part
    return next((part for part in _FALLBACK_MAIN if part in names), None)


def anchor_cell(anchor: ET.Element, tag: str) -> tuple[int, int] | None:
    """시트 도형 앵커의 from·to 칸(열, 행), 0부터. 범위 밖이면 None."""
    node = anchor.find(q("xdr", tag))
    if node is None:
        return None
    try:
        col, row = int(node.findtext(q("xdr", "col"), "0")), int(node.findtext(q("xdr", "row"), "0"))
        return (col, row) if 0 <= col < 16384 and 0 <= row < 1048576 else None
    except ValueError:
        return None


def rich_text(node: ET.Element, ns: str, symbol_font: dict | None = None, scripts: dict | None = None) -> tuple[str, list[dict]]:
    """서식 문자열(<si>, <is>, <a:p>)을 화면에 보이는 표기로 읽는다: 기호 글꼴 글자 → 유니코드, 위·아래첨자 → 유니코드 첨자.
    (글자, 유니코드로 바꾸지 못한 첨자 조각). symbol_font·scripts를 주면 바꾼 수를 센다({converted, unmapped}·{converted})."""
    run_tag, text_tag = (q("x", "r"), q("x", "t")) if ns == "x" else (q("a", "r"), q("a", "t"))
    runs = [child for child in node if child.tag in (run_tag, q("a", "br"))]
    if not runs:
        return "".join(t.text or "" for t in node.findall(text_tag)), []
    out, flattened = [], []
    shown = ["\n" if run.tag == q("a", "br") else "".join(t.text or "" for t in run.findall(text_tag)) for run in runs]
    for index, (run, text) in enumerate(zip(runs, shown)):
        script, font, latin_font = None, None, None
        if ns == "x":
            props = run.find(q("x", "rPr"))
            if props is not None:
                align = props.find(q("x", "vertAlign"))
                if align is not None and align.get("val") in ("superscript", "subscript"):
                    script = "sup" if align.get("val") == "superscript" else "sub"
                font_el = props.find(q("x", "rFont"))
                font = font_el.get("val") if font_el is not None else None
        else:
            props = run.find(q("a", "rPr"))
            if props is not None:
                baseline = props.get("baseline", "0")
                if baseline.lstrip("-").isdigit() and int(baseline):
                    script = "sup" if int(baseline) > 0 else "sub"
                latin, sym = props.find(q("a", "latin")), props.find(q("a", "sym"))
                latin_font = latin.get("typeface") if latin is not None else None
                font = sym.get("typeface") if sym is not None else None
        text, mapped, unmapped = (map_drawing_run(latin_font, font, text) if ns != "x" else map_symbol_font_text(font, text))
        if symbol_font is not None:
            symbol_font["converted"] += mapped
            symbol_font["unmapped"] += unmapped
        if script == "sup" and 0 < index < len(runs) - 1 and is_degree(shown[index - 1], text, shown[index + 1]):
            text = "°"
        elif script and text.strip():
            converted = to_script(text, script)
            if converted is not None:
                if scripts is not None:
                    scripts["converted"] += 1
                text = converted
            elif not reads_attached(text, script):
                flattened.append({"kind": script, "text": text, "context": "".join(t[-12:] for t in out[-12:])[-12:]})
        out.append(text)
    return "".join(out), flattened
