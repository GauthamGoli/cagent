"""Core data model. Tax-agnostic: income tax and (later) GST modules hang off these tables.

Tables that feed a filing are append-only by convention: corrections are new rows.
Postgres in production (row-level security per tenant); SQLite works for tests.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {Decimal: Numeric(18, 2), dict: JSON}


class Tenant(Base):
    """A CA firm, a business or an individual account: the data isolation boundary."""

    __tablename__ = "tenant"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20))  # firm | business | individual
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class User(Base):
    __tablename__ = "user_account"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(200))


class Membership(Base):
    __tablename__ = "membership"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenant.id"))
    user_id: Mapped[str] = mapped_column(ForeignKey("user_account.id"))
    role: Mapped[str] = mapped_column(String(20))  # partner | manager | preparer | client | viewer


class Entity(Base):
    """A taxpayer. GSTINs and TANs attach here later as registrations."""

    __tablename__ = "entity"
    __table_args__ = (UniqueConstraint("tenant_id", "pan"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenant.id"), index=True)
    pan: Mapped[str] = mapped_column(String(10))
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))  # individual | huf | firm | llp | company
    date_of_birth: Mapped[date | None] = mapped_column(Date)


class Document(Base):
    """A source file. Immutable; identified by content hash."""

    __tablename__ = "document"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    entity_id: Mapped[str] = mapped_column(ForeignKey("entity.id"), index=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(40))  # form130 | ais | bank_statement | ...
    origin: Mapped[str] = mapped_column(String(40))  # upload | email | eri | aa
    storage_uri: Mapped[str] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Extraction(Base):
    """Fields read from a document by a model or a person. A correction is a new row."""

    __tablename__ = "extraction"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    document_id: Mapped[str] = mapped_column(ForeignKey("document.id"), index=True)
    schema: Mapped[str] = mapped_column(String(80))
    fields: Mapped[dict]
    confidence: Mapped[dict]
    extractor: Mapped[str] = mapped_column(String(80))  # model id or "human:<user id>"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Fact(Base):
    """A typed, dated tax-relevant fact. The bridge between documents/ledger and computation."""

    __tablename__ = "fact"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    entity_id: Mapped[str] = mapped_column(ForeignKey("entity.id"), index=True)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(60))  # e.g. salary.gross, tds.salary
    amount: Mapped[Decimal | None]
    payload: Mapped[dict] = mapped_column(default=dict)
    extraction_id: Mapped[str | None] = mapped_column(ForeignKey("extraction.id"))
    superseded_by: Mapped[str | None] = mapped_column(ForeignKey("fact.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ComputationRun(Base):
    """One deterministic run: inputs, rule versions and outputs, re-runnable and diffable."""

    __tablename__ = "computation_run"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    entity_id: Mapped[str] = mapped_column(ForeignKey("entity.id"), index=True)
    module: Mapped[str] = mapped_column(String(20))  # income_tax | gst
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    act: Mapped[str] = mapped_column(String(10))
    inputs_sha256: Mapped[str] = mapped_column(String(64))
    inputs: Mapped[dict]
    rule_versions: Mapped[dict]
    outputs: Mapped[dict]
    engine_version: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    steps: Mapped[list[TraceRow]] = relationship(back_populates="run")


class TraceRow(Base):
    __tablename__ = "trace"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("computation_run.id"), index=True)
    regime: Mapped[str | None] = mapped_column(String(10))
    seq: Mapped[int]
    key: Mapped[str] = mapped_column(String(80))
    value: Mapped[Decimal]
    explanation: Mapped[str] = mapped_column(Text)
    rules: Mapped[dict]
    inputs: Mapped[dict]
    run: Mapped[ComputationRun] = relationship(back_populates="steps")


class Approval(Base):
    """A gate decision: who approved what, and the hash of exactly what they saw."""

    __tablename__ = "approval"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    entity_id: Mapped[str] = mapped_column(ForeignKey("entity.id"), index=True)
    gate: Mapped[str] = mapped_column(String(40))  # return_submission | tax_payment | rule_publication
    subject_id: Mapped[str] = mapped_column(String(36))
    subject_sha256: Mapped[str] = mapped_column(String(64))
    decision: Mapped[str] = mapped_column(String(10))  # approved | rejected
    user_id: Mapped[str] = mapped_column(ForeignKey("user_account.id"))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class Event(Base):
    """Append-only event log that drives workflows and the timeline."""

    __tablename__ = "event"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenant.id"), index=True)
    entity_id: Mapped[str | None] = mapped_column(ForeignKey("entity.id"))
    type: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict]
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
