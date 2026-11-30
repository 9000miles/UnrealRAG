from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time

import pytest
from unreal_rag.config.model import DEFAULT_CONFIG
from unreal_rag.config.service import ConfigService


def _candidate_with_profile(profile: str) -> str:
    mapping = DEFAULT_CONFIG.to_mapping()
    mapping["retrieval"]["profile"] = profile
    return DEFAULT_CONFIG.from_mapping(mapping).to_yaml()


def test_preview_does_not_write_and_apply_is_atomic(tmp_path: Path) -> None:
    service = ConfigService(tmp_path)
    candidate = _candidate_with_profile("precise")
    preview = service.preview(candidate)
    config_path = tmp_path / ".rag" / ".unreal-rag.yaml"
    assert preview.diff
    assert preview.action == "rebuild"
    assert not config_path.exists()

    applied = service.apply(preview.receipt, idempotency_key="apply-1")
    assert applied.file_sha256
    read = service.read()
    assert read.config is not None
    assert read.config.to_yaml() == candidate
    assert not list(config_path.parent.glob("*.tmp"))


def test_tampered_or_unknown_receipt_is_rejected(tmp_path: Path) -> None:
    service = ConfigService(tmp_path)
    preview = service.preview(DEFAULT_CONFIG.to_yaml())
    with pytest.raises(ValueError, match="CONFIG_RECEIPT_STALE"):
        service.apply(preview.receipt + "-tampered", idempotency_key="apply-1")


def test_receipt_is_one_success_use_but_idempotent_for_same_key(tmp_path: Path) -> None:
    service = ConfigService(tmp_path)
    preview = service.preview(DEFAULT_CONFIG.to_yaml())
    first = service.apply(preview.receipt, idempotency_key="same-key")
    second = service.apply(preview.receipt, idempotency_key="same-key")
    assert second == first
    with pytest.raises(ValueError, match="CONFIG_RECEIPT_STALE"):
        service.apply(preview.receipt, idempotency_key="different-key")


def test_stale_preview_does_not_replace_existing_file(tmp_path: Path) -> None:
    service = ConfigService(tmp_path)
    first = service.preview(DEFAULT_CONFIG.to_yaml())
    service.apply(first.receipt, idempotency_key="seed")
    stale = service.preview(_candidate_with_profile("precise"))
    config_path = tmp_path / ".rag" / ".unreal-rag.yaml"
    config_path.write_text(_candidate_with_profile("balanced"), encoding="utf-8")
    before = config_path.read_bytes()
    with pytest.raises(ValueError, match="CONFIG_RECEIPT_STALE"):
        service.apply(stale.receipt, idempotency_key="stale")
    assert config_path.read_bytes() == before


def test_second_baseline_check_preserves_external_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = ConfigService(tmp_path)
    seed = service.preview(DEFAULT_CONFIG.to_yaml())
    service.apply(seed.receipt, idempotency_key="seed")
    preview = service.preview(_candidate_with_profile("precise"))
    external = _candidate_with_profile("fast").encode()
    original_digest = service._current_digest
    calls = 0

    def mutate_before_second_check() -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            service.config_path.write_bytes(external)
        return original_digest()

    monkeypatch.setattr(service, "_current_digest", mutate_before_second_check)
    with pytest.raises(ValueError, match="CONFIG_RECEIPT_STALE"):
        service.apply(preview.receipt, idempotency_key="stale")
    assert service.config_path.read_bytes() == external


def test_apply_reread_failure_preserves_previous_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = ConfigService(tmp_path)
    seed = service.preview(DEFAULT_CONFIG.to_yaml())
    service.apply(seed.receipt, idempotency_key="seed")
    before = (tmp_path / ".rag" / ".unreal-rag.yaml").read_bytes()
    preview = service.preview(_candidate_with_profile("precise"))
    monkeypatch.setattr(service, "_verify_written_file", lambda *_: (_ for _ in ()).throw(ValueError("verify")))
    with pytest.raises(ValueError, match="verify"):
        service.apply(preview.receipt, idempotency_key="fail")
    assert (tmp_path / ".rag" / ".unreal-rag.yaml").read_bytes() == before
    assert service.read().file_sha256 is not None


def test_config_symlink_is_rejected_without_touching_target(tmp_path: Path) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_text(DEFAULT_CONFIG.to_yaml(), encoding="utf-8")
    config_path = tmp_path / "project" / ".rag" / ".unreal-rag.yaml"
    config_path.parent.mkdir(parents=True)
    try:
        config_path.symlink_to(outside)
    except OSError:
        pytest.skip("symlink creation is unavailable")

    service = ConfigService(tmp_path / "project")
    with pytest.raises(ValueError, match="PROJECT_CONFIG_INVALID"):
        service.read()
    assert outside.read_text(encoding="utf-8") == DEFAULT_CONFIG.to_yaml()


def test_concurrent_services_cannot_both_apply_same_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = ConfigService(tmp_path)
    second = ConfigService(tmp_path)
    first_preview = first.preview(_candidate_with_profile("precise"))
    second_preview = second.preview(_candidate_with_profile("fast"))
    real_replace = __import__("os").replace

    def slow_replace(source: str | Path, destination: str | Path) -> None:
        time.sleep(0.05)
        real_replace(source, destination)

    monkeypatch.setattr("unreal_rag.config.service.os.replace", slow_replace)

    def apply(service: ConfigService, receipt: str, key: str) -> str:
        try:
            service.apply(receipt, idempotency_key=key)
        except ValueError as exc:
            return str(exc)
        return "ok"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda args: apply(*args),
                ((first, first_preview.receipt, "first"), (second, second_preview.receipt, "second")),
            )
        )
    assert sorted(results) == ["CONFIG_RECEIPT_STALE", "ok"]


def test_apply_reports_explicit_durability_level(tmp_path: Path) -> None:
    service = ConfigService(tmp_path)
    preview = service.preview(DEFAULT_CONFIG.to_yaml())
    result = service.apply(preview.receipt, idempotency_key="apply")
    assert result.durability_level == "file_fsync_atomic_replace"
