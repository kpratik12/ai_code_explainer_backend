# 0002. One history entry per session, code, language and model

- Status: Accepted
- Date: 2026-12-02
- Amends: [0001](0001-backend-v1-architecture.md), decision 3

## Context

ADR 0001 stored a new snippet and explanation row for every explain request, including cache hits. Users who explained the same code with the same model several times saw duplicate entries in their history.

## Decision

Each snippet stores a `request_key`: `sha256(normalized_code|language|requested_model|prompt_version)`. It is built by `cache/keys.py`, and migration 0002 adds it with an index on `(session_id, request_key)`. When a request carries `X-Session-Id`:

1. If the session already has an entry with that key, its status is `ok` and no fallback answered it, that entry is returned with `meta.cached: true`. It moves to the top of history, and no LLM call is made.
2. Otherwise, for example when the entry is degraded, low-confidence or answered by a fallback, the explanation is generated again and that same entry is updated in place. Its ID and `/e/:id` URL stay the same.
3. The lookup is repeated under the write lock, so concurrent identical requests share one entry.

A different model, language or code (ignoring trailing whitespace) still gets its own entry. Requests without a session are not deduplicated. The cross-session cache from ADR 0001 is unchanged.

## Consequences

- History shows each request once; re-running it refreshes or reuses that entry.
- Re-running a degraded or low-confidence result replaces the stored answer instead of keeping both.
- Rows created before migration 0002 have a NULL `request_key` and are never matched, so duplicates that already exist stay until retention removes them.
- No API fields changed. `POST /explanations` may now return an existing ID.
