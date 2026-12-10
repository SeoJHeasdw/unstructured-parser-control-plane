"""내용 서명 판독: 파일 앞부분으로 실제 형식(zip·cfb·pdf·그림·메일·HTML·XML·텍스트)과 등록한 DRM 제품 머리말을 가린다.

DRM 제품 서명은 공개 자료로 확정할 수 없어 내장하지 않는다. 실제 머리말을 DOCOPS_DRM_SIGNATURES로 등록한다.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from app.cfb import SIGNATURE as CFB_SIGNATURE
from app.formats import raster_format
from app.text_encoding import text_sample


@dataclass(frozen=True)
class DrmSignature:
    label: str
    kind: str  # "hex" | "ascii"
    pattern: bytes


def parse_signatures(raw: str | None) -> tuple[DrmSignature, ...]:
    """'이름=hex:…; 이름=ascii:…' 형식."""
    result = []
    for item in (raw or "").split(";"):
        item = item.strip()
        if not item:
            continue
        label, sep, spec = item.partition("=")
        kind, sep2, value = spec.strip().partition(":")
        label, kind = label.strip(), kind.strip().lower()
        if not sep or not sep2 or not label or not value:
            raise ValueError(f"DRM 서명 항목 형식이 잘못되었습니다: {item!r} (예: 제품=hex:0A0B 또는 제품=ascii:TAG)")
        if kind == "hex":
            cleaned = re.sub(r"[\s:-]", "", value)
            if not re.fullmatch(r"(?:[0-9A-Fa-f]{2}){2,64}", cleaned):
                raise ValueError(f"DRM 서명 hex 값은 2~64바이트여야 합니다: {item!r}")
            result.append(DrmSignature(label, "hex", bytes.fromhex(cleaned)))
        elif kind == "ascii":
            if len(value) < 3:
                raise ValueError(f"DRM 서명 ascii 값은 3글자 이상이어야 합니다: {item!r}")
            result.append(DrmSignature(label, "ascii", value.encode("utf-8")))
        else:
            raise ValueError(f"DRM 서명 종류는 hex 또는 ascii입니다: {item!r}")
    return tuple(result)


def match_signature(head: bytes, signatures: tuple[DrmSignature, ...]) -> str | None:
    for signature in signatures:
        if signature.kind == "hex" and head.startswith(signature.pattern):
            return signature.label
        if signature.kind == "ascii" and signature.pattern in head[:4096]:
            return signature.label
    return None


def sniff(data: bytes) -> str:
    head = data[:2048]
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return "zip"
    if head.startswith(CFB_SIGNATURE):
        return "cfb"
    if raster_format(head) or head[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1"):
        return "image"
    if b"%PDF-" in head[:1024]:
        return "pdf"
    lower = head.lower()
    text = printable_text(head)
    if text is None:
        return "unknown"
    if re.match(r"\s*(from|received|return-path|mime-version|content-type|message-id|date|subject|x-[\w-]+)\s*:", text, re.I) and "\n" in text:
        return "mime"
    if b"<html" in lower or b"<!doctype html" in lower:
        return "html"
    if lower.lstrip().startswith(b"<?xml"):
        return "xml"
    return "text"


def printable_text(data: bytes) -> str | None:
    """앞부분이 글자로 읽히고 인쇄 가능한 글자가 90%를 넘으면 그 글. 아니면 None(이진 파일)."""
    text = text_sample(data)
    if text is not None:
        sample = text[:4000]
        if not sample or sum(ch.isprintable() or ch in "\r\n\t" for ch in sample) / len(sample) > 0.9:
            return text
    return None
