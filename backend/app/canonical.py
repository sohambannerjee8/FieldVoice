"""Canonical JSON and hashing. Order-independent, change-sensitive."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
from typing import Any


def _norm(v: Any) -> Any:
    if isinstance(v, dict):
        return {str(k): _norm(v[k]) for k in sorted(v, key=str)}
    if isinstance(v, (list, tuple)):
        return [_norm(x) for x in v]
    if isinstance(v, (set, frozenset)):
        return sorted(_norm(x) for x in v)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, str):
        return " ".join(v.split())
    if isinstance(v, bool) or v is None or isinstance(v, int):
        return v
    if isinstance(v, float):
        if v.is_integer():
            return int(v)
        return repr(v)
    if hasattr(v, "value"):
        return v.value
    raise TypeError(f"not canonicalizable: {type(v).__name__}")


def canonical_json(obj: Any) -> str:
    return json.dumps(_norm(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def canonical_hash(obj: Any) -> str:
    return sha256_hex(canonical_json(obj))


_B32HEX = "0123456789abcdefghijklmnopqrstuv"


def base32hex_id(seed: str, length: int = 40) -> str:
    """Deterministic Calendar-compatible event ID (chars 0-9a-v, 5..1024 long)."""
    if not 5 <= length <= 1024:
        raise ValueError("length must be 5..1024")
    digest = hashlib.sha256(seed.encode("utf-8")).digest() + hashlib.sha256(b"x" + seed.encode()).digest()
    std = base64.b32encode(digest).decode("ascii").rstrip("=")
    table = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", _B32HEX)
    out = std.translate(table)
    while len(out) < length:
        out += out
    return out[:length]
