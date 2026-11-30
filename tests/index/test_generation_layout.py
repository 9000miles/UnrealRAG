from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from unreal_rag.index.generation import REQUIRED_COMPONENTS, GenerationLayout
from unreal_rag.inventory.assets import SQLiteAssetInventory
from unreal_rag.inventory.text import TextInventory


def test_candidate_layout_is_complete_and_generation_local(tmp_path: Path) -> None:
    layout = GenerationLayout.create(tmp_path / "candidate", generation_id="g2")

    assert set(layout.component_paths()) == set(REQUIRED_COMPONENTS)
    assert all(path.is_relative_to(layout.root) for path in layout.component_paths().values())
    assert (layout.root / "text" / "relationships").is_dir()
    assert (layout.root / "assets" / "relationships").is_dir()
    assert (layout.root / "inventory.sqlite").is_file()
    assert (layout.root / "asset-inventory.sqlite").is_file()
    with TextInventory.open(layout.root / "inventory.sqlite", expected_generation_id="g2") as inventory:
        assert inventory.records() == ()
    with sqlite3.connect(layout.root / "asset-inventory.sqlite") as connection:
        assert connection.execute(
            "SELECT schema_version, generation_id FROM inventory_metadata WHERE singleton = 1"
        ).fetchone() == (1, "g2")
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_layout_rejects_wrong_component_types_and_corrupt_inventories(tmp_path: Path) -> None:
    wrong_type = GenerationLayout.create(tmp_path / "wrong-type", generation_id="g2")
    lexical = wrong_type.root / "text" / "lexical"
    lexical.rmdir()
    lexical.write_bytes(b"not-a-directory")
    with pytest.raises(ValueError, match="component type"):
        GenerationLayout.open(wrong_type.root, expected_generation_id="g2")

    corrupt_text = GenerationLayout.create(tmp_path / "corrupt-text", generation_id="g2")
    (corrupt_text.root / "inventory.sqlite").write_bytes(b"not sqlite")
    with pytest.raises((sqlite3.DatabaseError, ValueError)):
        GenerationLayout.open(corrupt_text.root, expected_generation_id="g2")

    corrupt_assets = GenerationLayout.create(tmp_path / "corrupt-assets", generation_id="g2")
    (corrupt_assets.root / "asset-inventory.sqlite").write_bytes(b"not sqlite")
    with pytest.raises((sqlite3.DatabaseError, ValueError)):
        GenerationLayout.open(corrupt_assets.root, expected_generation_id="g2")


def test_asset_inventory_rejects_non_authoritative_schema_objects(tmp_path: Path) -> None:
    database = tmp_path / "asset-inventory.sqlite"
    with SQLiteAssetInventory.create(database, generation_id="g2"):
        pass
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE VIEW evil AS SELECT 1")
        connection.commit()
    with pytest.raises(ValueError, match="schema"):
        SQLiteAssetInventory.open(database, expected_generation_id="g2")


def test_layout_rejects_symlink_and_hardlink_components(tmp_path: Path) -> None:
    layout = GenerationLayout.create(tmp_path / "candidate", generation_id="g2")
    external = tmp_path / "external.bin"
    external.write_bytes(b"external")
    relationship_file = layout.root / "text" / "relationships" / "edges.jsonl"
    relationship_file.write_bytes(b"edge")

    with pytest.raises(ValueError, match="hard link"):
        (layout.root / "text" / "relationships" / "alias.jsonl").hardlink_to(relationship_file)
        layout.validate_self_contained()

    (layout.root / "text" / "relationships" / "alias.jsonl").unlink()
    try:
        (layout.root / "text" / "lexical" / "external.link").symlink_to(external)
    except OSError:
        pytest.skip("symlinks are unavailable in this Windows test environment")
    with pytest.raises(ValueError, match="symbolic link"):
        layout.validate_self_contained()


def test_layout_rejects_sqlite_sidecars_and_case_collisions(tmp_path: Path) -> None:
    layout = GenerationLayout.create(tmp_path / "candidate", generation_id="g2")
    (layout.root / "inventory.sqlite-wal").write_bytes(b"uncheckpointed")
    with pytest.raises(ValueError, match="SQLite sidecar"):
        layout.validate_self_contained()
    (layout.root / "inventory.sqlite-wal").unlink()

    first = layout.root / "text" / "lexical" / "Index.bin"
    second = layout.root / "text" / "lexical" / "index.bin"
    first.write_bytes(b"first")
    second.write_bytes(b"second")
    if len(tuple((layout.root / "text" / "lexical").iterdir())) < 2:
        pytest.skip("case-distinct paths are unavailable on this filesystem")
    with pytest.raises(ValueError, match="case-colliding"):
        layout.validate_self_contained()
