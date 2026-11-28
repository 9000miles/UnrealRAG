from __future__ import annotations

import pytest
from unreal_rag.errors.registry import ERROR_REGISTRY, ErrorCode, error_definition

EXPECTED = {
    "INVALID_REQUEST", "UNSUPPORTED_SCHEMA_VERSION", "PROJECT_NOT_FOUND", "PROJECT_AMBIGUOUS", "UPROJECT_INVALID",
    "ENGINE_IDENTITY_MISSING", "ENGINE_IDENTITY_INVALID", "ENGINE_IDENTITY_CHANGED", "UE_MCP_UNAVAILABLE",
    "UE_MCP_PROJECT_MISMATCH", "UE_MCP_CAPABILITY_MISSING", "ASSET_EXPORT_PARTIAL", "ASSET_TYPE_UNSUPPORTED",
    "ASSET_SCOPE_DISABLED", "EDITOR_UNSAVED_CHANGES", "PROJECT_CONFIG_MISSING", "PROJECT_CONFIG_INVALID",
    "CONFIG_RECEIPT_STALE", "PREVIEW_STALE", "PROJECT_INDEX_MISSING", "PROJECT_INDEX_INCOMPATIBLE",
    "PROJECT_OWNER_BUSY", "PROJECT_OWNER_RECOVERY_REQUIRED", "PROJECT_TASK_CONFLICT", "TASK_NOT_FOUND",
    "TASK_CANCEL_TOO_LATE", "ENGINE_INDEX_NOT_FOUND", "ENGINE_IDENTITY_CORRUPT", "ENGINE_CONTRACT_MISMATCH",
    "CENTER_UNAVAILABLE", "CENTER_TIMEOUT", "RESOURCE_LIMIT_EXCEEDED", "IDEMPOTENCY_KEY_CONFLICT",
    "RUNTIME_INDEX_INCOMPATIBLE", "INTERNAL_ERROR",
}


def test_registry_exactly_covers_stable_codes_and_is_unique() -> None:
    assert set(ERROR_REGISTRY) == EXPECTED
    assert {code.value for code in ErrorCode} == EXPECTED
    assert len({definition.http_status for definition in ERROR_REGISTRY.values() if definition.code == "INVALID_REQUEST"}) == 1


def test_details_are_whitelisted_per_code() -> None:
    definition = error_definition(ErrorCode.INVALID_REQUEST)
    definition.validate_details({"field": "/mode", "reason": "unknown"})
    with pytest.raises(ValueError, match="unknown error detail"):
        definition.validate_details({"source_code": "secret"})
