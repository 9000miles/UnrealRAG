from __future__ import annotations

from dataclasses import dataclass

from .registry import Schema, SchemaRegistry


@dataclass(frozen=True, slots=True)
class ContractValidationError(ValueError):
    code: str
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.code} at {self.path}: {self.message}"


def validate_envelope(
    registry: SchemaRegistry,
    schema_name: str,
    value: object,
) -> None:
    """Validate the closed top-level shape and schema_version=1 envelope contract."""
    schema = registry.get(schema_name)
    if not isinstance(value, dict):
        raise ContractValidationError("INVALID_REQUEST", "", "value must be an object")
    if any(not isinstance(key, str) for key in value):
        raise ContractValidationError(
            "INVALID_REQUEST", "", "object keys must be strings"
        )

    if "schema_version" not in value:
        raise ContractValidationError(
            "INVALID_REQUEST", "/schema_version", "required field is missing"
        )
    version = value["schema_version"]
    if not isinstance(version, int) or isinstance(version, bool) or version != 1:
        raise ContractValidationError(
            "UNSUPPORTED_SCHEMA_VERSION",
            "/schema_version",
            "only schema_version 1 is supported",
        )

    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        raise TypeError("schema properties must be an object")
    if schema.get("additionalProperties") is False:
        unknown = sorted(set(value) - set(properties), key=lambda key: key.encode("utf-8"))
        if unknown:
            path = _pointer(unknown[0])
            raise ContractValidationError("INVALID_REQUEST", path, "unknown field")

    required = schema.get("required", [])
    if not isinstance(required, list):
        raise TypeError("schema required must be an array")
    missing = sorted((field for field in required if field not in value), key=str)
    if missing:
        raise ContractValidationError(
            "INVALID_REQUEST", _pointer(str(missing[0])), "required field is missing"
        )

    for key, property_schema in properties.items():
        if key in value and isinstance(property_schema, dict):
            _validate_property(str(key), value[key], property_schema)


def _validate_property(key: str, value: object, schema: Schema) -> None:
    if "const" in schema and not _json_equal(value, schema["const"]):
        raise ContractValidationError("INVALID_REQUEST", _pointer(key), "constant does not match")
    expected_type = schema.get("type")
    if expected_type == "string" and not isinstance(value, str):
        raise ContractValidationError("INVALID_REQUEST", _pointer(key), "must be a string")
    if expected_type == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
        raise ContractValidationError("INVALID_REQUEST", _pointer(key), "must be an integer")


def _json_equal(left: object, right: object) -> bool:
    if left is None or right is None:
        return left is right
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if isinstance(left, str) or isinstance(right, str):
        return isinstance(left, str) and isinstance(right, str) and left == right
    if isinstance(left, list) or isinstance(right, list):
        return (
            isinstance(left, list)
            and isinstance(right, list)
            and len(left) == len(right)
            and all(_json_equal(left_item, right_item) for left_item, right_item in zip(left, right))
        )
    if isinstance(left, dict) or isinstance(right, dict):
        return (
            isinstance(left, dict)
            and isinstance(right, dict)
            and left.keys() == right.keys()
            and all(_json_equal(left[key], right[key]) for key in left)
        )
    return False


def _pointer(token: str) -> str:
    return "/" + token.replace("~", "~0").replace("/", "~1")
