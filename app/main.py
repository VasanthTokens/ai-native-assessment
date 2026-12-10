import uuid
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from .auth import Identity, authenticate, require_reviewer
from .config import MAX_BODY_BYTES
from .db import ActionRow, Run, SessionLocal, TraceEvent, init_db
from .hashing import run_fingerprint
from .schemas import validate_approve_request, validate_run_request
from .trace import append_event

app = FastAPI(title="operations agent")


@app.on_event("startup")
def on_startup():
    init_db()


def get_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


async def _read_json_body(request: Request):
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        return None, JSONResponse(status_code=413, content={"error": {"code": "payload_too_large", "message": "body too large"}})
    if not raw:
        return {}, None
    import json as _json

    try:
        body = _json.loads(raw)
    except ValueError:
        return None, JSONResponse(status_code=400, content={"error": {"code": "bad_request", "message": "invalid JSON"}})
    return body, None


@app.get("/healthz")
def healthz(session=Depends(get_session)):
    session.execute(__import__("sqlalchemy").text("SELECT 1"))
    return {"ready": True}


def _action_public(action: ActionRow):
    if action is None:
        return None
    out = {"action_id": action.action_id, "payload_hash": action.payload_hash, "status": action.status}
    if action.receipt is not None:
        out["receipt"] = action.receipt
    return out


def _run_public(run: Run, action: ActionRow):
    return {
        "run_id": run.run_id,
        "status": run.status,
        "result": run.result,
        "action": _action_public(action),
        "error": run.error,
    }


@app.post("/v1/runs")
async def create_run(request: Request, identity: Identity = Depends(authenticate), session=Depends(get_session)):
    body, err = await _read_json_body(request)
    if err:
        return err
    request_id, message, payment_id = validate_run_request(body)
    fp = run_fingerprint(message, payment_id)

    existing = (
        session.query(Run)
        .filter(Run.tenant_id == identity.tenant_id, Run.request_id == request_id)
        .one_or_none()
    )
    if existing:
        if existing.fingerprint != fp:
            return JSONResponse(status_code=409, content={"error": {"code": "conflict", "message": "request_id reused with different inputs"}})
        return JSONResponse(status_code=200, content={"run_id": existing.run_id, "status": existing.status})

    run_id = "r_" + uuid.uuid4().hex
    run = Run(
        run_id=run_id,
        tenant_id=identity.tenant_id,
        request_id=request_id,
        message=message,
        payment_id=payment_id,
        fingerprint=fp,
        status="queued",
    )
    session.add(run)
    try:
        session.flush()
        append_event(session, run_id, "run_created", {"tenant_id": identity.tenant_id, "has_payment_id": payment_id is not None})
        session.commit()
    except IntegrityError:
        # Concurrent duplicate insert raced us - this is the same key, so
        # re-fetch and respond exactly as the "existing" branch above would.
        session.rollback()
        existing = (
            session.query(Run)
            .filter(Run.tenant_id == identity.tenant_id, Run.request_id == request_id)
            .one_or_none()
        )
        if existing is None:
            return JSONResponse(status_code=503, content={"error": {"code": "unavailable", "message": "could not durably admit request"}}, headers={"Retry-After": "1"})
        if existing.fingerprint != fp:
            return JSONResponse(status_code=409, content={"error": {"code": "conflict", "message": "request_id reused with different inputs"}})
        return JSONResponse(status_code=200, content={"run_id": existing.run_id, "status": existing.status})

    return JSONResponse(status_code=202, content={"run_id": run_id, "status": "queued"})


@app.get("/v1/runs/{run_id}")
def get_run(run_id: str, identity: Identity = Depends(authenticate), session=Depends(get_session)):
    run = session.query(Run).filter(Run.run_id == run_id, Run.tenant_id == identity.tenant_id).one_or_none()
    if run is None:
        return JSONResponse(status_code=404, content={"error": {"code": "not_found", "message": "run not found"}})
    action = session.query(ActionRow).filter(ActionRow.run_id == run_id).one_or_none()
    return _run_public(run, action)


@app.post("/v1/runs/{run_id}/approve")
async def approve_run(run_id: str, request: Request, identity: Identity = Depends(authenticate), session=Depends(get_session)):
    run = session.query(Run).filter(Run.run_id == run_id, Run.tenant_id == identity.tenant_id).one_or_none()
    if run is None:
        return JSONResponse(status_code=404, content={"error": {"code": "not_found", "message": "run not found"}})
    if identity.role != "reviewer":
        return JSONResponse(status_code=403, content={"error": {"code": "forbidden", "message": "reviewer role required"}})

    body, err = await _read_json_body(request)
    if err:
        return err
    action_id, payload_hash = validate_approve_request(body)

    action = (
        session.query(ActionRow)
        .filter(ActionRow.run_id == run_id, Run.tenant_id == identity.tenant_id)
        .filter(ActionRow.action_id == action_id)
        .one_or_none()
    )
    if action is None or action.payload_hash != payload_hash:
        return JSONResponse(status_code=409, content={"error": {"code": "conflict", "message": "unknown action or mismatched payload_hash"}})

    if action.status == "pending_approval":
        action.status = "approved"
        action.approved_by_role = identity.role
        action.approved_at = datetime.now(timezone.utc)
        append_event(session, run_id, "action_approved", {"action_id": action.action_id})
        session.commit()
        return JSONResponse(status_code=202, content={"action": _action_public(action)})

    # Repeated/concurrent approval of an already-approved (or further along)
    # action: same action identity, no second approval transition, no retry.
    return JSONResponse(status_code=200, content={"action": _action_public(action)})


@app.get("/v1/runs/{run_id}/trace")
def get_trace(run_id: str, identity: Identity = Depends(authenticate), session=Depends(get_session)):
    run = session.query(Run).filter(Run.run_id == run_id, Run.tenant_id == identity.tenant_id).one_or_none()
    if run is None:
        return JSONResponse(status_code=404, content={"error": {"code": "not_found", "message": "run not found"}})
    events = session.query(TraceEvent).filter(TraceEvent.run_id == run_id).order_by(TraceEvent.sequence).all()
    return {
        "run_id": run_id,
        "events": [
            {"sequence": e.sequence, "type": e.type, "at": e.at.isoformat() if e.at else None, "data": e.data}
            for e in events
        ],
    }
