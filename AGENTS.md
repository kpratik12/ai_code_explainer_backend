# AGENTS.md — Code Explainer backend (rules for AI coding agents)

This repository is the **backend** (FastAPI) of Code Explainer. The frontend is a separate repository (`frontend`). For a local full-stack run, clone both side by side (`<dir>/backend`, `<dir>/frontend`).

These rules are binding for every task in this repository. Part A holds the project-wide rules shared with the frontend repo; Part B holds the backend rules. If two rules conflict, Part A wins.

# Part A — Project rules (shared by the backend and frontend repos)

## A0. Project in one paragraph

Code Explainer is a web app. A user pastes a Python or JavaScript snippet and gets a 2–4 sentence plain-English explanation. Each sentence is linked to highlighted code ranges. The backend (FastAPI) parses the code into an AST, sends AST facts plus the code to an LLM, and **validates the LLM output against the AST** before returning it. The frontend (React + Monaco) shows the code, highlights and explanation, plus history and an optional diff view of an AI-optimized version.

Stack: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 async, SQLite (WAL) via aiosqlite, Alembic, tree-sitter | React 18, TypeScript strict, Vite, TanStack Query, Monaco, Tailwind | Docker Compose, GitHub Actions.

Datastore: **SQLite only**, as one file on a persistent volume. There is no Redis and no database server. The backend runs as a single process.

LLM: **Groq API only**, through the official `groq` Python SDK. Users pick the model in the UI from an allowlist defined in `config/models.yaml` and served by `GET /api/v1/models`. Default model: `openai/gpt-oss-120b`.

## A1. Hard constraints — NEVER violate, no exceptions

1. NEVER execute user-submitted code. No `eval`, `exec`, `compile` (other than `ast.parse`), `subprocess`, `pickle`, `new Function`, `vm`, or a shell on user input.
2. NEVER return LLM output to the client without running it through `app/llm/validator.py`.
3. NEVER let the LLM produce line numbers or ranges. Ranges come only from the AST (`segment_id` → range).
4. NEVER log, persist or send to a third party user code that has not passed secret redaction (`app/core/security.py`).
5. NEVER log user code, prompts, completions, secrets or tokens.
6. NEVER hard-code secrets, API keys, model IDs, URLs or limits. Read them from config.
7. NEVER import an LLM vendor SDK outside `app/llm/adapters/`.
8. NEVER hand-edit `openapi.json`. Regenerate it with the OpenAPI export; the frontend generates its types from it.
9. NEVER use `dangerouslySetInnerHTML` or render LLM output as HTML.
10. NEVER disable, skip or weaken a test, lint rule or type check to make a task pass (`# type: ignore`, `# noqa`, `@ts-ignore`, `eslint-disable`, `.skip`, lowering coverage thresholds).
11. NEVER add, remove or upgrade a dependency unless the task explicitly asks for it. NEVER add Redis, Postgres, or any other datastore or broker.
12. NEVER modify generated files by hand: `openapi.json`, lockfiles, or Alembic migrations that are already merged.
13. NEVER commit, push, force-push, rewrite git history or change branch protection unless the user explicitly asks.
14. NEVER create files outside the structure in §A4 and the Part B directory map without a stated reason.
15. NEVER call a real LLM provider in tests. Use `FakeProvider` with recorded responses.
16. NEVER accept, forward or store a model ID from a client unless it is an enabled entry in `config/models.yaml`. NEVER hard-code model IDs in frontend or backend code. They come from the registry or config.
17. NEVER add a non-Groq LLM provider.

## A2. Stop and ask the user before you

- Change a public API contract (rename or remove a field or endpoint, change a status code).
- Write a database migration that drops or renames a column or table, or rewrites data.
- Change the SQLite PRAGMAs, the write-lock design, or the single-process deployment model.
- Change a prompt file, add, enable or remove a model in `models.yaml`, change the default model or fallback order, or change validator rules. These need an eval run.
- Touch auth, secret redaction, rate limiting, CORS, CSP or the sandbox.
- Add a new external service, provider, or dependency.
- Find that the task contradicts these rules or the existing architecture.
- Need to delete more than a few lines of code you did not write in this task.

When you ask, state the question, the options, and your recommendation in under 6 lines.

## A3. Workflow for every task

Follow these steps in order. Do not skip any.

1. **Read the rules.** Read this whole file (Part A and Part B).
2. **Locate the code.** Search the codebase for existing implementations, helpers, and patterns before writing new ones. Reuse first.
3. **Plan.** For changes touching more than 2 files, write a short plan: files to change, what changes, which tests prove it. Keep it under 10 lines.
4. **Write tests first** when fixing a bug (reproduce it with a failing test), and alongside new code for features.
5. **Implement the smallest diff that solves the task.** No drive-by refactors, renames or formatting changes in unrelated code.
6. **Run the checks** (§A5). Fix every failure you introduced.
7. **Self-review the diff** against the checklist in §A7.
8. **Report** using the format in §A8.

If a check fails for a reason unrelated to your change, do not fix it silently. Mention it in the report.

## A4. Repository map

```
backend/                   # this repository
├── AGENTS.md              # this file (CLAUDE.md points here)
├── app/                   # FastAPI service (Part B §1)
├── config/models.yaml     # Groq model allowlist
├── tests/                 # unit / integration / contract
├── evals/                 # LLM eval cases, runner and reports
├── docs/adr/              # Architecture Decision Records: NNNN-kebab-title.md
├── deploy/                # AWS: terraform/, docker-compose.prod.yml, Caddyfile.*, deploy.sh
├── data/                  # local SQLite volume (git-ignored)
├── openapi.json           # exported API contract (the frontend repo syncs a copy)
├── docker-compose.yml     # local run: api only (./data volume)
├── .env.example           # every backend env var, placeholder values only
└── .github/workflows/     # CI
```

Data flow (do not bypass any step):
`client → API route → preprocess (limits, language, redaction) → AST analysis → cache → prompt builder → LLM provider → validator → persist → response`

## A5. Commands

Run commands from the repository root. Use these exact commands, and do not invent alternatives.

| Purpose | Command |
| --- | --- |
| Install | `uv sync` |
| Format | `uv run ruff format .` |
| Lint | `uv run ruff check .` |
| Types | `uv run mypy app` |
| Unit tests | `uv run pytest tests/unit -q` |
| All tests | `uv run pytest -q` |
| Build | `docker build -t ce-api .` |
| Codegen | `uv run python -m app.scripts.export_openapi` |
| Run locally | `docker compose up --build` |

**Minimum checks before reporting done:** format, lint, types and unit tests. If you changed an API schema, also run the OpenAPI export and commit `openapi.json`; the frontend repo then runs `pnpm api:sync && pnpm api:generate`.

## A6. Universal coding rules

- Match the style of the surrounding code. Consistency beats personal preference.
- Name things by intent: `segment_id`, `explanationStatus`. Do not use `data`, `tmp`, `obj`, `res2` or `x`.
- Keep functions short (aim for under 40 lines) and single-purpose. Extract helpers instead of nesting deeper than 3 levels.
- No magic numbers. Use a named constant or a config value.
- No commented-out code. No `print`/`console.log` debugging left behind.
- A `TODO` must reference an issue: `TODO(#123): reason`. Do not leave open TODOs for work in your own task.
- Handle expected errors explicitly. Never swallow an exception or a rejected promise silently.
- Comments explain *why*, not *what*. Public functions get a docstring or TSDoc.
- Prefer pure functions. Keep side effects (I/O, network, storage) at the edges.
- Every new behaviour needs a test. Every bug fix needs a regression test.
- Update `.env.example`, the README and docs when you add config or change behaviour.
- Record a significant architectural decision as an ADR in `docs/adr/`, using the next number and the format Context / Decision / Consequences.

### Configuration and flags

- All config comes from environment variables, validated at startup by `Settings` (`app/core/config.py`).
- Every new env var goes in `.env.example` with a placeholder and a one-line comment.
- New user-facing features ship behind a `FEATURE_*` flag that defaults to off.

### LLM rules (all code paths)

- Prompts live in versioned files (`app/llm/prompts/<name>.v<N>.md`). To change a prompt, create a new version file and update the config. Never edit an existing version.
- Use Groq structured outputs only: `response_format={"type": "json_schema", "json_schema": {"name": ..., "strict": True, "schema": ...}}`. Never parse free text with regex. Do not combine structured outputs with streaming or tool calls, because Groq doesn't support that.
- `temperature ≤ 0.2`, explicit `max_tokens`, explicit timeout on every call.
- Model IDs, labels, default and fallback order live only in `config/models.yaml`. The frontend gets them only from `GET /api/v1/models`.
- Every response reports `meta.model` (the model that answered), `meta.requested_model` and `meta.fallback_used`. The UI must show the model that answered.

## A7. Self-review checklist (run before reporting)

- [ ] No hard constraint in §A1 is violated.
- [ ] The diff contains only changes needed for the task.
- [ ] Tests were added or updated and pass. No test was skipped or weakened.
- [ ] Format, lint, types and tests are clean.
- [ ] No secrets, user code, or debug output in code or logs.
- [ ] Errors are handled and user-facing messages are safe.
- [ ] Config, `.env.example`, docs and generated API client are updated if affected.
- [ ] New user-facing behaviour is behind a feature flag.

## A8. Completion report format

End every task with exactly this structure:

```
## Summary
<1–3 sentences: what changed and why>

## Files changed
- path/to/file.py — <what changed>

## Verification
- <command> → <pass/fail + key numbers>

## Notes
<risks, follow-ups, pre-existing failures, assumptions made; "None" if none>
```

Do not claim a check passed unless you ran it in this task and saw it pass.

# Part B — Backend rules

Stack: Python 3.12 · FastAPI · Pydantic v2 · SQLAlchemy 2 async (SQLModel) + aiosqlite · SQLite 3 (WAL mode) · Alembic · cachetools · tree-sitter · `groq` SDK (AsyncGroq) · structlog · pytest · uv.

**LLM: Groq only.** Users choose the model per request from the allowlist in `config/models.yaml`.

**No Redis and no external database server.** SQLite is the only datastore. It holds history, results and the persistent result cache in one file on a persistent volume. The service runs as **one process** (one Uvicorn worker; async handles concurrency). Do not add Redis, Postgres, or any other datastore without asking the user.

## 1. Directory map — put code exactly here

```
app/
├── main.py                     # create_app(): middleware, routers, lifespan. No business logic.
├── api/v1/
│   ├── routes/<resource>.py    # HTTP only: parse → call ONE service → return schema
│   ├── schemas/<resource>.py   # request/response Pydantic models (API contract)
│   └── deps.py                 # Depends() providers: settings, db session, services, rate limiter
├── core/
│   ├── config.py               # Settings(BaseSettings) — the ONLY place env vars are read
│   ├── errors.py               # AppError hierarchy + problem+json handlers
│   ├── logging.py              # structlog config + trace_id middleware
│   ├── security.py             # secret redaction, input limits
│   └── rate_limit.py
├── analysis/                   # PURE. No I/O, no DB, no network, no logging.
│   ├── base.py                 # CodeAnalysis, Segment, SymbolTable, Analyzer protocol
│   ├── python_analyzer.py
│   ├── js_analyzer.py
│   ├── detect.py
│   └── complexity.py
├── llm/
│   ├── provider.py             # LLMProvider protocol, StructuredResult, ModelSpec
│   ├── adapters/
│   │   ├── groq.py             # GroqProvider — the ONLY module that imports `groq`
│   │   └── fake.py             # FakeProvider for tests (recorded responses)
│   ├── models.py               # ModelRegistry: loads models.yaml, availability state, fallback chain
│   ├── schemas.py              # strict JSON schemas generated from Pydantic output models
│   ├── prompts/                # <name>.v<N>.md — versioned, never edit an existing version
│   ├── prompt_builder.py
│   └── validator.py
├── services/<use_case>.py      # orchestration + transactions; depends on protocols, not adapters
├── db/
│   ├── models.py
│   ├── session.py              # engine + SQLite PRAGMAs on connect + write lock
│   ├── repositories/<aggregate>.py   # ONLY place that runs queries
│   └── migrations/versions/
├── cache/
│   ├── keys.py                 # cache key builder (the only place keys are made)
│   └── memory.py               # in-process TTL LRU (cachetools) in front of the DB lookup
└── scripts/                    # export_openapi.py, retention job, backup.py
config/
└── models.yaml                 # Groq model allowlist (see §7.1) — the ONLY place model IDs are written
evals/                  # eval cases/*.json, expected.schema.json, runner modules, reports/
docs/adr/               # Architecture Decision Records
deploy/                 # AWS: terraform/, docker-compose.prod.yml, Caddyfile.*, deploy.sh
data/                   # local SQLite volume (git-ignored, never in the image)
tests/
├── unit/                       # mirrors app/ paths: tests/unit/analysis/test_python_analyzer.py
├── integration/                # real SQLite file in tmp_path, real migrations applied
├── contract/                   # OpenAPI + tool schema contract tests
├── fixtures/                   # code snippets: python/<case>.py, javascript/<case>.js
└── recordings/                 # recorded LLM responses (JSON), synthetic code only
```

## 2. Import rules (allowed dependency direction)

```
api → services → (analysis | llm | db.repositories | cache | core)
```

- `api/` imports `services`, `schemas`, `deps`, `core.errors`. It never imports `db`, `llm.adapters` or `analysis` directly.
- `services/` never imports `fastapi`.
- `analysis/` imports only the standard library, `tree_sitter*` and `pydantic`.
- `llm/adapters/groq.py` is the only module that may import `groq`. No other LLM SDK (`openai`, `anthropic`, `google.genai`, …) may be added.
- Only `llm/models.py` reads `models.yaml`. Everything else asks `ModelRegistry`.
- `db/repositories/*` are the only modules that may call `session.execute`, `select`, `insert`, `update` or `delete`.
- `os.environ` and `os.getenv` are allowed only in `core/config.py`.
- No circular imports. If you need one, the design is wrong. Stop and restructure or ask.

## 3. Python style (enforced by ruff + mypy --strict)

- Type-annotate every function, parameter and return. No implicit `Any`. If `Any` is unavoidable, add `# reason: <why>`.
- Use modern syntax: `str | None`, `list[int]`, `StrEnum`, `Literal`, `match` where clearer.
- Pass data between layers as Pydantic models or `@dataclass(frozen=True, slots=True)`. Never pass raw `dict`.
- API request models use `model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)`.
- Docstrings in Google style on public functions and classes.
- Order imports as stdlib → third-party → `app.*` (ruff `I` handles this).
- Constants in `UPPER_SNAKE_CASE`; tunable values go in `Settings`.

## 4. Async and I/O rules

- Every DB, HTTP and LLM call is `async` and has an explicit timeout (SQLite: `busy_timeout`, see §8).
- Never call blocking I/O (`requests`, `time.sleep`, sync DB drivers) inside `async def`.
- Run CPU-heavy parsing for large snippets with `await anyio.to_thread.run_sync(fn, ...)`.
- Create shared clients (`httpx.AsyncClient`, the DB engine, the in-memory cache) in the `lifespan` in `main.py` and inject them. Never create a client per request.
- No fire-and-forget `asyncio.create_task` without storing and supervising the task.

## 5. Errors

- Raise domain errors from `core/errors.py` (`NotFoundError`, `InputTooLargeError`, `RateLimitedError`, `UpstreamLLMError`, …). Never raise `HTTPException` outside `api/`.
- Responses are RFC 9457 problem+json: `{type, title, status, detail, trace_id}`. Never include stack traces, SQL or provider error bodies.
- Catch the narrowest exception type. `except Exception` is allowed only in the global handler and the LLM adapter boundary, and must `log.exception(...)`.
- On the explain endpoint, an LLM failure returns `200` with `status: "degraded"` and the AST analysis. It does not return a 5xx.

## 6. Recipes — follow these step lists

### 6.1 Add an API endpoint
1. Add the request/response models in `api/v1/schemas/<resource>.py`.
2. Add or extend the service in `services/<use_case>.py` (business logic here).
3. Add the route in `api/v1/routes/<resource>.py` with `response_model`, `status_code`, `summary` and documented error `responses`.
4. Register the router in `main.py` if it's new.
5. Apply the rate limit dependency.
6. Tests: unit tests for the service, an API test via `httpx.AsyncClient`, and a contract test update.
7. Run `uv run python -m app.scripts.export_openapi`, then in the frontend repo run `pnpm api:sync && pnpm api:generate && pnpm typecheck`.

### 6.2 Add a segment kind or analyzer feature
1. Extend the `Segment.kind` literal in `analysis/base.py`.
2. Implement it in **both** `python_analyzer.py` and `js_analyzer.py`, or document why it is language-specific.
3. Add fixture files to `tests/fixtures/python/` and `tests/fixtures/javascript/`.
4. Add unit tests asserting the exact `kind`, `name`, `start_line` and `end_line`.
5. Keep segment IDs deterministic, assigned by source position (`seg_1`, `seg_2`, …).

### 6.3 Change a prompt
1. **Ask the user first** (§A2).
2. Copy `llm/prompts/<name>.v<N>.md` to `<name>.v<N+1>.md` and edit the copy.
3. Update the prompt version in `Settings` defaults and `.env.example`.
4. Update recordings in `tests/recordings/` with `FakeProvider` fixtures.
5. Run the eval: `uv run python -m evals.run_eval --live --prompt <name>.v<N+1>`. Report the grounding rate. It must be ≥ 90%.

### 6.4 Add, enable or remove a selectable Groq model
1. **Ask the user first.**
2. Confirm in Groq's docs that the model supports `json_schema` with `strict: true`. If it doesn't, do not add it.
3. Add an entry to `config/models.yaml` (format in §7.1) with `enabled: false`.
4. Run the eval for that model: `uv run python -m evals.run_eval --live --model <model_id> --write-score`. It may be enabled only if grounding is ≥ 90%. `--write-score` puts the score in the entry's `eval_grounding` field.
5. Set `enabled: true`, and update `fallback_order` if needed.
6. Add a `FakeProvider` recording for the model and a registry unit test.
7. No frontend change is needed. The UI reads `GET /api/v1/models`.
8. To remove a model: set `enabled: false` first (stored history keeps its model ID). Delete the entry only in a later release.

### 6.5 Database change
1. Edit `db/models.py`.
2. Generate a migration: `uv run alembic revision --autogenerate -m "<kebab-description>"`.
3. **Review the generated file by hand.** Autogenerate misses things. SQLite cannot `ALTER` most column properties, so every table change must use `with op.batch_alter_table("<table>") as batch:` (`render_as_batch=True` is set in `env.py`; keep it). Make it backward compatible (expand, then migrate, then contract).
4. Destructive changes (drop/rename) → **ask the user first.**
5. Add or update repository methods and integration tests.
6. Verify the migration on a fresh file and on a copy of a populated file: `DATABASE_URL=sqlite+aiosqlite:///./tmp/verify.db uv run alembic upgrade head`, then `uv run alembic downgrade -1` and `upgrade head` again.

## 7. LLM layer specifics (Groq)

### 7.1 Model registry (`config/models.yaml`)

```yaml
default: openai/gpt-oss-120b
fallback_order: [openai/gpt-oss-120b, openai/gpt-oss-20b]
models:
  - id: openai/gpt-oss-120b
    label: "GPT-OSS 120B · best quality"
    description: "Most accurate explanations."
    status: production        # production | preview
    enabled: true
    strict_json_schema: true  # must be true for every enabled model
    max_output_tokens: 2000
    eval_grounding: null      # set from the eval run; production deploy fails if an enabled model is null or < 0.90
  - id: openai/gpt-oss-20b
    label: "GPT-OSS 20B · fastest"
    status: production
    enabled: true
    strict_json_schema: true
    max_output_tokens: 2000
  - id: qwen/qwen3.8-27b
    label: "Qwen 3.8 27B · preview"
    status: preview
    enabled: false            # preview models are off by default in production
    strict_json_schema: true
    max_output_tokens: 2000
```

- `ModelRegistry` loads and validates this file at startup with a Pydantic model. The app refuses to start if:
  - `default` is missing or disabled;
  - any enabled model has `strict_json_schema: false`;
  - `fallback_order` names an unknown or disabled model.
- `GET /api/v1/models` returns: `id`, `label`, `description`, `status`, `is_default`, `available` (bool) and `available_after` (ISO time or null). Never return disabled models.
- Request validation: the `model` field is optional. If present, it must be an enabled ID, otherwise raise a `ValidationError` (422). If absent, use `default`.

### 7.2 Calling Groq

- Call the LLM only through `LLMProvider.complete_structured(system=..., messages=..., schema=..., model=ModelSpec, max_tokens=..., temperature=...)`.
- `GroqProvider` uses one shared `AsyncGroq(api_key=settings.groq_api_key.get_secret_value(), timeout=settings.llm_timeout_s, max_retries=0)` created in `lifespan`. Retries are ours (below), not the SDK's.
- Request shape (always through `with_raw_response`, so rate-limit headers are available):
  ```python
  raw = await client.chat.completions.with_raw_response.create(
      model=spec.id,
      messages=[{"role": "system", "content": system}, *messages],
      response_format={"type": "json_schema", "json_schema": {"name": schema.name, "strict": True, "schema": schema.json}},
      temperature=0.2, max_completion_tokens=max_tokens, stream=False,
  )
  headers, completion = raw.headers, raw.parse()
  ```
- Never pass `tools`, `tool_choice` or `stream=True` together with `response_format` json_schema.
- Strict schema rules, enforced in `llm/schemas.py` and by a contract test: every object has `additionalProperties: false`, every property is listed in `required`, and optional fields are `{"anyOf": [<type>, {"type": "null"}]}`.
- Parse `choices[0].message.content` with the Pydantic output model (`model_validate_json`). A parse failure counts as a validation failure (repair path), not a crash.
- Read the `x-ratelimit-remaining-requests`, `x-ratelimit-remaining-tokens`, `x-ratelimit-reset-requests`, `x-ratelimit-reset-tokens` and `retry-after` headers from `headers` (and from the error response on 429). Update the registry's in-memory availability per model.
- Map errors:
  - 429 → `ModelRateLimitedError(model, retry_after)`.
  - 5xx or timeout → `UpstreamLLMError(retryable=True)`.
  - 404 / model-not-found / decommissioned → `ModelUnavailableError`, then disable the model in memory and `log.error`.
  - 400 → `UpstreamLLMError(retryable=False)`.

### 7.3 Retries and fallback

- Same model: at most 2 retries with exponential backoff and jitter, only on 5xx and timeouts. Do not retry a 429 on the same model.
- Fallback: on `ModelRateLimitedError` or `ModelUnavailableError`, or when the registry marks the requested model unavailable, and only if `settings.llm_auto_fallback` is true, try the next available model in `fallback_order`, at most once per request.
- Every response sets `meta.model` (the model that answered), `meta.requested_model` and `meta.fallback_used`.
- The circuit breaker is per model: open after 5 consecutive failures for 30 s. While it's open, that model counts as unavailable. If every model is unavailable, return the degraded AST-only response.
- The cache key includes the model that answered. On a cache lookup, check the requested model first.

### 7.4 Prompt, validation and logging

- The prompt builder inserts user code only inside a `<code>` fence with line-number prefixes. It inserts AST facts as JSON inside `<analysis>`.
- The validator must check:
  - the schema;
  - that there are 2–4 sentences;
  - that every `segment_id` exists in `CodeAnalysis`;
  - that every identifier is in the symbols, calls or builtins allowlist.

  On failure, make one repair call with the error list. If it fails again, return `confidence = "low"` and drop invalid anchors.
- Log per call: `model`, `requested_model`, `fallback_used`, `prompt_version`, `input_tokens`, `output_tokens`, `latency_ms`, `retries`, `validation_result` and `ratelimit_remaining_tokens`. Do not log message content.
- Persist `model` and `requested_model` on every stored explanation, so history shows which model answered.
- Test Groq calls with `FakeProvider`, and test the adapter itself with `respx`-mocked HTTP: success, 429 with `retry-after`, 500, timeout, model-not-found and malformed JSON. Never call the real Groq API in tests.

## 8. Database (SQLite) and cache specifics

### SQLite setup — do not change without asking
- Driver: `sqlite+aiosqlite:///<path>` from `Settings.database_url`. The file lives on a persistent volume (`/data/app.db` in containers), never inside the image.
- `db/session.py` sets these PRAGMAs on **every** new connection via a `connect` event listener:
  `journal_mode=WAL`, `synchronous=NORMAL`, `foreign_keys=ON`, `busy_timeout=5000`, `temp_store=MEMORY`, `cache_size=-20000`.
- SQLite allows **one writer at a time**. All write transactions go through the service-layer `async with write_session() as session:` helper, which holds a process-wide `asyncio.Lock`. Reads use the normal session and never take the lock.
- Keep write transactions short. Never call the LLM, the network, or parse code while holding a write transaction.
- Run exactly **one** backend process against a given database file. Do not add Uvicorn workers or replicas. If scaling is requested, stop and ask (it needs a datastore change).

### Schema and queries
- Repositories receive an `AsyncSession` and never commit. Services own transactions.
- Use explicit eager loading. Do not access lazy relationships in async code.
- Public IDs are prefixed ULIDs stored as `TEXT` (`exp_…`, `snp_…`). Never expose integer primary keys.
- Store JSON payloads (`analysis_json`, `explanation_json`, …) in SQLAlchemy `JSON` columns (SQLite TEXT + JSON1). Do not query inside JSON in hot paths. Promote any field you filter on to a real indexed column.
- Store timestamps as UTC ISO-8601 text via a shared `UTCDateTime` type. Never store naive local times.
- Required indexes: `snippets(session_id, created_at DESC)`, unique `explanations(cache_key)`, `explanations(snippet_id)`.
- Store only redacted code.
- History pagination is keyset (`WHERE (created_at, id) < (:c, :i) ORDER BY created_at DESC, id DESC LIMIT :n`). Never use `OFFSET`.

### Cache (no Redis)
- Two levels, in this order:
  1. In-process TTL LRU in `cache/memory.py` (`cachetools.TTLCache`, max 1,000 entries, TTL from `Settings.cache_ttl_seconds`).
  2. A SQLite lookup on the unique `explanations.cache_key`.

  On a level-2 hit, populate level 1.
- Build cache keys only via `cache/keys.py`: `sha256(normalized_code|language|model|prompt_version)`.
- A cache error is logged as a warning and the request continues uncached. It never fails the request.

### Rate limiting (no Redis)
- `slowapi` with in-memory storage (`memory://`). This is correct only because the service runs as a single process. Do not change the storage backend without asking.

### Durability and maintenance
- Backups: `scripts/backup.py` uses the SQLite online backup API (`sqlite3.Connection.backup`) to write a timestamped copy. It runs daily, and before every migration. Never copy the `.db` file with `cp` while the app is running.
- Retention: the daily job deletes snippets older than `Settings.retention_days` (default 30) in batches of 500 rows per transaction. Then it runs `PRAGMA optimize`. Run `VACUUM` only from the maintenance script, never during request handling.
- Run `PRAGMA wal_checkpoint(TRUNCATE)` from the maintenance job after the retention run.

## 9. Logging

- Use `log = structlog.get_logger(__name__)`. Write event-style messages: `log.info("explanation.completed", latency_ms=..., cached=False)`.
- `trace_id` is bound by middleware. Do not pass it around manually.
- Never log the `code` field, prompts, completions, headers containing keys, or full request bodies.

## 10. Testing rules

- Use pytest with `pytest-asyncio` (mode = auto). Test file mirrors source path: `app/llm/validator.py` → `tests/unit/llm/test_validator.py`.
- Name tests after behaviour: `test_validator_rejects_unknown_segment_id`.
- Use the Arrange, Act, Assert structure. One behaviour per test. Use `pytest.mark.parametrize` for input tables.
- Use `FakeProvider` + `tests/recordings/*.json` for LLM paths. Never touch the network.
- Integration tests use a real SQLite **file** in `tmp_path`, with Alembic migrations applied and the production PRAGMAs, via the fixtures in `tests/conftest.py`. Do not use `:memory:` (it skips WAL and multi-connection behaviour) and do not use `create_all()`.
- Include a concurrency test that fires 20 concurrent writes and asserts no `database is locked` error.
- Use `hypothesis` for analyzer robustness (random valid or invalid code must never raise).
- Coverage gates: `app/analysis`, `app/llm/validator.py` and `app/core/security.py` ≥ 90%; overall ≥ 80%. Do not lower them.
- Do not use `time.sleep` or real clocks in tests. Inject a clock or use `freezegun`.

## 11. Security checklist for backend changes

- [ ] Input size limits enforced before parsing (20 KB / 400 lines).
- [ ] Redaction runs before storage, logging and LLM calls on any new path.
- [ ] No `eval`/`exec`/`subprocess`/`pickle` on user data (ruff `S` rules must pass).
- [ ] New config secrets are typed `SecretStr` (`GROQ_API_KEY` included).
- [ ] Client-supplied `model` values are checked against the registry before use.
- [ ] No new CORS origins, header changes or auth changes without asking.

## 12. Done criteria (backend)

Run and pass:

```
uv run ruff format --check .
uv run ruff check .
uv run mypy app
uv run pytest -q
```

If schemas changed, also run the OpenAPI export and the frontend codegen and typecheck (§6.1 step 7). Then report using the format in §A8.
