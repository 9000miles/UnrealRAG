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

    def to_mapping(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "task_id": self.task_id,
            "task_type": self.task_type,
            "project_identity": self.project_identity,
            "status": self.status,
            "phase": self.phase,
            "progress": {"completed": 0, "total": 0},
            "created_at": self.created_at,
            "started_at": None,
            "finished_at": None,
            "cancel_requested": False,
            "error_code": None,
            "current_generation": self.baseline_generation,
            "candidate_generation": None,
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
