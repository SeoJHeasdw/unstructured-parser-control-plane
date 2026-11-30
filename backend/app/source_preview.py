"""Read a bounded window of an original worksheet for parsing review."""
import re
import zipfile
from pathlib import Path

from app.adapters.base import ParserError
from app.fidelity.probe import _part, _rels, q

_CELL = re.compile(r"[A-Z]{1,3}[1-9][0-9]{0,6}")
# Excel이 한 칸에 담을 수 있는 최대 글자 수. 이보다 긴 값은 다른 프로그램이 만든 파일에서만 나온다.
CELL_LIMIT = 32_767
# 열 너비(<cols>)는 시트 XML에서 칸 데이터(<sheetData>)보다 앞에 온다. 그 앞부분만 읽는다.
_HEAD_LIMIT = 1 << 20
_SHEET_DATA = re.compile(rb"<(?:\w+:)?sheetData\b")
_COL = re.compile(r"<(?:\w+:)?col\b([^>]*)>")
_FORMAT = re.compile(r"<(?:\w+:)?sheetFormatPr\b([^>]*)>")
_ATTR = re.compile(r'(\w+)="([^"]*)"')
# 기본 글꼴(Calibri 11)의 숫자 폭 7px 기준으로 Excel이 저장한 열 너비(패딩 포함 문자 수)를 화면 픽셀로 바꾼다.
_DIGIT_PX = 7
_DEFAULT_PX = 64


def _sheet_head(path: Path, title: str) -> str | None:
    with zipfile.ZipFile(path) as archive:
        workbook = _part(archive, "xl/workbook.xml")
        if workbook is None:
            return None
        rels = _rels(archive, "xl/workbook.xml")
        part = next((rels.get(sheet.get(q("r", "id")) or "") for sheet in workbook.iter(q("x", "sheet")) if sheet.get("name") == title), "")
        if not part:
            return None
        head = b""
        with archive.open(part) as stream:
            while len(head) < _HEAD_LIMIT:
                chunk = stream.read(64 * 1024)
                if not chunk:
                    break
                head += chunk
                found = _SHEET_DATA.search(head)
                if found:
                    return head[:found.start()].decode("utf-8", "replace")
    return None


def column_layout(path: Path, title: str, first_col: int, last_col: int) -> tuple[list[int], list[bool]] | None:
    """창 안 열들의 (화면 폭 px, 숨김). 열 너비를 읽지 못하면 None(화면은 내용에 맞춰 그린다)."""
    try:
        head = _sheet_head(path, title)
    except (OSError, zipfile.BadZipFile, KeyError, RuntimeError):
        return None
    if head is None or "<!DOCTYPE" in head or "<!ENTITY" in head:
        return None
    default = _DEFAULT_PX
    found = _FORMAT.search(head)
    if found:
        attrs = dict(_ATTR.findall(found.group(1)))
        try:
            default = round(float(attrs["defaultColWidth"]) * _DIGIT_PX) if "defaultColWidth" in attrs else default
        except ValueError:
            pass
    widths = [default] * (last_col - first_col + 1)
    hidden = [False] * len(widths)
    for match in _COL.finditer(head):
        attrs = dict(_ATTR.findall(match.group(1)))
        try:
            low, high = int(attrs.get("min", "0")), int(attrs.get("max", "0"))
            width = round(float(attrs["width"]) * _DIGIT_PX) if "width" in attrs else None
        except ValueError:
            continue
        for column in range(max(low, first_col), min(high, last_col) + 1):
            if width is not None:
                widths[column - first_col] = width
            hidden[column - first_col] = attrs.get("hidden") in ("1", "true")
    return widths, hidden


def worksheet_preview(path: Path, sheet: str | None, cell: str) -> dict:
    from openpyxl import load_workbook
    from openpyxl.utils.cell import coordinate_to_tuple, get_column_letter
    from openpyxl.worksheet._read_only import ReadOnlyWorksheet

    if not _CELL.fullmatch(cell):
        raise ParserError("셀 주소를 확인해 주세요.")
    row, column = coordinate_to_tuple(cell)
    if row > 1_048_576 or column > 16_384:
        raise ParserError("셀 주소가 워크시트 범위를 벗어납니다.")
    try:
        book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            sheets = [entry.title for entry in book.worksheets if isinstance(entry, ReadOnlyWorksheet)]
            if not sheets or (sheet is not None and sheet not in sheets):
                raise ParserError("워크시트를 찾을 수 없습니다.")
            title = sheet or sheets[0]
            first_row, first_col = max(1, row - 3), max(1, column - 2)
            last_row, last_col = min(1_048_576, row + 8), min(16_384, column + 4)
            values = book[title].iter_rows(min_row=first_row, max_row=last_row, min_col=first_col,
                                          max_col=last_col, values_only=True)
            rows, cut = [], []
            for r, cells in enumerate(values):
                texts = []
                for c, value in enumerate(cells):
                    text = str(value) if value is not None else ""
                    if len(text) > CELL_LIMIT:
                        cut.append([r, c, len(text)])
                        text = text[:CELL_LIMIT]
                    texts.append(text)
                rows.append(texts)
            rows.extend([[""] * (last_col - first_col + 1) for _ in range(last_row - first_row + 1 - len(rows))])
        finally:
            book.close()
        from app.xlsx_controls import control_texts, read_controls
        try:
            controls, _ = read_controls(path)
        except Exception:  # noqa: BLE001 — 체크박스는 보조 글자다
            controls = {}
        for (row_number, column_number), mark in control_texts(controls.get(title, [])).items():
            if first_row <= row_number <= last_row and first_col <= column_number <= last_col:
                old = rows[row_number - first_row][column_number - first_col]
                rows[row_number - first_row][column_number - first_col] = f"{old} {mark}" if old.strip() else mark
        layout = column_layout(path, title, first_col, last_col)
        return {"kind": "sheet", "sheets": sheets, "sheet": title, "first_row": first_row, "cell": cell,
                "columns": [get_column_letter(index) for index in range(first_col, last_col + 1)], "rows": rows,
                "widths": layout[0] if layout else None, "hidden": layout[1] if layout else None, "cut": cut}
    except ParserError:
        raise
    except Exception as exc:
        raise ParserError("원본 워크시트를 읽을 수 없습니다.") from exc
