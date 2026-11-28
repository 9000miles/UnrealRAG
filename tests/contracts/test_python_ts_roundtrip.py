from __future__ import annotations

import json
from pathlib import Path

from unreal_rag.contracts.canonical import sha256_hex

ROOT = Path(__file__).parents[2]


def test_python_and_typescript_share_the_same_canonical_fixture() -> None:
    fixture = json.loads((ROOT / "tests/fixtures/contracts/python-ts-roundtrip.json").read_text(encoding="utf-8"))
    assert sha256_hex(fixture["value"]) == fixture["canonical_sha256"]
