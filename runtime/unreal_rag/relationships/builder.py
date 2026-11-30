from __future__ import annotations

from dataclasses import dataclass

from unreal_rag.contracts.relationship import (
    RelationshipEdge,
    RelationshipEndpoint,
    SourceLocation,
)
from unreal_rag.parsers import ParseDiagnostic, ParsedNode, ParseRequest, ParseResult

_DIRECT_TEXT_RELATIONS = frozenset(
    {"calls", "inherits", "overrides", "declared_in", "implemented_in", "references"}
)


@dataclass(frozen=True, slots=True)
class TextRelationshipBuildInput:
    request: ParseRequest
    result: ParseResult
    source_identity: str
    generation_id: str
    raw_engine_identity: str
    parser_contract_id: str
    relationship_contract_id: str
    content_sha256: str

    def __post_init__(self) -> None:
        for field_name in (
            "source_identity",
            "generation_id",
            "raw_engine_identity",
            "parser_contract_id",
            "relationship_contract_id",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{field_name} must be a non-empty string")
        if len(self.content_sha256) != 64 or any(character not in "0123456789abcdef" for character in self.content_sha256):
            raise ValueError("content_sha256 must be lowercase SHA-256")


@dataclass(frozen=True, slots=True)
class TextRelationshipBuildResult:
    forward_edges: tuple[RelationshipEdge, ...]
    diagnostics: tuple[ParseDiagnostic, ...]


def _unique_symbol(
    nodes: tuple[ParsedNode, ...],
    name: str,
    signature: str | None = None,
) -> tuple[ParsedNode | None, str | None]:
    matches = tuple(
        node
        for node in nodes
        if name in {node.name, node.qualified_name}
        and (signature is None or node.signature == signature)
    )
    if len(matches) != 1:
        return None, "RELATIONSHIP_SYMBOL_MISSING" if not matches else "RELATIONSHIP_SYMBOL_AMBIGUOUS"
    node = matches[0]
    if not node.qualified_name or not node.signature:
        return None, "RELATIONSHIP_SYMBOL_IDENTITY_INCOMPLETE"
    return node, None


def _endpoint(build: TextRelationshipBuildInput, node: ParsedNode) -> RelationshipEndpoint:
    assert node.qualified_name is not None and node.signature is not None
    return RelationshipEndpoint(
        "text_symbol",
        build.source_identity,
        {
            "relative_path": build.request.relative_path,
            "line_start": node.line_start,
            "line_end": node.line_end,
        },
        {
            "language": build.result.language,
            "qualified_name": node.qualified_name,
            "signature": node.signature,
        },
    )


def build_text_relationships(build: TextRelationshipBuildInput) -> TextRelationshipBuildResult:
    diagnostics: list[ParseDiagnostic] = []
    if build.result.fallback:
        if build.result.relationships:
            diagnostics.append(
                ParseDiagnostic(
                    "RELATIONSHIP_FALLBACK_FORBIDDEN",
                    "fallback parser output cannot create relationship facts",
                )
            )
        return TextRelationshipBuildResult((), tuple(diagnostics))

    line_count = len(build.request.text.splitlines()) or 1
    forward: dict[str, RelationshipEdge] = {}
    for fact in build.result.relationships:
        if fact.relation_type not in _DIRECT_TEXT_RELATIONS:
            diagnostics.append(
                ParseDiagnostic(
                    "RELATIONSHIP_DIRECT_TYPE_FORBIDDEN",
                    f"parser cannot directly emit {fact.relation_type!r}",
                    fact.line,
                )
            )
            continue
        if fact.line < 1 or fact.line > line_count:
            diagnostics.append(
                ParseDiagnostic(
                    "RELATIONSHIP_EVIDENCE_RANGE_INVALID",
                    "relationship evidence line is outside the source",
                    fact.line,
                )
            )
            continue
        source, source_error = _unique_symbol(
            build.result.nodes, fact.source_name, fact.source_signature
        )
        target, target_error = _unique_symbol(
            build.result.nodes, fact.target_name, fact.target_signature
        )
        if source_error or target_error:
            code = source_error or target_error
            diagnostics.append(
                ParseDiagnostic(
                    code or "RELATIONSHIP_SYMBOL_MISSING",
                    "relationship endpoints do not resolve to unique symbol identities",
                    fact.line,
                )
            )
            continue
        assert source is not None and target is not None
        if (
            source.line_start > line_count
            or source.line_end > line_count
            or target.line_start > line_count
            or target.line_end > line_count
        ):
            diagnostics.append(
                ParseDiagnostic(
                    "RELATIONSHIP_ENDPOINT_RANGE_INVALID",
                    "relationship endpoint range is outside the source",
                    fact.line,
                )
            )
            continue
        location = SourceLocation(
            "text",
            build.source_identity,
            build.request.relative_path,
            fact.line,
            fact.line,
            build.parser_contract_id,
            build.content_sha256,
        )
        edge = RelationshipEdge.create(
            fact.relation_type,
            _endpoint(build, source),
            _endpoint(build, target),
            location,
            generation_id=build.generation_id,
            raw_engine_identity=build.raw_engine_identity,
            relationship_contract_id=build.relationship_contract_id,
            parser_contract_id=build.parser_contract_id,
            content_sha256=build.content_sha256,
        )
        forward[edge.edge_id] = edge

    ordered = tuple(
        sorted(
            forward.values(),
            key=lambda edge: (
                edge.relation_type.encode("utf-8"),
                edge.source_endpoint.endpoint_key.encode("utf-8"),
                edge.target_endpoint.endpoint_key.encode("utf-8"),
                edge.source_location.source_location_key.encode("utf-8"),
            ),
        )
    )
    return TextRelationshipBuildResult(ordered, tuple(diagnostics))
