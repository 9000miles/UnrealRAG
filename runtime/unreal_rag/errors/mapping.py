from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from .registry import ErrorCode, error_definition

ErrorEnvelope = dict[str, object]


class HttpErrorContext(StrEnum):
    """Transport context for the one design-authorized HTTP override."""

    CENTER_REQUEST_SHAPE = "center_request_shape"


def mcp_error(code: ErrorCode, message: str, trace_id: str, details: Mapping[str, object]) -> ErrorEnvelope:
    definition = error_definition(code)
    definition.validate_details(details)
    return {
        "schema_version": 1,
        "ok": False,
        "trace_id": trace_id,
        "error": {"code": code.value, "message": message, "retryable": definition.retryable, "details": dict(details)},
    }


def to_http_error(
    code: ErrorCode,
    message: str,
    trace_id: str,
    details: Mapping[str, object],
    *,
    context: HttpErrorContext | None = None,
) -> tuple[int, ErrorEnvelope]:
    definition = error_definition(code)
    status = definition.http_status
    if code is ErrorCode.INVALID_REQUEST and context is HttpErrorContext.CENTER_REQUEST_SHAPE:
        status = 400
    return status, mcp_error(code, message, trace_id, details)
