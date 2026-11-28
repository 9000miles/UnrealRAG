from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

Schema = dict[str, Any]


class UnknownSchemaError(LookupError):
    """Raised when a caller requests a schema not present in the registry."""


class SchemaRegistry:
    """The single named registry for versioned JSON schemas."""

    def __init__(self, schemas: Mapping[str, Schema] | None = None) -> None:
        self._schemas: dict[str, Schema] = {}
        for name, schema in (schemas or {}).items():
            self.register(name, schema)

    def register(self, name: str, schema: Schema) -> None:
        if name in self._schemas:
            raise ValueError(f"schema already registered: {name}")
        self._schemas[name] = deepcopy(schema)

    def get(self, name: str) -> Schema:
        try:
            return deepcopy(self._schemas[name])
        except KeyError as error:
            raise UnknownSchemaError(f"unknown schema: {name}") from error
