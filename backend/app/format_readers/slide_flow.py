"""슬라이드 XML을 화면에 보이는 글의 흐름으로 편다: 대체 표기(mc:AlternateContent)로 감싼 도형·표, SmartArt, 수식, 필드, 표 칸 안 줄바꿈과 자동 번호.

python-pptx는 감싼 도형과 SmartArt를 도형으로 세지 않고, 표 칸 글(cell.text)은 실행(a:r)의 글자만 이어 붙인다. PowerPoint는 수식이 든
글상자·표를 통째로 감싸 저장하므로 그대로 두면 표 하나가 조용히 빠진다. 파서 사본·원본 글자·충실도 점검이 이 모듈로 편 같은 XML을 읽는다.
ElementTree와 lxml 요소를 모두 받는다."""
from __future__ import annotations

from app.format_readers.drawing_text import DrawnStats, diagram_id, has_text, make_run, open_paragraph
from app.format_readers.ooxml import q

_SHAPES = frozenset({q("p", name) for name in ("sp", "grpSp", "graphicFrame", "cxnSp", "pic")})
_ALTERNATE, _CHOICE, _FALLBACK = q("mc", "AlternateContent"), q("mc", "Choice"), q("mc", "Fallback")


# ---------------------------------------------------------------- SmartArt 자리의 글상자

def _copy(like, el):
    """el의 사본을 like와 같은 라이브러리(ElementTree·lxml)의 요소로 만든다."""
    made = like.makeelement(el.tag, dict(el.attrib))
    made.text, made.tail = el.text, el.tail
    for child in el:
        if isinstance(child.tag, str):
            made.append(_copy(like, child))
    return made


def _list_shape(frame, items: list[tuple[int, object]]):
    """SmartArt 자리에 놓을 글상자: 항목마다 글머리표 문단."""
    make = frame.makeelement
    shape, names, body = make(q("p", "sp"), {}), make(q("p", "nvSpPr"), {}), make(q("p", "txBody"), {})
    info = frame.find(f"{q('p', 'nvGraphicFramePr')}/{q('p', 'cNvPr')}")
    names.append(_copy(frame, info) if info is not None else make(q("p", "cNvPr"), {"id": "0", "name": "SmartArt"}))
    names.append(make(q("p", "cNvSpPr"), {"txBox": "1"}))
    names.append(make(q("p", "nvPr"), {}))
    look, place = make(q("p", "spPr"), {}), frame.find(q("p", "xfrm"))
    if place is not None:
        moved = make(q("a", "xfrm"), dict(place.attrib))
        for child in place:
            moved.append(_copy(frame, child))
        look.append(moved)
    shape_kind = make(q("a", "prstGeom"), {"prst": "rect"})
    look.append(shape_kind)
    body.append(make(q("a", "bodyPr"), {}))
    for level, source in items:
        p = _copy(frame, source)
        for old in p.findall(q("a", "pPr")):
            p.remove(old)
        props = make(q("a", "pPr"), {"lvl": str(min(level, 8))})
        props.append(make(q("a", "buChar"), {"char": "•"}))
        p.insert(0, props)
        body.append(p)
    for part in (names, look, body):
        shape.append(part)
    return shape


# ---------------------------------------------------------------- 자동 번호

_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
_HANGUL = "가나다라마바사아자차카타파하"


def _roman(value: int) -> str:
    out = ""
    for size, mark in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while value >= size:
            out, value = out + mark, value - size
    return out


def number_mark(scheme: str, value: int) -> str:
    """자동 번호 종류(a:buAutoNum type)와 순번 → 화면에 그리는 번호."""
    scheme = scheme or "arabicPeriod"
    if scheme.startswith("circleNum"):
        return _CIRCLED[value - 1] if value <= len(_CIRCLED) else f"({value})"
    if scheme.startswith("alpha"):
        text = chr(ord("a") + (value - 1) % 26) * ((value - 1) // 26 + 1)
    elif scheme.startswith("roman"):
        text = _roman(value)
    elif scheme.startswith("hangulAlphaPeriod") or scheme.startswith("hangul"):
        text = _HANGUL[(value - 1) % len(_HANGUL)]
    else:
        text = str(value)
    if scheme.startswith(("alphaUc", "romanUc")):
        text = text.upper()
    return f"({text})" if scheme.endswith("ParenBoth") else f"{text})" if scheme.endswith("ParenR") else text if scheme.endswith("Plain") else f"{text}."


# ---------------------------------------------------------------- 펴기

class _Slide:
    def __init__(self, diagram):
        self.diagram, self.stats = diagram, DrawnStats()

    def shapes(self, parent) -> None:
        for child in list(parent):
            if child.tag == _ALTERNATE:
                branch = _drawn_branch(child)
                if branch is None:
                    continue
                at = list(parent).index(child)
                parent.remove(child)
                for offset, shape in enumerate(list(branch)):
                    parent.insert(at + offset, shape)
                    self.shape(parent, shape)
                self.stats.unwrapped += 1
            else:
                self.shape(parent, child)

    def shape(self, parent, el) -> None:
        if el.tag == q("p", "grpSp"):
            self.shapes(el)
        elif el.tag == q("p", "graphicFrame"):
            table = el.find(f".//{q('a', 'tbl')}")
            if table is not None:
                for cell in table.iter(q("a", "tc")):
                    body = cell.find(q("a", "txBody"))
                    if body is not None:
                        self.cell(body)
                return
            rid = diagram_id(el)
            items = self.diagram(rid) if rid and self.diagram else []
            if items:
                shape = _list_shape(el, items)
                parent[list(parent).index(el)] = shape
                self.body(shape.find(q("p", "txBody")))
                self.stats.diagrams += 1
        elif el.tag == q("p", "sp"):
            body = el.find(q("p", "txBody"))
            if body is not None:
                self.body(body)

    def body(self, body, cell: bool = False) -> None:
        for p in body.findall(q("a", "p")):
            open_paragraph(p, self.stats, cell)

    def cell(self, body) -> None:
        self.body(body, cell=True)
        counts: dict[int, tuple[str, int]] = {}
        for p in body.findall(q("a", "p")):
            props = p.find(q("a", "pPr"))
            mark = props.find(q("a", "buAutoNum")) if props is not None else None
            level = int(props.get("lvl", "0")) if props is not None and props.get("lvl", "0").isdigit() else 0
            if not has_text(p):
                continue
            counts = {key: value for key, value in counts.items() if key < level or (key == level and mark is not None)}
            if mark is None:
                continue
            scheme, start = mark.get("type") or "arabicPeriod", mark.get("startAt") or "1"
            known = counts.get(level)
            value = known[1] + 1 if known and known[0] == scheme else int(start) if start.isdigit() else 1
            counts[level] = (scheme, value)
            props.remove(mark)
            p.insert(list(p).index(props) + 1, make_run(p, number_mark(scheme, value) + " "))
            self.stats.numbers += 1


def _drawn_branch(el):
    """감싼 도형의 갈래: 글을 읽을 수 있는 원래 도형(글상자·표·묶음), 없으면 대신 그리는 그림."""
    choice = el.find(_CHOICE)
    if choice is not None and any(child.tag in (q("p", "sp"), q("p", "grpSp"), q("p", "pic"), q("p", "cxnSp")) or (
            child.tag == q("p", "graphicFrame") and (child.find(f".//{q('a', 'tbl')}") is not None or diagram_id(child)))
            for child in choice):
        return choice
    fallback = el.find(_FALLBACK)
    return fallback if fallback is not None and any(child.tag in _SHAPES for child in fallback) else None


def open_slide(root, diagram=None) -> DrawnStats:
    """슬라이드·메모 부분의 뿌리를 제자리에서 편다. diagram(관계 번호) → SmartArt 문단 목록(diagram_reader)."""
    flow = _Slide(diagram)
    for tree in root.iter(q("p", "spTree")):
        flow.shapes(tree)
        break
    return flow.stats
