"""Generation-local text inventory with closed SQLite authority."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

TEXT_INVENTORY_SCHEMA_VERSION = 1
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_EXPECTED_OBJECTS = frozenset({"inventory_metadata", "text_inventory"})
_EXPECTED_SCHEMA_SQL = {
    "inventory_metadata": """CREATE TABLE inventory_metadata (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
                    generation_id TEXT NOT NULL CHECK(length(generation_id) > 0)
                ) STRICT""",
    "text_inventory": """CREATE TABLE text_inventory (
                    relative_path TEXT PRIMARY KEY,
                    volume_serial INTEGER NOT NULL CHECK(volume_serial >= 0),
                    file_id INTEGER NOT NULL CHECK(file_id >= 0),
                    size INTEGER NOT NULL CHECK(size >= 0),
                    mtime_ns INTEGER NOT NULL CHECK(mtime_ns >= 0),
                    content_sha256 TEXT NOT NULL CHECK(length(content_sha256) = 64),
                    language TEXT NOT NULL CHECK(length(language) > 0),
                    parser_contract_id TEXT NOT NULL CHECK(length(parser_contract_id) = 64),
                    chunker_contract_id TEXT NOT NULL CHECK(length(chunker_contract_id) = 64),
                    last_generation TEXT NOT NULL CHECK(length(last_generation) > 0),
                    diagnostics_json TEXT NOT NULL
                ) STRICT""",
}
_EXPECTED_COLUMNS = {
    "inventory_metadata": ("singleton", "schema_version", "generation_id"),
    "text_inventory": (
        "relative_path",
        "volume_serial",
        "file_id",
        "size",
        "mtime_ns",
        "content_sha256",
        "language",
        "parser_contract_id",
        "chunker_contract_id",
        "last_generation",
        "diagnostics_json",
    ),
}


def _canonical_relative_path(value: str) -> str:
    parts = value.split("/") if isinstance(value, str) else []
    if (
        not value
        or value.startswith("/")
        or "\\" in value
        or ":" in value
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise ValueError("relative_path must be a canonical relative POSIX path")
    return value


@dataclass(frozen=True, slots=True)
class TextInventoryRecord:
    relative_path: str
    volume_serial: int
    file_id: int
    size: int
    mtime_ns: int
    content_sha256: str
    language: str
    parser_contract_id: str
    chunker_contract_id: str
    last_generation: str
    diagnostics: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _canonical_relative_path(self.relative_path)
        for name in ("volume_serial", "file_id", "size", "mtime_ns"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        for name in ("content_sha256", "parser_contract_id", "chunker_contract_id"):
            if not _SHA256_RE.fullmatch(getattr(self, name)):
                raise ValueError(f"{name} must be a lowercase SHA-256 digest")
        if not self.language or not self.last_generation:
            raise ValueError("language and last_generation must be non-empty")
        if any(not isinstance(item, str) or not item for item in self.diagnostics):
            raise ValueError("diagnostics must contain non-empty strings")


ChangeKind = Literal["unchanged", "metadata_only", "content_changed", "identity_changed"]


@dataclass(frozen=True, slots=True)
class InventoryDelta:
    added: tuple[str, ...]
    deleted: tuple[str, ...]
    renamed: tuple[tuple[str, str], ...]
    metadata_only: tuple[str, ...]
    content_changed: tuple[str, ...]

    @staticmethod
    def classify(previous: TextInventoryRecord, current: TextInventoryRecord) -> ChangeKind:
        if previous.relative_path != current.relative_path or (
            previous.language,
            previous.parser_contract_id,
            previous.chunker_contract_id,
        ) != (
            current.language,
            current.parser_contract_id,
            current.chunker_contract_id,
        ):
            return "identity_changed"
        if previous.content_sha256 != current.content_sha256:
            return "content_changed"
        if previous != current:
            return "metadata_only"
        return "unchanged"

    @classmethod
    def plan(
        cls,
        previous: Sequence[TextInventoryRecord],
        current: Sequence[TextInventoryRecord],
    ) -> InventoryDelta:
        old_by_path = {item.relative_path: item for item in previous}
        new_by_path = {item.relative_path: item for item in current}
        if len(old_by_path) != len(previous) or len(new_by_path) != len(current):
            raise ValueError("inventory contains duplicate relative_path")
        old_file_ids: dict[tuple[int, int], str] = {}
        new_file_ids: dict[tuple[int, int], str] = {}
        for item in previous:
            identity = (item.volume_serial, item.file_id)
            if identity in old_file_ids:
                raise ValueError("ambiguous file identity in previous inventory")
            old_file_ids[identity] = item.relative_path
        for item in current:
            identity = (item.volume_serial, item.file_id)
            if identity in new_file_ids:
                raise ValueError("ambiguous file identity in current inventory")
            new_file_ids[identity] = item.relative_path
        old_paths = set(old_by_path)
        new_paths = set(new_by_path)
        deleted = old_paths - new_paths
        added = new_paths - old_paths
        renamed: list[tuple[str, str]] = []
        for path in sorted(added):
            item = new_by_path[path]
            old_path = old_file_ids.get((item.volume_serial, item.file_id))
            if old_path is not None and old_path in deleted:
                renamed.append((old_path, path))
        renamed_old = {old for old, _ in renamed}
        renamed_new = {new for _, new in renamed}
        deleted -= renamed_old
        added -= renamed_new
        metadata_only: list[str] = []
        content_changed: list[str] = []
        for path in sorted(old_paths & new_paths):
            kind = cls.classify(old_by_path[path], new_by_path[path])
            if kind == "metadata_only":
                metadata_only.append(path)
            elif kind in {"content_changed", "identity_changed"}:
                content_changed.append(path)
        for old_path, new_path in renamed:
            old = old_by_path[old_path]
            new = new_by_path[new_path]
            if (
                old.content_sha256 != new.content_sha256
                or old.language != new.language
                or old.parser_contract_id != new.parser_contract_id
                or old.chunker_contract_id != new.chunker_contract_id
            ):
                content_changed.append(new_path)
        return cls(
            added=tuple(sorted(added)),
            deleted=tuple(sorted(deleted)),
            renamed=tuple(renamed),
            metadata_only=tuple(metadata_only),
            content_changed=tuple(content_changed),
        )


class TextInventory:
    def __init__(self, path: Path, connection: sqlite3.Connection, generation_id: str) -> None:
        self.path = path
        self._connection = connection
        self.generation_id = generation_id
        self.schema_version = TEXT_INVENTORY_SCHEMA_VERSION

    @classmethod
    def create(cls, path: Path, *, generation_id: str) -> TextInventory:
        if not generation_id:
            raise ValueError("generation_id must be non-empty")
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path)
        try:
            connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA synchronous=FULL;
                CREATE TABLE inventory_metadata (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
                    generation_id TEXT NOT NULL CHECK(length(generation_id) > 0)
                ) STRICT;
                CREATE TABLE text_inventory (
                    relative_path TEXT PRIMARY KEY,
                    volume_serial INTEGER NOT NULL CHECK(volume_serial >= 0),
                    file_id INTEGER NOT NULL CHECK(file_id >= 0),
                    size INTEGER NOT NULL CHECK(size >= 0),
                    mtime_ns INTEGER NOT NULL CHECK(mtime_ns >= 0),
                    content_sha256 TEXT NOT NULL CHECK(length(content_sha256) = 64),
                    language TEXT NOT NULL CHECK(length(language) > 0),
                    parser_contract_id TEXT NOT NULL CHECK(length(parser_contract_id) = 64),
                    chunker_contract_id TEXT NOT NULL CHECK(length(chunker_contract_id) = 64),
                    last_generation TEXT NOT NULL CHECK(length(last_generation) > 0),
                    diagnostics_json TEXT NOT NULL
                ) STRICT;
                """
            )
            connection.execute(
                "INSERT INTO inventory_metadata VALUES (1, ?, ?)",
                (TEXT_INVENTORY_SCHEMA_VERSION, generation_id),
            )
            connection.commit()
            return cls(path, connection, generation_id)
        except Exception:
            connection.close()
            raise

    @classmethod
    def open(cls, path: Path, *, expected_generation_id: str) -> TextInventory:
        connection = sqlite3.connect(path)
        try:
            cls._validate_schema(connection)
            row = connection.execute(
                "SELECT schema_version, generation_id FROM inventory_metadata WHERE singleton = 1"
            ).fetchone()
            if row != (TEXT_INVENTORY_SCHEMA_VERSION, expected_generation_id):
                raise ValueError("inventory metadata or generation identity mismatch")
            return cls(path, connection, expected_generation_id)
        except Exception:
            connection.close()
            raise

    @classmethod
    def migrate_to_current(
        cls,
        source: Path,
        destination: Path,
        *,
        expected_generation_id: str,
        candidate_generation_id: str | None = None,
    ) -> TextInventory:
        """Copy validated records into a fresh generation-local database."""
        if source.resolve(strict=True) == destination.resolve(strict=False):
            raise ValueError("inventory migration destination must differ from source")
        if destination.exists():
            raise FileExistsError(destination)
        target_generation = candidate_generation_id or expected_generation_id
        if not target_generation:
            raise ValueError("candidate generation_id must be non-empty")
        with cls.open(source, expected_generation_id=expected_generation_id) as existing:
            records = existing.records()
        migrated_records = tuple(
            TextInventoryRecord(
                relative_path=record.relative_path,
                volume_serial=record.volume_serial,
                file_id=record.file_id,
                size=record.size,
                mtime_ns=record.mtime_ns,
                content_sha256=record.content_sha256,
                language=record.language,
                parser_contract_id=record.parser_contract_id,
                chunker_contract_id=record.chunker_contract_id,
                last_generation=target_generation,
                diagnostics=record.diagnostics,
            )
            for record in records
        )
        migrated = cls.create(destination, generation_id=target_generation)
        try:
            migrated.replace_all(migrated_records)
            migrated._connection.execute("PRAGMA wal_checkpoint(FULL)").fetchone()
            return migrated
        except Exception:
            migrated.close()
            destination.unlink(missing_ok=True)
            raise

    @staticmethod
    def _validate_schema(connection: sqlite3.Connection) -> None:
        if connection.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("inventory integrity check failed")
        schema_rows = connection.execute(
            "SELECT type, name, sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'"
        ).fetchall()
        if any(row[0] != "table" for row in schema_rows):
            raise ValueError("inventory schema contains unexpected objects")
        schema = {row[1]: row[2] for row in schema_rows}
        if set(schema) != _EXPECTED_OBJECTS:
            raise ValueError("inventory schema objects mismatch")
        for table, expected_sql in _EXPECTED_SCHEMA_SQL.items():
            if schema.get(table) != expected_sql:
                raise ValueError("inventory schema definition mismatch")
            columns = tuple(
                (row[1], row[2], row[3], row[4], row[5], row[6])
                for row in connection.execute(f"PRAGMA table_xinfo({table})")
            )
            if tuple(item[0] for item in columns) != _EXPECTED_COLUMNS[table]:
                raise ValueError("inventory schema columns mismatch")
            if any(row for row in connection.execute(f"PRAGMA foreign_key_list({table})")):
                raise ValueError("inventory schema foreign keys mismatch")
        metadata_rows = connection.execute(
            "SELECT singleton, schema_version, generation_id FROM inventory_metadata"
        ).fetchall()
        if len(metadata_rows) != 1 or metadata_rows[0][0] != 1:
            raise ValueError("inventory schema metadata cardinality mismatch")

    def replace_all(self, records: Sequence[TextInventoryRecord]) -> None:
        if len({item.relative_path for item in records}) != len(records):
            raise ValueError("inventory contains duplicate relative_path")
        with self._connection:
            self._connection.execute("DELETE FROM text_inventory")
            self._connection.executemany(
                "INSERT INTO text_inventory VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        item.relative_path,
                        item.volume_serial,
                        item.file_id,
                        item.size,
                        item.mtime_ns,
                        item.content_sha256,
                        item.language,
                        item.parser_contract_id,
                        item.chunker_contract_id,
                        item.last_generation,
                        json.dumps(item.diagnostics, ensure_ascii=False, separators=(",", ":")),
                    )
                    for item in records
                ],
            )

    def records(self) -> tuple[TextInventoryRecord, ...]:
        rows = self._connection.execute(
            "SELECT * FROM text_inventory ORDER BY relative_path COLLATE BINARY"
        ).fetchall()
        return tuple(
            TextInventoryRecord(
                relative_path=row[0],
                volume_serial=row[1],
                file_id=row[2],
                size=row[3],
                mtime_ns=row[4],
                content_sha256=row[5],
                language=row[6],
                parser_contract_id=row[7],
                chunker_contract_id=row[8],
                last_generation=row[9],
                diagnostics=tuple(json.loads(row[10])),
            )
            for row in rows
        )

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
