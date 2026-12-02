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
| Ops | Docker Compose (local), AWS EC2 + Caddy (online), GitHub Actions |

The API runs as a **single process**.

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

To deploy to AWS EC2 with Caddy and HTTPS, follow [deploy/README.md](deploy/README.md). `deploy/deploy.sh` builds both images. It expects the frontend repository to be cloned next to this one; set `FRONTEND_DIR` to override that.

## API (v1)

| Endpoint | Purpose |
| --- | --- |
| `POST /api/v1/explanations` | Explain code. Body: `code`, plus optional `language` and `model`. An optional `X-Session-Id` header groups history. |
| `GET /api/v1/explanations` | Session history (keyset pages; needs `X-Session-Id`). Behind `FEATURE_HISTORY`. |
| `GET /api/v1/explanations/{id}` | One stored result. |
| `POST /api/v1/explanations/{id}/feedback` | Thumbs up or down, with an optional comment. Behind `FEATURE_FEEDBACK`. |
| `GET /api/v1/models` | The selectable Groq models, the default, and their live availability. |
| `POST /api/v1/analyze` | AST segments, symbols and syntax errors only (no LLM). |
| `GET /healthz`, `GET /readyz` | Liveness, and readiness (database reachable). |

**History** keeps one entry per session, code, language and model. If you explain the same code again with the same model, that entry is reused:

- an `ok` result is returned without an LLM call;
- any other result is regenerated and replaces it.

See [ADR 0002](docs/adr/0002-one-history-entry-per-request.md).

**Errors** are RFC 9457 `application/problem+json` with a `trace_id`, which is also sent in the `X-Trace-Id` header. If the LLM is unavailable or misbehaves, explain still returns `200` with `status: "degraded"` and the AST analysis.

**The API spec** is in `openapi.json`. Regenerate it with `uv run python -m app.scripts.export_openapi`, then run `pnpm api:sync && pnpm api:generate` in the frontend repo.

**Maintenance** (run inside the container, e.g. `docker compose exec api …`):

- `python -m app.scripts.backup`: online SQLite backup to `BACKUP_DIR`, keeping `BACKUP_KEEP` copies. It also runs automatically before migrations when the container starts, unless `RUN_STARTUP_TASKS=false`.
- `python -m app.scripts.retention [--vacuum]`: deletes snippets older than `RETENTION_DAYS`, then runs `PRAGMA optimize` and a WAL checkpoint. Schedule it daily.

**Evals:** `uv run python -m evals.run_eval --live --model <id>` scores a model on the 30 cases in `evals/cases/`. See [evals/README.md](evals/README.md).

## Configuration

All configuration comes from environment variables, validated at startup by `Settings`. `.env.example` lists every variable with a comment, and a contract test keeps it in sync. New user-facing features ship behind a `FEATURE_*` flag that defaults to `false`. To show history, set `FEATURE_HISTORY=true` here and `VITE_FEATURE_HISTORY=true` in the frontend.

## Contributing

Read [AGENTS.md](AGENTS.md) first. Its rules are binding for humans and agents alike.
