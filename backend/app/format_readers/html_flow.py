"""HTML을 화면에 보이는 글로 편다: 위·아래첨자(태그·스타일), 기호 글꼴(Symbol의 m은 µ), 양식 칸의 값, 끝까지 이어지는 세로 병합,
화면을 나누려고 쓴 바깥 표.

Docling과 표준 라이브러리 읽기는 글꼴·정렬을 보지 않아 <font face="Symbol">m</font>g을 mg로 읽는다. 파서에 넘기는 글과 원본 글자가
이 모듈로 편 같은 글을 읽는다. 표 안의 표를 한 칸 글로 뭉치므로 배치용 바깥 표는 표가 아닌 글로 푼다. 바꿀 자리만 갈아 끼우고 나머지 글은 받은 그대로 둔다."""
from __future__ import annotations

from dataclasses import dataclass
import html
from html.parser import HTMLParser
import re

from app.textnorm import is_symbol_font, map_symbol_font_text, reads_attached, to_script

_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_INLINE = frozenset("a abbr b big cite code em font i ins kbd label mark q s samp small span strong tt u var".split())
_CELLS = frozenset({"td", "th"})
_ROW_GROUPS = frozenset({"tbody", "thead", "tfoot"})
_TABLE_TAGS = _CELLS | _ROW_GROUPS | {"tr", "caption", "colgroup", "col"}
HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)
_STYLE_BLOCK = re.compile(r"<style\b[^>]*>(.*?)</style\s*>", re.I | re.S)
_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_CLASS = re.compile(r"(?:[A-Za-z][\w-]*)?\.([\w-]+)")
_FAMILY = re.compile(r"(?<![\w-])font-family\s*:\s*([^;]+)", re.I)
_ALIGN = re.compile(r"(?<![\w-])vertical-align\s*:\s*(super|sub)\b", re.I)
_DEGREE = re.compile(r"(?<=\d)((?:\s|&nbsp;|&#160;)?)<sup\b[^>]*>(?:\s|<[^>]+>)*(?:[oO0º∘]|&ordm;)(?:\s|<[^>]+>)*</sup\s*>(?=(?:\s|&nbsp;|&#160;|<[^>]+>)*[CF](?![A-Za-z]))", re.I)
MARKS = {("checkbox", True): "☑", ("checkbox", False): "☐", ("radio", True): "◉", ("radio", False): "○"}
_TYPED = frozenset({"text", "number", "date", "datetime-local", "month", "week", "time", "email", "tel", "url", "search"})


@dataclass
class HtmlStats:
    scripts: int = 0       # 유니코드 첨자로 바꾼 곳
    scripts_kept: int = 0  # 바꿀 수 없어 앞 글자에 붙은 첨자
    symbols: int = 0       # 기호 글꼴 글자
    unmapped: int = 0      # 표에 없는 기호 글꼴 글자
    controls: int = 0      # 글로 적은 양식 칸(체크박스·단추·목록·입력값)
    layouts: int = 0       # 글로 푼 배치용 바깥 표


def _look(style: str) -> dict:
    """style 글이 정한 첨자·글꼴."""
    found = {}
    align, family = _ALIGN.search(style), _FAMILY.search(style)
    if align:
        found["script"] = "sup" if align.group(1).lower() == "super" else "sub"
    if family:
        found["font"] = html.unescape(family.group(1)).split(",")[0].strip().strip("\"'")
    return found


def _classes(markup: str) -> dict[str, dict]:
    """<style> 안의 간단한 클래스 규칙(.이름, 태그.이름) → 첨자·글꼴."""
    found: dict[str, dict] = {}
    for block in _STYLE_BLOCK.findall(markup):
        for selectors, body in _RULE.findall(re.sub(r"/\*.*?\*/|<!--|-->", "", block, flags=re.S)):
            look = _look(body)
            for selector in selectors.split(",") if look else ():
                name = _CLASS.fullmatch(selector.strip())
                if name:
                    found.setdefault(name.group(1).lower(), {}).update(look)
    return found


class _Table:
    """열린 표 하나: 표 태그 자리(marks)와 행마다 칸의 [글이 있음, 안에 표가 있음]."""

    def __init__(self, mark: tuple):
        self.marks: list[tuple[int, int, str, bool, bool]] = [mark]  # (시작, 끝, 태그, 여는 태그, 숨김)
        self.rows: list[list[list[bool]]] = []

    def is_layout(self) -> bool:
        """안에 표를 둔 표가 화면 배치용인지. 여러 칸짜리 행이 셋 이상이고 그 일부에만 표가 들었으면 자료 표로 본다."""
        nested = sum(any(cell[1] for cell in row) for row in self.rows)
        wide = sum(sum(cell[0] or cell[1] for cell in row) >= 2 for row in self.rows)
        return nested > 0 and not (wide >= 3 and nested * 2 <= wide)

    def as_blocks(self) -> list[tuple[int, int, str]]:
        """표 태그를 줄을 나누는 묶음(div)으로 바꾸는 편집. 닫지 않은 칸·행도 짝을 맞춘다."""
        edits, open_tags = [], []
        for start, end, tag, opening, hidden in self.marks:
            level = {"tr": 0, "caption": 0, "td": 1, "th": 1}.get(tag, -1)
            text = ""
            if opening or level >= 0 and any(item >= level for item in open_tags) or tag == "table" or tag in _ROW_GROUPS:
                while open_tags and open_tags[-1] >= max(level, 0):
                    open_tags.pop()
                    text += "</div>"
            if opening and level >= 0:
                open_tags.append(level)
                text += "<div hidden>" if hidden else "<div>"
            edits.append((start, end, text))
        return edits


class _Open:
    __slots__ = ("tag", "font", "script", "start", "text")

    def __init__(self, tag: str, font: str | None, script: str | None, start: int):
        self.tag, self.font, self.script, self.start = tag, font, script, start
        self.text: list[str] = []


class _Flow(HTMLParser):
    def __init__(self, markup: str):
        super().__init__(convert_charrefs=False)
        self.markup, self.classes, self.stats = markup, _classes(markup), HtmlStats()
        self.lines = [0, *(match.end() for match in re.finditer("\n", markup))]
        self.edits: list[tuple[int, int, str]] = []
        self.open: list[_Open] = []
        self.bounds: list[tuple[int, int, str, bool]] = []  # html·body 태그 (시작, 끝, 태그, 여는 태그)
        self.last_text = -1
        self.skip: str | None = None                     # 글이 아닌 자리(script·style)
        self.field: dict | None = None                   # 읽는 중인 select·textarea
        self.tables: list[_Table] = []                   # 열린 표(바깥 → 안쪽)
        self.groups: list[dict] = []                     # 열린 표: {"rows": 행 수, "endless": [(편집 자리, 그 행)]}

    def _at(self) -> int:
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def _tag_end(self, start: int) -> int:
        end = self.markup.find(">", start)
        return end + 1 if end >= 0 else len(self.markup)

    # ------------------------------------------------------------ 태그

    def _table_start(self, tag: str, start: int, values: dict) -> None:
        hidden = "hidden" in values or HIDDEN_STYLE.search(values.get("style", "")) is not None
        mark = (start, self._tag_end(start), tag, True, hidden)
        if tag == "table":
            if self.tables and self.tables[-1].rows and self.tables[-1].rows[-1]:
                self.tables[-1].rows[-1][-1][1] = True
            self.tables.append(_Table(mark))
        elif self.tables and tag in _TABLE_TAGS:
            table = self.tables[-1]
            table.marks.append(mark)
            if tag == "tr" or (tag in _CELLS and not table.rows):
                table.rows.append([])
            if tag in _CELLS:
                table.rows[-1].append([False, False])

    def _table_end(self) -> None:
        table = self.tables.pop()
        if table.is_layout():
            self.edits += table.as_blocks()
            self.stats.layouts += 1

    def close(self):
        super().close()
        while self.tables:
            self._table_end()
        self._one_document()

    def _one_document(self) -> None:
        """</body>·</html> 뒤에도 글이 이어지면(화면 여러 장을 이어 붙인 출력물) 한 문서로 잇는다. 브라우저는 그 글도 그린다."""
        ends = [mark for mark in self.bounds if not mark[3]]
        if ends and self.last_text > ends[0][0]:
            seen: set[str] = set()
            for start, end, tag, opening in self.bounds:
                if not opening or tag in seen:
                    self.edits.append((start, end, ""))
                seen.add(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_starttag(self, tag, attrs):
        start = self._at()
        if tag in ("html", "body"):
            self.bounds.append((start, self._tag_end(start), tag, True))
        values = {key: value or "" for key, value in attrs}
        if tag in ("script", "style"):
            self.skip = tag
            return
        if self.field is not None:
            if tag == "option" and self.field["tag"] == "select":
                self.field["options"].append(["selected" in values, []])
            return
        if tag == "input":
            self._input(start, values)
            return
        if tag in ("select", "textarea"):
            self.field = {"tag": tag, "start": start, "options": [], "many": "multiple" in values, "text": []}
            return
        self._table_start(tag, start, values)
        if tag in _VOID:
            return
        self._table(tag, start, values)
        if tag in _CELLS or tag == "tr":  # 닫지 않은 앞 칸의 글꼴이 이어지지 않게
            while self.open and self.open[-1].tag != "table" and any(item.tag in _CELLS for item in self.open):
                self.open.pop()
        look: dict = {}
        for name in values.get("class", "").lower().split():
            look.update(self.classes.get(name, {}))
        look.update(_look(values.get("style", "")))
        if tag == "font" and values.get("face"):
            look["font"] = values["face"].split(",")[0].strip().strip("\"'")
        script = tag if tag in ("sup", "sub") else look.get("script") if tag in _INLINE else None
        self.open.append(_Open(tag, look.get("font", self.open[-1].font if self.open else None), script, start))

    def handle_endtag(self, tag):
        if self.skip:
            self.skip = None if tag == self.skip else self.skip
            return
        start = self._at()
        if tag in ("html", "body"):
            self.bounds.append((start, self._tag_end(start), tag, False))
        if self.field is not None:
            if tag == self.field["tag"]:
                self._field(self._tag_end(start))
            return
        if self.tables and (tag == "table" or tag in _TABLE_TAGS):
            self.tables[-1].marks.append((start, self._tag_end(start), tag, False, False))
            if tag == "table":
                self._table_end()
        if tag == "table" or tag in _ROW_GROUPS:
            self._group_end(tag)
        at = next((index for index in reversed(range(len(self.open))) if self.open[index].tag == tag), None)
        if at is None:
            return
        closed = self.open[at]
        del self.open[at:]
        if not closed.script or not "".join(closed.text).strip():
            return
        text = "".join(closed.text)
        value = to_script(" ".join(text.split()) if text.strip() != text else text, closed.script)
        if value is None:
            self.stats.scripts_kept += not reads_attached(text, closed.script)
            return
        self.stats.scripts += 1
        end = self._tag_end(start)
        self.edits = [edit for edit in self.edits if not (closed.start <= edit[0] and edit[1] <= end)]
        self.edits.append((closed.start, end, html.escape(value, quote=False)))

    # ------------------------------------------------------------ 글자

    def _text(self, raw: str, text: str) -> None:
        if self.skip:
            return
        if self.field is not None:
            holder = self.field["options"][-1][1] if self.field["options"] else self.field["text"]
            holder.append(text)
            return
        if text.strip():
            self.last_text = self._at()
        if self.tables and text.strip() and self.tables[-1].rows and self.tables[-1].rows[-1]:
            self.tables[-1].rows[-1][-1][0] = True
        font, start = self.open[-1].font if self.open else None, self._at()
        if is_symbol_font(font) and text.strip():
            mapped, count, missing = map_symbol_font_text(font, text)
            self.stats.symbols += count
            self.stats.unmapped += missing
            if mapped != text:
                self.edits.append((start, start + len(raw), html.escape(mapped, quote=False)))
                text = mapped
        for item in self.open:
            if item.script:
                item.text.append(text)

    def handle_data(self, data):
        self._text(data, data)

    def _reference(self, raw: str) -> None:
        if self.markup.startswith(raw + ";", self._at()):
            raw += ";"
        self._text(raw, html.unescape(raw))

    def handle_entityref(self, name):
        self._reference(f"&{name}")

    def handle_charref(self, name):
        self._reference(f"&#{name}")

    # ------------------------------------------------------------ 양식 칸

    def _input(self, start: int, values: dict) -> None:
        kind, text = (values.get("type") or "text").lower(), None
        if kind in ("checkbox", "radio"):
            text = MARKS[kind, "checked" in values]
        elif kind in _TYPED:
            text = " ".join(values.get("value", "").split())
        if text and "hidden" not in values:
            self.stats.controls += 1
            self.edits.append((start, self._tag_end(start), f" {html.escape(text, quote=False)} "))

    def _field(self, end: int) -> None:
        field, self.field = self.field, None
        if field["tag"] == "textarea":
            lines = [line.strip() for line in "".join(field["text"]).splitlines()]
        else:
            texts = [(chosen, " ".join("".join(parts).split())) for chosen, parts in field["options"]]
            chosen = [text for picked, text in texts if picked]
            if not field["many"]:  # 고른 것이 없으면 브라우저는 첫 항목을 보인다
                chosen = chosen[-1:] or [text for _, text in texts[:1]]
            lines = [", ".join(text for text in chosen if text)]
        self.stats.controls += any(lines)
        self.edits.append((field["start"], end, " " + "<br>".join(html.escape(line, quote=False) for line in lines if line) + " "))

    # ------------------------------------------------------------ rowspan="0": 행 묶음 끝까지

    def _table(self, tag: str, start: int, values: dict) -> None:
        if tag == "table" or tag in _ROW_GROUPS:
            if tag != "table" and self.groups:
                self._group_end(tag)
            self.groups.append({"tag": tag, "rows": 0, "endless": []})
        elif tag == "tr" and self.groups:
            self.groups[-1]["rows"] += 1
        elif tag in _CELLS and self.groups and values.get("rowspan", "").strip() == "0":
            found = re.search(r"\browspan\s*=\s*[\"']?\s*0", self.markup[start:self._tag_end(start)], re.I)
            if found:
                self.groups[-1]["endless"].append((start + found.end() - 1, max(1, self.groups[-1]["rows"])))

    def _group_end(self, tag: str) -> None:
        while self.groups and (tag == "table" or self.groups[-1]["tag"] != "table"):
            group = self.groups.pop()
            self.edits += [(at, at + 1, str(max(1, group["rows"] - row + 1))) for at, row in group["endless"]]
            if group["tag"] == tag:
                break


def open_markup(markup: str) -> tuple[str, HtmlStats]:
    """(편 글, 편 수)."""
    markup, degrees = _DEGREE.subn(lambda match: match.group(1) + "°", markup)
    flow = _Flow(markup)
    flow.feed(markup)
    flow.close()
    flow.stats.scripts += degrees
    out, at = [], 0
    for start, end, text in sorted(flow.edits):
        if start < at:
            continue
        out += [markup[at:start], text]
        at = end
    return "".join([*out, markup[at:]]), flow.stats
