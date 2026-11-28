from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AssetScopeDisabledError(ValueError):
    code: str = "ASSET_SCOPE_DISABLED"


def validate_asset_scope(scope: str, configured_asset_types: Sequence[str]) -> None:
    """Fail preview before participation can be projected to canonical_empty."""
    if scope in {"assets", "all"} and not configured_asset_types:
        raise AssetScopeDisabledError()
