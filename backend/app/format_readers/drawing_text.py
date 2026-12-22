"""Office 문서에 그려 넣은 글(DrawingML)을 읽는다: 글상자·도형의 문단, 수식(OMML), SmartArt.

python-docx·python-pptx·openpyxl은 수식과 SmartArt를 글로 내지 않는다. Word·PowerPoint·Excel을 읽는 쪽(파서 사본·원본 글자·점검)이 이
모듈의 같은 함수를 쓴다. ElementTree와 lxml 요소를 모두 받는다."""
from __future__ import annotations

from dataclasses import dataclass, fields
import re

from app.format_readers.ooxml import q, read_part, read_rels
from app.textnorm import is_degree, map_drawing_run, to_script

_A14 = "http://schemas.microsoft.com/office/drawing/2010/main"
_M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
DIAGRAM_JOIN = " · "  # SmartArt 항목을 한 칸에 적을 때
_DGM = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
_ALTERNATE, _CHOICE = q("mc", "AlternateContent"), q("mc", "Choice")
_MARKS = re.compile(r"\}(bookmark(Start|End)|proofErr|comment(RangeStart|RangeEnd)|perm(Start|End)|move(From|To)Range(Start|End))$")


@dataclass
class DrawnStats:
    """편 곳의 수. equations_kept는 바꾸지 않은 것이라 changed에 들지 않는다."""
    unwrapped: int = 0       # 감싼 도형·표
    diagrams: int = 0        # 글로 옮긴 SmartArt
    equations: int = 0       # 글자로 적은 수식
    equations_kept: int = 0  # 파서가 읽게 둔 수식(표 밖의 분수·근호 등)
    fields: int = 0          # 필드로 넣은 글
    breaks: int = 0          # 표 칸 안 줄바꿈
    numbers: int = 0         # 표 칸 안 자동 번호
    scripts: int = 0         # 위첨자 o로 쓴 도(°)

    @property
    def changed(self) -> bool:
        return any(getattr(self, f.name) for f in fields(self) if not f.name.endswith("_kept"))


# ---------------------------------------------------------------- 수식(OMML)

def _m(name: str) -> str:
    return f"{{{_M}}}{name}"


def math_text(node) -> str | None:
    """첨자만 쓰는 수식(화학식 H₂O·SO₄²⁻, 지수 10⁶)을 글자로. 분수·근호 등 글자로 적으면 뜻이 흐려지는 수식은 None."""
    out = []
    for child in node:
        if not isinstance(child.tag, str) or _MARKS.search(child.tag):
            continue
        if not child.tag.startswith(f"{{{_M}}}"):
            return None
        name = child.tag[len(_M) + 2:]
        if name.endswith("Pr"):
            continue
        if name == "r":
            props = child.find(_m("rPr"))
            if props is not None and props.find(_m("scr")) is not None:
                return None
            out.append("".join(t.text or "" for t in child.findall(_m("t"))))
        elif name in ("sSup", "sSub", "sSubSup", "sPre"):
            texts = {key: math_text(part) if part is not None else "" for key, part in ((key, child.find(_m(key))) for key in ("e", "sub", "sup"))}
            if None in texts.values():
                return None
            below, above = (to_script(texts[key], key) if texts[key].strip() else "" for key in ("sub", "sup"))
            if below is None or above is None:
                return None
            out.append(above + below + texts["e"] if name == "sPre" else texts["e"] + below + above)
        else:
            return None
    return "".join(out)


def linear_math(node) -> str:
    """수식을 한 줄로 적은 글: 분수 (a)/(b), 근호 √(x), 첨자는 유니코드 첨자나 ^·_. 표 칸처럼 수식을 읽지 못하는 자리에 쓴다."""
    def part(el, name: str) -> str:
        found = el.find(_m(name))
        return linear_math(found) if found is not None else ""

    def group(text: str) -> str:
        return text if re.fullmatch(r"[\w.,%°]*", text) else f"({text})"

    def script(text: str, kind: str) -> str:
        return (to_script(text, kind) or ("^" if kind == "sup" else "_") + group(text)) if text.strip() else ""

    out = []
    for child in node:
        if not isinstance(child.tag, str) or not child.tag.startswith(f"{{{_M}}}") or child.tag.endswith("Pr"):
            continue
        name = child.tag[len(_M) + 2:]
        if name == "r":
            out.append("".join(t.text or "" for t in child.findall(_m("t"))))
        elif name in ("sSup", "sSub", "sSubSup"):
            out.append(part(child, "e") + script(part(child, "sub"), "sub") + script(part(child, "sup"), "sup"))
        elif name == "sPre":
            out.append(script(part(child, "sup"), "sup") + script(part(child, "sub"), "sub") + part(child, "e"))
        elif name == "f":
            out.append(f"{group(part(child, 'num'))}/{group(part(child, 'den'))}")
        elif name == "rad":
            degree = part(child, "deg")
            out.append(f"{script(degree, 'sup')}√({part(child, 'e')})")
        elif name == "nary":
            props = child.find(_m("naryPr"))
            mark = props.find(_m("chr")) if props is not None else None
            out.append((mark.get(_m("val")) if mark is not None else None) or "∫")
            out.append(script(part(child, "sub"), "sub") + script(part(child, "sup"), "sup") + part(child, "e"))
        elif name == "d":
            props = child.find(_m("dPr"))
            marks = [props.find(_m(key)) if props is not None else None for key in ("begChr", "endChr")]
            left, right = ((mark.get(_m("val")) or "") if mark is not None else plain for mark, plain in zip(marks, "()"))
            out.append(left + ", ".join(linear_math(el) for el in child.findall(_m("e"))) + right)
        elif name in ("m", "eqArr"):
            rows = child.findall(_m("mr")) if name == "m" else child.findall(_m("e"))
            out.append("; ".join(", ".join(linear_math(el) for el in row.findall(_m("e"))) if name == "m" else linear_math(row) for row in rows))
        else:
            out.append(linear_math(child))
    return "".join(out)


# ---------------------------------------------------------------- 문단

def _shown(run) -> str:
    return "".join(t.text or "" for t in run.findall(q("a", "t")))


def make_run(like, text: str):
    run, holder = like.makeelement(q("a", "r"), {}), like.makeelement(q("a", "t"), {})
    holder.text = text
    run.append(holder)
    return run


def equations(el) -> list:
    """문단 안 수식(oMath)들: a14:m을 바로 두거나 대체 표기로 감싼 것."""
    if el.tag == _ALTERNATE:
        return [node for choice in el.findall(_CHOICE) for node in choice.iter(f"{{{_M}}}oMath")]
    return list(el.iter(f"{{{_M}}}oMath")) if el.tag in (f"{{{_A14}}}m", f"{{{_M}}}oMathPara", f"{{{_M}}}oMath") else []


def open_paragraph(p, stats: DrawnStats, cell: bool = False) -> None:
    """a:p 한 문단의 수식·필드를 실행으로 바꾸고, 위첨자 o로 쓴 도를 °로 적는다. cell: 표 칸(줄바꿈도 글자로, 수식은 모두 한 줄 글로)."""
    for child in list(p):
        math = equations(child)
        if math:
            texts = [math_text(node) for node in math]
            if None in texts and cell:  # 표 칸의 수식은 파서가 읽지 않는다: 한 줄로 적어서라도 남긴다
                texts = [linear_math(node) for node in math]
            if None in texts or not "".join(texts).strip():
                stats.equations_kept += 1
                continue
            p[list(p).index(child)] = make_run(p, " ".join(texts))
            stats.equations += len(texts)
        elif child.tag == q("a", "fld"):
            child.tag = q("a", "r")
            for key in list(child.attrib):
                del child.attrib[key]
            for part in list(child):
                if part.tag not in (q("a", "rPr"), q("a", "t")):
                    child.remove(part)
            stats.fields += 1
        elif cell and child.tag == q("a", "br"):
            p[list(p).index(child)] = make_run(p, "\n")
            stats.breaks += 1
    runs = p.findall(q("a", "r"))
    for index, run in enumerate(runs[1:-1], start=1):
        props = run.find(q("a", "rPr"))
        raised = props.get("baseline", "0") if props is not None else "0"
        if raised.isdigit() and int(raised) and is_degree(_shown(runs[index - 1]), _shown(run), _shown(runs[index + 1])):
            run.find(q("a", "t")).text = "°"
            del props.attrib["baseline"]
            stats.scripts += 1


def paragraph_text(p) -> str:
    """a:p 한 문단의 글. 첨자·기호 글꼴은 사본 보정과 같은 기준으로 바꾸고 줄바꿈은 줄바꿈으로 둔다."""
    out = []
    for child in p:
        if child.tag == q("a", "br"):
            out.append("\n")
        elif child.tag in (q("a", "r"), q("a", "fld")):
            text, props = _shown(child), child.find(q("a", "rPr"))
            if props is not None:
                latin, sym = props.find(q("a", "latin")), props.find(q("a", "sym"))
                text, _, _ = map_drawing_run(latin.get("typeface") if latin is not None else None,
                                             sym.get("typeface") if sym is not None else None, text)
                baseline = props.get("baseline", "0")
                if baseline.lstrip("-").isdigit() and int(baseline) and text.strip():
                    text = to_script(text, "sup" if int(baseline) > 0 else "sub") or text
            out.append(text)
    return "".join(out)


def body_lines(body) -> list[str]:
    """글상자 본문(txBody)의 문단마다 한 줄. 수식·필드를 글로 편 뒤 읽는다(받은 요소를 바꾼다)."""
    lines = []
    for p in body.findall(q("a", "p")) if body is not None else ():
        open_paragraph(p, DrawnStats(), cell=True)
        lines.append(paragraph_text(p))
    return lines


# ---------------------------------------------------------------- SmartArt

def _d(name: str) -> str:
    return f"{{{_DGM}}}{name}"


def diagram_paragraphs(root) -> list[tuple[int, object]]:
    """SmartArt 자료(diagrams/dataN.xml)의 글 문단 [(수준, a:p)]: 위에서 아래로, 같은 부모 안에서는 놓인 순서로."""
    points, order = {}, []
    for point in root.iter(_d("pt")):
        key = point.get("modelId") or ""
        body = point.find(_d("t"))
        shown = [p for p in body.findall(q("a", "p")) if has_text(p)] if body is not None else []
        points[key] = (point.get("type", "node"), shown)
        order.append(key)
    children: dict[str, list[tuple[int, str, list[str]]]] = {}
    for link in root.iter(_d("cxn")):
        if link.get("type", "parOf") == "parOf":
            place = link.get("srcOrd") or "0"
            children.setdefault(link.get("srcId") or "", []).append(
                (int(place) if place.isdigit() else 0, link.get("destId") or "", [link.get("parTransId") or "", link.get("sibTransId") or ""]))
    out: list[tuple[int, object]] = []
    seen: set[str] = set()

    def visit(key: str, level: int) -> None:
        for _, target, links in sorted(children.get(key, ()), key=lambda item: item[0]):
            if target in seen or target not in points:
                continue
            seen.update((target, *links))
            out.extend((level, p) for p in points[target][1])
            visit(target, level + 1)
            out.extend((level, p) for link in links for p in points.get(link, ("", []))[1])  # 화살표에 적은 글

    for key in [key for key in order if points[key][0] == "doc"] or [""]:
        visit(key, 0)
    out.extend((0, p) for key in order if key not in seen and points[key][0] != "pres" for p in points[key][1])
    return out


def has_text(p) -> bool:
    return any((t.text or "").strip() for tag in (q("a", "t"), f"{{{_M}}}t") for t in p.iter(tag))


def diagram_reader(archive, part: str):
    """part의 관계 번호 → SmartArt 문단 [(수준, a:p)]. 자료 부분이 없거나 깨졌으면 []."""
    rels = read_rels(archive, part)

    def read(rid: str | None) -> list[tuple[int, object]]:
        target = rels.get(rid or "")
        root = read_part(archive, target) if target else None
        return diagram_paragraphs(root) if root is not None else []
    return read

def diagram_texts(archive, part: str):
    """part의 관계 번호 → SmartArt 글 [(수준, 글)]."""
    read = diagram_reader(archive, part)

    def texts(rid: str | None) -> list[tuple[int, str]]:
        out = []
        for level, p in read(rid):
            open_paragraph(p, DrawnStats(), cell=True)
            text = " ".join(paragraph_text(p).split())
            if text:
                out.append((level, text))
        return out
    return texts


def diagram_id(el) -> str | None:
    """el 안에 있는 SmartArt의 자료 관계 번호."""
    links = next(iter(el.iter(_d("relIds"))), None)
    return links.get(q("r", "dm")) if links is not None else None
