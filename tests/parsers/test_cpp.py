from __future__ import annotations

from unreal_rag.parsers.base import ParseRequest
from unreal_rag.parsers.registry import ParserRegistry


def test_cpp_uses_tree_sitter_and_preserves_symbol_lines() -> None:
    source = (
        "// header\nnamespace Game {\nclass Hero {\npublic:\n  void Jump() { Tick(); }\n};\n}\n"
    )
    result = ParserRegistry.v1().parse(ParseRequest("Source/Hero.cpp", source))

    assert result.parser == "tree-sitter-cpp"
    assert result.fallback is False
    assert [(node.kind, node.name, node.line_start, node.line_end) for node in result.nodes] == [
        ("namespace", "Game", 2, 7),
        ("class", "Hero", 3, 6),
        ("function", "Jump", 5, 5),
    ]
    assert result.diagnostics == ()


def test_cpp_parse_error_falls_back_without_relationships() -> None:
    source = "class Broken {\n  void Missing(\n"
    result = ParserRegistry.v1().parse(ParseRequest("Source/Broken.cpp", source))

    assert result.fallback is True
    assert result.nodes[0].kind == "fallback_text"
    assert result.relationships == ()
    assert result.diagnostics[0].code == "PARSER_SPECIALIZED_FAILED"
