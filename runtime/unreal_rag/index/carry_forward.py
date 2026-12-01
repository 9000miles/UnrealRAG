from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from unreal_rag.contracts.relationship import (
    RelationshipEdge,
    RelationshipEndpoint,
    SourceLocation,
    derive_reverse_edge,
)
from unreal_rag.index.generation import GenerationLayout
from unreal_rag.index.manifest import GenerationManifest, validate_manifest_against_layout
from unreal_rag.inventory.assets import SQLiteAssetInventory
from unreal_rag.inventory.text import TextInventory

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class FileDigest:
    relative_path: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class CarryForwardProvenance:
    layer: str
    source_generation: str
    source_manifest_sha256: str
    source_component_sha256: dict[str, str]
    candidate_component_sha256: dict[str, str]
    source_files: tuple[FileDigest, ...]
    candidate_files: tuple[FileDigest, ...]
    clone_algorithm: str = "copy-v1"
    migration_algorithm: str = "relationship-authority-and-inventory-v1"


def _files(path: Path) -> tuple[FileDigest, ...]:
    if path.is_file():
        data = path.read_bytes()
        return (FileDigest(path.name, len(data), hashlib.sha256(data).hexdigest()),)
    result: list[FileDigest] = []
    for item in sorted(
        (entry for entry in path.rglob("*") if entry.is_file()),
        key=lambda value: value.relative_to(path).as_posix().encode("utf-8"),
    ):
        data = item.read_bytes()
        result.append(
            FileDigest(
                item.relative_to(path).as_posix(),
                len(data),
                hashlib.sha256(data).hexdigest(),
            )
        )
    return tuple(result)


def _tree_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    for item in _files(path):
        relative = item.relative_path.encode("utf-8")
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(item.size.to_bytes(8, "big"))
        digest.update(bytes.fromhex(item.sha256))
    return digest.hexdigest()


def _copy_component(source: Path, target: Path) -> None:
    if source.is_symlink():
        raise ValueError("carry-forward source contains a symbolic link")
    if source.is_dir():
        shutil.rmtree(target)
        shutil.copytree(source, target, copy_function=shutil.copy2)
    else:
        target.unlink(missing_ok=True)
        shutil.copy2(source, target)


def _forward_from_mapping(raw: object, *, source_generation: str, candidate_generation: str) -> RelationshipEdge:
    if not isinstance(raw, dict) or raw.get("direction") != "forward":
        raise ValueError("relationship migration requires forward authority")
    allowed = {
        "edge_id", "relation_type", "direction", "source_endpoint", "target_endpoint",
        "source_endpoint_key", "target_endpoint_key", "source_location", "generation_id",
        "source_identity", "raw_engine_identity", "relationship_contract_id", "parser_contract_id",
        "asset_export_contract_id", "capability_id", "content_sha256", "source_digest",
        "target_source_digest", "target_snapshot_proof_sha256", "target_asset_export_contract_id",
        "target_capability_id",
    }
    if not set(raw).issubset(allowed):
        raise ValueError("relationship record contains unknown fields")
    if raw.get("generation_id") != source_generation:
        raise ValueError("relationship edge generation does not match carry-forward source")
    source_endpoint = RelationshipEndpoint.from_mapping(raw.get("source_endpoint"))
    target_endpoint = RelationshipEndpoint.from_mapping(raw.get("target_endpoint"))
    source_location = SourceLocation.from_mapping(raw.get("source_location"))
    edge = RelationshipEdge.create(
        str(raw.get("relation_type")),
        source_endpoint,
        target_endpoint,
        source_location,
        generation_id=candidate_generation,
        raw_engine_identity=str(raw.get("raw_engine_identity")),
        relationship_contract_id=str(raw.get("relationship_contract_id")),
        parser_contract_id=raw.get("parser_contract_id"),
        asset_export_contract_id=raw.get("asset_export_contract_id"),
        capability_id=raw.get("capability_id"),
        content_sha256=raw.get("content_sha256"),
        source_digest=raw.get("source_digest"),
        target_source_digest=raw.get("target_source_digest"),
        target_snapshot_proof_sha256=raw.get("target_snapshot_proof_sha256"),
        target_asset_export_contract_id=raw.get("target_asset_export_contract_id"),
        target_capability_id=raw.get("target_capability_id"),
    )
    if candidate_generation == source_generation and edge.to_mapping() != raw:
        raise ValueError("forward relationship mapping is not canonical or closed")
    return edge


def validate_relationship_partition(
    path: Path, *, expected_generation_id: str
) -> tuple[tuple[RelationshipEdge, ...], tuple[RelationshipEdge, ...]]:
    forwards: list[RelationshipEdge] = []
    raw_reverses: dict[str, dict[str, object]] = {}
    seen_ids: set[str] = set()
    for file_path in sorted(path.rglob("*"), key=lambda value: value.as_posix().encode("utf-8")):
        if not file_path.is_file():
            continue
        if file_path.suffix != ".jsonl":
            raise ValueError("relationship partition contains an unknown file")
        for line in file_path.read_text(encoding="utf-8").splitlines():
            raw = json.loads(line)
            if not isinstance(raw, dict) or raw.get("direction") not in {"forward", "derived_reverse"}:
                raise ValueError("relationship partition contains an invalid direction")
            edge_id = raw.get("edge_id")
            if not isinstance(edge_id, str) or edge_id in seen_ids:
                raise ValueError("relationship partition contains a duplicate or invalid edge_id")
            seen_ids.add(edge_id)
            if raw["direction"] == "forward":
                forwards.append(_forward_from_mapping(
                    raw, source_generation=expected_generation_id, candidate_generation=expected_generation_id
                ))
            else:
                raw_reverses[edge_id] = raw
    expected_reverses: list[RelationshipEdge] = []
    for forward in forwards:
        reverse = derive_reverse_edge(forward)
        if reverse is not None:
            expected_reverses.append(reverse)
    expected = {edge.edge_id: edge.to_mapping() for edge in expected_reverses}
    if raw_reverses != expected:
        raise ValueError("relationship reverse partition is incomplete, orphaned, duplicated, or tampered")
    ordered_forwards = tuple(sorted(forwards, key=lambda edge: edge.edge_id.encode("utf-8")))
    ordered_reverses = tuple(sorted(expected_reverses, key=lambda edge: edge.edge_id.encode("utf-8")))
    return ordered_forwards, ordered_reverses


def rewrite_relationship_generation(
    path: Path, *, source_generation: str, candidate_generation: str
) -> None:
    """Rewrite forward authority and derive reverse edges for a new generation binding."""
    forwards, _ = validate_relationship_partition(path, expected_generation_id=source_generation)
    migrated: list[RelationshipEdge] = []
    for forward in forwards:
        migrated_forward = _forward_from_mapping(
            forward.to_mapping(),
            source_generation=source_generation,
            candidate_generation=candidate_generation,
        )
        migrated.append(migrated_forward)
        reverse = derive_reverse_edge(migrated_forward)
        if reverse is not None:
            migrated.append(reverse)
    for file_path in path.rglob("*"):
        if file_path.is_file():
            file_path.unlink()
    target = path / "edges.jsonl"
    target.write_text(
        "" if not migrated else "\n".join(
            json.dumps(edge.to_mapping(), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            for edge in migrated
        ) + "\n",
        encoding="utf-8",
    )
    validate_relationship_partition(path, expected_generation_id=candidate_generation)


def _migrate_inventory(
    *, layer: str, source: Path, target: Path, source_generation: str, candidate_generation: str
) -> None:
    target.unlink(missing_ok=True)
    if layer == "text":
        with TextInventory.migrate_to_current(
            source,
            target,
            expected_generation_id=source_generation,
            candidate_generation_id=candidate_generation,
        ):
            pass
    else:
        with SQLiteAssetInventory.migrate(
            source,
            target,
            expected_generation_id=source_generation,
            candidate_generation_id=candidate_generation,
        ):
            pass


def materialize_carry_forward(
    *,
    layer: str,
    source: GenerationLayout,
    candidate: GenerationLayout,
    source_generation: str,
    source_manifest_sha256: str,
) -> CarryForwardProvenance:
    if layer not in {"text", "assets"}:
        raise ValueError("invalid carry-forward layer")
    if not _SHA256.fullmatch(source_manifest_sha256):
        raise ValueError("source manifest must be a lowercase SHA-256 digest")
    if source.generation_id != source_generation:
        raise ValueError("source generation does not match requested provenance")
    source_manifest = source.root / "manifest.json"
    source_manifest_bytes = source_manifest.read_bytes() if source_manifest.is_file() else b""
    if hashlib.sha256(source_manifest_bytes).hexdigest() != source_manifest_sha256:
        raise ValueError("source manifest digest does not match requested provenance")
    try:
        parsed_manifest = GenerationManifest.from_bytes(source_manifest_bytes)
    except (TypeError, ValueError) as exc:
        raise ValueError("source manifest is not a sealed generation manifest") from exc
    if parsed_manifest.generation_id != source_generation:
        raise ValueError("source manifest generation does not match requested provenance")
    validate_manifest_against_layout(parsed_manifest, source)
    if source.root == candidate.root or source_generation == candidate.generation_id:
        raise ValueError("carry-forward source and candidate generations must differ")
    source.validate_self_contained()
    candidate.validate_self_contained()
    source_paths = source.component_paths()
    candidate_paths = candidate.component_paths()
    names = (
        f"{layer}.lexical",
        f"{layer}.vector",
        f"{layer}.relationships",
        f"{layer}.inventory",
    )
    source_digests = {name.split(".")[-1]: _tree_sha256(source_paths[name]) for name in names}
    source_files = tuple(
        FileDigest(f"{name.split('.')[-1]}/{item.relative_path}", item.size, item.sha256)
        for name in names
        for item in _files(source_paths[name])
    )
    for name in names[:-1]:
        _copy_component(source_paths[name], candidate_paths[name])
    _migrate_inventory(
        layer=layer,
        source=source_paths[names[-1]],
        target=candidate_paths[names[-1]],
        source_generation=source_generation,
        candidate_generation=candidate.generation_id,
    )
    rewrite_relationship_generation(
        candidate_paths[f"{layer}.relationships"],
        source_generation=source_generation,
        candidate_generation=candidate.generation_id,
    )
    candidate.validate_self_contained()
    candidate_digests = {name.split(".")[-1]: _tree_sha256(candidate_paths[name]) for name in names}
    candidate_files = tuple(
        FileDigest(f"{name.split('.')[-1]}/{item.relative_path}", item.size, item.sha256)
        for name in names
        for item in _files(candidate_paths[name])
    )
    return CarryForwardProvenance(
        layer=layer,
        source_generation=source_generation,
        source_manifest_sha256=source_manifest_sha256,
        source_component_sha256=source_digests,
        candidate_component_sha256=candidate_digests,
        source_files=source_files,
        candidate_files=candidate_files,
    )
