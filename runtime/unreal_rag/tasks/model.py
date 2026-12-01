from __future__ import annotations

from dataclasses import dataclass, field

from unreal_rag.contracts.canonical import sha256_hex

_PARTICIPATIONS = frozenset({"rebuild", "carry_forward", "canonical_empty"})
_SCOPES = frozenset({"all", "text", "assets"})


@dataclass(frozen=True, slots=True)
class IndexTaskRequest:
    task_type: str
    project_identity: str
    preview_receipt_id: str
    scope: str
    baseline_generation: str | None
    text_participation: str
    text_source_generation: str | None
    asset_participation: str
    asset_source_generation: str | None
    request_sha256: str = field(init=False)

    def __post_init__(self) -> None:
        if self.task_type not in {"index_build", "index_reconcile"}:
            raise ValueError("invalid task_type")
        if not self.project_identity or not self.preview_receipt_id:
            raise ValueError("task identities must be non-empty")
        if self.scope not in _SCOPES:
            raise ValueError("invalid task scope")
        if self.text_participation not in _PARTICIPATIONS or self.asset_participation not in _PARTICIPATIONS:
            raise ValueError("invalid task participation")
        if self.scope == "all" and (self.text_participation != "rebuild" or self.asset_participation != "rebuild"):
            raise ValueError("scope all requires both layers to rebuild")
        if self.scope == "text" and (self.text_participation != "rebuild" or self.asset_participation == "rebuild"):
            raise ValueError("scope text participation mismatch")
        if self.scope == "assets" and (self.asset_participation != "rebuild" or self.text_participation == "rebuild"):
            raise ValueError("scope assets participation mismatch")
        if self.baseline_generation is None and "carry_forward" in {
            self.text_participation,
            self.asset_participation,
        }:
            raise ValueError("initial task cannot carry_forward without a baseline")
        for name, participation, source_generation in (
            ("text", self.text_participation, self.text_source_generation),
            ("assets", self.asset_participation, self.asset_source_generation),
        ):
            if participation == "carry_forward":
                if not self.baseline_generation or source_generation != self.baseline_generation:
                    raise ValueError(f"{name} carry_forward must bind the baseline generation")
            elif source_generation is not None:
                raise ValueError(f"{name} {participation} must not carry source generation")
        object.__setattr__(self, "request_sha256", sha256_hex(self.to_mapping()))

    def to_mapping(self) -> dict[str, object]:
        return {
            "task_type": self.task_type,
            "project_identity": self.project_identity,
            "preview_receipt_id": self.preview_receipt_id,
            "scope": self.scope,
            "baseline_generation": self.baseline_generation,
            "text": {"participation": self.text_participation, "source_generation": self.text_source_generation},
            "assets": {"participation": self.asset_participation, "source_generation": self.asset_source_generation},
        }


@dataclass(frozen=True, slots=True)
class IndexTask:
    task_id: str
    request_sha256: str
    task_type: str
    project_identity: str
    preview_receipt_id: str
    scope: str
    baseline_generation: str | None
    text_participation: str
    text_source_generation: str | None
    asset_participation: str
    asset_source_generation: str | None
    created_at: str
    status: str = "queued"
    phase: str = "queued"
    owner_epoch: int | None = None
    candidate_generation: str | None = None
    activation_state: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    cancel_requested: bool = False
    error_code: str | None = None
    progress_completed: int = 0
    progress_total: int = 0
    idempotency_key: str | None = None

    def __post_init__(self) -> None:
        required_strings = (
            self.task_id, self.request_sha256, self.task_type, self.project_identity,
            self.preview_receipt_id, self.scope, self.created_at,
        )
        if any(not isinstance(value, str) or not value for value in required_strings):
            raise ValueError("task string authority must be non-empty")
        request = IndexTaskRequest(
            task_type=self.task_type,
            project_identity=self.project_identity,
            preview_receipt_id=self.preview_receipt_id,
            scope=self.scope,
            baseline_generation=self.baseline_generation,
            text_participation=self.text_participation,
            text_source_generation=self.text_source_generation,
            asset_participation=self.asset_participation,
            asset_source_generation=self.asset_source_generation,
        )
        if self.request_sha256 != request.request_sha256:
            raise ValueError("task request authority does not match request_sha256")
        if self.status not in {
            "queued", "running", "validating", "activating", "cancel_requested",
            "completed", "cancelled", "failed",
        }:
            raise ValueError("invalid task status")
        if self.owner_epoch is not None and (
            not isinstance(self.owner_epoch, int) or isinstance(self.owner_epoch, bool) or self.owner_epoch < 0
        ):
            raise ValueError("invalid task owner epoch")
        running_phases = {"inventory", "indexing_text", "exporting_assets", "indexing_assets"}
        if self.status == "queued" and (
            self.phase != "queued" or self.started_at is not None or self.finished_at is not None
        ):
            raise ValueError("queued task state is incoherent")
        if self.status == "running" and (
            self.phase not in running_phases or self.started_at is None or self.finished_at is not None
        ):
            raise ValueError("running task state is incoherent")
        if self.status == "validating" and (
            self.phase != "validating" or self.started_at is None or self.finished_at is not None
        ):
            raise ValueError("validating task state is incoherent")
        if self.status == "activating" and (
            self.phase != "activating" or self.started_at is None or self.finished_at is not None
        ):
            raise ValueError("activating task state is incoherent")
        if self.status == "cancel_requested" and (
            self.phase != "cancelling" or self.finished_at is not None
        ):
            raise ValueError("cancel_requested task state is incoherent")
        if self.status == "completed" and (
            self.phase != "completed" or self.started_at is None or self.finished_at is None
        ):
            raise ValueError("completed task state is incoherent")
        if self.status == "cancelled" and (self.phase != "cancelled" or self.finished_at is None):
            raise ValueError("cancelled task state is incoherent")
        if self.status == "failed" and (
            self.phase != "failed" or self.started_at is None or self.finished_at is None or not self.error_code
        ):
            raise ValueError("failed task state is incoherent")
        if self.status in {"running", "validating", "activating", "completed"} and (
            self.owner_epoch is None or not self.candidate_generation
        ):
            raise ValueError("active or completed task requires worker fencing authority")
        if self.status != "failed" and self.error_code is not None:
            raise ValueError("error_code is only valid for failed tasks")
        activation_states = {
            "sealed", "storage_closed", "pointer_prepared", "pointer_replaced",
            "pointer_reread_verified", "journal_completed",
        }
        if self.status == "activating" and self.activation_state not in activation_states:
            raise ValueError("activating task requires a valid activation state")
        if self.status != "activating" and self.activation_state is not None:
            raise ValueError("activation state is only valid while activating")
        if self.status == "cancel_requested":
            object.__setattr__(self, "cancel_requested", True)
        elif self.cancel_requested:
            raise ValueError("cancel_requested flag must match task status")
        if self.idempotency_key is not None and not self.idempotency_key:
            raise ValueError("idempotency key must be non-empty when present")
        if self.started_at is not None and not self.started_at:
            raise ValueError("started_at must be non-empty when present")
        if self.finished_at is not None and not self.finished_at:
            raise ValueError("finished_at must be non-empty when present")
        if any(
            not isinstance(value, int) or isinstance(value, bool)
            for value in (self.progress_completed, self.progress_total)
        ):
            raise ValueError("task progress must use integers")
        if min(self.progress_completed, self.progress_total) < 0 or self.progress_completed > self.progress_total:
            raise ValueError("invalid task progress")

    @property
    def current_generation(self) -> str | None:
        return self.candidate_generation if self.status == "completed" else self.baseline_generation

    def to_mapping(self) -> dict[str, object]:
        result = {
            "schema_version": 1,
            "task_id": self.task_id,
            "task_type": self.task_type,
            "project_identity": self.project_identity,
            "status": self.status,
            "phase": self.phase,
            "progress": {"completed": self.progress_completed, "total": self.progress_total},
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "cancel_requested": self.cancel_requested,
            "error_code": self.error_code,
            "current_generation": self.current_generation,
            "candidate_generation": self.candidate_generation,
            "owner_epoch": self.owner_epoch,
            "scope": self.scope,
            "baseline_generation": self.baseline_generation,
            "text": {
                "participation": self.text_participation,
                "source_generation": self.text_source_generation,
            },
            "assets": {
                "participation": self.asset_participation,
                "source_generation": self.asset_source_generation,
            },
        }
        if self.status == "activating":
            result["activation_state"] = self.activation_state
        return result

    def to_persistent_mapping(self) -> dict[str, object]:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}

    @classmethod
    def from_persistent_mapping(cls, raw: dict[str, object]) -> IndexTask:
        if set(raw) != set(cls.__dataclass_fields__):
            raise ValueError("persistent task fields are not closed")
        return cls(**raw)  # type: ignore[arg-type]
