"""올린 표 파일(xlsx·xlsm·csv·tsv·txt)을 시트마다 붙여넣기와 같은 TSV 글로 바꾼다. 표준 라이브러리만 쓴다.

줄은 Excel 행 번호와 맞춘다(중간 빈 행도 빈 줄로 남긴다). 수식은 계산하지 않고 파일에 저장된 값을 쓴다.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
import io
from pathlib import PurePosixPath
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib

# 기본 날짜 서식 번호(ECMA-376 18.8.30)
DATE_FORMATS = frozenset(range(14, 23)) | {45, 46, 47}
CELL_REF = re.compile(r"([A-Z]+)(\d+)")
QUOTED = re.compile(r'"[^"]*"|\[[^\]]*\]|\\.')


class SheetFileError(ValueError):
    """읽을 수 없는 파일(형식·손상)."""


@dataclass(frozen=True)
class Sheet:
    name: str
    hidden: bool
    rows: list[list[str]]

    @property
    def width(self) -> int:
        return max((len(row) for row in self.rows), default=0)

    def text(self) -> str:
        out = io.StringIO()
        csv.writer(out, delimiter="\t", lineterminator="\n").writerows(self.rows)
        return out.getvalue()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(element: ET.Element, name: str) -> ET.Element | None:
    return next((child for child in element if _local(child.tag) == name), None)


def _children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element if _local(child.tag) == name]


def _attr(element: ET.Element, name: str) -> str | None:
    return next((value for key, value in element.attrib.items() if _local(key) == name), None)


class _Package:
    def __init__(self, archive: zipfile.ZipFile):
        self.archive = archive
        self.names = set(archive.namelist())

    def xml(self, name: str) -> ET.Element | None:
        if name not in self.names:
            return None
        data = self.archive.read(name)
        check = data.replace(b"\0", b"")
        if b"<!DOCTYPE" in check or b"<!ENTITY" in check:
            raise SheetFileError("통합문서 안에 읽지 않는 XML 선언이 있습니다.")
        try:
            return ET.fromstring(data)
        except ET.ParseError as exc:
            raise SheetFileError(f"통합문서가 손상됐습니다({name}).") from exc

    def rels(self, part: str) -> dict[str, tuple[str, str]]:
        folder, base = posixpath.split(part)
        root = self.xml(posixpath.join(folder, "_rels", base + ".rels"))
        out: dict[str, tuple[str, str]] = {}
        for rel in root.iter() if root is not None else ():
            if _local(rel.tag) != "Relationship" or rel.get("TargetMode") == "External":
                continue
            target = rel.get("Target", "")
            path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
            out[rel.get("Id", "")] = (path, rel.get("Type", "").rsplit("/", 1)[-1])
        return out


def _rich_text(element: ET.Element) -> str:
    """공유 문자열·inline 문자열. 읽는 법 표시(rPh)는 뺀다."""
    parts = []
    for child in element:
        name = _local(child.tag)
        if name == "t":
            parts.append(child.text or "")
        elif name == "r":
            text = _child(child, "t")
            parts.append(text.text or "" if text is not None else "")
    return "".join(parts)


def _date_styles(package: _Package) -> list[bool]:
    root = package.xml("xl/styles.xml")
    if root is None:
        return []
    custom = {}
    formats = _child(root, "numFmts")
    for item in _children(formats, "numFmt") if formats is not None else ():
        code = QUOTED.sub("", item.get("formatCode", "")).lower()
        custom[item.get("numFmtId", "")] = "y" in code or "d" in code
    xfs = _child(root, "cellXfs")
    out = []
    for xf in _children(xfs, "xf") if xfs is not None else ():
        number = xf.get("numFmtId", "0")
        out.append(custom.get(number, number.isdigit() and int(number) in DATE_FORMATS))
    return out


def _number(text: str, is_date: bool, epoch: datetime) -> str:
    try:
        value = float(text)
    except ValueError:
        return text
    if is_date and 0 <= value < 2_958_466:
        moment = epoch + timedelta(days=value)
        return moment.strftime("%Y-%m-%d %H:%M" if value % 1 else "%Y-%m-%d")
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return format(value, ".15g")


def _column(letters: str) -> int:
    index = 0
    for char in letters:
        index = index * 26 + ord(char) - 64
    return index - 1


def _elements(package, path, tag, progress=None):
    parser = ET.XMLPullParser(events=("end",))
    tail = b""
    with package.archive.open(path) as stream:
        while block := stream.read(65536):
            check = tail + block.replace(b"\0", b"")
            if b"<!DOCTYPE" in check or b"<!ENTITY" in check:
                raise SheetFileError("통합문서 안에 읽지 않는 XML 선언이 있습니다.")
            tail = check[-12:]
            parser.feed(block)
            if progress:
                progress("공유 문자열 읽는 중" if tag == "si" else "시트 읽는 중", stream.tell(), package.archive.getinfo(path).file_size)
            for _, element in parser.read_events():
                if _local(element.tag) == tag:
                    yield element
                    element.clear()
        parser.close()


def _sheet_rows(elements, shared: list[str], dates: list[bool], epoch: datetime) -> list[list[str]]:
    rows = {}
    next_row = 0
    for row in elements:
        number = row.get("r")
        index = int(number) - 1 if number and number.isdigit() else next_row
        next_row = index + 1
        cells = {}
        next_column = 0
        for cell in _children(row, "c"):
            match = CELL_REF.fullmatch(cell.get("r", ""))
            column = _column(match.group(1)) if match else next_column
            next_column = column + 1
            kind = cell.get("t", "n")
            value = _child(cell, "v")
            raw = value.text or "" if value is not None else ""
            if kind == "s":
                text = shared[int(raw)] if raw.isdigit() and int(raw) < len(shared) else ""
            elif kind == "inlineStr":
                inline = _child(cell, "is")
                text = _rich_text(inline) if inline is not None else ""
            elif kind == "b":
                text = "TRUE" if raw == "1" else "FALSE" if raw else ""
            elif kind in ("str", "e", "d"):
                text = raw
            else:
                style = cell.get("s", "0")
                is_date = style.isdigit() and int(style) < len(dates) and dates[int(style)]
                text = _number(raw, is_date, epoch) if raw else ""
            if text:
                cells[column] = text
        if cells:
            if not 0 <= index < 1_048_576 or max(cells) >= 16_384:
                raise SheetFileError("Excel의 행·열 범위를 벗어나는 셀이 있습니다.")
            values = [""] * (max(cells) + 1)
            for column, text in cells.items():
                values[column] = text
            rows[index] = values
    height = max(rows, default=-1) + 1
    width = max(map(len, rows.values()), default=0)
    result = [rows.get(i, []) for i in range(height)]
    if height * width <= 5_000_000:
        for values in result:
            values.extend([""] * (width - len(values)))
    return result


def read_xlsx(data: bytes, progress=None) -> list[Sheet]:
    try:
        return _read_xlsx(data, progress)
    except (zipfile.BadZipFile, zlib.error, ET.ParseError, EOFError, RuntimeError, OverflowError) as exc:
        raise SheetFileError("통합문서가 손상됐거나 암호로 보호되어 있습니다. Excel에서 열어 확인한 뒤 표를 복사해 붙여 넣어 주세요.") from exc


def _read_xlsx(data: bytes, progress) -> list[Sheet]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise SheetFileError("Excel 파일이 손상됐거나 전송이 끝나지 않았습니다. 다시 올리거나 Excel에서 표를 복사해 붙여 넣어 주세요.") from exc
    with archive:
        package = _Package(archive)
        workbook = package.xml("xl/workbook.xml")
        if workbook is None:
            raise SheetFileError("Excel 통합문서(xlsx)가 아닙니다.")
        properties = _child(workbook, "workbookPr")
        epoch = datetime(1904, 1, 1) if properties is not None and properties.get("date1904") in ("1", "true") else datetime(1899, 12, 30)
        strings = "xl/sharedStrings.xml"
        shared = [_rich_text(item) for item in _elements(package, strings, "si", progress)] if strings in package.names else []
        dates = _date_styles(package)
        rels = package.rels("xl/workbook.xml")
        sheets_element = _child(workbook, "sheets")
        sheets = []
        for item in _children(sheets_element, "sheet") if sheets_element is not None else ():
            path, kind = rels.get(_attr(item, "id") or "", ("", ""))
            if kind != "worksheet" or path not in package.names:
                continue
            sheets.append(Sheet(item.get("name", f"시트{len(sheets) + 1}"), item.get("state", "visible") != "visible",
                                _sheet_rows(_elements(package, path, "row", progress), shared, dates, epoch)))
    if not sheets:
        raise SheetFileError("통합문서에 읽을 시트가 없습니다.")
    return sheets


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    for encoding in ("utf-8-sig", "cp949"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise SheetFileError("글자 인코딩을 알 수 없습니다. UTF-8 CSV로 저장해 올려 주세요.")


def read_file(filename: str, data: bytes, progress=None) -> list[tuple[str, bool, str]]:
    """(시트 이름, 숨김, TSV 또는 CSV 글). 글은 붙여넣기와 같은 규칙으로 읽힌다."""
    suffix = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
    if data.startswith(b"\xef\xbb\xbfPK\x03\x04"):
        data = data[3:]
    if suffix in (".xlsx", ".xlsm") and not data.startswith(b"PK"):
        if not data:
            raise SheetFileError("빈 파일입니다.")
        if data.startswith(b"<## "):
            raise SheetFileError("파일은 서버까지 왔지만 문서 보안(DRM)으로 잠겨 있어 읽을 수 없습니다. Excel에서 열어 표를 복사해 "
                                 "'붙여넣기'에 넣거나, 보안을 해제한 사본을 올려 주세요.")
        raise SheetFileError(f"Excel 통합문서로 읽을 수 없는 파일입니다(앞 8바이트 {data[:8].hex(' ')}). 암호나 문서 보안(DRM)이 "
                             "걸린 파일이면 Excel에서 열어 표를 복사해 붙여 넣어 주세요.")
    if suffix in (".xls", ".xlsb") or data.startswith(b"\xd0\xcf\x11\xe0"):
        raise SheetFileError("이 형식은 읽지 못합니다. Excel에서 'Excel 통합 문서(*.xlsx)'로 다시 저장해 올려 주세요.")
    if suffix in (".xlsx", ".xlsm") or data.startswith(b"PK\x03\x04"):
        sheets = read_xlsx(data, progress)
        if progress:
            progress("시트 정리 중", 0, 0)
        out = [(sheet.name, sheet.hidden, sheet.text()) for sheet in sheets]
    elif suffix in (".csv", ".tsv", ".txt", ""):
        out = [(PurePosixPath(filename).stem or "시트1", False, _decode(data))]
    else:
        raise SheetFileError("xlsx·csv 파일만 올릴 수 있습니다.")
    return out
