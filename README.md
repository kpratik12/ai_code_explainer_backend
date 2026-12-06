# Code Explainer — backend

Paste a Python or JavaScript snippet and get a 2–4 sentence plain-English explanation. Each sentence is linked to highlighted ranges in the code.

This repository is the API. The backend:

1. parses the code into an AST;
2. sends AST facts plus the code to an LLM (Groq);
3. **validates the LLM output against the AST** before returning it.

Line ranges always come from the AST, never from the model. The React UI lives in the separate **frontend** repository.

## Stack

| Area | Tech |
| --- | --- |
| API | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 (async), Alembic, tree-sitter |
| Datastore | SQLite (WAL) via aiosqlite: one file on the `./data` volume. No Redis, no DB server. |
| LLM | Groq API only (official `groq` SDK). The model allowlist is in `config/models.yaml`, served by `GET /api/v1/models`. Default: `openai/gpt-oss-120b`. |
| Ops | Docker Compose (local), AWS EC2 + Caddy behind a Cloudflare Worker (online), GitHub Actions |

The API runs as a **single process**.

## Why FastAPI (and not Node.js)

The core of this service is parsing code and checking LLM output against the parse tree. That pushed the choice to Python and FastAPI.

- **Python parses Python the way Python does.** The Python analyzer uses the standard-library `ast` module, the same parser CPython runs. Line ranges, decorators, async functions and new syntax match the real language with no third-party grammar to keep in sync. JavaScript is parsed with tree-sitter, which has first-class Python bindings. In Node.js the situation would be reversed: JavaScript would be native, but Python would depend on a third-party grammar.
- **One model definition drives validation, the LLM schema and the API contract.** Pydantic v2 models validate requests, generate the strict JSON schemas sent to Groq's structured outputs (`app/llm/schemas.py`), and parse the model's reply. FastAPI turns the same models into `openapi.json`, from which the frontend generates its TypeScript types. In Node.js this needs several libraries wired together, for example zod plus zod-to-json-schema plus an OpenAPI generator.
- **The validator is the product.** Checking segment IDs, identifiers and sentence counts against the AST is data-heavy logic. Pydantic, `mypy --strict` and pytest/hypothesis cover it well. Evals (`evals/`) live in the same language and reuse the same code.
- **Async fits the workload.** Requests mostly wait on Groq. FastAPI with one Uvicorn worker handles that concurrency in one process. This matches the SQLite single-writer design: one process, one `asyncio.Lock` for writes. CPU-heavy parsing moves to a thread with `anyio.to_thread`.
- **The pieces we need are mature in Python.** These are SQLAlchemy 2 async with Alembic migrations, the SQLite online-backup API (`sqlite3.Connection.backup`), the official `groq` SDK, slowapi, and structlog..

The trade-offs:

- The frontend is TypeScript, so the project uses two languages. The generated OpenAPI types close most of that gap.
- Node.js would let the frontend and backend share code directly, and it starts a little faster.

Neither trade-off outweighs native Python parsing and one Pydantic model doing three jobs.

## Layout

```
.
├── AGENTS.md              # binding rules for AI coding agents (CLAUDE.md points here)
├── app/                   # FastAPI service
├── config/models.yaml     # Groq model allowlist
├── tests/                 # unit, integration and contract tests
├── evals/                 # LLM eval cases, runner and reports (see evals/README.md)
├── docs/adr/              # Architecture Decision Records
├── deploy/                # AWS deployment (see deploy/README.md)
├── data/                  # local SQLite volume (git-ignored except .gitkeep)
├── openapi.json           # exported API contract (the frontend syncs a copy)
├── docker-compose.yml     # local run: api on :8000
└── .env.example           # every config variable, placeholders only
```

Request flow: `client → API route → preprocess (limits, language, redaction) → AST analysis → cache → prompt builder → LLM provider → validator → persist → response`.

## Run locally

Requirements: Docker with Compose v2.24+.

```sh
cp .env.example .env        # then set GROQ_API_KEY
docker compose up --build
```

- API: http://localhost:8000 (health: `/healthz`, docs: `/docs`)
- Data: `data/app.db` (SQLite), kept between restarts.

Then start the UI from the frontend repository. Explanations call Groq over the internet. Without `GROQ_API_KEY`, or without a connection, you still get the AST analysis, marked as degraded.

Development (needs [uv](https://docs.astral.sh/uv/)):

```sh
uv sync
uv run ruff format . && uv run ruff check . && uv run mypy app
uv run pytest -q
pre-commit install          # optional hooks: whitespace, YAML, gitleaks, ruff
```

## Deploy online

The API runs on one AWS EC2 instance (Terraform). Its public HTTPS endpoint is a Cloudflare Worker on `*.workers.dev`. `deploy/deploy.sh` builds and deploys the backend image only; the frontend is hosted separately. Follow [deploy/README.md](deploy/README.md).

Deploys are manual. Pushing to GitHub only runs the CI checks in `.github/workflows/ci.yml`. `vercel.json` turns off Vercel's deploy-on-push for this repository.

## API (v1)

| Endpoint | Purpose |
| --- | --- |
| `POST /api/v1/explanations` | Explain code. Body: `code`, plus optional `language` and `model`. An optional `X-Session-Id` header groups history. |
| `GET /api/v1/explanations` | Session history (keyset pages; needs `X-Session-Id`). Behind `FEATURE_HISTORY`. |
| `GET /api/v1/explanations/{id}` | One stored result. |
| `POST /api/v1/explanations/{id}/optimize` | An AI-suggested rewrite of the stored code, for the frontend's diff view. Body: optional `model`. Behind `FEATURE_OPTIMIZE_DIFF`. |
| `POST /api/v1/explanations/{id}/feedback` | Thumbs up or down, with an optional comment. Behind `FEATURE_FEEDBACK`. |
| `GET /api/v1/models` | The selectable Groq models, the default, and their live availability. |
| `POST /api/v1/analyze` | AST segments, symbols and syntax errors only (no LLM). |
| `GET /healthz`, `GET /readyz` | Liveness, and readiness (database reachable). |

**History** keeps one entry per session, code, language and model. If you explain the same code again with the same model, that entry is reused:

- an `ok` result is returned without an LLM call;
- any other result is regenerated and replaces it.

See [ADR 0002](docs/adr/0002-one-history-entry-per-request.md).

**Optimize** suggestions are validated before they are returned. The code must parse in the same language, stay within the input limits and still define every function and class. Each listed change may only mention identifiers from the old or new code. The code is never run, so its behaviour is not verified. Suggestions are cached in memory only and are not stored. See [ADR 0003](docs/adr/0003-optimize-suggestions.md).

**Errors** are RFC 9457 `application/problem+json` with a `trace_id`, which is also sent in the `X-Trace-Id` header. If the LLM is unavailable or misbehaves, explain still returns `200` with `status: "degraded"` and the AST analysis.

**The API spec** is in `openapi.json`. Regenerate it with `uv run python -m app.scripts.export_openapi`, then run `pnpm api:sync && pnpm api:generate` in the frontend repo.

**Maintenance** (run inside the container, e.g. `docker compose exec api …`):

- `python -m app.scripts.backup`: online SQLite backup to `BACKUP_DIR`, keeping `BACKUP_KEEP` copies. It also runs automatically before migrations when the container starts, unless `RUN_STARTUP_TASKS=false`.
- `python -m app.scripts.retention [--vacuum]`: deletes snippets older than `RETENTION_DAYS`, then runs `PRAGMA optimize` and a WAL checkpoint. Schedule it daily.

**Evals:** `uv run python -m evals.run_eval --live --model <id>` scores a model on the 30 cases in `evals/cases/`. See [evals/README.md](evals/README.md).

## Configuration

All configuration comes from environment variables, validated at startup by `Settings`. `.env.example` lists every variable with a comment, and a contract test keeps it in sync. New user-facing features ship behind a `FEATURE_*` flag that defaults to `false`. To show history, set `FEATURE_HISTORY=true` here and `VITE_FEATURE_HISTORY=true` in the frontend. To show the optimize diff view, set `FEATURE_OPTIMIZE_DIFF=true` here and `VITE_FEATURE_OPTIMIZE=true` in the frontend.

## Contributing

Read [AGENTS.md](AGENTS.md) first. Its rules are binding for humans and agents alike.
