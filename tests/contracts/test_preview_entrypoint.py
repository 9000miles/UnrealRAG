from __future__ import annotations

from collections.abc import Mapping, Sequence

import pytest
from unreal_rag.index_preview import AssetScopeDisabledError, create_index_preview


def test_preview_checks_effective_config_before_any_downstream_side_effect() -> None:
    calls: list[str] = []

    def effective_config() -> Mapping[str, object]:
        calls.append("effective_config")
        return {"asset_types": []}

    def forbidden() -> object:
        calls.append("downstream")
        raise AssertionError("downstream must not run")

    with pytest.raises(AssetScopeDisabledError):
        create_index_preview(
            scope="assets",
            load_effective_config=effective_config,
            create_receipt=forbidden,
            project_canonical_empty=forbidden,
            schedule_build=forbidden,
            persist_task=forbidden,
        )
    assert calls == ["effective_config"]


def test_text_preview_allows_empty_asset_types_and_runs_preview_only() -> None:
    calls: list[str] = []

    def effective_config() -> Mapping[str, Sequence[str]]:
        calls.append("effective_config")
        return {"asset_types": []}

    def receipt() -> str:
        calls.append("receipt")
        return "r1"

    def forbidden() -> object:
        calls.append("forbidden")
        raise AssertionError("preview must not build or persist a task")

    result = create_index_preview(
        scope="text",
        load_effective_config=effective_config,
        create_receipt=receipt,
        project_canonical_empty=forbidden,
        schedule_build=forbidden,
        persist_task=forbidden,
    )
    assert result == "r1"
    assert calls == ["effective_config", "receipt"]
