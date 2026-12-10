from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy import create_engine

from .config import DATABASE_URL

engine = create_engine(DATABASE_URL, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()


class Run(Base):
    __tablename__ = "runs"

    run_id = Column(String(128), primary_key=True)
    tenant_id = Column(String(64), nullable=False, index=True)
    request_id = Column(String(64), nullable=False)
    message = Column(Text, nullable=False)
    payment_id = Column(String(64), nullable=True)
    fingerprint = Column(String(64), nullable=False)

    status = Column(String(16), nullable=False, default="queued")  # queued/running/succeeded/failed
    result = Column(JSONB, nullable=True)
    error = Column(JSONB, nullable=True)

    # Persisted budget/attempt state - survives crashes so a restart cannot reset
    # a run to an unlimited retry loop.
    model_call_count = Column(Integer, nullable=False, default=0)
    tool_call_count = Column(Integer, nullable=False, default=0)
    repair_used = Column(Boolean, nullable=False, default=False)
    processing_started_at = Column(DateTime(timezone=True), nullable=True)

    # Worker lease, for reclaiming abandoned jobs within 30 seconds.
    claimed_at = Column(DateTime(timezone=True), nullable=True)
    claimed_by = Column(String(64), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("tenant_id", "request_id", name="uq_runs_tenant_request"),)


class ActionRow(Base):
    __tablename__ = "actions"

    action_id = Column(String(128), primary_key=True)
    run_id = Column(String(128), ForeignKey("runs.run_id"), nullable=False, index=True)
    tenant_id = Column(String(64), nullable=False, index=True)

    type = Column(String(32), nullable=False)
    payment_id = Column(String(64), nullable=False)
    reason = Column(String(500), nullable=False)
    payload_hash = Column(String(64), nullable=False)

    # pending_approval / approved / executing / completed / failed
    status = Column(String(32), nullable=False, default="pending_approval")
    approved_by_role = Column(String(32), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)

    idempotency_key = Column(String(128), nullable=False)
    receipt = Column(JSONB, nullable=True)
    error = Column(JSONB, nullable=True)

    claimed_at = Column(DateTime(timezone=True), nullable=True)
    claimed_by = Column(String(64), nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class TraceEvent(Base):
    __tablename__ = "trace_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(128), ForeignKey("runs.run_id"), nullable=False, index=True)
    sequence = Column(Integer, nullable=False)
    type = Column(String(64), nullable=False)
    at = Column(DateTime(timezone=True), server_default=func.now())
    data = Column(JSONB, nullable=False, default=dict)


class PolicyDocument(Base):
    """Seeded (via `make seed`) from kit/data/documents.json. Retrieval queries
    this table instead of re-reading the JSON file on every request.
    """

    __tablename__ = "documents"

    tenant_id = Column(String(64), primary_key=True)
    document_id = Column(String(64), primary_key=True)
    version = Column(Integer, primary_key=True)
    status = Column(String(16), nullable=False)
    authority = Column(String(16), nullable=False)
    title = Column(String(256), nullable=True)
    text = Column(Text, nullable=False)


def init_db():
    Base.metadata.create_all(engine)
