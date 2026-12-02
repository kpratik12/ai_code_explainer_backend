"""Prefixed ULID public identifiers (`snp_…`, `exp_…`, `fbk_…`).

Kept in-house (a ULID is 48 bits of milliseconds + 80 random bits, Crockford base32) to avoid
a dependency for a dozen lines of code.
"""

import secrets
from datetime import datetime
from typing import Literal

IdPrefix = Literal["snp", "exp", "fbk"]

_CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ULID_LENGTH = 26
_RANDOM_BITS = 80
_TIMESTAMP_BITS = 48
_BITS_PER_CHAR = 5
_CHAR_MASK = 0b11111
_MS_PER_SECOND = 1000


def new_ulid(now: datetime) -> str:
    """Return a 26-character ULID for the given (timezone-aware) instant."""
    timestamp_ms = int(now.timestamp() * _MS_PER_SECOND) & ((1 << _TIMESTAMP_BITS) - 1)
    value = (timestamp_ms << _RANDOM_BITS) | secrets.randbits(_RANDOM_BITS)
    chars = [
        _CROCKFORD_ALPHABET[(value >> (_BITS_PER_CHAR * index)) & _CHAR_MASK]
        for index in reversed(range(_ULID_LENGTH))
    ]
    return "".join(chars)


def new_id(prefix: IdPrefix, now: datetime) -> str:
    """Return a public ID such as `exp_01J9Z…`."""
    return f"{prefix}_{new_ulid(now)}"
