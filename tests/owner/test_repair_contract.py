from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.owner.recovery_policy import (
    RepairApplyRequest,
    RepairMediaState,
    RepairPreviewInput,
    RepairReceipt,
    RepairStateSnapshot,
    apply_repair_contract,
    preview_repair,
)
from unreal_rag.owner.windows_lock import WindowsOwnerLock


def _state() -> RepairStateSnapshot:
    digest = "a" * 64
    present = RepairMediaState("present", digest)
    missing = RepairMediaState("missing", None)
    corrupt = RepairMediaState("corrupt", digest)
    return RepairStateSnapshot(
        owner_state=present,
        tasks=present,
        journal=corrupt,
        current_pointer=present,
        pointer_temp=missing,
        candidate_manifest=present,
        generation_inventory=present,
        backup_inventory=present,
    )


def _preview_input() -> RepairPreviewInput:
    return RepairPreviewInput(
        project_identity="project-identity",
        root_file_id="root-file-id",
        owner_epoch=7,
        proven_historical_epochs=(2, 7, 5),
        state=_state(),
        readable_originals=("backup_inventory", "candidate_manifest", "current_pointer", "generation_inventory", "journal", "owner_state", "tasks"),
    )


def _receipt() -> RepairReceipt:
    return preview_repair(_preview_input(), nonce="nonce-1")


class _NoLockAuthority:
    pass


def _request(receipt: RepairReceipt | None = None, owner_authority: WindowsOwnerLock | None = None) -> RepairApplyRequest:
    receipt = receipt or _receipt()
    return RepairApplyRequest(
        receipt=receipt,
        confirmed_receipt_id=receipt.receipt_id,
        project_identity=receipt.project_identity,
        root_file_id=receipt.root_file_id,
        state_digest=receipt.state_digest,
        backups_completed=receipt.backup_originals,
        proposed_owner_epoch=receipt.new_owner_epoch,
        owner_authority=owner_authority,  # type: ignore[arg-type]
    )


def test_repair_preview_binds_complete_state_and_strictly_new_epoch() -> None:
    receipt = _receipt()
    assert receipt.project_identity == "project-identity"
    assert receipt.new_owner_epoch == 8
    assert "journal" in receipt.backup_originals
    changed = replace(_preview_input(), state=replace(_state(), journal=RepairMediaState("present", "b" * 64)))
    assert preview_repair(changed, nonce="nonce-1").receipt_id != receipt.receipt_id
    assert preview_repair(_preview_input(), nonce="nonce-2").receipt_id != receipt.receipt_id


def test_repair_preview_refuses_incomplete_or_invalid_state() -> None:
    request = _preview_input()
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        preview_repair(replace(request, readable_originals=("owner_state",)), nonce="nonce-1")
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        preview_repair(replace(request, state=replace(_state(), journal=RepairMediaState("present", "Z" * 64))), nonce="nonce-1")
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        preview_repair(replace(request, readable_originals=("owner_state", "owner_state")), nonce="nonce-1")


def test_repair_apply_requires_validated_receipt_confirmation_backup_and_lock(tmp_path: Path) -> None:
    lock = WindowsOwnerLock(tmp_path / "locks" / "owner.lock")
    lock.acquire(project_root=tmp_path)
    request = _request(owner_authority=lock)
    try:
        decision = apply_repair_contract(request)
        assert decision.allowed is True
        assert decision.owner_epoch == 8
        with pytest.raises(ValueError, match="REPAIR_RECEIPT_INVALID"):
            apply_repair_contract(replace(request, receipt=RepairReceipt(1, "attacker", "p", "r", "0" * 64, 0, (1 << 63) - 1, (), "n", "0" * 64)))
        with pytest.raises(ValueError, match="REPAIR_RECEIPT_STALE"):
            apply_repair_contract(replace(request, confirmed_receipt_id="0" * 64))
        with pytest.raises(ValueError, match="REPAIR_BACKUP_REQUIRED"):
            apply_repair_contract(replace(request, backups_completed=()))
        with pytest.raises(ValueError, match="PROJECT_OWNER_BUSY"):
            apply_repair_contract(replace(request, owner_authority=_NoLockAuthority()))  # type: ignore[arg-type]
    finally:
        lock.release()


def test_repair_apply_rejects_publicly_forged_receipt_and_structural_lock(tmp_path: Path) -> None:
    receipt = _receipt()
    forged = replace(receipt, nonce="forged", receipt_id="", authority_tag="0" * 64)
    forged = replace(forged, receipt_id=sha256_hex(forged.canonical_preimage()))
    with pytest.raises(ValueError, match="REPAIR_RECEIPT_INVALID"):
        apply_repair_contract(_request(forged))

    class StructuralAuthority:
        owner_lock_authority = object()

    with pytest.raises(ValueError, match="PROJECT_OWNER_BUSY"):
        apply_repair_contract(replace(_request(), owner_authority=StructuralAuthority()))  # type: ignore[arg-type]


def test_repair_apply_rejects_subclass_forged_lock() -> None:
    class ForgedLock(WindowsOwnerLock):
        def __init__(self) -> None:
            pass

        def assert_held(self) -> None:
            pass

    with pytest.raises(ValueError, match="PROJECT_OWNER_BUSY"):
        apply_repair_contract(replace(_request(), owner_authority=ForgedLock()))


def test_repair_apply_requires_real_held_windows_owner_lock(tmp_path: Path) -> None:
    lock_path = tmp_path / "locks" / "owner.lock"
    lock = WindowsOwnerLock(lock_path)
    lock.acquire(project_root=tmp_path)
    try:
        request = _request(owner_authority=lock)
        assert apply_repair_contract(request).allowed is True
    finally:
        lock.release()
    with pytest.raises(ValueError, match="PROJECT_OWNER_BUSY"):
        apply_repair_contract(request)


def test_repair_apply_rejects_epoch_not_strictly_greater(tmp_path: Path) -> None:
    lock = WindowsOwnerLock(tmp_path / "locks" / "owner.lock")
    lock.acquire(project_root=tmp_path)
    try:
        request = _request(owner_authority=lock)
        with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
            apply_repair_contract(replace(request, proposed_owner_epoch=request.receipt.proven_max_epoch))
    finally:
        lock.release()


def test_repair_contract_never_executes_storage_repair() -> None:
    assert not hasattr(_receipt(), "apply")
    assert not hasattr(_receipt(), "open_index")
