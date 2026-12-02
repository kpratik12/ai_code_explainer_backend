"""Vercel entrypoint: exposes a top-level FastAPI instance named `app`.

Vercel's FastAPI runtime needs a module-level `app` object. `app.main` only offers the
`create_app()` factory, so importing it stays free of side effects (tests and the OpenAPI
export build their own app). Docker keeps using `uvicorn app.main:create_app --factory`.
"""

from fastapi import FastAPI

from app.main import create_app

app: FastAPI = create_app()
