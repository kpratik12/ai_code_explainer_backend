from app.cache.keys import build_cache_key, normalize_code
from app.cache.memory import MAX_ENTRIES, MemoryCache

KEY_FIELDS = {"language": "python", "model": "test/model-a", "prompt_version": "explain.v1"}


def test_normalize_code_strips_trailing_whitespace_and_blank_lines_only() -> None:
    assert normalize_code("\n\nx = 1   \r\ny = 2\n\n\n") == "\n\nx = 1\ny = 2"


def test_cache_key_ignores_trailing_whitespace_and_line_endings() -> None:
    first = build_cache_key(code="x = 1\n", **KEY_FIELDS)
    second = build_cache_key(code="x = 1  \r\n\r\n", **KEY_FIELDS)

    assert first == second
    assert len(first) == 64


def test_cache_key_changes_with_model_language_prompt_and_leading_lines() -> None:
    base = build_cache_key(code="x = 1", **KEY_FIELDS)

    assert base != build_cache_key(code="x = 1", **{**KEY_FIELDS, "model": "test/model-b"})
    assert base != build_cache_key(code="x = 1", **{**KEY_FIELDS, "language": "javascript"})
    assert base != build_cache_key(code="x = 1", **{**KEY_FIELDS, "prompt_version": "explain.v2"})
    assert base != build_cache_key(code="\nx = 1", **KEY_FIELDS)


def test_memory_cache_expires_entries_after_ttl() -> None:
    now = [0.0]
    cache = MemoryCache[str](ttl_seconds=10, timer=lambda: now[0])

    cache.set("k", "v")
    fresh = cache.get("k")
    now[0] = 11.0

    assert fresh == "v"
    assert cache.get("k") is None


def test_memory_cache_is_bounded() -> None:
    cache = MemoryCache[int](ttl_seconds=60)

    for index in range(MAX_ENTRIES + 5):
        cache.set(str(index), index)

    assert len(cache) == MAX_ENTRIES
    assert cache.get("0") is None
