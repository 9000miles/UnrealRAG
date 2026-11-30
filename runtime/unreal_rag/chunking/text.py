"""Stable text chunk identities and deterministic semantic slicing."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from unreal_rag.contracts.baseline import ChunkerContract
from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.parsers.base import ParsedNode, ParseRequest, ParseResult

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class TextChunk:
    relative_path: str
    language: str
    semantic_identity: str
    parser_contract_id: str
    chunker_contract_id: str
    text: str
    line_start: int
    line_end: int
    chunk_identity: str
    content_sha256: str

    def __post_init__(self) -> None:
        parts = self.relative_path.split("/") if isinstance(self.relative_path, str) else []
        if (
            not self.relative_path
            or self.relative_path.startswith("/")
            or "\\" in self.relative_path
            or ":" in self.relative_path
            or any(part in {"", ".", ".."} for part in parts)
        ):
            raise ValueError("relative_path must be a canonical relative POSIX path")
        expected_identity = sha256_hex(
            {
                "relative_path": self.relative_path,
                "language": self.language,
                "semantic_identity": self.semantic_identity,
                "parser_contract_id": self.parser_contract_id,
                "chunker_contract_id": self.chunker_contract_id,
            }
        )
        if self.chunk_identity != expected_identity:
            raise ValueError("chunk_identity mismatch")
        expected_content = hashlib.sha256(self.text.encode("utf-8")).hexdigest()
        if self.content_sha256 != expected_content:
            raise ValueError("content_sha256 mismatch")
        if self.line_start < 1 or self.line_end < self.line_start:
            raise ValueError("invalid chunk line range")
        if not all(
            isinstance(value, str) and value
            for value in (
                self.language,
                self.semantic_identity,
                self.parser_contract_id,
                self.chunker_contract_id,
            )
        ):
            raise ValueError("chunk identity fields must be non-empty strings")
        if not _SHA256_RE.fullmatch(self.parser_contract_id) or not _SHA256_RE.fullmatch(
            self.chunker_contract_id
        ):
            raise ValueError("chunk contract IDs must be lowercase SHA-256 digests")

    @classmethod
    def create(
        cls,
        *,
        relative_path: str,
        language: str,
        semantic_identity: str,
        parser_contract_id: str,
        chunker_contract_id: str,
        text: str,
        line_start: int,
        line_end: int,
    ) -> TextChunk:
        identity_fields = {
            "relative_path": relative_path,
            "language": language,
            "semantic_identity": semantic_identity,
            "parser_contract_id": parser_contract_id,
            "chunker_contract_id": chunker_contract_id,
        }
        return cls(
            **identity_fields,
            text=text,
            line_start=line_start,
            line_end=line_end,
            chunk_identity=sha256_hex(identity_fields),
            content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        )

    def identity_fields(self) -> dict[str, str]:
        return {
            "relative_path": self.relative_path,
            "language": self.language,
            "semantic_identity": self.semantic_identity,
            "parser_contract_id": self.parser_contract_id,
            "chunker_contract_id": self.chunker_contract_id,
        }

    def requires_reembedding(self, other: TextChunk) -> bool:
        return (
            self.chunk_identity != other.chunk_identity
            or self.content_sha256 != other.content_sha256
        )


def _semantic_identity(node: ParsedNode, *, occurrence: int) -> str:
    qualified = node.qualified_name or node.name
    signature = node.signature or ""
    return (
        f"{node.kind}:{qualified}:{signature}:"
        f"lines={node.line_start}-{node.line_end}:occurrence={occurrence}"
    )


def chunk_parsed_result(
    request: ParseRequest,
    result: ParseResult,
    *,
    parser_contract_id: str,
    chunker_contract: ChunkerContract,
) -> tuple[TextChunk, ...]:
    if not chunker_contract.publishable:
        raise ValueError("chunker contract must be frozen")
    if not request.text.strip():
        return ()
    lines = request.text.splitlines()
    line_count = len(lines)
    nodes = result.nodes
    if not nodes:
        nodes = (ParsedNode("fallback_text", request.relative_path, 1, line_count),)
    chunks: list[TextChunk] = []
    occurrence_by_base: dict[tuple[str, str, str], int] = {}
    seen_nodes: set[tuple[str, str, str, int, int]] = set()
    seen_identities: set[str] = set()
    for node in nodes:
        if node.line_start < 1 or node.line_end < node.line_start or node.line_end > line_count:
            raise ValueError("parsed node line range exceeds source text")
        if node.line_end - node.line_start + 1 > 1_000_000:
            raise ValueError("parsed node exceeds chunker line limit")
        qualified = node.qualified_name or node.name
        signature = node.signature or ""
        node_key = (node.kind, qualified, signature, node.line_start, node.line_end)
        if node_key in seen_nodes:
            raise ValueError("duplicate parsed node identity")
        seen_nodes.add(node_key)
        base = (node.kind, qualified, signature)
        occurrence = occurrence_by_base.get(base, 0) + 1
        occurrence_by_base[base] = occurrence
        semantic_identity = _semantic_identity(node, occurrence=occurrence)
        if semantic_identity in seen_identities:
            raise ValueError("duplicate semantic identity")
        seen_identities.add(semantic_identity)
        text = "\n".join(lines[node.line_start - 1 : node.line_end])
        if not text:
            raise ValueError("non-empty source produced an empty chunk")
        chunks.append(
            TextChunk.create(
                relative_path=request.relative_path,
                language=result.language,
                semantic_identity=semantic_identity,
                parser_contract_id=parser_contract_id,
                chunker_contract_id=chunker_contract.contract_id,
                text=text,
                line_start=node.line_start,
                line_end=node.line_end,
            )
        )
    return tuple(chunks)
