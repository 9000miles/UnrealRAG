from __future__ import annotations

import hashlib
import hmac
import re
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import cast

from unreal_rag.contracts.canonical import canonical_json_bytes, sha256_hex

_PARTICIPATIONS = frozenset({"rebuild", "carry_forward", "canonical_empty"})
_SCOPES = frozenset({"all", "text", "assets"})
_MODES = frozenset({"initial", "reconcile", "rebuild"})
_STAGES = frozenset({"build_start", "seal", "pointer_commit"})


class PreviewStaleError(ValueError):
    error_code = "PREVIEW_STALE"

    def __init__(self, reason: str, receipt_id: str) -> None:
        super().__init__(f"PREVIEW_STALE: {reason}")
        self.reason = reason
        self.receipt_id = receipt_id
        self.details = {"reason": reason, "receipt_id": receipt_id}


def _json_copy(value: object) -> object:
    import json

    return json.loads(canonical_json_bytes(value))


def _require_digest(value: str, name: str) -> None:
    if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
        raise ValueError(f"{name} must be a lowercase SHA-256 digest")


def _layer_copy(value: Mapping[str, object], name: str) -> dict[str, object]:
    copied = _json_copy(dict(value))
    if not isinstance(copied, dict):
        raise TypeError(f"{name} must be an object")
    required = {
        "participation",
        "source_generation",
        "source_manifest_sha256",
        "component_sha256",
        "inventory_schema_version",
        "contract_ids",
        "configured",
        "freshness",
        "completeness",
        "indexed_epoch",
        "observed_epoch",
    }
    if set(copied) != required:
        raise ValueError(f"{name} must be a closed layer context")
    if copied["participation"] not in _PARTICIPATIONS:
        raise ValueError(f"invalid {name} participation")
    participation = copied["participation"]
    source_generation = copied["source_generation"]
    source_digest = copied["source_manifest_sha256"]
    configured = copied["configured"]
    if not isinstance(configured, bool):
        raise TypeError(f"{name}.configured must be boolean")
    if participation == "rebuild":
        if source_generation is not None or source_digest is not None:
            raise ValueError(f"{name} rebuild must not carry source provenance")
        if not configured:
            raise ValueError(f"disabled {name} must use canonical_empty")
    elif participation == "carry_forward":
        if not configured:
            raise ValueError(f"disabled {name} must use canonical_empty")
        if not isinstance(source_generation, str) or not source_generation or not isinstance(source_digest, str):
            raise ValueError(f"{name} carry_forward requires complete source provenance")
    elif source_generation is not None or source_digest is not None:
        raise ValueError(f"{name} canonical_empty must not carry source provenance")
    _require_digest(str(copied["component_sha256"]), f"{name}.component_sha256")
    if source_digest is not None:
        _require_digest(source_digest, f"{name}.source_manifest_sha256")
    return copied


@dataclass(frozen=True, slots=True)
class PreviewContext:
    project_identity: str
    root_file_id: str
    config_sha256: str
    inventory_sha256: str
    raw_engine_identity: str
    contract_ids: tuple[str, ...]
    mode: str
    scope: str
    baseline_generation: str | None
    baseline_manifest_sha256: str | None
    owner_epoch: int
    capability_sha256: str
    estimate: Mapping[str, object]
    excluded: Mapping[str, object]
    text: Mapping[str, object]
    assets: Mapping[str, object]
    _canonical: dict[str, object] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.project_identity or not self.root_file_id or not self.raw_engine_identity:
            raise ValueError("preview identity fields must be non-empty")
        if self.mode not in _MODES or self.scope not in _SCOPES:
            raise ValueError("invalid preview mode or scope")
        for name in ("config_sha256", "inventory_sha256", "capability_sha256"):
            _require_digest(getattr(self, name), name)
        if (self.baseline_generation is None) != (self.baseline_manifest_sha256 is None):
            raise ValueError("baseline generation and manifest digest must be present together")
        if self.baseline_manifest_sha256 is not None:
            _require_digest(self.baseline_manifest_sha256, "baseline_manifest_sha256")
        if self.mode == "initial" and self.baseline_generation is not None:
            raise ValueError("initial preview must not have a baseline")
        if isinstance(self.owner_epoch, bool) or self.owner_epoch < 0:
            raise ValueError("owner_epoch must be a non-negative integer")
        if not self.contract_ids or tuple(sorted(set(self.contract_ids), key=str.encode)) != self.contract_ids:
            raise ValueError("contract_ids must be sorted and unique")
        text = _layer_copy(self.text, "text")
        assets = _layer_copy(self.assets, "assets")
        if self.scope == "all" and (text["participation"] != "rebuild" or assets["participation"] != "rebuild"):
            raise ValueError("scope all requires both layers to rebuild")
        if self.scope == "text" and (text["participation"] != "rebuild" or assets["participation"] == "rebuild"):
            raise ValueError("scope text participation mismatch")
        if self.scope == "assets" and (assets["participation"] != "rebuild" or text["participation"] == "rebuild"):
            raise ValueError("scope assets participation mismatch")
        for name, layer in (("text", text), ("assets", assets)):
            if layer["participation"] == "carry_forward":
                if self.baseline_generation is None:
                    raise ValueError(f"{name} carry_forward requires a baseline")
                if layer["source_generation"] != self.baseline_generation:
                    raise ValueError(f"{name} carry_forward must bind the baseline generation")
                if layer["source_manifest_sha256"] != self.baseline_manifest_sha256:
                    raise ValueError(f"{name} carry_forward must bind the baseline manifest")
        canonical = {
            "project_identity": self.project_identity,
            "root_file_id": self.root_file_id,
            "config_sha256": self.config_sha256,
            "inventory_sha256": self.inventory_sha256,
            "raw_engine_identity": self.raw_engine_identity,
            "contract_ids": list(self.contract_ids),
            "mode": self.mode,
            "scope": self.scope,
            "baseline_generation": self.baseline_generation,
            "baseline_manifest_sha256": self.baseline_manifest_sha256,
            "owner_epoch": self.owner_epoch,
            "capability_sha256": self.capability_sha256,
            "estimate": _json_copy(dict(self.estimate)),
            "excluded": _json_copy(dict(self.excluded)),
            "text": text,
            "assets": assets,
        }
        object.__setattr__(self, "_canonical", canonical)

    def to_mapping(self) -> dict[str, object]:
        copied = _json_copy(self._canonical)
        assert isinstance(copied, dict)
        return copied

    @property
    def context_sha256(self) -> str:
        return sha256_hex(self._canonical)


@dataclass(frozen=True, slots=True)
class PreviewReceipt:
    receipt_id: str
    created_at: str
    expires_at: str
    nonce: str
    signature: str
    context_sha256: str
    project_identity: str
    root_file_id: str
    config_sha256: str
    inventory_sha256: str
    raw_engine_identity: str
    contract_ids: tuple[str, ...]
    mode: str
    scope: str
    baseline_generation: str | None
    baseline_manifest_sha256: str | None
    owner_epoch: int
    capability_sha256: str
    estimate: Mapping[str, object]
    excluded: Mapping[str, object]
    text: Mapping[str, object]
    assets: Mapping[str, object]

    def _unsigned(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "receipt_id": self.receipt_id,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "nonce": self.nonce,
            "context_sha256": self.context_sha256,
            "project_identity": self.project_identity,
            "root_file_id": self.root_file_id,
            "config_sha256": self.config_sha256,
            "inventory_sha256": self.inventory_sha256,
            "raw_engine_identity": self.raw_engine_identity,
            "contract_ids": list(self.contract_ids),
            "mode": self.mode,
            "scope": self.scope,
            "baseline_generation": self.baseline_generation,
            "baseline_manifest_sha256": self.baseline_manifest_sha256,
            "owner_epoch": self.owner_epoch,
            "capability_sha256": self.capability_sha256,
            "estimate": _json_copy(dict(self.estimate)),
            "excluded": _json_copy(dict(self.excluded)),
            "text": _json_copy(dict(self.text)),
            "assets": _json_copy(dict(self.assets)),
        }

    def to_mapping(self) -> dict[str, object]:
        result = self._unsigned()
        result["signature"] = self.signature
        return result


def _timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("receipt timestamps must be timezone-aware")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


_RFC3339_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")


def _parse_timestamp(value: str) -> datetime:
    if _RFC3339_UTC.fullmatch(value) is None:
        raise PreviewStaleError("invalid timestamp", "unknown")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise PreviewStaleError("invalid timestamp", "unknown") from exc
    if parsed.tzinfo is None:
        raise PreviewStaleError("invalid timestamp", "unknown")
    return parsed.astimezone(UTC)


def _sign(unsigned: Mapping[str, object], secret: bytes) -> str:
    if len(secret) < 8:
        raise ValueError("receipt HMAC secret is too short")
    return hmac.new(secret, canonical_json_bytes(dict(unsigned)), hashlib.sha256).hexdigest()


def create_preview_receipt(
    context: PreviewContext,
    *,
    secret: bytes,
    created_at: datetime,
    expires_at: datetime,
    nonce: str,
) -> PreviewReceipt:
    if not nonce:
        raise ValueError("receipt nonce must be non-empty")
    if expires_at <= created_at:
        raise ValueError("receipt expiry must follow creation")
    data = context.to_mapping()
    base = PreviewReceipt(
        receipt_id=uuid.uuid4().hex,
        created_at=_timestamp(created_at),
        expires_at=_timestamp(expires_at),
        nonce=nonce,
        signature="",
        context_sha256=context.context_sha256,
        project_identity=context.project_identity,
        root_file_id=context.root_file_id,
        config_sha256=context.config_sha256,
        inventory_sha256=context.inventory_sha256,
        raw_engine_identity=context.raw_engine_identity,
        contract_ids=context.contract_ids,
        mode=context.mode,
        scope=context.scope,
        baseline_generation=context.baseline_generation,
        baseline_manifest_sha256=context.baseline_manifest_sha256,
        owner_epoch=context.owner_epoch,
        capability_sha256=context.capability_sha256,
        estimate=cast(Mapping[str, object], data["estimate"]),
        excluded=cast(Mapping[str, object], data["excluded"]),
        text=cast(Mapping[str, object], data["text"]),
        assets=cast(Mapping[str, object], data["assets"]),
    )
    return replace(base, signature=_sign(base._unsigned(), secret))


def _receipt_context(receipt: PreviewReceipt) -> PreviewContext:
    return PreviewContext(
        project_identity=receipt.project_identity,
        root_file_id=receipt.root_file_id,
        config_sha256=receipt.config_sha256,
        inventory_sha256=receipt.inventory_sha256,
        raw_engine_identity=receipt.raw_engine_identity,
        contract_ids=receipt.contract_ids,
        mode=receipt.mode,
        scope=receipt.scope,
        baseline_generation=receipt.baseline_generation,
        baseline_manifest_sha256=receipt.baseline_manifest_sha256,
        owner_epoch=receipt.owner_epoch,
        capability_sha256=receipt.capability_sha256,
        estimate=receipt.estimate,
        excluded=receipt.excluded,
        text=receipt.text,
        assets=receipt.assets,
    )


def validate_preview_receipt(
    receipt: PreviewReceipt,
    *,
    secret: bytes,
    now: datetime,
    current: PreviewContext,
) -> None:
    expected = _sign(receipt._unsigned(), secret)
    if not hmac.compare_digest(receipt.signature, expected):
        raise PreviewStaleError("signature mismatch", receipt.receipt_id)
    if now.tzinfo is None:
        raise PreviewStaleError("invalid timestamp", receipt.receipt_id)
    try:
        created_at = _parse_timestamp(receipt.created_at)
        expires_at = _parse_timestamp(receipt.expires_at)
    except PreviewStaleError as exc:
        raise PreviewStaleError("invalid timestamp", receipt.receipt_id) from exc
    if created_at >= expires_at:
        raise PreviewStaleError("invalid timestamp", receipt.receipt_id)
    try:
        receipt_context_sha256 = _receipt_context(receipt).context_sha256
    except (TypeError, ValueError) as exc:
        raise PreviewStaleError("receipt self-consistency mismatch", receipt.receipt_id) from exc
    if receipt_context_sha256 != receipt.context_sha256:
        raise PreviewStaleError("receipt self-consistency mismatch", receipt.receipt_id)
    if now.astimezone(UTC) >= expires_at:
        raise PreviewStaleError("receipt expired", receipt.receipt_id)
    if receipt.context_sha256 != current.context_sha256:
        raise PreviewStaleError("preview context changed", receipt.receipt_id)


class CandidateIsolation:
    def __init__(self) -> None:
        self._isolated: dict[str, str] = {}
        self._lock = threading.RLock()

    def isolate(self, candidate_generation: str, reason: str) -> None:
        with self._lock:
            self._isolated[candidate_generation] = reason

    def isolated(self, candidate_generation: str) -> bool:
        with self._lock:
            return candidate_generation in self._isolated


def validate_preview_stage(
    stage: str,
    receipt: PreviewReceipt,
    *,
    secret: bytes,
    now: datetime,
    current: PreviewContext,
    candidate_generation: str,
    isolation: CandidateIsolation,
) -> None:
    if stage not in _STAGES:
        raise ValueError("invalid preview validation stage")
    try:
        validate_preview_receipt(receipt, secret=secret, now=now, current=current)
    except PreviewStaleError as exc:
        isolation.isolate(candidate_generation, exc.reason)
        raise
