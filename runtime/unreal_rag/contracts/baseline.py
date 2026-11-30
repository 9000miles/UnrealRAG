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
        return sha256_hex(
            {key: value for key, value in self.to_mapping().items() if key != "contract_id"}
        )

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
    OPTIONS_TEMPLATE: ClassVar[dict[str, Any]] = {
        "grammar_id": None,
        "languages": [],
        "parser_options": {},
    }
    FROZEN_OPTIONS: ClassVar[dict[str, Any]] = {
        "extension_mapping": {
            ".h": {"language": "cpp", "parser": "tree-sitter-cpp", "failure": "fallback"},
            ".hpp": {"language": "cpp", "parser": "tree-sitter-cpp", "failure": "fallback"},
            ".hh": {"language": "cpp", "parser": "tree-sitter-cpp", "failure": "fallback"},
            ".c": {"language": "c", "parser": "tree-sitter-cpp", "failure": "fallback"},
            ".cc": {"language": "cpp", "parser": "tree-sitter-cpp", "failure": "fallback"},
            ".cpp": {"language": "cpp", "parser": "tree-sitter-cpp", "failure": "fallback"},
            ".cxx": {"language": "cpp", "parser": "tree-sitter-cpp", "failure": "fallback"},
            ".inl": {"language": "cpp", "parser": "tree-sitter-cpp", "failure": "fallback"},
            ".as": {"language": "angelscript", "parser": "bounded-text-fallback", "failure": "always"},
            ".cs": {"language": "csharp", "parser": "tree-sitter-c-sharp", "failure": "fallback"},
            ".ts": {"language": "typescript", "parser": "tree-sitter-typescript", "failure": "fallback"},
            ".tsx": {"language": "tsx", "parser": "tree-sitter-tsx", "failure": "fallback"},
            ".js": {"language": "javascript", "parser": "tree-sitter-javascript", "failure": "fallback"},
            ".jsx": {"language": "javascript", "parser": "tree-sitter-javascript", "failure": "fallback"},
            ".mjs": {"language": "javascript", "parser": "tree-sitter-javascript", "failure": "fallback"},
            ".cjs": {"language": "javascript", "parser": "tree-sitter-javascript", "failure": "fallback"},
            ".vue": {"language": "vue", "parser": "strict-vue-sfc-v1", "failure": "fallback"},
            ".html": {"language": "html", "parser": "tree-sitter-html", "failure": "fallback"},
            ".htm": {"language": "html", "parser": "tree-sitter-html", "failure": "fallback"},
            ".css": {"language": "css", "parser": "tree-sitter-css", "failure": "fallback"},
            ".scss": {"language": "scss", "parser": "bounded-text-fallback", "failure": "always"},
            ".ini": {"language": "ini", "parser": "configparser-v1", "failure": "fallback"},
            ".json": {"language": "json", "parser": "json-document-v1", "failure": "fallback"},
            ".yaml": {"language": "yaml", "parser": "yaml-document-v1", "failure": "fallback"},
            ".yml": {"language": "yaml", "parser": "yaml-document-v1", "failure": "fallback"},
            ".toml": {"language": "toml", "parser": "toml-document-v1", "failure": "fallback"},
            ".xml": {"language": "xml", "parser": "xml-document-v1", "failure": "fallback"},
            ".uproject": {"language": "json", "parser": "json-document-v1", "failure": "fallback"},
            ".uplugin": {"language": "json", "parser": "json-document-v1", "failure": "fallback"},
            ".md": {"language": "markdown", "parser": "markdown-headings-v1", "failure": "fallback"},
            ".txt": {"language": "text", "parser": "text-document-v1", "failure": "fallback"},
            ".rst": {"language": "rst", "parser": "rst-document-v1", "failure": "fallback"},
            ".ps1": {"language": "powershell", "parser": "powershell-document-v1", "failure": "fallback"},
            ".bat": {"language": "batch", "parser": "batch-document-v1", "failure": "fallback"},
            ".cmd": {"language": "batch", "parser": "batch-document-v1", "failure": "fallback"},
        },
        "grammars": {
            "cpp": {"library": "tree-sitter-cpp", "version": "0.23.4", "runtime": "tree-sitter==0.27.0"},
            "csharp": {"library": "tree-sitter-c-sharp", "version": "0.24.0"},
            "typescript": {"library": "tree-sitter-typescript", "version": "0.23.2"},
            "javascript": {"library": "tree-sitter-javascript", "version": "0.25.0"},
            "html": {"library": "tree-sitter-html", "version": "0.23.2"},
            "css": {"library": "tree-sitter-css", "version": "0.25.0"},
        },
        "runtime": "tree-sitter==0.27.0",
        "vue_sfc_policy": "strict-top-level-unique-regions-v1",
        "fallback_policy": {
            "parser": "bounded-text-fallback",
            "diagnostic_codes": ["PARSER_SPECIALIZED_FAILED", "PARSER_SPECIALIZED_UNAVAILABLE"],
            "relationships": "forbidden",
            "max_lines_per_node": 1_000_000,
        },
        "symbol_normalization": "source-spelling-preserved",
        "metadata_schema": "parsed-node-v1",
    }

    @classmethod
    def v1(cls) -> ParserContract:
        fields = {
            "schema_version": 1,
            "status": "frozen",
            "implementation_version": "parser-runtime-v1",
            "options": copy.deepcopy(cls.FROZEN_OPTIONS),
        }
        return cls.from_mapping({**fields, "contract_id": sha256_hex(fields)})

    def __post_init__(self) -> None:
        if self.status == "baseline_unfrozen":
            super().__post_init__()
            return
        if self.schema_version != 1 or self.status != "frozen":
            raise ValueError("parser contract status must be frozen or baseline_unfrozen")
        if self.implementation_version != "parser-runtime-v1":
            raise ValueError("unsupported frozen parser implementation_version")
        options = json.loads(self._options_json)
        if options != self.FROZEN_OPTIONS:
            raise ValueError("frozen parser options mismatch")
        if self.contract_id != self.compute_id():
            raise ValueError("parser contract_id mismatch")

    @classmethod
    def from_mapping(cls, raw: object) -> ParserContract:
        if not isinstance(raw, dict):
            raise TypeError("parser contract must be an object")
        expected = {"schema_version", "status", "implementation_version", "options", "contract_id"}
        if set(raw) != expected:
            raise ValueError("parser contract has missing or unknown fields")
        fields = {key: _json_clone(value) for key, value in raw.items() if key != "contract_id"}
        if raw["contract_id"] != sha256_hex(fields):
            raise ValueError("parser contract_id mismatch")
        return cls(
            schema_version=fields["schema_version"],
            status=fields["status"],
            implementation_version=fields["implementation_version"],
            _options_json=canonical_json_bytes(fields["options"]).decode("utf-8"),
            contract_id=raw["contract_id"],
        )

    @property
    def publishable(self) -> bool:
        return self.status == "frozen"


class ChunkerContract(UnfrozenContractBase):
    KIND = "chunker"
    OPTIONS_TEMPLATE: ClassVar[dict[str, Any]] = {"strategy": None, "limits": {}, "overlap": None}
    FROZEN_OPTIONS: ClassVar[dict[str, Any]] = {
        "strategy": "semantic-node-lines-v1",
        "limits": {"max_lines_per_chunk": 1_000_000},
        "overlap": {"mode": "none", "lines": 0},
        "semantic_identity": "kind-qualified-name-signature-line-occurrence-v1",
        "empty_source": "blank-or-empty-no-chunks",
        "nonempty_without_nodes": "bounded-full-text-lines-v1",
        "content_digest": "sha256-utf8-lf",
    }

    @classmethod
    def v1(cls) -> ChunkerContract:
        fields = {
            "schema_version": 1,
            "status": "frozen",
            "implementation_version": "text-chunker-v2",
            "options": copy.deepcopy(cls.FROZEN_OPTIONS),
        }
        return cls.from_mapping({**fields, "contract_id": sha256_hex(fields)})

    def __post_init__(self) -> None:
        if self.status == "baseline_unfrozen":
            super().__post_init__()
            return
        if self.schema_version != 1 or self.status != "frozen":
            raise ValueError("chunker contract status must be frozen or baseline_unfrozen")
        if self.implementation_version != "text-chunker-v2":
            raise ValueError("unsupported frozen chunker implementation_version")
        options = json.loads(self._options_json)
        if options != self.FROZEN_OPTIONS:
            raise ValueError("frozen chunker options mismatch")
        if self.contract_id != self.compute_id():
            raise ValueError("chunker contract_id mismatch")

    @classmethod
    def from_mapping(cls, raw: object) -> ChunkerContract:
        if not isinstance(raw, dict):
            raise TypeError("chunker contract must be an object")
        expected = {"schema_version", "status", "implementation_version", "options", "contract_id"}
        if set(raw) != expected:
            raise ValueError("chunker contract has missing or unknown fields")
        fields = {key: _json_clone(value) for key, value in raw.items() if key != "contract_id"}
        if raw["contract_id"] != sha256_hex(fields):
            raise ValueError("chunker contract_id mismatch")
        return cls(
            schema_version=fields["schema_version"],
            status=fields["status"],
            implementation_version=fields["implementation_version"],
            _options_json=canonical_json_bytes(fields["options"]).decode("utf-8"),
            contract_id=raw["contract_id"],
        )

    @property
    def publishable(self) -> bool:
        return self.status == "frozen"


class EmbeddingContract(UnfrozenContractBase):
    KIND = "embedding"
    OPTIONS_TEMPLATE: ClassVar[dict[str, Any]] = {
        "model": None,
        "tokenizer": None,
        "dimension": None,
        "normalization": None,
    }


def ensure_generation_publishable(contracts: Iterable[object]) -> None:
    for contract in contracts:
        if getattr(contract, "status", None) == "baseline_unfrozen" or not getattr(
            contract, "publishable", False
        ):
            raise ValueError("baseline_unfrozen contract cannot bind a publishable generation")
