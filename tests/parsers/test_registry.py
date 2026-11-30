from __future__ import annotations

import pytest
from unreal_rag.parsers.base import ParseRequest
from unreal_rag.parsers.registry import ParserRegistry


@pytest.mark.parametrize(
    ("path", "language"),
    [
        ("Source/A.h", "cpp"),
        ("Source/A.hpp", "cpp"),
        ("Source/A.hh", "cpp"),
        ("Source/A.c", "c"),
        ("Source/A.cc", "cpp"),
        ("Source/A.cpp", "cpp"),
        ("Source/A.cxx", "cpp"),
        ("Source/A.inl", "cpp"),
        ("Scripts/A.as", "angelscript"),
        ("Source/A.cs", "csharp"),
        ("Web/A.ts", "typescript"),
        ("Web/A.tsx", "tsx"),
        ("Web/A.js", "javascript"),
        ("Web/A.jsx", "javascript"),
        ("Web/A.mjs", "javascript"),
        ("Web/A.cjs", "javascript"),
        ("Web/A.html", "html"),
        ("Web/A.htm", "html"),
        ("Web/A.css", "css"),
        ("Web/A.scss", "scss"),
        ("Config/A.ini", "ini"),
        ("Config/A.json", "json"),
        ("Config/A.yaml", "yaml"),
        ("Config/A.yml", "yaml"),
        ("Config/A.toml", "toml"),
        ("Config/A.xml", "xml"),
        ("Game.uproject", "json"),
        ("Plugin.uplugin", "json"),
        ("Docs/A.md", "markdown"),
        ("Docs/A.txt", "text"),
        ("Docs/A.rst", "rst"),
        ("Scripts/A.ps1", "powershell"),
        ("Scripts/A.bat", "batch"),
        ("Scripts/A.cmd", "batch"),
    ],
)
def test_registry_recognizes_every_v1_extension(path: str, language: str) -> None:
    result = ParserRegistry.v1().parse(ParseRequest(relative_path=path, text="value\n"))
    assert result.language == language


def test_registry_rejects_unknown_extension() -> None:
    with pytest.raises(ValueError, match="PARSER_UNSUPPORTED_EXTENSION"):
        ParserRegistry.v1().parse(ParseRequest(relative_path="Source/A.xyz", text="value\n"))
