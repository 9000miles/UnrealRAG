from __future__ import annotations

import hashlib
import math


def canonical_json_bytes(value: object) -> bytes:
    """Serialize a JSON value using the RFC 8785 JSON Canonicalization Scheme."""
    return _serialize(value).encode("utf-8")


def sha256_hex(value: object) -> str:
    """Return the lowercase SHA-256 hex digest of canonical UTF-8 JSON."""
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _serialize(value: object) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, int):
        try:
            binary64 = float(value)
        except OverflowError as error:
            raise ValueError("integer cannot be represented as binary64") from error
        if not math.isfinite(binary64) or int(binary64) != value:
            raise ValueError("integer cannot be represented as binary64")
        return _serialize_float(binary64)
    if isinstance(value, float):
        return _serialize_float(value)
    if isinstance(value, list):
        return "[" + ",".join(_serialize(item) for item in value) + "]"
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise TypeError("JSON object keys must be strings")
        for key in value:
            _validate_string(key)
        ordered = sorted(value.items(), key=lambda item: item[0].encode("utf-16-be"))
        return "{" + ",".join(f"{_quote(key)}:{_serialize(item)}" for key, item in ordered) + "}"
    raise TypeError(f"unsupported JSON value: {type(value).__name__}")


def _quote(value: str) -> str:
    _validate_string(value)
    pieces = ['"']
    for character in value:
        codepoint = ord(character)
        if character == '"':
            pieces.append('\\"')
        elif character == "\\":
            pieces.append("\\\\")
        elif character == "\b":
            pieces.append("\\b")
        elif character == "\t":
            pieces.append("\\t")
        elif character == "\n":
            pieces.append("\\n")
        elif character == "\f":
            pieces.append("\\f")
        elif character == "\r":
            pieces.append("\\r")
        elif codepoint <= 0x1F:
            pieces.append(f"\\u{codepoint:04x}")
        else:
            pieces.append(character)
    pieces.append('"')
    return "".join(pieces)


def _validate_string(value: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise ValueError("RFC 8785 strings cannot contain lone surrogates")


def _serialize_float(value: float) -> str:
    if not math.isfinite(value):
        raise ValueError("RFC 8785 numbers must be finite")
    if value == 0:
        return "0"

    raw = repr(value).lower()
    if "e" not in raw:
        return raw.removesuffix(".0")

    mantissa, exponent_text = raw.split("e", 1)
    exponent = int(exponent_text)
    digits = mantissa.replace(".", "").lstrip("-")
    negative = mantissa.startswith("-")
    decimal_position = (1 if "." in mantissa else len(digits)) + exponent

    if -7 < exponent < 21:
        if decimal_position <= 0:
            result = "0." + "0" * (-decimal_position) + digits
        elif decimal_position >= len(digits):
            result = digits + "0" * (decimal_position - len(digits))
        else:
            result = digits[:decimal_position] + "." + digits[decimal_position:]
        return "-" + result if negative else result

    normalized_mantissa = mantissa.removesuffix(".0")
    sign = "+" if exponent >= 0 else "-"
    return f"{normalized_mantissa}e{sign}{abs(exponent)}"
