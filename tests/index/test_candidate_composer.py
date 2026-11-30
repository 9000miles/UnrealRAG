from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.index.composer import CandidateComposer, ComposerState
from unreal_rag.index.manifest import (
    GenerationManifest,
    LayerManifest,
    component_set_sha256,
    inspect_layer_components,
)
from unreal_rag.index.preview import CandidateIsolation, PreviewContext, create_preview_receipt


def _context() -> PreviewContext:
    baseline_digest = "c" * 64
    return PreviewContext(
        project_identity="project-1",
        root_file_id="root-1",
        config_sha256="a" * 64,
        inventory_sha256="b" * 64,
        raw_engine_identity="5.8-custom",
        contract_ids=("chunk-v1", "retrieval-v1"),
        mode="rebuild",
        scope="text",
        baseline_generation="generation-1",
        baseline_manifest_sha256=baseline_digest,
        owner_epoch=7,
        capability_sha256="d" * 64,
        estimate={"documents": 10, "bytes": 2048, "disk_bytes": 4096, "tasks": 2},
        excluded={"count": 1, "reason_codes": ["binary"]},
        text={
            "participation": "rebuild",
            "source_generation": None,
            "source_manifest_sha256": None,
            "component_sha256": "e" * 64,
            "inventory_schema_version": 1,
            "contract_ids": ["chunk-v1"],
            "configured": True,
            "freshness": "fresh",
            "completeness": "complete",
            "indexed_epoch": 3,
            "observed_epoch": 3,
        },
        assets={
            "participation": "carry_forward",
            "source_generation": "generation-1",
            "source_manifest_sha256": baseline_digest,
            "component_sha256": "0" * 64,
            "inventory_schema_version": 1,
            "contract_ids": ["asset-v1"],
            "configured": True,
            "freshness": "fresh",
            "completeness": "complete",
            "indexed_epoch": 2,
            "observed_epoch": 2,
        },
    )


def _manifest_for(layout: object, receipt_context: PreviewContext) -> GenerationManifest:
    from unreal_rag.index.generation import GenerationLayout

    assert isinstance(layout, GenerationLayout)
    layers: dict[str, LayerManifest] = {}
    for name in ("text", "assets"):
        authority = dict(receipt_context.text if name == "text" else receipt_context.assets)
        contract_ids = tuple(cast(list[str], authority["contract_ids"]))
        inventory_schema_version = cast(int, authority["inventory_schema_version"])
        indexed_epoch = cast(int, authority["indexed_epoch"])
        observed_epoch = cast(int, authority["observed_epoch"])
        components, counts = inspect_layer_components(layout, name, contract_ids)
        layers[name] = LayerManifest(
            participation=str(authority["participation"]),
            source_generation=authority["source_generation"],  # type: ignore[arg-type]
            source_manifest_sha256=authority["source_manifest_sha256"],  # type: ignore[arg-type]
            source_component_sha256=None,
            candidate_components=components,
            inventory_schema_version=inventory_schema_version,
            document_count=counts[0], vector_count=counts[1],
            forward_edge_count=counts[2], reverse_edge_count=counts[3],
            relationship_contract_id=sha256_hex(str(contract_ids[0])),
            contract_ids=contract_ids,
            config_sha256=receipt_context.config_sha256,
            freshness=str(authority["freshness"]), completeness=str(authority["completeness"]),
            indexed_epoch=indexed_epoch, observed_epoch=observed_epoch,
            clone_algorithm="copy-v1", migration_algorithm="generation-rewrite-v1",
        )
    return GenerationManifest.create(
        generation_id=layout.generation_id,
        project_identity=receipt_context.project_identity,
        raw_engine_identity=receipt_context.raw_engine_identity,
        scope=receipt_context.scope,
        baseline_generation=receipt_context.baseline_generation,
        baseline_manifest_sha256=receipt_context.baseline_manifest_sha256,
        owner_epoch=receipt_context.owner_epoch,
        text=layers["text"], assets=layers["assets"],
    )


def test_composer_binds_receipt_authority_and_revalidates_sealed_bytes(tmp_path: Path) -> None:
    from unreal_rag.index.generation import GenerationLayout

    probe = GenerationLayout.create(tmp_path / "probe-g2", generation_id="g2")
    base = _context()
    text_contracts = (sha256_hex("chunk-v1"),)
    asset_contracts = (sha256_hex("asset-v1"),)
    text_components, _ = inspect_layer_components(probe, "text", text_contracts)
    asset_components, _ = inspect_layer_components(probe, "assets", asset_contracts)
    authority = replace(
        base,
        scope="all",
        contract_ids=tuple(sorted((*text_contracts, *asset_contracts), key=str.encode)),
        text={
            **dict(base.text),
            "contract_ids": list(text_contracts),
            "component_sha256": component_set_sha256(text_components),
        },
        assets={
            **dict(base.assets),
            "participation": "rebuild",
            "source_generation": None,
            "source_manifest_sha256": None,
            "contract_ids": list(asset_contracts),
            "component_sha256": component_set_sha256(asset_components),
        },
    )
    now = datetime(2026, 1, 1, tzinfo=UTC)
    receipt = create_preview_receipt(
        authority, secret=b"receipt-secret", created_at=now,
        expires_at=now + timedelta(minutes=5), nonce="authority",
    )
    isolation = CandidateIsolation()
    composer = CandidateComposer(
        receipt=receipt, secret=b"receipt-secret", context_provider=lambda: authority,
        now_provider=lambda: now, isolation=isolation,
        candidate_root=tmp_path / "g2", candidate_generation="g2",
    )
    layout = composer.begin()
    manifest = _manifest_for(layout, authority)
    with pytest.raises(ValueError, match="PREVIEW_STALE"):
        composer.seal(replace(manifest, project_identity="wrong"))
    assert isolation.isolated("g2")

    g3_probe = GenerationLayout.create(tmp_path / "probe-g3", generation_id="g3")
    g3_text, _ = inspect_layer_components(g3_probe, "text", text_contracts)
    g3_assets, _ = inspect_layer_components(g3_probe, "assets", asset_contracts)
    g3_authority = replace(
        authority,
        text={**dict(authority.text), "component_sha256": component_set_sha256(g3_text)},
        assets={**dict(authority.assets), "component_sha256": component_set_sha256(g3_assets)},
    )
    g3_receipt = create_preview_receipt(
        g3_authority, secret=b"receipt-secret", created_at=now,
        expires_at=now + timedelta(minutes=5), nonce="authority-g3",
    )
    composer = CandidateComposer(
        receipt=g3_receipt, secret=b"receipt-secret", context_provider=lambda: g3_authority,
        now_provider=lambda: now, isolation=CandidateIsolation(),
        candidate_root=tmp_path / "g3", candidate_generation="g3",
    )
    layout = composer.begin()
    sealed = composer.seal(_manifest_for(layout, g3_authority))
    (layout.root / "text" / "lexical" / "tamper.bin").write_bytes(b"tamper")
    with pytest.raises(ValueError, match="components"):
        composer.authorize_pointer_commit(sealed)


def test_composer_rejects_receipt_component_physical_mismatch_and_isolates(tmp_path: Path) -> None:
    base = _context()
    contracts = (sha256_hex("chunk-v1"),)
    asset_contracts = (sha256_hex("asset-v1"),)
    authority = replace(
        base,
        scope="all",
        assets={
            **dict(base.assets),
            "participation": "rebuild",
            "source_generation": None,
            "source_manifest_sha256": None,
            "contract_ids": list(asset_contracts),
        },
        text={
            **dict(base.text),
            "component_sha256": "f" * 64,
            "contract_ids": list(contracts),
        },
    )
    now = datetime(2026, 1, 1, tzinfo=UTC)
    receipt = create_preview_receipt(
        authority, secret=b"receipt-secret", created_at=now,
        expires_at=now + timedelta(minutes=5), nonce="bad-component-digest",
    )
    isolation = CandidateIsolation()
    composer = CandidateComposer(
        receipt=receipt, secret=b"receipt-secret", context_provider=lambda: authority,
        now_provider=lambda: now, isolation=isolation,
        candidate_root=tmp_path / "g4", candidate_generation="g4",
    )
    layout = composer.begin()
    manifest = _manifest_for(layout, authority)
    with pytest.raises(ValueError, match="PREVIEW_STALE"):
        composer.seal(manifest)
    assert isolation.isolated("g4")


def test_component_aggregate_changes_with_physical_digest() -> None:
    from unreal_rag.index.manifest import ComponentManifest

    first = {
        name: ComponentManifest("a" * 64, "c" * 64, 1, 0)
        for name in ("lexical", "vector", "relationships", "inventory")
    }
    second = {
        name: ComponentManifest("b" * 64, "c" * 64, 1, 0)
        for name in ("lexical", "vector", "relationships", "inventory")
    }
    assert component_set_sha256(first) != component_set_sha256(second)


def test_composer_revalidates_all_stages_and_cannot_skip_state(tmp_path: Path) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    receipt = create_preview_receipt(
        _context(),
        secret=b"receipt-secret",
        created_at=now,
        expires_at=now + timedelta(minutes=5),
        nonce="composer",
    )
    current = _context()
    isolation = CandidateIsolation()
    composer = CandidateComposer(
        receipt=receipt,
        secret=b"receipt-secret",
        context_provider=lambda: current,
        now_provider=lambda: now,
        isolation=isolation,
        candidate_root=tmp_path / "g2",
        candidate_generation="g2",
    )
    with pytest.raises(RuntimeError, match="building"):
        composer.seal(None)  # type: ignore[arg-type]
    composer.begin()
    current = replace(_context(), inventory_sha256="9" * 64)
    with pytest.raises(Exception, match="PREVIEW_STALE"):
        composer.seal(None)  # type: ignore[arg-type]
    assert isolation.isolated("g2")
    assert composer.state is ComposerState.TERMINATED


def test_composer_rejects_stale_build_start_before_creating_candidate(tmp_path: Path) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    receipt = create_preview_receipt(
        _context(),
        secret=b"receipt-secret",
        created_at=now,
        expires_at=now + timedelta(minutes=5),
        nonce="composer-start",
    )
    composer = CandidateComposer(
        receipt=receipt,
        secret=b"receipt-secret",
        context_provider=lambda: replace(_context(), owner_epoch=99),
        now_provider=lambda: now,
        isolation=CandidateIsolation(),
        candidate_root=tmp_path / "g2",
        candidate_generation="g2",
    )
    with pytest.raises(Exception, match="PREVIEW_STALE"):
        composer.begin()
    assert not (tmp_path / "g2").exists()
    assert composer.state is ComposerState.TERMINATED
