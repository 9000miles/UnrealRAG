from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from unreal_rag.assets.document import AssetDocument
from unreal_rag.uemcp.digests import dependency_digest

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
ASSET_INVENTORY_SCHEMA_VERSION = 1
_ASSET_COLUMNS = (
    "asset_identity", "asset_type", "object_path", "package_path", "class_path",
    "source_digest", "dependency_digest", "editor_state", "asset_export_contract_id",
    "last_snapshot_proof_sha256", "last_generation", "freshness", "diagnostics_json",
)
_EXPECTED_OBJECTS = frozenset({"inventory_metadata", "asset_inventory"})
_EXPECTED_SCHEMA_SQL = {
    "inventory_metadata": """CREATE TABLE inventory_metadata (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                    schema_version INTEGER NOT NULL CHECK(schema_version = 1),
                    generation_id TEXT NOT NULL CHECK(length(generation_id) > 0)
                ) STRICT""",
    "asset_inventory": """CREATE TABLE asset_inventory (
                    asset_identity TEXT PRIMARY KEY,
                    asset_type TEXT NOT NULL,
                    object_path TEXT NOT NULL,
                    package_path TEXT NOT NULL,
                    class_path TEXT NOT NULL,
                    source_digest TEXT NOT NULL CHECK(length(source_digest) = 64),
                    dependency_digest TEXT NOT NULL CHECK(length(dependency_digest) = 64),
                    editor_state TEXT NOT NULL CHECK(editor_state = 'saved'),
                    asset_export_contract_id TEXT NOT NULL,
                    last_snapshot_proof_sha256 TEXT NOT NULL CHECK(length(last_snapshot_proof_sha256) = 64),
                    last_generation TEXT NOT NULL,
                    freshness TEXT NOT NULL,
                    diagnostics_json TEXT NOT NULL
                ) STRICT""",
}
_EXPECTED_COLUMNS = {
    "inventory_metadata": ("singleton", "schema_version", "generation_id"),
    "asset_inventory": _ASSET_COLUMNS,
}


@dataclass(frozen=True, slots=True)
class AssetInventoryRecord:
    asset_identity: str
    asset_type: str
    object_path: str
    package_path: str
    class_path: str
    source_digest: str
    dependency_digest: str
    editor_state: str
    asset_export_contract_id: str
    last_snapshot_proof_sha256: str
    last_generation: str
    freshness: str
    diagnostics: tuple[str, ...]

    def __post_init__(self) -> None:
        for name in ("asset_identity", "asset_type", "object_path", "package_path", "class_path", "asset_export_contract_id", "last_generation", "freshness"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name):
                raise ValueError(f"{name} must be non-empty")
        if self.editor_state != "saved":
            raise ValueError("asset inventory accepts only saved documents")
        for name in ("source_digest", "dependency_digest", "last_snapshot_proof_sha256"):
            if not _SHA256.fullmatch(getattr(self, name)):
                raise ValueError(f"{name} must be a lowercase SHA-256 digest")

    @classmethod
    def from_document(cls, document: AssetDocument, *, generation_id: str, freshness: str) -> AssetInventoryRecord:
        return cls(
            asset_identity=document.asset_identity,
            asset_type=document.asset_type,
            object_path=document.object_path,
            package_path=document.package_path,
            class_path=document.class_path,
            source_digest=document.source_digest,
            dependency_digest=dependency_digest({
                "asset_identity": document.asset_identity,
                "dependencies": [ref.to_mapping() for ref in document.dependencies],
                "referencers": [ref.to_mapping() for ref in document.referencers],
            }),
            editor_state=document.editor_state,
            asset_export_contract_id=document.asset_export_contract_id,
            last_snapshot_proof_sha256=document.snapshot_proof_sha256,
            last_generation=generation_id,
            freshness=freshness,
            diagnostics=document.diagnostics,
        )


class SQLiteAssetInventory:
    """Closed generation-local SQLite authority for asset inventory records."""

    def __init__(self, path: Path, connection: sqlite3.Connection, generation_id: str) -> None:
        self.path = path
        self._connection = connection
        self.generation_id = generation_id
        self.schema_version = ASSET_INVENTORY_SCHEMA_VERSION

    @classmethod
    def create(cls, path: Path, *, generation_id: str) -> SQLiteAssetInventory:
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
                CREATE TABLE asset_inventory (
                    asset_identity TEXT PRIMARY KEY,
                    asset_type TEXT NOT NULL,
                    object_path TEXT NOT NULL,
                    package_path TEXT NOT NULL,
                    class_path TEXT NOT NULL,
                    source_digest TEXT NOT NULL CHECK(length(source_digest) = 64),
                    dependency_digest TEXT NOT NULL CHECK(length(dependency_digest) = 64),
                    editor_state TEXT NOT NULL CHECK(editor_state = 'saved'),
                    asset_export_contract_id TEXT NOT NULL,
                    last_snapshot_proof_sha256 TEXT NOT NULL CHECK(length(last_snapshot_proof_sha256) = 64),
                    last_generation TEXT NOT NULL,
                    freshness TEXT NOT NULL,
                    diagnostics_json TEXT NOT NULL
                ) STRICT;
                """
            )
            connection.execute(
                "INSERT INTO inventory_metadata VALUES (1, ?, ?)",
                (ASSET_INVENTORY_SCHEMA_VERSION, generation_id),
            )
            connection.commit()
            return cls(path, connection, generation_id)
        except Exception:
            connection.close()
            raise

    @classmethod
    def open(cls, path: Path, *, expected_generation_id: str) -> SQLiteAssetInventory:
        connection = sqlite3.connect(path)
        try:
            cls._validate_schema(connection)
            metadata = connection.execute(
                "SELECT schema_version, generation_id FROM inventory_metadata WHERE singleton = 1"
            ).fetchone()
            if metadata != (ASSET_INVENTORY_SCHEMA_VERSION, expected_generation_id):
                raise ValueError("asset inventory generation identity mismatch")
            inventory = cls(path, connection, expected_generation_id)
            records = inventory.records()
            if any(record.last_generation != expected_generation_id for record in records):
                raise ValueError("asset inventory record generation mismatch")
            return inventory
        except Exception:
            connection.close()
            raise

    @staticmethod
    def _validate_schema(connection: sqlite3.Connection) -> None:
        if connection.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("asset inventory integrity check failed")
        schema_rows = connection.execute(
            "SELECT type, name, sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'"
        ).fetchall()
        if any(row[0] != "table" for row in schema_rows):
            raise ValueError("asset inventory schema contains unexpected objects")
        schema = {row[1]: row[2] for row in schema_rows}
        if set(schema) != _EXPECTED_OBJECTS:
            raise ValueError("asset inventory schema objects mismatch")
        for table, expected_sql in _EXPECTED_SCHEMA_SQL.items():
            if schema.get(table) != expected_sql:
                raise ValueError("asset inventory schema definition mismatch")
            columns = tuple(
                (row[1], row[2], row[3], row[4], row[5], row[6])
                for row in connection.execute(f"PRAGMA table_xinfo({table})")
            )
            if tuple(item[0] for item in columns) != _EXPECTED_COLUMNS[table]:
                raise ValueError("asset inventory schema columns mismatch")
            if any(row for row in connection.execute(f"PRAGMA foreign_key_list({table})")):
                raise ValueError("asset inventory schema foreign keys mismatch")
        metadata_rows = connection.execute(
            "SELECT singleton, schema_version, generation_id FROM inventory_metadata"
        ).fetchall()
        if len(metadata_rows) != 1 or metadata_rows[0][0] != 1:
            raise ValueError("asset inventory schema metadata cardinality mismatch")

    @classmethod
    def migrate(
        cls,
        source: Path,
        destination: Path,
        *,
        expected_generation_id: str,
        candidate_generation_id: str,
    ) -> SQLiteAssetInventory:
        if destination.exists():
            raise FileExistsError(destination)
        with cls.open(source, expected_generation_id=expected_generation_id) as existing:
            records = existing.records()
        migrated = cls.create(destination, generation_id=candidate_generation_id)
        migrated.replace_all(
            tuple(
                AssetInventoryRecord(
                    record.asset_identity, record.asset_type, record.object_path,
                    record.package_path, record.class_path, record.source_digest,
                    record.dependency_digest, record.editor_state,
                    record.asset_export_contract_id, record.last_snapshot_proof_sha256,
                    candidate_generation_id, record.freshness, record.diagnostics,
                )
                for record in records
            )
        )
        migrated._connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        return migrated

    def replace_all(self, records: Sequence[AssetInventoryRecord]) -> None:
        if len({record.asset_identity for record in records}) != len(records):
            raise ValueError("duplicate asset inventory identity")
        with self._connection:
            self._connection.execute("DELETE FROM asset_inventory")
            self._connection.executemany(
                "INSERT INTO asset_inventory VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        record.asset_identity, record.asset_type, record.object_path,
                        record.package_path, record.class_path, record.source_digest,
                        record.dependency_digest, record.editor_state,
                        record.asset_export_contract_id, record.last_snapshot_proof_sha256,
                        record.last_generation, record.freshness,
                        json.dumps(record.diagnostics, ensure_ascii=False, separators=(",", ":")),
                    )
                    for record in records
                ],
            )

    def records(self) -> tuple[AssetInventoryRecord, ...]:
        rows = self._connection.execute(
            "SELECT * FROM asset_inventory ORDER BY asset_identity COLLATE BINARY"
        ).fetchall()
        return tuple(
            AssetInventoryRecord(
                asset_identity=row[0],
                asset_type=row[1],
                object_path=row[2],
                package_path=row[3],
                class_path=row[4],
                source_digest=row[5],
                dependency_digest=row[6],
                editor_state=row[7],
                asset_export_contract_id=row[8],
                last_snapshot_proof_sha256=row[9],
                last_generation=row[10],
                freshness=row[11],
                diagnostics=tuple(json.loads(row[12])),
            )
            for row in rows
        )

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> SQLiteAssetInventory:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


@dataclass(frozen=True, slots=True)
class CompleteAssetSnapshot:
    documents: tuple[AssetDocument, ...]
    snapshot_proof_sha256: str
    generation_id: str
    complete: bool

    def __post_init__(self) -> None:
        if not _SHA256.fullmatch(self.snapshot_proof_sha256):
            raise ValueError("snapshot proof must be a lowercase SHA-256 digest")
        if not self.generation_id:
            raise ValueError("generation_id must be non-empty")


class AssetInventory:
    def __init__(self, records: Iterable[AssetInventoryRecord] = ()) -> None:
        self._records = self._validated(records)

    @staticmethod
    def _validated(records: Iterable[AssetInventoryRecord]) -> dict[str, AssetInventoryRecord]:
        result: dict[str, AssetInventoryRecord] = {}
        for record in records:
            if record.asset_identity in result:
                raise ValueError("duplicate asset inventory identity")
            result[record.asset_identity] = record
        return result

    def records(self) -> tuple[AssetInventoryRecord, ...]:
        return tuple(self._records[key] for key in sorted(self._records, key=lambda value: value.encode("utf-8")))

    def replace_complete(self, snapshot: CompleteAssetSnapshot) -> None:
        if snapshot.complete is not True:
            raise ValueError("asset inventory replacement requires a complete snapshot")
        documents = snapshot.documents
        if any(document.snapshot_proof_sha256 != snapshot.snapshot_proof_sha256 for document in documents):
            raise ValueError("asset document proof does not match complete snapshot")
        identities = [document.asset_identity for document in documents]
        if len(identities) != len(set(identities)):
            raise ValueError("complete snapshot contains duplicate asset identity")
        candidate = self._validated(
            AssetInventoryRecord.from_document(document, generation_id=snapshot.generation_id, freshness="complete")
            for document in documents
        )
        self._records = candidate
