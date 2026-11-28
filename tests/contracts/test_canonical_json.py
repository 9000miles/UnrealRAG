from __future__ import annotations

import hashlib

import pytest
from unreal_rag.contracts.canonical import canonical_json_bytes, sha256_hex


def test_rfc8785_serializes_reference_values_to_utf8() -> None:
    value = {
        "literals": [None, True, False],
        "numbers": [333333333.33333329, 1e30, 4.50, 2e-3, 1e-27],
        "string": "€$\u000f\nA'B\"\\\"/",
    }

    assert canonical_json_bytes(value) == (
        b'{"literals":[null,true,false],'
        b'"numbers":[333333333.3333333,1e+30,4.5,0.002,1e-27],'
        b'"string":"\xe2\x82\xac$\\u000f\\nA\'B\\\"\\\\\\\"/"}'
    )


def test_rfc8785_sorts_object_keys_by_utf16_code_units() -> None:
    assert canonical_json_bytes({"\ufffd": 1, "\U0001f600": 2}) == (
        b'{"\xf0\x9f\x98\x80":2,"\xef\xbf\xbd":1}'
    )


def test_rfc8785_uses_ecmascript_decimal_boundaries() -> None:
    assert canonical_json_bytes([1e-6, 1e-7, 1e20, 1e21]) == (
        b"[0.000001,1e-7,100000000000000000000,1e+21]"
    )


def test_rfc8785_serializes_safe_integers_as_ecmascript_numbers() -> None:
    assert canonical_json_bytes([10**21, -(10**21), 2**53 - 1]) == (
        b"[1e+21,-1e+21,9007199254740991]"
    )


@pytest.mark.parametrize("value", [2**53 + 1, -(2**53 + 1), 10**400])
def test_rfc8785_rejects_integers_not_exactly_representable_as_binary64(value: int) -> None:
    with pytest.raises(ValueError, match="binary64"):
        canonical_json_bytes(value)


def test_rfc8785_serializes_appendix_b_numeric_edges() -> None:
    assert canonical_json_bytes(
        [-0.0, 5e-324, 1.7976931348623157e308, 9007199254740992.0, 2.2250738585072014e-308]
    ) == (
        b"[0,5e-324,1.7976931348623157e+308,9007199254740992,2.2250738585072014e-308]"
    )


def test_rfc8785_rejects_lone_surrogates() -> None:
    with pytest.raises(ValueError, match="surrogate"):
        canonical_json_bytes("\ud800")


def test_rfc8785_rejects_lone_surrogate_object_keys_with_same_error() -> None:
    with pytest.raises(ValueError, match="RFC 8785 strings cannot contain lone surrogates"):
        canonical_json_bytes({"\ud800": "value"})


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_rfc8785_rejects_non_finite_numbers(value: float) -> None:
    with pytest.raises(ValueError, match="finite"):
        canonical_json_bytes(value)


def test_sha256_is_lowercase_hex_of_canonical_utf8() -> None:
    value = {"message": "你好", "schema_version": 1}
    expected = hashlib.sha256(
        b'{"message":"\xe4\xbd\xa0\xe5\xa5\xbd","schema_version":1}'
    ).hexdigest()

    digest = sha256_hex(value)

    assert digest == expected
    assert len(digest) == 64
    assert digest == digest.lower()
