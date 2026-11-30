from __future__ import annotations

import copy
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

from .canonical import sha256_hex


def _validate_shape(value: object, template: object, path: str) -> None:
    """Reject unknown or missing fields at every closed object level."""
    if isinstance(template, dict):
        if not isinstance(value, dict) or set(value) != set(template):
            raise ValueError(f"{path} has missing or unknown fields")
        for key, child_template in template.items():
            _validate_shape(value[key], child_template, f"{path}.{key}")
        return
    if isinstance(template, list):
        if not isinstance(value, list):
            raise TypeError(f"{path} must be an array")
        if template:
            for index, child in enumerate(value):
                _validate_shape(child, template[0], f"{path}[{index}]")
        return
    if template is None:
        if value is not None:
            raise TypeError(f"{path} must be null in the unfrozen baseline")
    elif isinstance(template, bool):
        if not isinstance(value, bool):
            raise TypeError(f"{path} must be a boolean")
    elif isinstance(template, int):
        if not isinstance(value, int) or isinstance(value, bool):
            raise TypeError(f"{path} must be an integer")
    elif isinstance(template, float):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise TypeError(f"{path} must be numeric")
    elif not isinstance(value, type(template)):
        raise TypeError(f"{path} has an invalid value type")
_BASELINE_FIELDS: dict[str, Any] = {
    "schema_version": 1,
    "status": "baseline_unfrozen",
    "lexical": {"analyzer": "unfrozen", "bm25": {"k1": None, "b": None}},
    "dense": {"embedding_contract_id": "unfrozen"},
    "symbol": {"rule_set": "unfrozen"},
    "relationship": {"relationship_contract_id": "unfrozen", "max_hops": None, "fan_out": None},
    "fusion": {"algorithm": "unfrozen", "rrf_k": None, "weights": {"lexical": None, "dense": None, "symbol": None, "relationship": None}},
    "source_calibration": {"profiles": {}},
    "deduplication": {"equivalence": "unfrozen"},
    "reranker": {"contract_id": "unfrozen", "timeout_ms": None},
    "candidate_budget": 0,
    "output": {"types": [], "sort": "unfrozen"},
}


@dataclass(frozen=True, slots=True)
class RetrievalContract:
    """Closed, versioned retrieval configuration; baseline is never publishable."""

    schema_version: int
    status: str
    lexical: Mapping[str, Any]
    dense: Mapping[str, Any]
    symbol: Mapping[str, Any]
    relationship: Mapping[str, Any]
    fusion: Mapping[str, Any]
    source_calibration: Mapping[str, Any]
    deduplication: Mapping[str, Any]
    reranker: Mapping[str, Any]
    candidate_budget: int
    output: Mapping[str, Any]
    contract_id: str
    _json_fields: dict[str, dict[str, Any]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        raw_fields = {
            "lexical": copy.deepcopy(dict(self.lexical)),
            "dense": copy.deepcopy(dict(self.dense)),
            "symbol": copy.deepcopy(dict(self.symbol)),
            "relationship": copy.deepcopy(dict(self.relationship)),
            "fusion": copy.deepcopy(dict(self.fusion)),
            "source_calibration": copy.deepcopy(dict(self.source_calibration)),
            "deduplication": copy.deepcopy(dict(self.deduplication)),
            "reranker": copy.deepcopy(dict(self.reranker)),
            "output": copy.deepcopy(dict(self.output)),
        }
        mapping: dict[str, Any] = {
            "schema_version": self.schema_version,
            "status": self.status,
            **raw_fields,
            "candidate_budget": self.candidate_budget,
            "contract_id": self.contract_id,
        }
        expected = {"schema_version", "status", *(_BASELINE_FIELDS.keys() - {"schema_version", "status"})}
        if set(mapping) != expected | {"contract_id"}:
            raise ValueError("retrieval contract has missing or unknown fields")
        if self.schema_version != 1 or self.status != "baseline_unfrozen":
            raise ValueError("Task 4 retrieval contract must remain baseline_unfrozen")
        for key in expected:
            _validate_shape(mapping[key], _BASELINE_FIELDS[key], key)
        if self.contract_id != sha256_hex({key: value for key, value in mapping.items() if key != "contract_id"}):
            raise ValueError("retrieval contract_id mismatch")
        frozen_fields: dict[str, dict[str, Any]] = {}
        for name, cloned in raw_fields.items():
            frozen_fields[name] = cloned
            object.__setattr__(self, name, MappingProxyType(copy.deepcopy(cloned)))
        object.__setattr__(self, "_json_fields", frozen_fields)

    @classmethod
    def baseline(cls) -> RetrievalContract:
        fields = copy.deepcopy(_BASELINE_FIELDS)
        return cls.from_mapping({**fields, "contract_id": sha256_hex(fields)})

    @classmethod
    def from_mapping(cls, raw: object) -> RetrievalContract:
        if not isinstance(raw, dict):
            raise TypeError("retrieval contract must be an object")
        expected = {"schema_version", "status", "lexical", "dense", "symbol", "relationship", "fusion", "source_calibration", "deduplication", "reranker", "candidate_budget", "output", "contract_id"}
        if raw.keys() != expected:
            raise ValueError("retrieval contract has missing or unknown fields")
        if raw["schema_version"] != 1 or isinstance(raw["schema_version"], bool):
            raise ValueError("unsupported retrieval contract schema_version")
        if raw["status"] != "baseline_unfrozen":
            raise ValueError("Task 4 retrieval contract must remain baseline_unfrozen")
        if not isinstance(raw["candidate_budget"], int) or isinstance(raw["candidate_budget"], bool) or raw["candidate_budget"] < 0:
            raise ValueError("candidate_budget must be a non-negative integer in the unfrozen baseline")
        fields = {key: value for key, value in raw.items() if key != "contract_id"}
        template = _BASELINE_FIELDS
        for key in expected - {"contract_id"}:
            _validate_shape(raw[key], template[key], key)
        actual = sha256_hex(fields)
        if raw["contract_id"] != actual:
            raise ValueError("retrieval contract_id mismatch")
        return cls(**copy.deepcopy(raw))

    def compute_id(self) -> str:
        return sha256_hex({key: value for key, value in self.to_mapping().items() if key != "contract_id"})

    @property
    def publishable(self) -> bool:
        return False

    def to_mapping(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "status": self.status,
            "lexical": copy.deepcopy(self._json_fields["lexical"]),
            "dense": copy.deepcopy(self._json_fields["dense"]),
            "symbol": copy.deepcopy(self._json_fields["symbol"]),
            "relationship": copy.deepcopy(self._json_fields["relationship"]),
            "fusion": copy.deepcopy(self._json_fields["fusion"]),
            "source_calibration": copy.deepcopy(self._json_fields["source_calibration"]),
            "deduplication": copy.deepcopy(self._json_fields["deduplication"]),
            "reranker": copy.deepcopy(self._json_fields["reranker"]),
            "candidate_budget": self.candidate_budget,
            "output": copy.deepcopy(self._json_fields["output"]),
            "contract_id": self.contract_id,
        }
