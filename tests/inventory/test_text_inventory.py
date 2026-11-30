from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from unreal_rag.inventory.text import (
    TEXT_INVENTORY_SCHEMA_VERSION,
    InventoryDelta,
    TextInventory,
    TextInventoryRecord,
)


def record(path: str = "Source/A.cpp") -> TextInventoryRecord:
    base = TextInventoryRecord(
        relative_path=path,
        volume_serial=7,
        file_id=11,
        size=10,
        mtime_ns=100,
        content_sha256="a" * 64,
        language="cpp",
        parser_contract_id="b" * 64,
        chunker_contract_id="c" * 64,
        last_generation="generation-1",
        diagnostics=("ok",),
    )
    return base


def test_inventory_roundtrip_and_closed_schema(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite"
    inventory = TextInventory.create(database, generation_id="generation-1")
    inventory.replace_all((record(),))
    inventory.close()

    reopened = TextInventory.open(database, expected_generation_id="generation-1")
    assert reopened.records() == (record(),)
    assert reopened.schema_version == TEXT_INVENTORY_SCHEMA_VERSION
    reopened.close()

    connection = sqlite3.connect(database)
    connection.execute("ALTER TABLE text_inventory ADD COLUMN attacker TEXT")
    connection.commit()
    connection.close()
    with pytest.raises(ValueError, match="schema"):
        TextInventory.open(database, expected_generation_id="generation-1")


def test_inventory_rejects_non_authoritative_schema_and_duplicate_metadata(tmp_path: Path) -> None:
    database = tmp_path / "forged.sqlite"
    connection = sqlite3.connect(database)
    connection.executescript(
        """
        CREATE TABLE inventory_metadata (singleton, schema_version, generation_id);
        CREATE TABLE text_inventory (
            relative_path, volume_serial, file_id, size, mtime_ns, content_sha256,
            language, parser_contract_id, chunker_contract_id, last_generation, diagnostics_json
        );
        INSERT INTO inventory_metadata VALUES (1, 1, 'generation-1');
        INSERT INTO inventory_metadata VALUES (1, 1, 'generation-1');
        """
    )
    connection.commit()
    connection.close()
    with pytest.raises(ValueError, match="schema"):
        TextInventory.open(database, expected_generation_id="generation-1")


def test_inventory_rejects_extra_schema_objects_and_invalid_persisted_rows(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite"
    with TextInventory.create(database, generation_id="generation-1") as inventory:
        inventory.replace_all((record(),))
    connection = sqlite3.connect(database)
    connection.execute("CREATE TRIGGER attacker AFTER INSERT ON text_inventory BEGIN SELECT 1; END")
    connection.commit()
    connection.close()
    with pytest.raises(ValueError, match="schema"):
        TextInventory.open(database, expected_generation_id="generation-1")


def test_migration_copies_to_staging_without_mutating_source(tmp_path: Path) -> None:
    source = tmp_path / "current" / "inventory.sqlite"
    destination = tmp_path / "staging" / "inventory.sqlite"
    with TextInventory.create(source, generation_id="generation-1") as inventory:
        inventory.replace_all((record(),))
    before = source.read_bytes()

    with TextInventory.migrate_to_current(
        source, destination, expected_generation_id="generation-1"
    ) as migrated:
        assert migrated.records() == (record(),)
    assert source.read_bytes() == before
    with pytest.raises(ValueError, match="destination"):
        TextInventory.migrate_to_current(
            source, source, expected_generation_id="generation-1"
        )


def test_mtime_and_size_are_only_fast_screening() -> None:
    old = record()
    metadata_only = replace(old, size=999, mtime_ns=999)
    content_changed = replace(metadata_only, content_sha256="d" * 64)

    assert InventoryDelta.classify(old, metadata_only) == "metadata_only"
    assert InventoryDelta.classify(old, content_changed) == "content_changed"


def test_reconcile_detects_delete_and_rename_by_path_identity() -> None:
    old = (record(), replace(record("Source/Delete.cpp"), file_id=12))
    current = (record("Source/Renamed.cpp"),)
    delta = InventoryDelta.plan(old, current)

    assert delta.added == ()
    assert delta.deleted == ("Source/Delete.cpp",)
    assert delta.renamed == (("Source/A.cpp", "Source/Renamed.cpp"),)


def test_reconcile_rejects_ambiguous_file_identity() -> None:
    old = (
        record("Source/Old1.cpp"),
        replace(record("Source/Old2.cpp"), file_id=11),
    )
    current = (record("Source/New.cpp"),)
    with pytest.raises(ValueError, match="ambiguous file identity"):
        InventoryDelta.plan(old, current)


def test_rename_with_content_change_is_rename_and_content_change() -> None:
    old = (record("Source/Old.cpp"),)
    current = (
        replace(
            record("Source/New.cpp"),
            content_sha256="d" * 64,
        ),
    )
    delta = InventoryDelta.plan(old, current)
    assert delta.renamed == (("Source/Old.cpp", "Source/New.cpp"),)
    assert delta.added == ()
    assert delta.deleted == ()
    assert delta.content_changed == ("Source/New.cpp",)


def test_record_rejects_noncanonical_path_and_bad_digest() -> None:
    with pytest.raises(ValueError, match="relative_path"):
        replace(record(), relative_path="../escape.cpp")
    with pytest.raises(ValueError, match="content_sha256"):
        replace(record(), content_sha256="BAD")
