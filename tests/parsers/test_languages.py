from __future__ import annotations

import pytest
from unreal_rag.parsers.base import ParseRequest
from unreal_rag.parsers.registry import ParserRegistry


@pytest.mark.parametrize(
    ("path", "source", "expected"),
    [
        (
            "Scripts/Hero.as",
            "class Hero\n{\n  void Jump() {}\n}\n",
            [("fallback_text", "Scripts/Hero.as", 1, 4)],
        ),
        (
            "Source/Hero.cs",
            "class Hero\n{\n  public void Jump() {}\n}\n",
            [("class", "Hero", 1, 4), ("function", "Jump", 3, 3)],
        ),
        ("Web/a.ts", "export function run() { return 1; }\n", [("function", "run", 1, 1)]),
        ("Config/a.ini", "[Core]\nKey=Value\n", [("section", "Core", 1, 2)]),
        ("Docs/a.md", "# Title\ntext\n", [("heading", "Title", 1, 2)]),
    ],
)
def test_specialized_parsers_preserve_line_golden(
    path: str, source: str, expected: list[tuple[str, str, int, int]]
) -> None:
    result = ParserRegistry.v1().parse(ParseRequest(path, source))
    assert [
        (node.kind, node.name, node.line_start, node.line_end) for node in result.nodes
    ] == expected
    assert result.fallback is path.endswith(".as")


def test_vue_splits_regions_and_preserves_original_lines() -> None:
    source = "<template>\n<div>Hello</div>\n</template>\n<script>\nconst x = 1\n</script>\n<style>\n.x {}\n</style>\n"
    result = ParserRegistry.v1().parse(ParseRequest("Web/App.vue", source))

    assert [(node.region, node.line_start, node.line_end) for node in result.nodes] == [
        ("template", 1, 3),
        ("script", 4, 6),
        ("style", 7, 9),
    ]




def test_fallback_never_emits_relationships() -> None:
    result = ParserRegistry.v1().parse(ParseRequest("Docs/a.rst", "Title\n=====\n\ud800"))
    assert result.fallback is True
    assert result.relationships == ()
    assert result.diagnostics


def test_normal_html_allows_nested_script_style_and_template() -> None:
    source = (
        "<!doctype html>\n<html>\n<head><style>body{color:red}</style></head>\n"
        "<body><template><div></div></template><script>console.log(1)</script></body>\n</html>"
    )
    result = ParserRegistry.v1().parse(ParseRequest("Web/index.html", source))

    assert result.fallback is False
    assert result.parser == "tree-sitter-html"


def test_vue_allows_nested_template_and_preserves_multiline_region_start_lines() -> None:
    source = (
        '<template\n functional>\n<div><template v-if="ok"><span>x</span></template></div>\n'
        '</template>\n<script\n lang="ts">\nconst x: number = 1\n</script>\n'
    )
    result = ParserRegistry.v1().parse(ParseRequest("Web/App.vue", source))

    assert result.fallback is False
    assert [(node.region, node.line_start, node.line_end) for node in result.nodes] == [
        ("template", 1, 4),
        ("script", 5, 8),
    ]


@pytest.mark.parametrize(
    ("path", "source"),
    [
        ("Scripts/Broken.as", "class X { void f("),
        ("Source/Broken.cs", "class X { void f("),
        ("Web/Broken.ts", "export function f("),
        ("Web/Broken.vue", "<template><div>"),
        ("Config/Broken.json", "{bad"),
        ("Config/Broken.toml", "key = ["),
        ("Config/Broken.xml", "<root>"),
        ("Config/Broken.yaml", "root: ["),
    ],
)
def test_specialized_parser_failure_uses_relationship_free_fallback(
    path: str, source: str
) -> None:
    result = ParserRegistry.v1().parse(ParseRequest(path, source))

    assert result.fallback is True
    assert result.parser == "bounded-text-fallback"
    assert result.relationships == ()
    assert result.diagnostics[0].code == "PARSER_SPECIALIZED_FAILED"


@pytest.mark.parametrize(
    ("path", "source"),
    [
        ("Config/Valid.json", '{"name": "Game"}'),
        ("Config/Valid.toml", 'name = "Game"'),
        ("Config/Valid.xml", "<root><name>Game</name></root>"),
        ("Config/Valid.yaml", "name: Game\n"),
    ],
)
def test_structured_config_requires_successful_syntax_parse(path: str, source: str) -> None:
    result = ParserRegistry.v1().parse(ParseRequest(path, source))

    assert result.fallback is False
    assert result.relationships == ()


@pytest.mark.parametrize(
    "path",
    ["../evil.cpp", "a/../../evil.cpp", "C:/evil.cpp", "a//b.cpp", "./a.cpp", "http:evil.cpp"],
)
def test_parse_request_rejects_noncanonical_paths(path: str) -> None:
    with pytest.raises(ValueError, match="canonical relative POSIX"):
        ParseRequest(path, "value")


def test_fallback_is_bounded_by_frozen_line_limit() -> None:
    source = "x\n" * 1_000_001
    result = ParserRegistry.v1().parse(ParseRequest("Scripts/Huge.as", source))

    assert result.fallback is True
    assert [(node.line_start, node.line_end) for node in result.nodes] == [
        (1, 1_000_000),
        (1_000_001, 1_000_001),
    ]


@pytest.mark.parametrize(
    "source",
    [
        "<!-- <template>fake</template> -->",
        "<template><div></template></div>",
        "<template>\n<div>",
        "<template></template><template></template>",
    ],
)
def test_vue_rejects_comments_and_malformed_or_duplicate_regions(source: str) -> None:
    result = ParserRegistry.v1().parse(ParseRequest("Web/Broken.vue", source))

    assert result.fallback is True
    assert result.relationships == ()
    assert result.diagnostics[0].code == "PARSER_SPECIALIZED_FAILED"
