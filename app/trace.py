from sqlalchemy import func
from sqlalchemy.orm import Session

from .db import TraceEvent

_SECRET_MARKERS = ("kit-model-token", "kit-tool-token", "kit-admin-token", "-reviewer-key", "-reader-key")


def _redact(obj):
    """Defensive redaction pass. Trace event data is built from known-safe
    fields only (never raw headers), but this guards against ever
    accidentally including a credential-shaped string.
    """
    if isinstance(obj, str):
        if any(marker in obj for marker in _SECRET_MARKERS):
            return "[redacted]"
        return obj
    if isinstance(obj, dict):
        return {k: _redact(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_redact(v) for v in obj]
    return obj


def append_event(session: Session, run_id: str, type_: str, data: dict) -> None:
    next_seq = (
        session.query(func.coalesce(func.max(TraceEvent.sequence), 0)).filter(TraceEvent.run_id == run_id).scalar()
    )
    event = TraceEvent(run_id=run_id, sequence=next_seq + 1, type=type_, data=_redact(data))
    session.add(event)
    session.flush()
