"""Cache key builder — the only place cache keys are made."""

import hashlib

KEY_SEPARATOR = "|"


def normalize_code(code: str) -> str:
    """Normalize line endings, trailing whitespace and trailing blank lines.

    Leading lines are kept so line numbers (and therefore segment ranges) stay identical.
    """
    lines = code.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    stripped = [line.rstrip() for line in lines]
    while stripped and not stripped[-1]:
        stripped.pop()
    return "\n".join(stripped)


def build_cache_key(*, code: str, language: str, model: str, prompt_version: str) -> str:
    """`sha256(normalized_code|language|model|prompt_version)` as hex."""
    material = KEY_SEPARATOR.join([normalize_code(code), language, model, prompt_version])
    return hashlib.sha256(material.encode("utf-8", "replace")).hexdigest()
