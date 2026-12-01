from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import cast

import pytest
from unreal_rag.contracts.validation import ContractValidationError, validate_json_schema
from unreal_rag.index_preview import AssetScopeDisabledError, validate_asset_scope

ROOT = Path(__file__).parents[2]
SCHEMAS = (
    "common-envelope",
    "error",
    "project-config",
    "preview-receipt",
    "index-task",
    "asset-export",
    "retrieval-result",
    "mcp-tools",
    "center-search",
    "center-catalog",
    "release-manifest",
    "benchmark-case",
)


def load(name: str) -> dict[str, object]:
    return cast(dict[str, object], json.loads((ROOT / "contracts" / f"{name}.schema.json").read_text(encoding="utf-8")))


def test_all_v1_schemas_exist_and_use_2020_12() -> None:
    for name in SCHEMAS:
        schema = load(name)
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert schema["$id"] == f"https://unreal-rag.local/contracts/{name}.schema.json"


def test_closed_object_rejects_unknown_and_missing_fields() -> None:
    schema = load("project-config")
    valid = {"schema_version": 1, "profile": "default", "asset_types": ["Blueprint"]}
    validate_json_schema(schema, valid)
    with pytest.raises(ContractValidationError, match="unknown field"):
        validate_json_schema(schema, {**valid, "surprise": True})
    with pytest.raises(ContractValidationError, match="required field"):
        validate_json_schema(schema, {"schema_version": 1, "profile": "default"})


def test_result_union_rejects_wrong_enum_and_cross_branch_fields() -> None:
    result_schema = load("retrieval-result")["$defs"]["Result"]  # type: ignore[index]
    base = {
        "result_type": "code",
        "result_id": "r1",
        "source": "project",
        "title": "T",
        "snippet": "S",
        "generation_id": "g1",
        "scores": {"fused": 1.0},
        "contract_ids": ["retrieval-v1"],
        "freshness": "fresh",
        "relative_path": "Source/A.cpp",
        "language": "cpp",
        "line_start": 1,
        "line_end": 1,
        "region": "x",
    }
    validate_json_schema(result_schema, base, root=load("retrieval-result"))
    with pytest.raises(ContractValidationError):
        validate_json_schema(result_schema, {**base, "source": "project_asset"}, root=load("retrieval-result"))
    with pytest.raises(ContractValidationError):
        validate_json_schema(result_schema, {**base, "object_path": "/Game/A"}, root=load("retrieval-result"))


def test_semantic_invariant_preserves_path_prefix_and_rejects_mismatch() -> None:
    schema = {
        "type": "object",
        "x-semantic-invariants": ["completed_current_generation_equals_candidate_generation"],
    }
    value = {
        "status": "completed",
        "current_generation": "g0",
        "candidate_generation": "g1",
    }

    with pytest.raises(ContractValidationError) as caught:
        validate_json_schema(schema, value, path="/task")

    assert caught.value.code == "INVALID_REQUEST"
    assert caught.value.path == "/task/current_generation"


def test_unknown_semantic_invariant_fails_closed() -> None:
    schema = {"x-semantic-invariants": ["unknown_invariant"]}

    with pytest.raises(TypeError, match="unknown semantic invariant: unknown_invariant"):
        validate_json_schema(schema, {})


def test_generates_python_and_typescript_contract_types(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("generate_types", ROOT / "tools/contracts/generate_types.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    py_dir = tmp_path / "python"
    ts_dir = tmp_path / "typescript"
    module.generate(ROOT / "contracts", py_dir)
    module.generate_typescript(ROOT / "contracts", ts_dir)
    assert (py_dir / "project-config.py").exists()
    assert "export interface ProjectConfig" in (ts_dir / "project-config.ts").read_text(encoding="utf-8")


def test_asset_scope_disabled_never_becomes_canonical_empty() -> None:
    validate_asset_scope("text", [])
    with pytest.raises(AssetScopeDisabledError) as caught:
        validate_asset_scope("assets", [])
    assert caught.value.code == "ASSET_SCOPE_DISABLED"
    with pytest.raises(AssetScopeDisabledError):
        validate_asset_scope("all", [])
