from __future__ import annotations

import pytest
from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.contracts.retrieval import RetrievalContract


def test_retrieval_contract_baseline_is_closed_and_unfrozen() -> None:
    contract = RetrievalContract.baseline()
    assert contract.status == "baseline_unfrozen"
    assert contract.contract_id == contract.compute_id()
    assert not contract.publishable
    with pytest.raises(ValueError, match="unknown|unexpected|fields"):
        RetrievalContract.from_mapping({**contract.to_mapping(), "unexpected": True})


def test_retrieval_contract_id_changes_with_canonical_parameters() -> None:
    base = RetrievalContract.baseline()
    value = base.to_mapping()
    value["candidate_budget"] += 1
    value["contract_id"] = sha256_hex({key: item for key, item in value.items() if key != "contract_id"})
    changed = RetrievalContract.from_mapping(value)
    assert base.contract_id != changed.contract_id
    assert changed.status == "baseline_unfrozen"
    assert not changed.publishable


def test_nested_retrieval_contract_objects_reject_unknown_fields() -> None:
    raw = RetrievalContract.baseline().to_mapping()
    raw["lexical"]["unexpected"] = True
    raw["contract_id"] = sha256_hex({key: item for key, item in raw.items() if key != "contract_id"})
    with pytest.raises(ValueError, match="unknown|unexpected|fields"):
        RetrievalContract.from_mapping(raw)


def test_nested_retrieval_contract_attributes_are_read_only() -> None:
    contract = RetrievalContract.baseline()
    with pytest.raises(TypeError):
        contract.lexical["analyzer"] = "forged"  # type: ignore[index]
    assert contract.contract_id == contract.compute_id()


def test_unfrozen_retrieval_contract_cannot_be_published() -> None:
    raw = RetrievalContract.baseline().to_mapping()
    raw["status"] = "frozen"
    raw["publishable"] = True
    with pytest.raises(ValueError):
        RetrievalContract.from_mapping(raw)
