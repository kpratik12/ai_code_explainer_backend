"""snippets.request_key: one history entry per session, code, language and model

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02

Additive only (expand step): a nullable column plus an index. Existing rows keep NULL and
are not rewritten.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add snippets.request_key and its (session_id, request_key) index."""
    with op.batch_alter_table("snippets") as batch:
        batch.add_column(sa.Column("request_key", sa.String(64), nullable=True))
        batch.create_index("ix_snippets_session_id_request_key", ["session_id", "request_key"])


def downgrade() -> None:
    """Remove snippets.request_key."""
    with op.batch_alter_table("snippets") as batch:
        batch.drop_index("ix_snippets_session_id_request_key")
        batch.drop_column("request_key")
