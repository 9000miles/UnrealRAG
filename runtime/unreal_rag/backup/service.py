from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Self

from unreal_rag.index.activation import CurrentPointer, CurrentPointerStore
from unreal_rag.index.carry_forward import rewrite_relationship_generation
from unreal_rag.index.generation import GenerationLayout
from unreal_rag.index.manifest import (
    GenerationManifest,
    LayerManifest,
    inspect_layer_components,
    open_sealed_generation,
    write_sealed_manifest,
)
from unreal_rag.inventory.assets import SQLiteAssetInventory
from unreal_rag.inventory.text import TextInventory

if TYPE_CHECKING:
    from unreal_rag.owner.service import OwnerLease
    from unreal_rag.tasks.service import OwnerDecisionLock

_GENERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_WINDOWS_DEVICES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{number}" for number in range(1, 10)}
    | {f"LPT{number}" for number in range(1, 10)}
)


@dataclass(frozen=True, slots=True)
class BackupLimits:
    max_files: int = 100_000
    max_file_bytes: int = 4 * 1024 * 1024 * 1024
    max_total_bytes: int = 16 * 1024 * 1024 * 1024

    def __post_init__(self) -> None:
        if any(
            isinstance(value, bool) or not isinstance(value, int) or value <= 0
            for value in (self.max_files, self.max_file_bytes, self.max_total_bytes)
        ):
            raise ValueError("backup archive limits must be positive integers")


@dataclass(frozen=True, slots=True)
class BackupRecord:
    archive: Path
    generation_id: str
    manifest_sha256: str
    file_count: int
    total_bytes: int


@dataclass(frozen=True, slots=True)
class _ArchiveEntry:
    path: str
    size: int
    sha256: str


class BackupService:
    """Owner-serialized backup and atomic restore of sealed, self-contained generations."""

    def __init__(
        self,
        *,
        project_root: Path,
        pointers: CurrentPointerStore,
        owner_lease: OwnerLease,
        decision_lock: OwnerDecisionLock,
        limits: BackupLimits | None = None,
        fault_injector: Callable[[str], None] | None = None,
    ) -> None:
        self._project_root = project_root
        self._pointers = pointers
        self._owner_lease = owner_lease
        self._decisions = decision_lock
        self._limits = limits or BackupLimits()
        self._fault = fault_injector or (lambda _point: None)

    def with_limits(self, limits: BackupLimits) -> Self:
        return type(self)(
            project_root=self._project_root,
            pointers=self._pointers,
            owner_lease=self._owner_lease,
            decision_lock=self._decisions,
            limits=limits,
            fault_injector=self._fault,
        )

    def create(self, archive: Path, *, source: CurrentPointer) -> BackupRecord:
        with self._decisions:
            self._owner_lease.validate_active()
            root = self._controlled_generation(source.generation_id)
            layout, manifest = open_sealed_generation(
                root,
                expected_generation_id=source.generation_id,
                expected_manifest_sha256=source.manifest_sha256,
            )
            if manifest.baseline_generation is not None or any(
                layer.source_generation is not None for layer in (manifest.text, manifest.assets)
            ):
                # Carry provenance is valid metadata, but a backup must not need its source to open.
                layout.validate_self_contained()
            files = self._archive_files(layout.root)
            directories = tuple(
                path.relative_to(layout.root).as_posix()
                for path in sorted(
                    (item for item in layout.root.rglob("*") if item.is_dir()),
                    key=lambda item: item.relative_to(layout.root).as_posix().encode(),
                )
            )
            if len(files) + len(directories) + 1 > self._limits.max_files:
                raise ValueError("backup archive file limit exceeded")
            index = {
                "schema_version": 1,
                "generation_id": source.generation_id,
                "manifest_sha256": source.manifest_sha256,
                "files": [
                    {
                        "path": relative,
                        "size": path.stat().st_size,
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    }
                    for relative, path in files
                ],
            }
            index_data = json.dumps(index, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8") + b"\n"
            if len(index_data) > self._limits.max_file_bytes:
                raise ValueError("backup archive per-file limit exceeded")
            archive.parent.mkdir(parents=True, exist_ok=True)
            temporary = archive.with_name(f"{archive.name}.tmp")
            temporary.unlink(missing_ok=True)
            try:
                with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as output:
                    output.writestr("BACKUP-INDEX.json", index_data)
                    for relative in directories:
                        output.writestr(f"{relative}/", b"")
                    for relative, path in files:
                        output.write(path, relative)
                self._fault("backup_after_archive_write")
                os.replace(temporary, archive)
            finally:
                temporary.unlink(missing_ok=True)
            return BackupRecord(
                archive.resolve(strict=True),
                source.generation_id,
                source.manifest_sha256,
                len(files) + len(directories) + 1,
                sum(path.stat().st_size for _, path in files) + len(index_data),
            )

    def restore(
        self,
        archive: Path,
        *,
        new_generation_id: str,
        journal_id: str,
    ) -> CurrentPointer:
        self._validate_generation_id(new_generation_id)
        with self._decisions:
            self._owner_lease.validate_active()
            expected_previous = self._pointers.read()
            staging = self._project_root / "restore-staging" / new_generation_id
            destination = self._controlled_generation(new_generation_id)
            if destination.exists():
                raise FileExistsError(destination)
            if staging.exists():
                shutil.rmtree(staging)
            staging.mkdir(parents=True)
            try:
                self._extract_safe(archive, staging)
                backup_index = self._read_backup_index(staging)
                source_manifest_data = (staging / "manifest.json").read_bytes()
                source_manifest = GenerationManifest.from_bytes(source_manifest_data)
                source_digest = hashlib.sha256(source_manifest_data).hexdigest()
                if (
                    backup_index["generation_id"] != source_manifest.generation_id
                    or backup_index["manifest_sha256"] != source_digest
                ):
                    raise ValueError("backup archive manifest digest or generation mismatch")
                source_layout, source_manifest = open_sealed_generation(
                    staging,
                    expected_generation_id=source_manifest.generation_id,
                    expected_manifest_sha256=source_digest,
                )
                self._rebind(source_layout, source_manifest, new_generation_id)
                rebound = GenerationLayout.open(staging, expected_generation_id=new_generation_id)
                manifest = self._restored_manifest(rebound, source_manifest, new_generation_id)
                digest = write_sealed_manifest(rebound, manifest)
                open_sealed_generation(
                    staging,
                    expected_generation_id=new_generation_id,
                    expected_manifest_sha256=digest,
                )
                self._fault("restore_after_reseal")
                destination.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staging, destination)
                candidate = CurrentPointer(
                    schema_version=1,
                    generation_id=new_generation_id,
                    manifest_sha256=digest,
                    owner_epoch=self._owner_lease.owner_epoch,
                    journal_id=journal_id,
                    durability_level="best_effort",
                )
                self._fault("restore_before_pointer_prepare")
                prepared = self._pointers.prepare(candidate, expected_previous=expected_previous)
                self._fault("restore_before_pointer_replace")
                return self._pointers.replace(prepared, expected_previous=expected_previous)
            except Exception:
                if staging.exists():
                    shutil.rmtree(staging)
                raise

    def _read_backup_index(self, root: Path) -> dict[str, object]:
        path = root / "BACKUP-INDEX.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("backup archive index is missing or invalid") from exc
        if (
            not isinstance(raw, dict)
            or set(raw) != {"schema_version", "generation_id", "manifest_sha256", "files"}
            or raw["schema_version"] != 1
            or not isinstance(raw["generation_id"], str)
            or not isinstance(raw["manifest_sha256"], str)
            or not isinstance(raw["files"], list)
        ):
            raise ValueError("backup archive index is invalid")
        actual: dict[str, tuple[int, str]] = {}
        for item in raw["files"]:
            if (
                not isinstance(item, dict)
                or set(item) != {"path", "size", "sha256"}
                or not isinstance(item["path"], str)
                or not isinstance(item["size"], int)
                or isinstance(item["size"], bool)
                or item["size"] < 0
                or not isinstance(item["sha256"], str)
                or item["path"] in actual
            ):
                raise ValueError("backup archive index file entry is invalid")
            actual[item["path"]] = (item["size"], item["sha256"])
        extracted = {
            item.relative_to(root).as_posix(): (
                item.stat().st_size,
                hashlib.sha256(item.read_bytes()).hexdigest(),
            )
            for item in root.rglob("*")
            if item.is_file() and item != path
        }
        if actual != extracted:
            raise ValueError("backup archive components digest mismatch")
        path.unlink()
        return raw

    def _archive_files(self, root: Path) -> tuple[tuple[str, Path], ...]:
        files: list[tuple[str, Path]] = []
        total = 0
        for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix().encode()):
            if path.is_symlink() or path.is_junction():
                raise ValueError("backup source contains an unsafe link")
            if not path.is_file():
                continue
            size = path.stat().st_size
            total += size
            files.append((path.relative_to(root).as_posix(), path))
            if len(files) > self._limits.max_files or size > self._limits.max_file_bytes or total > self._limits.max_total_bytes:
                raise ValueError("backup archive limit exceeded")
        return tuple(files)

    def _extract_safe(self, archive: Path, destination: Path) -> None:
        total = 0
        seen: set[str] = set()
        try:
            incoming = zipfile.ZipFile(archive, "r")
        except (OSError, zipfile.BadZipFile) as exc:
            raise ValueError("backup archive is invalid") from exc
        with incoming:
            infos = incoming.infolist()
            if len(infos) > self._limits.max_files:
                raise ValueError("backup archive file limit exceeded")
            for info in infos:
                relative, is_directory = self._safe_member(info)
                folded = relative.casefold()
                if folded in seen:
                    raise ValueError("backup archive contains case-colliding paths")
                seen.add(folded)
                if info.file_size > self._limits.max_file_bytes:
                    raise ValueError("backup archive per-file limit exceeded")
                total += info.file_size
                if total > self._limits.max_total_bytes:
                    raise ValueError("backup archive total limit exceeded")
                target = destination.joinpath(*PurePosixPath(relative).parts)
                if is_directory:
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with incoming.open(info, "r") as source, target.open("xb") as output:
                    copied = 0
                    while chunk := source.read(1024 * 1024):
                        copied += len(chunk)
                        if copied > info.file_size or copied > self._limits.max_file_bytes:
                            raise ValueError("backup archive expansion limit exceeded")
                        output.write(chunk)
                if copied != info.file_size:
                    raise ValueError("backup archive member size mismatch")

    @staticmethod
    def _safe_member(info: zipfile.ZipInfo) -> tuple[str, bool]:
        name = info.filename
        is_directory = info.is_dir() or name.endswith("/")
        normalized = name[:-1] if is_directory else name
        path = PurePosixPath(normalized)
        unix_mode = info.external_attr >> 16
        if (
            not normalized
            or "\\" in normalized
            or path.is_absolute()
            or any(part in {"", ".", ".."} for part in path.parts)
            or any(":" in part or part.rstrip(" .") != part for part in path.parts)
            or any(part.split(".", 1)[0].upper() in _WINDOWS_DEVICES for part in path.parts)
            or stat.S_ISLNK(unix_mode)
            or (info.flag_bits & 0x1)
        ):
            raise ValueError("backup archive contains an unsafe path or entry")
        return path.as_posix(), is_directory

    def _rebind(self, layout: GenerationLayout, manifest: GenerationManifest, new_generation_id: str) -> None:
        source_generation = manifest.generation_id
        paths = layout.component_paths()
        for layer in ("text", "assets"):
            rewrite_relationship_generation(
                paths[f"{layer}.relationships"],
                source_generation=source_generation,
                candidate_generation=new_generation_id,
            )
        self._replace_inventory(
            TextInventory.migrate_to_current,
            paths["text.inventory"],
            source_generation,
            new_generation_id,
            is_text=True,
        )
        self._replace_inventory(
            SQLiteAssetInventory.migrate,
            paths["assets.inventory"],
            source_generation,
            new_generation_id,
            is_text=False,
        )
        (layout.root / "generation.json").write_text(
            f'{{"generation_id":"{new_generation_id}","schema_version":1}}\n',
            encoding="utf-8",
        )
        (layout.root / "manifest.json").unlink()

    @staticmethod
    def _replace_inventory(
        migrate: Callable[..., object],
        source: Path,
        old_generation: str,
        new_generation: str,
        *,
        is_text: bool,
    ) -> None:
        temporary = source.with_name(f"{source.name}.restore")
        temporary.unlink(missing_ok=True)
        kwargs = {
            "expected_generation_id": old_generation,
            "candidate_generation_id": new_generation,
        }
        inventory = migrate(source, temporary, **kwargs)
        close = getattr(inventory, "close", None)
        if close is not None:
            close()
        source.unlink()
        os.replace(temporary, source)

    def _restored_manifest(
        self,
        layout: GenerationLayout,
        source: GenerationManifest,
        generation_id: str,
    ) -> GenerationManifest:
        def rebuild(layer: LayerManifest, name: str) -> LayerManifest:
            components, counts = inspect_layer_components(layout, name, layer.contract_ids)
            participation = "canonical_empty" if not any(counts) else "rebuild"
            return replace(
                layer,
                participation=participation,
                source_generation=None,
                source_manifest_sha256=None,
                source_component_sha256=None,
                candidate_components=components,
                document_count=counts[0],
                vector_count=counts[1],
                forward_edge_count=counts[2],
                reverse_edge_count=counts[3],
                clone_algorithm="backup-extract-v1",
                migration_algorithm="generation-rewrite-v1",
            )

        text = rebuild(source.text, "text")
        assets = rebuild(source.assets, "assets")
        if text.participation == "rebuild" and assets.participation == "rebuild":
            scope = "all"
        elif text.participation == "rebuild":
            scope = "text"
        elif assets.participation == "rebuild":
            scope = "assets"
        else:
            # The schema has no empty-all scope; preserve a valid scoped authority.
            scope = "text"
            text = replace(text, participation="rebuild", freshness="fresh", completeness="complete")
        return GenerationManifest.create(
            generation_id=generation_id,
            project_identity=source.project_identity,
            raw_engine_identity=source.raw_engine_identity,
            scope=scope,
            baseline_generation=None,
            baseline_manifest_sha256=None,
            owner_epoch=self._owner_lease.owner_epoch,
            text=text,
            assets=assets,
        )

    def _controlled_generation(self, generation_id: str) -> Path:
        self._validate_generation_id(generation_id)
        root = (self._project_root / "generations").resolve(strict=False)
        path = self._project_root / "generations" / generation_id
        if path.is_symlink() or path.is_junction() or path.resolve(strict=False).parent != root:
            raise ValueError("backup generation path is not controlled")
        return path

    @staticmethod
    def _validate_generation_id(generation_id: str) -> None:
        if not _GENERATION_ID.fullmatch(generation_id) or generation_id in {".", ".."}:
            raise ValueError("backup generation identity is invalid")
