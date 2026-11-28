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
        # All production preview work remains strictly after the scope gate.
        self._dependencies.project_canonical_empty(project)
        self._dependencies.schedule_build(project)
        self._dependencies.persist_task(project)
        return self._dependencies.build_receipt(project, scope, effective)


class PreviewRequestHandler:
    """Production application entry for an index-preview wire request."""

    def __init__(self, service: PreviewService) -> None:
        self._service = service

    def handle(self, request: Mapping[str, object]) -> Mapping[str, object]:
        project = request.get("project")
        scope = request.get("scope")
        if not isinstance(project, str) or not project:
            raise ValueError("preview request project must be a non-empty string")
        if not isinstance(scope, str) or scope not in {"all", "text", "assets"}:
            raise ValueError("preview request scope is invalid")
        return self._service.create(project, scope)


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
    """Legacy preview-only adapter; production requests use PreviewRequestHandler."""
    effective = load_effective_config()
    validate_asset_scope(scope, _configured_asset_types(effective))
    return create_receipt()
