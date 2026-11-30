from __future__ import annotations

from dataclasses import replace

import pytest
from unreal_rag.contracts.baseline import (
    ChunkerContract,
    EmbeddingContract,
    ParserContract,
    ensure_generation_publishable,
)
from unreal_rag.contracts.relationship import RelationshipContract
from unreal_rag.contracts.retrieval import RetrievalContract


@pytest.mark.parametrize(
    "factory",
    [
        ParserContract.baseline,
        ChunkerContract.baseline,
        EmbeddingContract.baseline,
        RetrievalContract.baseline,
        RelationshipContract.baseline,
    ],
)
def test_unfrozen_contracts_are_closed_hashed_and_not_publishable(factory: object) -> None:
    contract = factory()  # type: ignore[operator]
    assert contract.status == "baseline_unfrozen"
    assert contract.contract_id == contract.compute_id()
    assert not contract.publishable
    with pytest.raises(ValueError, match="unfrozen"):
        ensure_generation_publishable([contract])


@pytest.mark.parametrize(
    "factory",
    [ParserContract.baseline, ChunkerContract.baseline, EmbeddingContract.baseline, RelationshipContract.baseline],
)
def test_each_baseline_field_change_changes_contract_id(factory: object) -> None:
    contract = factory()  # type: ignore[operator]
    raw = contract.to_mapping()
    raw["implementation_version"] = "changed"
    raw["contract_id"] = contract.compute_id_for(raw)
    changed = type(contract).from_mapping(raw)
    assert changed.contract_id != contract.contract_id


def test_baseline_contract_output_is_defensive_and_direct_replace_cannot_forge_id() -> None:
    contract = ParserContract.baseline()
    exported = contract.to_mapping()
    exported["options"]["unexpected"] = True
    assert contract.contract_id == contract.compute_id()
    assert "unexpected" not in contract.to_mapping()["options"]
    with pytest.raises((TypeError, ValueError)):
        replace(contract, contract_id="forged")
