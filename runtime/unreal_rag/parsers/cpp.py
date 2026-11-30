from __future__ import annotations

from collections.abc import Iterator

import tree_sitter_cpp
from tree_sitter import Language, Node, Parser

from .base import ParseDiagnostic, ParsedNode, ParseRequest, ParseResult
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


def _walk(node: Node) -> Iterator[Node]:
    yield node
    for child in node.children:
        yield from _walk(child)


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
    nodes: list[ParsedNode] = []
    for node in _walk(tree.root_node):
        kind = _KIND_BY_NODE.get(node.type)
        if kind is None:
            continue
        name_node = _name_node(node)
        if name_node is None:
            continue
        name = source[name_node.start_byte : name_node.end_byte].decode("utf-8")
        nodes.append(
            ParsedNode(
                kind=kind,
                name=name,
                line_start=node.start_point.row + 1,
                line_end=max(
                    node.start_point.row + 1, node.end_point.row + (node.end_point.column > 0)
                ),
            )
        )
    return ParseResult(
        language=language, parser="tree-sitter-cpp", fallback=False, nodes=tuple(nodes)
    )
