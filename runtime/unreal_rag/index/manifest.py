from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from unreal_rag.contracts.canonical import canonical_json_bytes, sha256_hex

if TYPE_CHECKING:
    from unreal_rag.index.generation import GenerationLayout

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_PARTICIPATIONS = frozenset({"rebuild", "carry_forward", "canonical_empty"})
_COMPONENTS = frozenset({"lexical", "vector", "relationships", "inventory"})
_FRESHNESS = frozenset({"fresh", "stale", "unknown", "unavailable"})
_COMPLETENESS = frozenset({"complete", "partial", "unsupported"})


def _digest(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise ValueError(f"{field_name} must be a lowercase SHA-256 digest")
    return value


def canonical_empty_logical_sha256(component_kind: str, schema_version: int, contract_ids: tuple[str, ...]) -> str:
    if component_kind not in _COMPONENTS or isinstance(schema_version, bool) or schema_version <= 0:
        raise ValueError("invalid canonical-empty component authority")
    return sha256_hex({
        "component_kind": component_kind,
        "schema_version": schema_version,
        "contract_ids": list(contract_ids),
        "records": [],
    })


@dataclass(frozen=True, slots=True)
class ComponentManifest:
    physical_sha256: str
    logical_sha256: str
    schema_version: int
    logical_count: int

    def __post_init__(self) -> None:
        _digest(self.physical_sha256, "component physical_sha256")
        _digest(self.logical_sha256, "component logical_sha256")
        if isinstance(self.schema_version, bool) or not isinstance(self.schema_version, int) or self.schema_version <= 0:
            raise ValueError("component schema_version must be a positive integer")
        if isinstance(self.logical_count, bool) or not isinstance(self.logical_count, int) or self.logical_count < 0:
            raise ValueError("component logical_count must be a non-negative integer")

    @classmethod
    def from_mapping(cls, raw: object) -> ComponentManifest:
        if not isinstance(raw, dict) or set(raw) != {
            "physical_sha256", "logical_sha256", "schema_version", "logical_count"
        }:
            raise ValueError("component manifest must be a closed object")
        return cls(
            physical_sha256=raw["physical_sha256"],
            logical_sha256=raw["logical_sha256"],
            schema_version=raw["schema_version"],
            logical_count=raw["logical_count"],
        )

    def to_mapping(self) -> dict[str, object]:
        return {
            "physical_sha256": self.physical_sha256,
            "logical_sha256": self.logical_sha256,
            "schema_version": self.schema_version,
            "logical_count": self.logical_count,
        }


@dataclass(frozen=True, slots=True)
class LayerManifest:
    participation: str
    source_generation: str | None
    source_manifest_sha256: str | None
    source_component_sha256: Mapping[str, str] | None
    candidate_components: Mapping[str, ComponentManifest]
    inventory_schema_version: int
    document_count: int
    vector_count: int
    forward_edge_count: int
    reverse_edge_count: int
    relationship_contract_id: str
    contract_ids: tuple[str, ...]
    config_sha256: str
    freshness: str
    completeness: str
    indexed_epoch: int
    observed_epoch: int
    clone_algorithm: str
    migration_algorithm: str
    asset_export_contract_id: str | None = None
    asset_snapshot_proof_sha256: str | None = None
    _source_copy: dict[str, str] | None = field(init=False, repr=False, compare=False)
    _candidate_copy: dict[str, ComponentManifest] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.participation not in _PARTICIPATIONS:
            raise ValueError("invalid layer participation")
        if set(self.candidate_components) != _COMPONENTS:
            raise ValueError("candidate components must be closed and complete")
        candidate = copy.deepcopy(dict(self.candidate_components))
        if any(not isinstance(value, ComponentManifest) for value in candidate.values()):
            raise TypeError("candidate component manifest has invalid type")
        source = None if self.source_component_sha256 is None else copy.deepcopy(dict(self.source_component_sha256))
        if self.participation == "carry_forward":
            if not self.source_generation or self.source_manifest_sha256 is None or source is None or set(source) != _COMPONENTS:
                raise ValueError("carry_forward requires complete source provenance")
            _digest(self.source_manifest_sha256, "source manifest sha256")
            for name, digest in source.items():
                _digest(digest, f"source {name} sha256")
        elif self.source_generation is not None or self.source_manifest_sha256 is not None or source is not None:
            raise ValueError(f"{self.participation} forbids source provenance")
        for name in (
            "inventory_schema_version", "document_count", "vector_count", "forward_edge_count",
            "reverse_edge_count", "indexed_epoch", "observed_epoch",
        ):
            value = getattr(self, name)
            minimum = 1 if name == "inventory_schema_version" else 0
            if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
                raise ValueError(f"{name} has invalid value")
        _digest(self.relationship_contract_id, "relationship_contract_id")
        _digest(self.config_sha256, "config_sha256")
        if not self.contract_ids or tuple(sorted(set(self.contract_ids), key=str.encode)) != self.contract_ids:
            raise ValueError("contract_ids must be sorted and unique")
        for contract_id in self.contract_ids:
            _digest(contract_id, "contract_id")
        expected_counts = {
            "lexical": self.document_count,
            "vector": self.vector_count,
            "relationships": self.forward_edge_count + self.reverse_edge_count,
            "inventory": self.document_count,
        }
        if any(candidate[name].logical_count != count for name, count in expected_counts.items()):
            raise ValueError("component count does not match layer logical counts")
        if self.freshness not in _FRESHNESS or self.completeness not in _COMPLETENESS:
            raise ValueError("invalid layer freshness or completeness")
        if self.indexed_epoch > self.observed_epoch:
            raise ValueError("indexed epoch must not exceed observed epoch")
        if not all((self.clone_algorithm, self.migration_algorithm)):
            raise ValueError("layer algorithms must be non-empty")
        if self.participation == "canonical_empty":
            counts = (self.document_count, self.vector_count, self.forward_edge_count, self.reverse_edge_count)
            if any(counts) or any(component.logical_count for component in candidate.values()):
                raise ValueError("canonical_empty requires zero logical counts")
            for name, component in candidate.items():
                expected = canonical_empty_logical_sha256(name, component.schema_version, self.contract_ids)
                if component.logical_sha256 != expected:
                    raise ValueError("canonical_empty requires versioned empty logical digests")
        if self.asset_export_contract_id is not None:
            _digest(self.asset_export_contract_id, "asset_export_contract_id")
        if self.asset_snapshot_proof_sha256 is not None:
            _digest(self.asset_snapshot_proof_sha256, "asset_snapshot_proof_sha256")
        object.__setattr__(self, "_source_copy", source)
        object.__setattr__(self, "_candidate_copy", candidate)
        object.__setattr__(self, "source_component_sha256", None if source is None else MappingProxyType(copy.deepcopy(source)))
        object.__setattr__(self, "candidate_components", MappingProxyType(copy.deepcopy(candidate)))

    @classmethod
    def from_mapping(cls, raw: object) -> LayerManifest:
        if not isinstance(raw, dict):
            raise ValueError("layer manifest must be an object")
        expected = {
            "participation", "participated", "source_generation", "source_manifest_sha256",
            "source_component_sha256", "candidate_components", "inventory_schema_version",
            "logical_counts", "relationship_contract_id", "contract_ids", "config_sha256",
            "freshness", "completeness", "indexed_epoch", "observed_epoch",
            "asset_export_contract_id", "asset_snapshot_proof_sha256", "clone_algorithm",
            "migration_algorithm",
        }
        if set(raw) != expected or raw["participated"] is not (raw["participation"] == "rebuild"):
            raise ValueError("layer manifest must be closed and internally consistent")
        components = raw["candidate_components"]
        counts = raw["logical_counts"]
        contracts = raw["contract_ids"]
        source_components = raw["source_component_sha256"]
        if not isinstance(components, dict) or not isinstance(counts, dict) or set(counts) != {
            "documents", "vectors", "forward_edges", "reverse_edges"
        } or not isinstance(contracts, list):
            raise ValueError("layer manifest nested fields are invalid")
        if source_components is not None and not isinstance(source_components, dict):
            raise ValueError("source component provenance is invalid")
        return cls(
            participation=raw["participation"],
            source_generation=raw["source_generation"],
            source_manifest_sha256=raw["source_manifest_sha256"],
            source_component_sha256=source_components,
            candidate_components={name: ComponentManifest.from_mapping(value) for name, value in components.items()},
            inventory_schema_version=raw["inventory_schema_version"],
            document_count=counts["documents"], vector_count=counts["vectors"],
            forward_edge_count=counts["forward_edges"], reverse_edge_count=counts["reverse_edges"],
            relationship_contract_id=raw["relationship_contract_id"],
            contract_ids=tuple(contracts), config_sha256=raw["config_sha256"],
            freshness=raw["freshness"], completeness=raw["completeness"],
            indexed_epoch=raw["indexed_epoch"], observed_epoch=raw["observed_epoch"],
            clone_algorithm=raw["clone_algorithm"], migration_algorithm=raw["migration_algorithm"],
            asset_export_contract_id=raw["asset_export_contract_id"],
            asset_snapshot_proof_sha256=raw["asset_snapshot_proof_sha256"],
        )

    def to_mapping(self) -> dict[str, object]:
        return {
            "participation": self.participation,
            "participated": self.participation == "rebuild",
            "source_generation": self.source_generation,
            "source_manifest_sha256": self.source_manifest_sha256,
            "source_component_sha256": copy.deepcopy(self._source_copy),
            "candidate_components": {
                name: self._candidate_copy[name].to_mapping() for name in sorted(self._candidate_copy, key=str.encode)
            },
            "inventory_schema_version": self.inventory_schema_version,
            "logical_counts": {
                "documents": self.document_count, "vectors": self.vector_count,
                "forward_edges": self.forward_edge_count, "reverse_edges": self.reverse_edge_count,
            },
            "relationship_contract_id": self.relationship_contract_id,
            "contract_ids": list(self.contract_ids),
            "config_sha256": self.config_sha256,
            "freshness": self.freshness,
            "completeness": self.completeness,
            "indexed_epoch": self.indexed_epoch,
            "observed_epoch": self.observed_epoch,
            "asset_export_contract_id": self.asset_export_contract_id,
            "asset_snapshot_proof_sha256": self.asset_snapshot_proof_sha256,
            "clone_algorithm": self.clone_algorithm,
            "migration_algorithm": self.migration_algorithm,
        }


@dataclass(frozen=True, slots=True)
class GenerationManifest:
    generation_id: str
    project_identity: str
    raw_engine_identity: str
    scope: str
    baseline_generation: str | None
    baseline_manifest_sha256: str | None
    owner_epoch: int
    text: LayerManifest
    assets: LayerManifest

    @classmethod
    def create(cls, **values: Any) -> GenerationManifest:
        manifest = cls(**values)
        manifest._validate()
        return manifest

    @classmethod
    def from_mapping(cls, raw: object) -> GenerationManifest:
        if not isinstance(raw, dict) or set(raw) != {
            "schema_version", "generation_id", "project_identity", "raw_engine_identity", "scope",
            "baseline_generation", "baseline_manifest_sha256", "owner_epoch", "layers",
        } or raw["schema_version"] != 1:
            raise ValueError("generation manifest must be a closed schema_version 1 object")
        layers = raw["layers"]
        if not isinstance(layers, dict) or set(layers) != {"text", "assets"}:
            raise ValueError("generation manifest layers must be closed")
        return cls.create(
            generation_id=raw["generation_id"], project_identity=raw["project_identity"],
            raw_engine_identity=raw["raw_engine_identity"], scope=raw["scope"],
            baseline_generation=raw["baseline_generation"],
            baseline_manifest_sha256=raw["baseline_manifest_sha256"], owner_epoch=raw["owner_epoch"],
            text=LayerManifest.from_mapping(layers["text"]), assets=LayerManifest.from_mapping(layers["assets"]),
        )

    @classmethod
    def from_bytes(cls, data: bytes) -> GenerationManifest:
        if not data or data.endswith(b"\n\n") or b"\r" in data:
            raise ValueError("manifest bytes must have at most one final LF")
        payload = data[:-1] if data.endswith(b"\n") else data
        try:
            text = payload.decode("utf-8", errors="strict")
            raw = json.loads(
                text,
                object_pairs_hook=_closed_json_object,
                parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"invalid JSON constant: {value}")),
            )
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("manifest must be strict UTF-8 JSON") from exc
        if canonical_json_bytes(raw) != payload:
            raise ValueError("manifest bytes must be canonical JSON")
        return cls.from_mapping(raw)

    def _validate(self) -> None:
        if not all(isinstance(value, str) and value for value in (
            self.generation_id, self.project_identity, self.raw_engine_identity
        )):
            raise ValueError("generation identities must be non-empty")
        if self.scope not in {"all", "text", "assets"}:
            raise ValueError("invalid generation scope")
        if (self.baseline_generation is None) != (self.baseline_manifest_sha256 is None):
            raise ValueError("baseline generation and manifest must be present together")
        if self.baseline_manifest_sha256 is not None:
            _digest(self.baseline_manifest_sha256, "baseline_manifest_sha256")
        if isinstance(self.owner_epoch, bool) or not isinstance(self.owner_epoch, int) or self.owner_epoch < 0:
            raise ValueError("owner_epoch must be non-negative")
        if self.scope == "all" and (self.text.participation != "rebuild" or self.assets.participation != "rebuild"):
            raise ValueError("scope all requires both layers to rebuild")
        if self.scope == "text" and (self.text.participation != "rebuild" or self.assets.participation == "rebuild"):
            raise ValueError("scope text participation mismatch")
        if self.scope == "assets" and (self.assets.participation != "rebuild" or self.text.participation == "rebuild"):
            raise ValueError("scope assets participation mismatch")
        for name, layer in (("text", self.text), ("assets", self.assets)):
            if layer.participation == "carry_forward":
                if self.baseline_generation is None:
                    raise ValueError(f"{name} carry_forward requires a baseline")
                if layer.source_generation != self.baseline_generation or layer.source_manifest_sha256 != self.baseline_manifest_sha256:
                    raise ValueError(f"{name} carry_forward must bind the baseline")

    def to_mapping(self) -> dict[str, object]:
        self._validate()
        return {
            "schema_version": 1,
            "generation_id": self.generation_id,
            "project_identity": self.project_identity,
            "raw_engine_identity": self.raw_engine_identity,
            "scope": self.scope,
            "baseline_generation": self.baseline_generation,
            "baseline_manifest_sha256": self.baseline_manifest_sha256,
            "owner_epoch": self.owner_epoch,
            "layers": {"text": self.text.to_mapping(), "assets": self.assets.to_mapping()},
        }

    @property
    def manifest_sha256(self) -> str:
        return sha256_hex(self.to_mapping())


def _closed_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate manifest key: {key}")
        result[key] = value
    return result


def _file_projection(path: Path) -> list[dict[str, object]]:
    files: tuple[tuple[str, Path], ...]
    if path.is_file():
        files = ((path.name, path),)
    else:
        files = tuple(
            (item.relative_to(path).as_posix(), item)
            for item in sorted(
                (entry for entry in path.rglob("*") if entry.is_file()),
                key=lambda entry: entry.relative_to(path).as_posix().encode("utf-8"),
            )
        )
    return [
        {"relative_path": relative, "size": item.stat().st_size, "sha256": hashlib.sha256(item.read_bytes()).hexdigest()}
        for relative, item in files
    ]


def physical_component_sha256(path: Path) -> str:
    return sha256_hex({"files": _file_projection(path)})


def component_set_sha256(components: Mapping[str, ComponentManifest]) -> str:
    if set(components) != _COMPONENTS:
        raise ValueError("component aggregate requires the closed component set")
    return sha256_hex({
        name: {
            "physical_sha256": components[name].physical_sha256,
            "logical_sha256": components[name].logical_sha256,
            "schema_version": components[name].schema_version,
            "logical_count": components[name].logical_count,
        }
        for name in sorted(_COMPONENTS, key=str.encode)
    })


def _json_projection(value: object) -> object:
    if isinstance(value, tuple):
        return [_json_projection(item) for item in value]
    if isinstance(value, list):
        return [_json_projection(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_projection(item) for key, item in value.items()}
    return value


def inspect_layer_components(layout: GenerationLayout, layer: str, contract_ids: tuple[str, ...]) -> tuple[dict[str, ComponentManifest], tuple[int, int, int, int]]:
    from unreal_rag.index.carry_forward import validate_relationship_partition
    from unreal_rag.inventory.assets import ASSET_INVENTORY_SCHEMA_VERSION, SQLiteAssetInventory
    from unreal_rag.inventory.text import TEXT_INVENTORY_SCHEMA_VERSION, TextInventory

    if layer not in {"text", "assets"}:
        raise ValueError("invalid generation layer")
    paths = layout.component_paths()
    inventory_path = paths[f"{layer}.inventory"]
    if layer == "text":
        with TextInventory.open(inventory_path, expected_generation_id=layout.generation_id) as inventory:
            inventory_records = [_json_projection(asdict(record)) for record in inventory.records()]
        inventory_schema = TEXT_INVENTORY_SCHEMA_VERSION
    else:
        with SQLiteAssetInventory.open(inventory_path, expected_generation_id=layout.generation_id) as inventory:
            inventory_records = [_json_projection(asdict(record)) for record in inventory.records()]
        inventory_schema = ASSET_INVENTORY_SCHEMA_VERSION
    document_count = len(inventory_records)
    vector_projection = _file_projection(paths[f"{layer}.vector"])
    vector_count = len(vector_projection)
    forwards, reverses = validate_relationship_partition(
        paths[f"{layer}.relationships"], expected_generation_id=layout.generation_id
    )
    logical_records: dict[str, object] = {
        "lexical": _file_projection(paths[f"{layer}.lexical"]),
        "vector": vector_projection,
        "relationships": [edge.to_mapping() for edge in (*forwards, *reverses)],
        "inventory": inventory_records,
    }
    counts = {
        "lexical": document_count,
        "vector": vector_count,
        "relationships": len(forwards) + len(reverses),
        "inventory": document_count,
    }
    schemas = {"lexical": 1, "vector": 1, "relationships": 1, "inventory": inventory_schema}
    components: dict[str, ComponentManifest] = {}
    for name in sorted(_COMPONENTS, key=str.encode):
        records = logical_records[name]
        logical_sha = (
            canonical_empty_logical_sha256(name, schemas[name], contract_ids)
            if counts[name] == 0
            else sha256_hex({
                "component_kind": name, "schema_version": schemas[name],
                "contract_ids": list(contract_ids), "records": records,
            })
        )
        components[name] = ComponentManifest(
            physical_component_sha256(paths[f"{layer}.{name}"]), logical_sha, schemas[name], counts[name]
        )
    return components, (document_count, vector_count, len(forwards), len(reverses))


def validate_manifest_against_layout(manifest: GenerationManifest, layout: GenerationLayout) -> None:
    if manifest.generation_id != layout.generation_id:
        raise ValueError("manifest generation does not match layout")
    layout.validate_self_contained()
    for name, layer in (("text", manifest.text), ("assets", manifest.assets)):
        actual, counts = inspect_layer_components(layout, name, layer.contract_ids)
        if dict(layer.candidate_components) != actual:
            raise ValueError(f"{name} manifest components do not match sealed generation")
        if counts != (layer.document_count, layer.vector_count, layer.forward_edge_count, layer.reverse_edge_count):
            raise ValueError(f"{name} manifest logical counts do not match sealed generation")


def open_sealed_generation(
    root: Path, *, expected_generation_id: str, expected_manifest_sha256: str
) -> tuple[GenerationLayout, GenerationManifest]:
    from unreal_rag.index.generation import GenerationLayout

    _digest(expected_manifest_sha256, "expected_manifest_sha256")
    layout = GenerationLayout.open(root, expected_generation_id=expected_generation_id)
    target = layout.root / "manifest.json"
    data = target.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_manifest_sha256:
        raise ValueError("sealed manifest digest mismatch")
    manifest = GenerationManifest.from_bytes(data)
    validate_manifest_against_layout(manifest, layout)
    return layout, manifest


def write_sealed_manifest(layout: GenerationLayout, manifest: GenerationManifest) -> str:
    validate_manifest_against_layout(manifest, layout)
    data = canonical_json_bytes(manifest.to_mapping()) + b"\n"
    temporary = layout.root / "manifest.json.tmp"
    target = layout.root / "manifest.json"
    with temporary.open("wb") as stream:
        stream.write(data)
        stream.flush()
        import os
        os.fsync(stream.fileno())
    temporary.replace(target)
    parsed = GenerationManifest.from_bytes(target.read_bytes())
    validate_manifest_against_layout(parsed, layout)
    return hashlib.sha256(target.read_bytes()).hexdigest()
