from dataclasses import dataclass, field
import re

from app.models import ResultLocation
from app.notices import notice

@dataclass(frozen=True)
class ParsedDocument:
    markdown: str
    parser: str
    parser_version: str
    ocr_enabled: bool | None = None
    locations: list[ResultLocation] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # 판정 근거(Markdown으로 바뀌며 사라지는 정보): CSV의 인코딩·구분자 후보·원래 열 수 등. 실행(parse_runs.evidence)에 저장한다.
    evidence: dict | None = None

class ParserError(Exception):
    """Safe explanation that may be shown to the local user.

    code는 화면·운영이 문구 대신 분기할 수 있는 안정적인 사유 코드다(API·데이터 계약 참고)."""
    default_code = "parse_failed"

    def __init__(self, message: str = "", code: str | None = None):
        super().__init__(message)
        self.code = code or self.default_code

class UnsupportedFormat(ParserError):
    default_code = "unsupported_format"


# Docling 기본값은 글의 <·>·&를 문자 참조(&lt;)로, _를 \_로 바꾼다. 원본에 없는 글자라 결과(검색·임베딩 글)에 넣지 않는다.
MARKDOWN_TEXT = {"escape_html": False, "escape_underscores": False}  # MarkdownParams·export_to_markdown
_STRUCK = re.compile(r"~~[^~\s](?:(?!~~).)*~~")


def struck_notes(markdown: str) -> list[str]:
    """결과에 취소선 표시가 있으면 알리는 경고 한 줄."""
    count = len(_STRUCK.findall(markdown))
    return [notice("other", f"취소선을 그은 글 {count}곳을 '~~글~~'로 표시했습니다. 취소한 값일 수 있으니 쓰기 전에 원본에서 확인하세요.")] if count else []
