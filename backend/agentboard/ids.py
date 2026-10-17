"""Identifiers: ULIDs for public ids, deterministic UUIDs for idempotent Qdrant upserts, token helpers."""

from __future__ import annotations

import hashlib
import os
import secrets
import time
import uuid

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_NAMESPACE = uuid.UUID("6f1c2b0e-5d3a-4c7e-9a51-a9e8b1d7c001")


def ulid(ts_ms: int | None = None) -> str:
    """26-char Crockford base32 ULID: 48-bit millisecond time + 80 random bits. Sorts by creation time."""
    t = int(time.time() * 1000) if ts_ms is None else ts_ms
    n = (t << 80) | int.from_bytes(os.urandom(10), "big")
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[n & 31])
        n >>= 5
    return "".join(reversed(chars))


def point_id(*parts: object) -> str:
    """Deterministic point id: the same logical item always maps to the same Qdrant point (idempotent upsert)."""
    return str(uuid.uuid5(_NAMESPACE, "|".join(str(p) for p in parts)))


def new_agent_token() -> str:
    return "ab_" + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def content_hash(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).lower().encode()).hexdigest()[:32]
