from __future__ import annotations

from html.parser import HTMLParser

import tree_sitter_css
import tree_sitter_html
import tree_sitter_javascript
import tree_sitter_typescript

from .base import ParseDiagnostic, ParsedNode, ParseRequest, ParseResult
from .fallback import fallback_parse
from .tree_sitter_parser import parse_tree_sitter

_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_REGION_TAGS = frozenset({"template", "script", "style"})


def parse_web_code(request: ParseRequest, *, language: str) -> ParseResult:
    if language in {"typescript", "tsx"}:
        capsule = (
            tree_sitter_typescript.language_tsx()
            if language == "tsx"
            else tree_sitter_typescript.language_typescript()
        )
        parser_id = "tree-sitter-tsx" if language == "tsx" else "tree-sitter-typescript"
    else:
        capsule = tree_sitter_javascript.language()
        parser_id = "tree-sitter-javascript"
    return parse_tree_sitter(
        request, language=language, parser_id=parser_id, grammar_capsule=capsule
    )


def parse_html(request: ParseRequest) -> ParseResult:
    validator = _StrictHtmlValidator(request.text, collect_regions=False)
    try:
        validator.feed(request.text)
        validator.close()
        validator.finish()
    except (UnicodeError, ValueError) as exc:
        return fallback_parse(
            request,
            language="html",
            diagnostic=ParseDiagnostic("PARSER_SPECIALIZED_FAILED", str(exc)),
        )
    return parse_tree_sitter(
        request,
        language="html",
        parser_id="tree-sitter-html",
        grammar_capsule=tree_sitter_html.language(),
    )


def parse_css(request: ParseRequest) -> ParseResult:
    return parse_tree_sitter(
        request,
        language="css",
        parser_id="tree-sitter-css",
        grammar_capsule=tree_sitter_css.language(),
    )


class _StrictHtmlValidator(HTMLParser):
    def __init__(self, text: str, *, collect_regions: bool) -> None:
        super().__init__(convert_charrefs=False)
        self._text = text
        self._line_offsets = _line_offsets(text)
        self._stack: list[tuple[str, int, int, dict[str, str | None]]] = []
        self._seen_regions: set[str] = set()
        self._collect_regions = collect_regions
        self.regions: list[tuple[str, int, int, int, int, dict[str, str | None]]] = []

    def _offset(self) -> int:
        line, column = self.getpos()
        return self._line_offsets[line - 1] + column

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {name.lower(): value for name, value in attrs}
        top_level = not self._stack
        if self._collect_regions and top_level and tag not in _REGION_TAGS:
            raise ValueError("Vue SFC top level may only contain template/script/style regions")
        if self._collect_regions and top_level:
            if tag in self._seen_regions:
                raise ValueError(f"duplicate Vue {tag} region")
            self._seen_regions.add(tag)
        if tag not in _VOID_TAGS:
            start_offset = self._offset()
            start_text = self.get_starttag_text() or ""
            content_start = start_offset + len(start_text)
            self._stack.append((tag, start_offset, content_start, attr_map))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._collect_regions and not self._stack and tag.lower() in _REGION_TAGS:
            raise ValueError("Vue SFC regions cannot be self-closing")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if not self._stack or self._stack[-1][0] != tag:
            raise ValueError(f"mismatched closing tag: {tag}")
        opened_tag, start_offset, content_start, attrs = self._stack.pop()
        if self._collect_regions and not self._stack and opened_tag in _REGION_TAGS:
            end_start = self._offset()
            close_end = end_start + len(f"</{tag}>")
            self.regions.append(
                (opened_tag, start_offset, content_start, end_start, close_end, attrs)
            )

    def handle_data(self, data: str) -> None:
        if self._collect_regions and not self._stack and data.strip():
            raise ValueError("Vue SFC has non-whitespace content outside regions")

    def handle_decl(self, decl: str) -> None:
        if self._collect_regions:
            raise ValueError("Vue SFC declarations are not allowed")

    def unknown_decl(self, data: str) -> None:
        raise ValueError("unsupported HTML declaration")

    def finish(self) -> None:
        if self._stack:
            raise ValueError(f"unclosed tag: {self._stack[-1][0]}")


def _line_offsets(text: str) -> list[int]:
    offsets = [0]
    for index, char in enumerate(text):
        if char == "\n":
            offsets.append(index + 1)
    return offsets


def _line_at(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _validate_vue_region(
    request: ParseRequest,
    *,
    tag: str,
    content_start: int,
    content_end: int,
    attrs: dict[str, str | None],
) -> None:
    content = request.text[content_start:content_end]
    region_request = ParseRequest(f"region.{tag}", content)
    if tag == "template":
        result = parse_html(region_request)
    elif tag == "script":
        lang = (attrs.get("lang") or "javascript").lower()
        if lang not in {"javascript", "js", "typescript", "ts", "tsx"}:
            raise ValueError(f"unsupported Vue script language: {lang}")
        normalized = {"js": "javascript", "ts": "typescript"}.get(lang, lang)
        result = parse_web_code(region_request, language=normalized)
    else:
        lang = (attrs.get("lang") or "css").lower()
        if lang != "css":
            raise ValueError(f"unsupported Vue style language: {lang}")
        result = parse_css(region_request)
    if result.fallback:
        raise ValueError(f"invalid Vue {tag} region: {result.diagnostics[0].message}")


def parse_vue(request: ParseRequest) -> ParseResult:
    try:
        request.text.encode("utf-8", errors="strict")
        validator = _StrictHtmlValidator(request.text, collect_regions=True)
        validator.feed(request.text)
        validator.close()
        validator.finish()
        if not validator.regions and request.text.strip():
            raise ValueError("Vue SFC contains no template/script/style region")
        nodes: list[ParsedNode] = []
        for tag, start_offset, content_start, content_end, close_end, attrs in validator.regions:
            _validate_vue_region(
                request,
                tag=tag,
                content_start=content_start,
                content_end=content_end,
                attrs=attrs,
            )
            nodes.append(
                ParsedNode(
                    "region",
                    tag,
                    _line_at(request.text, start_offset),
                    _line_at(request.text, close_end - 1),
                    region=tag,
                )
            )
    except (UnicodeError, ValueError) as exc:
        return fallback_parse(
            request,
            language="vue",
            diagnostic=ParseDiagnostic("PARSER_SPECIALIZED_FAILED", str(exc)),
        )
    return ParseResult(
        language="vue", parser="strict-vue-sfc-v1", fallback=False, nodes=tuple(nodes)
    )
