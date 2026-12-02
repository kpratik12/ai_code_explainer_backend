#!/bin/sh
# With arguments, run them as-is (e.g. a one-off maintenance command). Otherwise back up the
# database (if it exists) and apply migrations unless RUN_STARTUP_TASKS is not "true", then
# start a single Uvicorn worker.
set -eu

if [ "$#" -gt 0 ]; then
    exec "$@"
fi

if [ "${RUN_STARTUP_TASKS:-true}" = "true" ]; then
    python -m app.scripts.backup --skip-if-missing
    alembic upgrade head
fi

exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 1 --no-access-log
