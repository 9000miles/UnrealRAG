from __future__ import annotations

from unreal_rag.contracts.relationship import RelationshipEdge, derive_reverse_edge


class RelationshipStore:
    """Generation-local replacement model for verified relationship facts."""

    def __init__(self) -> None:
        self._forward_by_owner: dict[str, tuple[RelationshipEdge, ...]] = {}

    def replace_file(self, relative_path: str, forward_edges: tuple[RelationshipEdge, ...]) -> None:
        seen: set[str] = set()
        for edge in forward_edges:
            if edge.direction != "forward":
                raise ValueError("relationship store accepts only forward edges")
            if (
                edge.source_location.location_kind != "text"
                or edge.source_location.relative_path != relative_path
                or edge.source_endpoint.canonical_locator["relative_path"] != relative_path
            ):
                raise ValueError("relationship edge owner does not match relative_path")
            if edge.edge_id in seen:
                raise ValueError("duplicate forward relationship edge ID")
            seen.add(edge.edge_id)
        if forward_edges:
            self._forward_by_owner[relative_path] = tuple(forward_edges)
        else:
            self._forward_by_owner.pop(relative_path, None)

    def edges(self) -> tuple[RelationshipEdge, ...]:
        all_edges: dict[str, RelationshipEdge] = {}
        for owner in sorted(self._forward_by_owner, key=lambda value: value.encode("utf-8")):
            for forward in self._forward_by_owner[owner]:
                all_edges[forward.edge_id] = forward
                reverse = derive_reverse_edge(forward)
                if reverse is not None:
                    all_edges[reverse.edge_id] = reverse
        return tuple(sorted(all_edges.values(), key=lambda edge: edge.edge_id.encode("utf-8")))
