from __future__ import annotations

from collections.abc import Mapping, Sequence

import pytest
from unreal_rag.index_preview import (
    AssetScopeDisabledError,
    PreviewDependencies,
    PreviewRuntimeApplication,
)


def _application(calls: list[str], asset_types: Sequence[str]) -> PreviewRuntimeApplication:
    def effective_config(project: str) -> Mapping[str, object]:
        calls.append("effective_config")
        return {"asset_types": asset_types}

    def receipt(project: str, scope: str, effective: Mapping[str, object]) -> Mapping[str, object]:
        calls.append("receipt")
        return {"receipt_id": "r1"}

    return PreviewRuntimeApplication(
        PreviewDependencies(
            load_effective_config=effective_config,
            project_canonical_empty=lambda project: calls.append("canonical"),
            schedule_build=lambda project: calls.append("schedule"),
            persist_task=lambda project: calls.append("persist"),
            build_receipt=receipt,
        )
    )


def test_preview_checks_effective_config_before_any_downstream_side_effect() -> None:
    calls: list[str] = []
    with pytest.raises(AssetScopeDisabledError):
        _application(calls, []).dispatch("index.preview", {"project": "P", "scope": "assets"})
    assert calls == ["effective_config"]


def test_text_preview_uses_only_production_route_and_complete_order() -> None:
    calls: list[str] = []
    application = _application(calls, [])
    assert application.dispatch("index.preview", {"project": "P", "scope": "text"}) == {"receipt_id": "r1"}
    assert calls == ["effective_config", "canonical", "schedule", "persist", "receipt"]
    with pytest.raises(ValueError, match="unknown runtime method"):
        application.dispatch("preview", {"project": "P", "scope": "text"})
