from __future__ import annotations

from collections.abc import Mapping

from .registry import ErrorCode, error_definition

ErrorEnvelope = dict[str, object]


def mcp_error(code: ErrorCode, message: str, trace_id: str, details: Mapping[str, object]) -> ErrorEnvelope:
    definition = error_definition(code)
    definition.validate_details(details)
    return {
        "schema_version": 1,
        "ok": False,
        "trace_id": trace_id,
        "error": {"code": code.value, "message": message, "retryable": definition.retryable, "details": dict(details)},
    }


def to_http_error(code: ErrorCode, message: str, trace_id: str, details: Mapping[str, object]) -> tuple[int, ErrorEnvelope]:
    definition = error_definition(code)
    return definition.http_status, mcp_error(code, message, trace_id, details)
