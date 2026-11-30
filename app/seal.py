from __future__ import annotations

import base64
import json
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from app.db import seal_key


def _private_key() -> Ed25519PrivateKey:
    raw = base64.b64decode(seal_key())
    return Ed25519PrivateKey.from_private_bytes(raw)


def sign(payload: bytes) -> str:
    """Return base64 Ed25519 signature of payload."""
    sk = _private_key()
    sig = sk.sign(payload)
    return base64.b64encode(sig).decode("ascii")


def verify(payload: bytes, signature_b64: str, public_key_b64: str) -> bool:
    try:
        pk = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
        pk.verify(base64.b64decode(signature_b64), payload)
        return True
    except Exception:
        return False


def signer_public_key_b64() -> str:
    """Base64 Ed25519 public key derived from the configured SEAL_KEY."""
    from cryptography.hazmat.primitives import serialization
    pk = _private_key().public_key()
    raw = pk.public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii")


def public_key_b64() -> str:
    """Verification key (ADR-039 P2-10): SEAL_PUBLIC_KEY (base64) when set -
    independent of the private key - else derived from SEAL_KEY."""
    import os
    env = (os.environ.get("SEAL_PUBLIC_KEY") or "").strip()
    return env or signer_public_key_b64()


def key_id_for(public_key_b64_value: str) -> str:
    """key_id = first 16 hex of sha256(raw public key bytes)."""
    import hashlib
    return hashlib.sha256(base64.b64decode(public_key_b64_value)).hexdigest()[:16]


def signer_key_id() -> str:
    """Key id of the key that signs new outputs."""
    return key_id_for(signer_public_key_b64())


# Outputs sealed by pipeline_version >= 1.2.0 carry the key id in the signed
# payload; older rows were signed without it and keep verifying that way.
KEY_ID_SINCE = (1, 2, 0)


def _version_tuple(v) -> tuple:
    parts = []
    for p in str(v or "0").split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple((parts + [0, 0, 0])[:3])


def seals_since(versions: dict, since: tuple) -> bool:
    return _version_tuple((versions or {}).get("pipeline_version")) >= tuple(since)


def seals_key_id(versions: dict) -> bool:
    return _version_tuple((versions or {}).get("pipeline_version")) >= KEY_ID_SINCE


def seal_payload(stage5_root: str, file_state_hash: str, versions: dict, key_id: str | None = None) -> bytes:
    """Canonical JSON object that the seal signs (Section 4.2).

    key_id is included only when given (pipeline_version >= 1.2.0)."""
    obj = {"stage5_root": stage5_root, "file_state_hash": file_state_hash, "versions": versions}
    if key_id:
        obj["key_id"] = key_id
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def seal_fields(stage5_root: str, file_state_hash: str, versions: dict) -> str:
    """Sign a deterministic canonical string over stage5_root + file_state_hash
    + versions (+ key_id for pipeline_version >= 1.2.0), recording the key id
    for rotation (Section 4.2)."""
    key_id = signer_key_id() if seals_key_id(versions) else None
    return sign(seal_payload(stage5_root, file_state_hash, versions, key_id))
