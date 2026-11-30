from __future__ import annotations

import hmac
import re
import secrets
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Literal, Mapping

from unreal_rag.contracts.canonical import canonical_json_bytes, sha256_hex
from unreal_rag.owner.windows_lock import WindowsOwnerLock, validate_active_owner_lock

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RECEIPT_AUTHORITY_KEY = secrets.token_bytes(32)
_METADATA_MEDIA = frozenset(
    {
        "journal",
        "tasks",
        "current_pointer",
        "pointer_temp",
        "candidate_manifest",
        "generation_directories_read_only",
    }
)
_CANDIDATE_MEDIA = _METADATA_MEDIA | {"candidate_components_read_only"}
_JOURNAL_ACTIONS = {
    "created": "discard_candidate_and_requeue",
    "building": "quarantine_candidate_and_fail_task",
    "validating": "validate_candidate_from_start",
    "sealed": "verify_sealed_candidate",
    "storage_closed": "prepare_pointer",
    "pointer_prepared": "replace_pointer",
    "pointer_replaced": "reread_pointer",
    "pointer_reread_verified": "complete_journal_then_task",
    "journal_completed": "complete_matching_task",
}
_ALLOWED_TASK_STATUS = {
    "created": frozenset({"queued"}),
    "building": frozenset({"running"}),
    "validating": frozenset({"validating"}),
    "sealed": frozenset({"activating"}),
    "storage_closed": frozenset({"activating"}),
    "pointer_prepared": frozenset({"activating"}),
    "pointer_replaced": frozenset({"activating"}),
    "pointer_reread_verified": frozenset({"activating"}),
    "journal_completed": frozenset({"activating", "completed"}),
}
_SEALED_STATES = frozenset(
    {"sealed", "storage_closed", "pointer_prepared", "pointer_replaced", "pointer_reread_verified", "journal_completed"}
)
_CANDIDATE_OPEN_STATES = frozenset({"validating", "sealed"})
_PARTICIPATION = frozenset({"rebuild", "carry_forward", "canonical_empty"})
_REQUIRED_REPAIR_MEDIA = (
    "owner_state",
    "tasks",
    "journal",
    "current_pointer",
    "pointer_temp",
    "candidate_manifest",
    "generation_inventory",
    "backup_inventory",
)


@dataclass(frozen=True, slots=True)
class RecoverySnapshot:
    task_id: str
    journal_task_id: str
    task_status: str
    task_candidate_generation: str
    task_current_generation: str | None
    journal_state: str
    journal_state_sequence: int
    highest_journal_state_sequence: int
    journal_candidate_generation: str
    journal_manifest_sha256: str
    journal_baseline_generation: str | None
    journal_baseline_manifest_sha256: str | None
    journal_build_scope: str
    journal_text_participation: str
    journal_asset_participation: str
    journal_text_source_generation: str | None
    journal_text_source_manifest_sha256: str | None
    journal_asset_source_generation: str | None
    journal_asset_source_manifest_sha256: str | None
    journal_candidate_path_generation: str
    journal_pointer_temp_sha256: str | None
    current_generation: str | None
    current_manifest_sha256: str | None
    candidate_manifest_state: str
    candidate_manifest_generation: str
    candidate_manifest_sha256: str
    candidate_manifest_build_scope: str
    candidate_text_participation: str
    candidate_asset_participation: str
    candidate_text_source_generation: str | None
    candidate_text_source_manifest_sha256: str | None
    candidate_asset_source_generation: str | None
    candidate_asset_source_manifest_sha256: str | None
    candidate_path_generation: str
    pointer_temp_sha256: str | None


@dataclass(frozen=True, slots=True)
class RecoveryDecision:
    action: str
    allowed_media: frozenset[str]
    accept_queries: bool = False
    accept_new_tasks: bool = False
    start_workers: bool = False


def _source_provenance_valid(participation: str, generation: str | None, digest: str | None) -> bool:
    if participation == "carry_forward":
        return bool(generation) and _is_sha256(digest)
    return generation is None and digest is None


def _snapshot_authority_valid(snapshot: RecoverySnapshot) -> bool:
    state = snapshot.journal_state
    sealed_expected = state in _SEALED_STATES
    return (
        state in _JOURNAL_ACTIONS
        and snapshot.task_status in _ALLOWED_TASK_STATUS[state]
        and bool(snapshot.task_id)
        and snapshot.task_id == snapshot.journal_task_id
        and snapshot.task_candidate_generation == snapshot.journal_candidate_generation
        and snapshot.journal_state_sequence > 0
        and snapshot.journal_state_sequence == snapshot.highest_journal_state_sequence
        and snapshot.journal_candidate_generation == snapshot.candidate_manifest_generation
        and snapshot.journal_candidate_generation == snapshot.journal_candidate_path_generation
        and snapshot.journal_candidate_generation == snapshot.candidate_path_generation
        and _is_sha256(snapshot.journal_manifest_sha256)
        and snapshot.journal_manifest_sha256 == snapshot.candidate_manifest_sha256
        and snapshot.candidate_manifest_state == ("sealed" if sealed_expected else "unsealed")
        and snapshot.journal_build_scope == snapshot.candidate_manifest_build_scope
        and snapshot.journal_build_scope in {"all", "text", "asset"}
        and snapshot.journal_text_participation == snapshot.candidate_text_participation
        and snapshot.journal_asset_participation == snapshot.candidate_asset_participation
        and snapshot.journal_text_participation in _PARTICIPATION
        and snapshot.journal_asset_participation in _PARTICIPATION
        and snapshot.journal_text_source_generation == snapshot.candidate_text_source_generation
        and snapshot.journal_text_source_manifest_sha256 == snapshot.candidate_text_source_manifest_sha256
        and snapshot.journal_asset_source_generation == snapshot.candidate_asset_source_generation
        and snapshot.journal_asset_source_manifest_sha256 == snapshot.candidate_asset_source_manifest_sha256
        and _source_provenance_valid(
            snapshot.journal_text_participation,
            snapshot.journal_text_source_generation,
            snapshot.journal_text_source_manifest_sha256,
        )
        and _source_provenance_valid(
            snapshot.journal_asset_participation,
            snapshot.journal_asset_source_generation,
            snapshot.journal_asset_source_manifest_sha256,
        )
    )


def _baseline_matches(snapshot: RecoverySnapshot) -> bool:
    return (
        snapshot.current_generation == snapshot.journal_baseline_generation
        and snapshot.current_manifest_sha256 == snapshot.journal_baseline_manifest_sha256
        and (snapshot.current_generation is None or _is_sha256(snapshot.current_manifest_sha256))
    )


def _candidate_matches_current(snapshot: RecoverySnapshot) -> bool:
    return (
        snapshot.current_generation == snapshot.journal_candidate_generation
        and snapshot.current_manifest_sha256 == snapshot.journal_manifest_sha256
    )


def decide_recovery(snapshot: RecoverySnapshot) -> RecoveryDecision:
    if not _snapshot_authority_valid(snapshot):
        return RecoveryDecision("repair_required", _METADATA_MEDIA)
    state = snapshot.journal_state
    if state in {"created", "building", "validating", "sealed", "storage_closed", "pointer_prepared"} and not _baseline_matches(snapshot):
        return RecoveryDecision("repair_required", _METADATA_MEDIA)
    if state == "pointer_prepared" and (
        not _is_sha256(snapshot.journal_pointer_temp_sha256)
        or snapshot.pointer_temp_sha256 != snapshot.journal_pointer_temp_sha256
    ):
        return RecoveryDecision("rewrite_pointer_temp_then_replace", _METADATA_MEDIA)
    if state == "pointer_replaced":
        if snapshot.journal_pointer_temp_sha256 != snapshot.pointer_temp_sha256 or not _is_sha256(snapshot.pointer_temp_sha256):
            return RecoveryDecision("repair_required", _METADATA_MEDIA)
        if _candidate_matches_current(snapshot):
            action = "reread_pointer"
        elif _baseline_matches(snapshot):
            action = "replace_pointer"
        else:
            return RecoveryDecision("repair_required", _METADATA_MEDIA)
    elif state in {"pointer_reread_verified", "journal_completed"}:
        if not _candidate_matches_current(snapshot):
            return RecoveryDecision("repair_required", _METADATA_MEDIA)
        if state == "journal_completed" and snapshot.task_status == "completed" and snapshot.task_current_generation != snapshot.journal_candidate_generation:
            return RecoveryDecision("repair_required", _METADATA_MEDIA)
        action = _JOURNAL_ACTIONS[state]
    else:
        action = _JOURNAL_ACTIONS[state]
    media = _CANDIDATE_MEDIA if state in _CANDIDATE_OPEN_STATES else _METADATA_MEDIA
    return RecoveryDecision(action, media)


MediaStatus = Literal["present", "missing", "unreadable", "corrupt"]


@dataclass(frozen=True, slots=True)
class RepairMediaState:
    status: MediaStatus
    sha256: str | None

    def __post_init__(self) -> None:
        if self.status not in {"present", "missing", "unreadable", "corrupt"}:
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        if self.status in {"present", "corrupt"}:
            if not _is_sha256(self.sha256):
                raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        elif self.sha256 is not None:
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")

    @property
    def readable(self) -> bool:
        return self.sha256 is not None

    def to_mapping(self) -> dict[str, object]:
        return {"status": self.status, "sha256": self.sha256}


@dataclass(frozen=True, slots=True)
class RepairStateSnapshot:
    owner_state: RepairMediaState
    tasks: RepairMediaState
    journal: RepairMediaState
    current_pointer: RepairMediaState
    pointer_temp: RepairMediaState
    candidate_manifest: RepairMediaState
    generation_inventory: RepairMediaState
    backup_inventory: RepairMediaState

    def to_mapping(self) -> dict[str, object]:
        return {name: getattr(self, name).to_mapping() for name in _REQUIRED_REPAIR_MEDIA}


@dataclass(frozen=True, slots=True)
class RepairPreviewInput:
    project_identity: str
    root_file_id: str
    owner_epoch: int | None
    proven_historical_epochs: tuple[int, ...]
    state: RepairStateSnapshot
    readable_originals: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RepairReceipt:
    schema_version: int
    receipt_id: str
    project_identity: str
    root_file_id: str
    state_digest: str
    proven_max_epoch: int
    new_owner_epoch: int
    backup_originals: tuple[str, ...]
    nonce: str
    authority_tag: str

    def canonical_preimage(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "project_identity": self.project_identity,
            "root_file_id": self.root_file_id,
            "state_digest": self.state_digest,
            "proven_max_epoch": self.proven_max_epoch,
            "new_owner_epoch": self.new_owner_epoch,
            "backup_originals": list(self.backup_originals),
            "nonce": self.nonce,
        }


@dataclass(frozen=True, slots=True)
class RepairApplyRequest:
    receipt: RepairReceipt
    confirmed_receipt_id: str
    project_identity: str
    root_file_id: str
    state_digest: str
    backups_completed: tuple[str, ...]
    proposed_owner_epoch: int
    owner_authority: WindowsOwnerLock


@dataclass(frozen=True, slots=True)
class RepairDecision:
    allowed: bool
    owner_epoch: int
    backup_originals: tuple[str, ...]


def preview_repair(request: RepairPreviewInput, *, nonce: str) -> RepairReceipt:
    if not request.project_identity or not request.root_file_id or not nonce:
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
    epochs = request.proven_historical_epochs + (() if request.owner_epoch is None else (request.owner_epoch,))
    if not epochs or any(not _valid_epoch(epoch) for epoch in epochs):
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
    proven_max = max(epochs)
    if proven_max >= (1 << 63) - 1:
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
    originals = request.readable_originals
    if any(not original or original.strip() != original for original in originals) or len(set(originals)) != len(originals):
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
    backups = tuple(sorted(originals))
    readable = tuple(sorted(name for name in _REQUIRED_REPAIR_MEDIA if getattr(request.state, name).readable))
    if backups != readable:
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
    state_digest = sha256_hex({"schema_version": 1, "media": request.state.to_mapping()})
    provisional = RepairReceipt(
        schema_version=1,
        receipt_id="",
        project_identity=request.project_identity,
        root_file_id=request.root_file_id,
        state_digest=state_digest,
        proven_max_epoch=proven_max,
        new_owner_epoch=proven_max + 1,
        backup_originals=backups,
        nonce=nonce,
        authority_tag="",
    )
    receipt_id = sha256_hex(provisional.canonical_preimage())
    authority_tag = _receipt_authority_tag(provisional.canonical_preimage())
    return replace(provisional, receipt_id=receipt_id, authority_tag=authority_tag)


def apply_repair_contract(request: RepairApplyRequest) -> RepairDecision:
    receipt = request.receipt
    valid_receipt = (
        receipt.schema_version == 1
        and _is_sha256(receipt.state_digest)
        and _valid_epoch(receipt.proven_max_epoch)
        and _valid_epoch(receipt.new_owner_epoch)
        and receipt.new_owner_epoch == receipt.proven_max_epoch + 1
        and bool(receipt.nonce)
        and tuple(sorted(set(receipt.backup_originals))) == receipt.backup_originals
        and _is_sha256(receipt.receipt_id)
        and receipt.receipt_id == sha256_hex(receipt.canonical_preimage())
        and hmac.compare_digest(receipt.authority_tag, _receipt_authority_tag(receipt.canonical_preimage()))
    )
    if not valid_receipt:
        raise ValueError("REPAIR_RECEIPT_INVALID")
    if (
        request.confirmed_receipt_id != receipt.receipt_id
        or request.project_identity != receipt.project_identity
        or request.root_file_id != receipt.root_file_id
        or request.state_digest != receipt.state_digest
    ):
        raise ValueError("REPAIR_RECEIPT_STALE")
    if tuple(sorted(set(request.backups_completed))) != receipt.backup_originals:
        raise ValueError("REPAIR_BACKUP_REQUIRED")
    if request.proposed_owner_epoch != receipt.new_owner_epoch:
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
    validate_active_owner_lock(request.owner_authority)
    return RepairDecision(True, request.proposed_owner_epoch, receipt.backup_originals)


def _receipt_authority_tag(preimage: Mapping[str, object]) -> str:
    return hmac.digest(_RECEIPT_AUTHORITY_KEY, canonical_json_bytes(preimage), "sha256").hex()


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256_RE.fullmatch(value) is not None


def _valid_epoch(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < (1 << 63)


RECOVERY_ALLOWED_MEDIA: Mapping[str, frozenset[str]] = MappingProxyType(
    {"metadata_only": _METADATA_MEDIA, "candidate_read_only": _CANDIDATE_MEDIA}
)
