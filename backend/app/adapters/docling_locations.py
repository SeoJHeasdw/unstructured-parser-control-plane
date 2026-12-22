"""Map Docling's emitted Markdown rows to their original page or worksheet."""
import re
from bisect import bisect_right
from app.adapters.base import MARKDOWN_TEXT
from app.models import ResultLocation

_TABLE_SEPARATOR = re.compile(r"^\s*\|(?:\s*:?-+:?\s*\|)+\s*$")


def markdown_parts(document, markdown: str):
    """Docling 직렬화 조각별 (시작 줄, 끝 줄, 조각 글, 문서 항목). 조각을 이어 붙인 글이 저장 결과와 다르면 None."""
    from docling_core.transforms.serializer.markdown import MarkdownDocSerializer, MarkdownParams
    from docling_core.types.doc.document import DEFAULT_CONTENT_LAYERS, DOCUMENT_TOKENS_EXPORT_LABELS

    serializer = MarkdownDocSerializer(doc=document, params=MarkdownParams(
        labels=DOCUMENT_TOKENS_EXPORT_LABELS, layers=DEFAULT_CONTENT_LAYERS, **MARKDOWN_TEXT,
    ))
    parts = [part for part in serializer.get_parts() if part.text]
    # Offsets are meaningful only when these serializer parts reproduce the stored text.
    if "\n\n".join(part.text for part in parts) != markdown:
        return None
    spans = []
    line = 1
    for part in parts:
        end = line + part.text.count("\n")
        spans.append((line, end, part.text, part.get_unique_doc_items()))
        line = end + 2
    return spans


def markdown_locations(document, markdown: str, extension: str, parts=None, maps=None) -> list[ResultLocation]:
    """PDF·PPTX는 쪽(슬라이드) 번호, XLSX·XLSM 표와 표 밖 한 줄 글은 시트·행·열.
    maps: 숨긴 행·열을 뺀 표의 {표 참조: (남은 시트 행, 남은 시트 열)}."""
    from docling_core.types.doc.document import TableItem

    parts = parts if parts is not None else markdown_parts(document, markdown)
    if parts is None:
        return []
    locations = []
    for line, end, text, items in parts:
        text_lines = text.split("\n")
        if extension in ("PDF", "PPTX"):
            pages = {prov.page_no for item in items for prov in item.prov}
            if len(pages) == 1:
                locations.append(ResultLocation(start_line=line, end_line=end, page=pages.pop()))
            elif pages and extension == "PDF":
                locations.extend(_pdf_spans(items, text, text_lines, line))
        elif len(items) == 1 and isinstance(items[0], TableItem):
            locations.extend(_worksheet_rows(document, items[0], text_lines, line, maps))
        elif any(isinstance(item, TableItem) for item in items):
            # 한 시트에 표가 여럿이면(빈 행으로 나뉜 블록, 따로 떨어진 병합 비고 행) 직렬화기가 시트 묶음 하나로 낸다.
            locations.extend(_grouped_tables(document, [item for item in items if isinstance(item, TableItem)], text_lines, line, maps))
            if extension in ("XLSX", "XLSM"):
                locations.extend(_sheet_texts(document, [item for item in items if not isinstance(item, TableItem)], text_lines, line))
        elif extension in ("XLSX", "XLSM"):
            locations.extend(_sheet_texts(document, items, text_lines, line))
    return locations


def _grouped_tables(document, tables, lines: list[str], first_line: int, maps=None) -> list[ResultLocation]:
    """조각 안의 표 블록(빈 줄로 나뉜 '|' 블록)을 문서 순서의 표 항목과 짝짓는다. 수가 다르면 짝을 정할 수 없어 위치를 남기지 않는다."""
    blocks, start = [], None
    for index, text in enumerate(lines + [""]):
        if text.strip():
            start = index if start is None else start
            continue
        if start is not None and lines[start].lstrip().startswith("|") and any(_TABLE_SEPARATOR.fullmatch(t) for t in lines[start:index]):
            blocks.append((start, index))
        start = None
    if len(blocks) != len(tables):
        blocks = _blocks_of(tables, blocks, lines)
        if blocks is None:
            return []
    result = []
    for table, (begin, end) in zip(tables, blocks):
        result.extend(_worksheet_rows(document, table, lines[begin:end], first_line + begin, maps))
    return result


def _blocks_of(tables, blocks, lines: list[str]):
    """표 블록이 표 항목보다 많을 때(차트 그림도 데이터를 표로 낸다) 머리글 행이 같은 블록을 차례로 고른다. 못 고르면 None."""
    def head(cells) -> list[str]:
        return [" ".join(str(text).split()) for text in cells]
    chosen, start = [], 0
    for table in tables:
        grid = table.data.grid if table.data.num_rows else []
        expected = head(cell.text for cell in grid[0]) if grid else []
        found = next((i for i in range(start, len(blocks))
                      if head(part for part in lines[blocks[i][0]].strip().strip("|").split("|")) == expected), None)
        if found is None:
            return None
        chosen.append(blocks[found])
        start = found + 1
    return chosen


def sheet_blocks(markdown: str, locations: list[ResultLocation], sheet: str) -> list[tuple[int, int, int]]:
    """그 시트의 덩어리(빈 줄로 나뉜 글·표)마다 (맨 위 시트 행, 첫 줄, 끝 줄). 시트 행을 아는 덩어리만, 줄 순서대로."""
    lines = markdown.split("\n")
    blocks: dict[tuple[int, int], int] = {}
    for location in locations:
        if location.sheet != sheet or location.row is None:
            continue
        start = end = location.start_line
        known = next((span for span in reversed(blocks) if span[0] <= start <= span[1]), None)
        if known is None:
            while start > 1 and lines[start - 2].strip():
                start -= 1
            while end < len(lines) and lines[end].strip():
                end += 1
            known = (start, end)
        blocks[known] = min(blocks.get(known, location.row), location.row)
    return [(row, start, end) for (start, end), row in sorted(blocks.items())]


def sheet_of(document, item) -> str | None:
    """항목이 속한 워크시트 이름(Docling은 시트마다 'sheet' 묶음을 둔다)."""
    node, guard = item, 0
    while node is not None and getattr(node, "parent", None) is not None and guard < 32:
        node = node.parent.resolve(document)
        guard += 1
        if getattr(node, "label", None) == "sheet" and getattr(node, "name", None):
            return node.name
    return None


def _pdf_spans(items, text: str, lines: list[str], first_line: int) -> list[ResultLocation]:
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)
    result = []
    for item in items:
        body = getattr(item, "text", "")
        anchor = text.find(body) if body else -1
        if anchor < 0 or text.find(body, anchor + 1) >= 0:
            continue
        for prov in item.prov:
            begin, end = prov.charspan
            if not 0 <= begin < end <= len(body):
                continue
            begin, end = anchor + begin, anchor + end
            for index in range(bisect_right(starts, begin) - 1, bisect_right(starts, end - 1)):
                offset = starts[index]
                lo, hi = max(0, begin - offset), min(len(lines[index]), end - offset)
                if lo < hi:
                    # Browser string offsets are UTF-16 code units.
                    line = first_line + index
                    result.append(ResultLocation(start_line=line, end_line=line, page=prov.page_no,
                                                 start_offset=len(lines[index][:lo].encode("utf-16-le")) // 2,
                                                 end_offset=len(lines[index][:hi].encode("utf-16-le")) // 2))
    return result


def _sheet_texts(document, items, lines: list[str], first_line: int) -> list[ResultLocation]:
    """시트 조각 안의 표 밖 글 줄을 그 글 항목과 짝지어 시트 칸 위치를 단다(같은 글이면 앞 줄부터)."""
    used: set[int] = set()
    located = []
    for item in items:
        text = (getattr(item, "text", "") or "").strip()
        index = next((i for i, line in enumerate(lines) if i not in used and text and line.strip() == text), None)
        if index is not None:
            used.add(index)
            located.extend(_worksheet_text(document, item, first_line + index))
    return located


def _worksheet_text(document, item, line: int) -> list[ResultLocation]:
    """시트의 표 밖 한 줄 글. Docling은 표 맨 위 전체 너비 병합 행 같은 글도 시트 칸 좌표(bbox)를 남긴다."""
    if len(getattr(item, "prov", None) or []) != 1 or item.parent is None:
        return []
    sheet = item.parent.resolve(document)
    if getattr(sheet, "label", None) != "sheet" or not sheet.name:
        return []
    box = item.prov[0].bbox
    if box.coord_origin != "TOPLEFT" or not all(float(v).is_integer() for v in (box.l, box.t, box.r, box.b)) or box.r <= box.l:
        return []
    return [ResultLocation(start_line=line, end_line=line, sheet=sheet.name, row=int(box.t) + 1, column=int(box.l) + 1,
                           columns=int(box.r) - int(box.l))]


def _worksheet_rows(document, table, lines: list[str], start_line: int, maps=None) -> list[ResultLocation]:
    if len(table.prov) != 1 or table.parent is None:
        return []
    sheet = table.parent.resolve(document)
    if getattr(sheet, "label", None) != "sheet" or not sheet.name:
        return []
    box = table.prov[0].bbox
    if box.coord_origin != "TOPLEFT" or not all(float(v).is_integer() for v in (box.l, box.t, box.r, box.b)):
        return []
    left, top = int(box.l), int(box.t)
    width, height = int(box.r) - left, int(box.b) - top
    sep = next((i for i, line in enumerate(lines) if _TABLE_SEPARATOR.fullmatch(line)), 0)
    row_indexes = [sep - 1, *range(sep + 1, len(lines))]
    kept = (maps or {}).get(table.self_ref)
    if kept:  # 숨긴 행·열을 뺀 표: 남은 시트 행을 차례로 짝짓는다
        rows, cols = kept
        if sep == 0 or len(rows) != len(row_indexes) or len(cols) != table.data.num_cols:
            return []
        if any(not lines[i].strip().startswith("|") for i in row_indexes):
            return []
        return [ResultLocation(start_line=start_line + index, end_line=start_line + index, sheet=sheet.name,
                               row=rows[offset], column=cols[0], columns=cols[-1] - cols[0] + 1)
                for offset, index in enumerate(row_indexes)]
    # Flattened headers or missing rows make an exact worksheet row ambiguous.
    if sep == 0 or height != len(row_indexes) or width != table.data.num_cols:
        return []
    if any(not lines[i].strip().startswith("|") for i in row_indexes):
        return []
    return [ResultLocation(start_line=start_line + index, end_line=start_line + index,
                           sheet=sheet.name, row=top + offset + 1, column=left + 1, columns=width)
            for offset, index in enumerate(row_indexes)]
