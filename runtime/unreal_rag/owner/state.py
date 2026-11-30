from __future__ import annotations

import os
import sqlite3
import uuid
from pathlib import Path

_MAX_EPOCH = (1 << 63) - 2
_SCHEMA_VERSION = 1


class OwnerEpochState:
    def __init__(self, path: Path) -> None:
        self.path = path

    def initialise(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        temporary = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}.tmp")
        try:
            connection = self._connect_path(temporary)
            try:
                connection.executescript(
                    """
                    BEGIN IMMEDIATE;
                    CREATE TABLE schema_metadata (
                        singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                        schema_version INTEGER NOT NULL CHECK(schema_version = 1)
                    );
                    CREATE TABLE owner_state (
                        singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                        owner_epoch INTEGER NOT NULL CHECK(owner_epoch >= 0)
                    );
                    INSERT INTO schema_metadata(singleton, schema_version) VALUES(1, 1);
                    INSERT INTO owner_state(singleton, owner_epoch) VALUES(1, 0);
                    COMMIT;
                    """
                )
                self._checkpoint(connection)
            finally:
                connection.close()
            self._verify_path(temporary, expected=0)
            if self.path.exists():
                raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
            os.replace(temporary, self.path)
            self._verify_path(self.path, expected=0)
        except Exception as exc:
            temporary.unlink(missing_ok=True)
            temporary.with_name(temporary.name + "-wal").unlink(missing_ok=True)
            temporary.with_name(temporary.name + "-shm").unlink(missing_ok=True)
            if isinstance(exc, ValueError):
                raise
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED") from exc

    def increment(self) -> int:
        try:
            connection = self._connect()
            try:
                connection.execute("BEGIN IMMEDIATE")
                self._validate(connection)
                row = connection.execute(
                    "SELECT owner_epoch FROM owner_state WHERE singleton = 1"
                ).fetchone()
                if row is None or not isinstance(row[0], int) or not 0 <= row[0] <= _MAX_EPOCH:
                    raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
                updated = row[0] + 1
                connection.execute(
                    "UPDATE owner_state SET owner_epoch = ? WHERE singleton = 1", (updated,)
                )
                connection.commit()
                self._checkpoint(connection)
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise
            finally:
                connection.close()
        except (sqlite3.Error, ValueError) as exc:
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED") from exc
        if not self.verify_reopened(updated):
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        return updated

    def verify_reopened(self, expected: int) -> bool:
        try:
            self._verify_path(self.path, expected=expected)
            return True
        except (sqlite3.Error, ValueError):
            return False

    def _verify_path(self, path: Path, *, expected: int) -> None:
        connection = self._connect_path(path)
        try:
            self._validate(connection)
            row = connection.execute(
                "SELECT owner_epoch FROM owner_state WHERE singleton = 1"
            ).fetchone()
            if row != (expected,):
                raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        return self._connect_path(self.path)

    def _connect_path(self, path: Path) -> sqlite3.Connection:
        connection = sqlite3.connect(path, isolation_level=None, timeout=5.0)
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("PRAGMA busy_timeout=5000")
            return connection
        except Exception:
            connection.close()
            raise

    def _checkpoint(self, connection: sqlite3.Connection) -> None:
        row = connection.execute("PRAGMA wal_checkpoint(FULL)").fetchone()
        if row is None or len(row) != 3 or row[0] != 0 or row[2] != row[1]:
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")

    def _assert_constraints_enforced(self, connection: sqlite3.Connection) -> None:
        probes = (
            "INSERT INTO owner_state(singleton, owner_epoch) VALUES(2, 0)",
            "UPDATE owner_state SET owner_epoch = -1 WHERE singleton = 1",
            "INSERT INTO owner_state(singleton, owner_epoch) VALUES(NULL, 0)",
            "INSERT INTO schema_metadata(singleton, schema_version) VALUES(2, 1)",
            "UPDATE schema_metadata SET schema_version = 2 WHERE singleton = 1",
            "INSERT INTO schema_metadata(singleton, schema_version) VALUES(NULL, 1)",
        )
        connection.execute("SAVEPOINT validate_constraints")
        try:
            for statement in probes:
                try:
                    connection.execute(statement)
                except sqlite3.IntegrityError:
                    continue
                raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        finally:
            connection.execute("ROLLBACK TO validate_constraints")
            connection.execute("RELEASE validate_constraints")

    def _validate(self, connection: sqlite3.Connection) -> None:
        if connection.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        schema_objects = connection.execute(
            "SELECT type, name FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
        if schema_objects != [("table", "owner_state"), ("table", "schema_metadata")]:
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        owner_columns = connection.execute("PRAGMA table_info(owner_state)").fetchall()
        metadata_columns = connection.execute("PRAGMA table_info(schema_metadata)").fetchall()
        if [(row[1], row[2], row[3], row[5]) for row in owner_columns] != [
            ("singleton", "INTEGER", 0, 1),
            ("owner_epoch", "INTEGER", 1, 0),
        ]:
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        if [(row[1], row[2], row[3], row[5]) for row in metadata_columns] != [
            ("singleton", "INTEGER", 0, 1),
            ("schema_version", "INTEGER", 1, 0),
        ]:
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        table_sql = dict(
            connection.execute(
                "SELECT name, sql FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
        )
        required_fragments = {
            "owner_state": (
                "singleton INTEGER PRIMARY KEY CHECK(singleton = 1)",
                "owner_epoch INTEGER NOT NULL CHECK(owner_epoch >= 0)",
            ),
            "schema_metadata": (
                "singleton INTEGER PRIMARY KEY CHECK(singleton = 1)",
                "schema_version INTEGER NOT NULL CHECK(schema_version = 1)",
            ),
        }
        for table, fragments in required_fragments.items():
            sql = " ".join(str(table_sql.get(table, "")).split())
            if any(fragment not in sql for fragment in fragments):
                raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        self._assert_constraints_enforced(connection)
        schema = connection.execute(
            "SELECT schema_version FROM schema_metadata WHERE singleton = 1"
        ).fetchall()
        epochs = connection.execute(
            "SELECT owner_epoch FROM owner_state WHERE singleton = 1"
        ).fetchall()
        if schema != [(_SCHEMA_VERSION,)] or len(epochs) != 1:
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        epoch = epochs[0][0]
        if not isinstance(epoch, int) or not 0 <= epoch <= _MAX_EPOCH:
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
