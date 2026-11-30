from __future__ import annotations

import configparser
import json
import tomllib
import xml.etree.ElementTree as ET

import yaml

from .base import ParseDiagnostic, ParsedNode, ParseRequest, ParseResult
from .fallback import fallback_parse


def parse_config(request: ParseRequest, *, language: str) -> ParseResult:
    try:
        request.text.encode("utf-8", errors="strict")
    except UnicodeError as exc:
        return fallback_parse(
            request,
            language=language,
            diagnostic=ParseDiagnostic("PARSER_SPECIALIZED_FAILED", str(exc)),
        )
    if language == "ini":
        parser = configparser.ConfigParser(strict=True)
        try:
            parser.read_string(request.text)
        except configparser.Error as exc:
            return fallback_parse(
                request,
                language=language,
                diagnostic=ParseDiagnostic("PARSER_SPECIALIZED_FAILED", str(exc)),
            )
        lines = request.text.splitlines()
        nodes: list[ParsedNode] = []
        section_starts: list[tuple[str, int]] = []
        for index, line in enumerate(lines, 1):
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                section_starts.append((stripped[1:-1], index))
        for index, (name, start) in enumerate(section_starts):
            end = (
                section_starts[index + 1][1] - 1
                if index + 1 < len(section_starts)
                else max(start, len(lines))
            )
            nodes.append(ParsedNode("section", name, start, end))
        return ParseResult(
            language=language, parser="configparser-v1", fallback=False, nodes=tuple(nodes)
        )
    try:
        if language == "json":
            json.loads(request.text)
        elif language == "toml":
            tomllib.loads(request.text)
        elif language == "xml":
            ET.fromstring(request.text)
        elif language == "yaml":
            yaml.safe_load(request.text)
        else:
            raise ValueError(f"unsupported config language: {language}")
    except (ET.ParseError, ValueError, TypeError, yaml.YAMLError) as exc:
        return fallback_parse(
            request,
            language=language,
            diagnostic=ParseDiagnostic("PARSER_SPECIALIZED_FAILED", str(exc)),
        )
    line_count = max(1, len(request.text.splitlines()))
    return ParseResult(
        language=language,
        parser=f"{language}-document-v1",
        fallback=False,
        nodes=(ParsedNode("document", request.relative_path, 1, line_count),),
    )
