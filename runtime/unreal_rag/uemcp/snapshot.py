from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from types import MappingProxyType

from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.identity.source import ProjectIdentity
from unreal_rag.uemcp.digests import (
    dependency_digest,
    dependency_projection,
    inventory_digest,
    inventory_projection,
)

ASSET_EXPORT_PARTIAL = "ASSET_EXPORT_PARTIAL"


class AtomicAssetInventory(Protocol):
    def replace_all(self, replacement: Mapping[str, Mapping[str, str]]) -> None: ...


class InMemoryAtomicAssetInventory:
    def __init__(self, initial: Mapping[str, Mapping[str, str]] | None = None) -> None:
        self._current = {key: dict(value) for key, value in (initial or {}).items()}

    def replace_all(self, replacement: Mapping[str, Mapping[str, str]]) -> None:
        next_inventory = {key: dict(value) for key, value in replacement.items()}
        self._current = next_inventory

    def snapshot(self) -> dict[str, dict[str, str]]:
        return {key: dict(value) for key, value in self._current.items()}


class SnapshotPartialError(RuntimeError):
    def __init__(self, reason_code: str, *, details: Mapping[str, object] | None = None) -> None:
        super().__init__(reason_code)
        self.error_code = ASSET_EXPORT_PARTIAL
        self.reason_code = reason_code
        self.details = dict(details or {})


@dataclass(frozen=True, slots=True)
class SnapshotAuthority:
    editor_session_id: str
    project_identity: ProjectIdentity
    capability_digest: str
    dirty_set_digest: str
    asset_export_contract_id: str

    def __post_init__(self) -> None:
        for field in ("editor_session_id", "capability_digest", "dirty_set_digest", "asset_export_contract_id"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{field} must be a non-empty string")
        if not isinstance(self.project_identity, ProjectIdentity):
            raise TypeError("project_identity must be a ProjectIdentity")


@dataclass(frozen=True, slots=True)
class AssetSnapshotProof:
    snapshot_token_sha256: str
    editor_session_id: str
    project_identity: ProjectIdentity
    total_count: int
    inventory_digest: str
    page_count: int
    first_asset_identity: str | None
    last_asset_identity: str | None
    per_type_counts: Mapping[str, int]
    dependency_digests: Mapping[str, str]
    capability_digest: str
    dirty_set_digest: str
    asset_export_contract_id: str
    proof_sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.project_identity, ProjectIdentity):
            raise TypeError("proof project_identity must be ProjectIdentity")
        if not self._valid_digest(self.snapshot_token_sha256):
            raise ValueError("proof snapshot token digest is invalid")
        if self.total_count < 0 or self.page_count < 1:
            raise ValueError("proof count is invalid")
        if self.proof_sha256 != sha256_hex(self._payload()):
            raise ValueError("proof digest does not match proof fields")
        object.__setattr__(self, "per_type_counts", MappingProxyType(dict(self.per_type_counts)))
        object.__setattr__(self, "dependency_digests", MappingProxyType(dict(self.dependency_digests)))

    @staticmethod
    def _valid_digest(value: str) -> bool:
        return len(value) == 64 and all(char in "0123456789abcdef" for char in value)

    def _payload(self) -> dict[str, object]:
        return {
            "snapshot_token_sha256": self.snapshot_token_sha256,
            "editor_session_id": self.editor_session_id,
            "project_identity": self.project_identity.to_mapping(),
            "total_count": self.total_count,
            "inventory_digest": self.inventory_digest,
            "page_count": self.page_count,
            "first_asset_identity": self.first_asset_identity,
            "last_asset_identity": self.last_asset_identity,
            "per_type_counts": dict(self.per_type_counts),
            "dependency_digests": dict(self.dependency_digests),
            "capability_digest": self.capability_digest,
            "dirty_set_digest": self.dirty_set_digest,
            "asset_export_contract_id": self.asset_export_contract_id,
        }

    def to_mapping(self) -> dict[str, object]:
        return {**self._payload(), "proof_sha256": self.proof_sha256}


def validate_dependency_page(
    response: Mapping[str, object], *, expected_asset_identity: str, expected_snapshot_token: str
) -> dict[str, object]:
    try:
        if response.get("asset_identity") != expected_asset_identity or response.get("snapshot_token") != expected_snapshot_token:
            raise ValueError("dependency subject or snapshot mismatch")
        projected = dependency_projection(response)
        dependencies = projected["dependencies"]
        referencers = projected["referencers"]
        assert isinstance(dependencies, list) and isinstance(referencers, list)
        for edges in (dependencies, referencers):
            keys = [(edge["asset_identity"].encode("utf-8"), edge["object_path"].encode("utf-8")) for edge in edges]
            if keys != sorted(keys) or len(keys) != len(set(keys)):
                raise ValueError("dependency edges are not strictly ordered and unique")
        dependency_count = response.get("dependency_count")
        referencer_count = response.get("referencer_count")
        if (
            not isinstance(dependency_count, int)
            or isinstance(dependency_count, bool)
            or dependency_count < 0
            or not isinstance(referencer_count, int)
            or isinstance(referencer_count, bool)
            or referencer_count < 0
            or dependency_count != len(dependencies)
            or referencer_count != len(referencers)
        ):
            raise ValueError("dependency count mismatch")
        if response.get("dependency_digest") != dependency_digest(projected):
            raise ValueError("dependency digest mismatch")
        return projected
    except (KeyError, TypeError, ValueError) as exc:
        raise SnapshotPartialError("DEPENDENCY_PROOF_INVALID") from exc


class AssetSnapshotBuilder:
    def __init__(self, authority: SnapshotAuthority) -> None:
        self.authority = authority
        self.partial = False
        self.staging_only = True
        self.can_activate = False
        self._snapshot_token: str | None = None
        self._total_count: int | None = None
        self._inventory_digest: str | None = None
        self._items: list[dict[str, str]] = []
        self._seen_identities: set[str] = set()
        self._expected_cursor: str | None = None
        self._seen_cursors: set[str] = set()
        self._last_identity: str | None = None
        self._page_count = 0
        self._inventory_complete = False
        self._dependency_digests: dict[str, str] = {}
        self._proof: AssetSnapshotProof | None = None
        self._reason_codes: set[str] = set()
        self._asset_types: set[str] = set()

    def _raise_partial(self, reason: str, *, asset_type: str | None = None) -> None:
        self.mark_partial(reason, asset_types=(asset_type,) if asset_type else ())
        raise SnapshotPartialError(
            reason,
            details={"asset_types": sorted(self._asset_types), "reason_codes": sorted(self._reason_codes)},
        )

    def mark_partial(self, reason_code: str, *, asset_types: tuple[str, ...] = ()) -> None:
        self.partial = True
        self.can_activate = False
        self.staging_only = True
        self._proof = None
        self._reason_codes.add(reason_code)
        self._asset_types.update(asset_types)

    def add_inventory_page(self, response: Mapping[str, object]) -> AssetSnapshotProof | None:
        try:
            if self._inventory_complete:
                self._raise_partial("PAGE_AFTER_TERMINAL")
            cursor = response.get("request_cursor")
            next_cursor = response.get("next_cursor")
            if cursor != self._expected_cursor:
                self._raise_partial("CURSOR_RESPONSE_MISMATCH")
            if cursor is not None and (not isinstance(cursor, str) or not cursor or cursor in self._seen_cursors):
                self._raise_partial("CURSOR_INVALID_OR_REUSED")
            if next_cursor is not None and (
                not isinstance(next_cursor, str) or not next_cursor or next_cursor == cursor or next_cursor in self._seen_cursors
            ):
                self._raise_partial("NEXT_CURSOR_INVALID_OR_REPEATED")
            token_value = response.get("snapshot_token")
            if not isinstance(token_value, str) or not token_value:
                self._raise_partial("SNAPSHOT_TOKEN_INVALID")
            assert isinstance(token_value, str)
            token = token_value
            if self._snapshot_token is None:
                self._snapshot_token = token
            elif token != self._snapshot_token:
                self._raise_partial("SNAPSHOT_TOKEN_CHANGED")
            if response.get("editor_session_id") != self.authority.editor_session_id:
                self._raise_partial("EDITOR_SESSION_CHANGED")
            if response.get("project_identity") != self.authority.project_identity.to_mapping():
                self._raise_partial("PROJECT_IDENTITY_CHANGED")
            if response.get("capability_digest") != self.authority.capability_digest:
                self._raise_partial("CAPABILITY_DIGEST_CHANGED")
            if response.get("dirty_set_digest") != self.authority.dirty_set_digest:
                self._raise_partial("DIRTY_SET_CHANGED")
            count_value = response.get("total_count")
            digest_value = response.get("inventory_digest")
            if not isinstance(count_value, int) or isinstance(count_value, bool) or count_value < 0:
                self._raise_partial("TOTAL_COUNT_INVALID")
            if not isinstance(digest_value, str) or not AssetSnapshotProof._valid_digest(digest_value):
                self._raise_partial("INVENTORY_DIGEST_INVALID")
            assert isinstance(count_value, int) and not isinstance(count_value, bool)
            assert isinstance(digest_value, str)
            count = count_value
            digest = digest_value
            if self._total_count is None:
                self._total_count, self._inventory_digest = count, digest
            elif count != self._total_count or digest != self._inventory_digest:
                self._raise_partial("INVENTORY_AUTHORITY_CHANGED")
            items = inventory_projection(response.get("items"))
            if not items and next_cursor is not None:
                self._raise_partial("EMPTY_NONTERMINAL_PAGE")
            for item in items:
                identity = item["asset_identity"]
                if self._last_identity is not None and identity.encode("utf-8") <= self._last_identity.encode("utf-8"):
                    self._raise_partial("IDENTITY_ORDER_OR_DUPLICATE", asset_type=item["asset_type"])
                self._last_identity = identity
                self._seen_identities.add(identity)
                self._items.append(item)
            if cursor is not None:
                assert isinstance(cursor, str)
                self._seen_cursors.add(cursor)
            self._page_count += 1
            assert next_cursor is None or isinstance(next_cursor, str)
            self._expected_cursor = next_cursor
            if next_cursor is None:
                if self._total_count != len(self._items):
                    self._raise_partial("TOTAL_COUNT_MISMATCH")
                if inventory_digest(self._items) != self._inventory_digest:
                    self._raise_partial("INVENTORY_DIGEST_MISMATCH")
                self._inventory_complete = True
                return self.finalize(self.authority) if self._dependency_digests and len(self._dependency_digests) == self._total_count else None
            return None
        except SnapshotPartialError:
            raise
        except (TypeError, ValueError) as exc:
            self._raise_partial("INVENTORY_PAGE_INVALID")
            raise AssertionError("unreachable") from exc

    def add_dependency_page(self, response: Mapping[str, object]) -> dict[str, object]:
        asset_identity = response.get("asset_identity")
        if not self._inventory_complete or not isinstance(asset_identity, str) or asset_identity not in self._seen_identities:
            self._raise_partial("DEPENDENCY_SUBJECT_UNKNOWN")
        assert isinstance(asset_identity, str)
        assert self._snapshot_token is not None
        if asset_identity in self._dependency_digests:
            self._raise_partial("DEPENDENCY_SUBJECT_DUPLICATE")
        try:
            projected = validate_dependency_page(
                response, expected_asset_identity=asset_identity, expected_snapshot_token=self._snapshot_token
            )
        except SnapshotPartialError as exc:
            self._raise_partial(exc.reason_code)
        self._dependency_digests[asset_identity] = str(response["dependency_digest"])
        return projected

    def finalize(self, current_authority: SnapshotAuthority) -> AssetSnapshotProof:
        self._revalidate(current_authority)
        if not self._inventory_complete or self._snapshot_token is None or self._total_count is None or self._inventory_digest is None:
            self._raise_partial("SNAPSHOT_INCOMPLETE")
        if len(self._dependency_digests) != self._total_count:
            self._raise_partial("DEPENDENCY_COVERAGE_INCOMPLETE")
        token = self._snapshot_token
        assert token is not None
        payload: dict[str, object] = {
            "snapshot_token_sha256": hashlib.sha256(token.encode("utf-8")).hexdigest(),
            "editor_session_id": self.authority.editor_session_id,
            "project_identity": self.authority.project_identity.to_mapping(),
            "total_count": self._total_count,
            "inventory_digest": self._inventory_digest,
            "page_count": self._page_count,
            "first_asset_identity": self._items[0]["asset_identity"] if self._items else None,
            "last_asset_identity": self._items[-1]["asset_identity"] if self._items else None,
            "per_type_counts": self._type_counts(),
            "dependency_digests": dict(sorted(self._dependency_digests.items())),
            "capability_digest": self.authority.capability_digest,
            "dirty_set_digest": self.authority.dirty_set_digest,
            "asset_export_contract_id": self.authority.asset_export_contract_id,
        }
        proof_fields = {**payload, "project_identity": self.authority.project_identity}
        proof = AssetSnapshotProof(**proof_fields, proof_sha256=sha256_hex(payload))  # type: ignore[arg-type]
        self._proof = proof
        self.can_activate = True
        self.staging_only = False
        return proof

    def _type_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in self._items:
            counts[item["asset_type"]] = counts.get(item["asset_type"], 0) + 1
        return counts

    def _revalidate(self, current: SnapshotAuthority) -> None:
        if current != self.authority:
            self._raise_partial("SNAPSHOT_AUTHORITY_CHANGED")
        if self.partial:
            self._raise_partial("SNAPSHOT_PARTIAL")

    def validate_before_activation(self, current: SnapshotAuthority, proof: AssetSnapshotProof) -> None:
        self._revalidate(current)
        if not self.can_activate or self._proof is None or proof != self._proof:
            self._raise_partial("SNAPSHOT_PROOF_MISMATCH")
        if proof.proof_sha256 != sha256_hex({key: value for key, value in proof.to_mapping().items() if key != "proof_sha256"}):
            self._raise_partial("SNAPSHOT_PROOF_INVALID")

    def activate(
        self,
        active_inventory: AtomicAssetInventory,
        current_authority: SnapshotAuthority,
        proof: AssetSnapshotProof,
    ) -> None:
        self.validate_before_activation(current_authority, proof)
        replacement = {item["asset_identity"]: dict(item) for item in self._items}
        active_inventory.replace_all(replacement)
