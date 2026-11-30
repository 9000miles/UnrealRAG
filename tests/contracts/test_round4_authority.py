from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy

import pytest
from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.index_preview import (
    AssetScopeDisabledError,
    PreviewDependencies,
    PreviewRuntimeApplication,
)
from unreal_rag.relationship import (
    edge_identity,
    endpoint_key,
    path_identity,
    validate_relationship_locator,
)


def _endpoint(name: str) -> dict[str, object]:
    return {
        "endpoint_kind": "text_symbol",
        "source_identity": "project:p",
        "canonical_locator": {"relative_path": f"Source/{name}.cpp", "line_start": 1, "line_end": 1},
        "semantic_identity": {"language": "cpp", "qualified_name": name, "signature": f"void {name}()"},
    }


def _edge(relation: str = "calls") -> dict[str, object]:
    source, target = _endpoint("A"), _endpoint("B")
    edge: dict[str, object] = {
        "edge_id": "", "relation_type": relation, "direction": "forward",
        "source_endpoint": source, "target_endpoint": target,
        "source_endpoint_key": endpoint_key(source), "target_endpoint_key": endpoint_key(target),
        "source_location": {
            "location_kind": "text", "source_identity": "project:p", "relative_path": "Source/A.cpp",
            "line_start": 1, "line_end": 1, "parser_contract_id": "parser-v1", "content_sha256": "a" * 64,
        },
        "generation_id": "g1", "source_identity": "project:p", "raw_engine_identity": "engine:1",
        "relationship_contract_id": "relationship-v1",
        "parser_contract_id": "parser-v1", "content_sha256": "a" * 64,
    }
    edge["edge_id"] = edge_identity("relationship-v1", edge)
    return edge


def _path(edge: dict[str, object] | None = None) -> dict[str, object]:
    edge = edge or _edge()
    result: dict[str, object] = {
        "path_id": "", "relationship_contract_id": "relationship-v1",
        "start_endpoint_key": edge["source_endpoint_key"], "end_endpoint_key": edge["target_endpoint_key"],
        "edges": [edge], "hop_count": 1, "generation_id": "g1",
        "source_identity": "project:p", "raw_engine_identity": "engine:1",
    }
    result["path_id"] = path_identity("relationship-v1", [str(edge["edge_id"])])
    return result


def _locator(path: dict[str, object]) -> dict[str, object]:
    edges = path["edges"]
    assert isinstance(edges, list)
    return {
        "locator_kind": "relationship_path",
        "path_id": path["path_id"],
        "edge_ids": [edge["edge_id"] for edge in edges],
        "start_endpoint_key": path["start_endpoint_key"],
        "end_endpoint_key": path["end_endpoint_key"],
    }


def _two_hop_path(*, cyclic: bool) -> dict[str, object]:
    first = _edge()
    second = _edge()
    source = _endpoint("B")
    target = _endpoint("A" if cyclic else "C")
    second.update(
        {
            "source_endpoint": source,
            "target_endpoint": target,
            "source_endpoint_key": endpoint_key(source),
            "target_endpoint_key": endpoint_key(target),
            "source_location": {
                "location_kind": "text",
                "source_identity": "project:p",
                "relative_path": "Source/B.cpp",
                "line_start": 1,
                "line_end": 1,
                "parser_contract_id": "parser-v1",
                "content_sha256": "a" * 64,
            },
        }
    )
    second["edge_id"] = edge_identity("relationship-v1", second)
    edges = [first, second]
    path = {
        "path_id": path_identity("relationship-v1", [str(edge["edge_id"]) for edge in edges]),
        "relationship_contract_id": "relationship-v1",
        "start_endpoint_key": first["source_endpoint_key"],
        "end_endpoint_key": second["target_endpoint_key"],
        "edges": edges,
        "hop_count": 2,
        "generation_id": "g1",
        "source_identity": "project:p",
        "raw_engine_identity": "engine:1",
    }
    return path


def test_relationship_path_rejects_repeated_endpoint_and_accepts_acyclic_path() -> None:
    cyclic = _two_hop_path(cyclic=True)
    with pytest.raises(ValueError, match="repeats endpoint"):
        validate_relationship_locator(_locator(cyclic), cyclic)

    acyclic = _two_hop_path(cyclic=False)
    validate_relationship_locator(_locator(acyclic), acyclic)


def test_embedded_path_is_fully_validated_before_locator_comparison() -> None:
    path = _path()
    validate_relationship_locator(_locator(path), path)
    mutations: list[dict[str, object]] = []
    for field, value in (
        ("hop_count", 2), ("start_endpoint_key", "f" * 64), ("end_endpoint_key", "f" * 64),
        ("generation_id", "forged"), ("source_identity", "forged"), ("raw_engine_identity", "forged"),
    ):
        changed = deepcopy(path); changed[field] = value; mutations.append(changed)
    changed = deepcopy(path); changed["edges"][0]["source_location"]["line_start"] = 2  # type: ignore[index]
    mutations.append(changed)
    for invalid in mutations:
        with pytest.raises(ValueError):
            validate_relationship_locator(_locator(path), invalid)


def test_edge_relationship_contract_id_must_match_path_authority() -> None:
    path = _path()
    edges = path["edges"]
    assert isinstance(edges, list)
    edge = edges[0]
    assert isinstance(edge, dict)
    edge["relationship_contract_id"] = "relationship-forged"
    with pytest.raises(ValueError, match="contract identity mismatch"):
        validate_relationship_locator(_locator(path), path)


def test_reverse_mapping_swap_inheritance_and_no_second_derivation() -> None:
    for forward_kind, reverse_kind in (("calls", "called_by"), ("references", "referenced_by"), ("depends_on", "referenced_by")):
        forward = _edge(forward_kind)
        reverse = deepcopy(forward)
        reverse.update({
            "edge_id": "", "relation_type": reverse_kind, "direction": "derived_reverse",
            "source_endpoint": forward["target_endpoint"], "target_endpoint": forward["source_endpoint"],
            "source_endpoint_key": forward["target_endpoint_key"], "target_endpoint_key": forward["source_endpoint_key"],
            "derived_from_edge_id": forward["edge_id"],
        })
        reverse["edge_id"] = edge_identity("relationship-v1", reverse)
        path = _path(reverse)
        validate_relationship_locator(_locator(path), path, edge_authority={str(forward["edge_id"]): forward})
        for mutation in ("wrong_mapping", "wrong_swap", "wrong_location", "second_derivation"):
            invalid = deepcopy(path); edge = invalid["edges"][0]  # type: ignore[index]
            if mutation == "wrong_mapping": edge["relation_type"] = "called_by" if reverse_kind == "referenced_by" else "referenced_by"
            elif mutation == "wrong_swap": edge["source_endpoint"] = forward["source_endpoint"]
            elif mutation == "wrong_location": edge["source_location"]["line_end"] = 2
            else: edge["derived_from_edge_id"] = sha256_hex({"already": "derived_reverse"})
            edge["edge_id"] = edge_identity("relationship-v1", edge)
            invalid["path_id"] = path_identity("relationship-v1", [str(edge["edge_id"])])
            with pytest.raises(ValueError):
                validate_relationship_locator(_locator(invalid), invalid)


def test_production_dispatcher_is_the_only_preview_route_and_gates_side_effects() -> None:
    calls: list[str] = []
    def canonical(project: str) -> None:
        calls.append("canonical")

    def schedule(project: str) -> None:
        calls.append("schedule")

    def persist(project: str) -> None:
        calls.append("persist")

    def config(project: str) -> dict[str, object]:
        calls.append("config")
        return {"asset_types": []}

    def receipt(project: str, scope: str, config: Mapping[str, object]) -> dict[str, object]:
        calls.append("receipt")
        return {"receipt_id": "r1"}

    deps = PreviewDependencies(
        load_effective_config=config,
        build_receipt=receipt,
        project_canonical_empty=canonical,
        schedule_build=schedule,
        persist_task=persist,
    )
    app = PreviewRuntimeApplication(deps)
    with pytest.raises(AssetScopeDisabledError):
        app.dispatch("index.preview", {"project": "P", "scope": "assets"})
    assert calls == ["config"]
    assert app.dispatch("index.preview", {"project": "P", "scope": "text"}) == {"receipt_id": "r1"}
    assert calls == ["config", "config", "canonical", "schedule", "persist", "receipt"]
    with pytest.raises(ValueError, match="unknown runtime method"):
        app.dispatch("preview.create", {"project": "P", "scope": "text"})
