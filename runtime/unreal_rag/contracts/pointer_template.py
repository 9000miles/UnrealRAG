from __future__ import annotations

from collections.abc import Mapping, Sequence


class PointerTemplateError(ValueError):
    pass


_FORBIDDEN_SCHEMA_KEYS = frozenset({
    "allOf",
    "anyOf",
    "oneOf",
    "not",
    "if",
    "then",
    "else",
    "dependentSchemas",
    "patternProperties",
    "unevaluatedProperties",
    "contains",
})


def parse_pointer_template(template: str) -> tuple[str, ...]:
    if not isinstance(template, str) or not template.startswith("/"):
        raise PointerTemplateError("pointer template must be a non-root RFC 6901 pointer")
    tokens: list[str] = []
    for raw in template[1:].split("/"):
        if raw == "**" or raw.isdecimal():
            raise PointerTemplateError("pointer template contains an unsupported token")
        index = 0
        decoded: list[str] = []
        while index < len(raw):
            if raw[index] != "~":
                decoded.append(raw[index])
                index += 1
                continue
            if index + 1 >= len(raw) or raw[index + 1] not in {"0", "1"}:
                raise PointerTemplateError("pointer template contains invalid RFC 6901 escaping")
            decoded.append("~" if raw[index + 1] == "0" else "/")
            index += 2
        token = "".join(decoded)
        if "*" in token and token != "*":
            raise PointerTemplateError("wildcard must occupy a complete token")
        tokens.append(token)
    return tuple(tokens)


def _resolve_local(
    schema: Mapping[str, object],
    root: Mapping[str, object],
    seen: frozenset[str],
) -> Mapping[str, object] | None:
    reference = schema.get("$ref")
    if reference is None:
        return schema
    if not isinstance(reference, str) or not reference.startswith("#/$defs/") or reference in seen:
        return None
    target: object = root
    for raw in reference[2:].split("/"):
        token = raw.replace("~1", "/").replace("~0", "~")
        if not isinstance(target, Mapping) or token not in target:
            return None
        target = target[token]
    if not isinstance(target, Mapping):
        return None
    return _resolve_local(target, root, seen | {reference})


def pointer_template_is_required(schema: object, template: str) -> bool:
    try:
        tokens = parse_pointer_template(template)
    except PointerTemplateError:
        return False
    if not isinstance(schema, Mapping):
        return False
    root = schema
    current: Mapping[str, object] | None = schema
    for token in tokens:
        if current is None:
            return False
        current = _resolve_local(current, root, frozenset())
        if current is None or any(key in current for key in _FORBIDDEN_SCHEMA_KEYS):
            return False
        if token == "*":
            if current.get("type") != "array" or "prefixItems" in current:
                return False
            items = current.get("items")
            current = items if isinstance(items, Mapping) else None
            continue
        if current.get("type") != "object":
            return False
        properties = current.get("properties")
        required = current.get("required")
        if (
            not isinstance(properties, Mapping)
            or not isinstance(required, Sequence)
            or isinstance(required, (str, bytes))
            or token not in properties
            or token not in required
        ):
            return False
        child = properties[token]
        current = child if isinstance(child, Mapping) else None
    return current is not None


def validate_pointer_template_value(value: object, template: str) -> bool:
    try:
        tokens = parse_pointer_template(template)
    except PointerTemplateError:
        return False
    frontier = [value]
    for token in tokens:
        next_frontier: list[object] = []
        for current in frontier:
            if token == "*":
                if not isinstance(current, list):
                    return False
                next_frontier.extend(current)
            else:
                if not isinstance(current, Mapping) or token not in current:
                    return False
                next_frontier.append(current[token])
        frontier = next_frontier
    return True
