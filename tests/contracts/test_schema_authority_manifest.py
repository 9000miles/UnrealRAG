from __future__ import annotations

import json
import runpy
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator

ROOT = Path(__file__).parents[2]
AUTHORITY = json.loads((ROOT / "tests/fixtures/contracts/schema-authority.json").read_text(encoding="utf-8"))


def _resolve(document: object, pointer: str) -> object:
    value = document
    for part in pointer.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        value = cast(dict[str, object], value)[key] if isinstance(value, dict) else cast(list[object], value)[int(key)]
    return value


def test_manual_authority_is_independent_and_covers_exactly_frozen_schemas() -> None:
    assert AUTHORITY["source"] == (
        "Manually frozen from task-3-brief.md and docs/design; reviewed independently from schema traversal."
    )
    actual = sorted(path.name for path in (ROOT / "contracts").glob("*.schema.json"))
    assert actual == AUTHORITY["schema_files"]
    assert len(actual) == 12
    assert {entry["schema"] for entry in AUTHORITY["nodes"]} == set(actual)


def test_manual_authority_checks_real_nodes_without_rebuilding_or_removing_allof() -> None:
    for entry in AUTHORITY["nodes"]:
        document = json.loads((ROOT / "contracts" / entry["schema"]).read_text(encoding="utf-8"))
        node = cast(dict[str, Any], _resolve(document, entry["pointer"]))
        Draft202012Validator.check_schema(document)
        if "required" in entry:
            assert node.get("required") == entry["required"], entry
        if "closed" in entry:
            assert (node.get("additionalProperties") is False) is entry["closed"], entry
        union = entry.get("union")
        if union:
            assert len(node[union["keyword"]]) == union["branches"], entry
            discriminator = union["discriminant"]
            consts: list[object] = []
            for branch in node[union["keyword"]]:
                prop = cast(dict[str, Any], branch).get("properties", {}).get(discriminator, {})
                assert "const" in prop, entry
                consts.append(prop["const"])
            assert len(consts) == len(set(map(str, consts))), entry
        for relative, expected in entry.get("constraints", {}).items():
            assert _resolve(node, relative) == expected, entry


def test_manual_authority_runs_full_root_and_real_nested_positive_negative_instances() -> None:
    matrix = runpy.run_path(str(ROOT / "tests/contracts/test_schema_matrix.py"))
    assert_invalid = matrix["assert_invalid"]
    center = matrix["center"]
    layer = matrix["layer"]
    load = matrix["load"]
    preview = matrix["preview"]
    task = matrix["task"]

    for scope in ("all", "text", "assets"):
        Draft202012Validator(load("preview-receipt"), format_checker=None).validate(preview(scope))
    bad_preview = preview("text")
    cast(dict[str, object], bad_preview["assets"])["participation"] = "rebuild"
    assert_invalid(load("preview-receipt"), bad_preview)

    evidence_schema = load("center-search")
    for mode in ("hybrid", "lexical", "dense", "symbol"):
        Draft202012Validator(evidence_schema).validate(center(mode))
    invalid_profile = center("lexical")
    requirements = cast(dict[str, Any], invalid_profile["evidence_requirements"])
    requirements["profile"] = "discovery"
    from unreal_rag.evidence import normalize_evidence_requirements

    try:
        normalize_evidence_requirements(requirements)
    except ValueError:
        pass
    else:
        raise AssertionError("discovery profile with ordinary claim/bindings was accepted")

    retrieval = load("retrieval-result")
    text_location = {
        "location_kind": "text",
        "source_identity": "project:p",
        "relative_path": "Source/A.cpp",
        "line_start": 1,
        "line_end": 2,
        "parser_contract_id": "parser-v1",
        "content_sha256": "a" * 64,
    }
    source_union = retrieval["$defs"]["SourceLocation"]
    Draft202012Validator(retrieval).evolve(schema=source_union).validate(text_location)
    assert not Draft202012Validator(retrieval).evolve(schema=source_union).is_valid(
        {**text_location, "object_path": "/Game/A.A"}
    )

    envelope = load("error")
    valid_error = {
        "schema_version": 1,
        "ok": False,
        "trace_id": "t",
        "error": {"code": "INVALID_REQUEST", "message": "bad", "retryable": False, "details": {"field": "x"}},
    }
    Draft202012Validator(envelope).validate(valid_error)
    invalid_error = cast(dict[str, Any], json.loads(json.dumps(valid_error)))
    invalid_error["error"]["details"]["received_version"] = 2
    assert_invalid(envelope, invalid_error)

    activating = task("activating")
    Draft202012Validator(load("index-task")).validate(activating)
    invalid_task = task("running")
    invalid_task["activation_state"] = "sealed"
    assert_invalid(load("index-task"), invalid_task)

    assert layer("rebuild")["participation"] == "rebuild"
