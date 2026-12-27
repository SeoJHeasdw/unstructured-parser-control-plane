"""파싱 전 형식 확인: 확장자가 아니라 파일 내용으로 DRM·암호·형식 불일치를 먼저 가려낸다.

내용 서명·DRM 머리말 판독은 app/format_readers/signature.py, OOXML 본문 부분은 app/format_readers/ooxml.py가 한다.
"""
from collections import Counter
from dataclasses import dataclass, field
import math
from pathlib import Path
import re
import zipfile

from app.formats import IMAGE_FORMATS, MODERN, TEXT_FORMATS, raster_format
from app.text_encoding import text_sample

from app.cfb import CfbError, CompoundFile
from app.format_readers.ooxml import main_part
from app.format_readers.signature import DrmSignature, match_signature, sniff

OOXML_KIND = {"DOCX": "docx", "DOCM": "docx", "XLSX": "xlsx", "XLSM": "xlsx", "PPTX": "pptx", "PPTM": "pptx"}
_FOLDER_KIND = {"word": "docx", "xl": "xlsx", "ppt": "pptx"}
LABEL = {
    "zip": "일반 ZIP 압축", "cfb": "OLE 복합 문서", "pdf": "PDF", "image": "이미지", "text": "텍스트", "html": "HTML",
    "xml": "XML", "mime": "메일·웹 보관 파일(MIME, EML·MHT)", "docx": "Word(DOCX)", "xlsx": "Excel(XLSX)", "pptx": "PowerPoint(PPTX)",
    "doc": "구형 Word(DOC)", "xls": "구형 Excel(XLS)", "ppt": "구형 PowerPoint(PPT)", "hwp": "한글(HWP)",
    "msg": "Outlook 메일(MSG)", "rtf": "서식 있는 글(RTF)", "ole": "OLE 개체", "unknown": "알 수 없는 이진 파일",
}
ENTROPY_SUSPECT = 7.5  # bits/byte. 압축·암호문은 8에 가깝고 일반 문서 이진은 대개 이보다 낮다.
_SAMPLE = 64 * 1024


def entropy(data: bytes) -> float:
    if not data:
        return 0.0
    total = len(data)
    return -sum(c / total * math.log2(c / total) for c in Counter(data).values())


@dataclass(frozen=True)
class GateResult:
    code: str | None
    detected: str
    message: str | None = None
    vendor: str | None = None
    evidence: dict = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return self.code is None


def _header_evidence(head: bytes) -> dict:
    printable = "".join(chr(b) if 32 <= b < 127 else "." for b in head[:32])
    return {"header_hex": head[:16].hex(" "), "header_text": printable}


def _cfb_kind(data: bytes) -> tuple[str, str | None]:
    """(형식, 보호 종류) 보호 종류: 'irm' | 'password' | None"""
    try:
        cf = CompoundFile(data)
    except CfbError:
        return "cfb", None
    top = {entry.name for entry in cf.children("")}
    if "EncryptionInfo" in top and "EncryptedPackage" in top:
        names = {entry.name for entry in cf.items()}
        # [MS-OFFCRYPTO]: 권한 관리(IRM)는 DRMEncryptedDataSpace, 암호는 StrongEncryptionDataSpace를 쓴다.
        irm = any("DRMEncrypted" in name for name in names)
        return "encrypted-ooxml", "irm" if irm else "password"
    if "WordDocument" in top:
        return "doc", None
    if "Workbook" in top or "Book" in top:
        return "xls", None
    if "PowerPoint Document" in top:
        return "ppt", None
    if "FileHeader" in top and "BodyText" in top:
        return "hwp", None
    if "__properties_version1.0" in top:
        return "msg", None
    return "ole", None


def legacy_content(path: Path, extension: str) -> tuple[str | None, str]:
    """구형 Office 확장자 파일의 (읽을 형식 | None, 실제 내용 종류). 업무 시스템은 HTML 표나 탭 구분 글을 .xls로, RTF·새 형식 파일을 .doc로 내려 주기도 한다."""
    with open(path, "rb") as handle:
        head = handle.read(_SAMPLE)
    kind = sniff(head)
    if kind == "cfb":
        kind, protection = _cfb_kind(path.read_bytes())
        return (None, protection) if protection else (MODERN.get(kind.upper()), kind)
    if extension == "XLS" and head[:2] in (b"\x09\x08", b"\x09\x04", b"\x09\x02", b"\x09\x00"):
        return "XLSX", "xls"
    if kind == "zip":
        try:
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
                main = main_part(archive, names) if "[Content_Types].xml" in names else None
        except (zipfile.BadZipFile, OSError, KeyError, NotImplementedError):
            return None, "zip"
        found = _FOLDER_KIND.get(main.split("/", 1)[0]) if main else None
        return (found.upper(), found) if found and main.endswith(".xml") else (None, "zip")
    if kind in ("html", "mime"):
        return ("HTML" if kind == "html" else "MHT"), kind
    if head.lstrip().startswith(b"{\\rtf"):
        return "DOCX", "rtf"
    if kind == "text" and re.match(rb"\s*<(?:table|meta|style|div|body|head)\b", head, re.I):
        return "HTML", "html"  # 표만 내려 준 HTML 조각
    if kind == "xml" and extension == "XLS" and b"urn:schemas-microsoft-com:office:spreadsheet" in head:
        return "XLSX", "xml"
    if kind == "text" and extension != "PPT":
        return ("CSV" if extension == "XLS" else "TXT"), "text"
    return None, kind


def _legacy(path: Path, extension: str, head: bytes, evidence: dict) -> GateResult:
    actual, kind = legacy_content(path, extension)
    if actual is not None:
        return GateResult(None, kind, evidence={**evidence, "read_as": actual})
    if kind == "irm":
        return GateResult("drm_protected", "encrypted-ooxml", "Microsoft 권한 관리(IRM)로 보호된 Office 문서입니다. 권한 해제본이 필요합니다.",
                          vendor="Microsoft IRM", evidence=evidence)
    if kind == "password":
        return GateResult("encrypted", "encrypted-ooxml", "암호가 걸린 Office 문서입니다. 암호를 해제한 사본이 필요합니다.", evidence=evidence)
    return _opaque(extension, head, evidence) if kind == "unknown" else _mismatch(extension, kind, evidence)


def _mismatch(extension: str, detected: str, evidence: dict) -> GateResult:
    return GateResult("format_mismatch", detected,
                      f"확장자는 {extension}이지만 실제 내용은 {LABEL.get(detected, detected)}입니다. "
                      "확장자를 바로잡아 다시 올리거나 해당 형식의 처리 경로가 필요합니다.", evidence=evidence)


def _opaque(extension: str, head: bytes, evidence: dict) -> GateResult:
    sample = head[512:] if len(head) > 1024 else head
    bits = round(entropy(sample), 3)
    evidence = {**evidence, "entropy": bits}
    if bits >= ENTROPY_SUSPECT:
        return GateResult("drm_suspected", "unknown",
                          f"{extension} 확장자이지만 문서 서명이 없고 본문이 암호문처럼 보입니다. DRM으로 감싼 파일로 보입니다. "
                          "DRM을 해제한 사본이 필요합니다. 제품 머리말을 확인했다면 DOCOPS_DRM_SIGNATURES에 등록할 수 있습니다.",
                          evidence=evidence)
    return GateResult("format_unrecognized", "unknown",
                      f"{extension} 확장자이지만 알려진 문서 서명이 없습니다. 손상되었거나 다른 프로그램이 감싼 파일일 수 있습니다.",
                      evidence=evidence)


def check(path: Path, extension: str, signatures: tuple[DrmSignature, ...] = ()) -> GateResult:
    with open(path, "rb") as handle:
        head = handle.read(_SAMPLE)
    evidence = _header_evidence(head)
    vendor = match_signature(head, signatures)
    if vendor:
        return GateResult("drm_protected", "drm", f"{vendor} DRM으로 보호된 파일입니다. 표준 파서로 열 수 없으므로 DRM을 해제한 사본이 필요합니다.",
                          vendor=vendor, evidence=evidence)
    if extension in TEXT_FORMATS and text_sample(head, final=len(head) < _SAMPLE) is not None:
        return GateResult(None, "text", evidence=evidence)
    detected = sniff(head)
    if extension in MODERN:
        return _legacy(path, extension, head, evidence)
    if extension in OOXML_KIND:
        if detected == "zip":
            try:
                with zipfile.ZipFile(path) as archive:
                    names = set(archive.namelist())
                    main = main_part(archive, names) if "[Content_Types].xml" in names else None
            except (zipfile.BadZipFile, OSError, KeyError, NotImplementedError):
                return GateResult("format_unrecognized", "zip", "ZIP 서명은 있지만 목차를 읽을 수 없습니다. 파일이 손상되었을 수 있습니다.", evidence=evidence)
            if "[Content_Types].xml" not in names:
                return _mismatch(extension, "zip", evidence)
            actual = _FOLDER_KIND.get(main.split("/", 1)[0], "zip") if main else "zip"
            if actual != OOXML_KIND[extension]:
                return _mismatch(extension, actual, evidence)
            return GateResult(None, actual, evidence={**evidence, "main_part": main})
        if detected == "cfb":
            with open(path, "rb") as handle:
                data = handle.read()
            kind, protection = _cfb_kind(data)
            if protection == "irm":
                return GateResult("drm_protected", "encrypted-ooxml",
                                  "Microsoft 권한 관리(IRM)로 보호된 Office 문서입니다. 권한 해제본이 필요합니다.",
                                  vendor="Microsoft IRM", evidence=evidence)
            if protection == "password":
                return GateResult("encrypted", "encrypted-ooxml", "암호가 걸린 Office 문서입니다. 암호를 해제한 사본이 필요합니다.", evidence=evidence)
            return _mismatch(extension, kind, evidence)
        if detected == "unknown":
            return _opaque(extension, head, evidence)
        return _mismatch(extension, detected, evidence)
    if extension == "ZIP":
        if detected != "zip":
            return _opaque(extension, head, evidence) if detected == "unknown" else _mismatch(extension, detected, evidence)
        try:
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
                main = main_part(archive, names) if "[Content_Types].xml" in names else None
        except (zipfile.BadZipFile, OSError, KeyError, NotImplementedError):
            return GateResult("format_unrecognized", "zip", "ZIP 서명은 있지만 목차를 읽을 수 없습니다. 파일이 손상되었을 수 있습니다.", evidence=evidence)
        actual = _FOLDER_KIND.get(main.split("/", 1)[0]) if main else None
        return _mismatch(extension, actual, evidence) if actual else GateResult(None, "zip", evidence=evidence)
    if extension == "MSG":
        if detected != "cfb":
            return _opaque(extension, head, evidence) if detected == "unknown" else _mismatch(extension, detected, evidence)
        with open(path, "rb") as handle:
            kind, _ = _cfb_kind(handle.read())
        return GateResult(None, "msg", evidence=evidence) if kind == "msg" else _mismatch(extension, kind, evidence)
    # 웹 보관 파일(MHT)은 MIME 메시지, 웹 문서(HTM)는 HTML이다. 서로 바뀐 확장자는 억지로 읽지 않는다.
    if extension in ("HTM", "HTML") and detected == "mime":
        return _mismatch(extension, "mime", evidence)
    if extension in ("MHT", "MHTML") and detected == "html":
        return _mismatch(extension, "html", evidence)
    if extension == "SVG" and detected in {"xml", "text", "unknown"}:
        return GateResult(None, "xml", evidence=evidence)
    if extension in IMAGE_FORMATS:
        actual = raster_format(head)
        if IMAGE_FORMATS[extension] != actual:
            return _mismatch(extension, actual or detected, evidence)
        return GateResult(None, "image", evidence=evidence)
    if extension == "PDF":
        if detected == "pdf":
            return GateResult(None, "pdf", evidence=evidence)
        return _opaque(extension, head, evidence) if detected == "unknown" else _mismatch(extension, detected, evidence)
    if detected in ("zip", "cfb", "pdf", "image"):
        return _mismatch(extension, detected, evidence)
    if detected == "unknown":
        opaque = _opaque(extension, head, evidence)
        if opaque.code == "drm_suspected":
            return opaque
        # 암호문처럼 보이지 않으면 텍스트 어댑터가 인코딩 문제를 더 구체적으로 알린다.
    return GateResult(None, detected, evidence=evidence)
