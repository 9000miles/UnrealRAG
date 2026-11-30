from __future__ import annotations

from collections.abc import Mapping

import pytest
from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.identity.source import ProjectIdentity
from unreal_rag.uemcp.capabilities import asset_type_requirement_mappings, capability_ids
from unreal_rag.uemcp.client import TransportFailure, UeMcpClient
from unreal_rag.uemcp.gate import GateRequirements, run_asset_gate


class FakeTransport:
    def __init__(self, response: Mapping[str, object] | None = None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.requests: list[Mapping[str, object]] = []

    def capability_discover(self, request: Mapping[str, object]) -> Mapping[str, object]:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response


def expected_project() -> ProjectIdentity:
    return ProjectIdentity(volume_serial="vol-1", root_file_id="file-1", uproject_relative_path="Game.uproject")


def capability_descriptor(*, action: str = "asset.inventory") -> dict[str, object]:
    request_schema: dict[str, object] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "properties": {"cursor": {"type": ["string", "null"]}},
        "required": ["cursor"],
    }
    response_schema: dict[str, object] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "properties": {"snapshot_token": {"type": "string"}},
        "required": ["snapshot_token"],
    }
    return {
        "capability_id": "asset.inventory.v1",
        "semantic_version": "1.0.0",
        "asset_types": ["Blueprint"],
        "action": action,
        "request_schema": request_schema,
        "response_schema": response_schema,
        "request_schema_sha256": sha256_hex(request_schema),
        "response_schema_sha256": sha256_hex(response_schema),
        "required_output_pointers": ["/snapshot_token"],
        "guarantees": {
            "pagination": "snapshot_cursor_count_digest",
            "ordering": "stable_unique_key_asc",
            "snapshot": "editor_session_project",
            "dependency_consistency": "same_snapshot",
        },
        "limitations": [],
    }


def discovered_capabilities() -> list[dict[str, object]]:
    descriptors: list[dict[str, object]] = []
    for capability_id in capability_ids():
        descriptor = capability_descriptor()
        descriptor["capability_id"] = capability_id
        descriptors.append(descriptor)
    descriptors.sort(key=lambda item: item["capability_id"] != "asset.inventory.v1")
    return descriptors


def valid_response() -> dict[str, object]:
    return {
        "schema_version": 1,
        "editor_session_id": "editor-session-1",
        "project_identity": expected_project().to_mapping(),
        "uemcp_package_version": "1.0.0",
        "protocol_version": 1,
        "asset_export_schema_version": 1,
        "capability_inventory": {
            "schema_version": 1,
            "raw_engine_identity": "5.8",
            "capabilities": discovered_capabilities(),
            "asset_type_requirements": list(asset_type_requirement_mappings()),
            "guarantees": {
                "pagination": "snapshot_cursor_count_digest",
                "ordering": "stable_unique_key_asc",
                "snapshot": "editor_session_project",
                "dependency_consistency": "same_snapshot",
            },
        },
        "dirty_object_paths": [],
    }


def requirements() -> GateRequirements:
    return GateRequirements(
        project_identity=expected_project(),
        supported_package_versions=frozenset({"1.0.0"}),
        supported_protocol_versions=frozenset({1}),
        supported_asset_export_schema_versions=frozenset({1}),
        required_capability_ids=frozenset({"asset.inventory.v1"}),
        capability_contracts={"asset.inventory.v1": capability_descriptor()},
    )


@pytest.mark.parametrize("error", [TransportFailure("editor_absent"), ConnectionError("disconnected")])
def test_transport_failure_is_stable_and_text_layer_remains_available(error: Exception) -> None:
    transport = FakeTransport(error=error)

    result = run_asset_gate(UeMcpClient(transport), requirements())

    assert result.ok is False
    assert result.error_code == "UE_MCP_UNAVAILABLE"
    assert result.details == {"state": "editor_absent" if isinstance(error, TransportFailure) else "disconnected"}
    assert result.asset_freshness == "unavailable"
    assert result.text_layer_available is True


def test_client_sends_closed_discovery_request_without_launching_editor() -> None:
    transport = FakeTransport(response=valid_response())

    result = run_asset_gate(UeMcpClient(transport), requirements())

    assert result.ok is True
    assert transport.requests == [{
        "schema_version": 1,
        "project_identity": expected_project().to_mapping(),
        "supported_protocol_versions": [1],
        "supported_asset_export_schema_versions": [1],
        "required_capability_ids": ["asset.inventory.v1"],
    }]
