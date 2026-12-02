# 0003. Optimize suggestions: validated, cached in memory, not stored

- Status: Accepted
- Date: 2026-12-02

## Context

The frontend needs a diff view comparing a user's code with an AI-optimized version. We cannot verify that a rewrite keeps the same behaviour: the code must never be executed, so tests cannot be run against it. We still need to keep the model from returning broken or invented code. A suggestion is also cheap to regenerate, and it belongs to an explanation that is already stored.

## Decision

Add `POST /api/v1/explanations/{id}/optimize`, behind `FEATURE_OPTIMIZE_DIFF`, which is off by default.

1. It works only on the stored, already-redacted code of an existing explanation. It does not accept new code.
2. It uses its own versioned prompt (`optimize.v1`) and the strict `code_optimization` schema. The model, fallback, retry and circuit-breaker rules are the same as for explain.
3. `validate_optimization` checks the answer before it is returned. It must match the schema and stay within the input size limits. It must parse in the same language with no syntax errors. It must still define every function and class name from the original. The listed changes may only mention identifiers from either version, must not mention line numbers, and must be empty exactly when the code is unchanged. The code is parsed into an AST only, never run.
4. If validation fails, one repair call is made. If that also fails, the response is `200` with `status: "degraded"` and no code. Unlike explanations, a suggestion that fails validation is never shown, not even with low confidence.
5. Suggestions are not written to SQLite. Validated, non-low-confidence answers go into the in-process TTL cache only. The key comes from `cache/keys.py` and includes the optimize prompt version.

## Consequences

- No migration, and history is unchanged. A restart clears cached suggestions, so they are regenerated on demand.
- Behaviour preservation is not proven. The API says so, and the UI must label the code "AI suggestion — not verified".
- Optimize calls count against the explain rate limit, because they cost the same kind of LLM call.
- Code is returned whole, so a long snippet can exceed a model's `max_output_tokens`. The truncated JSON fails validation and the response is degraded.
- An eval for `optimize.v1` must run before the flag is turned on in production. The current eval suite scores explanations only.
