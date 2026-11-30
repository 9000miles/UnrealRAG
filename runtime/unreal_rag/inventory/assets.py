from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from unreal_rag.assets.document import AssetDocument
from unreal_rag.uemcp.digests import dependency_digest

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class AssetInventoryRecord:
    asset_identity: str
    asset_type: str
    object_path: str
    package_path: str
    class_path: str
    source_digest: str
    dependency_digest: str
    editor_state: str
    asset_export_contract_id: str
    last_snapshot_proof_sha256: str
    last_generation: str
    freshness: str
    diagnostics: tuple[str, ...]

    def __post_init__(self) -> None:
        for name in ("asset_identity", "asset_type", "object_path", "package_path", "class_path", "asset_export_contract_id", "last_generation", "freshness"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name):
                raise ValueError(f"{name} must be non-empty")
        if self.editor_state != "saved":
            raise ValueError("asset inventory accepts only saved documents")
        for name in ("source_digest", "dependency_digest", "last_snapshot_proof_sha256"):
            if not _SHA256.fullmatch(getattr(self, name)):
                raise ValueError(f"{name} must be a lowercase SHA-256 digest")

    @classmethod
    def from_document(cls, document: AssetDocument, *, generation_id: str, freshness: str) -> AssetInventoryRecord:
        return cls(
            asset_identity=document.asset_identity,
            asset_type=document.asset_type,
            object_path=document.object_path,
            package_path=document.package_path,
            class_path=document.class_path,
            source_digest=document.source_digest,
            dependency_digest=dependency_digest({
                "asset_identity": document.asset_identity,
                "dependencies": [ref.to_mapping() for ref in document.dependencies],
                "referencers": [ref.to_mapping() for ref in document.referencers],
            }),
            editor_state=document.editor_state,
            asset_export_contract_id=document.asset_export_contract_id,
            last_snapshot_proof_sha256=document.snapshot_proof_sha256,
            last_generation=generation_id,
            freshness=freshness,
            diagnostics=document.diagnostics,
        )


@dataclass(frozen=True, slots=True)
class CompleteAssetSnapshot:
    documents: tuple[AssetDocument, ...]
    snapshot_proof_sha256: str
    generation_id: str
    complete: bool

    def __post_init__(self) -> None:
        if not _SHA256.fullmatch(self.snapshot_proof_sha256):
            raise ValueError("snapshot proof must be a lowercase SHA-256 digest")
        if not self.generation_id:
            raise ValueError("generation_id must be non-empty")


class AssetInventory:
    def __init__(self, records: Iterable[AssetInventoryRecord] = ()) -> None:
        self._records = self._validated(records)

    @staticmethod
    def _validated(records: Iterable[AssetInventoryRecord]) -> dict[str, AssetInventoryRecord]:
        result: dict[str, AssetInventoryRecord] = {}
        for record in records:
            if record.asset_identity in result:
                raise ValueError("duplicate asset inventory identity")
            result[record.asset_identity] = record
        return result

    def records(self) -> tuple[AssetInventoryRecord, ...]:
        return tuple(self._records[key] for key in sorted(self._records, key=lambda value: value.encode("utf-8")))

    def replace_complete(self, snapshot: CompleteAssetSnapshot) -> None:
        if snapshot.complete is not True:
            raise ValueError("asset inventory replacement requires a complete snapshot")
        documents = snapshot.documents
        if any(document.snapshot_proof_sha256 != snapshot.snapshot_proof_sha256 for document in documents):
            raise ValueError("asset document proof does not match complete snapshot")
        identities = [document.asset_identity for document in documents]
        if len(identities) != len(set(identities)):
            raise ValueError("complete snapshot contains duplicate asset identity")
        candidate = self._validated(
            AssetInventoryRecord.from_document(document, generation_id=snapshot.generation_id, freshness="complete")
            for document in documents
        )
        self._records = candidate
