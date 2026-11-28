# Generated-type fixture authority used by the cross-language contract test.
from __future__ import annotations

from typing import Literal, TypedDict


class CrossLanguagePayload(TypedDict):
    profile: Literal["claim_support"]
    claim_key: str
    digest: str


class CrossLanguageFixture(TypedDict):
    schema_version: Literal[1]
    published_at: str
    payload: CrossLanguagePayload
