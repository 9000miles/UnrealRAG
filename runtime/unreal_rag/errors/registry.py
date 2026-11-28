from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType


class ErrorCode(StrEnum):
    INVALID_REQUEST = "INVALID_REQUEST"
    UNSUPPORTED_SCHEMA_VERSION = "UNSUPPORTED_SCHEMA_VERSION"
    PROJECT_NOT_FOUND = "PROJECT_NOT_FOUND"
    PROJECT_AMBIGUOUS = "PROJECT_AMBIGUOUS"
    UPROJECT_INVALID = "UPROJECT_INVALID"
    ENGINE_IDENTITY_MISSING = "ENGINE_IDENTITY_MISSING"
    ENGINE_IDENTITY_INVALID = "ENGINE_IDENTITY_INVALID"
    ENGINE_IDENTITY_CHANGED = "ENGINE_IDENTITY_CHANGED"
    UE_MCP_UNAVAILABLE = "UE_MCP_UNAVAILABLE"
    UE_MCP_PROJECT_MISMATCH = "UE_MCP_PROJECT_MISMATCH"
    UE_MCP_CAPABILITY_MISSING = "UE_MCP_CAPABILITY_MISSING"
    ASSET_EXPORT_PARTIAL = "ASSET_EXPORT_PARTIAL"
    ASSET_TYPE_UNSUPPORTED = "ASSET_TYPE_UNSUPPORTED"
    ASSET_SCOPE_DISABLED = "ASSET_SCOPE_DISABLED"
    EDITOR_UNSAVED_CHANGES = "EDITOR_UNSAVED_CHANGES"
    PROJECT_CONFIG_MISSING = "PROJECT_CONFIG_MISSING"
    PROJECT_CONFIG_INVALID = "PROJECT_CONFIG_INVALID"
    CONFIG_RECEIPT_STALE = "CONFIG_RECEIPT_STALE"
    PREVIEW_STALE = "PREVIEW_STALE"
    PROJECT_INDEX_MISSING = "PROJECT_INDEX_MISSING"
    PROJECT_INDEX_INCOMPATIBLE = "PROJECT_INDEX_INCOMPATIBLE"
    PROJECT_OWNER_BUSY = "PROJECT_OWNER_BUSY"
    PROJECT_OWNER_RECOVERY_REQUIRED = "PROJECT_OWNER_RECOVERY_REQUIRED"
    PROJECT_TASK_CONFLICT = "PROJECT_TASK_CONFLICT"
    TASK_NOT_FOUND = "TASK_NOT_FOUND"
    TASK_CANCEL_TOO_LATE = "TASK_CANCEL_TOO_LATE"
    ENGINE_INDEX_NOT_FOUND = "ENGINE_INDEX_NOT_FOUND"
    ENGINE_IDENTITY_CORRUPT = "ENGINE_IDENTITY_CORRUPT"
    ENGINE_CONTRACT_MISMATCH = "ENGINE_CONTRACT_MISMATCH"
    CENTER_UNAVAILABLE = "CENTER_UNAVAILABLE"
    CENTER_TIMEOUT = "CENTER_TIMEOUT"
    RESOURCE_LIMIT_EXCEEDED = "RESOURCE_LIMIT_EXCEEDED"
    IDEMPOTENCY_KEY_CONFLICT = "IDEMPOTENCY_KEY_CONFLICT"
    RUNTIME_INDEX_INCOMPATIBLE = "RUNTIME_INDEX_INCOMPATIBLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


@dataclass(frozen=True, slots=True)
class ErrorDefinition:
    code: str
    http_status: int
    retryable: bool
    detail_fields: frozenset[str]

    def validate_details(self, details: Mapping[str, object]) -> None:
        unknown = set(details) - self.detail_fields
        if unknown:
            raise ValueError(f"unknown error detail for {self.code}: {min(unknown)}")


# Single machine authority. Every field is explicit: no fallbacks may silently assign
# a client status to a new server error or make a permanent failure retryable.
_ROWS: tuple[tuple[ErrorCode, int, bool, tuple[str, ...]], ...] = (
    (ErrorCode.INVALID_REQUEST, 422, False, ("field", "reason")),
    (ErrorCode.UNSUPPORTED_SCHEMA_VERSION, 400, False, ("received_version", "supported_versions")),
    (ErrorCode.PROJECT_NOT_FOUND, 404, False, ("project_root",)),
    (ErrorCode.PROJECT_AMBIGUOUS, 409, False, ("candidates",)),
    (ErrorCode.UPROJECT_INVALID, 422, False, ("uproject_relative_path", "reason")),
    (ErrorCode.ENGINE_IDENTITY_MISSING, 422, False, ("association_file",)),
    (ErrorCode.ENGINE_IDENTITY_INVALID, 422, False, ("reason",)),
    (ErrorCode.ENGINE_IDENTITY_CHANGED, 409, False, ("expected_identity", "actual_identity")),
    (ErrorCode.UE_MCP_UNAVAILABLE, 503, True, ("state",)),
    (ErrorCode.UE_MCP_PROJECT_MISMATCH, 409, False, ("expected_project_identity", "actual_project_identity")),
    (ErrorCode.UE_MCP_CAPABILITY_MISSING, 422, False, ("capability_ids",)),
    (ErrorCode.ASSET_EXPORT_PARTIAL, 422, False, ("asset_types", "reason_codes")),
    (ErrorCode.ASSET_TYPE_UNSUPPORTED, 422, False, ("asset_types",)),
    (ErrorCode.ASSET_SCOPE_DISABLED, 422, False, ("scope",)),
    (ErrorCode.EDITOR_UNSAVED_CHANGES, 409, False, ("object_paths",)),
    (ErrorCode.PROJECT_CONFIG_MISSING, 404, False, ("config_relative_path",)),
    (ErrorCode.PROJECT_CONFIG_INVALID, 422, False, ("field", "reason")),
    (ErrorCode.CONFIG_RECEIPT_STALE, 409, False, ("receipt_id",)),
    (ErrorCode.PREVIEW_STALE, 409, False, ("receipt_id", "reason")),
    (ErrorCode.PROJECT_INDEX_MISSING, 404, False, ("project_identity",)),
    (ErrorCode.PROJECT_INDEX_INCOMPATIBLE, 409, False, ("contract_ids",)),
    (ErrorCode.PROJECT_OWNER_BUSY, 409, True, ("retry_after_seconds",)),
    (ErrorCode.PROJECT_OWNER_RECOVERY_REQUIRED, 503, False, ("journal_state",)),
    (ErrorCode.PROJECT_TASK_CONFLICT, 409, False, ("task_id",)),
    (ErrorCode.TASK_NOT_FOUND, 404, False, ("task_id",)),
    (ErrorCode.TASK_CANCEL_TOO_LATE, 409, False, ("task",)),
    (ErrorCode.ENGINE_INDEX_NOT_FOUND, 404, False, ("raw_engine_identity",)),
    (ErrorCode.ENGINE_IDENTITY_CORRUPT, 503, False, ("reason",)),
    (ErrorCode.ENGINE_CONTRACT_MISMATCH, 409, False, ("expected_contract_ids", "actual_contract_ids")),
    (ErrorCode.CENTER_UNAVAILABLE, 503, True, ("state",)),
    (ErrorCode.CENTER_TIMEOUT, 504, True, ("deadline_ms",)),
    (ErrorCode.RESOURCE_LIMIT_EXCEEDED, 413, False, ("limit", "actual")),
    (ErrorCode.IDEMPOTENCY_KEY_CONFLICT, 409, False, ("idempotency_key",)),
    (ErrorCode.RUNTIME_INDEX_INCOMPATIBLE, 409, False, ("runtime_contract_ids", "index_contract_ids")),
    (ErrorCode.INTERNAL_ERROR, 500, False, ("incident_id",)),
)

ERROR_REGISTRY: Mapping[str, ErrorDefinition] = MappingProxyType({
    code.value: ErrorDefinition(code.value, status, retryable, frozenset(fields))
    for code, status, retryable, fields in _ROWS
})


def error_definition(code: ErrorCode) -> ErrorDefinition:
    return ERROR_REGISTRY[code.value]
