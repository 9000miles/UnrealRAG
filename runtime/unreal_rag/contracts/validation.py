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


def validate_json_schema(
    schema: Schema | bool,
    value: object,
    *,
    root: Schema | None = None,
    path: str = "",
) -> None:
    """Validate the strict JSON Schema subset used by the frozen contracts."""
    if schema is False:
        raise ContractValidationError("INVALID_REQUEST", path, "value is forbidden")
    if schema is True:
        return
    document = root or schema
    if "$ref" in schema:
        reference = schema["$ref"]
        if not isinstance(reference, str) or not reference.startswith("#/$defs/"):
            raise TypeError("only local $defs references are supported")
        target: object = document
        for token in reference[2:].split("/"):
            if not isinstance(target, dict) or token not in target:
                raise TypeError(f"unresolved schema reference: {reference}")
            target = target[token]
        if not isinstance(target, dict):
            raise TypeError(f"schema reference is not an object: {reference}")
        validate_json_schema(target, value, root=document, path=path)
        return

    branches = schema.get("oneOf")
    if isinstance(branches, list):
        successes = 0
        for branch in branches:
            try:
                if not isinstance(branch, dict):
                    raise TypeError("oneOf branch must be an object")
                validate_json_schema(branch, value, root=document, path=path)
                successes += 1
            except ContractValidationError:
                pass
        if successes != 1:
            raise ContractValidationError("INVALID_REQUEST", path, "must match exactly one union branch")
        return

    all_of = schema.get("allOf")
    if isinstance(all_of, list):
        for branch in all_of:
            if not isinstance(branch, dict):
                raise TypeError("allOf branch must be an object")
            validate_json_schema(branch, value, root=document, path=path)

    any_of = schema.get("anyOf")
    if isinstance(any_of, list) and not any(_branch_matches(branch, value, document, path) for branch in any_of):
        raise ContractValidationError("INVALID_REQUEST", path, "must match at least one union branch")

    condition = schema.get("if")
    if isinstance(condition, dict):
        selected = schema.get("then") if _branch_matches(condition, value, document, path) else schema.get("else")
        if selected is False:
            raise ContractValidationError("INVALID_REQUEST", path, "conditional branch forbids value")
        if isinstance(selected, dict):
            validate_json_schema(selected, value, root=document, path=path)

    if "const" in schema and not _json_equal(value, schema["const"]):
        raise ContractValidationError("INVALID_REQUEST", path, "constant does not match")
    enum = schema.get("enum")
    if isinstance(enum, list) and not any(_json_equal(value, item) for item in enum):
        raise ContractValidationError("INVALID_REQUEST", path, "value is not in the closed enum")

    expected = schema.get("type")
    expected_types = [expected] if isinstance(expected, str) else expected if isinstance(expected, list) else []
    valid_type = not expected_types or any(
        {
            "null": value is None,
            "boolean": isinstance(value, bool),
            "integer": isinstance(value, int) and not isinstance(value, bool),
            "number": isinstance(value, (int, float)) and not isinstance(value, bool),
            "string": isinstance(value, str),
            "array": isinstance(value, list),
            "object": isinstance(value, dict),
        }.get(item, True)
        for item in expected_types
        if isinstance(item, str)
    )
    if not valid_type:
        raise ContractValidationError("INVALID_REQUEST", path, f"must be {expected}")

    if isinstance(value, dict):
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, dict) or not isinstance(required, list):
            raise TypeError("object schema properties/required are malformed")
        missing = [name for name in required if name not in value]
        if missing:
            raise ContractValidationError("INVALID_REQUEST", path + _pointer(str(missing[0])), "required field is missing")
        if schema.get("additionalProperties") is False:
            unknown = sorted(set(value) - set(properties), key=lambda item: item.encode("utf-8"))
            if unknown:
                raise ContractValidationError("INVALID_REQUEST", path + _pointer(unknown[0]), "unknown field")
        for name, child in properties.items():
            if name in value:
                if child is False:
                    raise ContractValidationError("INVALID_REQUEST", path + _pointer(str(name)), "field is forbidden")
                if isinstance(child, dict):
                    validate_json_schema(child, value[name], root=document, path=path + _pointer(str(name)))

    if isinstance(value, list):
        minimum = schema.get("minItems")
        if isinstance(minimum, int) and len(value) < minimum:
            raise ContractValidationError("INVALID_REQUEST", path, "array has too few items")
        if schema.get("uniqueItems") is True:
            for index, item in enumerate(value):
                if any(_json_equal(item, previous) for previous in value[:index]):
                    raise ContractValidationError("INVALID_REQUEST", path, "array items must be unique")
        items = schema.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(value):
                validate_json_schema(items, item, root=document, path=f"{path}/{index}")


def _branch_matches(schema: object, value: object, root: Schema, path: str) -> bool:
    if not isinstance(schema, dict):
        return False
    try:
        validate_json_schema(schema, value, root=root, path=path)
    except ContractValidationError:
        return False
    return True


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
