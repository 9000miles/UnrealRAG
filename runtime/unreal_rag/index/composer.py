from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import cast

from pathlib import Path

from unreal_rag.index.generation import GenerationLayout
from unreal_rag.index.manifest import (
    GenerationManifest,
    LayerManifest,
    component_set_sha256,
    open_sealed_generation,
    write_sealed_manifest,
)
from unreal_rag.index.preview import (
    CandidateIsolation,
    PreviewContext,
    PreviewReceipt,
    validate_preview_stage,
)


class ComposerState(str, Enum):
    NEW = "new"
    BUILDING = "building"
    SEALED = "sealed"
    COMMIT_AUTHORIZED = "commit_authorized"
    TERMINATED = "terminated"


@dataclass(frozen=True, slots=True)
class SealedGeneration:
    layout: GenerationLayout
    manifest: GenerationManifest
    manifest_sha256: str


class CandidateComposer:
    """Only public state machine that binds preview authority to candidate sealing."""

    def __init__(
        self,
        *,
        receipt: PreviewReceipt,
        secret: bytes,
        context_provider: Callable[[], PreviewContext],
        now_provider: Callable[[], datetime],
        isolation: CandidateIsolation,
        candidate_root: Path,
        candidate_generation: str,
    ) -> None:
        self.receipt = receipt
        self._secret = secret
        self._context_provider = context_provider
        self._now_provider = now_provider
        self._isolation = isolation
        self._candidate_root = candidate_root
        self.candidate_generation = candidate_generation
        self.state = ComposerState.NEW
        self.layout: GenerationLayout | None = None
        self.sealed: SealedGeneration | None = None

    def _revalidate(self, stage: str) -> None:
        validate_preview_stage(
            stage,
            self.receipt,
            secret=self._secret,
            now=self._now_provider(),
            current=self._context_provider(),
            candidate_generation=self.candidate_generation,
            isolation=self._isolation,
        )

    def _isolate_and_raise(self, reason: str) -> None:
        self._isolation.isolate(self.candidate_generation, reason)
        self.state = ComposerState.TERMINATED
        raise ValueError(f"PREVIEW_STALE: {reason}")

    @staticmethod
    def _receipt_layer(receipt: PreviewReceipt, name: str) -> dict[str, object]:
        raw = receipt.text if name == "text" else receipt.assets
        return dict(raw)

    def _validate_manifest_authority(self, manifest: GenerationManifest) -> None:
        if (
            manifest.generation_id != self.candidate_generation
            or manifest.project_identity != self.receipt.project_identity
            or manifest.raw_engine_identity != self.receipt.raw_engine_identity
            or manifest.scope != self.receipt.scope
            or manifest.baseline_generation != self.receipt.baseline_generation
            or manifest.baseline_manifest_sha256 != self.receipt.baseline_manifest_sha256
            or manifest.owner_epoch != self.receipt.owner_epoch
        ):
            self._isolate_and_raise("manifest authority mismatch")
        for name, layer in (("text", manifest.text), ("assets", manifest.assets)):
            authority = self._receipt_layer(self.receipt, name)
            authority_contract_ids = cast(list[str], authority["contract_ids"])
            if (
                layer.participation != authority["participation"]
                or layer.source_generation != authority["source_generation"]
                or layer.source_manifest_sha256 != authority["source_manifest_sha256"]
                or layer.contract_ids != tuple(authority_contract_ids)
                or layer.inventory_schema_version != authority["inventory_schema_version"]
                or layer.config_sha256 != self.receipt.config_sha256
                or layer.freshness != authority["freshness"]
                or layer.completeness != authority["completeness"]
                or layer.indexed_epoch != authority["indexed_epoch"]
                or layer.observed_epoch != authority["observed_epoch"]
                or component_set_sha256(layer.candidate_components) != authority["component_sha256"]
            ):
                self._isolate_and_raise(f"{name} component authority mismatch")

    def begin(self) -> GenerationLayout:
        if self.state is not ComposerState.NEW:
            raise RuntimeError("candidate composer begin is out of order")
        try:
            self._revalidate("build_start")
            self.layout = GenerationLayout.create(
                self._candidate_root, generation_id=self.candidate_generation
            )
            self.state = ComposerState.BUILDING
            return self.layout
        except Exception:
            if self._isolation.isolated(self.candidate_generation):
                self.state = ComposerState.TERMINATED
            raise

    def seal(self, manifest: GenerationManifest) -> SealedGeneration:
        if self.state is not ComposerState.BUILDING or self.layout is None:
            raise RuntimeError("candidate must be building before seal")
        try:
            self._revalidate("seal")
            self._validate_manifest_authority(manifest)
            digest = write_sealed_manifest(self.layout, manifest)
            sealed = SealedGeneration(self.layout, manifest, digest)
            self.sealed = sealed
            self.state = ComposerState.SEALED
            return sealed
        except Exception:
            if self._isolation.isolated(self.candidate_generation):
                self.state = ComposerState.TERMINATED
            raise

    def authorize_pointer_commit(self, sealed: SealedGeneration) -> SealedGeneration:
        if self.state is not ComposerState.SEALED or sealed is not self.sealed:
            raise RuntimeError("only this composer's sealed generation may be committed")
        try:
            self._revalidate("pointer_commit")
            opened, parsed = open_sealed_generation(
                sealed.layout.root,
                expected_generation_id=self.candidate_generation,
                expected_manifest_sha256=sealed.manifest_sha256,
            )
            if opened.root != sealed.layout.root or parsed != sealed.manifest:
                self._isolate_and_raise("sealed generation changed")
            self._validate_manifest_authority(parsed)
            self.state = ComposerState.COMMIT_AUTHORIZED
            return sealed
        except Exception:
            if self._isolation.isolated(self.candidate_generation):
                self.state = ComposerState.TERMINATED
            raise
