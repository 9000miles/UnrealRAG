from __future__ import annotations

import copy
import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, ClassVar

from .canonical import canonical_json_bytes, sha256_hex


def _json_clone(value: object) -> Any:
    return json.loads(canonical_json_bytes(value))


@dataclass(frozen=True, slots=True)
class UnfrozenContractBase:
    """Closed Task 4 contract shell whose parameters are intentionally unfrozen."""

    schema_version: int
    status: str
    implementation_version: str
    _options_json: str
    contract_id: str

    KIND: ClassVar[str] = ""
    OPTIONS_TEMPLATE: ClassVar[dict[str, Any]] = {}

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported contract schema_version")
        if self.status != "baseline_unfrozen":
            raise ValueError("Task 4 contract must remain baseline_unfrozen")
        if not isinstance(self.implementation_version, str) or not self.implementation_version:
            raise ValueError("implementation_version must be a non-empty string")
        options = json.loads(self._options_json)
        if not isinstance(options, dict) or set(options) != set(self.OPTIONS_TEMPLATE):
            raise ValueError(f"{self.KIND} options have missing or unknown fields")
        if self.contract_id != self.compute_id():
            raise ValueError(f"{self.KIND} contract_id mismatch")

    @classmethod
    def baseline(cls) -> UnfrozenContractBase:
        fields = {
            "schema_version": 1,
            "status": "baseline_unfrozen",
            "implementation_version": "unfrozen",
            "options": copy.deepcopy(cls.OPTIONS_TEMPLATE),
        }
        return cls.from_mapping({**fields, "contract_id": sha256_hex(fields)})

    @classmethod
    def from_mapping(cls, raw: object) -> UnfrozenContractBase:
        if not isinstance(raw, dict):
            raise TypeError(f"{cls.KIND} contract must be an object")
        expected = {"schema_version", "status", "implementation_version", "options", "contract_id"}
        if set(raw) != expected:
            raise ValueError(f"{cls.KIND} contract has missing or unknown fields")
        fields = {key: _json_clone(value) for key, value in raw.items() if key != "contract_id"}
        if raw["contract_id"] != sha256_hex(fields):
            raise ValueError(f"{cls.KIND} contract_id mismatch")
        return cls(
            schema_version=fields["schema_version"],
            status=fields["status"],
            implementation_version=fields["implementation_version"],
            _options_json=canonical_json_bytes(fields["options"]).decode("utf-8"),
            contract_id=raw["contract_id"],
        )

    @classmethod
    def compute_id_for(cls, raw: object) -> str:
        if not isinstance(raw, dict):
            raise TypeError("contract mapping must be an object")
        fields = {key: value for key, value in raw.items() if key != "contract_id"}
        return sha256_hex(fields)

    def compute_id(self) -> str:
        return sha256_hex({key: value for key, value in self.to_mapping().items() if key != "contract_id"})

    @property
    def publishable(self) -> bool:
        return False

    def to_mapping(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "status": self.status,
            "implementation_version": self.implementation_version,
            "options": json.loads(self._options_json),
            "contract_id": self.contract_id,
        }


class ParserContract(UnfrozenContractBase):
    KIND = "parser"
    OPTIONS_TEMPLATE: ClassVar[dict[str, Any]] = {"grammar_id": None, "languages": [], "parser_options": {}}


class ChunkerContract(UnfrozenContractBase):
    KIND = "chunker"
    OPTIONS_TEMPLATE: ClassVar[dict[str, Any]] = {"strategy": None, "limits": {}, "overlap": None}


class EmbeddingContract(UnfrozenContractBase):
    KIND = "embedding"
    OPTIONS_TEMPLATE: ClassVar[dict[str, Any]] = {"model": None, "tokenizer": None, "dimension": None, "normalization": None}


def ensure_generation_publishable(contracts: Iterable[object]) -> None:
    for contract in contracts:
        if getattr(contract, "status", None) == "baseline_unfrozen" or not getattr(
            contract, "publishable", False
        ):
            raise ValueError("baseline_unfrozen contract cannot bind a publishable generation")
