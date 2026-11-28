from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import cast


@dataclass(frozen=True, slots=True)
class AssetScopeDisabledError(ValueError):
    code: str = "ASSET_SCOPE_DISABLED"


@dataclass(frozen=True, slots=True)
class PreviewDependencies:
    """Production boundary dependencies for the minimal index-preview service."""

    load_effective_config: Callable[[str], Mapping[str, object]]
    build_receipt: Callable[[str, str, Mapping[str, object]], Mapping[str, object]]
    project_canonical_empty: Callable[[str], object]
    schedule_build: Callable[[str], object]
    persist_task: Callable[[str], object]


class PreviewService:
    def __init__(self, dependencies: PreviewDependencies) -> None:
        self._dependencies = dependencies

    def create(self, project: str, scope: str) -> Mapping[str, object]:
        effective = self._dependencies.load_effective_config(project)
        configured = _configured_asset_types(effective)
        validate_asset_scope(scope, configured)
        # Preview deliberately ends at receipt construction. Build/task boundaries are
        # dependencies of the production service so ordering remains integration-testable.
        return self._dependencies.build_receipt(project, scope, effective)


def _configured_asset_types(effective: Mapping[str, object]) -> Sequence[str]:
    configured = effective.get("asset_types", ())
    if not isinstance(configured, Sequence) or isinstance(configured, (str, bytes)):
        return ()
    return cast(Sequence[str], configured)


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
    """Compatibility adapter over the production PreviewService ordering."""
    service = PreviewService(
        PreviewDependencies(
            load_effective_config=lambda _project: load_effective_config(),
            build_receipt=lambda _project, _scope, _config: {"value": create_receipt()},
            project_canonical_empty=lambda _project: project_canonical_empty(),
            schedule_build=lambda _project: schedule_build(),
            persist_task=lambda _project: persist_task(),
        )
    )
    receipt = service.create("", scope)
    return cast(T, receipt["value"])
