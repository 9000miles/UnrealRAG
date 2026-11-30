from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from unreal_rag.contracts.canonical import canonical_json_bytes, sha256_hex
from unreal_rag.contracts.relationship import (
    RelationshipEdge,
    RelationshipEndpoint,
    SourceLocation,
    derive_reverse_edge,
)
from unreal_rag.index.carry_forward import materialize_carry_forward
from unreal_rag.index.generation import GenerationLayout
from unreal_rag.index.manifest import (
    ComponentManifest,
    GenerationManifest,
    LayerManifest,
    canonical_empty_logical_sha256,
    inspect_layer_components,
    open_sealed_generation,
    write_sealed_manifest,
)
from unreal_rag.inventory.text import TextInventory, TextInventoryRecord

D = "d" * 64
C = "c" * 64


def layer(participation: str, *, source: str | None = None, source_manifest: str | None = None) -> LayerManifest:
    empty = participation == "canonical_empty"
    digest = hashlib.sha256(b"").hexdigest() if empty else D
    logical_count = 0 if empty else 1
    components = {
        name: ComponentManifest(
            digest,
            canonical_empty_logical_sha256(name, 1, (C,)) if empty else digest,
            1,
            0 if empty else (2 if name == "relationships" else logical_count),
        )
        for name in ("lexical", "vector", "relationships", "inventory")
    }
    return LayerManifest(
        participation=participation,
        source_generation=source,
        source_manifest_sha256=source_manifest,
        source_component_sha256=None if source is None else {"lexical": D, "vector": D, "relationships": D, "inventory": D},
        candidate_components=components,
        inventory_schema_version=1,
        document_count=logical_count,
        vector_count=logical_count,
        forward_edge_count=logical_count,
        reverse_edge_count=logical_count,
        relationship_contract_id=C,
        contract_ids=(C,),
        config_sha256=C,
        freshness="fresh",
        completeness="complete",
        indexed_epoch=1,
        observed_epoch=1,
        clone_algorithm="copy-v1",
        migration_algorithm="generation-rewrite-v1",
    )


def test_open_sealed_generation_revalidates_manifest_and_physical_files(tmp_path: Path) -> None:
    layout = GenerationLayout.create(tmp_path / "g1", generation_id="g1")
    text_components, text_counts = inspect_layer_components(layout, "text", (C,))
    asset_components, asset_counts = inspect_layer_components(layout, "assets", (C,))

    def empty_layer(components: dict[str, ComponentManifest], counts: tuple[int, int, int, int]) -> LayerManifest:
        return LayerManifest(
            participation="canonical_empty", source_generation=None, source_manifest_sha256=None,
            source_component_sha256=None, candidate_components=components,
            inventory_schema_version=1, document_count=counts[0], vector_count=counts[1],
            forward_edge_count=counts[2], reverse_edge_count=counts[3],
            relationship_contract_id=C, contract_ids=(C,), config_sha256=C,
            freshness="unavailable", completeness="partial", indexed_epoch=0, observed_epoch=0,
            clone_algorithm="copy-v1", migration_algorithm="generation-rewrite-v1",
        )

    manifest = GenerationManifest.create(
        generation_id="g1", project_identity="project:p", raw_engine_identity="5.8",
        scope="text", baseline_generation=None, baseline_manifest_sha256=None, owner_epoch=1,
        text=replace(empty_layer(text_components, text_counts), participation="rebuild"),
        assets=empty_layer(asset_components, asset_counts),
    )
    digest = write_sealed_manifest(layout, manifest)
    opened, parsed = open_sealed_generation(
        layout.root, expected_generation_id="g1", expected_manifest_sha256=digest,
    )
    assert opened.generation_id == "g1"
    assert parsed == manifest

    (layout.root / "text" / "lexical" / "late.bin").write_bytes(b"mutation")
    with pytest.raises(ValueError, match="components"):
        open_sealed_generation(
            layout.root, expected_generation_id="g1", expected_manifest_sha256=digest,
        )


def test_manifest_parser_is_closed_canonical_and_rejects_duplicate_keys() -> None:
    text = layer("rebuild")
    assets = layer("canonical_empty")
    manifest = GenerationManifest.create(
        generation_id="g1", project_identity="project:p", raw_engine_identity="5.8",
        scope="text", baseline_generation=None, baseline_manifest_sha256=None,
        owner_epoch=1, text=text, assets=assets,
    )
    payload = canonical_json_bytes(manifest.to_mapping()) + b"\n"
    assert GenerationManifest.from_bytes(payload) == manifest
    with pytest.raises(ValueError, match="canonical"):
        GenerationManifest.from_bytes(json.dumps(manifest.to_mapping(), indent=2).encode("utf-8"))
    with pytest.raises(ValueError, match="duplicate"):
        GenerationManifest.from_bytes(b'{"schema_version":1,"schema_version":1}')
    with pytest.raises(ValueError, match="schema_version"):
        GenerationManifest.from_mapping({**manifest.to_mapping(), "schema_version": 2})


def test_manifest_closes_scope_and_layer_provenance() -> None:
    text = layer("rebuild")
    assets = layer("canonical_empty")
    manifest = GenerationManifest.create(
        generation_id="g1", project_identity="project:p", raw_engine_identity="5.8",
        scope="text", baseline_generation=None, baseline_manifest_sha256=None,
        owner_epoch=1, text=text, assets=assets,
    )
    asset_layer = cast(dict[str, object], cast(dict[str, object], manifest.to_mapping()["layers"])["assets"])
    assert asset_layer["participated"] is False
    assert manifest.manifest_sha256 == sha256_hex(manifest.to_mapping())

    mismatched = dict(text.candidate_components)
    mismatched["lexical"] = ComponentManifest(D, D, 1, 99)
    with pytest.raises(ValueError, match="component count"):
        replace(text, candidate_components=mismatched)
    with pytest.raises(ValueError, match="freshness"):
        replace(text, freshness="nonsense")
    with pytest.raises(ValueError, match="completeness"):
        replace(text, completeness="contradictory")
    with pytest.raises(ValueError, match="epoch"):
        replace(text, indexed_epoch=9, observed_epoch=1)

    with pytest.raises(ValueError, match="scope all"):
        GenerationManifest.create(
            generation_id="g1", project_identity="project:p", raw_engine_identity="5.8",
            scope="all", baseline_generation=None, baseline_manifest_sha256=None,
            owner_epoch=1, text=text, assets=assets,
        )

    with pytest.raises(ValueError, match="baseline"):
        GenerationManifest.create(
            generation_id="g2", project_identity="project:p", raw_engine_identity="5.8",
            scope="text", baseline_generation="g1", baseline_manifest_sha256=C,
            owner_epoch=2, text=text, assets=layer("carry_forward", source="other", source_manifest=C),
        )


def test_carry_forward_is_materialized_and_rewrites_relationship_generation(tmp_path: Path) -> None:
    baseline = GenerationLayout.create(tmp_path / "g1", generation_id="g1")
    source_endpoint = RelationshipEndpoint(
        "text_symbol",
        "project:p",
        {"relative_path": "Source/A.cpp", "line_start": 1, "line_end": 1},
        {"language": "cpp", "qualified_name": "A", "signature": "void()"},
    )
    target_endpoint = RelationshipEndpoint(
        "text_symbol",
        "project:p",
        {"relative_path": "Source/A.cpp", "line_start": 2, "line_end": 2},
        {"language": "cpp", "qualified_name": "B", "signature": "void()"},
    )
    location = SourceLocation(
        "text", "project:p", "Source/A.cpp", 1, 1, C, D,
    )
    forward = RelationshipEdge.create(
        "calls", source_endpoint, target_endpoint, location,
        generation_id="g1", raw_engine_identity="5.8",
        relationship_contract_id=C, parser_contract_id=C, content_sha256=D,
    )
    reverse = derive_reverse_edge(forward)
    assert reverse is not None
    edge_file = baseline.root / "text" / "relationships" / "edges.jsonl"
    edge_file.write_text(
        "\n".join(json.dumps(edge.to_mapping(), sort_keys=True) for edge in (forward, reverse)) + "\n",
        encoding="utf-8",
    )
    (baseline.root / "text" / "lexical" / "index.bin").write_bytes(b"lexical")
    (baseline.root / "text" / "vector" / "index.bin").write_bytes(b"vector")
    with TextInventory.open(baseline.root / "inventory.sqlite", expected_generation_id="g1") as inventory:
        inventory.replace_all((TextInventoryRecord(
            "Source/A.cpp", 1, 2, 3, 4, D, "cpp", C, C, "g1",
        ),))

    source_components, counts = inspect_layer_components(baseline, "text", (C,))
    empty_components, empty_counts = inspect_layer_components(baseline, "assets", (C,))
    baseline_manifest = GenerationManifest.create(
        generation_id="g1", project_identity="project:p", raw_engine_identity="5.8",
        scope="text", baseline_generation=None, baseline_manifest_sha256=None,
        owner_epoch=1,
        text=LayerManifest(
            participation="rebuild", source_generation=None, source_manifest_sha256=None,
            source_component_sha256=None, candidate_components=source_components,
            inventory_schema_version=1, document_count=counts[0], vector_count=counts[1],
            forward_edge_count=counts[2], reverse_edge_count=counts[3],
            relationship_contract_id=C, contract_ids=(C,), config_sha256=C,
            freshness="fresh", completeness="complete", indexed_epoch=1, observed_epoch=1,
            clone_algorithm="copy-v1", migration_algorithm="generation-rewrite-v1",
        ),
        assets=LayerManifest(
            participation="canonical_empty", source_generation=None, source_manifest_sha256=None,
            source_component_sha256=None, candidate_components=empty_components,
            inventory_schema_version=1, document_count=empty_counts[0], vector_count=empty_counts[1],
            forward_edge_count=empty_counts[2], reverse_edge_count=empty_counts[3],
            relationship_contract_id=C, contract_ids=(C,), config_sha256=C,
            freshness="fresh", completeness="complete", indexed_epoch=1, observed_epoch=1,
            clone_algorithm="copy-v1", migration_algorithm="generation-rewrite-v1",
        ),
    )
    source_manifest_sha256 = write_sealed_manifest(baseline, baseline_manifest)
    candidate = GenerationLayout.create(tmp_path / "g2", generation_id="g2")
    provenance = materialize_carry_forward(
        layer="text", source=baseline, candidate=candidate,
        source_generation="g1", source_manifest_sha256=source_manifest_sha256,
    )

    migrated = [
        json.loads(line)
        for line in (candidate.root / "text" / "relationships" / "edges.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [edge["direction"] for edge in migrated] == ["forward", "derived_reverse"]
    assert all(edge["generation_id"] == "g2" for edge in migrated)
    assert migrated[1]["derived_from_edge_id"] == migrated[0]["edge_id"]
    with TextInventory.open(candidate.root / "inventory.sqlite", expected_generation_id="g2") as inventory:
        assert inventory.records()[0].last_generation == "g2"
    assert edge_file.read_text(encoding="utf-8").find('"g1"') >= 0
    assert provenance.source_generation == "g1"
    assert provenance.migration_algorithm == "relationship-authority-and-inventory-v1"
    assert provenance.source_files and provenance.candidate_files
    assert (candidate.root / "text" / "vector" / "index.bin").stat().st_ino != (baseline.root / "text" / "vector" / "index.bin").stat().st_ino
    candidate.validate_self_contained()


def test_relationship_partition_rejects_missing_or_tampered_reverse(tmp_path: Path) -> None:
    baseline = GenerationLayout.create(tmp_path / "g1", generation_id="g1")
    source_endpoint = RelationshipEndpoint(
        "text_symbol", "project:p",
        {"relative_path": "Source/A.cpp", "line_start": 1, "line_end": 1},
        {"language": "cpp", "qualified_name": "A", "signature": "void()"},
    )
    target_endpoint = RelationshipEndpoint(
        "text_symbol", "project:p",
        {"relative_path": "Source/A.cpp", "line_start": 2, "line_end": 2},
        {"language": "cpp", "qualified_name": "B", "signature": "void()"},
    )
    location = SourceLocation("text", "project:p", "Source/A.cpp", 1, 1, C, D)
    forward = RelationshipEdge.create(
        "calls", source_endpoint, target_endpoint, location,
        generation_id="g1", raw_engine_identity="5.8", relationship_contract_id=C,
        parser_contract_id=C, content_sha256=D,
    )
    relationship_path = baseline.root / "text" / "relationships"
    edge_file = relationship_path / "edges.jsonl"
    edge_file.write_text(json.dumps(forward.to_mapping(), sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="reverse"):
        inspect_layer_components(baseline, "text", (C,))

    reverse = derive_reverse_edge(forward)
    assert reverse is not None
    tampered = reverse.to_mapping()
    tampered["generation_id"] = "other"
    edge_file.write_text(
        "\n".join(json.dumps(value, sort_keys=True) for value in (forward.to_mapping(), tampered)) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="reverse"):
        inspect_layer_components(baseline, "text", (C,))


def test_carry_forward_rejects_unsealed_source_manifest(tmp_path: Path) -> None:
    baseline = GenerationLayout.create(tmp_path / "g1", generation_id="g1")
    source_manifest = baseline.root / "manifest.json"
    source_manifest.write_text('{"generation_id":"g1","schema_version":1}\n', encoding="utf-8")
    digest = hashlib.sha256(source_manifest.read_bytes()).hexdigest()
    candidate = GenerationLayout.create(tmp_path / "g2", generation_id="g2")
    with pytest.raises(ValueError, match="sealed|manifest"):
        materialize_carry_forward(
            layer="text",
            source=baseline,
            candidate=candidate,
            source_generation="g1",
            source_manifest_sha256=digest,
        )


def test_carry_forward_rejects_wrong_source_and_cross_generation_symlink(tmp_path: Path) -> None:
    baseline = GenerationLayout.create(tmp_path / "g1", generation_id="g1")
    (baseline.root / "manifest.json").write_text("{}\n", encoding="utf-8")
    candidate = GenerationLayout.create(tmp_path / "g2", generation_id="g2")

    with pytest.raises(ValueError, match="source generation"):
        materialize_carry_forward(
            layer="text", source=baseline, candidate=candidate,
            source_generation="wrong", source_manifest_sha256=C,
        )
    with pytest.raises(ValueError, match="source manifest"):
        materialize_carry_forward(
            layer="text", source=baseline, candidate=candidate,
            source_generation="g1", source_manifest_sha256=C,
        )
