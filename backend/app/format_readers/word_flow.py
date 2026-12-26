"""Word XML을 화면에 보이는 글의 흐름으로 편다: 글·행·칸을 감싼 태그(변경 추적·콘텐츠 컨트롤·스마트 태그 등)를 풀고, 화면에는 보이지만
글자로 저장되지 않은 것(옛 양식의 체크·목록 값, 글자 겹침 필드)을 글자로 넣고, 스타일·글자 위치로 만든 첨자를 직접 서식으로 적는다.

python-docx의 칸 글자(cell.text)·표 행(table.rows)은 바로 아래 자식만 읽어 감싼 글·행을 조용히 버린다. 파서 사본·원본 글자·충실도 점검·원본
보기가 이 모듈로 편 같은 XML을 읽는다. ElementTree와 lxml 요소를 모두 받는다(사본은 접두사를 지키는 lxml로 만든다)."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, fields
import re

from app.format_readers.drawing_text import diagram_id, diagram_texts, math_text
from app.format_readers.ooxml import NS, main_part, read_part, typed_target
from app.textnorm import is_degree, symbol_field, to_script

_W, _M, _MC = NS["w"], "http://schemas.openxmlformats.org/officeDocument/2006/math", NS["mc"]
_SYMEX = "http://schemas.microsoft.com/office/word/2015/wordml/symex"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_ROOTS = frozenset({"document", "hdr", "ftr", "footnotes", "endnotes", "comments"})
_WRAPPERS = frozenset({"smartTag", "customXml", "dir", "bdo"})
_ADDED, _REMOVED = frozenset({"ins", "moveTo"}), frozenset({"del", "moveFrom"})
_BETWEEN = re.compile(r"bookmark(Start|End)|proofErr|comment(RangeStart|RangeEnd)|perm(Start|End)|move(From|To)Range(Start|End)")
_DRAWN = re.compile(r"\}(drawing|pict|object|txbxContent)$")


def w(name: str) -> str:
    return f"{{{_W}}}{name}"


def _m(name: str) -> str:
    return f"{{{_M}}}{name}"


_VAL = w("val")


@dataclass
class FlowStats:
    """편 곳의 수. equations_kept·parts_unread는 바꾸지 않은 것(경고용)이라 changed에 들지 않는다."""
    unwrapped: int = 0        # 감싼 태그를 푼 곳
    changes: int = 0          # 변경 추적(글·문단 기호·행·칸)
    fields: int = 0           # 옛 양식 체크·목록 값, 글자 겹침(EQ) 필드
    scripts: int = 0          # 스타일·글자 위치로 만든 첨자
    hidden: int = 0           # 스타일로 숨긴 글자
    strikes: int = 0          # 두 줄 취소선
    merges: int = 0           # 시작 칸이 없는 세로 병합
    diagrams: int = 0         # 문단으로 옮긴 SmartArt
    equations: int = 0        # 글자로 적은 수식(첨자만 쓰는 화학식·지수)
    equations_kept: int = 0   # 글자로 적을 수 없어 둔 수식
    parts_unread: int = 0     # 문서 안에 통째로 끼운 다른 문서(altChunk·subDoc)
    fields_unread: int = 0    # 뜻을 풀지 못한 글자 겹침 필드

    @property
    def changed(self) -> bool:
        return any(getattr(self, f.name) for f in fields(self) if not f.name.endswith(("_kept", "_unread")))


def _name(el) -> str | None:
    """Word 이름공간 요소의 로컬 이름(다른 이름공간·주석은 None)."""
    tag = el.tag
    return tag[len(_W) + 2:] if isinstance(tag, str) and tag.startswith(f"{{{_W}}}") else None


def _on(el) -> bool:
    return el is not None and el.get(_VAL, "true") not in ("0", "false", "off")


def _count(el, default: int) -> int:
    value = (el.get(_VAL) or "") if el is not None else ""
    return int(value) if value.isdigit() else default


def _make(like, name: str, **attrs):
    return like.makeelement(w(name), {w(key): value for key, value in attrs.items()})


def _text(like, value: str):
    el = like.makeelement(w("t"), {_XML_SPACE: "preserve"})
    el.text = value
    return el


def table_rows(tbl) -> list:
    return [child for child in tbl if _name(child) == "tr"]


def row_cells(tr) -> list[tuple[int, int, object]]:
    """[(격자 열(0부터), 열 수, 칸)]. 행 앞에 비운 열(gridBefore)만큼 밀어 센다."""
    props = tr.find(w("trPr"))
    column = _count(props.find(w("gridBefore")), 0) if props is not None else 0
    found = []
    for tc in tr:
        if _name(tc) != "tc":
            continue
        props = tc.find(w("tcPr"))
        span = max(1, _count(props.find(w("gridSpan")), 1)) if props is not None else 1
        found.append((column, span, tc))
        column += span
    return found


def cell_merge(tc) -> str | None:
    """세로 병합: 'restart'(시작)·'continue'(위 칸에 이어짐)·None."""
    props = tc.find(w("tcPr"))
    mark = props.find(w("vMerge")) if props is not None else None
    return None if mark is None else "restart" if mark.get(_VAL) == "restart" else "continue"


# ---------------------------------------------------------------- 스타일

def _painted(shade) -> str | None:
    """음영(w:shd)의 색. 투명하면 None, 무늬처럼 한 색이 아니면 '?'."""
    if shade.get(_VAL, "clear") not in ("clear", "nil"):
        return "?"
    fill = shade.get(w("fill")) or "auto"
    return None if fill == "auto" else fill


class RunStyles:
    """문자·문단 스타일이 정한 첨자·숨김·글자 크기·글자색과 음영·번호 매기기. 문자 스타일 → 문단 스타일 순서로 먼저 정한 값을 쓴다."""

    def __init__(self, root=None):
        self._own: dict[str, tuple[str | None, dict]] = {}
        self._chains: dict[str | None, dict] = {}
        self._default: str | None = None
        self._size = 20
        self.colored = False         # 글자색을 정한 스타일이 있는지
        if root is None:
            return
        defaults = root.find(f"{w('docDefaults')}/{w('rPrDefault')}/{w('rPr')}/{w('sz')}")
        self._size = _count(defaults, 20)
        for style in root.iter(w("style")):
            key = style.get(w("styleId"))
            if not key or style.get(w("type")) == "table":
                continue
            based, props, own = style.find(w("basedOn")), style.find(w("rPr")), {}
            if props is not None:
                align, vanish, size = (props.find(w(name)) for name in ("vertAlign", "vanish", "sz"))
                if align is not None:
                    own["script"] = align.get(_VAL)
                if vanish is not None:
                    own["hidden"] = _on(vanish)
                if size is not None:
                    own["size"] = _count(size, 0)
                color, shade = props.find(w("color")), props.find(w("shd"))
                if color is not None:
                    own["color"], self.colored = color.get(_VAL), True
                if shade is not None:
                    own["shade"] = _painted(shade)
            ground = style.find(f"{w('pPr')}/{w('shd')}")
            if ground is not None:
                own["ground"] = _painted(ground)
            number = style.find(f"{w('pPr')}/{w('numPr')}/{w('numId')}")
            if number is not None:
                own["numbered"] = number.get(_VAL, "0") != "0"
            self._own[key] = (based.get(_VAL) if based is not None else None, own)
            if style.get(w("type")) == "paragraph" and style.get(w("default")) in ("1", "true", "on"):
                self._default = key

    def _chain(self, style: str | None) -> dict:
        if style not in self._chains:
            merged, seen, name = {}, set(), style
            while name in self._own and name not in seen:
                seen.add(name)
                based, own = self._own[name]
                for key, value in own.items():
                    merged.setdefault(key, value)
                name = based
            self._chains[style] = merged
        return self._chains[style]

    def value(self, key: str, run_style: str | None, paragraph_style: str | None):
        found = self._chain(run_style).get(key)
        return found if found is not None else self._chain(paragraph_style or self._default).get(key)

    def size(self, props, paragraph_style: str | None) -> int:
        """실행의 글자 크기(반 포인트)."""
        direct = _count(props.find(w("sz")), 0) if props is not None else 0
        return direct or self.value("size", _style(props), paragraph_style) or self._size

    def numbered(self, paragraph) -> bool:
        """번호 매기기(글머리 기호 포함)가 걸린 문단인지: 문단에 직접 정한 값, 없으면 문단 스타일."""
        props = paragraph.find(w("pPr"))
        number = props.find(f"{w('numPr')}/{w('numId')}") if props is not None else None
        if number is not None:
            return number.get(_VAL, "0") != "0"
        style = props.find(w("pStyle")) if props is not None else None
        return bool(self._chain((style.get(_VAL) if style is not None else None) or self._default).get("numbered"))


def _style(props) -> str | None:
    style = props.find(w("rStyle")) if props is not None else None
    return style.get(_VAL) if style is not None else None


def _shown(run) -> str:
    return "".join("-" if _name(el) == "noBreakHyphen" else el.text or "" for el in run if _name(el) in ("t", "noBreakHyphen"))


# ---------------------------------------------------------------- 필드: 옛 양식·글자 겹침(EQ)

def form_value(data) -> str | None:
    """옛 양식 필드(w:ffData)가 화면에 그리는 값: 체크박스 ☒·☐, 목록에서 고른 글. 글 입력칸은 값이 글자로 저장돼 있어 None."""
    if data is None:
        return None
    box, drop = data.find(w("checkBox")), data.find(w("ddList"))
    if box is not None:
        checked = box.find(w("checked"))
        return "☒" if _on(checked if checked is not None else box.find(w("default"))) else "☐"
    if drop is not None:
        entries = [entry.get(_VAL, "") for entry in drop.findall(w("listEntry"))]
        chosen = drop.find(w("result"))
        index = _count(chosen if chosen is not None else drop.find(w("default")), 0)
        return entries[index] or None if index < len(entries) else None
    return None


_CIRCLES = frozenset("○◯〇⃝")


def _enclosed(text: str) -> str:
    """원 안의 글자. 유니코드 원문자가 있으면 그것, 없으면 (글자)."""
    if text.isdigit() and 0 <= int(text) <= 50:
        value = int(text)
        return "⓪" if value == 0 else chr((0x245F if value <= 20 else 0x323C if value <= 35 else 0x328D) + value)
    if len(text) == 1 and text.isascii() and text.isalpha():
        return chr((0x24B6 - 65 if text.isupper() else 0x24D0 - 97) + ord(text))
    if len(text) == 1 and text in "가나다라마바사아자차카타파하":
        return chr(0x326E + "가나다라마바사아자차카타파하".index(text))
    return f"({text})"


def _split_args(text: str, at: int) -> tuple[list[str], int]:
    """text[at] == '('인 자리의 인수들과 닫는 괄호 다음 자리."""
    args, depth, start, i = [], 0, at + 1, at
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if not depth:
                return [*args, text[start:i]], i + 1
        elif ch in ",;" and depth == 1:
            args.append(text[start:i])
            start = i + 1
        i += 1
    raise ValueError("닫히지 않은 괄호")


_EQ_SWITCH = re.compile(r"\\([a-z]+)(-?\d+)?\s*", re.I)
_EQ_BRACKET = re.compile(r"\\(lc|rc|bc)\\(.)\s*", re.I)
_PAIR = {"(": ")", "[": "]", "{": "}", "<": ">"}


def _eq(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        if text[i] != "\\":
            out.append(text[i])
            i += 1
            continue
        switches, brackets = [], {}
        while i < len(text) and text[i] == "\\":
            bracket = _EQ_BRACKET.match(text, i) if switches and switches[0][0] == "b" else None
            switch = bracket or _EQ_SWITCH.match(text, i)
            if switch is None:  # \, \( 처럼 글자로 쓴 기호
                break
            if bracket:
                brackets[bracket.group(1).lower()] = bracket.group(2)
            else:
                switches.append((switch.group(1).lower(), switch.group(2)))
            i = switch.end()
        if not switches:
            out.append(text[i + 1:i + 2])
            i += 2
            continue
        kind, options = switches[0][0], {name for name, _ in switches[1:]}
        if i >= len(text) or text[i] != "(":
            if kind in ("d", "s"):  # 자리만 옮기는 스위치
                continue
            raise ValueError("인수 없는 스위치")
        raw, i = _split_args(text, i)
        args = [_eq(arg).strip() for arg in raw]
        if kind == "f" and len(args) == 2:
            out.append("/".join(f"({arg})" if re.search(r"[\s+\-−×·/]", arg) else arg for arg in args))
        elif kind == "r":
            index = to_script(args[0], "sup") if len(args) == 2 and args[0] else ""
            if index is None:
                raise ValueError("근호 차수")
            out.append(f"{index}√({args[-1]})")
        elif kind == "s":
            script = "sup" if "up" in options else "sub" if "do" in options else None
            out.append((to_script(args[0], script) or args[0]) if script and len(args) == 1 else " ".join(args))
        elif kind == "o":
            inside = [arg for arg in args if arg not in _CIRCLES]
            out.append(_enclosed(inside[0]) if len(args) == 2 and len(inside) == 1 else "".join(args))
        elif kind == "b":
            left = brackets.get("lc") or brackets.get("bc") or ("" if "rc" in brackets else "(")
            right = brackets.get("rc") or (_PAIR.get(brackets["bc"], brackets["bc"]) if "bc" in brackets else "" if "lc" in brackets else ")")
            out.append(left + "".join(args) + right)
        elif kind in ("x", "d"):
            out.append("".join(args))
        elif kind in ("a", "l"):
            out.append(", ".join(args))
        else:
            raise ValueError(kind)
    return "".join(out)


def eq_text(instr: str) -> str | None:
    """글자 겹침·수식 필드(EQ \\o\\ac(○,1), \\s\\up5(2-), \\f(1,2))가 그리는 글. 다른 필드는 None, 풀지 못하면 빈 글."""
    found = re.match(r"\s*EQ\s+(.*)", instr or "", re.I | re.S)
    if not found:
        return None
    try:
        return _eq(found.group(1).strip()).strip()
    except (ValueError, RecursionError):
        return ""


# ---------------------------------------------------------------- 펴기

class _Flow:
    def __init__(self, styles: RunStyles, tracked: str, view: bool, diagram=None):
        self.styles, self.tracked, self.view, self.diagram = styles, tracked, view, diagram
        self.kept, self.dropped = ((_ADDED, _REMOVED) if tracked == "final" else (_REMOVED, _ADDED) if tracked == "original"
                                   else (frozenset(), frozenset()))
        self.stats = FlowStats()

    # 요소 하나를 대신할 요소들. where: 글을 담는 바깥 요소(감싼 태그는 건너뛴 것)의 이름.
    def expand(self, el, where: str) -> list:
        name = _name(el)
        if name is None:
            if el.tag == f"{{{_MC}}}AlternateContent" and where == "r":
                texts = self._alternate(el)
                if texts is not None:
                    return texts
            if not self.view and el.tag in (_m("oMath"), _m("oMathPara")) and where in ("p", "hyperlink"):
                return self._math(el)
            if isinstance(el.tag, str) and len(el):
                self.children(el, where if el.tag.startswith(f"{{{_MC}}}") else "drawing")
            return [el]
        if name in self.dropped:
            self.stats.changes += 1
            return []
        if name in self.kept:
            self.stats.changes += 1
            if self.tracked == "original":
                for text in list(el.iter()):
                    text.tag = {w("delText"): w("t"), w("delInstrText"): w("instrText")}.get(text.tag, text.tag)
            return self._inner(el, where)
        if name in _WRAPPERS:
            self.stats.unwrapped += 1
            return self._inner(el, where)
        if name == "sdt" and where not in ("body", "hdr", "ftr", "note", "txbxContent"):
            self.stats.unwrapped += 1
            content = el.find(w("sdtContent"))
            return self._inner(content, where) if content is not None else []
        if name == "fldSimple" and len(el) and symbol_field(el.get(w("instr")) or "") is None:
            self.stats.unwrapped += 1
            return self._inner(el, where)
        if name == "ruby":
            self.stats.unwrapped += 1
            base, reading = ("".join(t.text or "" for part in el.findall(w(key)) for t in part.iter(w("t"))) for key in ("rubyBase", "rt"))
            return [_text(el, base + (f"({reading})" if reading.strip() else ""))]
        if name in ("altChunk", "subDoc"):
            self.stats.parts_unread += 1
            return [el]
        if name.endswith("Pr"):
            return [el]
        inside = {"sdtContent": where, "sdt": where, "footnote": "note", "endnote": "note", "comment": "note"}.get(name, name)
        if len(el):
            self.children(el, inside)
        if name == "p":
            self._paragraph(el)
            return [el, *self._diagrams(el)]
        elif name == "tbl":
            return self._table(el)
        return [el]

    def _diagrams(self, p) -> list:
        """문단에 놓인 SmartArt의 글: 그 문단 바로 뒤에 항목마다 한 문단. 옮긴 자료 참조는 지운다(다시 펴도 두 번 들어가지 않는다)."""
        out = []
        while self.diagram and not self.view and (rid := diagram_id(p)):
            for holder in p.iter():
                links = next((child for child in holder if diagram_id(child) and child.get(f"{{{NS['r']}}}dm")), None)
                if links is not None:
                    holder.remove(links)
                    break
            for _, text in self.diagram(rid):
                item, run = _make(p, "p"), _make(p, "r")
                run.append(_text(p, text))
                item.append(run)
                out.append(item)
            self.stats.diagrams += 1
        return out

    def _inner(self, wrapper, where: str) -> list:
        out = []
        for child in list(wrapper):
            if (_name(child) or "").endswith("Pr") or _name(child) == "fldData":
                continue
            out += self.expand(child, where)
        return out

    def children(self, parent, where: str) -> None:
        before = list(parent)
        after = [el for child in before for el in self.expand(child, where)]
        if self.tracked != "keep" and where not in ("p", "r", "tbl", "tr"):
            after = self._join(after)
        if len(after) != len(before) or any(a is not b for a, b in zip(after, before)):
            parent[:] = after

    def _join(self, blocks: list) -> list:
        """문단 기호가 지워진(변경 전 글이면 삽입된) 문단은 다음 문단과 한 문단이다: 글을 다음 문단 앞에 옮긴다."""
        out, open_at = [], None  # open_at: 다음 문단에 이어질 문단이 out에 놓인 자리
        for el in blocks:
            name = _name(el)
            if open_at is not None and name == "p":
                at = 1 if len(el) and _name(el[0]) == "pPr" else 0
                el[at:at] = [child for child in out[open_at] if _name(child) != "pPr"]
                del out[open_at]
                self.stats.changes += 1
            if name == "p":
                open_at = len(out) if self._mark_dropped(el) else None
            elif not _BETWEEN.fullmatch(name or ""):
                open_at = None
            out.append(el)
        return out

    def _mark_dropped(self, p) -> bool:
        props = p.find(w("pPr"))
        mark = props.find(w("rPr")) if props is not None else None
        return mark is not None and props.find(w("sectPr")) is None and any(mark.find(w(name)) is not None for name in self.dropped)

    def _alternate(self, el) -> list | None:
        """실행 안의 대체 표기(글꼴에 따라 바꿔 그리는 기호 w16se:symEx 등): 대체 글자를 쓴다. 그림·도형이면 None."""
        if any(isinstance(child.tag, str) and _DRAWN.search(child.tag) for child in el.iter()):
            return None
        fallback = el.find(f"{{{_MC}}}Fallback")
        texts = [child for child in fallback if _name(child) in ("t", "sym")] if fallback is not None else []
        if not texts:
            symbol = next(iter(el.iter(f"{{{_SYMEX}}}symEx")), None)
            choice = el.find(f"{{{_MC}}}Choice")
            texts = [child for child in choice if _name(child) in ("t", "sym")] if choice is not None else []
            if not texts and symbol is not None:
                try:
                    texts = [_text(el, chr(int(symbol.get(f"{{{_SYMEX}}}char") or "", 16)))]
                except (ValueError, OverflowError):
                    return None
        if not texts:
            return None
        self.stats.unwrapped += 1
        return texts

    def _math(self, el) -> list:
        nodes = [el] if el.tag == _m("oMath") else el.findall(_m("oMath"))
        texts = [math_text(node) for node in nodes]
        if any(text is None for text in texts):
            self.stats.equations_kept += 1
            return [el]
        if not "".join(texts).strip():
            return [el]
        self.stats.equations += len(texts)
        run = _make(el, "r")
        run.append(_text(el, " ".join(texts)))
        return [run]

    # ------------------------------------------------------------ 문단: 필드·첨자·숨김

    def _paragraph(self, p) -> None:
        def runs_of() -> list[tuple]:
            return [(holder, el) for child in p for holder, el in (
                [(p, child)] if _name(child) == "r" else [(child, el) for el in child.findall(w("r"))] if _name(child) == "hyperlink" else ())]
        self._fields(runs_of())
        runs = [run for _, run in runs_of()]
        if self.view or not runs:
            return
        props = p.find(w("pPr"))
        style = props.find(w("pStyle")) if props is not None else None
        style = style.get(_VAL) if style is not None else None
        shown = [run for run in runs if run.find(w("t")) is not None or run.find(w("noBreakHyphen")) is not None]
        for index, run in enumerate(shown):
            props = run.find(w("rPr"))
            align = props.find(w("vertAlign")) if props is not None else None
            script = align.get(_VAL) if align is not None else self.styles.value("script", _style(props), style)
            if align is None and script not in ("superscript", "subscript"):
                script = self._raised(shown, index, style)
            if align is None and script in ("superscript", "subscript"):
                self._mark(run, "vertAlign", val=script)
                self.stats.scripts += 1
            if script == "superscript" and self._degree(shown, index):
                continue
            if script in ("superscript", "subscript"):
                for at, child in enumerate(list(run)):
                    if _name(child) == "noBreakHyphen":  # 첨자 글자로 함께 바뀌게 글자로 둔다
                        run[at] = _text(run, "-")
                        self.stats.scripts += 1
            if props is not None and _on(props.find(w("dstrike"))) and props.find(w("strike")) is None:
                self._mark(run, "strike")  # 파서는 한 줄 취소선만 읽는다
                self.stats.strikes += 1
            if (props is None or props.find(w("vanish")) is None) and self.styles.value("hidden", _style(props), style):
                self._mark(run, "vanish")
                self.stats.hidden += 1

    def _mark(self, run, name: str, **attrs) -> None:
        props = run.find(w("rPr"))
        if props is None:
            props = _make(run, "rPr")
            run.insert(0, props)
        props.append(_make(run, name, **attrs))

    def _degree(self, runs: list, index: int) -> bool:
        """위첨자 o·0으로 쓴 도(25<위첨자 o>C): 숫자 뒤, C·F 앞에서만 °로 적는다."""
        run = runs[index]
        if not index or index + 1 >= len(runs) or not is_degree(_shown(runs[index - 1]), _shown(run), _shown(runs[index + 1])):
            return False
        for at, child in enumerate(list(run)):
            if _name(child) == "t" and (child.text or "").strip():
                run[at] = _text(run, "°")
        props = run.find(w("rPr"))
        for align in props.findall(w("vertAlign")) if props is not None else ():
            align.set(_VAL, "baseline")
        self.stats.scripts += 1
        return True

    def _raised(self, runs: list, index: int, style: str | None) -> str | None:
        """글자 위치(w:position, 반 포인트)를 올리거나 내려 첨자로 쓴 실행: 첨자로 적을 수 있는 글자이고, 올리지 않은 글자에 붙어 있고,
        그보다 글자가 작거나 Word 기본값(3pt)만큼 옮긴 것만. 줄 맞춤으로 조금 옮긴 글자는 첨자가 아니다."""
        def position(run) -> int:
            props = run.find(w("rPr"))
            value = (props.find(w("position")).get(_VAL) or "") if props is not None and props.find(w("position")) is not None else ""
            return int(value) if re.fullmatch(r"-?\d+", value) else 0

        shift, body = position(runs[index]), _shown(runs[index])
        if abs(shift) < 2 or to_script(body, "sup" if shift > 0 else "sub") is None or body != body.strip():
            return None
        for step in (-1, 1):
            if not 0 <= index + step < len(runs):
                continue
            near = runs[index + step]
            beside = _shown(near)
            if not beside or position(near) == shift or (beside[-1] if step < 0 else beside[0]).isspace():
                continue
            if abs(shift) >= 6 or self.styles.size(runs[index].find(w("rPr")), style) < self.styles.size(near.find(w("rPr")), style):
                return "superscript" if shift > 0 else "subscript"
        return None

    def _fields(self, runs: list[tuple]) -> None:
        """값이 글자로 저장되지 않은 필드(옛 양식 체크박스·목록, EQ)의 글을 필드 끝 뒤에 새 실행으로 넣는다(브라우저의 Word 그리기는 필드 표시가
        든 실행의 글을 건너뛴다). 저장된 결과 글자가 있으면 그것을 쓴다. runs: [(실행을 담은 요소, 실행)]."""
        stack: list[dict] = []
        for holder, run in runs:
            after = run
            for el in list(run):
                name = _name(el)
                if name == "fldChar":
                    kind = el.get(w("fldCharType"))
                    if kind == "begin":
                        stack.append({"instr": "", "data": el.find(w("ffData")), "begin": el, "codes": [], "result": False, "text": False})
                    elif kind == "separate" and stack:
                        stack[-1]["result"] = True
                    elif kind == "end" and stack:
                        field = stack.pop()
                        if field["text"]:
                            continue
                        value = form_value(field["data"])
                        if value is None and field["data"] is None:
                            value = eq_text(field["instr"])
                            if value == "":
                                self.stats.fields_unread += 1
                        if value:
                            shown, props = _make(run, "r"), run.find(w("rPr"))
                            if props is not None:
                                shown.append(deepcopy(props))
                            shown.append(_text(run, value))
                            holder.insert(list(holder).index(after) + 1, shown)
                            after = shown
                            self.stats.fields += 1
                            for code in field["codes"]:  # 편 글을 다시 읽어도 값이 두 번 들어가지 않는다
                                code.text = ""
                            if field["data"] is not None:
                                field["begin"].remove(field["data"])
                elif name == "instrText" and stack and not stack[-1]["result"]:
                    stack[-1]["instr"] += el.text or ""
                    stack[-1]["codes"].append(el)
                elif name in ("t", "sym") and stack and (name == "sym" or (el.text or "").strip()):
                    for field in stack:
                        field["text"] = field["text"] or field["result"]

    # ------------------------------------------------------------ 표

    def _table(self, tbl) -> list:
        rows = table_rows(tbl)
        if self.dropped:
            row_mark, cell_mark = ("del", "cellDel") if self.tracked == "final" else ("ins", "cellIns")
            for tr in rows:
                props = tr.find(w("trPr"))
                cells = [tc for _, _, tc in row_cells(tr)]
                gone = [tc for tc in cells if tc.find(f"{w('tcPr')}/{w(cell_mark)}") is not None]
                if (props is not None and props.find(w(row_mark)) is not None) or (cells and len(gone) == len(cells)):
                    tbl.remove(tr)
                    self.stats.changes += 1
                    continue
                for tc in gone:
                    tr.remove(tc)
                    self.stats.changes += 1
            left = table_rows(tbl)
            if rows and not left:
                return []
            rows = left
        opened: set[int] = set()
        for tr in rows:
            current: set[int] = set()
            for column, _, tc in row_cells(tr):
                merge = cell_merge(tc)
                if merge == "continue" and column not in opened:  # 이을 칸이 바로 위에 없다: 이 칸이 병합의 시작이다
                    tc.find(f"{w('tcPr')}/{w('vMerge')}").set(_VAL, "restart")
                    self.stats.merges += 1
                if merge:
                    current.add(column)
            opened = current
        return [tbl]


def _strip_marks(root) -> None:
    """변경 전 글로 편 뒤 남은 변경 표시(문단 기호·행·칸)를 지운다: 다음에 읽는 쪽이 최종본 기준으로 다시 지우지 않게."""
    marks = {w(name) for name in (*_ADDED, *_REMOVED, "cellIns", "cellDel")}
    for props in [el for el in root.iter() if isinstance(el.tag, str) and el.tag in (w("rPr"), w("trPr"), w("tcPr"))]:
        for child in list(props):
            if child.tag in marks:
                props.remove(child)


def open_flow(root, styles: RunStyles | None = None, *, tracked: str = "final", view: bool = False, diagram=None) -> FlowStats:
    """root(본문·머리말·꼬리말·각주·메모 부분의 뿌리 또는 그 안의 요소)를 제자리에서 편다.
    tracked: final(변경을 받아들임)·original(변경 전)·keep(변경 표시를 그대로 둠). view: 원본 보기용(첨자·숨김·수식은 그대로).
    diagram(관계 번호) → SmartArt 글 [(수준, 글)](drawing_text.diagram_texts). 없으면 SmartArt를 그대로 둔다."""
    flow = _Flow(styles or RunStyles(), tracked, view, diagram)
    name = _name(root)
    if name in _ROOTS or name in ("body", "footnote", "endnote", "comment"):
        flow.children(root, {"footnote": "note", "endnote": "note", "comment": "note"}.get(name, name))
        if tracked == "original":
            _strip_marks(root)
    return flow.stats


def read_styles(archive) -> RunStyles:
    """문서의 스타일 부분. 없거나 읽을 수 없으면 스타일이 없는 것으로 본다."""
    main = main_part(archive, set(archive.namelist())) or "word/document.xml"
    return RunStyles(read_part(archive, typed_target(archive, main, "styles") or "word/styles.xml"))


def read_flow(archive, part: str, styles: RunStyles, notes: list[str] | None = None, *, tracked: str = "final"):
    """부분 하나를 읽어 편 (뿌리, 편 수). 없거나 읽을 수 없으면 (None, 빈 수)."""
    root = read_part(archive, part, notes)
    return root, open_flow(root, styles, tracked=tracked, diagram=diagram_texts(archive, part)) if root is not None else FlowStats()
