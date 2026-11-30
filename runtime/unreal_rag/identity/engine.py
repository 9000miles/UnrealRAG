from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass

_OFFICIAL_ENGINE_VERSION = re.compile(r"\d+\.\d+(?:\.\d+)?\Z")


@dataclass(frozen=True, slots=True)
class EngineIdentity:
    raw_engine_identity: str
    classification: str
    storage_key: str

    def __post_init__(self) -> None:
        identity = parse_engine_association(self.raw_engine_identity)
        expected_classification = (
            "official_version" if _OFFICIAL_ENGINE_VERSION.fullmatch(identity) else "source_or_custom"
        )
        if self.classification != expected_classification or self.storage_key != engine_storage_key(identity):
            raise ValueError("engine identity classification or storage key mismatch")


def parse_engine_association(raw: str | None) -> str:
    """Validate presence while preserving the exact EngineAssociation value."""
    if not isinstance(raw, str) or not raw:
        raise ValueError("EngineAssociation must be a non-empty string")
    return raw


def classify_engine_identity(raw: str | None) -> EngineIdentity:
    identity = parse_engine_association(raw)
    classification = "official_version" if _OFFICIAL_ENGINE_VERSION.fullmatch(identity) else "source_or_custom"
    return EngineIdentity(identity, classification, engine_storage_key(identity))


def engine_storage_key(raw: str | None) -> str:
    identity = parse_engine_association(raw)
    digest = hashlib.sha256(identity.encode("utf-8")).digest()
    return base64.b32encode(digest).decode("ascii").rstrip("=").lower()
