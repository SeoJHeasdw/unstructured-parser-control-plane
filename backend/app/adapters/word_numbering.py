"""Word 번호 매기기에서 Docling이 잃는 번호 모양(한글 번호 형식, 1)·(1) 같은 괄호)을 원본 수준 글(lvlText)대로 만들고, 표 칸의 번호를 남긴다.
그 밖의 번호는 Docling 처리 그대로다. Docling은 선택 의존성이라 처리기는 처음 쓸 때 만든다."""
from __future__ import annotations

import re
from contextlib import contextmanager
from functools import lru_cache

KOREAN_FORMATS = frozenset({"ganada", "chosung", "koreanCounting", "koreanDigital", "koreanDigital2", "koreanLegal"})
_PLACEHOLDER = re.compile(r"%(\d+)")
# 번호 규칙은 LibreOffice가 Word와 맞춘 구현(i18npool defaultnumberingprovider)을 따른다.
_GANADA = "가나다라마바사아자차카타파하"
_CHOSUNG = "ㄱㄴㄷㄹㅁㅂㅅㅇㅈㅊㅋㅌㅍㅎ"
_HANGUL_DIGITS = "영일이삼사오육칠팔구"
_HANJA_DIGITS = "零一二三四五六七八九"
_NATIVE_ONES = ("", "하나", "둘", "셋", "넷", "다섯", "여섯", "일곱", "여덟", "아홉")
_NATIVE_TENS = ("", "열", "스물", "서른", "마흔", "쉰", "예순", "일흔", "여든", "아흔")
_LARGE_UNITS = (("조", 10 ** 12), ("억", 10 ** 8), ("만", 10 ** 4))
_SMALL_UNITS = (("천", 1000), ("백", 100), ("십", 10))


def _below_ten_thousand(value: int) -> str:
    text = ""
    for unit, size in _SMALL_UNITS:
        digit, value = divmod(value, size)
        if digit:
            text += ("" if digit == 1 else _HANGUL_DIGITS[digit]) + unit
    return text + (_HANGUL_DIGITS[value] if value else "")


def _counting(value: int) -> str:
    """한자어 수를 한글로: 단위 앞의 '일'과 빈 자리의 '영'은 쓰지 않는다(10 십, 11 십일, 100 백, 10000 만)."""
    text = ""
    for unit, size in _LARGE_UNITS:
        group, value = divmod(value, size)
        if group:
            text += ("" if group == 1 else _below_ten_thousand(group)) + unit
    return text + _below_ten_thousand(value)


def _legal(value: int) -> str:
    """고유어 수(하나·둘 … 아흔아홉). 100 이상은 한자어 수."""
    if value >= 100:
        return _counting(value)
    tens, ones = divmod(value, 10)
    return _NATIVE_TENS[tens] + _NATIVE_ONES[ones]


_RENDERERS = {
    "ganada": lambda value: _GANADA[(value - 1) % len(_GANADA)],
    "chosung": lambda value: _CHOSUNG[(value - 1) % len(_CHOSUNG)],
    "koreanCounting": _counting,
    "koreanDigital": lambda value: "".join(_HANGUL_DIGITS[int(digit)] for digit in str(value)),
    "koreanDigital2": lambda value: "".join(_HANJA_DIGITS[int(digit)] for digit in str(value)),
    "koreanLegal": _legal,
}


def korean_counter(value: int, num_fmt: str) -> str:
    """한글 번호 형식(numFmt)으로 쓴 번호. 가나다·ㄱㄴㄷ은 14개마다 처음으로 돌아간다. 1보다 작거나 너무 큰 값은 숫자 그대로."""
    if not 1 <= value < 10 ** 16 or num_fmt not in _RENDERERS:
        return str(value)
    return _RENDERERS[num_fmt](value)


def needs_template(lvl_text: str | None, formats: dict[int, str | None]) -> bool:
    """Docling이 이 수준의 번호 모양을 잃는지: 번호 자리(%N)가 있고, 앞 수준까지 한글 형식이 있거나 점·공백 밖의 글자(괄호 등)가 붙은 경우.
    formats: 0부터 이 수준까지 각 수준의 numFmt."""
    if not lvl_text or not _PLACEHOLDER.search(lvl_text):
        return False
    return any(fmt in KOREAN_FORMATS for fmt in formats.values()) or bool(_PLACEHOLDER.sub("", lvl_text).strip(". "))


def render_template(lvl_text: str, counter, num_fmt, format_counter) -> str:
    """lvlText의 %N 자리를 N번째 수준의 번호로 바꾼다. counter·num_fmt: 수준(0부터) → 번호·numFmt.
    format_counter(값, numFmt): 한글이 아닌 형식의 번호(Docling 규칙)."""
    def replace(match: re.Match) -> str:
        level = int(match.group(1)) - 1
        value, fmt = counter(level), num_fmt(level)
        return korean_counter(value, fmt) if fmt in KOREAN_FORMATS else format_counter(value, fmt)

    return _PLACEHOLDER.sub(replace, lvl_text)


@lru_cache(maxsize=1)
def word_format_option():
    """Docling DocumentConverter의 DOCX 형식 옵션: 아래 처리기를 쓰는 WordFormatOption."""
    from docling.backend import msword_backend
    from docling.document_converter import WordFormatOption
    from docling_core.types.doc import DocItemLabel
    from docx.text.paragraph import Paragraph

    class NumberingWordBackend(msword_backend.MsWordDocumentBackend):
        @contextmanager
        def _isolated_list_context(self):
            # Docling은 칸에서 나갈 때 목록 이력을 복원하지만 들어갈 때 본문 목록의 부모와 번호 이력을 물려준다.
            with super()._isolated_list_context():
                self.history = {key: [None] for key in self.history}
                self.level_at_new_list = None
                self.nested_lists = []
                self.parents = dict.fromkeys(self.parents)
                outer, self._in_cell = self.__dict__.get("_in_cell", False), True
                try:
                    yield
                finally:
                    self._in_cell = outer

        def _numbering(self, paragraph) -> tuple[int, int] | None:
            """번호가 보이는 문단의 (numId, 수준). 글머리 기호·번호 없는 문단은 None."""
            numid, level = self._get_numId_and_ilvl(paragraph)
            return (numid, level or 0) if numid and self._has_visible_numbering_format(numid, level or 0) else None

        def _is_rich_table_cell(self, cell) -> bool:
            # Docling은 문단 하나뿐인 칸을 저장된 글자로만 읽어 자동 번호를 잃는다.
            return super()._is_rich_table_cell(cell) or any(self._numbering(paragraph) for paragraph in cell.paragraphs)

        def _handle_text_elements(self, element, doc, skip_empty_text=False):
            # Docling은 글이 없는 목록 문단을 버린다. 표의 번호 열은 번호만 있는 칸이다.
            if self.__dict__.get("_in_cell"):
                paragraph = Paragraph(element, self.docx_obj)
                numbering = self._numbering(paragraph) if not self._get_paragraph_text(paragraph).strip() else None
                if numbering:
                    self._get_list_counter(*numbering)
                    self.started_numids.add(numbering[0])
                    return [doc.add_text(label=DocItemLabel.TEXT, parent=self.parents[self._get_level() - 1],
                                         text=self._build_enum_marker(*numbering), content_layer=self.content_layer).get_ref()]
            return super()._handle_text_elements(element, doc, skip_empty_text)

        def _level_format(self, numid: int, ilvl: int) -> tuple[str | None, str | None]:
            """(lvlText, numFmt) — 수준 재정의·연결 스타일을 따른 Docling 조회 결과를 문서마다 한 번만 읽는다."""
            cache = self.__dict__.setdefault("_level_formats", {})
            if (numid, ilvl) not in cache:
                level = self._get_level_element(numid, ilvl)
                values = []
                for tag in ("lvlText", "numFmt"):
                    element = level.find(f".//w:{tag}", namespaces=msword_backend._OOXML_NAMESPACES) if level is not None else None
                    values.append(element.get(self.XML_KEY) if element is not None else None)
                cache[(numid, ilvl)] = tuple(values)
            return cache[(numid, ilvl)]

        def _template(self, numid: int, ilvl: int) -> str | None:
            lvl_text, _ = self._level_format(numid, ilvl)
            formats = {level: self._level_format(numid, level)[1] for level in range(ilvl + 1)}
            return lvl_text if needs_template(lvl_text, formats) else None

        def _word_marker(self, numid: int, ilvl: int, lvl_text: str) -> str:
            def counter(level: int) -> int:
                value = self.list_counters.get((numid, level))
                return self._get_start_value(numid, level) if value is None else value

            return render_template(lvl_text, counter, lambda level: self._level_format(numid, level)[1], msword_backend._format_enum_counter)

        def _has_visible_numbering_format(self, numId: int, ilvl: int) -> bool:
            if super()._has_visible_numbering_format(numId, ilvl):
                return True
            lvl_text, num_fmt = self._level_format(numId, ilvl)
            return num_fmt in KOREAN_FORMATS and needs_template(lvl_text, {ilvl: num_fmt})

        def _build_enum_marker(self, numid: int, ilvl: int) -> str:
            lvl_text = self._template(numid, ilvl)
            return super()._build_enum_marker(numid, ilvl) if lvl_text is None else self._word_marker(numid, ilvl, lvl_text)

        def _add_heading(self, doc, curr_level, text, is_numbered_style=False, numid=None, ilevel=None):
            # Docling은 번호 제목을 번호 목록과 관계없이 제목 수준별로 세어 숫자(1.2)만 붙인다. Word는 번호 목록·수준별로 센다.
            level = ilevel if ilevel is not None else 0
            lvl_text = self._template(numid, level) if is_numbered_style and numid is not None else None
            if lvl_text is None:
                return super()._add_heading(doc, curr_level, text, is_numbered_style, numid, ilevel)
            self._get_list_counter(numid, level)
            self.started_numids.add(numid)  # Docling은 처음 보는 번호 목록의 첫 항목에서 그 목록의 계수를 0으로 되돌린다.
            return super()._add_heading(doc, curr_level, f"{self._word_marker(numid, level, lvl_text)} {text}", False, numid, ilevel)

    return WordFormatOption(backend=NumberingWordBackend)
