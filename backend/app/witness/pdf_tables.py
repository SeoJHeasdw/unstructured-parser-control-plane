"""파싱하는 동안 쪽 하나의 표가 화면과 맞는지 잰다. 어느 표를 모델에 물을지와, 모델이 나눈 표가 전보다 나은지를 정하는 데 쓴다. 의심점은 내지 않는다."""
from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

from app.witness import Tally

LEAST = 4                    # 글이 든 칸이 이보다 적은 표는 견줄 것이 없다
WEAK = 0.3                   # 확인하지 못한 칸이 이 비율을 넘는 표


@dataclass(frozen=True)
class Standing:
    """표 하나에서 화면과 맞은 칸, 어긋난 칸, 확인하지 못한 칸의 수."""
    agreed: int
    conflict: int
    unverified: int

    @property
    def weak(self) -> bool:
        total = self.agreed + self.conflict + self.unverified
        return total >= LEAST and (self.conflict > 0 or self.unverified >= 2 and self.unverified >= WEAK * total)

    def better_than(self, other: "Standing") -> bool:
        """어긋난 칸이 없고, 확인하지 못한 칸의 비율이 줄었는지. 칸의 수는 나누는 방법에 따라 달라 비율로 본다."""
        def share(standing: Standing) -> float:
            return (standing.conflict + standing.unverified) / max(1, standing.agreed + standing.conflict + standing.unverified)
        return self.conflict == 0 and self.agreed > 0 and share(self) < share(other)


class PageTables:
    """그려 본 쪽 하나. 만들 때 쪽의 글자를 지우므로 그 뒤로 그 쪽 객체를 다른 데 쓰지 않는다."""

    def __init__(self, page, textpage):
        from app.witness.pdf_place import Page
        from app.witness.pdf_sight import GLANCE, SCALE, _see, _without_text, grids, letters_on
        self.sheet = _see(page, textpage, GLANCE)
        if not all(mark.inked for mark in self.sheet.marks):
            self.sheet = _see(page, textpage, SCALE)
        self.seen = Page(self.sheet)
        self.bare = _without_text(page)
        self.grids = grids(self.bare, letters_on(self.bare, self.sheet)) if self.bare is not None else []

    def standing(self, markdown: str, share: list[float]) -> Standing | None:
        """markdown: 표 하나의 줄. share: 쪽 그림에서 표의 자리(비율). 옆으로 쓴 쪽은 볼 수 없어 None."""
        from app.verify_rules.result import ResultView
        from app.witness.pdf_sight import check_tables
        if self.sheet.sideways:
            return None
        view = ResultView(SimpleNamespace(units=[]), markdown, [], "PDF")
        unit = SimpleNamespace(key="", label="", page=None, sheet=None)
        ruled, placed = Tally("", "", ""), Tally("", "", "")
        check_tables([grid for grid in self.grids if self._over(grid, share)], self.bare, self.sheet, unit, view, list(range(1, len(view.raw) + 1)), ruled, placed, self.seen)
        return Standing(ruled.agreed + placed.agreed, ruled.conflict + placed.conflict, ruled.unverified + placed.unverified)

    def _over(self, grid, share: list[float]) -> bool:
        """화면의 격자가 그 표의 자리에 있는지."""
        width, height = self.bare.size
        x, y = (grid.xs[0] + grid.xs[-1]) / 2 / width, (grid.ys[0] + grid.ys[-1]) / 2 / height
        return share[0] <= x <= share[2] and share[1] <= y <= share[3]
