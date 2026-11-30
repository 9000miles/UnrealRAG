from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from unreal_rag.contracts.canonical import canonical_json_bytes

_STATES = (
    "created",
    "building",
    "validating",
    "sealed",
    "storage_closed",
    "pointer_prepared",
    "pointer_replaced",
    "pointer_reread_verified",
    "journal_completed",
)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_RFC3339_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:(?:[0-5]\d)(?:\.\d+)?Z$")
_DURABILITY = frozenset({"best_effort"})
_PARTICIPATION = frozenset({"rebuild", "carry_forward", "canonical_empty"})
_SCOPE = frozenset({"all", "text", "assets"})
_MUTABLE_FIELDS = frozenset({"state", "state_sequence", "updated_at", "pointer_temp_sha256", "last_error_code"})


@dataclass(frozen=True, slots=True)
class JournalRecord:
    journal_id: str
    schema_version: int
    durability_level: str
    owner_epoch: int
    task_id: str
    candidate_generation: str
    previous_generation: str | None
    baseline_generation: str | None
    baseline_manifest_sha256: str | None
    build_scope: str
    text_participation: str
    asset_participation: str
    text_source_generation: str | None
    asset_source_generation: str | None
    text_source_manifest_sha256: str | None
    asset_source_manifest_sha256: str | None
    state: str
    state_sequence: int
    manifest_sha256: str
    text_inventory_sha256: str
    asset_inventory_sha256: str
    text_inventory_schema_version: int
    asset_inventory_schema_version: int
    candidate_path: str
    pointer_temp_sha256: str | None
    created_at: str
    updated_at: str
    last_error_code: str | None

    def __post_init__(self) -> None:
        if self.schema_version != 1 or self.state not in _STATES:
            raise ValueError("journal state is invalid")
        if self.state_sequence != _STATES.index(self.state) + 1:
            raise ValueError("journal state sequence is invalid")
        if (
            not isinstance(self.owner_epoch, int)
            or isinstance(self.owner_epoch, bool)
            or self.owner_epoch < 0
            or self.durability_level not in _DURABILITY
        ):
            raise ValueError("journal durability or fencing is invalid")
        if self.build_scope not in _SCOPE:
            raise ValueError("journal build scope is invalid")
        for value in (self.text_participation, self.asset_participation):
            if value not in _PARTICIPATION:
                raise ValueError("journal participation is invalid")
        if (self.baseline_generation is None) != (self.baseline_manifest_sha256 is None):
            raise ValueError("journal baseline authority is incomplete")
        for participation, generation, digest in (
            (self.text_participation, self.text_source_generation, self.text_source_manifest_sha256),
            (self.asset_participation, self.asset_source_generation, self.asset_source_manifest_sha256),
        ):
            if participation == "carry_forward":
                if not generation or not _digest(digest):
                    raise ValueError("journal carry-forward provenance is incomplete")
            elif generation is not None or digest is not None:
                raise ValueError("journal non-carry-forward source must be null")
        for value in (
            self.manifest_sha256,
            self.text_inventory_sha256,
            self.asset_inventory_sha256,
        ):
            if not _digest(value):
                raise ValueError("journal digest is invalid")
        for optional_digest in (
            self.baseline_manifest_sha256,
            self.text_source_manifest_sha256,
            self.asset_source_manifest_sha256,
            self.pointer_temp_sha256,
        ):
            if optional_digest is not None and not _digest(optional_digest):
                raise ValueError("journal optional digest is invalid")
        if not self.journal_id or not self.task_id or not self.candidate_generation:
            raise ValueError("journal identity is empty")
        if _RFC3339_UTC.fullmatch(self.created_at) is None or _RFC3339_UTC.fullmatch(self.updated_at) is None:
            raise ValueError("journal timestamp is invalid")
        if not self.candidate_path or Path(self.candidate_path).is_absolute() or ".." in Path(self.candidate_path).parts:
            raise ValueError("journal candidate path is invalid")

    def to_mapping(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, object]) -> JournalRecord:
        expected = set(cls.__dataclass_fields__)
        if set(raw) != expected:
            raise ValueError("journal fields are not closed")
        return cls(**dict(raw))  # type: ignore[arg-type]

    @classmethod
    def from_bytes(cls, data: bytes) -> JournalRecord:
        payload = data[:-1] if data.endswith(b"\n") else data
        if b"\n" in payload or not payload:
            raise ValueError("journal bytes must be canonical")
        try:
            raw = json.loads(payload.decode("utf-8"), object_pairs_hook=_closed_object, parse_constant=_reject_constant)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as exc:
            raise ValueError("journal bytes must be canonical") from exc
        if canonical_json_bytes(raw) != payload or not isinstance(raw, dict):
            raise ValueError("journal bytes must be canonical")
        return cls.from_mapping(raw)


class JournalStore:
    def __init__(self, root: Path, *, fault_injector: Callable[[str], None] | None = None) -> None:
        self.root = root
        self._fault = fault_injector or (lambda _point: None)

    def create(self, initial_record: JournalRecord) -> JournalRecord:
        if initial_record.state != "created" or initial_record.state_sequence != 1:
            raise ValueError("journal must start in created state")
        path = self._path(initial_record.journal_id)
        if path.exists():
            raise ValueError("journal already exists")
        self.root.mkdir(parents=True, exist_ok=True)
        return self._persist(path, initial_record)

    def read(self, journal_id: str) -> JournalRecord:
        return JournalRecord.from_bytes(self._path(journal_id).read_bytes())

    def transition(
        self,
        journal_id: str,
        expected_state: str,
        next_state: str,
        *,
        updated_at: str,
        pointer_temp_sha256: str | None = None,
        last_error_code: str | None = None,
        authority: JournalRecord | None = None,
    ) -> JournalRecord:
        current = self.read(journal_id)
        if current.state != expected_state:
            raise ValueError("journal state precondition failed")
        if _next_state(expected_state) != next_state:
            raise ValueError("journal transition is invalid")
        if authority is not None:
            for name in JournalRecord.__dataclass_fields__:
                if name not in _MUTABLE_FIELDS and getattr(authority, name) != getattr(current, name):
                    raise ValueError("journal frozen authority changed")
        candidate = replace(
            current,
            state=next_state,
            state_sequence=current.state_sequence + 1,
            updated_at=updated_at,
            pointer_temp_sha256=pointer_temp_sha256 if pointer_temp_sha256 is not None else current.pointer_temp_sha256,
            last_error_code=last_error_code,
        )
        return self._persist(self._path(journal_id), candidate)

    def _path(self, journal_id: str) -> Path:
        if not journal_id or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in journal_id):
            raise ValueError("journal id is invalid")
        return self.root / f"{journal_id}.json"

    def _persist(self, path: Path, record: JournalRecord) -> JournalRecord:
        data = canonical_json_bytes(record.to_mapping()) + b"\n"
        temporary = path.with_suffix(".json.tmp")
        with temporary.open("wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        self._fault("journal_after_flush")
        os.replace(temporary, path)
        self._fault("journal_after_replace")
        reread = JournalRecord.from_bytes(path.read_bytes())
        self._fault("journal_after_reread")
        if reread != record:
            raise ValueError("journal reread mismatch")
        return reread


def _digest(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _next_state(state: str) -> str | None:
    try:
        return _STATES[_STATES.index(state) + 1]
    except (ValueError, IndexError):
        return None


def _closed_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")
