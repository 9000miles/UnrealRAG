from __future__ import annotations

from .base import ParseDiagnostic, ParsedNode, ParseRequest, ParseResult

MAX_FALLBACK_LINES_PER_NODE = 1_000_000


def fallback_parse(
    request: ParseRequest, *, language: str, diagnostic: ParseDiagnostic
) -> ParseResult:
    line_count = max(1, request.text.count("\n") + (not request.text.endswith("\n")))
    nodes = tuple(
        ParsedNode(
            "fallback_text",
            request.relative_path,
            line_start,
            min(line_count, line_start + MAX_FALLBACK_LINES_PER_NODE - 1),
        )
        for line_start in range(1, line_count + 1, MAX_FALLBACK_LINES_PER_NODE)
    )
    return ParseResult(
        language=language,
        parser="bounded-text-fallback",
        fallback=True,
        nodes=nodes,
        relationships=(),
        diagnostics=(diagnostic,),
    )
