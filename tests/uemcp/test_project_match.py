from __future__ import annotations

from copy import deepcopy

import pytest
from unreal_rag.uemcp.client import UeMcpClient
from unreal_rag.uemcp.gate import run_asset_gate

from .test_transport import FakeTransport, requirements, valid_response


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda value: value["project_identity"].update({"root_file_id": "other"}), "UE_MCP_PROJECT_MISMATCH"),
        (lambda value: value.update({"protocol_version": 2}), "UE_MCP_CAPABILITY_MISSING"),
        (lambda value: value.update({"asset_export_schema_version": 2}), "UE_MCP_CAPABILITY_MISSING"),
        (lambda value: value["capability_inventory"].update({"capabilities": []}), "UE_MCP_CAPABILITY_MISSING"),
        (lambda value: value.update({"dirty_object_paths": ["/Game/BP_Dirty"]}), "EDITOR_UNSAVED_CHANGES"),
    ],
)
def test_fixed_gate_order_reports_first_failure(mutate: object, code: str) -> None:
    response = deepcopy(valid_response())
    mutate(response)  # type: ignore[operator]

    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())

    assert result.ok is False
    assert result.error_code == code


def test_project_identity_precedes_protocol_and_dirty_packages() -> None:
    response = deepcopy(valid_response())
    response["project_identity"] = {
        "volume_serial": "vol-1",
        "root_file_id": "wrong",
        "uproject_relative_path": "Game.uproject",
    }
    response["protocol_version"] = 999
    response["dirty_object_paths"] = ["/Game/BP_Dirty"]

    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())

    assert result.error_code == "UE_MCP_PROJECT_MISMATCH"
    assert result.details == {
        "expected_project_identity": requirements().project_identity.to_mapping(),
        "actual_project_identity": response["project_identity"],
    }


def test_protocol_precedes_capability_and_dirty_packages() -> None:
    response = deepcopy(valid_response())
    response["protocol_version"] = 999
    inventory = response["capability_inventory"]
    assert isinstance(inventory, dict)
    inventory["capabilities"] = []
    response["dirty_object_paths"] = ["/Game/BP_Dirty"]

    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())

    assert result.error_code == "UE_MCP_CAPABILITY_MISSING"
    assert result.details == {"capability_ids": ["protocol:999"]}
    assert result.asset_freshness == "unknown"


def test_dirty_packages_are_last_gate_and_fail_closed() -> None:
    response = deepcopy(valid_response())
    response["dirty_object_paths"] = ["/Game/Z", "/Game/A", "/Game/A"]

    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())

    assert result.error_code == "EDITOR_UNSAVED_CHANGES"
    assert result.details == {"object_paths": ["/Game/A", "/Game/Z"]}
    assert result.asset_freshness == "stale"


def test_unknown_or_malformed_handshake_fails_closed_before_capabilities() -> None:
    response = deepcopy(valid_response())
    response["unexpected"] = True

    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())

    assert result.error_code == "UE_MCP_CAPABILITY_MISSING"
    assert result.asset_freshness == "unknown"
