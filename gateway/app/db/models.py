"""SQLAlchemy ORM models for ``api_keys`` and ``requests``.

The ``requests`` table carries forward-compatible columns that Phase 2-4 will
populate (cache hit type, routing tier, compression stats). They are nullable
or default-valued so Phase 1 inserts still work.

Index handling: do NOT set ``index=True`` on columns that are already covered by
``__table_args__`` or by an explicit index in the Alembic migration. Doing both
causes SQLAlchemy to auto-create an index with the same name as the explicit
one, and ``alembic upgrade head`` raises ``relation already exists``.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import INET, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class APIKey(Base):
    """Per-client credentials + future per-key policy fields."""

    __tablename__ = "api_keys"
    __table_args__ = (
        CheckConstraint(
            "routing_policy IN ('max_savings','balanced','max_quality')",
            name="ck_api_keys_routing_policy",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    key_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    # NOTE: no ``index=True`` here — ``ix_api_keys_key_prefix`` is created by the
    # Alembic migration. Keeping parity between migration and ORM avoids the
    # duplicate-index issue at ``alembic upgrade head``.
    key_prefix: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    owner_email: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    monthly_budget_usd: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    rate_limit_rpm: Mapped[int | None] = mapped_column(Integer, nullable=True)
    routing_policy: Mapped[str] = mapped_column(
        Text, nullable=False, default="balanced"
    )
    enable_compression: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    enable_cascade: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    # Phase 2 cache knobs. ``NULL`` means "use the global default".
    exact_cache_ttl: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    semantic_cache_ttl: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Request(Base):
    """One row per gateway-served HTTP request."""

    __tablename__ = "requests"
    __table_args__ = (
        Index("ix_requests_api_key_created", "api_key_id", "created_at"),
        Index("ix_requests_created", "created_at"),
        Index("ix_requests_model_used", "model_used"),
        Index("ix_requests_status", "status"),
        CheckConstraint(
            "status IN ('success','error','fallback','pending')",
            name="ck_requests_status",
        ),
        CheckConstraint(
            "cache_type IN ('exact','semantic') OR cache_type IS NULL",
            name="ck_requests_cache_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_keys.id", ondelete="SET NULL"),
        nullable=True,
    )
    client_request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    model_requested: Mapped[str] = mapped_column(Text, nullable=False)
    model_used: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)

    cost_input_usd: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    cost_output_usd: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    cost_total_usd: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    cost_baseline_usd: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 6), nullable=True
    )
    savings_routing_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0")
    )
    savings_cache_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0")
    )
    savings_compression_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0")
    )

    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Phase 2 fields (NULL in Phase 1)
    cache_hit: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    cache_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    cache_similarity: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 4), nullable=True
    )

    # Phase 3 fields
    routing_tier: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    routing_reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)
    cascade_attempted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    cascade_escalated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    # Phase 4 fields
    compression_applied: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    compression_input_tokens_before: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    compression_input_tokens_after: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )

    request_ip: Mapped[str | None] = mapped_column(INET, nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
