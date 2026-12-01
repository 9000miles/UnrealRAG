from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from unreal_rag.tasks.service import OwnerDecisionLock

from unreal_rag.contracts.canonical import canonical_json_bytes
from unreal_rag.index.journal import JournalRecord, JournalStore
from unreal_rag.index.manifest import GenerationManifest, open_sealed_generation
from unreal_rag.owner.service import OwnerLease

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_GENERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_DURABILITY = frozenset({"best_effort"})


def _validate_generation_id(generation_id: str) -> None:
    if (
        not _GENERATION_ID.fullmatch(generation_id)
        or generation_id in {".", ".."}
        or Path(generation_id).is_absolute()
        or len(Path(generation_id).parts) != 1
    ):
        raise ValueError("activation source generation identity is invalid")


def _controlled_generation_root(project_root: Path, generation_id: str) -> Path:
    _validate_generation_id(generation_id)
    real_project_root = project_root.resolve(strict=True)
    raw_generations_root = project_root / "generations"
    if (
        raw_generations_root.is_symlink()
        or raw_generations_root.is_junction()
        or raw_generations_root.resolve(strict=False) != real_project_root / "generations"
    ):
        raise ValueError("activation generations root is not controlled")
    generations_root = raw_generations_root.resolve(strict=False)
    source_root = raw_generations_root / generation_id
    try:
        resolved = source_root.resolve(strict=False)
        resolved.relative_to(generations_root)
    except (OSError, ValueError) as exc:
        raise ValueError("activation source generation escapes generations root") from exc
    if source_root.is_symlink() or source_root.is_junction() or resolved != source_root.absolute():
        raise ValueError("activation source generation path is not controlled")
    return source_root


@dataclass(frozen=True, slots=True)
class CurrentPointer:
    schema_version: int
    generation_id: str
    manifest_sha256: str
    owner_epoch: int
    journal_id: str
    durability_level: str

    def __post_init__(self) -> None:
        if self.schema_version != 1 or not self.generation_id or not self.journal_id:
            raise ValueError("current pointer identity is invalid")
        if (
            not isinstance(self.owner_epoch, int)
            or isinstance(self.owner_epoch, bool)
            or self.owner_epoch < 0
            or self.durability_level not in _DURABILITY
        ):
            raise ValueError("current pointer durability or fencing is invalid")
        if _SHA256.fullmatch(self.manifest_sha256) is None:
            raise ValueError("current pointer digest is invalid")

    def to_mapping(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, object]) -> CurrentPointer:
        if set(raw) != set(cls.__dataclass_fields__):
            raise ValueError("current pointer fields are not closed")
        return cls(**dict(raw))  # type: ignore[arg-type]

    @classmethod
    def from_bytes(cls, data: bytes) -> CurrentPointer:
        payload = data[:-1] if data.endswith(b"\n") else data
        if b"\n" in payload or not payload:
            raise ValueError("current pointer bytes must be canonical")
        try:
            raw = json.loads(payload.decode("utf-8"), object_pairs_hook=_closed_object, parse_constant=_reject_constant)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as exc:
            raise ValueError("current pointer bytes must be canonical") from exc
        if not isinstance(raw, dict) or canonical_json_bytes(raw) != payload:
            raise ValueError("current pointer bytes must be canonical")
        return cls.from_mapping(raw)


@dataclass(frozen=True, slots=True)
class CurrentPointerTemp:
    path: Path
    pointer: CurrentPointer
    sha256: str
    expected_previous: CurrentPointer | None


class CurrentPointerStore:
    def __init__(
        self,
        root: Path,
        *,
        fault_injector: Callable[[str], None] | None = None,
    ) -> None:
        self.root = root
        self.current_path = root / "current.json"
        self.temp_path = root / "current.json.tmp"
        self._fault = fault_injector or (lambda _point: None)

    def read(self) -> CurrentPointer | None:
        if not self.current_path.exists():
            return None
        return CurrentPointer.from_bytes(self.current_path.read_bytes())

    def prepare(
        self,
        candidate: CurrentPointer,
        *,
        expected_previous: CurrentPointer | None,
    ) -> CurrentPointerTemp:
        if self.read() != expected_previous:
            raise ValueError("current pointer baseline mismatch")
        self.root.mkdir(parents=True, exist_ok=True)
        data = canonical_json_bytes(candidate.to_mapping()) + b"\n"
        with self.temp_path.open("wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        self._fault("pointer_prepare_after_flush")
        reread = CurrentPointer.from_bytes(self.temp_path.read_bytes())
        self._fault("pointer_prepare_after_reread")
        if reread != candidate:
            raise ValueError("current pointer temp reread mismatch")
        return CurrentPointerTemp(
            self.temp_path,
            candidate,
            hashlib.sha256(data).hexdigest(),
            expected_previous,
        )

    def replace(
        self,
        temporary: CurrentPointerTemp,
        *,
        expected_previous: CurrentPointer | None,
    ) -> CurrentPointer:
        if temporary.path != self.temp_path or temporary.expected_previous != expected_previous:
            raise ValueError("current pointer baseline mismatch")
        if self.read() != expected_previous:
            raise ValueError("current pointer baseline mismatch")
        data = self.temp_path.read_bytes()
        if hashlib.sha256(data).hexdigest() != temporary.sha256:
            raise ValueError("current pointer temp digest mismatch")
        if CurrentPointer.from_bytes(data) != temporary.pointer:
            raise ValueError("current pointer temp canonical mismatch")
        os.replace(self.temp_path, self.current_path)
        self._fault("pointer_replace_after_replace")
        current = self.reread_and_verify(temporary.pointer)
        self._fault("pointer_replace_after_reread")
        return current

    def reread_and_verify(self, expected_candidate: CurrentPointer) -> CurrentPointer:
        current = self.read()
        if current != expected_candidate:
            raise ValueError("current pointer reread mismatch")
        return current

    def seed_for_test(self, pointer: CurrentPointer) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        data = canonical_json_bytes(pointer.to_mapping()) + b"\n"
        self.current_path.write_bytes(data)


def validate_activation_candidate(
    journal: JournalRecord,
    candidate: CurrentPointer,
    expected_previous: CurrentPointer | None,
    *,
    project_root: Path,
    canary_validator: Callable[[Path, GenerationManifest], None],
) -> int:
    previous_generation = None if expected_previous is None else expected_previous.generation_id
    for generation_id in (
        journal.candidate_generation,
        journal.baseline_generation,
        journal.text_source_generation,
        journal.asset_source_generation,
    ):
        if generation_id is not None:
            _validate_generation_id(generation_id)
    previous_manifest = None if expected_previous is None else expected_previous.manifest_sha256
    if (
        previous_generation != journal.baseline_generation
        or previous_manifest != journal.baseline_manifest_sha256
    ):
        raise ValueError("activation baseline no longer matches the journal")
    candidate_root = project_root / Path(journal.candidate_path)
    try:
        candidate_root.resolve(strict=False).relative_to(project_root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise ValueError("activation candidate escapes project root") from exc
    layout, manifest = open_sealed_generation(
        candidate_root,
        expected_generation_id=journal.candidate_generation,
        expected_manifest_sha256=journal.manifest_sha256,
    )
    if (
        candidate.generation_id != manifest.generation_id
        or candidate.manifest_sha256 != journal.manifest_sha256
        or manifest.owner_epoch != journal.owner_epoch
        or manifest.scope != journal.build_scope
        or manifest.baseline_generation != journal.baseline_generation
        or manifest.baseline_manifest_sha256 != journal.baseline_manifest_sha256
    ):
        raise ValueError("activation manifest authority mismatch")
    for name, layer, participation, source_generation, source_manifest in (
        (
            "text",
            manifest.text,
            journal.text_participation,
            journal.text_source_generation,
            journal.text_source_manifest_sha256,
        ),
        (
            "assets",
            manifest.assets,
            journal.asset_participation,
            journal.asset_source_generation,
            journal.asset_source_manifest_sha256,
        ),
    ):
        if (
            layer.participation != participation
            or layer.source_generation != source_generation
            or layer.source_manifest_sha256 != source_manifest
        ):
            raise ValueError(f"activation {name} provenance mismatch")
        if participation == "carry_forward":
            if source_generation is None or source_manifest is None or layer.source_component_sha256 is None:
                raise ValueError(f"activation {name} carry-forward provenance is incomplete")
            source_root = _controlled_generation_root(project_root, source_generation)
            _, source_generation_manifest = open_sealed_generation(
                source_root,
                expected_generation_id=source_generation,
                expected_manifest_sha256=source_manifest,
            )
            source_layer = source_generation_manifest.text if name == "text" else source_generation_manifest.assets
            source_components = {
                component_name: source_layer.candidate_components[component_name].physical_sha256
                for component_name in source_layer.candidate_components
            }
            if dict(layer.source_component_sha256) != source_components:
                raise ValueError(f"activation {name} carry-forward source components mismatch")
    if (
        manifest.text.candidate_components["inventory"].physical_sha256
        != journal.text_inventory_sha256
        or manifest.assets.candidate_components["inventory"].physical_sha256
        != journal.asset_inventory_sha256
        or manifest.text.inventory_schema_version != journal.text_inventory_schema_version
        or manifest.assets.inventory_schema_version != journal.asset_inventory_schema_version
    ):
        raise ValueError("activation inventory authority mismatch")
    canary_validator(layout.root, manifest)
    return manifest.owner_epoch


class ActivationCoordinator:
    _journals: JournalStore
    _pointers: CurrentPointerStore
    _owner_lease: OwnerLease
    _decision_lock: OwnerDecisionLock
    _capability: object
    _candidate_validator: Callable[[JournalRecord, CurrentPointer, CurrentPointer | None], int]

    def __init__(self, *args: object, **kwargs: object) -> None:
        raise TypeError("ActivationCoordinator must be created by OwnerTaskControl.activation_coordinator")

    @classmethod
    def _from_owner_control(
        cls,
        *,
        journals: JournalStore,
        pointers: CurrentPointerStore,
        owner_lease: OwnerLease,
        decision_lock: OwnerDecisionLock,
        capability: object,
        candidate_validator: Callable[[JournalRecord, CurrentPointer, CurrentPointer | None], int],
    ) -> ActivationCoordinator:
        coordinator = object.__new__(cls)
        coordinator._journals = journals
        coordinator._pointers = pointers
        coordinator._owner_lease = owner_lease
        coordinator._decision_lock = decision_lock
        coordinator._capability = capability
        coordinator._candidate_validator = candidate_validator
        return coordinator

    def _is_authorized(self, decision_lock: object, capability: object) -> bool:
        return self._decision_lock is decision_lock and self._capability is capability

    def activate(
        self,
        *,
        journal_id: str,
        expected_previous: CurrentPointer | None,
        candidate: CurrentPointer,
        timestamp_provider: Callable[[], str],
        state_observer: Callable[[JournalRecord], None] | None = None,
    ) -> JournalRecord:
        with self._decision_lock:
            return self._activate_locked(
                journal_id=journal_id,
                expected_previous=expected_previous,
                candidate=candidate,
                timestamp_provider=timestamp_provider,
                state_observer=state_observer,
            )

    def _activate_locked(
        self,
        *,
        journal_id: str,
        expected_previous: CurrentPointer | None,
        candidate: CurrentPointer,
        timestamp_provider: Callable[[], str],
        state_observer: Callable[[JournalRecord], None] | None = None,
    ) -> JournalRecord:
        self._owner_lease.validate_active()
        journal = self._journals.read(journal_id)
        if self._owner_lease.owner_epoch != journal.owner_epoch:
            raise ValueError("owner epoch fencing authority mismatch")
        if journal.state != "storage_closed":
            raise ValueError("journal is not ready for pointer activation")
        if candidate.journal_id != journal.journal_id:
            raise ValueError("current pointer journal authority mismatch")
        if candidate.generation_id != journal.candidate_generation:
            raise ValueError("current pointer generation authority mismatch")
        if candidate.manifest_sha256 != journal.manifest_sha256:
            raise ValueError("current pointer manifest authority mismatch")
        if candidate.owner_epoch != journal.owner_epoch:
            raise ValueError("current pointer fencing authority mismatch")
        if candidate.durability_level != journal.durability_level:
            raise ValueError("current pointer durability authority mismatch")
        previous_generation = None if expected_previous is None else expected_previous.generation_id
        if journal.previous_generation != previous_generation:
            raise ValueError("current pointer baseline authority mismatch")
        validated_manifest_epoch = self._candidate_validator(journal, candidate, expected_previous)
        self._validate_commit_fence(journal, candidate, validated_manifest_epoch)

        temporary = self._pointers.prepare(candidate, expected_previous=expected_previous)
        journal = self._journals.transition(
            journal_id,
            "storage_closed",
            "pointer_prepared",
            updated_at=timestamp_provider(),
            pointer_temp_sha256=temporary.sha256,
        )
        if state_observer is not None:
            state_observer(journal)
        self._validate_commit_fence(journal, candidate, validated_manifest_epoch)
        self._pointers.replace(temporary, expected_previous=expected_previous)
        journal = self._journals.transition(
            journal_id,
            "pointer_prepared",
            "pointer_replaced",
            updated_at=timestamp_provider(),
        )
        if state_observer is not None:
            state_observer(journal)
        self._pointers.reread_and_verify(candidate)
        journal = self._journals.transition(
            journal_id,
            "pointer_replaced",
            "pointer_reread_verified",
            updated_at=timestamp_provider(),
        )
        if state_observer is not None:
            state_observer(journal)
        journal = self._journals.transition(
            journal_id,
            "pointer_reread_verified",
            "journal_completed",
            updated_at=timestamp_provider(),
        )
        if state_observer is not None:
            state_observer(journal)
        return journal

    def _validate_commit_fence(
        self,
        journal: JournalRecord,
        candidate: CurrentPointer,
        validated_manifest_epoch: int,
    ) -> None:
        self._owner_lease.validate_active()
        if not (
            self._owner_lease.owner_epoch
            == journal.owner_epoch
            == candidate.owner_epoch
            == validated_manifest_epoch
        ):
            raise ValueError("owner epoch fencing authority mismatch")


def _closed_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")
