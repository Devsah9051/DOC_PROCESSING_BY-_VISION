from __future__ import annotations

from app.hash import block_hash, clean_hash, norm_hash, original_sha256, state_hash
from app.seal import seal_fields


def test_block_hash_deterministic():
    h1 = block_hash({"block_id": "b1", "page": 1, "bbox": [0, 0, 100, 20], "verdict": "CORROBORATED"})
    h2 = block_hash({"block_id": "b1", "page": 1, "bbox": [0, 0, 100, 20], "verdict": "CORROBORATED"})
    assert h1 == h2
    assert len(h1) == 64


def test_clean_hash_chain():
    b1 = block_hash({"block_id": "b1", "page": 1, "bbox": [0, 0, 100, 20], "verdict": "CORROBORATED"})
    b2 = block_hash({"block_id": "b2", "page": 1, "bbox": [100, 0, 200, 20], "verdict": "OCR_ONLY"})
    clean = clean_hash([b1, b2])
    assert len(clean) == 64
    assert clean not in (b1, b2)


def test_clean_hash_empty():
    assert len(clean_hash([])) == 64


def test_original_sha256():
    assert len(original_sha256(b"hello world")) == 64


def test_norm_hash_deterministic():
    assert norm_hash({"a": 1, "b": 2}) == norm_hash({"b": 2, "a": 1})


def test_state_hash():
    assert len(state_hash({"risk_tier": "CLEAN"})) == 64


def test_seal_fields():
    sig = seal_fields("report_hash", "fs_hash", {"v": "1.0"})
    assert sig is not None
    assert len(sig) > 0