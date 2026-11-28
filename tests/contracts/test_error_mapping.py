from __future__ import annotations

import json
from pathlib import Path

from unreal_rag.errors.mapping import mcp_error, to_http_error
from unreal_rag.errors.registry import ERROR_REGISTRY, ErrorCode

ROOT = Path(__file__).parents[2]


def test_every_registry_entry_maps_uniquely_to_http_and_mcp_envelope() -> None:
    for code, definition in ERROR_REGISTRY.items():
        status, envelope = to_http_error(ErrorCode(code), "safe", "trace", {})
        assert status == definition.http_status
        error = envelope["error"]
        assert isinstance(error, dict)
        assert error["code"] == code
        assert error["retryable"] is definition.retryable
        assert mcp_error(ErrorCode(code), "safe", "trace", {}) == envelope


def test_generated_typescript_mapping_matches_registry() -> None:
    generated = (ROOT / "packages/unreal-rag-mcp/src/errors/generated.ts").read_text(encoding="utf-8")
    for code in ERROR_REGISTRY:
        assert json.dumps(code) in generated
