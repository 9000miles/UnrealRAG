from __future__ import annotations

import base64
import hashlib
from dataclasses import replace

import pytest
from unreal_rag.identity.engine import (
    classify_engine_identity,
    engine_storage_key,
    parse_engine_association,
)


@pytest.mark.parametrize("raw", ["5.8", "5.8.1", "{D50E33B5-47B7-3BA5-37E0-8288F784125E}", "abc-DEF"])
def test_engine_association_is_preserved_exactly(raw: str) -> None:
    assert parse_engine_association(raw) == raw


@pytest.mark.parametrize("raw", ["", None])
def test_missing_engine_association_is_rejected(raw: str | None) -> None:
    with pytest.raises(ValueError):
        parse_engine_association(raw)


def test_engine_storage_key_is_full_lowercase_base32_sha256() -> None:
    key = engine_storage_key("5.8")
    expected = base64.b32encode(hashlib.sha256(b"5.8").digest()).decode("ascii").rstrip("=").lower()
    assert key == expected
    assert len(key) == 52
    assert key == key.lower()
    assert set(key) <= set("abcdefghijklmnopqrstuvwxyz234567")


def test_engine_identity_classification_does_not_change_raw_identity() -> None:
    identity = classify_engine_identity("5.8")
    assert identity.raw_engine_identity == "5.8"
    assert identity.classification == "official_version"
    assert identity.storage_key == engine_storage_key("5.8")
    custom = classify_engine_identity("ABC-DEF")
    assert custom.raw_engine_identity == "ABC-DEF"
    assert custom.classification == "source_or_custom"


def test_official_version_regex_accepts_only_documented_forms() -> None:
    for value in ("5.8", "5.8.1"):
        assert classify_engine_identity(value).classification == "official_version"
    for value in (" 5.8", "5.8 ", "5.8.1.2", "v5.8"):
        assert classify_engine_identity(value).classification == "source_or_custom"


def test_derived_engine_identity_cannot_be_forged_with_dataclass_replace() -> None:
    identity = classify_engine_identity("5.8")
    with pytest.raises(ValueError, match="identity|storage|classification"):
        replace(identity, storage_key="forged")
    with pytest.raises(ValueError, match="identity|storage|classification"):
        replace(identity, classification="source_or_custom")
    with pytest.raises(ValueError, match="identity|storage|classification"):
        replace(identity, raw_engine_identity="5.9")


def test_invalid_engine_identity_is_rejected_without_normalization() -> None:
    with pytest.raises(ValueError):
        classify_engine_identity(None)
