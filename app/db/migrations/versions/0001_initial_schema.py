"""initial schema: snippets, explanations, feedback

Revision ID: 0001
Revises:
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ID = sa.String(40)
_TIMESTAMP = sa.String(32)
_MODEL_ID = sa.String(128)


def upgrade() -> None:
    """Create the v1 tables and required indexes."""
    op.create_table(
        "snippets",
        sa.Column("id", _ID, primary_key=True),
        sa.Column("session_id", sa.String(64), nullable=True),
        sa.Column("language", sa.String(16), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("code_sha256", sa.String(64), nullable=False),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("redaction_count", sa.Integer(), nullable=False),
        sa.Column("created_at", _TIMESTAMP, nullable=False),
    )
    op.create_index(
        "ix_snippets_session_id_created_at",
        "snippets",
        ["session_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_index("ix_snippets_created_at", "snippets", ["created_at"])

    op.create_table(
        "explanations",
        sa.Column("id", _ID, primary_key=True),
        sa.Column(
            "snippet_id",
            _ID,
            sa.ForeignKey("snippets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("cache_key", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("model", _MODEL_ID, nullable=True),
        sa.Column("requested_model", _MODEL_ID, nullable=False),
        sa.Column("fallback_used", sa.Boolean(), nullable=False),
        sa.Column("cached", sa.Boolean(), nullable=False),
        sa.Column("prompt_version", sa.String(32), nullable=False),
        sa.Column("confidence", sa.String(8), nullable=True),
        sa.Column("degraded_reason", sa.String(32), nullable=True),
        sa.Column("explanation_json", sa.JSON(), nullable=True),
        sa.Column("analysis_json", sa.JSON(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("created_at", _TIMESTAMP, nullable=False),
        sa.UniqueConstraint("cache_key", name="uq_explanations_cache_key"),
    )
    op.create_index("ix_explanations_snippet_id", "explanations", ["snippet_id"])

    op.create_table(
        "feedback",
        sa.Column("id", _ID, primary_key=True),
        sa.Column(
            "explanation_id",
            _ID,
            sa.ForeignKey("explanations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("session_id", sa.String(64), nullable=True),
        sa.Column("rating", sa.String(8), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", _TIMESTAMP, nullable=False),
    )
    op.create_index("ix_feedback_explanation_id", "feedback", ["explanation_id"])


def downgrade() -> None:
    """Drop the v1 tables."""
    op.drop_table("feedback")
    op.drop_table("explanations")
    op.drop_table("snippets")
