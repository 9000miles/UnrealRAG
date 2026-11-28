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


_STATUS: dict[ErrorCode, int] = {
    ErrorCode.INVALID_REQUEST: 422,
    ErrorCode.UNSUPPORTED_SCHEMA_VERSION: 400,
    ErrorCode.PROJECT_NOT_FOUND: 404,
    ErrorCode.ENGINE_INDEX_NOT_FOUND: 404,
    ErrorCode.ENGINE_CONTRACT_MISMATCH: 409,
    ErrorCode.IDEMPOTENCY_KEY_CONFLICT: 409,
    ErrorCode.PROJECT_TASK_CONFLICT: 409,
    ErrorCode.TASK_CANCEL_TOO_LATE: 409,
    ErrorCode.RESOURCE_LIMIT_EXCEEDED: 413,
    ErrorCode.CENTER_TIMEOUT: 504,
}
_RETRYABLE = {ErrorCode.UE_MCP_UNAVAILABLE, ErrorCode.PROJECT_OWNER_BUSY, ErrorCode.CENTER_UNAVAILABLE, ErrorCode.CENTER_TIMEOUT}
_DETAILS: dict[ErrorCode, frozenset[str]] = {
    ErrorCode.INVALID_REQUEST: frozenset({"field", "reason"}),
    ErrorCode.UNSUPPORTED_SCHEMA_VERSION: frozenset({"received_version", "supported_versions"}),
    ErrorCode.TASK_NOT_FOUND: frozenset({"task_id"}),
    ErrorCode.TASK_CANCEL_TOO_LATE: frozenset({"task"}),
    ErrorCode.RESOURCE_LIMIT_EXCEEDED: frozenset({"limit", "actual"}),
}
ERROR_REGISTRY: Mapping[str, ErrorDefinition] = MappingProxyType({
    code.value: ErrorDefinition(code.value, _STATUS.get(code, 503 if code in _RETRYABLE else 400), code in _RETRYABLE, _DETAILS.get(code, frozenset()))
    for code in ErrorCode
})


def error_definition(code: ErrorCode) -> ErrorDefinition:
    return ERROR_REGISTRY[code.value]
