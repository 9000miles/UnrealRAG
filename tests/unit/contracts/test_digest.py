"""T1-03：SHA-256 摘要。"""

import hashlib

from unreal_rag.contracts import canonical, digest

ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_sha256_hex_of_bytes():
    # 已知向量（FIPS 180-2），小写 hex
    assert digest.sha256_hex(b"abc") == ABC
    assert digest.sha256_hex(b"abc") == digest.sha256_hex(b"abc").lower()
    assert len(digest.sha256_hex(b"abc")) == 64
    assert digest.sha256_hex(b"") == EMPTY
    assert digest.sha256_hex(bytearray(b"abc")) == ABC
    assert digest.sha256_hex(memoryview(b"abc")) == ABC

    # canonical_sha256(obj) = 规范 JSON 字节的摘要；键序无关
    obj = {"b": 1, "a": "é"}
    assert digest.canonical_sha256(obj) == hashlib.sha256(b'{"a":"\xc3\xa9","b":1}').hexdigest()
    assert digest.canonical_sha256(obj) == digest.sha256_hex(canonical.canonical_bytes(obj))
    assert digest.canonical_sha256({"a": 1, "b": 2}) == digest.canonical_sha256({"b": 2, "a": 1})
    assert digest.canonical_sha256({"a": 1}) != digest.canonical_sha256({"a": 2})
