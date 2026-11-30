from __future__ import annotations

import codecs
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class LineMapping:
    canonical_line: int
    original_line: int


@dataclass(frozen=True, slots=True)
class DecodedText:
    text: str
    encoding: str
    line_map: tuple[LineMapping, ...]


def decode_text(payload: bytes, *, max_bytes: int) -> DecodedText:
    if max_bytes < 0 or len(payload) > max_bytes:
        raise ValueError("FILE_TOO_LARGE")
    if payload.startswith(codecs.BOM_UTF8):
        encoding = "utf-8-sig"
        codec = "utf-8-sig"
    elif payload.startswith(codecs.BOM_UTF16_LE):
        encoding = "utf-16-le"
        codec = "utf-16"
    elif payload.startswith(codecs.BOM_UTF16_BE):
        encoding = "utf-16-be"
        codec = "utf-16"
    else:
        encoding = "utf-8"
        codec = "utf-8"
    try:
        decoded = payload.decode(codec, errors="strict")
    except UnicodeDecodeError as error:
        raise ValueError("UNSUPPORTED_ENCODING") from error
    if "\x00" in decoded or _looks_binary(decoded):
        raise ValueError("text_scan_binary_excluded")
    canonical = decoded.replace("\r\n", "\n").replace("\r", "\n")
    line_count = canonical.count("\n") + (0 if canonical.endswith("\n") else 1)
    line_map = tuple(LineMapping(index, index) for index in range(1, line_count + 1))
    return DecodedText(canonical, encoding, line_map)


def _looks_binary(text: str) -> bool:
    if not text:
        return False
    suspicious = sum(1 for char in text if ord(char) < 32 and char not in "\n\r\t\f\b")
    return suspicious * 100 > len(text) * 10
