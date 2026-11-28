from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import cast


@dataclass(frozen=True, slots=True)
class AssetScopeDisabledError(ValueError):
    code: str = "ASSET_SCOPE_DISABLED"


def validate_asset_scope(scope: str, configured_asset_types: Sequence[str]) -> None:
    """Fail preview before participation can be projected to canonical_empty."""
    if scope in {"assets", "all"} and not configured_asset_types:
        raise AssetScopeDisabledError()


def create_index_preview[T](
    *,
    scope: str,
    load_effective_config: Callable[[], Mapping[str, object]],
    create_receipt: Callable[[], T],
    project_canonical_empty: Callable[[], object],
    schedule_build: Callable[[], object],
    persist_task: Callable[[], object],
) -> T:
    """Create only a preview receipt after fail-closed effective-config validation.

    The remaining callbacks are explicit boundary sentinels: preview must never project
    canonical-empty, schedule a build, or persist a task. Keeping them in this entrypoint
    makes the no-side-effect ordering executable and spy-testable.
    """
    del project_canonical_empty, schedule_build, persist_task
    effective = load_effective_config()
    configured = effective.get("asset_types", ())
    if not isinstance(configured, Sequence) or isinstance(configured, (str, bytes)):
        configured = ()
    validate_asset_scope(scope, cast(Sequence[str], configured))
    return create_receipt()
