from __future__ import annotations

import tree_sitter_c_sharp

from .base import ParseRequest, ParseResult
from .tree_sitter_parser import parse_tree_sitter


def parse_csharp(request: ParseRequest) -> ParseResult:
    return parse_tree_sitter(
        request,
        language="csharp",
        parser_id="tree-sitter-c-sharp",
        grammar_capsule=tree_sitter_c_sharp.language(),
    )
