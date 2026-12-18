"""PDF 글자 층에서 역순으로 저장된 번호 단락 두 단을 왼쪽부터 읽는다."""
import re

_SECTION = re.compile(r"^\s*([1-9]\d{0,2})\.(\d{1,3})[.)]?\s+\S")


def numbered_columns(page, textpage, text: str) -> str:
    if ".1" not in text or ".2" not in text or page.get_rotation():
        return text
    lines = text.splitlines(keepends=True)
    sections = [(i, int(m[1]), int(m[2])) for i, line in enumerate(lines) if (m := _SECTION.match(line))]
    if len(sections) < 4:
        return text
    start, right, _ = sections[0]
    split = next((i for i, major, minor in sections if major == right - 1 and minor == 1), None)
    if split is None:
        return text
    for begin, end, major in ((start, split, right), (split, len(lines), right - 1)):
        numbers = [(a, b) for i, a, b in sections if begin <= i < end]
        if len(numbers) < 2 or numbers != [(major, n + 1) for n in range(len(numbers))]:
            return text
    # PDFium의 문자 인덱스와 추출 문자열은 합자·대체 글자에서 어긋날 수 있다.
    if textpage.count_chars() != len(text) or textpage.get_text_range() != text:
        return text
    width, height = page.get_size()
    offsets = []
    offset = 0
    for line in lines:
        offsets.append(offset)
        offset += len(line)

    def position(i):
        line = lines[i]
        first = offsets[i] + len(line) - len(line.lstrip())
        last = offsets[i] + len(line.rstrip()) - 1
        if last <= first:
            return None
        x, y, _, top = textpage.get_charbox(first)
        _, bottom, edge, _ = textpage.get_charbox(last)
        if edge <= x or abs(y - bottom) > max(5, top - y):
            return None
        return x, edge, y

    from pypdfium2 import PdfiumError
    try:
        boxes = [position(i) for i in range(start, len(lines))]
    except (PdfiumError, ValueError, IndexError):
        return text
    if any(box is None for box in boxes):
        return text
    east, west = boxes[:split - start], boxes[split - start:]
    if min(x for x, _, _ in east) < width * .48 or max(edge for _, edge, _ in west) > width * .48:
        return text
    if min(x for x, _, _ in east) - max(edge for _, edge, _ in west) < width * .05:
        return text
    if abs(east[0][2] - west[0][2]) > height * .025 or abs(east[-1][2] - west[-1][2]) > height * .05:
        return text
    for column in (east, west):
        if any(a[2] <= b[2] for a, b in zip(column, column[1:])):
            return text
    return "\n".join(line.rstrip("\r\n") for line in lines[:start] + lines[split:] + lines[start:split])
