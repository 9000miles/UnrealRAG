from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

import tree_sitter_cpp
from tree_sitter import Language, Node, Parser

from .base import ParseDiagnostic, ParsedNode, ParsedRelationship, ParseRequest, ParseResult
from .fallback import fallback_parse

_CPP_LANGUAGE = Language(tree_sitter_cpp.language())
_CPP_PARSER = Parser(_CPP_LANGUAGE)
_KIND_BY_NODE = {
    "namespace_definition": "namespace",
    "class_specifier": "class",
    "struct_specifier": "struct",
    "enum_specifier": "enum",
    "function_definition": "function",
}


@dataclass(frozen=True, slots=True)
class _Symbol:
    node: Node
    parsed: ParsedNode
    class_name: str | None
    definition: bool
    override: bool = False


def _walk(node: Node) -> Iterator[Node]:
    yield node
    for child in node.children:
        yield from _walk(child)


def _text(source: bytes, node: Node | None) -> str:
    if node is None:
        return ""
    return source[node.start_byte : node.end_byte].decode("utf-8")


def _line_end(node: Node) -> int:
    return max(node.start_point.row + 1, node.end_point.row + (node.end_point.column > 0))


def _name_node(node: Node) -> Node | None:
    direct = node.child_by_field_name("name")
    if direct is not None:
        return direct
    declarator = node.child_by_field_name("declarator")
    while declarator is not None:
        nested = declarator.child_by_field_name("declarator")
        if nested is None:
            return declarator
        declarator = nested
    return None


def _function_declarator(node: Node) -> Node | None:
    declarator = node.child_by_field_name("declarator")
    while declarator is not None and declarator.type != "function_declarator":
        declarator = declarator.child_by_field_name("declarator")
    return declarator


def _declarator_name(node: Node | None) -> Node | None:
    current = node
    while current is not None:
        nested = current.child_by_field_name("declarator")
        if nested is None:
            return current
        current = nested
    return None


def _canonical_parameter_type(source: bytes, parameter: Node) -> str:
    default = parameter.child_by_field_name("default_value")
    end_byte = default.start_byte if default is not None else parameter.end_byte
    raw = bytearray(source[parameter.start_byte:end_byte])
    if default is not None:
        while raw and chr(raw[-1]).isspace():
            raw.pop()
        if raw.endswith(b"="):
            raw.pop()
    name_node = _declarator_name(parameter.child_by_field_name("declarator"))
    if name_node is not None and parameter.start_byte <= name_node.start_byte < end_byte:
        start = name_node.start_byte - parameter.start_byte
        finish = min(name_node.end_byte, end_byte) - parameter.start_byte
        del raw[start:finish]
    return "".join(raw.decode("utf-8").split())


def _function_identity(source: bytes, node: Node) -> tuple[str, str, str | None]:
    declarator = _function_declarator(node)
    if declarator is None:
        return "", "function", None
    name_node = declarator.child_by_field_name("declarator")
    raw_name = _text(source, name_node).strip()
    simple_name = raw_name.rsplit("::", 1)[-1]
    owner = raw_name.rsplit("::", 1)[0] if "::" in raw_name else None
    parameters = declarator.child_by_field_name("parameters")
    parameter_types = () if parameters is None else tuple(
        _canonical_parameter_type(source, parameter)
        for parameter in parameters.named_children
        if parameter.type in {"parameter_declaration", "optional_parameter_declaration"}
    )
    parameter_text = ",".join(parameter_types)
    return simple_name, f"{simple_name}({parameter_text})", owner


def _qualified(scope: tuple[str, ...], name: str) -> str:
    return "::".join((*scope, name)) if scope else name


def _collect_symbols(
    source: bytes,
    node: Node,
    *,
    scope: tuple[str, ...] = (),
    current_class: str | None = None,
) -> list[_Symbol]:
    symbols: list[_Symbol] = []
    kind = _KIND_BY_NODE.get(node.type)
    is_function_declaration = node.type == "field_declaration" and _function_declarator(node) is not None
    next_scope = scope
    next_class = current_class
    if kind is not None or is_function_declaration:
        effective_kind = "function" if is_function_declaration else kind
        if effective_kind == "function":
            name, signature, explicit_owner = _function_identity(source, node)
            owner = explicit_owner or current_class
            qualified_name = f"{owner}::{name}" if owner else _qualified(scope, name)
            class_name = owner
        else:
            name_node = _name_node(node)
            name = _text(source, name_node)
            signature = effective_kind or "symbol"
            qualified_name = _qualified(scope, name)
            class_name = current_class
        if name:
            parsed = ParsedNode(
                kind=effective_kind or "symbol",
                name=name,
                line_start=node.start_point.row + 1,
                line_end=_line_end(node),
                qualified_name=qualified_name,
                signature=signature,
            )
            declarator_text = _text(source, _function_declarator(node))
            symbols.append(
                _Symbol(
                    node,
                    parsed,
                    class_name,
                    definition=node.type == "function_definition",
                    override="override" in declarator_text.split(),
                )
            )
            if effective_kind in {"namespace", "class", "struct"}:
                next_scope = (*scope, name)
            if effective_kind in {"class", "struct"}:
                next_class = qualified_name
    for child in node.children:
        symbols.extend(
            _collect_symbols(source, child, scope=next_scope, current_class=next_class)
        )
    return symbols


def _canonical_symbols(symbols: list[_Symbol]) -> list[_Symbol]:
    canonical: dict[tuple[str, str, str], tuple[int, _Symbol]] = {}
    for order, symbol in enumerate(symbols):
        key = (
            symbol.parsed.kind,
            symbol.parsed.qualified_name or symbol.parsed.name,
            symbol.parsed.signature or "",
        )
        current = canonical.get(key)
        if current is None:
            canonical[key] = (order, symbol)
        elif symbol.definition and not current[1].definition:
            canonical[key] = (current[0], symbol)
    return [symbol for _, symbol in sorted(canonical.values(), key=lambda item: item[0])]


def _unique_by_name(symbols: list[_Symbol]) -> dict[str, str]:
    counts = Counter(symbol.parsed.name for symbol in symbols)
    return {
        symbol.parsed.name: symbol.parsed.qualified_name or symbol.parsed.name
        for symbol in symbols
        if counts[symbol.parsed.name] == 1
    }


def _class_bases(source: bytes, symbols: list[_Symbol]) -> dict[str, tuple[str, ...]]:
    unique = _unique_by_name(symbols)
    result: dict[str, tuple[str, ...]] = {}
    for symbol in symbols:
        if symbol.parsed.kind not in {"class", "struct"}:
            continue
        clause = next((child for child in symbol.node.children if child.type == "base_class_clause"), None)
        bases: list[str] = []
        if clause is not None:
            for child in clause.named_children:
                if child.type in {"type_identifier", "qualified_identifier", "template_type"}:
                    raw = _text(source, child).strip()
                    bases.append(unique.get(raw, raw))
        result[symbol.parsed.qualified_name or symbol.parsed.name] = tuple(bases)
    return result


def _function_context(symbols: list[_Symbol], node: Node) -> _Symbol | None:
    candidates = [
        symbol
        for symbol in symbols
        if symbol.definition
        and symbol.parsed.kind == "function"
        and symbol.node.start_byte <= node.start_byte
        and node.end_byte <= symbol.node.end_byte
    ]
    return min(candidates, key=lambda value: value.node.end_byte - value.node.start_byte, default=None)


def _parameter_types(signature: str) -> tuple[str, ...]:
    parameters = signature.partition("(")[2].removesuffix(")").strip()
    if not parameters or parameters == "void":
        return ()
    result: list[str] = []
    for parameter in parameters.split(","):
        normalized = " ".join(parameter.strip().split())
        normalized = normalized.split("=", 1)[0].strip()
        parts = normalized.split()
        if len(parts) > 1 and parts[-1].replace("*", "").replace("&", "").isidentifier():
            normalized = " ".join(parts[:-1])
        result.append(normalized.replace(" ", ""))
    return tuple(result)


def _argument_types(source: bytes, arguments: Node) -> tuple[str | None, ...]:
    inferred: list[str | None] = []
    for argument in arguments.named_children:
        text = _text(source, argument).strip()
        if argument.type == "number_literal":
            inferred.append("float" if any(marker in text.lower() for marker in (".", "e", "f")) else "int")
        elif argument.type == "string_literal":
            inferred.append("constchar*")
        elif argument.type in {"true", "false"} or text in {"true", "false"}:
            inferred.append("bool")
        else:
            inferred.append(None)
    return tuple(inferred)


def _resolve_callable(
    name: str,
    *,
    argument_types: tuple[str | None, ...],
    function: _Symbol,
    symbols: list[_Symbol],
    bases: dict[str, tuple[str, ...]],
) -> _Symbol | None:
    raw = name.strip()
    candidates = [
        symbol
        for symbol in symbols
        if symbol.parsed.kind == "function"
        and len(_parameter_types(symbol.parsed.signature or "")) == len(argument_types)
        and (
            symbol.parsed.name == raw
            or symbol.parsed.qualified_name == raw
            or (symbol.parsed.qualified_name or "").endswith(f"::{raw}")
        )
    ]
    if any(value is not None for value in argument_types):
        typed = [
            symbol
            for symbol in candidates
            if all(
                actual is None or actual == expected
                for actual, expected in zip(
                    argument_types,
                    _parameter_types(symbol.parsed.signature or ""),
                    strict=True,
                )
            )
        ]
        if typed:
            candidates = typed
    if function.class_name:
        local = [symbol for symbol in candidates if symbol.class_name == function.class_name]
        if len(local) == 1:
            return local[0]
        inherited_owners = bases.get(function.class_name, ())
        inherited = [symbol for symbol in candidates if symbol.class_name in inherited_owners]
        if len(inherited) == 1:
            return inherited[0]
    return candidates[0] if len(candidates) == 1 else None


def _relationship_facts(
    source: bytes,
    root: Node,
    raw_symbols: list[_Symbol],
    symbols: list[_Symbol],
) -> tuple[ParsedRelationship, ...]:
    facts: list[ParsedRelationship] = []
    bases = _class_bases(source, symbols)
    symbol_by_qualified = {
        symbol.parsed.qualified_name: symbol for symbol in symbols if symbol.parsed.qualified_name
    }

    for class_name, parents in bases.items():
        class_symbol = symbol_by_qualified[class_name]
        for parent in parents:
            facts.append(
                ParsedRelationship(
                    "inherits",
                    class_name,
                    parent,
                    class_symbol.parsed.line_start,
                    class_symbol.parsed.signature,
                    (symbol_by_qualified[parent].parsed.signature if parent in symbol_by_qualified else None),
                )
            )

    seen_declared: set[tuple[str, str]] = set()
    seen_implemented: set[tuple[str, str]] = set()
    for function in (item for item in raw_symbols if item.parsed.kind == "function" and item.class_name):
        owner = function.class_name
        assert owner is not None
        owner_symbol = symbol_by_qualified.get(owner)
        if owner_symbol is None:
            continue
        qualified_name = function.parsed.qualified_name or function.parsed.name
        identity = (qualified_name, function.parsed.signature or "")
        if not function.definition and identity not in seen_declared:
            seen_declared.add(identity)
            facts.append(
                ParsedRelationship(
                    "declared_in", qualified_name, owner, function.parsed.line_start,
                    function.parsed.signature,
                    owner_symbol.parsed.signature,
                )
            )
        if function.definition and identity not in seen_implemented:
            seen_implemented.add(identity)
            facts.append(
                ParsedRelationship(
                    "implemented_in", qualified_name, owner, function.parsed.line_start,
                    function.parsed.signature,
                    owner_symbol.parsed.signature,
                )
            )
        if function.override:
            inherited = [
                symbol_by_qualified.get(f"{base}::{function.parsed.name}")
                for base in bases.get(owner, ())
            ]
            inherited = [
                item for item in inherited
                if item is not None and item.parsed.signature == function.parsed.signature
            ]
            if len(inherited) == 1 and inherited[0] is not None:
                target = inherited[0]
                facts.append(
                    ParsedRelationship(
                        "overrides", qualified_name,
                        target.parsed.qualified_name or target.parsed.name,
                        function.parsed.line_start,
                        function.parsed.signature,
                        target.parsed.signature,
                    )
                )

    for node in _walk(root):
        containing_function = _function_context(raw_symbols, node)
        if containing_function is None:
            continue
        source_name = containing_function.parsed.qualified_name or containing_function.parsed.name
        if node.type == "call_expression":
            called = node.child_by_field_name("function")
            arguments = node.child_by_field_name("arguments")
            if called is None or arguments is None:
                continue
            argument_types = _argument_types(source, arguments)
            call_target = _resolve_callable(
                _text(source, called), argument_types=argument_types, function=containing_function,
                symbols=symbols, bases=bases,
            )
            if call_target is not None:
                facts.append(
                    ParsedRelationship(
                        "calls", source_name,
                        call_target.parsed.qualified_name or call_target.parsed.name,
                        node.start_point.row + 1,
                        containing_function.parsed.signature,
                        call_target.parsed.signature,
                    )
                )
        elif node.type in {"type_identifier", "qualified_identifier"}:
            target_name = _text(source, node).strip()
            resolved = _unique_by_name(symbols).get(
                target_name, target_name if target_name in symbol_by_qualified else None
            )
            if resolved is not None and resolved not in {source_name, containing_function.class_name}:
                reference_target = symbol_by_qualified.get(resolved)
                facts.append(
                    ParsedRelationship(
                        "references", source_name, resolved, node.start_point.row + 1,
                        containing_function.parsed.signature,
                        reference_target.parsed.signature if reference_target else None,
                    )
                )

    unique = {
        (
            fact.relation_type, fact.source_name, fact.target_name, fact.line,
            fact.source_signature, fact.target_signature,
        ): fact
        for fact in facts
    }
    return tuple(
        unique[key]
        for key in sorted(unique, key=lambda value: tuple(str(part).encode("utf-8") for part in value))
    )


def parse_cpp(request: ParseRequest, *, language: str) -> ParseResult:
    try:
        source = request.text.encode("utf-8", errors="strict")
        tree = _CPP_PARSER.parse(source)
    except (UnicodeError, ValueError) as exc:
        return fallback_parse(
            request,
            language=language,
            diagnostic=ParseDiagnostic("PARSER_SPECIALIZED_FAILED", str(exc)),
        )
    if tree.root_node.has_error:
        return fallback_parse(
            request,
            language=language,
            diagnostic=ParseDiagnostic(
                "PARSER_SPECIALIZED_FAILED", "tree-sitter-cpp reported syntax errors"
            ),
        )
    raw_symbols = _collect_symbols(source, tree.root_node)
    symbols = _canonical_symbols(raw_symbols)
    return ParseResult(
        language=language,
        parser="tree-sitter-cpp",
        fallback=False,
        nodes=tuple(symbol.parsed for symbol in symbols),
        relationships=_relationship_facts(source, tree.root_node, raw_symbols, symbols),
    )
