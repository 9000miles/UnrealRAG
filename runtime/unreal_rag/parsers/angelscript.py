from __future__ import annotations

import re
from collections.abc import Callable

from .base import ParseDiagnostic, ParsedNode, ParseRequest, ParseResult
from .fallback import fallback_parse

_TYPE_RE = re.compile(
    r"^\s*(?:[A-Za-z_][\w<>:\[\]]*\s+)*(class|struct|enum|namespace)\s+([A-Za-z_]\w*)"
)
_FUNCTION_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|static|virtual|override|final|const|async|export)\s+)*"
    r"(?:[A-Za-z_][\w<>:\[\],?]*\s+)+([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:\{|=>)"
)


def _validate_balanced_source(text: str) -> None:
    pairs = {"(": ")", "[": "]", "{": "}"}
    closing = set(pairs.values())
    stack: list[str] = []
    quote: str | None = None
    escaped = False
    line_comment = False
    block_comment = False
    index = 0
    while index < len(text):
        char = text[index]
        following = text[index + 1] if index + 1 < len(text) else ""
        if line_comment:
            if char == "\n":
                line_comment = False
            index += 1
            continue
        if block_comment:
            if char == "*" and following == "/":
                block_comment = False
                index += 2
            else:
                index += 1
            continue
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            index += 1
            continue
        if char == "/" and following == "/":
            line_comment = True
            index += 2
            continue
        if char == "/" and following == "*":
            block_comment = True
            index += 2
            continue
        if char in {'"', "'", "`"}:
            quote = char
        elif char in pairs:
            stack.append(pairs[char])
        elif char in closing:
            if not stack or stack.pop() != char:
                raise ValueError("unbalanced source delimiters")
        index += 1
    if quote is not None or block_comment or stack:
        raise ValueError("unterminated source construct")


def _brace_end(lines: list[str], start: int) -> int:
    balance = 0
    seen = False
    for index in range(start, len(lines)):
        for char in lines[index]:
            if char == "{":
                balance += 1
                seen = True
            elif char == "}" and seen:
                balance -= 1
        if seen and balance <= 0:
            return index + 1
    return start + 1


def parse_code_like(request: ParseRequest, *, language: str, parser: str) -> ParseResult:
    try:
        request.text.encode("utf-8", errors="strict")
        _validate_balanced_source(request.text)
        lines = request.text.splitlines()
        nodes: list[ParsedNode] = []
        for index, line in enumerate(lines):
            type_match = _TYPE_RE.match(line)
            if type_match:
                nodes.append(
                    ParsedNode(
                        type_match.group(1),
                        type_match.group(2),
                        index + 1,
                        _brace_end(lines, index),
                    )
                )
            function_match = _FUNCTION_RE.match(line)
            if function_match and not type_match:
                nodes.append(
                    ParsedNode(
                        "function", function_match.group(1), index + 1, _brace_end(lines, index)
                    )
                )
        return ParseResult(language=language, parser=parser, fallback=False, nodes=tuple(nodes))
    except (UnicodeError, ValueError) as exc:
        return fallback_parse(
            request,
            language=language,
            diagnostic=ParseDiagnostic("PARSER_SPECIALIZED_FAILED", str(exc)),
        )


ParserFunction = Callable[[ParseRequest], ParseResult]
