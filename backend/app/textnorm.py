"""문자 단위 정규화 도우미: 특수기호·첨자·기호 글꼴·글자 대비·파일명 키.

원칙
- 저장하는 본문은 원문 문자를 유지한다(℃를 °C로 바꾸지 않는다). 비교·검색용 키에서만 호환 정규화를 쓴다.
- 의미가 바뀌는 정규화는 하지 않는다. 예: 파일명 키에서 '-70℃'의 부호, '±'는 지우지 않는다.
"""
import re
import unicodedata

# ---------------------------------------------------------------- Symbol 글꼴

# Symbol 글꼴: Word '기호 삽입'·PowerPoint 기호 글꼴은 문자를 유니코드가 아닌 글꼴 코드(0x20~0xFF, 저장 시 F0xx)로 둔다.
# Adobe Symbol 인코딩 기준. 괄호 조각처럼 단독 의미가 약한 코드는 넣지 않는다(미변환으로 보고).
_SYMBOL_FONT = {
    0x20: " ", 0x21: "!", 0x22: "∀", 0x23: "#", 0x24: "∃", 0x25: "%", 0x26: "&", 0x27: "∋", 0x28: "(", 0x29: ")",
    0x2A: "∗", 0x2B: "+", 0x2C: ",", 0x2D: "−", 0x2E: ".", 0x2F: "/", 0x3A: ":", 0x3B: ";", 0x3C: "<", 0x3D: "=",
    0x3E: ">", 0x3F: "?", 0x40: "≅",
    0x41: "Α", 0x42: "Β", 0x43: "Χ", 0x44: "Δ", 0x45: "Ε", 0x46: "Φ", 0x47: "Γ", 0x48: "Η", 0x49: "Ι", 0x4A: "ϑ",
    0x4B: "Κ", 0x4C: "Λ", 0x4D: "Μ", 0x4E: "Ν", 0x4F: "Ο", 0x50: "Π", 0x51: "Θ", 0x52: "Ρ", 0x53: "Σ", 0x54: "Τ",
    0x55: "Υ", 0x56: "ς", 0x57: "Ω", 0x58: "Ξ", 0x59: "Ψ", 0x5A: "Ζ", 0x5B: "[", 0x5C: "∴", 0x5D: "]", 0x5E: "⊥",
    0x5F: "_", 0x61: "α", 0x62: "β", 0x63: "χ", 0x64: "δ", 0x65: "ε", 0x66: "φ", 0x67: "γ", 0x68: "η", 0x69: "ι",
    0x6A: "ϕ", 0x6B: "κ", 0x6C: "λ", 0x6D: "μ", 0x6E: "ν", 0x6F: "ο", 0x70: "π", 0x71: "θ", 0x72: "ρ", 0x73: "σ",
    0x74: "τ", 0x75: "υ", 0x76: "ϖ", 0x77: "ω", 0x78: "ξ", 0x79: "ψ", 0x7A: "ζ", 0x7B: "{", 0x7C: "|", 0x7D: "}",
    0x7E: "∼", 0xA0: "€", 0xA1: "ϒ", 0xA2: "′", 0xA3: "≤", 0xA4: "⁄", 0xA5: "∞", 0xA6: "ƒ", 0xA7: "♣", 0xA8: "♦",
    0xA9: "♥", 0xAA: "♠", 0xAB: "↔", 0xAC: "←", 0xAD: "↑", 0xAE: "→", 0xAF: "↓", 0xB0: "°", 0xB1: "±", 0xB2: "″",
    0xB3: "≥", 0xB4: "×", 0xB5: "∝", 0xB6: "∂", 0xB7: "•", 0xB8: "÷", 0xB9: "≠", 0xBA: "≡", 0xBB: "≈", 0xBC: "…",
    0xBF: "↵", 0xC0: "ℵ", 0xC1: "ℑ", 0xC2: "ℜ", 0xC3: "℘", 0xC4: "⊗", 0xC5: "⊕", 0xC6: "∅", 0xC7: "∩", 0xC8: "∪",
    0xC9: "⊃", 0xCA: "⊇", 0xCB: "⊄", 0xCC: "⊂", 0xCD: "⊆", 0xCE: "∈", 0xCF: "∉", 0xD0: "∠", 0xD1: "∇", 0xD2: "®",
    0xD3: "©", 0xD4: "™", 0xD5: "∏", 0xD6: "√", 0xD7: "⋅", 0xD8: "¬", 0xD9: "∧", 0xDA: "∨", 0xDB: "⇔", 0xDC: "⇐",
    0xDD: "⇑", 0xDE: "⇒", 0xDF: "⇓", 0xE0: "◊", 0xE1: "〈", 0xE2: "®", 0xE3: "©", 0xE4: "™", 0xE5: "∑", 0xF1: "〉",
    0xF2: "∫",
}
# Wingdings 계열은 그림 글꼴이다. 같은 뜻의 흔한 유니코드로 바꾼다(🡪 U+1F86A 대신 →: 맑은 고딕에 없는 글자는 다시 네모가 된다).
# 뜻이 분명한 글자만 넣고, 나머지는 SYMBOL_PLACEHOLDER로 자리를 남긴다(빼면 'A → B'가 'A  B'가 된다).
_ARROWS = dict(zip(range(0xDF, 0xEF), "←→↑↓↖↗↙↘←→↑↓↖↗↙↘"))
_WINGDINGS = {
    0x20: " ", 0x21: "✏", 0x22: "✂", 0x23: "✁", 0x28: "☎", 0x29: "✆", 0x2A: "✉", 0x36: "⌛", 0x37: "⌨", 0x3E: "✇",
    0x3F: "✍", 0x41: "✌", 0x45: "☜", 0x46: "☞", 0x47: "☝", 0x48: "☟", 0x4A: "☺", 0x4C: "☹", 0x4E: "☠", 0x51: "✈",
    0x52: "☼", 0x54: "❄", 0x56: "✞", 0x58: "✠", 0x59: "✡", 0x5A: "☪", 0x5B: "☯", 0x5D: "☸",
    **dict(zip(range(0x5E, 0x6A), "♈♉♊♋♌♍♎♏♐♑♒♓")),
    0x6C: "●", 0x6D: "❍", 0x6E: "■", 0x6F: "□", 0x70: "□", 0x71: "❑", 0x72: "❒", 0x73: "⬧", 0x74: "⧫", 0x75: "◆",
    0x76: "❖", 0x77: "⬥", 0x78: "⌧", 0x7A: "⌘", 0x80: "⓪", **dict(zip(range(0x81, 0x8B), "①②③④⑤⑥⑦⑧⑨⑩")), 0x8B: "⓿",
    **dict(zip(range(0x8C, 0x96), "❶❷❸❹❺❻❼❽❾❿")), 0x9E: "·", 0x9F: "•", 0xA0: "▪", 0xA1: "○", 0xA2: "◯", 0xA4: "◉",
    0xA5: "◎", 0xA7: "▪", 0xA8: "◻", 0xAA: "✦", 0xAB: "★", 0xAC: "✶", 0xAD: "✴", 0xAE: "✹", 0xAF: "✵", 0xB1: "⌖",
    0xB2: "⟡", 0xB3: "⌑", 0xB5: "✪", 0xB6: "✰", 0xD5: "⌫", 0xD6: "⌦", 0xD7: "◀", 0xD8: "➢", 0xD9: "▲", 0xDA: "▼",
    **_ARROWS, 0xEF: "⇦", 0xF0: "⇨", 0xF1: "⇧", 0xF2: "⇩", 0xF3: "⬄", 0xF4: "⇳", 0xF5: "⬀", 0xF6: "⬁", 0xF7: "⬃",
    0xF8: "⬂", 0xFB: "✗", 0xFC: "✓", 0xFD: "☒", 0xFE: "☑",
}
# Wingdings 2·3은 Unicode 13 대응(dingbat-to-unicode 표)에서 흔한 글꼴에 있는 같은 모양으로 줄였다(🠒 대신 →).
_WINGDINGS_2 = {
    0x20: " ", 0x4F: "✗", 0x50: "✓", 0x51: "☒", 0x52: "☑", 0x53: "☒", 0x54: "☒", 0x69: "⓪", **dict(zip(range(0x6A, 0x74), "①②③④⑤⑥⑦⑧⑨⑩")),
    0x74: "⓿", **dict(zip(range(0x75, 0x7F), "❶❷❸❹❺❻❼❽❾❿")), 0x95: "·", 0x96: "•", 0x97: "•", 0x98: "●",
    **dict(zip(range(0x99, 0x9D), "○○○○")), 0x9D: "⊙", 0x9E: "◉", 0x9F: "▪", 0xA0: "▪", 0xA1: "■", 0xA2: "■", 0xA3: "☐",
    **dict(zip(range(0xA4, 0xA7), "□□□")), **dict(zip(range(0xA7, 0xAA), "▣▣▣")), **dict(zip(range(0xAB, 0xAF), "◆◆◆◆")),
    0xAF: "◇", **dict(zip(range(0xB0, 0xB3), "◈◈◈")), 0xB8: "◊", 0xEB: "✶", 0xF0: "✹", 0xF3: "✯", 0xF8: "※", 0xF9: "⁂",
}
_LRUD = "←→↑↓"
_WINGDINGS_3 = {
    0x20: " ", **dict(zip(range(0x21, 0x29), _LRUD + "↖↗↙↘")), 0x31: "↔", 0x32: "↕", **dict(zip(range(0x5A, 0x68), "←→" * 7)),
    **dict(zip(range(0x68, 0x70), "↑↓↖↗↙↘↔↕")), **dict(zip(range(0x70, 0x7C), "▲▼△▽◀▶◁▷◣◢◤◥")), 0x7C: "◀", 0x7D: "▶", 0x7E: "▲",
    **dict(zip(range(0x80, 0x89), "▼▲▼◀▶◀▶▲▼")), **dict(zip(range(0x89, 0xA5), _LRUD * 7)), **dict(zip(range(0xA5, 0xAC), "←→←→←→←")),
    **dict(zip(range(0xB0, 0xB9), "→←→←→←→↑↓")), **dict(zip(range(0xB9, 0xC9), _LRUD * 4)), **dict(zip(range(0xD1, 0xE9), (_LRUD + "↖↗↙↘") * 3)),
    **dict(zip(range(0xE9, 0xF1), "◀▶▲▼" + _LRUD)),
}
_FONT_TABLES = {"symbol": _SYMBOL_FONT, "symbol mt": _SYMBOL_FONT, "standardsymbolsps": _SYMBOL_FONT,
                "wingdings": _WINGDINGS, "wingdings 2": _WINGDINGS_2, "wingdings 3": _WINGDINGS_3, "webdings": {0x20: " "}}
_DIGITS = {ord(str(d)): str(d) for d in range(10)}
SYMBOL_PLACEHOLDER = "[기호]"
PUA_SLOT = "documentSymbols"  # 글꼴 칸에 기호 글꼴이 없을 때 문서가 쓰는 기호 글꼴들('|'로 이음)
# 글머리·화살표·확인 표시로 쓰는 글자. 글꼴을 풀지 못한 기호 코드가 후보 글꼴마다 다른 글자일 때(Symbol λ·Wingdings ●) 고르는 기준이다.
MARKER_GLYPHS = frozenset("•·▪●■□☐❑❒◆◇❖⬧⧫⬥○◯◉◎◻◈▣➢✓✗☒☑▲▼△▽◀▶◁▷☞☜☝☟※★" "←→↑↓↖↗↙↘↔↕⇐⇒⇑⇓⇔⇦⇨⇧⇩")


def _table(font: str | None) -> dict | None:
    return _FONT_TABLES.get((font or "").strip().casefold())


def symbol_font_char(font: str | None, code: int) -> str | None:
    """기호 글꼴 코드를 유니코드로 바꾼다. 모르는 글꼴이나 표에 없는 코드는 None."""
    table = _table(font)
    if table is None:
        return None
    if 0xF000 <= code <= 0xF0FF:
        code -= 0xF000
    if table is _SYMBOL_FONT and 0x30 <= code <= 0x39:
        return _DIGITS[code]
    return table.get(code)


def is_symbol_font(font: str | None) -> bool:
    return _table(font) is not None


def map_symbol_font_text(font: str | None, text: str, *, private_only: bool = False) -> tuple[str, int, int]:
    """기호 글꼴로 쓴 글자(0x20~0xFF와 사설 영역 F000~F0FF)를 유니코드로 바꾼다. (결과, 바꾼 수, 표에 없어 자리 표시한 수)
    한글처럼 그 밖의 글자는 Office가 다른 글꼴로 대신 그리므로 그대로 둔다. private_only면 사설 영역 글자만 바꾼다."""
    if not is_symbol_font(font):
        return text, 0, 0
    converted = unmapped = 0
    out = []
    for ch in text:
        code = ord(ch)
        if not ((code <= 0xFF and not private_only) or 0xF000 <= code <= 0xF0FF) or ch in "\t\r\n":
            out.append(ch)
            continue
        mapped = symbol_font_char(font, code)
        if mapped is None:
            unmapped += 1
            out.append(SYMBOL_PLACEHOLDER)
        else:
            converted += mapped != ch
            out.append(mapped)
    return "".join(out), converted, unmapped


def map_word_text(fonts: dict, text: str, *, private_only: bool = False) -> tuple[str, int, int]:
    """Word 실행 글자를 글꼴 칸(ascii·hAnsi·eastAsia·hint, 상속을 푼 값)에 따라 바꾼다. (결과, 바꾼 수, 자리 표시한 수)
    Word는 0x20~0x7F를 ascii 글꼴로, 0x80~0xFF를 hAnsi 글꼴로, 사설 영역을 hAnsi 글꼴(eastAsia 힌트면 eastAsia 글꼴)로 그린다.
    사설 영역 F000~F0FF는 기호 글꼴 코드라 그 칸이 기호 글꼴이 아니어도 다른 칸의 기호 글꼴로 바꾼다. private_only면 사설 영역만."""
    ascii_font, hansi_font, east_font = fonts.get("ascii"), fonts.get("hAnsi"), fonts.get("eastAsia")
    hinted = east_font if fonts.get("hint") == "eastAsia" else None
    private = next((font for font in (hinted, hansi_font, ascii_font, east_font) if is_symbol_font(font)), None)
    latin = hansi_font if hansi_font is not None else ascii_font
    candidates = [font for font in (fonts.get(PUA_SLOT) or "").split("|") if is_symbol_font(font)] if private is None else []
    if not (private or candidates or is_symbol_font(ascii_font) or is_symbol_font(latin)):
        return text, 0, 0
    converted = unmapped = 0
    out = []
    for ch in text:
        code = ord(ch)
        if candidates and 0xF000 <= code <= 0xF0FF:
            # 글꼴 칸에 기호 글꼴이 없는 기호 코드: 문서가 쓰는 기호 글꼴이 그리는 글자가 하나로 정해지거나, 그중 글머리·화살표가 하나일 때 그 글자.
            drawn = {glyph for glyph in (symbol_font_char(font, code) for font in candidates) if glyph is not None}
            if len(drawn) > 1 and len(drawn & MARKER_GLYPHS) == 1:
                drawn &= MARKER_GLYPHS
            if len(drawn) == 1:
                glyph = drawn.pop()
                converted += glyph != ch
                out.append(glyph)
            else:
                unmapped += 1
                out.append(SYMBOL_PLACEHOLDER)
            continue
        font = private if 0xF000 <= code <= 0xF0FF else None if private_only else ascii_font if code <= 0x7F else latin if code <= 0xFF else None
        if font is None or ch in "\t\r\n" or not is_symbol_font(font):
            out.append(ch)
            continue
        mapped, count, missing = map_symbol_font_text(font, ch)
        converted, unmapped = converted + count, unmapped + missing
        out.append(mapped)
    return "".join(out), converted, unmapped


def is_degree(before: str, mark: str, after: str) -> bool:
    """위첨자 o·0으로 쓴 도(25<위첨자 o>C)인지: 숫자 뒤, C·F 앞에서만."""
    return (mark.strip() in ("o", "O", "0", "º", "∘", "○") and re.search(r"\d\s?$", before) is not None
            and re.match(r"\s?[CF](?![a-zA-Z])", after) is not None)


_SYMBOL_FIELD = re.compile(r"\s*SYMBOL\s+(0[xX][0-9A-Fa-f]+|\d+)(.*)", re.S | re.I)
_FIELD_FONT = re.compile(r'\\f\s*(?:"([^"]*)"|(\S+))', re.I)
_FIELD_SWITCH = re.compile(r"\\([uja])(?![\w])", re.I)


def symbol_field(instr: str) -> dict | None:
    """Word SYMBOL 필드 코드('SYMBOL 224 \\f "Wingdings" \\s 10') → {code, font, encoding}. 다른 필드는 None."""
    found = _SYMBOL_FIELD.fullmatch(instr or "")
    if not found:
        return None
    number, rest = found.group(1), found.group(2)
    code = int(number, 16) if number[:2].lower() == "0x" else int(number)
    font = _FIELD_FONT.search(rest)
    switches = {switch.lower() for switch in _FIELD_SWITCH.findall(rest)}
    encoding = "unicode" if "u" in switches else "sjis" if "j" in switches else "ansi"
    return {"code": code, "font": (font.group(1) if font.group(1) is not None else font.group(2)).strip() if font else None, "encoding": encoding}


def symbol_field_text(field: dict, run_font: str | None = None) -> str | None:
    """SYMBOL 필드가 Word 화면에 그리는 글자. 글꼴(\\f)이 없으면 결과 실행의 기호 글꼴. 표에 없는 기호 글꼴 코드는 None."""
    code, font = field["code"], field.get("font") or run_font
    if is_symbol_font(font) and (code <= 0xFF or 0xF000 <= code <= 0xF0FF):
        return symbol_font_char(font, code)
    try:
        if field.get("encoding") == "sjis":
            return code.to_bytes(2 if code > 0xFF else 1, "big").decode("shift_jis")
        if field.get("encoding") == "unicode" or code > 0xFF:
            return chr(code)
        return bytes([code]).decode("cp1252")
    except (ValueError, OverflowError, UnicodeDecodeError):
        return None


def map_drawing_run(latin: str | None, sym: str | None, text: str) -> tuple[str, int, int]:
    """DrawingML 글자(PowerPoint·Excel 도형): 본문 글꼴(a:latin)이 기호 글꼴이면 글 전체, 기호 글꼴(a:sym)만 기호 글꼴이면
    '기호 삽입'으로 넣은 사설 영역 글자만 바꾼다."""
    if is_symbol_font(latin):
        return map_symbol_font_text(latin, text)
    return map_symbol_font_text(sym, text, private_only=True)


# ---------------------------------------------------------------- 같은 뜻 다른 모양(파싱 설정 symbol_forms)

# 화면에 보이지 않는 서식 글자: 폭 없는 공백·낱말 잇기·BOM·숨은 붙임표·방향 표시, 이모지 모양 선택자.
# 이모지 묶음을 잇는 ZWJ(U+200D)와 글자 모양을 바꾸는 ZWNJ(U+200C)는 남긴다.
_INVISIBLE_FORMAT = "\u200b\u2060\ufeff\u00ad\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u061c\ufe0e\ufe0f"
# 모양만 다르고 뜻이 같은 글자 → 흔한 글꼴(맑은 고딕)에 있는 대표 글자. 뜻이 다른 기호는 묶지 않는다:
# ☑·☒·☐(선택 상태), ●·○·◎·◉(평가·선택 표시), ✓·✗, ×(곱하기·부적합)과 ✗, ≤·<, →·⇒, ①·1, ²·2, ′·″, ≒·≈, 「」.
_FORM_GROUPS = {
    "→": "➔➙➛➜➝➞➟➠➡⟶⭢🡒🠒🡪⇾⟾➨➩➪➫➬➭➮➯➱➲➳➵➸➺➻➼➽➾⇨🠊🠖🠚🡆", "←": "⟵⬅⭠🡐🠐🡨⇽⟽⇦🠈🠔🠘🡄", "↑": "⬆⭡🡑🠑🡩⇧🠉🠕🠙🡅",
    "↓": "⬇⭣🡓🠓🡫⇩🠋🠗🠛🡇", "↔": "⟷⬌⭤🡘⬄", "↕": "⬍⭥🡙⇳", "⇒": "⟹", "⇐": "⟸", "⇔": "⟺",
    "➤": "➢➣⮞", "▶": "►▸⯈", "◀": "◄◂⯇", "▲": "▴⯅", "▼": "▾⯆", "▷": "▹▻", "◁": "◃◅", "△": "▵", "▽": "▿",
    "●": "⬤⚫", "○": "◯⚪⭕◦", "■": "◼⬛▪◾", "□": "◻⬜▫◽", "◆": "⬥♦⯁", "◇": "⬦♢", "★": "⭐🟊",
    "✓": "✔🗸✅", "✗": "✘❌", "×": "✕✖⨯🗙", "·": "・‧∙⋅･", "•": "‣⦁",
    "-": "‐‑‒–−﹘﹣", "—": "―", "~": "～〜∼", '"': "“”„‟", "'": "‘’‚‛", "…": "⋯",
    "≤": "≦⩽", "≥": "≧⩾", "〈": "〈", "〉": "〉", "₩": "￦", "¥": "￥", "£": "￡", "¢": "￠",
    "°": "˚º", "μ": "µ", "Ω": "Ω", "K": "K", "Å": "Å",
    " ": "\u00a0\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u202f\u205f\u3000",
}
# 단위 묶음 글자(한중일 호환): 결과는 흔히 쓰는 표기로(NFKC는 ㎖를 'ml'로 바꾼다).
_UNITS = {
    "℃": "°C", "℉": "°F", "ℓ": "L", "㎖": "mL", "㎕": "μL", "㎗": "dL", "㎘": "kL", "㏄": "cc",
    "㎎": "mg", "㎏": "kg", "㎍": "μg", "㎚": "nm", "㎛": "μm", "㎜": "mm", "㎝": "cm", "㎞": "km",
    "㎟": "mm²", "㎠": "cm²", "㎡": "m²", "㎢": "km²", "㎣": "mm³", "㎤": "cm³", "㎥": "m³", "㎦": "km³",
    "㎧": "m/s", "㎨": "m/s²", "㎐": "Hz", "㎑": "kHz", "㎒": "MHz", "㎓": "GHz", "㎀": "pA", "㎁": "nA", "㎂": "μA", "㎃": "mA",
    "㎶": "μV", "㎷": "mV", "㎸": "kV", "㎹": "MV", "㎽": "mW", "㎾": "kW", "㎿": "MW", "㎰": "ps", "㎱": "ns", "㎲": "μs", "㎳": "ms",
    "㎩": "Pa", "㎪": "kPa", "㎫": "MPa", "㎬": "GPa", "㏖": "mol", "㏗": "pH", "㏈": "dB", "㎈": "cal", "㎉": "kcal",
    "㎅": "KB", "㎆": "MB", "㎇": "GB", "㏙": "ppm", "㏃": "Bq", "㏊": "ha", "㏓": "lx", "㏐": "lm", "㏛": "sr", "㏜": "Sv", "㏝": "Wb",
}
# 전각 영숫자·기호 → 반각. Markdown 표·제목·꾸밈이 되는 ｜＃＊＿｀＼는 바꾸지 않는다.
_FULLWIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F) if chr(code) not in "｜＃＊＿｀＼"}
_ROMAN = {code: unicodedata.normalize("NFKC", chr(code)) for code in [*range(0x2160, 0x2170), *range(0x2170, 0x2180)]}
SAME_FORMS = {
    **dict.fromkeys(map(ord, _INVISIBLE_FORMAT)),
    **{ord(variant): main for main, variants in _FORM_GROUPS.items() for variant in variants if len(variant) == 1},
    **{ord(unit): text for unit, text in _UNITS.items()}, **_FULLWIDTH, **_ROMAN,
}


def unify_forms(text: str) -> str:
    """모양만 다르고 뜻이 같은 글자를 대표 글자로 바꾸고 보이지 않는 서식 글자를 뺀다(파싱 설정 symbol_forms=unify).
    줄 수·줄바꿈은 바꾸지 않는다(결과 위치가 줄 번호다)."""
    return unicodedata.normalize("NFC", text).translate(SAME_FORMS)


def pdf_font_key(name: str | None) -> str | None:
    """PDF 글꼴 이름('ABCDEF+Wingdings-Regular', 'SymbolMT', 'Wingdings2,Bold') → 기호 글꼴 표 이름. 기호 글꼴이 아니면 None."""
    base = (name or "").split("+", 1)[-1]
    base = re.split(r"[-,]", base, maxsplit=1)[0].strip().casefold().replace(" ", "")
    for key in ("wingdings3", "wingdings2", "wingdings", "webdings", "symbolmt", "symbol", "standardsymbolsps"):
        if base == key or (key in ("wingdings", "symbol") and base.startswith(key) and base[len(key):] in ("", "mt", "ps")):
            return {"wingdings3": "wingdings 3", "wingdings2": "wingdings 2", "symbolmt": "symbol mt"}.get(key, key)
    return None


# ---------------------------------------------------------------- 위·아래첨자

# Word 자동 고침은 하이픈을 짧은 줄표(–)로 바꾼다: 첨자 자리의 줄표는 음의 부호다(10⁻³).
_SUP = dict(zip("0123456789+-−–‐‑－＋=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁻⁻⁻⁻⁺⁼⁽⁾ⁿⁱ"))
_SUB = dict(zip("0123456789+-−–‐‑－＋=()", "₀₁₂₃₄₅₆₇₈₉₊₋₋₋₋₋₋₊₌₍₎"))


# 각주 표시로 쓰는 위첨자 로마자. 유니코드에 q가 없고, o는 도(°)와 헷갈려 뺀다.
SUPERSCRIPT_LETTERS = dict(zip("abcdefghijklmnprstuvwxyz", "ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵖʳˢᵗᵘᵛʷˣʸᶻ"))
_LETTER_MARK = re.compile(r"[a-np-z](?:,\s?[a-np-z])*")
_NUMBER_MARK = re.compile(r"\d+(?:,\s?\d+)+")
_RAISED_SIGNS = {"tm": "™", "sm": "℠"}
_ATTACHED_SUP = re.compile(r"st|nd|rd|th|[®©™℠°*†‡§¶]+", re.I)
_ATTACHED_SUB = re.compile(r"[A-Za-z]+(?:,[A-Za-z]+)*")


def to_script(text: str, kind: str) -> str | None:
    """서식 첨자를 유니코드 첨자로 바꾼다. 모든 글자를 바꿀 수 있을 때만 결과를 준다(부분 변환은 의미를 흐린다)."""
    table = _SUP if kind == "sup" else _SUB
    body = text.strip()
    if not body:
        return None
    if kind == "sup":
        if body.lower() in _RAISED_SIGNS:
            return text.replace(body, _RAISED_SIGNS[body.lower()])
        if _LETTER_MARK.fullmatch(body) or _NUMBER_MARK.fullmatch(body):    # 각주 표시 a,b·1,2: 쉼표는 그대로 둔다
            table = {**SUPERSCRIPT_LETTERS, **_SUP, ",": ",", " ": " "}
    if any(ch not in table for ch in body):
        return None
    return text.replace(body, "".join(table[ch] for ch in body))


def reads_attached(text: str, kind: str) -> bool:
    """첨자가 아니어도 뜻이 같은 글이라 앞 글자에 붙여 적어도 되는지: 2nd의 nd, 상표·각주 기호, Cmax의 max."""
    return bool((_ATTACHED_SUP if kind == "sup" else _ATTACHED_SUB).fullmatch(text.strip()))


# ---------------------------------------------------------------- 특수기호 분류

def _is_plain(ch: str) -> bool:
    code = ord(ch)
    return (code < 128 or ch.isspace()
            or 0xAC00 <= code <= 0xD7A3 or 0x1100 <= code <= 0x11FF or 0x3130 <= code <= 0x318F  # 한글
            or 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF or 0xF900 <= code <= 0xFAFF  # 한자
            or 0x3000 <= code <= 0x303F)  # 한중일 문장 부호(、。「」 등)


def is_special(ch: str) -> bool:
    """측정 대상 특수기호: ASCII·한글·한자·공백이 아닌 글자. 사설 영역(기호 글꼴 잔여)도 포함한다."""
    return not _is_plain(ch) and unicodedata.category(ch) not in ("Cc", "Cf", "Mn")


def special_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ch in text:
        if is_special(ch):
            counts[ch] = counts.get(ch, 0) + 1
    return counts


def compatibility_form(ch: str) -> str | None:
    """'℃'→'°C', '²'→'2'처럼 호환 정규화로 바뀌는 글자면 바뀐 형태를 준다."""
    folded = unicodedata.normalize("NFKC", ch)
    return folded if folded != ch else None


# ---------------------------------------------------------------- 메일 인용

# 메일에서 인용한 줄 머리의 '>'. '> 5 mg'처럼 값이 바로 오면 부등호다.
MAIL_QUOTE = re.compile(r"^\s*(?:>\s?)+(?![\s\d.=])")


# ---------------------------------------------------------------- 쪽 번호

_PAGE_NUMBER = re.compile(r"(?:^|[|·])\s*(?:페이지|쪽|pages?)\s*:?\s*\d*\s*(?:(?:/|of|중)\s*\d*)?\s*(?:쪽|페이지)?\s*$"
                          r"|(?:^|(?<=\s)|[|·,–—-])\s*(?:(?:페이지|쪽|pages?|p\.)\s*:?\s*(?:\d+|/)\s*(?:(?:/|of|중)\s*\d*)?\s*(?:쪽|페이지)?"
                          r"|\d+\s*/\s*\d+\s*(?:쪽|페이지)?|\d+\s*쪽|[-–—]\s*\d*\s*[-–—])\s*$", re.I)


def without_page_number(text: str) -> str:
    """머리말·꼬리말 줄에서 끝의 쪽 번호 자리('| 페이지 3 / 7', '- 3 -')를 뺀 글. 쪽마다 달라지는 값이라 문서의 내용이 아니다."""
    text = " ".join(text.split())
    shown = _PAGE_NUMBER.sub("", text).rstrip(" |·,-–—")
    return shown if any(ch.isalnum() for ch in shown) else ""


# ---------------------------------------------------------------- 목록 번호

# Word 번호 매기기 형식(numFmt)이 만드는 번호 한 자리: 숫자·전각 숫자, 로마 숫자, 영문자, 가나다·ㄱㄴㄷ, 한글 수(일·십일·일영·하나·스물하나), 한자 수·천간·지지.
LIST_NUMERAL = (r"\d{1,3}|[０-９]{1,3}|[IVXLCDMivxlcdm]{1,6}|[A-Za-z]|[가나다라마바사아자차카타파하ㄱㄴㄷㄹㅁㅂㅅㅇㅈㅊㅋㅌㅍㅎ]"
                r"|(?:열|스물|서른|마흔|쉰|예순|일흔|여든|아흔)(?:하나|둘|셋|넷|다섯|여섯|일곱|여덟|아홉)?|하나|둘|셋|넷|다섯|여섯|일곱|여덟|아홉"
                r"|[영일이삼사오육칠팔구십백천만]{1,6}|[〇零一二三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾佰仟]{1,6}|[甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌戍亥]")


# ---------------------------------------------------------------- 글자 대비

def _luminance(hex_color: str) -> float:
    value = hex_color.strip().lstrip("#")
    value = value[-6:]
    channels = []
    for i in (0, 2, 4):
        c = int(value[i:i + 2], 16) / 255
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def parse_hex_color(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip().lstrip("#")
    if re.fullmatch(r"[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8}", value):
        return value[-6:].upper()
    return None


def contrast_ratio(foreground: str, background: str = "FFFFFF") -> float:
    """WCAG 대비. 1이면 배경과 같은 색, 21이면 흰 바탕의 검은 글자."""
    a, b = _luminance(foreground), _luminance(background)
    high, low = max(a, b), min(a, b)
    return round((high + 0.05) / (low + 0.05), 2)


LOW_CONTRAST = 1.6  # D9D9D9(1.41)·F2F2F2(1.12)는 걸리고 BFBFBF(1.84)는 걸리지 않는다.


# ---------------------------------------------------------------- 파일명

_INVISIBLE = dict.fromkeys(map(ord, "\u200b\ufeff\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"))
_DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−﹘﹣－"), "-")
_DEGREES = {ord("˚"): "°", ord("º"): "°", ord("⁰"): "°"}
# 부호로 보는 붙임표: 맨 앞·공백·괄호 뒤의 '-숫자', 또는 온도처럼 '-숫자°'. '보고서-2026'의 붙임표는 구분자다.
_SIGN = re.compile(r"(?:^|(?<=[\s(\[{~_,;]))-(?=\d)|-(?=\d+(?:\.\d+)?\s*°)")
_KEEP = set("°±∓−+%‰≥≤<>")


def display_name(name: str) -> str:
    """표시용 파일명: macOS에서 온 분해형 한글(NFD)을 조합형(NFC)으로, 방향 제어·폭 없는 글자는 뺀다.
    의미 있는 기호(℃, ±, −)는 그대로 둔다."""
    return unicodedata.normalize("NFC", name.translate(_INVISIBLE))


def name_key(text: str) -> str:
    """같은 뜻의 이름을 같게, 다른 뜻의 이름을 다르게 만드는 비교 키.

    - '−70°C'·'-70℃'·'－70˚C'는 같다. 'm²'와 'm2'도 같다(호환 정규화).
    - '-70℃'와 '70℃', '±0.5'와 '0.5'는 다르다(부호·기호를 지우지 않는다).
    - 공백·밑줄·구분용 붙임표 등 나머지 기호는 비교에서 뺀다.
    """
    text = unicodedata.normalize("NFC", text).translate(_INVISIBLE).translate(_DASHES).translate(_DEGREES)
    text = unicodedata.normalize("NFKC", text).casefold()
    text = _SIGN.sub("−", text)
    return "".join(ch for ch in text if ch in _KEEP or (ch.isalnum() or unicodedata.category(ch) == "Mn"))
