from __future__ import annotations

from pathlib import PurePosixPath

from .base import ParseDiagnostic, ParseRequest, ParseResult
from .config import parse_config
from .cpp import parse_cpp
from .csharp import parse_csharp
from .fallback import fallback_parse
from .markup import parse_markup
from .web import parse_css, parse_html, parse_vue, parse_web_code

EXTENSION_LANGUAGE = {
    ".h": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".c": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".inl": "cpp",
    ".as": "angelscript",
    ".cs": "csharp",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".vue": "vue",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "scss",
    ".ini": "ini",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".xml": "xml",
    ".uproject": "json",
    ".uplugin": "json",
    ".md": "markdown",
    ".txt": "text",
    ".rst": "rst",
    ".ps1": "powershell",
    ".bat": "batch",
    ".cmd": "batch",
}


class ParserRegistry:
    @classmethod
    def v1(cls) -> ParserRegistry:
        return cls()

    def parse(self, request: ParseRequest) -> ParseResult:
        suffix = PurePosixPath(request.relative_path).suffix.lower()
        language = EXTENSION_LANGUAGE.get(suffix)
        if language is None:
            raise ValueError("PARSER_UNSUPPORTED_EXTENSION")
        if language in {"cpp", "c"}:
            return parse_cpp(request, language=language)
        if language == "angelscript":
            return fallback_parse(
                request,
                language=language,
                diagnostic=ParseDiagnostic(
                    "PARSER_SPECIALIZED_FAILED",
                    "AngelScript has no bundled reliable grammar in parser-runtime-v1",
                ),
            )
        if language == "csharp":
            return parse_csharp(request)
        if language in {"typescript", "tsx", "javascript"}:
            return parse_web_code(request, language=language)
        if language == "vue":
            return parse_vue(request)
        if language == "html":
            return parse_html(request)
        if language == "css":
            return parse_css(request)
        if language == "scss":
            return fallback_parse(
                request,
                language=language,
                diagnostic=ParseDiagnostic(
                    "PARSER_SPECIALIZED_UNAVAILABLE",
                    "SCSS has no bundled reliable grammar in parser-runtime-v1",
                ),
            )
        if language in {"ini", "json", "yaml", "toml", "xml"}:
            return parse_config(request, language=language)
        return parse_markup(request, language=language)
