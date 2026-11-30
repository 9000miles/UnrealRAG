from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any

from unreal_rag.assets.document import AssetDocument, _freeze_json, _thaw_json
from unreal_rag.contracts.canonical import canonical_json_bytes, sha256_hex

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class AssetChunk:
    asset_identity: str
    asset_type: str
    semantic_section: str
    asset_export_contract_id: str
    chunker_contract_id: str
    content: Any
    source_digest: str
    chunk_identity: str
    _content_json: Any = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        for name in ("asset_identity", "asset_type", "semantic_section"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name):
                raise ValueError(f"{name} must be non-empty")
        for name in ("asset_export_contract_id", "chunker_contract_id", "source_digest", "chunk_identity"):
            if not _SHA256.fullmatch(getattr(self, name)):
                raise ValueError(f"{name} must be a lowercase SHA-256 digest")
        content_json = _thaw_json(self.content)
        canonical_json_bytes(content_json)
        object.__setattr__(self, "_content_json", content_json)
        object.__setattr__(self, "content", _freeze_json(copy.deepcopy(content_json)))
        expected = self.identity_for(
            asset_identity=self.asset_identity,
            asset_type=self.asset_type,
            semantic_section=self.semantic_section,
            asset_export_contract_id=self.asset_export_contract_id,
            chunker_contract_id=self.chunker_contract_id,
        )
        if self.chunk_identity != expected:
            raise ValueError("chunk_identity mismatch")

    @staticmethod
    def identity_for(*, asset_identity: str, asset_type: str, semantic_section: str, asset_export_contract_id: str, chunker_contract_id: str) -> str:
        return sha256_hex({
            "asset_identity": asset_identity,
            "asset_type": asset_type,
            "semantic_section": semantic_section,
            "asset_export_contract_id": asset_export_contract_id,
            "chunker_contract_id": chunker_contract_id,
        })

    def requires_reembedding(self, other: AssetChunk) -> bool:
        return self.chunk_identity != other.chunk_identity or self.source_digest != other.source_digest


def chunk_asset_document(document: AssetDocument, *, chunker_contract_id: str) -> tuple[AssetChunk, ...]:
    if not _SHA256.fullmatch(chunker_contract_id):
        raise ValueError("chunker_contract_id must be a lowercase SHA-256 digest")
    chunks: list[AssetChunk] = []
    for section in sorted(document.semantic_sections, key=lambda value: value.encode("utf-8")):
        chunks.append(AssetChunk(
            asset_identity=document.asset_identity,
            asset_type=document.asset_type,
            semantic_section=section,
            asset_export_contract_id=document.asset_export_contract_id,
            chunker_contract_id=chunker_contract_id,
            content=_thaw_json(document.semantic_sections[section]),
            source_digest=document.source_digest,
            chunk_identity=AssetChunk.identity_for(
                asset_identity=document.asset_identity,
                asset_type=document.asset_type,
                semantic_section=section,
                asset_export_contract_id=document.asset_export_contract_id,
                chunker_contract_id=chunker_contract_id,
            ),
        ))
    return tuple(chunks)
