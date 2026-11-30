from __future__ import annotations

import codecs

import pytest
from unreal_rag.ingest.encoding import decode_text


@pytest.mark.parametrize(
    ("payload", "encoding"),
    [
        (b"alpha\r\nbeta\rthird\n", "utf-8"),
        (codecs.BOM_UTF8 + b"alpha\r\nbeta", "utf-8-sig"),
        (codecs.BOM_UTF16_LE + "alpha\r\nbeta".encode("utf-16-le"), "utf-16-le"),
        (codecs.BOM_UTF16_BE + "alpha\r\nbeta".encode("utf-16-be"), "utf-16-be"),
    ],
)
def test_supported_encodings_are_canonicalized_with_original_line_map(payload: bytes, encoding: str) -> None:
    decoded = decode_text(payload, max_bytes=4096)
    assert decoded.encoding == encoding
    expected = "alpha\nbeta" if b"third" not in payload else "alpha\nbeta\nthird\n"
    assert decoded.text == expected
    assert decoded.line_map[0].original_line == 1
    assert decoded.line_map[-1].canonical_line >= 2


def test_invalid_encoding_is_rejected_without_guessing_system_codepage() -> None:
    with pytest.raises(ValueError, match="UNSUPPORTED_ENCODING"):
        decode_text(b"\x80\x81plain", max_bytes=4096)


def test_nul_binary_and_oversize_are_rejected() -> None:
    with pytest.raises(ValueError, match="text_scan_binary_excluded"):
        decode_text(b"alpha\x00beta", max_bytes=4096)
    with pytest.raises(ValueError, match="FILE_TOO_LARGE"):
        decode_text(b"12345", max_bytes=4)
