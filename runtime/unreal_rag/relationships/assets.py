from __future__ import annotations

from collections.abc import Iterable

from unreal_rag.assets.document import AssetDocument
from unreal_rag.contracts.relationship import (
    RelationshipEdge,
    RelationshipEndpoint,
    SourceLocation,
    derive_reverse_edge,
)


def _endpoint(document: AssetDocument, semantic_section: str) -> RelationshipEndpoint:
    return RelationshipEndpoint(
        endpoint_kind="asset",
        source_identity="placeholder",
        canonical_locator={"asset_type": document.asset_type, "object_path": document.object_path, "semantic_section": semantic_section},
        semantic_identity={"asset_identity": document.asset_identity},
    )


def build_asset_relationships(
    *, documents: tuple[AssetDocument, ...], generation_id: str, raw_engine_identity: str,
    source_identity: str, relationship_contract_id: str,
) -> tuple[RelationshipEdge, ...]:
    if not all((generation_id, raw_engine_identity, source_identity, relationship_contract_id)):
        raise ValueError("asset relationship authority fields must be non-empty")
    by_identity: dict[str, AssetDocument] = {}
    for document in documents:
        if document.asset_identity in by_identity:
            raise ValueError("duplicate asset document identity")
        by_identity[document.asset_identity] = document
    proofs = {document.snapshot_proof_sha256 for document in documents}
    if len(proofs) > 1:
        raise ValueError("asset documents must share one complete snapshot proof")
    edges: dict[str, RelationshipEdge] = {}
    for source in documents:
        for dependency in source.dependencies:
            target = by_identity.get(dependency.asset_identity)
            if target is None or target.object_path != dependency.object_path:
                raise ValueError("asset dependency target is missing from the complete snapshot")
            source_endpoint = _endpoint(source, "dependencies")
            target_endpoint = _endpoint(target, "asset")
            source_endpoint = RelationshipEndpoint("asset", source_identity, source_endpoint.to_mapping()["canonical_locator"], source_endpoint.to_mapping()["semantic_identity"])
            target_endpoint = RelationshipEndpoint("asset", source_identity, target_endpoint.to_mapping()["canonical_locator"], target_endpoint.to_mapping()["semantic_identity"])
            location = SourceLocation(
                location_kind="asset", source_identity=source_identity, asset_identity=source.asset_identity,
                object_path=source.object_path, semantic_section="dependencies",
                asset_export_contract_id=source.asset_export_contract_id, capability_id=source.capability_id,
                source_digest=source.source_digest, snapshot_proof_sha256=source.snapshot_proof_sha256,
            )
            edge = RelationshipEdge.create(
                "depends_on", source_endpoint, target_endpoint, location,
                generation_id=generation_id, raw_engine_identity=raw_engine_identity,
                relationship_contract_id=relationship_contract_id,
                asset_export_contract_id=source.asset_export_contract_id,
                capability_id=source.capability_id, source_digest=source.source_digest,
                target_source_digest=target.source_digest,
                target_snapshot_proof_sha256=target.snapshot_proof_sha256,
                target_asset_export_contract_id=target.asset_export_contract_id,
                target_capability_id=target.capability_id,
            )
            edges[edge.edge_id] = edge
    return tuple(sorted(edges.values(), key=lambda edge: edge.edge_id.encode("utf-8")))


class AssetRelationshipStore:
    def __init__(self) -> None:
        self._forward: tuple[RelationshipEdge, ...] = ()

    def replace_complete(
        self, forward_edges: Iterable[RelationshipEdge], *, documents: tuple[AssetDocument, ...],
        snapshot_proof_sha256: str, complete: bool = True,
    ) -> None:
        if complete is not True:
            raise ValueError("asset edge replacement requires a complete snapshot")
        documents_by_id = {document.asset_identity: document for document in documents}
        if len(documents_by_id) != len(documents):
            raise ValueError("complete asset relationship snapshot has duplicate identity")
        if any(document.snapshot_proof_sha256 != snapshot_proof_sha256 for document in documents):
            raise ValueError("asset relationship document proof mismatch")
        candidate = tuple(forward_edges)
        seen: set[str] = set()
        for edge in candidate:
            if edge.direction != "forward" or edge.relation_type != "depends_on" or edge.source_location.location_kind != "asset":
                raise ValueError("asset relationship store accepts forward depends_on edges only")
            if edge.source_location.snapshot_proof_sha256 != snapshot_proof_sha256:
                raise ValueError("asset relationship edge proof mismatch")
            source_id = str(edge.source_endpoint.semantic_identity["asset_identity"])
            target_id = str(edge.target_endpoint.semantic_identity["asset_identity"])
            source = documents_by_id.get(source_id)
            target = documents_by_id.get(target_id)
            if source is None or target is None:
                raise ValueError("asset relationship endpoint missing from complete snapshot")
            source_locator = edge.source_endpoint.canonical_locator
            target_locator = edge.target_endpoint.canonical_locator
            if (
                edge.source_endpoint.endpoint_kind != "asset" or edge.target_endpoint.endpoint_kind != "asset"
                or source_locator != {"asset_type": source.asset_type, "object_path": source.object_path, "semantic_section": "dependencies"}
                or target_locator != {"asset_type": target.asset_type, "object_path": target.object_path, "semantic_section": "asset"}
            ):
                raise ValueError("asset relationship endpoint authority mismatch")
            if (
                edge.source_location.asset_identity != source.asset_identity
                or edge.source_location.object_path != source.object_path
                or edge.source_location.semantic_section != "dependencies"
                or edge.source_location.snapshot_proof_sha256 != source.snapshot_proof_sha256
                or edge.asset_export_contract_id != source.asset_export_contract_id
                or edge.capability_id != source.capability_id
                or edge.source_digest != source.source_digest
                or edge.target_source_digest != target.source_digest
                or edge.target_snapshot_proof_sha256 != target.snapshot_proof_sha256
                or edge.target_asset_export_contract_id != target.asset_export_contract_id
                or edge.target_capability_id != target.capability_id
            ):
                raise ValueError("asset relationship endpoint authority or digest mismatch")
            if edge.edge_id in seen:
                raise ValueError("duplicate asset relationship edge ID")
            seen.add(edge.edge_id)
        self._forward = candidate

    def edges(self) -> tuple[RelationshipEdge, ...]:
        edges: dict[str, RelationshipEdge] = {}
        for forward in self._forward:
            edges[forward.edge_id] = forward
            reverse = derive_reverse_edge(forward)
            if reverse is not None:
                edges[reverse.edge_id] = reverse
        return tuple(sorted(edges.values(), key=lambda edge: (edge.relation_type, edge.edge_id)))
