"""Excel 97~2003 통합문서(.xls) → 같은 뜻의 XLSX 사본. 이 사본을 XLSX와 같은 경로(사본 보정·파서·원본 대조)로 읽는다.

셀 값·표시 형식·첨자·취소선·글자색·병합·숨긴 행·열·시트·메모·링크는 xlrd(순수 파이썬)로 읽고, xlrd가 주지 않는 글상자·체크박스·
그림·머리글은 저장 레코드([MS-XLS])에서 직접 읽는다. 수식은 저장된 결과 값만 옮긴다(다시 계산하지 않는다). 매크로는 실행하지 않는다.
"""
from __future__ import annotations

from copy import copy
from dataclasses import dataclass, field
import io
import re
import struct
import zipfile
from xml.sax.saxutils import escape, quoteattr

from app.cfb import CfbError, CompoundFile
from app.format_readers.doc_binary import LegacyError
from app.format_readers.office_art import options, records, store_entry

_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_CONTROLS = {0x0B: "Checkbox", 0x0C: "Radio"}
_CONTENT = {"png": "image/png", "jpg": "image/jpeg", "bmp": "image/bmp", "tif": "image/tiff", "emf": "image/x-emf", "wmf": "image/x-wmf", "pict": "image/pict"}
Anchor = tuple[int, int, int, int, int, int, int, int]  # 열, 열 안 자리, 행, 행 안 자리, 끝 열, 자리, 끝 행, 자리


@dataclass
class Drawn:
    """셀 위에 놓인 개체 하나."""
    kind: str                # text · control · picture · chart
    anchor: Anchor
    text: str = ""
    control: str = ""
    state: int = 0
    picture: tuple[str, bytes] | None = None
    chart: Chart | None = None


@dataclass
class Series:
    name: str = ""
    values: dict[int, float | str] = field(default_factory=dict)
    categories: dict[int, float | str] = field(default_factory=dict)
    refs: dict[int, tuple[int, int, int, int, int]] = field(default_factory=dict)  # 0 이름, 1 값, 2 항목 → (시트 참조, 행, 끝 행, 열, 끝 열)
    names: dict[int, str] = field(default_factory=dict)                            # 같은 번호 → 'Sheet1'!$A$1:$A$9


@dataclass
class Chart:
    kind: str = "barChart"
    title: str = ""
    series: list[Series] = field(default_factory=list)


@dataclass
class SheetExtra:
    drawn: list[Drawn] = field(default_factory=list)
    header: str = ""
    footer: str = ""


def _stream(data: bytes) -> bytes:
    if data[:2] in (b"\x09\x08", b"\x09\x04", b"\x09\x02", b"\x09\x00"):
        return data  # 묶음 파일 없이 레코드만 저장한 옛 통합문서
    try:
        cfb = CompoundFile(data)
        entry = cfb.find("Workbook") or cfb.find("Book")
        return cfb.read(entry, limit=1 << 31)
    except CfbError as exc:
        raise LegacyError("Excel 97~2003 통합문서 구조를 읽을 수 없습니다.") from exc


def _records(stream: bytes, at: int):
    """통합문서 레코드: (종류, 본문). 이어지는 CONTINUE는 앞 레코드의 조각 목록으로 붙인다."""
    current: tuple[int, list[bytes]] | None = None
    while at + 4 <= len(stream):
        kind, size = struct.unpack_from("<HH", stream, at)
        body = stream[at + 4:at + 4 + size]
        at += 4 + size
        if kind == 0x3C and current is not None:
            current[1].append(body)
            continue
        if current is not None:
            yield current
        current = (kind, [body])
    if current is not None:
        yield current


def _wide_text(parts: list[bytes], count: int) -> str:
    """글상자 글: 조각마다 첫 바이트가 한 글자의 폭(1바이트·2바이트)을 정한다."""
    out = ""
    for part in parts:
        if len(out) >= count or not part:
            break
        out += part[1:].decode("utf-16-le" if part[0] & 1 else "latin-1", "replace")
    return out[:count]


def _anchor(body: bytes) -> Anchor | None:
    """그리기 레코드 안의 셀 자리. 묶음 길이가 다음 레코드까지 이어지므로 앞에서부터 차례로 찾는다."""
    at, found = 0, None
    while at + 8 <= len(body):
        head, kind, size = struct.unpack_from("<HHI", body, at)
        if kind == 0xF010 and size >= 18 and at + 26 <= len(body):
            found = struct.unpack_from("<8H", body, at + 10)
        at += 8 if head & 0xF == 0xF else 8 + size
    return found


def _picture_number(body: bytes) -> int:
    at = 0
    while at + 8 <= len(body):
        head, kind, size = struct.unpack_from("<HHI", body, at)
        if kind == 0xF00B:
            return options(body, at, len(body)).get(0x0104, 0)
        at += 8 if head & 0xF == 0xF else 8 + size
    return 0


def _pictures(body: bytes) -> list[tuple[str, bytes] | None]:
    for kind, _, start, stop in records(body):
        if kind != 0xF000:
            break
        for inner, _, begin, end in records(body, start, stop):
            if inner == 0xF001:
                return [store_entry(body, a, b) for entry, _, a, b in records(body, begin, end) if entry == 0xF007]
    return []


def _header(parts: list[bytes], old: bool) -> str:
    body = b"".join(parts)
    if not body:
        return ""
    if old:
        return body[1:1 + body[0]].decode("cp949", "replace")
    if len(body) < 3:
        return ""
    count, wide = struct.unpack_from("<HB", body)
    return body[3:].decode("utf-16-le" if wide & 1 else "latin-1", "replace")[:count]


def _extras(stream: bytes) -> list[SheetExtra]:
    """시트마다(시트 탭 순서, 워크시트만) 글상자·컨트롤·그림·머리글."""
    places: list[tuple[int, int]] = []
    group: list[bytes] = []
    old = len(stream) > 6 and struct.unpack_from("<H", stream, 4)[0] < 0x0600
    for kind, parts in _records(stream, 0):
        if kind == 0x85 and len(parts[0]) >= 6:
            places.append((struct.unpack_from("<I", parts[0])[0], parts[0][5]))
        elif kind == 0xEB:
            group += parts
        elif kind == 0x0A:
            break
    pictures = _pictures(b"".join(group))
    out = []
    for start, sort in places:
        if sort != 0:
            continue
        extra, depth, drawing, target, reader = SheetExtra(), 0, b"", None, None
        for kind, parts in _records(stream, start):
            if kind in (0x809, 0x409, 0x209, 0x009):
                depth += 1
                if depth == 2 and target is not None and target.kind == "chart":
                    reader = _ChartReader(old)
            elif kind == 0x0A:
                depth -= 1
                if depth <= 0:
                    break
                if depth == 1 and reader is not None:
                    target.chart, reader, target = reader.finish(), None, None
            elif depth != 1:
                if reader is not None and depth == 2:
                    reader.record(kind, parts[0])
            elif kind == 0x14:
                extra.header = _header(parts, old)
            elif kind == 0x15:
                extra.footer = _header(parts, old)
            elif kind == 0xEC:
                drawing = b"".join(parts)
            elif kind == 0x5D and len(parts[0]) >= 8:
                target = _object(parts[0], drawing, pictures)
                if target is not None:
                    extra.drawn.append(target)
            elif kind == 0x1B6 and len(parts[0]) >= 14:
                count = struct.unpack_from("<H", parts[0], 10)[0]
                if target is not None:
                    target.text = _wide_text(parts[1:], count)
                target = None
        extra.drawn = [item for item in extra.drawn if item.text.strip() or item.kind != "text" and (item.kind != "chart" or item.chart)]
        out.append(extra)
    return out


def _object(body: bytes, drawing: bytes, pictures: list) -> Drawn | None:
    kind = struct.unpack_from("<H", body, 4)[0]
    anchor = _anchor(drawing)
    if kind == 0x19 or anchor is None:  # 메모는 xlrd가 셀에 붙여 준다
        return None
    if kind in _CONTROLS:
        state, at = 0, 0
        while at + 4 <= len(body):
            part, size = struct.unpack_from("<HH", body, at)
            if part in (0x0A, 0x12) and size >= 2:
                state = struct.unpack_from("<H", body, at + 4)[0]
                break
            at += 4 + size
        return Drawn("control", anchor, control=_CONTROLS[kind], state=state)
    if kind == 0x08:
        number = _picture_number(drawing)
        picture = pictures[number - 1] if 0 < number <= len(pictures) else None
        return Drawn("picture", anchor, picture=picture)
    return Drawn("chart" if kind == 0x05 else "text", anchor)


class _ChartReader:
    """차트 자료: 종류, 제목, 계열 이름과 저장된 표시값(값·항목)."""

    _KINDS = {0x1017: "barChart", 0x1018: "lineChart", 0x1019: "pieChart", 0x101A: "areaChart", 0x101B: "scatterChart", 0x103E: "radarChart", 0x103F: "surfaceChart"}

    def __init__(self, old: bool):
        self.old, self.chart, self.text = old, Chart(), ""
        self.part, self.level, self.series_level, self.in_text = 0, 0, None, False

    def _string(self, body: bytes) -> str:
        if self.old:
            return body[1:1 + body[0]].decode("cp949", "replace") if body else ""
        return body[2:].decode("utf-16-le" if body[1] & 1 else "latin-1", "replace")[:body[0]] if len(body) >= 2 else ""

    def record(self, kind: int, body: bytes) -> None:
        if kind == 0x1033:
            self.level += 1
        elif kind == 0x1034:
            self.level -= 1
            if self.series_level is not None and self.level <= self.series_level:
                self.series_level = None
        elif kind == 0x1003:
            self.chart.series.append(Series())
            self.series_level = self.level
        elif kind == 0x1051 and self.series_level is not None and len(body) >= 8 and body[1] == 2:
            place = _area(body[8:8 + struct.unpack_from("<H", body, 6)[0]], self.old)
            if place is not None and body[0] in (0, 1, 2):
                self.chart.series[-1].refs[body[0]] = place
        elif kind == 0x100D:
            text = self._string(body[2:])
            if self.series_level is not None:
                self.chart.series[-1].name = text
            else:
                self.text = text
        elif kind == 0x1027 and len(body) >= 2:
            if struct.unpack_from("<H", body)[0] == 1:
                self.chart.title = self.text
            self.text = ""
        elif kind in self._KINDS:
            self.chart.kind = self._KINDS[kind]
        elif kind == 0x1065 and len(body) >= 2:
            self.part = struct.unpack_from("<H", body)[0]
        elif kind in (0x0203, 0x0204, 0x00FD) and self.part in (1, 2) and len(body) >= 8:
            row, column = struct.unpack_from("<HH", body)
            if column < len(self.chart.series):
                if kind == 0x0203:
                    value = struct.unpack_from("<d", body, 6)[0] if len(body) >= 14 else 0.0
                elif kind == 0x0204:
                    count = struct.unpack_from("<H", body, 6)[0]
                    value = body[8:8 + count].decode("cp949", "replace") if self.old else body[9:].decode("utf-16-le" if body[8] & 1 else "latin-1", "replace")[:count]
                else:
                    return
                target = self.chart.series[column]
                (target.values if self.part == 1 else target.categories)[row] = value

    def finish(self) -> Chart | None:
        self.chart.series = [series for series in self.chart.series if series.values or 1 in series.refs]
        return self.chart if self.chart.series else None


def _area(formula: bytes, old: bool) -> tuple[int, int, int, int, int] | None:
    """차트가 가리키는 셀 범위 하나(여러 범위를 묶은 식은 읽지 않는다)."""
    if old or not formula:
        return None
    if formula[0] & 0x1F == 0x1B and len(formula) == 11:
        sheet, top, bottom, left, right = struct.unpack_from("<5H", formula, 1)
        return sheet, top, bottom, left & 0xFF, right & 0xFF
    if formula[0] & 0x1F == 0x1A and len(formula) == 7:
        sheet, row, column = struct.unpack_from("<3H", formula, 1)
        return sheet, row, row, column & 0xFF, column & 0xFF
    return None


def _fill_charts(book, extras: list[SheetExtra]) -> None:
    """차트 계열의 셀 범위를 시트 이름으로 풀고, 저장된 표시값이 없으면 그 셀의 값을 쓴다."""
    from openpyxl.utils import get_column_letter
    for series in (series for extra in extras for item in extra.drawn if item.chart for series in item.chart.series):
        for part, (place, top, bottom, left, right) in series.refs.items():
            try:
                _, first, last = book._externsheet_info[place]
                index = book._all_sheets_map[first] if first == last and first >= 0 else -1
                if index < 0 or (bottom - top + 1) * (right - left + 1) > 65536:
                    continue
                sheet = book.sheet_by_index(index)
            except (IndexError, TypeError, AttributeError):
                continue
            title = sheet.name.replace("'", "''")
            series.names[part] = f"'{title}'!${get_column_letter(left + 1)}${top + 1}" + (f":${get_column_letter(right + 1)}${bottom + 1}" if (top, left) != (bottom, right) else "")
            cells = [(row, column) for row in range(top, bottom + 1) for column in range(left, right + 1)]
            found = {at: sheet.cell_value(row, column) for at, (row, column) in enumerate(cells)
                     if row < sheet.nrows and column < sheet.row_len(row) and sheet.cell_type(row, column) in (1, 2, 3)}
            if part == 0:
                series.name = series.name or " ".join(str(value) for value in found.values())
            elif part == 1 and not series.values:
                series.values = {at: value for at, value in found.items() if isinstance(value, float)}
            elif part == 2 and not series.categories:
                series.categories = found


# ---------------------------------------------------------------- 통합문서 쓰기

class _Styles:
    """셀 서식 번호 → openpyxl 서식. 서식마다 본보기 셀 하나를 만들어 그 값을 옮겨 붙인다."""

    def __init__(self, book, sheet):
        self.book, self.sheet, self.known = book, sheet, {}

    def color(self, index: int) -> str | None:
        rgb = self.book.colour_map.get(index)
        return "".join(f"{part:02X}" for part in rgb) if rgb else None

    def get(self, index: int):
        """서식 표가 손상된 파일이면 그 서식만 기본값으로 두고 칸 글은 그대로 읽는다."""
        from openpyxl.styles import Font, PatternFill
        from openpyxl.styles.cell_style import StyleArray
        style = self.known.get(index)
        if style is None and not (index < len(self.book.xf_list) and self.book.xf_list[index].font_index < len(self.book.font_list)):
            style = self.known[index] = StyleArray()
        if style is None:
            cell = self.sheet.cell(1, 1)
            xf = self.book.xf_list[index]
            font = self.book.font_list[xf.font_index]
            cell.font = Font(name=font.name or None, sz=font.height / 20 or None, b=bool(font.bold), i=bool(font.italic), strike=bool(font.struck_out) or None,
                             vertAlign={1: "superscript", 2: "subscript"}.get(font.escapement), color=self.color(font.colour_index))
            fill = self.color(xf.background.pattern_colour_index) if xf.background.fill_pattern == 1 else None
            cell.fill = PatternFill("solid", fgColor=fill) if fill else PatternFill()
            code = self.book.format_map.get(xf.format_key)
            cell.number_format = code.format_str if code is not None and code.format_str else "General"
            style = self.known[index] = cell._style
            cell._style = StyleArray()
        return style


def _rich(book, text: str, runs: list[tuple[int, int]], base: int, styles: _Styles):
    """칸 안에서 글꼴이 바뀌는 글(첨자·취소선·기호 글꼴)."""
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont
    fonts = [(0, base), *runs]
    if any(index >= len(book.font_list) for _, index in fonts):
        return text
    if not any(book.font_list[a].escapement != book.font_list[base].escapement or book.font_list[a].struck_out != book.font_list[base].struck_out
               or book.font_list[a].name != book.font_list[base].name or book.font_list[a].colour_index != book.font_list[base].colour_index for _, a in runs):
        return text
    out = CellRichText()
    for (start, index), (stop, _) in zip(fonts, [*fonts[1:], (len(text), 0)]):
        if stop <= start:
            continue
        font = book.font_list[index]
        out.append(TextBlock(InlineFont(rFont=font.name or None, strike=bool(font.struck_out) or None, color=styles.color(font.colour_index),
                                        vertAlign={1: "superscript", 2: "subscript"}.get(font.escapement)), text[start:stop]))
    return out


def convert(data: bytes) -> tuple[bytes, list[SheetExtra]]:
    try:
        import xlrd
    except ImportError as exc:
        raise LegacyError("구형 Excel을 읽을 구성 요소(xlrd)가 없습니다. setup을 다시 실행해 주세요.", "parser_unavailable") from exc
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.utils import get_column_letter
    from openpyxl.utils.datetime import CALENDAR_MAC_1904
    stream = _stream(data)
    try:
        book = xlrd.open_workbook(file_contents=stream, formatting_info=True, logfile=io.StringIO())
    except xlrd.XLRDError as exc:
        if "encrypted" in str(exc).lower():
            raise LegacyError("암호가 걸린 Excel 통합문서입니다. 암호를 해제한 사본이 필요합니다.", "encrypted") from exc
        raise LegacyError("Excel 97~2003 통합문서를 읽을 수 없습니다.") from exc
    except Exception as exc:  # noqa: BLE001 — 손상된 레코드에서 여러 종류의 오류가 난다
        raise LegacyError("Excel 97~2003 통합문서의 구조가 손상되어 읽을 수 없습니다.") from exc
    try:
        extras = _extras(stream)
    except (struct.error, IndexError):
        extras = []
    _fill_charts(book, extras)
    target = Workbook()
    target.remove(target.active)
    if book.datemode:
        target.epoch = CALENDAR_MAC_1904
    for number, source in enumerate(book.sheets()):
        sheet = target.create_sheet()
        sheet.title = _title(source.name, target.sheetnames[:-1])
        sheet.sheet_state = {1: "hidden", 2: "veryHidden"}.get(source.visibility, "visible")
        styles = _Styles(book, sheet)
        for row in range(source.nrows):
            for column in range(source.row_len(row)):
                kind = source.cell_type(row, column)
                if kind == xlrd.XL_CELL_EMPTY:
                    continue
                index = source.cell_xf_index(row, column)
                cell = sheet.cell(row + 1, column + 1)
                value = source.cell_value(row, column)
                if kind == xlrd.XL_CELL_TEXT:
                    text = _ILLEGAL.sub("", value)
                    runs = source.rich_text_runlist_map.get((row, column))
                    cell.value = _rich(book, text, runs, book.xf_list[index].font_index, styles) if runs and text == value and index < len(book.xf_list) else text
                    if isinstance(cell.value, str):
                        cell.data_type = "s"  # '='로 시작하는 글을 수식으로 바꾸지 않는다
                elif kind == xlrd.XL_CELL_BOOLEAN:
                    cell.value = bool(value)
                elif kind == xlrd.XL_CELL_ERROR:
                    cell.value = xlrd.error_text_from_code.get(value, "#VALUE!")
                elif kind != xlrd.XL_CELL_BLANK:
                    cell.value = int(value) if abs(value) < 1e15 and value == int(value) else value if value == value else None
                cell._style = copy(styles.get(index))
        for top, bottom, left, right in source.merged_cells:
            if bottom - top > 1 or right - left > 1:
                sheet.merge_cells(start_row=top + 1, end_row=bottom, start_column=left + 1, end_column=right)
        for row, info in source.rowinfo_map.items():
            if info.hidden:
                sheet.row_dimensions[row + 1].hidden = True
        for column, info in source.colinfo_map.items():
            if info.hidden and column < 16384:
                sheet.column_dimensions[get_column_letter(column + 1)].hidden = True
            elif info.width and column < 256:
                sheet.column_dimensions[get_column_letter(column + 1)].width = info.width / 256
        for (row, column), note in source.cell_note_map.items():
            sheet.cell(row + 1, column + 1).comment = Comment(_ILLEGAL.sub("", note.text or ""), _ILLEGAL.sub("", note.author or ""))
        for link in source.hyperlink_list:
            if link.url_or_path and link.frowx < source.nrows and link.fcolx < source.ncols:
                address = link.url_or_path if isinstance(link.url_or_path, str) else link.url_or_path.decode("cp949", "replace")
                sheet.cell(link.frowx + 1, link.fcolx + 1).hyperlink = _ILLEGAL.sub("", address)
        _filter(book, number, sheet)
        book.unload_sheet(number)
    if not target.sheetnames:
        raise LegacyError("통합문서에 읽을 워크시트가 없습니다.")
    out = io.BytesIO()
    target.save(out)
    return _with_drawings(out.getvalue(), extras), extras


def _title(name: str, used: list[str]) -> str:
    title = re.sub(r"[\\*?:/\[\]]", "_", _ILLEGAL.sub("", name))[:31] or "Sheet"
    base, at = title, 2
    while title.casefold() in {each.casefold() for each in used}:
        title, at = f"{base[:28]}_{at}", at + 1
    return title


def _filter(book, number: int, sheet) -> None:
    """자동 필터 범위: 필터로 가려진 행과 직접 숨긴 행을 가른다."""
    from openpyxl.utils import get_column_letter
    for item in book.name_map.get("\x0d", []):
        if item.scope != number:
            continue
        try:
            _, top, bottom, left, right = item.area2d()
        except Exception:  # noqa: BLE001 — 범위를 읽지 못하면 필터 없이 둔다
            continue
        sheet.auto_filter.ref = f"{get_column_letter(left + 1)}{top + 1}:{get_column_letter(right)}{bottom}"


# ---------------------------------------------------------------- 셀 위 개체 넣기

def _with_drawings(data: bytes, extras: list[SheetExtra]) -> bytes:
    """openpyxl이 쓴 사본에 글상자·그림(DrawingML)과 체크박스(VML), 머리글을 넣는다."""
    if not any(extra.drawn or extra.header or extra.footer for extra in extras):
        return data
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    types = files["[Content_Types].xml"].decode()
    media: dict[bytes, str] = {}
    for number, extra in enumerate(extras, start=1):
        path = f"xl/worksheets/sheet{number}.xml"
        if path not in files:
            continue
        text = files[path].decode("utf-8")
        rel_path = f"xl/worksheets/_rels/sheet{number}.xml.rels"
        relations = files.get(rel_path, b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>').decode("utf-8")
        inserts = ""
        if extra.header or extra.footer:
            text = re.sub(r"<headerFooter\b.*?(?:/>|</headerFooter>)", "", text, flags=re.S)
            inserts += "<headerFooter>" + "".join(f"<{tag}>{escape(_ILLEGAL.sub('', value))}</{tag}>" for tag, value in (("oddHeader", extra.header), ("oddFooter", extra.footer)) if value) + "</headerFooter>"
        shapes = [item for item in extra.drawn if item.kind in ("text", "chart") or item.kind == "picture" and item.picture]
        if shapes:
            body, inner, drawn = _drawing(shapes, media, number)
            for name, chart in drawn.items():
                files[f"xl/charts/{name}"] = chart
                types = types.replace("</Types>", f'<Override PartName="/xl/charts/{name}" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/></Types>')
            files[f"xl/drawings/drawing{1000 + number}.xml"] = body
            files[f"xl/drawings/_rels/drawing{1000 + number}.xml.rels"] = inner
            types = types.replace("</Types>", f'<Override PartName="/xl/drawings/drawing{1000 + number}.xml" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/></Types>')
            relations = _related(relations, "rIdDrawn", "drawing", f"/xl/drawings/drawing{1000 + number}.xml")
            inserts += '<drawing xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rIdDrawn"/>'
        controls = [item for item in extra.drawn if item.kind == "control"]
        if controls:
            vml = _controls(controls)
            kept = re.search(r"<legacyDrawing\b[^>]*/>", text)
            existing = re.search(r'Target="([^"]*vml)"', relations)
            if kept and existing:
                name = existing[1].lstrip("/")
                files[name] = files[name].replace(b"</xml>", vml.encode("utf-8") + b"</xml>")
            else:
                name = f"xl/drawings/vmlDrawing{1000 + number}.vml"
                files[name] = (f'<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:x="urn:schemas-microsoft-com:office:excel">{vml}</xml>').encode("utf-8")
                relations = _related(relations, "rIdControls", "vmlDrawing", f"/{name}")
                inserts += '<legacyDrawing xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rIdControls"/>'
                if 'Extension="vml"' not in types:
                    types = types.replace("</Types>", '<Default Extension="vml" ContentType="application/vnd.openxmlformats-officedocument.vmlDrawing"/></Types>')
        if inserts:
            at = text.find("<legacyDrawing")
            at = at if at >= 0 else text.rfind("</worksheet>")
            files[path] = (text[:at] + inserts + text[at:]).encode("utf-8")
            files[rel_path] = relations.encode("utf-8")
    for body, name in media.items():
        files[f"xl/media/{name}"] = body
        extension = name.rsplit(".", 1)[1]
        if f'Extension="{extension}"' not in types:
            types = types.replace("</Types>", f'<Default Extension="{extension}" ContentType="{_CONTENT[extension]}"/></Types>')
    files["[Content_Types].xml"] = types.encode("utf-8")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in files.items():
            archive.writestr(name, body)
    return out.getvalue()


def _related(relations: str, name: str, kind: str, target: str) -> str:
    entry = f'<Relationship Id="{name}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{kind}" Target="{target}"/>'
    return relations.replace("</Relationships>", entry + "</Relationships>") if "</Relationships>" in relations else re.sub(r"<Relationships([^>]*)/>", rf"<Relationships\1>{entry}</Relationships>", relations)


def _place(anchor: Anchor) -> str:
    left, _, top, _, right, _, bottom, _ = anchor
    spot = lambda tag, column, row: f"<xdr:{tag}><xdr:col>{column}</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{row}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:{tag}>"  # noqa: E731
    return spot("from", left, top) + spot("to", right, bottom)


def _chart_xml(chart: Chart) -> bytes:
    def cache(tag: str, points: dict[int, float | str], source: str) -> str:
        if not points:
            return ""
        numeric = all(isinstance(value, float) for value in points.values())
        kind = "num" if numeric else "str"
        body = "".join(f'<c:pt idx="{at}"><c:v>{escape(_ILLEGAL.sub("", format(value, ".15g") if isinstance(value, float) else value))}</c:v></c:pt>' for at, value in sorted(points.items()))
        body = f'<c:ptCount val="{max(points) + 1}"/>{body}'
        if not source:
            return f"<c:{tag}><c:{kind}Lit>{body}</c:{kind}Lit></c:{tag}>"
        return f"<c:{tag}><c:{kind}Ref><c:f>{escape(source)}</c:f><c:{kind}Cache>{body}</c:{kind}Cache></c:{kind}Ref></c:{tag}>"

    def name(each: Series) -> str:
        if not each.name:
            return ""
        shown = f'<c:strCache><c:ptCount val="1"/><c:pt idx="0"><c:v>{escape(_ILLEGAL.sub("", each.name))}</c:v></c:pt></c:strCache>'
        return f"<c:tx><c:strRef><c:f>{escape(each.names[0])}</c:f>{shown}</c:strRef></c:tx>" if 0 in each.names else f"<c:tx><c:v>{escape(_ILLEGAL.sub('', each.name))}</c:v></c:tx>"

    names = ("xVal", "yVal") if chart.kind == "scatterChart" else ("cat", "val")
    series = "".join(f'<c:ser><c:idx val="{at}"/><c:order val="{at}"/>' + name(each)
                     + cache(names[0], each.categories, each.names.get(2, "")) + cache(names[1], each.values, each.names.get(1, "")) + "</c:ser>"
                     for at, each in enumerate(chart.series))
    first = {"barChart": '<c:barDir val="col"/>', "scatterChart": '<c:scatterStyle val="lineMarker"/>', "radarChart": '<c:radarStyle val="marker"/>'}.get(chart.kind, "")
    axes = "" if chart.kind == "pieChart" else '<c:axId val="1"/><c:axId val="2"/>'
    title = f"<c:title><c:tx><c:rich><a:bodyPr/><a:p><a:r><a:t>{escape(_ILLEGAL.sub('', chart.title))}</a:t></a:r></a:p></c:rich></c:tx></c:title>" if chart.title else ""
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
            f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><c:chart>{title}<c:plotArea><c:layout/><c:{chart.kind}>{first}{series}{axes}</c:{chart.kind}>'
            + ("" if chart.kind == "pieChart" else '<c:catAx><c:axId val="1"/><c:scaling/><c:axPos val="b"/><c:crossAx val="2"/></c:catAx><c:valAx><c:axId val="2"/><c:scaling/><c:axPos val="l"/><c:crossAx val="1"/></c:valAx>')
            + "</c:plotArea></c:chart></c:chartSpace>").encode("utf-8")


def _drawing(items: list[Drawn], media: dict[bytes, str], sheet: int) -> tuple[bytes, bytes, dict[str, bytes]]:
    body, relations = [], []
    charts: dict[str, bytes] = {}
    for index, item in enumerate(items, start=1):
        if item.kind == "picture":
            extension, data = item.picture
            name = media.setdefault(data, f"image{1001 + len(media)}.{extension}")
            relations.append(f'<Relationship Id="rId{index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="/xl/media/{name}"/>')
            shape = (f'<xdr:pic><xdr:nvPicPr><xdr:cNvPr id="{index + 1}" name={quoteattr(name)}/><xdr:cNvPicPr/></xdr:nvPicPr><xdr:blipFill>'
                     f'<a:blip r:embed="rId{index}"/><a:stretch><a:fillRect/></a:stretch></xdr:blipFill><xdr:spPr><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr></xdr:pic>')
        elif item.kind == "chart":
            name = f"chart{1000 * sheet + index}.xml"
            charts[name] = _chart_xml(item.chart)
            relations.append(f'<Relationship Id="rId{index}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart" Target="/xl/charts/{name}"/>')
            shape = (f'<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="{index + 1}" name="Chart {index}"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr>'
                     '<xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
                     f'<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" r:id="rId{index}"/></a:graphicData></a:graphic></xdr:graphicFrame>')
        else:
            lines = "".join(f"<a:p><a:r><a:t>{escape(_ILLEGAL.sub('', line))}</a:t></a:r></a:p>" if line.strip() else "<a:p/>" for line in item.text.replace("\r", "\n").split("\n"))
            shape = (f'<xdr:sp macro="" textlink=""><xdr:nvSpPr><xdr:cNvPr id="{index + 1}" name="TextBox {index}"/><xdr:cNvSpPr txBox="1"/></xdr:nvSpPr>'
                     f'<xdr:spPr><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></xdr:spPr><xdr:txBody><a:bodyPr/><a:lstStyle/>{lines}</xdr:txBody></xdr:sp>')
        body.append(f"<xdr:twoCellAnchor>{_place(item.anchor)}{shape}<xdr:clientData/></xdr:twoCellAnchor>")
    drawing = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
               'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
               + "".join(body) + "</xdr:wsDr>")
    related = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + "".join(relations) + "</Relationships>"
    return drawing.encode("utf-8"), related.encode("utf-8"), charts


def _controls(items: list[Drawn]) -> str:
    out = []
    for index, item in enumerate(items, start=1):
        left, _, top, _, right, _, bottom, _ = item.anchor
        label = escape(_ILLEGAL.sub("", item.text.replace("\r", " ").replace("\n", " ")))
        state = f"<x:Checked>{item.state}</x:Checked>" if item.state else ""
        out.append(f'<v:shape id="_x0000_s9{index:03d}" type="#_x0000_t201" style="position:absolute"><v:textbox><div>{label}</div></v:textbox>'
                   f'<x:ClientData ObjectType="{item.control}"><x:Anchor>{left}, 0, {top}, 0, {right}, 0, {bottom}, 0</x:Anchor>{state}</x:ClientData></v:shape>')
    return "".join(out)


# ---------------------------------------------------------------- XML 스프레드시트 2003

_SS = "{urn:schemas-microsoft-com:office:spreadsheet}"


def from_xml(data: bytes) -> bytes:
    """'XML 스프레드시트 2003'(업무 시스템이 .xls로 내려 주는 형식) → XLSX 사본. 값·표시 형식·병합·숨긴 행·열·메모를 옮긴다."""
    from datetime import datetime
    import xml.etree.ElementTree as ET
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.utils import get_column_letter
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise LegacyError("XML 스프레드시트를 읽을 수 없습니다.") from exc
    get = lambda element, name, default=None: element.get(_SS + name, default)  # noqa: E731
    formats = {get(style, "ID"): get(found, "Format") for style in root.iter(_SS + "Style") if (found := style.find(_SS + "NumberFormat")) is not None}
    known = {"Short Date": "yyyy-mm-dd", "General Date": "yyyy-mm-dd hh:mm", "Percent": "0.00%", "Fixed": "0.00", "Standard": "#,##0.00", "Scientific": "0.00E+00"}
    target = Workbook()
    target.remove(target.active)
    for source in root.iter(_SS + "Worksheet"):
        sheet = target.create_sheet()
        sheet.title = _title(get(source, "Name", "Sheet"), target.sheetnames[:-1])
        shown = source.find("{urn:schemas-microsoft-com:office:excel}WorksheetOptions")
        visible = shown.findtext("{urn:schemas-microsoft-com:office:excel}Visible") if shown is not None else None
        sheet.sheet_state = {"SheetHidden": "hidden", "SheetVeryHidden": "veryHidden"}.get(visible or "", "visible")
        table = source.find(_SS + "Table")
        if table is None:
            continue
        at = 0
        for column in table.findall(_SS + "Column"):
            at = int(get(column, "Index", at + 1))
            for index in range(at, at + int(get(column, "Span", 0)) + 1):
                if get(column, "Hidden") == "1":
                    sheet.column_dimensions[get_column_letter(index)].hidden = True
            at += int(get(column, "Span", 0))
        row_number = 0
        for row in table.findall(_SS + "Row"):
            row_number = int(get(row, "Index", row_number + 1))
            if get(row, "Hidden") == "1":
                sheet.row_dimensions[row_number].hidden = True
            column_number = 0
            for source_cell in row.findall(_SS + "Cell"):
                column_number = int(get(source_cell, "Index", column_number + 1))
                cell = sheet.cell(row_number, column_number)
                value = source_cell.find(_SS + "Data")
                if value is not None:
                    text = _ILLEGAL.sub("", "".join(value.itertext()))
                    kind = get(value, "Type", "String")
                    try:
                        cell.value = (float(text) if kind == "Number" else datetime.fromisoformat(text) if kind == "DateTime" else text == "1" if kind == "Boolean" else text)
                    except ValueError:
                        cell.value = text
                    if isinstance(cell.value, float) and cell.value.is_integer() and abs(cell.value) < 1e15:
                        cell.value = int(cell.value)
                    if isinstance(cell.value, str):
                        cell.data_type = "s"
                code = formats.get(get(source_cell, "StyleID"))
                if code:
                    cell.number_format = known.get(code, code)
                note = source_cell.find(_SS + "Comment")
                if note is not None:
                    cell.comment = Comment(_ILLEGAL.sub("", "".join(note.itertext()).strip()), get(note, "Author", ""))
                across, down = int(get(source_cell, "MergeAcross", 0)), int(get(source_cell, "MergeDown", 0))
                if across or down:
                    sheet.merge_cells(start_row=row_number, end_row=row_number + down, start_column=column_number, end_column=column_number + across)
                column_number += across
            row_number += int(get(row, "Span", 0))
    if not target.sheetnames:
        raise LegacyError("XML 스프레드시트에 시트가 없습니다.")
    out = io.BytesIO()
    target.save(out)
    return out.getvalue()
