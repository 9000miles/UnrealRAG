from __future__ import annotations

import re

from .base import ParseDiagnostic, ParsedNode, ParseRequest, ParseResult
from .fallback import fallback_parse

_MARKDOWN_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def parse_markup(request: ParseRequest, *, language: str) -> ParseResult:
    try:
        request.text.encode("utf-8", errors="strict")
    except UnicodeError as exc:
        return fallback_parse(
            request,
            language=language,
            diagnostic=ParseDiagnostic("PARSER_SPECIALIZED_FAILED", str(exc)),
        )
    lines = request.text.splitlines()
    if language == "markdown":
        starts: list[tuple[str, int]] = []
        for index, line in enumerate(lines, 1):
            match = _MARKDOWN_HEADING.match(line)
            if match:
                starts.append((match.group(2), index))
        nodes = tuple(
            ParsedNode(
                "heading",
                name,
                start,
                starts[index + 1][1] - 1 if index + 1 < len(starts) else max(start, len(lines)),
            )
            for index, (name, start) in enumerate(starts)
        )
        return ParseResult(
            language=language, parser="markdown-headings-v1", fallback=False, nodes=nodes
        )
    return ParseResult(
        language=language,
        parser=f"{language}-document-v1",
        fallback=False,
        nodes=(ParsedNode("document", request.relative_path, 1, max(1, len(lines))),),
    )
