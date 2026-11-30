from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ParseRequest:
    relative_path: str
    text: str

    def __post_init__(self) -> None:
        path = self.relative_path
        parts = path.split("/") if isinstance(path, str) else []
        if (
            not isinstance(path, str)
            or not path
            or path.startswith("/")
            or "\\" in path
            or ":" in path
            or any(part in {"", ".", ".."} for part in parts)
        ):
            raise ValueError("relative_path must be a canonical relative POSIX path")
        if not isinstance(self.text, str):
            raise TypeError("text must be a string")


@dataclass(frozen=True, slots=True)
class ParseDiagnostic:
    code: str
    message: str
    line: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedNode:
    kind: str
    name: str
    line_start: int
    line_end: int
    region: str | None = None
    qualified_name: str | None = None
    signature: str | None = None

    def __post_init__(self) -> None:
        if self.line_start < 1 or self.line_end < self.line_start:
            raise ValueError("invalid parsed-node line range")


@dataclass(frozen=True, slots=True)
class ParsedRelationship:
    relation_type: str
    source_name: str
    target_name: str
    line: int
    source_signature: str | None = None
    target_signature: str | None = None


@dataclass(frozen=True, slots=True)
class ParseResult:
    language: str
    parser: str
    fallback: bool
    nodes: tuple[ParsedNode, ...]
    relationships: tuple[ParsedRelationship, ...] = ()
    diagnostics: tuple[ParseDiagnostic, ...] = ()
