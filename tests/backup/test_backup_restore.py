from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from unreal_rag.backup.service import BackupLimits
from unreal_rag.index.activation import CurrentPointer, CurrentPointerStore
from unreal_rag.index.generation import GenerationLayout
from unreal_rag.index.manifest import (
    ComponentManifest,
    GenerationManifest,
    LayerManifest,
    inspect_layer_components,
    open_sealed_generation,
    write_sealed_manifest,
)
from unreal_rag.owner.service import OwnerService

D = "d" * 64


def _sealed(project: Path, generation_id: str, owner_epoch: int) -> CurrentPointer:
    layout = GenerationLayout.create(project / "generations" / generation_id, generation_id=generation_id)
    text, text_counts = inspect_layer_components(layout, "text", (D,))
    assets, asset_counts = inspect_layer_components(layout, "assets", (D,))

    def layer(participation: str, components: dict[str, ComponentManifest], counts: tuple[int, int, int, int]) -> LayerManifest:
        return LayerManifest(
            participation=participation, source_generation=None, source_manifest_sha256=None,
            source_component_sha256=None, candidate_components=components, inventory_schema_version=1,
            document_count=counts[0], vector_count=counts[1], forward_edge_count=counts[2],
            reverse_edge_count=counts[3], relationship_contract_id=D, contract_ids=(D,), config_sha256=D,
            freshness="fresh" if participation == "rebuild" else "unavailable",
            completeness="complete" if participation == "rebuild" else "partial",
            indexed_epoch=0, observed_epoch=0, clone_algorithm="copy-v1",
            migration_algorithm="generation-rewrite-v1",
        )

    manifest = GenerationManifest.create(
        generation_id=generation_id, project_identity="project:p", raw_engine_identity="5.8",
        scope="text", baseline_generation=None, baseline_manifest_sha256=None, owner_epoch=owner_epoch,
        text=layer("rebuild", text, text_counts), assets=layer("canonical_empty", assets, asset_counts),
    )
    digest = write_sealed_manifest(layout, manifest)
    return CurrentPointer(1, generation_id, digest, owner_epoch, "source-journal", "best_effort")


def _service(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    control = OwnerService(project).acquire_task_control()
    pointers = CurrentPointerStore(project)
    pointer = _sealed(project, "g1", control.decisions.owner_epoch)
    pointers.seed_for_test(pointer)
    return project, control, pointers, control.backup_service(project_root=project, pointers=pointers), pointer


def test_backup_requires_sealed_generation_and_restore_rebinds_reseals_activates(tmp_path: Path) -> None:
    project, control, pointers, service, source = _service(tmp_path)
    archive = tmp_path / "backup.urag"
    record = service.create(archive, source=source)
    assert record.generation_id == "g1"

    restored = service.restore(archive, new_generation_id="restored", journal_id="restore-journal")
    assert pointers.read() == restored
    assert restored.generation_id == "restored"
    layout, manifest = open_sealed_generation(
        project / "generations" / "restored",
        expected_generation_id="restored",
        expected_manifest_sha256=restored.manifest_sha256,
    )
    assert layout.generation_id == "restored"
    assert manifest.baseline_generation is None
    assert manifest.text.source_generation is None
    assert manifest.assets.source_generation is None
    control.release()


def test_backup_rejects_unsealed_or_mutated_generation(tmp_path: Path) -> None:
    project, control, _, service, source = _service(tmp_path)
    (project / "generations" / "g1" / "manifest.json").unlink()
    with pytest.raises((FileNotFoundError, ValueError)):
        service.create(tmp_path / "bad.urag", source=source)
    control.release()


def _rewrite_zip(source: Path, destination: Path, mutate) -> None:
    with zipfile.ZipFile(source, "r") as incoming, zipfile.ZipFile(destination, "w") as outgoing:
        for info in incoming.infolist():
            data = incoming.read(info.filename)
            replacement = mutate(info.filename, data)
            if replacement is not None:
                outgoing.writestr(info.filename, replacement)


def test_restore_rejects_malicious_paths_missing_components_and_digest_mismatch(tmp_path: Path) -> None:
    _, control, pointers, service, source = _service(tmp_path)
    archive = tmp_path / "backup.urag"
    service.create(archive, source=source)

    traversal = tmp_path / "traversal.urag"
    with zipfile.ZipFile(archive, "r") as incoming, zipfile.ZipFile(traversal, "w") as outgoing:
        for info in incoming.infolist():
            outgoing.writestr(info.filename, incoming.read(info.filename))
        outgoing.writestr("../escape", b"owned")
    with pytest.raises(ValueError, match="unsafe|path"):
        service.restore(traversal, new_generation_id="evil", journal_id="j-evil")
    assert not (tmp_path / "escape").exists()

    missing = tmp_path / "missing.urag"
    _rewrite_zip(archive, missing, lambda name, data: None if name.endswith("inventory.sqlite") and "asset-" not in name else data)
    with pytest.raises((FileNotFoundError, ValueError), match="missing|component"):
        service.restore(missing, new_generation_id="missing", journal_id="j-missing")

    corrupt = tmp_path / "corrupt.urag"
    _rewrite_zip(archive, corrupt, lambda name, data: data + b"tamper" if name.endswith("metadata/state.json") else data)
    with pytest.raises(ValueError, match="components|digest"):
        service.restore(corrupt, new_generation_id="corrupt", journal_id="j-corrupt")
    assert pointers.read() == source
    control.release()


def test_restore_rejects_windows_devices_and_case_collisions(tmp_path: Path) -> None:
    _, control, pointers, service, source = _service(tmp_path)
    archive = tmp_path / "backup.urag"
    service.create(archive, source=source)

    for filename, malicious_name in (("device.urag", "NUL.txt"), ("collision.urag", "MANIFEST.JSON")):
        malicious = tmp_path / filename
        with zipfile.ZipFile(archive, "r") as incoming, zipfile.ZipFile(malicious, "w") as outgoing:
            for info in incoming.infolist():
                outgoing.writestr(info.filename, incoming.read(info.filename))
            outgoing.writestr(malicious_name, b"malicious")
        with pytest.raises(ValueError, match="unsafe|colliding"):
            service.restore(malicious, new_generation_id=filename.removesuffix(".urag"), journal_id="j-malicious")
        assert pointers.read() == source
    control.release()


def test_restore_crash_before_atomic_activation_keeps_current(tmp_path: Path) -> None:
    project, control, pointers, service, source = _service(tmp_path)
    archive = tmp_path / "backup.urag"
    service.create(archive, source=source)

    crashing = control.backup_service(
        project_root=project,
        pointers=pointers,
        fault_injector=lambda point: (_ for _ in ()).throw(RuntimeError("crash"))
        if point == "restore_before_pointer_prepare" else None,
    )
    with pytest.raises(RuntimeError, match="crash"):
        crashing.restore(archive, new_generation_id="restored", journal_id="restore-journal")
    assert pointers.read() == source
    control.release()


def test_restore_enforces_archive_limits(tmp_path: Path) -> None:
    _, control, _, service, source = _service(tmp_path)
    archive = tmp_path / "backup.urag"
    service.create(archive, source=source)
    limited = service.with_limits(BackupLimits(max_files=1, max_file_bytes=1024, max_total_bytes=1024))
    with pytest.raises(ValueError, match="limit"):
        limited.restore(archive, new_generation_id="limited", journal_id="j-limited")
    control.release()
