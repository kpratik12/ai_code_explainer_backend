# 0001. Backend v1 architecture choices

- Status: Accepted
- Date: 2026-12-02

## Context

The v1 backend explains Python/JavaScript snippets with a Groq-hosted LLM and must ground every sentence in AST segments. AGENTS.md fixes the stack: one FastAPI process, SQLite (WAL) as the only datastore, Groq only, no Redis. Building v1 raised five decisions those rules do not settle.

## Decision

1. **Length-preserving redaction.** Secrets are masked with `REDACTED***…` of the same length, keeping every line break. Analysis, storage, logging and the LLM all see redacted code only. AST ranges computed on it still match the code in the user's editor.
2. **Degrade instead of fail.** Any LLM problem (no key, every model unavailable, upstream error, output still invalid after one repair call) returns `200` with `status: "degraded"` and the AST analysis. Output that is valid JSON but fails grounding after the repair call is sanitised (invalid anchors dropped) and returned as `low_confidence`.
3. **Two-level cache keyed by answering model.** Level 1 is an in-process TTL LRU. Level 2 is the unique `explanations.cache_key` column. Only `ok` answers become cache entries. A cache hit still stores a new snippet and explanation row (with `cache_key` NULL), so per-session history stays complete.
4. **Global rate limit via `shared_limit`.** slowapi 0.1.10's `SlowAPIMiddleware` cannot resolve route handlers inside FastAPI 0.165's `_IncludedRouter`, so its default limits never apply. Every API route instead carries `@limiter.shared_limit(global_limit, scope="global")`, plus its own per-route limit. Storage stays `memory://`.
5. **Feature flags on the server.** `FEATURE_HISTORY` gates the history list and `FEATURE_FEEDBACK` gates feedback. While a flag is off, the endpoint returns 404. Fetching a single result by ID stays available because the core flow needs it.

## Consequences

- Masked secrets reveal their length. Accepted: the value never leaves the process.
- Because of the length-preserving masks, `redaction_count` and the response's `meta.redactions` are the only signal that redaction happened.
- Rate-limit counters, the circuit breaker and the level-1 cache are per process. Scaling beyond one process needs a shared store and a new ADR.
- If slowapi or FastAPI fixes route discovery, the middleware can come back. The `shared_limit` decorators would then be removed.
