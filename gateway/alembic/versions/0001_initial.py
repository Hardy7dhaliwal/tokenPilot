"""initial schema: api_keys and requests

Revision ID: 0001_initial
Revises:
Create Date: 2026-07-05 12:00:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "pgcrypto"')

    op.create_table(
        "api_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("key_hash", sa.Text(), nullable=False, unique=True),
        sa.Column("key_prefix", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("owner_email", sa.Text(), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("monthly_budget_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("rate_limit_rpm", sa.Integer(), nullable=True),
        sa.Column(
            "routing_policy",
            sa.Text(),
            nullable=False,
            server_default="balanced",
        ),
        sa.Column(
            "enable_compression",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "enable_cascade",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "routing_policy IN ('max_savings','balanced','max_quality')",
            name="ck_api_keys_routing_policy",
        ),
    )
    op.create_index("ix_api_keys_key_prefix", "api_keys", ["key_prefix"])

    op.create_table(
        "requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "api_key_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("api_keys.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("client_request_id", sa.Text(), nullable=True),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("model_requested", sa.Text(), nullable=False),
        sa.Column("model_used", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_input_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("cost_output_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("cost_total_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("cost_baseline_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column(
            "savings_routing_usd",
            sa.Numeric(12, 6),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "savings_cache_usd",
            sa.Numeric(12, 6),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "savings_compression_usd",
            sa.Numeric(12, 6),
            nullable=False,
            server_default="0",
        ),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("cache_hit", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cache_type", sa.Text(), nullable=True),
        sa.Column("cache_similarity", sa.Numeric(5, 4), nullable=True),
        sa.Column("routing_tier", sa.SmallInteger(), nullable=True),
        sa.Column("routing_reasoning", sa.Text(), nullable=True),
        sa.Column(
            "cascade_attempted",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "cascade_escalated",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "compression_applied",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "compression_input_tokens_before", sa.Integer(), nullable=True
        ),
        sa.Column(
            "compression_input_tokens_after", sa.Integer(), nullable=True
        ),
        sa.Column("request_ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('success','error','fallback','pending')",
            name="ck_requests_status",
        ),
        sa.CheckConstraint(
            "cache_type IN ('exact','semantic') OR cache_type IS NULL",
            name="ck_requests_cache_type",
        ),
    )
    op.create_index(
        "ix_requests_api_key_created",
        "requests",
        ["api_key_id", "created_at"],
    )
    op.create_index("ix_requests_created", "requests", ["created_at"])
    op.create_index("ix_requests_model_used", "requests", ["model_used"])
    op.create_index("ix_requests_status", "requests", ["status"])


def downgrade() -> None:
    op.drop_index("ix_requests_status", table_name="requests")
    op.drop_index("ix_requests_model_used", table_name="requests")
    op.drop_index("ix_requests_created", table_name="requests")
    op.drop_index("ix_requests_api_key_created", table_name="requests")
    op.drop_table("requests")
    op.drop_index("ix_api_keys_key_prefix", table_name="api_keys")
    op.drop_table("api_keys")
