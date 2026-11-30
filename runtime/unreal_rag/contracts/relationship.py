from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, ClassVar, Mapping

from unreal_rag.contracts.baseline import UnfrozenContractBase
from unreal_rag.contracts.canonical import sha256_hex

_HEX_256 = re.compile(r"[0-9a-f]{64}\Z")


def _closed_mapping(value: object, fields: frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError(f"{label} has missing or unknown fields")
    return value


def _object(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError(f"{label} must be an object")
    return value


def _nonempty(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _canonical_relative_path(value: object, label: str) -> str:
    path = _nonempty(value, label)
    parts = path.split("/")
    if path.startswith("/") or "\\" in path or any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"{label} must be a canonical POSIX relative path")
    return path


@dataclass(frozen=True, slots=True)
class RelationshipEndpoint:
    endpoint_kind: str
    source_identity: str
    canonical_locator: Mapping[str, Any]
    semantic_identity: Mapping[str, Any]
    _locator_json: dict[str, Any] = field(init=False, repr=False, compare=False)
    _semantic_json: dict[str, Any] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.endpoint_kind not in {"text_symbol", "asset"}:
            raise ValueError("invalid endpoint_kind")
        _nonempty(self.source_identity, "source_identity")
        locator = _object(self.canonical_locator, "canonical_locator")
        semantic = _object(self.semantic_identity, "semantic_identity")
        if self.endpoint_kind == "text_symbol":
            _closed_mapping(locator, frozenset({"relative_path", "line_start", "line_end"}), "text locator")
            _closed_mapping(semantic, frozenset({"language", "qualified_name", "signature"}), "text semantic identity")
            _canonical_relative_path(locator["relative_path"], "relative_path")
            for field in ("line_start", "line_end"):
                line = locator[field]
                if not isinstance(line, int) or isinstance(line, bool) or line <= 0:
                    raise ValueError(f"{field} must be a positive integer")
            if locator["line_end"] < locator["line_start"]:
                raise ValueError("line_end must not precede line_start")
        else:
            _closed_mapping(locator, frozenset({"asset_type", "object_path", "semantic_section"}), "asset locator")
            _closed_mapping(semantic, frozenset({"asset_identity"}), "asset semantic identity")
            for field, value in locator.items():
                _nonempty(value, field)
        for value in semantic.values():
            _nonempty(value, "semantic_identity value")
        locator_copy = copy.deepcopy(locator)
        semantic_copy = copy.deepcopy(semantic)
        object.__setattr__(self, "_locator_json", locator_copy)
        object.__setattr__(self, "_semantic_json", semantic_copy)
        object.__setattr__(self, "canonical_locator", MappingProxyType(copy.deepcopy(locator_copy)))
        object.__setattr__(self, "semantic_identity", MappingProxyType(copy.deepcopy(semantic_copy)))

    @property
    def endpoint_key(self) -> str:
        return sha256_hex(self.to_mapping())

    def to_mapping(self) -> dict[str, Any]:
        return {
            "endpoint_kind": self.endpoint_kind,
            "source_identity": self.source_identity,
            "canonical_locator": copy.deepcopy(self._locator_json),
            "semantic_identity": copy.deepcopy(self._semantic_json),
        }

    @classmethod
    def from_mapping(cls, raw: object) -> RelationshipEndpoint:
        value = _closed_mapping(raw, frozenset({"endpoint_kind", "source_identity", "canonical_locator", "semantic_identity"}), "endpoint")
        return cls(**value)


@dataclass(frozen=True, slots=True)
class SourceLocation:
    location_kind: str
    source_identity: str
    relative_path: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    parser_contract_id: str | None = None
    content_sha256: str | None = None
    asset_identity: str | None = None
    object_path: str | None = None
    semantic_section: str | None = None
    asset_export_contract_id: str | None = None
    capability_id: str | None = None
    source_digest: str | None = None
    snapshot_proof_sha256: str | None = None

    def __post_init__(self) -> None:
        _nonempty(self.source_identity, "source_identity")
        required: tuple[str, ...]
        forbidden: tuple[str, ...]
        if self.location_kind == "text":
            required = ("relative_path", "line_start", "line_end", "parser_contract_id", "content_sha256")
            forbidden = ("asset_identity", "object_path", "semantic_section", "asset_export_contract_id", "capability_id", "source_digest", "snapshot_proof_sha256")
        elif self.location_kind == "asset":
            required = ("asset_identity", "object_path", "semantic_section", "asset_export_contract_id", "capability_id", "source_digest", "snapshot_proof_sha256")
            forbidden = ("relative_path", "line_start", "line_end", "parser_contract_id", "content_sha256")
        else:
            raise ValueError("invalid location_kind")
        if any(getattr(self, field) is not None for field in forbidden):
            raise ValueError("source location has fields from the other union branch")
        for field in required:
            value = getattr(self, field)
            if field not in {"line_start", "line_end"}:
                _nonempty(value, field)
        if self.location_kind == "text":
            if not isinstance(self.line_start, int) or isinstance(self.line_start, bool) or self.line_start <= 0 or not isinstance(self.line_end, int) or isinstance(self.line_end, bool) or self.line_end < self.line_start:
                raise ValueError("text source location requires a valid line range")
            if not _HEX_256.fullmatch(self.content_sha256 or ""):
                raise ValueError("content_sha256 must be lowercase SHA-256")
            _canonical_relative_path(self.relative_path, "relative_path")
        elif not _HEX_256.fullmatch(self.source_digest or "") or not _HEX_256.fullmatch(self.snapshot_proof_sha256 or ""):
            raise ValueError("asset digests must be lowercase SHA-256")

    @property
    def source_location_key(self) -> str:
        return sha256_hex(self.to_mapping())

    def to_mapping(self) -> dict[str, Any]:
        if self.location_kind == "text":
            return {"location_kind": "text", "source_identity": self.source_identity, "relative_path": self.relative_path, "line_start": self.line_start, "line_end": self.line_end, "parser_contract_id": self.parser_contract_id, "content_sha256": self.content_sha256}
        return {"location_kind": "asset", "source_identity": self.source_identity, "asset_identity": self.asset_identity, "object_path": self.object_path, "semantic_section": self.semantic_section, "asset_export_contract_id": self.asset_export_contract_id, "capability_id": self.capability_id, "source_digest": self.source_digest, "snapshot_proof_sha256": self.snapshot_proof_sha256}

    @classmethod
    def from_mapping(cls, raw: object) -> SourceLocation:
        if not isinstance(raw, dict):
            raise TypeError("source location must be an object")
        if raw.get("location_kind") == "text":
            allowed = frozenset({"location_kind", "source_identity", "relative_path", "line_start", "line_end", "parser_contract_id", "content_sha256"})
        elif raw.get("location_kind") == "asset":
            allowed = frozenset({"location_kind", "source_identity", "asset_identity", "object_path", "semantic_section", "asset_export_contract_id", "capability_id", "source_digest", "snapshot_proof_sha256"})
        else:
            raise ValueError("invalid location_kind")
        return cls(**_closed_mapping(raw, allowed, "source location"))


RELATION_TYPES = frozenset({"calls", "called_by", "inherits", "overrides", "declared_in", "implemented_in", "references", "depends_on", "referenced_by"})
class RelationshipContract(UnfrozenContractBase):
    """Unfrozen relationship traversal and indexing parameters for Task 4."""

    KIND = "relationship"
    OPTIONS_TEMPLATE: ClassVar[dict[str, Any]] = {
        "relation_types": sorted(RELATION_TYPES),
        "reverse_mapping": {
            "calls": "called_by",
            "depends_on": "referenced_by",
            "references": "referenced_by",
        },
        "max_hops": None,
        "fan_out": None,
        "candidate_budget": None,
    }


_REVERSE_RELATION = {"calls": "called_by", "references": "referenced_by", "depends_on": "referenced_by"}


@dataclass(frozen=True, slots=True)
class RelationshipEdge:
    relation_type: str
    direction: str
    source_endpoint: RelationshipEndpoint
    target_endpoint: RelationshipEndpoint
    source_location: SourceLocation
    generation_id: str
    raw_engine_identity: str
    relationship_contract_id: str
    derived_from_edge_id: str | None
    parser_contract_id: str | None
    asset_export_contract_id: str | None
    capability_id: str | None
    content_sha256: str | None
    source_digest: str | None
    target_source_digest: str | None
    target_snapshot_proof_sha256: str | None
    target_asset_export_contract_id: str | None
    target_capability_id: str | None
    edge_id: str
    _authority_seal: str | None = field(default=None, repr=False, compare=False)
    _forward_authority: RelationshipEdge | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.relation_type not in RELATION_TYPES:
            raise ValueError("invalid relation_type")
        if self.direction not in {"forward", "derived_reverse"}:
            raise ValueError("invalid relationship direction")
        _nonempty(self.generation_id, "generation_id")
        _nonempty(self.raw_engine_identity, "raw_engine_identity")
        _nonempty(self.relationship_contract_id, "relationship_contract_id")
        expected_authority_seal = sha256_hex({
            "edge_id": self.edge_id,
            "generation_id": self.generation_id,
            "raw_engine_identity": self.raw_engine_identity,
            "source_identity": self.source_endpoint.source_identity,
            "relationship_contract_id": self.relationship_contract_id,
        })
        if self._authority_seal != expected_authority_seal:
            raise ValueError("relationship edge authority seal mismatch")
        if self.source_endpoint.source_identity != self.target_endpoint.source_identity or self.source_location.source_identity != self.source_endpoint.source_identity:
            raise ValueError("relationship endpoints and source location must share source_identity")
        if self.direction == "forward" and (self.derived_from_edge_id is not None or self._forward_authority is not None):
            raise ValueError("forward relationship edge forbids derived authority")
        if self.direction == "derived_reverse":
            authority = self._forward_authority
            if not self.derived_from_edge_id or authority is None:
                raise ValueError("derived reverse relationship edge requires forward authority")
            if authority.direction != "forward" or authority.edge_id != self.derived_from_edge_id:
                raise ValueError("derived reverse relationship edge has invalid forward authority")
            if _REVERSE_RELATION.get(authority.relation_type) != self.relation_type:
                raise ValueError("derived reverse relationship mapping mismatch")
            if (self.source_endpoint, self.target_endpoint) != (authority.target_endpoint, authority.source_endpoint):
                raise ValueError("derived reverse relationship endpoints are not swapped")
            inherited = (
                "source_location", "generation_id", "raw_engine_identity", "relationship_contract_id",
                "parser_contract_id", "asset_export_contract_id", "capability_id", "content_sha256", "source_digest",
                "target_source_digest", "target_snapshot_proof_sha256", "target_asset_export_contract_id", "target_capability_id",
            )
            if any(getattr(self, name) != getattr(authority, name) for name in inherited):
                raise ValueError("derived reverse relationship provenance mismatch")
        if self.source_location.location_kind == "text":
            if self.relation_type not in {"calls", "called_by", "inherits", "overrides", "declared_in", "implemented_in", "references", "referenced_by"}:
                raise ValueError("text relationship source kind is incompatible")
            if (self.parser_contract_id, self.content_sha256) != (self.source_location.parser_contract_id, self.source_location.content_sha256):
                raise ValueError("text provenance must match source location")
            if any(value is not None for value in (
                self.asset_export_contract_id, self.capability_id, self.source_digest,
                self.target_source_digest, self.target_snapshot_proof_sha256,
                self.target_asset_export_contract_id, self.target_capability_id,
            )):
                raise ValueError("text edge contains asset provenance")
        else:
            if self.relation_type not in {"depends_on", "referenced_by"}:
                raise ValueError("asset relationship source kind is incompatible")
            if (self.asset_export_contract_id, self.capability_id, self.source_digest) != (self.source_location.asset_export_contract_id, self.source_location.capability_id, self.source_location.source_digest):
                raise ValueError("asset provenance must match source location")
            target_authority = (
                self.target_source_digest, self.target_snapshot_proof_sha256,
                self.target_asset_export_contract_id, self.target_capability_id,
            )
            if any(not isinstance(value, str) or not value for value in target_authority):
                raise ValueError("asset edge requires complete target authority")
            if not _HEX_256.fullmatch(self.target_source_digest or "") or not _HEX_256.fullmatch(self.target_snapshot_proof_sha256 or "") or not _HEX_256.fullmatch(self.target_asset_export_contract_id or ""):
                raise ValueError("asset target digests must be lowercase SHA-256")
        if self.edge_id != self.compute_id():
            raise ValueError("relationship edge identity mismatch")

    def compute_id(self) -> str:
        projection: dict[str, Any] = {
            "relationship_contract_id": self.relationship_contract_id,
            "relation_type": self.relation_type,
            "direction": self.direction,
            "source_endpoint_key": self.source_endpoint.endpoint_key,
            "target_endpoint_key": self.target_endpoint.endpoint_key,
            "source_location_key": self.source_location.source_location_key,
            "derived_from_edge_id_or_null": self.derived_from_edge_id,
        }
        if self.target_source_digest is not None:
            projection["target_authority"] = {
                "source_digest": self.target_source_digest,
                "snapshot_proof_sha256": self.target_snapshot_proof_sha256,
                "asset_export_contract_id": self.target_asset_export_contract_id,
                "capability_id": self.target_capability_id,
            }
        return sha256_hex(projection)

    def to_mapping(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "edge_id": self.edge_id,
            "relation_type": self.relation_type,
            "direction": self.direction,
            "source_endpoint": self.source_endpoint.to_mapping(),
            "target_endpoint": self.target_endpoint.to_mapping(),
            "source_endpoint_key": self.source_endpoint.endpoint_key,
            "target_endpoint_key": self.target_endpoint.endpoint_key,
            "source_location": self.source_location.to_mapping(),
            "generation_id": self.generation_id,
            "source_identity": self.source_endpoint.source_identity,
            "raw_engine_identity": self.raw_engine_identity,
            "relationship_contract_id": self.relationship_contract_id,
        }
        for field in (
            "parser_contract_id", "asset_export_contract_id", "capability_id", "content_sha256", "source_digest",
            "target_source_digest", "target_snapshot_proof_sha256", "target_asset_export_contract_id", "target_capability_id",
            "derived_from_edge_id",
        ):
            value = getattr(self, field)
            if value is not None:
                result[field] = value
        return result

    @classmethod
    def create(cls, relation_type: str, source_endpoint: RelationshipEndpoint, target_endpoint: RelationshipEndpoint, source_location: SourceLocation, *, generation_id: str, raw_engine_identity: str, relationship_contract_id: str, direction: str = "forward", derived_from_edge_id: str | None = None, parser_contract_id: str | None = None, asset_export_contract_id: str | None = None, capability_id: str | None = None, content_sha256: str | None = None, source_digest: str | None = None, target_source_digest: str | None = None, target_snapshot_proof_sha256: str | None = None, target_asset_export_contract_id: str | None = None, target_capability_id: str | None = None) -> RelationshipEdge:
        if relation_type not in RELATION_TYPES:
            raise ValueError("invalid relation_type")
        _nonempty(generation_id, "generation_id")
        _nonempty(relationship_contract_id, "relationship_contract_id")
        if source_endpoint.source_identity != target_endpoint.source_identity or source_location.source_identity != source_endpoint.source_identity:
            raise ValueError("relationship endpoints and source location must share source_identity")
        if direction != "forward" or derived_from_edge_id is not None:
            raise ValueError("edges can only be created as forward without derived_from_edge_id")
        if source_location.location_kind == "text":
            if relation_type not in {"calls", "inherits", "overrides", "declared_in", "implemented_in", "references"} or source_endpoint.endpoint_kind != "text_symbol" or target_endpoint.endpoint_kind != "text_symbol":
                raise ValueError("text relationship source kind and endpoints are incompatible")
            if any(value is not None for value in (
                asset_export_contract_id, capability_id, source_digest,
                target_source_digest, target_snapshot_proof_sha256,
                target_asset_export_contract_id, target_capability_id,
            )):
                raise ValueError("text edge contains asset provenance")
            if parser_contract_id != source_location.parser_contract_id or content_sha256 != source_location.content_sha256:
                raise ValueError("text provenance must match source location")
        else:
            if relation_type != "depends_on" or source_endpoint.endpoint_kind != "asset" or target_endpoint.endpoint_kind != "asset":
                raise ValueError("asset source can only emit depends_on between asset endpoints")
            if parser_contract_id is not None or content_sha256 is not None:
                raise ValueError("asset edge contains text provenance")
            if (asset_export_contract_id, capability_id, source_digest) != (source_location.asset_export_contract_id, source_location.capability_id, source_location.source_digest):
                raise ValueError("asset provenance must match source location")
            target_authority = (
                target_source_digest, target_snapshot_proof_sha256,
                target_asset_export_contract_id, target_capability_id,
            )
            if any(not isinstance(value, str) or not value for value in target_authority):
                raise ValueError("asset edge requires complete target authority")
            if not _HEX_256.fullmatch(target_source_digest or "") or not _HEX_256.fullmatch(target_snapshot_proof_sha256 or "") or not _HEX_256.fullmatch(target_asset_export_contract_id or ""):
                raise ValueError("asset target digests must be lowercase SHA-256")
        projection: dict[str, Any] = {"relationship_contract_id": relationship_contract_id, "relation_type": relation_type, "direction": direction, "source_endpoint_key": source_endpoint.endpoint_key, "target_endpoint_key": target_endpoint.endpoint_key, "source_location_key": source_location.source_location_key, "derived_from_edge_id_or_null": None}
        if target_source_digest is not None:
            projection["target_authority"] = {
                "source_digest": target_source_digest,
                "snapshot_proof_sha256": target_snapshot_proof_sha256,
                "asset_export_contract_id": target_asset_export_contract_id,
                "capability_id": target_capability_id,
            }
        edge_id = sha256_hex(projection)
        authority_seal = sha256_hex({
            "edge_id": edge_id,
            "generation_id": generation_id,
            "raw_engine_identity": raw_engine_identity,
            "source_identity": source_endpoint.source_identity,
            "relationship_contract_id": relationship_contract_id,
        })
        return cls(
            relation_type, direction, source_endpoint, target_endpoint, source_location,
            generation_id, raw_engine_identity, relationship_contract_id, None,
            parser_contract_id, asset_export_contract_id, capability_id, content_sha256,
            source_digest, target_source_digest, target_snapshot_proof_sha256,
            target_asset_export_contract_id, target_capability_id, edge_id, authority_seal,
        )


def derive_reverse_edge(edge: RelationshipEdge) -> RelationshipEdge | None:
    if edge.direction != "forward" or edge.derived_from_edge_id is not None:
        raise ValueError("cannot derive a reverse edge from a derived edge")
    relation = _REVERSE_RELATION.get(edge.relation_type)
    if relation is None:
        return None
    projection: dict[str, Any] = {"relationship_contract_id": edge.relationship_contract_id, "relation_type": relation, "direction": "derived_reverse", "source_endpoint_key": edge.target_endpoint.endpoint_key, "target_endpoint_key": edge.source_endpoint.endpoint_key, "source_location_key": edge.source_location.source_location_key, "derived_from_edge_id_or_null": edge.edge_id}
    if edge.target_source_digest is not None:
        projection["target_authority"] = {
            "source_digest": edge.target_source_digest,
            "snapshot_proof_sha256": edge.target_snapshot_proof_sha256,
            "asset_export_contract_id": edge.target_asset_export_contract_id,
            "capability_id": edge.target_capability_id,
        }
    edge_id = sha256_hex(projection)
    authority_seal = sha256_hex({
        "edge_id": edge_id,
        "generation_id": edge.generation_id,
        "raw_engine_identity": edge.raw_engine_identity,
        "source_identity": edge.target_endpoint.source_identity,
        "relationship_contract_id": edge.relationship_contract_id,
    })
    return RelationshipEdge(
        relation, "derived_reverse", edge.target_endpoint, edge.source_endpoint,
        edge.source_location, edge.generation_id, edge.raw_engine_identity,
        edge.relationship_contract_id, edge.edge_id, edge.parser_contract_id,
        edge.asset_export_contract_id, edge.capability_id, edge.content_sha256,
        edge.source_digest, edge.target_source_digest, edge.target_snapshot_proof_sha256,
        edge.target_asset_export_contract_id, edge.target_capability_id,
        edge_id, authority_seal, edge,
    )


@dataclass(frozen=True, slots=True)
class RelationshipPath:
    relationship_contract_id: str
    start_endpoint_key: str
    end_endpoint_key: str
    generation_id: str
    source_identity: str
    raw_engine_identity: str
    edges: tuple[RelationshipEdge, ...]
    hop_count: int
    truncated: bool
    path_id: str

    def __post_init__(self) -> None:
        if not self.edges or self.hop_count != len(self.edges):
            raise ValueError("relationship path hop_count mismatch")
        if self.start_endpoint_key != self.edges[0].source_endpoint.endpoint_key or self.end_endpoint_key != self.edges[-1].target_endpoint.endpoint_key:
            raise ValueError("relationship path endpoints mismatch")
        for edge in self.edges:
            if edge.edge_id != edge.compute_id():
                raise ValueError("relationship edge identity mismatch")
            if edge.relationship_contract_id != self.relationship_contract_id or edge.generation_id != self.generation_id or edge.source_endpoint.source_identity != self.source_identity or edge.raw_engine_identity != self.raw_engine_identity:
                raise ValueError("relationship path authority mismatch")
        if self.path_id != self.compute_id():
            raise ValueError("relationship path identity mismatch")

    def compute_id(self) -> str:
        return sha256_hex({"relationship_contract_id": self.relationship_contract_id, "edge_ids": [edge.edge_id for edge in self.edges]})

    def to_mapping(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "path_id": self.path_id,
            "relationship_contract_id": self.relationship_contract_id,
            "start_endpoint_key": self.start_endpoint_key,
            "end_endpoint_key": self.end_endpoint_key,
            "edges": [edge.to_mapping() for edge in self.edges],
            "hop_count": self.hop_count,
            "generation_id": self.generation_id,
            "source_identity": self.source_identity,
            "raw_engine_identity": self.raw_engine_identity,
        }
        if self.truncated:
            result["truncated"] = True
        return result

    @classmethod
    def from_edges(cls, edges: list[RelationshipEdge], *, relationship_contract_id: str) -> RelationshipPath:
        if not edges:
            raise ValueError("relationship path requires edges")
        first = edges[0]
        visited = {first.source_endpoint.endpoint_key}
        previous = first.source_endpoint
        for edge in edges:
            if edge.relationship_contract_id != relationship_contract_id or edge.generation_id != first.generation_id or edge.raw_engine_identity != first.raw_engine_identity:
                raise ValueError("relationship path contract, generation, or engine identity mismatch")
            if edge.source_endpoint.source_identity != first.source_endpoint.source_identity:
                raise ValueError("relationship path source identity mismatch")
            if edge.source_endpoint.endpoint_key != previous.endpoint_key:
                raise ValueError("relationship path edges are not continuous")
            key = edge.target_endpoint.endpoint_key
            if key in visited:
                raise ValueError("relationship path repeats endpoint")
            visited.add(key)
            previous = edge.target_endpoint
        edge_ids = [edge.edge_id for edge in edges]
        path_id = sha256_hex({"relationship_contract_id": relationship_contract_id, "edge_ids": edge_ids})
        return cls(
            relationship_contract_id,
            first.source_endpoint.endpoint_key,
            edges[-1].target_endpoint.endpoint_key,
            first.generation_id,
            first.source_endpoint.source_identity,
            first.raw_engine_identity,
            tuple(edges),
            len(edges),
            False,
            path_id,
        )


def stable_path_sort_key(path: RelationshipPath) -> tuple[int, tuple[bytes, ...]]:
    return path.hop_count, tuple(edge.edge_id.encode("utf-8") for edge in path.edges)
