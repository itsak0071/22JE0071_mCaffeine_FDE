from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(Text, unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    # Two flags, not one role column, so lead1 can hold both roles.
    is_creator: Mapped[bool] = mapped_column(default=False)
    is_approver: Mapped[bool] = mapped_column(default=False)


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        CheckConstraint(
            "status IN ('DRAFT', 'SUBMITTED', 'APPROVED', 'REJECTED')",
            name="valid_status",
        ),
        # A draft may be incomplete. Any other status needs the four header fields.
        CheckConstraint(
            "status = 'DRAFT' OR ("
            "po_number IS NOT NULL AND po_date IS NOT NULL AND "
            "vendor_name IS NOT NULL AND document_total_paise IS NOT NULL)",
            name="header_required_after_draft",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    creator_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # UNIQUE lets several drafts have no number (NULL), but never the same number.
    po_number: Mapped[str | None] = mapped_column(Text, unique=True)
    po_date: Mapped[date | None]
    vendor_name: Mapped[str | None] = mapped_column(Text)
    # Money is a whole number of paise, never a float.
    document_total_paise: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(Text, default="DRAFT")
    version: Mapped[int] = mapped_column(default=1)
    extraction_method: Mapped[str] = mapped_column(Text, default="manual")
    original_extraction: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql")
    )
    file_key: Mapped[str | None] = mapped_column(Text)
    file_name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class LineItem(Base):
    __tablename__ = "line_items"
    __table_args__ = (UniqueConstraint("po_id", "position"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"))
    position: Mapped[int]
    sku: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    unit_price_paise: Mapped[int | None] = mapped_column(BigInteger)
    line_total_paise: Mapped[int | None] = mapped_column(BigInteger)


class History(Base):
    """One row per event. The app only ever inserts here."""

    __tablename__ = "history"
    __table_args__ = (
        CheckConstraint(
            "action IN ('SUBMIT', 'APPROVE', 'REJECT', 'RESUBMIT')",
            name="valid_action",
        ),
        CheckConstraint(
            "action <> 'REJECT' OR "
            "(remark IS NOT NULL AND remark ~ '[^[:space:]]')",
            name="reject_needs_reason",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"))
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(Text)
    remark: Mapped[str | None] = mapped_column(Text)
    # The database sets the time, so the browser cannot choose it.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
