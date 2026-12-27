"""PDF 본문의 읽는 순서를 글이 그려진 자리로 확인한다. 파서의 단 나누기와 문단 잇기를 묻지 않는다.

화면에서 같은 폭으로 바로 아래에 이어지는 두 줄은 결과에서도 그 차례여야 하고, 두 줄 사이에 옆 단의 글이 끼지 않아야 한다.
어느 단을 먼저 읽을지, 글상자와 본문의 앞뒤처럼 답이 하나가 아닌 것은 보지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.witness import Tally
from app.witness.pdf_place import Box, Page, bare, joined, level

LEAST = 8                    # 이보다 짧은 줄은 문서의 다른 곳에도 있어 자리를 정하지 못한다


@dataclass
class Piece:
    """한 줄로 이어 그린 글과 그 자리, 결과에서의 위치."""
    text: str
    box: Box
    at: int = -1

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]

    @property
    def width(self) -> float:
        return self.box[2] - self.box[0]


def pieces(page: Page) -> list[Piece]:
    out: list[list[int]] = []
    gaps: list[float] = []
    for at, (_, box) in enumerate(page.words):
        last = page.words[out[-1][-1]][1] if out else None
        height, gap = box[3] - box[1], box[0] - last[2] if last is not None else 0.0
        # 양쪽을 맞춘 줄은 낱말 사이가 다 같이 넓다
        if last is not None and level(last, box) and -0.3 * height < gap < max(1.5 * height, 1.6 * (sum(gaps) / len(gaps)) if len(gaps) >= 2 else 0):
            out[-1].append(at)
            gaps.append(gap)
        else:
            out.append([at])
            gaps = []
    return [Piece("".join(page.words[at][0] for at in group), joined(page.words[at][1] for at in group)) for group in out]


def check_order(page: Page, sheet, unit, view, lines: list[int], tally: Tally) -> list[dict]:
    from app.verify_rules import finding
    from app.witness.pdf_sight import share_of
    body, starts = "", []
    for n in lines:
        if not view.raw[n - 1].lstrip().startswith("|"):
            starts.append((len(body), n))
            body += bare(page.key(view.plain[n]))
    known = []
    for piece in pieces(page):
        if len(piece.text) >= LEAST and body.count(piece.text) == 1:
            piece.at = body.index(piece.text)
            known.append(piece)
    known.sort(key=lambda piece: piece.box[1])
    out = _blocks_in_order(known, starts, sheet, unit, view, tally)
    for index, piece in enumerate(known):
        below = _below(piece, known[index + 1:])
        if below is None or piece.at <= below.at < piece.at + len(piece.text) or below.at <= piece.at < below.at + len(below.text):
            continue
        turned = piece.at > below.at
        if turned and (len(below.text) < 12 or min(piece.width, below.width) < 0.2 * sheet.image.width):       # 그림의 이름표처럼 짧은 글은 본문의 같은 낱말일 수 있다
            continue
        between = None if turned else _between(piece, below, known, sheet.image.width)
        if not turned and between is None:
            tally.agreed += 1
            continue
        tally.conflict += 1
        line = next(n for start, n in reversed(starts) if start <= below.at)
        message = (f"원본 화면에서는 '{piece.text[:24]}' 바로 아랫줄이 '{below.text[:24]}'인데 결과에는 순서가 반대입니다." if turned else
                   f"원본 화면에서 이어지는 두 줄 '{piece.text[:24]}' → '{below.text[:24]}' 사이에 옆 단의 글 '{between.text[:24]}'이(가) 끼어 있습니다.")
        entry = finding(unit, "medium", "reading_order", message + " 읽는 순서를 원본에서 확인하세요.", ref=f"{unit.label} 순서", line=line, source=piece.text[:200],
                        source_hit=piece.text[:60], result=view.text_at(line), result_hit=below.text[:60])
        entry["bbox"] = share_of(joined((piece.box, below.box)), sheet)
        out.append(entry)
    return out


def _blocks_in_order(known: list[Piece], starts: list[tuple[int, int]], sheet, unit, view, tally: Tally) -> list[dict]:
    """나란히 놓인 두 단은 왼쪽이, 한 단 안의 두 문단은 위쪽이 먼저인지. 세 줄이 넘게 이어진 넓은 문단끼리만 본다."""
    from app.verify_rules import finding
    from app.witness.pdf_sight import share_of
    chains: list[list[Piece]] = []
    ends: dict[int, list[Piece]] = {}
    for index, piece in enumerate(known):
        chain = ends.pop(id(piece), None)
        if chain is None:
            chain = [piece]
            chains.append(chain)
        else:
            chain.append(piece)
        if (below := _below(piece, known[index + 1:])) is not None and id(below) not in ends:
            ends[id(below)] = chain
    blocks = [(joined(piece.box for piece in chain), chain) for chain in chains if len(chain) >= 3]
    blocks = [(box, chain) for box, chain in blocks if box[2] - box[0] >= 0.25 * sheet.image.width]
    out = []
    for at, (box, chain) in enumerate(blocks):
        for other, there in blocks[at + 1:]:
            left, right = ((box, chain), (other, there)) if box[0] <= other[0] else ((other, there), (box, chain))
            across = min(box[2], other[2]) - max(box[0], other[0])
            down = min(box[3], other[3]) - max(box[1], other[1])
            if across <= 0 and down >= 0.5 * min(box[3] - box[1], other[3] - other[1]):
                first, second, how = left[1], right[1], "왼쪽 단의 '{a}'보다 오른쪽 단의 '{b}'이(가) 결과에 먼저 나옵니다."
            elif down <= 0 and across >= 0.6 * min(box[2] - box[0], other[2] - other[0]):
                first, second, how = (chain, there, "위 문단의 '{a}'보다 아래 문단의 '{b}'이(가) 결과에 먼저 나옵니다.")
            else:
                continue
            if max(piece.at for piece in second) > min(piece.at for piece in first):
                tally.agreed += 1
                continue
            tally.conflict += 1
            line = next(n for start, n in reversed(starts) if start <= second[0].at)
            if any(entry["line"] == line for entry in out):
                continue
            entry = finding(unit, "medium", "reading_order", how.format(a=first[0].text[:24], b=second[0].text[:24]) + " 읽는 순서를 원본에서 확인하세요.", ref=f"{unit.label} 순서", line=line,
                            source=first[0].text[:200], source_hit=first[0].text[:60], result=view.text_at(line), result_hit=second[0].text[:60])
            entry["bbox"] = share_of(joined((box, other)), sheet)
            out.append(entry)
    return out


def _below(piece: Piece, later: list[Piece]) -> Piece | None:
    """같은 문단으로 이어지는 바로 아랫줄: 왼쪽 끝과 글자 크기가 같고 줄 사이가 좁다. 윗줄은 아랫줄만큼 오른쪽까지 차 있다."""
    height = piece.height
    for other in later:
        if other.box[1] - piece.box[3] > 1.2 * height:
            return None
        if other.box[1] < piece.box[1] + 0.6 * height or min(other.box[2], piece.box[2]) <= max(other.box[0], piece.box[0]):
            continue
        same = abs(other.box[0] - piece.box[0]) < 0.6 * height and abs(other.height - height) < 0.3 * height and piece.box[2] > other.box[2] - 2 * height
        return other if same else None
    return None


def _between(piece: Piece, below: Piece, known: list[Piece], width: int) -> Piece | None:
    """두 줄 사이에 적힌 옆 단의 글. 단이라고 볼 만큼 넓은 줄만 본다(이름 옆에 값을 적은 줄은 단이 아니다)."""
    if min(piece.width, below.width) < 0.2 * width and max(piece.width, below.width) < 0.25 * width:
        return None
    end = piece.at + len(piece.text)
    return next((other for other in known if end <= other.at < below.at and other.width > 0.2 * width
                 and (other.box[0] >= max(piece.box[2], below.box[2]) or other.box[2] <= min(piece.box[0], below.box[0])) and _in_column(other, known)), None)


def _in_column(piece: Piece, known: list[Piece]) -> bool:
    """왼쪽 끝을 맞춘 줄이 위아래로 셋 이상 이어지는지. 한 줄 안에서 넓게 띄운 글은 왼쪽 끝이 우연히만 맞는다."""
    near = [other for other in known if other is not piece and abs(other.box[0] - piece.box[0]) < 0.6 * piece.height and abs(other.box[1] - piece.box[1]) < 5 * piece.height]
    return len(near) >= 2
