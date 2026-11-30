from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from unreal_rag.index.preview import (
    CandidateIsolation,
    PreviewContext,
    PreviewStaleError,
    create_preview_receipt,
    validate_preview_receipt,
    validate_preview_stage,
)


def context() -> PreviewContext:
    digest = "a" * 64
    baseline_digest = "c" * 64
    return PreviewContext(
        project_identity="project-1",
        root_file_id="root-1",
        config_sha256=digest,
        inventory_sha256="b" * 64,
        raw_engine_identity="5.8-custom",
        contract_ids=("chunk-v1", "retrieval-v1"),
        mode="rebuild",
        scope="text",
        baseline_generation="generation-1",
        baseline_manifest_sha256=baseline_digest,
        owner_epoch=7,
        capability_sha256="d" * 64,
        estimate={"documents": 10, "bytes": 2048, "disk_bytes": 4096, "tasks": 2},
        excluded={"count": 1, "reason_codes": ["binary"]},
        text={
            "participation": "rebuild",
            "source_generation": None,
            "source_manifest_sha256": None,
            "component_sha256": "e" * 64,
            "inventory_schema_version": 1,
            "contract_ids": ["chunk-v1"],
            "configured": True,
            "freshness": "fresh",
            "completeness": "complete",
            "indexed_epoch": 3,
            "observed_epoch": 3,
        },
        assets={
            "participation": "carry_forward",
            "source_generation": "generation-1",
            "source_manifest_sha256": baseline_digest,
            "component_sha256": "0" * 64,
            "inventory_schema_version": 1,
            "contract_ids": ["asset-v1"],
            "configured": True,
            "freshness": "fresh",
            "completeness": "complete",
            "indexed_epoch": 2,
            "observed_epoch": 2,
        },
    )


def test_receipt_hmac_tamper_expiry_and_context_are_fail_closed() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    receipt = create_preview_receipt(
        context(), secret=b"receipt-secret", created_at=now, expires_at=now + timedelta(minutes=5), nonce="nonce-1"
    )
    validate_preview_receipt(receipt, secret=b"receipt-secret", now=now + timedelta(minutes=1), current=context())

    with pytest.raises(PreviewStaleError, match="signature"):
        validate_preview_receipt(replace(receipt, config_sha256="9" * 64), secret=b"receipt-secret", now=now, current=context())
    with pytest.raises(PreviewStaleError, match="expired"):
        validate_preview_receipt(receipt, secret=b"receipt-secret", now=now + timedelta(minutes=6), current=context())
    with pytest.raises(PreviewStaleError, match="context"):
        validate_preview_receipt(receipt, secret=b"receipt-secret", now=now, current=replace(context(), owner_epoch=8))


def test_every_build_stage_revalidates_and_isolates_candidate() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    receipt = create_preview_receipt(
        context(), secret=b"receipt-secret", created_at=now, expires_at=now + timedelta(minutes=5), nonce="nonce-1"
    )
    isolation = CandidateIsolation()
    for stage in ("build_start", "seal", "pointer_commit"):
        with pytest.raises(PreviewStaleError) as caught:
            validate_preview_stage(
                stage,
                receipt,
                secret=b"receipt-secret",
                now=now,
                current=replace(context(), inventory_sha256="9" * 64),
                candidate_generation="candidate-1",
                isolation=isolation,
            )
        assert caught.value.error_code == "PREVIEW_STALE"
        assert isolation.isolated("candidate-1")


def test_receipt_rejects_invalid_lifetime_and_weak_secret() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError):
        create_preview_receipt(context(), secret=b"short", created_at=now, expires_at=now, nonce="n")


def test_signed_receipt_must_be_self_consistent_and_reject_naive_now() -> None:
    import hashlib
    import hmac

    from unreal_rag.contracts.canonical import canonical_json_bytes

    now = datetime(2026, 1, 1, tzinfo=UTC)
    receipt = create_preview_receipt(
        context(), secret=b"receipt-secret", created_at=now, expires_at=now + timedelta(minutes=5), nonce="nonce-1"
    )
    inconsistent = replace(receipt, config_sha256="9" * 64, signature="")
    inconsistent = replace(
        inconsistent,
        signature=hmac.new(b"receipt-secret", canonical_json_bytes(inconsistent._unsigned()), hashlib.sha256).hexdigest(),
    )
    with pytest.raises(PreviewStaleError, match="self-consistency"):
        validate_preview_receipt(inconsistent, secret=b"receipt-secret", now=now, current=context())
    with pytest.raises(PreviewStaleError, match="timestamp"):
        validate_preview_receipt(receipt, secret=b"receipt-secret", now=datetime(2026, 1, 1), current=context())


def test_receipt_mapping_conforms_to_machine_schema() -> None:
    import json

    now = datetime(2026, 1, 1, tzinfo=UTC)
    receipt = create_preview_receipt(
        context(), secret=b"receipt-secret", created_at=now, expires_at=now + timedelta(minutes=5), nonce="nonce-1"
    )
    schema = json.loads((Path(__file__).parents[2] / "contracts" / "preview-receipt.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    assert list(validator.iter_errors(receipt.to_mapping())) == []
    for field in ("created_at", "expires_at"):
        for invalid in (
            "2026-01-01T01:00:00+01:00",
            "2026-01-01t00:00:00z",
            "20260101T000000Z",
            "2026-01-01T00:00:60Z",
        ):
            mapping = receipt.to_mapping()
            mapping[field] = invalid
            assert list(validator.iter_errors(mapping)), (field, invalid)



def test_signed_receipt_rejects_invalid_created_or_expiry_timestamp_with_receipt_id() -> None:
    import hashlib
    import hmac

    from unreal_rag.contracts.canonical import canonical_json_bytes

    now = datetime(2026, 1, 1, tzinfo=UTC)
    receipt = create_preview_receipt(
        context(), secret=b"receipt-secret", created_at=now, expires_at=now + timedelta(minutes=5), nonce="nonce-1"
    )
    invalid_created = replace(receipt, created_at="not-a-date", signature="")
    invalid_created = replace(
        invalid_created,
        signature=hmac.new(
            b"receipt-secret", canonical_json_bytes(invalid_created._unsigned()), hashlib.sha256
        ).hexdigest(),
    )
    invalid_expiry = replace(receipt, expires_at="not-a-date", signature="")
    invalid_expiry = replace(
        invalid_expiry,
        signature=hmac.new(
            b"receipt-secret", canonical_json_bytes(invalid_expiry._unsigned()), hashlib.sha256
        ).hexdigest(),
    )
    invalid_basic = replace(receipt, created_at="20260101T000000+00:00", signature="")
    invalid_basic = replace(
        invalid_basic,
        signature=hmac.new(
            b"receipt-secret", canonical_json_bytes(invalid_basic._unsigned()), hashlib.sha256
        ).hexdigest(),
    )
    for invalid in (invalid_created, invalid_expiry, invalid_basic):
        with pytest.raises(PreviewStaleError) as caught:
            validate_preview_receipt(invalid, secret=b"receipt-secret", now=now, current=context())
        assert caught.value.receipt_id == receipt.receipt_id
        assert caught.value.reason == "invalid timestamp"


def test_context_rejects_invalid_baseline_and_layer_provenance() -> None:
    with pytest.raises(ValueError, match="baseline"):
        replace(context(), baseline_generation=None)
    with pytest.raises(ValueError, match="carry_forward"):
        replace(context(), assets={**dict(context().assets), "source_generation": None, "source_manifest_sha256": None})
    with pytest.raises(ValueError, match="disabled|canonical_empty"):
        replace(context(), assets={**dict(context().assets), "configured": False})
    with pytest.raises(ValueError, match="rebuild"):
        replace(
            context(),
            text={**dict(context().text), "source_generation": "generation-1", "source_manifest_sha256": "f" * 64},
        )
