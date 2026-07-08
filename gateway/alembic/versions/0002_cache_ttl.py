"""add cache TTL columns on api_keys

Revision ID: 0002_cache_ttl
Revises: 0001_initial
Create Date: 2026-07-05 14:00:00.000000

Phase 2 adds per-key TTL overrides for the exact-match and semantic caches.
Both columns are nullable; ``NULL`` means "use the global default from
``config/default.yaml``".
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_cache_ttl"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "api_keys",
        sa.Column("exact_cache_ttl", sa.Integer(), nullable=True),
    )
    op.add_column(
        "api_keys",
        sa.Column("semantic_cache_ttl", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("api_keys", "semantic_cache_ttl")
    op.drop_column("api_keys", "exact_cache_ttl")
