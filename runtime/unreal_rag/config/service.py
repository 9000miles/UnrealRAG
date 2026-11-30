from __future__ import annotations

import hashlib
import os
import tempfile
import threading
import uuid
from dataclasses import dataclass
from difflib import unified_diff
from pathlib import Path

from filelock import FileLock

from unreal_rag.config.model import DEFAULT_CONFIG, ProjectConfig, parse_candidate_yaml

CONFIG_RELATIVE_PATH = Path(".rag/.unreal-rag.yaml")
_LOCK_RELATIVE_PATH = Path(".rag/.unreal-rag.lock")
_MISSING_DIGEST = "missing"
_DURABILITY_LEVEL = "file_fsync_atomic_replace"


@dataclass(frozen=True, slots=True)
class ConfigRead:
    state: str
    config: ProjectConfig | None
    file_sha256: str | None
    diagnostics: tuple[str, ...]
    template_yaml: str


@dataclass(frozen=True, slots=True)
class ConfigPreview:
    receipt: str
    diff: str
    action: str
    candidate_sha256: str


@dataclass(frozen=True, slots=True)
class ConfigApplyResult:
    file_sha256: str
    action: str
    durability_level: str = _DURABILITY_LEVEL


@dataclass(slots=True)
class _PendingReceipt:
    baseline_sha256: str
    candidate_yaml: str
    candidate_sha256: str
    action: str
    consumed_key: str | None = None
    result: ConfigApplyResult | None = None


class ConfigService:
    def __init__(self, project_root: Path) -> None:
        if project_root.is_symlink() or project_root.is_junction():
            raise ValueError("PROJECT_CONFIG_INVALID")
        self.project_root = project_root.resolve(strict=False)
        self.config_path = self.project_root / CONFIG_RELATIVE_PATH
        self.lock_path = self.project_root / _LOCK_RELATIVE_PATH
        self._receipts: dict[str, _PendingReceipt] = {}
        self._lock = threading.RLock()

    def read(self) -> ConfigRead:
        with self._guard(create_parent=False):
            return self._read_unlocked()

    def preview(self, candidate_yaml: str) -> ConfigPreview:
        candidate = parse_candidate_yaml(candidate_yaml)
        canonical = candidate.to_yaml()
        with self._guard(create_parent=False):
            current = self._read_unlocked()
            baseline = current.file_sha256 or _MISSING_DIGEST
            old = current.config.to_yaml() if current.config is not None else ""
            diff = "".join(
                unified_diff(
                    old.splitlines(keepends=True),
                    canonical.splitlines(keepends=True),
                    fromfile="current",
                    tofile="candidate",
                )
            )
            action = _classify_action(current.config, candidate)
            receipt = uuid.uuid4().hex
            digest = _sha256(canonical.encode("utf-8"))
            self._receipts[receipt] = _PendingReceipt(baseline, canonical, digest, action)
            return ConfigPreview(receipt, diff, action, digest)

    def apply(self, receipt: str, *, idempotency_key: str) -> ConfigApplyResult:
        with self._guard(create_parent=True):
            pending = self._receipts.get(receipt)
            if pending is None:
                raise ValueError("CONFIG_RECEIPT_STALE")
            if pending.consumed_key is not None:
                if pending.consumed_key == idempotency_key and pending.result is not None:
                    return pending.result
                raise ValueError("CONFIG_RECEIPT_STALE")
            # Recheck immediately before creating/replacing the file while both locks are held.
            if self._current_digest() != pending.baseline_sha256:
                raise ValueError("CONFIG_RECEIPT_STALE")

            previous = self.config_path.read_bytes() if self.config_path.exists() else None
            temp_path = self._write_temp(pending.candidate_yaml.encode("utf-8"))
            replaced = False
            try:
                if self._current_digest() != pending.baseline_sha256:
                    raise ValueError("CONFIG_RECEIPT_STALE")
                os.replace(temp_path, self.config_path)
                replaced = True
                self._verify_written_file(pending.candidate_sha256)
            except Exception:
                if replaced:
                    self._restore(previous)
                raise
            finally:
                temp_path.unlink(missing_ok=True)

            result = ConfigApplyResult(pending.candidate_sha256, pending.action)
            pending.consumed_key = idempotency_key
            pending.result = result
            return result

    def _guard(self, *, create_parent: bool) -> _Guard:
        return _Guard(self, create_parent=create_parent)

    def _read_unlocked(self) -> ConfigRead:
        self._validate_layout()
        if not self.config_path.exists():
            return ConfigRead("missing", None, None, ("PROJECT_CONFIG_MISSING",), DEFAULT_CONFIG.to_yaml())
        raw = self.config_path.read_bytes()
        try:
            config = parse_candidate_yaml(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("PROJECT_CONFIG_INVALID") from exc
        return ConfigRead("present", config, _sha256(raw), (), DEFAULT_CONFIG.to_yaml())

    def _validate_layout(self) -> None:
        _assert_safe_path(self.project_root, self.project_root)
        _assert_safe_path(self.project_root, self.project_root / ".rag")
        _assert_safe_path(self.project_root, self.config_path)

    def _current_digest(self) -> str:
        self._validate_layout()
        if not self.config_path.exists():
            return _MISSING_DIGEST
        return _sha256(self.config_path.read_bytes())

    def _write_temp(self, content: bytes) -> Path:
        self._validate_layout()
        descriptor, name = tempfile.mkstemp(prefix=".unreal-rag-", suffix=".tmp", dir=self.config_path.parent)
        path = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return path

    def _verify_written_file(self, expected_sha256: str) -> None:
        self._validate_layout()
        raw = self.config_path.read_bytes()
        if _sha256(raw) != expected_sha256:
            raise ValueError("written config digest mismatch")
        parse_candidate_yaml(raw.decode("utf-8"))

    def _restore(self, previous: bytes | None) -> None:
        self._validate_layout()
        if previous is None:
            self.config_path.unlink(missing_ok=True)
        else:
            restore_path = self._write_temp(previous)
            try:
                os.replace(restore_path, self.config_path)
            finally:
                restore_path.unlink(missing_ok=True)
        if self._current_digest() != (_MISSING_DIGEST if previous is None else _sha256(previous)):
            raise ValueError("config restore digest mismatch")
        if previous is not None:
            parse_candidate_yaml(self.config_path.read_text(encoding="utf-8"))


class _Guard:
    def __init__(self, service: ConfigService, *, create_parent: bool) -> None:
        self.service = service
        self.create_parent = create_parent
        self._file_lock: FileLock | None = None

    def __enter__(self) -> _Guard:
        self.service._lock.acquire()
        try:
            _assert_safe_path(self.service.project_root, self.service.project_root)
            rag_dir = self.service.project_root / ".rag"
            if self.create_parent:
                if rag_dir.exists():
                    _assert_safe_path(self.service.project_root, rag_dir)
                else:
                    rag_dir.mkdir(parents=True, exist_ok=True)
            elif rag_dir.exists():
                _assert_safe_path(self.service.project_root, rag_dir)
            if rag_dir.exists():
                _assert_safe_path(self.service.project_root, self.service.lock_path)
                self._file_lock = FileLock(str(self.service.lock_path))
                self._file_lock.acquire()
            return self
        except Exception:
            self.service._lock.release()
            raise

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self._file_lock is not None:
            self._file_lock.release()
        self.service._lock.release()


def _assert_safe_path(root: Path, target: Path) -> None:
    if root.is_symlink() or root.is_junction():
        raise ValueError("PROJECT_CONFIG_INVALID")
    try:
        relative = target.relative_to(root)
    except ValueError as exc:
        raise ValueError("PROJECT_CONFIG_INVALID") from exc
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink() or cursor.is_junction():
            raise ValueError("PROJECT_CONFIG_INVALID")
        try:
            if cursor.exists() and not cursor.resolve(strict=False).is_relative_to(root.resolve(strict=False)):
                raise ValueError("PROJECT_CONFIG_INVALID")
        except RuntimeError as exc:
            raise ValueError("PROJECT_CONFIG_INVALID") from exc


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _classify_action(current: ProjectConfig | None, candidate: ProjectConfig) -> str:
    if current is None:
        return "rebuild"
    if current == candidate:
        return "none"
    if current.include != candidate.include or current.exclude != candidate.exclude or current.extensions != candidate.extensions:
        return "rebuild"
    return "incremental"
