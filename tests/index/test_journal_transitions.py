from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from unreal_rag.index.journal import JournalRecord, JournalStore


def record(*, state: str = "created", sequence: int = 1) -> JournalRecord:
    return JournalRecord(
        journal_id="journal-1",
        schema_version=1,
        durability_level="best_effort",
        owner_epoch=7,
        task_id="task-1",
        candidate_generation="gen-2",
        previous_generation="gen-1",
        baseline_generation="gen-1",
        baseline_manifest_sha256="a" * 64,
        build_scope="text",
        text_participation="rebuild",
        asset_participation="carry_forward",
        text_source_generation=None,
        asset_source_generation="gen-1",
        text_source_manifest_sha256=None,
        asset_source_manifest_sha256="a" * 64,
        state=state,
        state_sequence=sequence,
        manifest_sha256="b" * 64,
        text_inventory_sha256="c" * 64,
        asset_inventory_sha256="d" * 64,
        text_inventory_schema_version=1,
        asset_inventory_schema_version=1,
        candidate_path="generations/gen-2",
        pointer_temp_sha256=None,
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
        last_error_code=None,
    )


def test_journal_rejects_noncanonical_timestamps_and_sequence_mismatch() -> None:
    with pytest.raises(ValueError, match="durability"):
        replace(record(), durability_level="windows_replace_write_through")
    with pytest.raises(ValueError, match="timestamp"):
        replace(record(), created_at="2026-01-01T00:00:00+00:00")
    with pytest.raises(ValueError, match="timestamp"):
        replace(record(), updated_at="20260101T000000Z")
    with pytest.raises(ValueError, match="sequence"):
        replace(record(), state="created", state_sequence=2)
    with pytest.raises(ValueError, match="fencing"):
        replace(record(), owner_epoch=True)


def test_journal_transitions_are_canonical_monotonic_and_closed(tmp_path: Path) -> None:
    store = JournalStore(tmp_path / "journals")
    created = store.create(record())
    assert store.read(created.journal_id) == created

    building = store.transition(
        created.journal_id,
        "created",
        "building",
        updated_at="2026-01-01T00:00:01Z",
    )
    assert building.state_sequence == 2
    assert building.state == "building"
    assert store.read(created.journal_id) == building

    with pytest.raises(ValueError, match="state"):
        store.transition(
            created.journal_id,
            "created",
            "building",
            updated_at="2026-01-01T00:00:02Z",
        )
    with pytest.raises(ValueError, match="transition"):
        store.transition(
            created.journal_id,
            "building",
            "sealed",
            updated_at="2026-01-01T00:00:02Z",
        )

    raw = (tmp_path / "journals" / "journal-1.json").read_bytes()
    assert raw.endswith(b"\n")
    assert b" " not in raw


def test_journal_authority_is_frozen_and_unknown_fields_fail_closed(tmp_path: Path) -> None:
    store = JournalStore(tmp_path / "journals")
    store.create(record())

    with pytest.raises(ValueError, match="frozen"):
        store.transition(
            "journal-1",
            "created",
            "building",
            updated_at="2026-01-01T00:00:01Z",
            authority=replace(record(), owner_epoch=8),
        )

    path = tmp_path / "journals" / "journal-1.json"
    raw = path.read_text(encoding="utf-8").rstrip("\n")
    path.write_text(raw[:-1] + ',"unknown":1}\n', encoding="utf-8", newline="\n")
    with pytest.raises(ValueError, match="fields|canonical"):
        store.read("journal-1")


def test_journal_replace_or_reread_fault_never_returns_unverified_state(tmp_path: Path) -> None:
    events: list[str] = []

    armed = False

    def fault(point: str) -> None:
        events.append(point)
        if armed and point == "journal_after_replace":
            raise OSError("crash after replace")

    store = JournalStore(tmp_path / "journals", fault_injector=fault)
    store.create(record())
    armed = True
    with pytest.raises(OSError, match="crash after replace"):
        store.transition(
            "journal-1",
            "created",
            "building",
            updated_at="2026-01-01T00:00:01Z",
        )

    recovered = JournalStore(tmp_path / "journals").read("journal-1")
    assert recovered.state in {"created", "building"}
    assert recovered.state_sequence in {1, 2}
    assert "journal_after_flush" in events
    assert "journal_after_replace" in events
