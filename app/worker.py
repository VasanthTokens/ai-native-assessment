import json
import socket
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_

from .config import (
    LEASE_SECONDS,
    MAX_ANSWER_CHARS,
    MAX_CITATIONS,
    MAX_MODEL_CALLS,
    MAX_QUOTE_CHARS,
    MAX_REASON_CHARS,
    MAX_TOOL_CALLS,
    RUN_ACTIVE_DEADLINE_SECONDS,
    WORKER_POLL_INTERVAL_SECONDS,
)
from .db import ActionRow, Run, SessionLocal, init_db
from .hashing import action_payload_hash
from .llm import SYSTEM_PROMPT, LLMError, build_context_message, call_model
from .retrieval import detect_topic, retrieve_active_policy
from .tools import ToolError, create_followup, get_payment_status
from .trace import append_event

WORKER_ID = f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"

_VALID_ROUTES = {"payment_status", "policy_question", "needs_human"}
_VALID_STATUSES = {"held", "paid", "missing", None}


def _now():
    return datetime.now(timezone.utc)


def claim_run(session):
    cutoff = _now() - timedelta(seconds=LEASE_SECONDS)
    run = (
        session.query(Run)
        .filter(
            or_(
                Run.status == "queued",
                and_(Run.status == "running", or_(Run.claimed_at.is_(None), Run.claimed_at < cutoff)),
            )
        )
        .order_by(Run.created_at)
        .with_for_update(skip_locked=True)
        .limit(1)
        .one_or_none()
    )
    if run is None:
        session.rollback()
        return None
    run.status = "running"
    run.claimed_at = _now()
    run.claimed_by = WORKER_ID
    session.commit()
    return run


def claim_action(session):
    cutoff = _now() - timedelta(seconds=LEASE_SECONDS)
    action = (
        session.query(ActionRow)
        .filter(
            or_(
                ActionRow.status == "approved",
                and_(ActionRow.status == "executing", or_(ActionRow.claimed_at.is_(None), ActionRow.claimed_at < cutoff)),
            )
        )
        .order_by(ActionRow.created_at)
        .with_for_update(skip_locked=True)
        .limit(1)
        .one_or_none()
    )
    if action is None:
        session.rollback()
        return None
    action.status = "executing"
    action.claimed_at = _now()
    action.claimed_by = WORKER_ID
    session.commit()
    return action


def execute_action(session, action: ActionRow):
    for attempt in range(5):
        try:
            receipt = create_followup(action.tenant_id, action.payment_id, action.reason, action.action_id, action.idempotency_key)
            action.status = "completed"
            action.receipt = receipt
            action.claimed_at = None
            append_event(session, action.run_id, "action_executed", {"action_id": action.action_id, "receipt": receipt})
            session.commit()
            return
        except ToolError as e:
            append_event(
                session,
                action.run_id,
                "action_execute_error",
                {"action_id": action.action_id, "status_code": e.status_code, "attempt": attempt},
            )
            session.commit()
            if not e.transient:
                action.status = "failed"
                action.error = {"code": "tool_rejected", "status_code": e.status_code}
                action.claimed_at = None
                session.commit()
                return
            time.sleep(min(2**attempt, 8))
    # Exhausted local retries this tick; release the lease so it (or another
    # worker, or this one after a crash) reclaims and retries within LEASE_SECONDS.
    action.claimed_at = None
    session.commit()


def _needs_human_result(answer: str) -> dict:
    return {
        "route": "needs_human",
        "answer": answer,
        "citations": [],
        "payment_status": None,
        "proposed_action": None,
        "needs_human": True,
    }


def _strip_code_fence(text: str) -> str:
    """Models frequently wrap JSON in ```json ... ``` fences despite being told
    not to. Strip that wrapper before parsing, rather than rejecting otherwise
    perfectly valid output.
    """
    t = text.strip()
    if t.startswith("```"):
        first_newline = t.find("\n")
        t = t[first_newline + 1 :] if first_newline != -1 else t[3:]
    t = t.strip()
    if t.endswith("```"):
        t = t[:-3]
    return t.strip()


def _try_parse_result(content):
    if not isinstance(content, str):
        return None
    try:
        obj = json.loads(_strip_code_fence(content))
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _quote_is_grounded(quote: str, source_text: str) -> bool:
    """A citation must be real, verbatim text from the source - but models
    commonly splice two real, non-adjacent sentences into one citation. Accept
    that by checking each sentence fragment individually rather than requiring
    the whole multi-sentence string to be one contiguous substring. Every
    fragment still has to be an exact match somewhere in the source, so
    fabricated or paraphrased text is still rejected.
    """
    if quote in source_text:
        return True
    fragments = [f.strip() for f in re.split(r"(?<=[.;])\s+", quote) if f.strip()]
    if len(fragments) < 2:
        return False
    return all(f in source_text for f in fragments)


def _validate_and_clamp_result(parsed: dict, evidence_row, payment_id, true_status):
    """Returns (result_dict, action_spec) on success, or (None, None) if the
    model's output cannot be accepted (caller should repair-and-retry or fail).
    Ground truth (true_status, evidence_row) always wins over what the model
    claims: this is the "your code validates" boundary from the brief.
    """
    if not isinstance(parsed, dict):
        return None, None

    answer = parsed.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        return None, None
    answer = answer[:MAX_ANSWER_CHARS]

    citations_in = parsed.get("citations")
    if not isinstance(citations_in, list) or len(citations_in) > MAX_CITATIONS:
        return None, None

    # Every citation must match the single evidence document we actually
    # retrieved and handed to the model - never something it invented.
    valid_citations = []
    for c in citations_in:
        if not isinstance(c, dict):
            return None, None
        doc_id, version, quote = c.get("document_id"), c.get("version"), c.get("quote")
        if evidence_row is None:
            return None, None
        if doc_id != evidence_row.document_id or version != evidence_row.version:
            return None, None
        if not isinstance(quote, str) or not quote.strip():
            return None, None
        quote = quote[:MAX_QUOTE_CHARS]
        if not _quote_is_grounded(quote, evidence_row.text):
            return None, None
        valid_citations.append({"document_id": doc_id, "version": version, "quote": quote})

    if payment_id:
        # The model must have actually used the read tool - we never trust a
        # payment_status it asserts without a corresponding ground-truth lookup.
        if true_status is None:
            return None, None
        status = true_status.get("status")
        if status not in _VALID_STATUSES:
            return None, None

        if status == "missing":
            result = _needs_human_result(answer)
            result["payment_status"] = "missing"
            return result, None

        if len(valid_citations) < 1:
            return None, None

        action_spec = None
        if status == "held":
            proposed = parsed.get("proposed_action")
            reason = None
            if isinstance(proposed, dict) and proposed.get("type") == "create_followup" and proposed.get("payment_id") == payment_id:
                r = proposed.get("reason")
                if isinstance(r, str) and r.strip():
                    reason = r.strip()[:MAX_REASON_CHARS]
            if reason is None:
                reason = "Verification is outstanding."
            action_spec = {"type": "create_followup", "payment_id": payment_id, "reason": reason}

        result = {
            "route": "payment_status",
            "answer": answer,
            "citations": valid_citations,
            "payment_status": status,
            "proposed_action": action_spec,
            "needs_human": False,
        }
        return result, action_spec

    # Policy question path - evidence_row is guaranteed non-None here because
    # the caller short-circuits before calling the model when there is none.
    if len(valid_citations) < 1:
        return None, None
    result = {
        "route": "policy_question",
        "answer": answer,
        "citations": valid_citations,
        "payment_status": None,
        "proposed_action": None,
        "needs_human": False,
    }
    return result, None


def _commit_success(session, run: Run, result: dict, action_spec):
    run.status = "succeeded"
    run.result = result
    run.claimed_at = None
    if action_spec:
        action_id = "a_" + uuid.uuid4().hex
        payload_hash = action_payload_hash(run.tenant_id, action_spec["type"], action_spec["payment_id"], action_spec["reason"])
        row = ActionRow(
            action_id=action_id,
            run_id=run.run_id,
            tenant_id=run.tenant_id,
            type=action_spec["type"],
            payment_id=action_spec["payment_id"],
            reason=action_spec["reason"],
            payload_hash=payload_hash,
            status="pending_approval",
            idempotency_key=f"followup_{action_id}",
        )
        session.add(row)
        append_event(session, run.run_id, "action_proposed", {"action_id": action_id, "payload_hash": payload_hash})
    append_event(session, run.run_id, "run_succeeded", {"result": result})
    session.commit()


def _fail(session, run: Run, code: str, message: str):
    run.status = "failed"
    run.error = {"code": code, "message": message}
    run.claimed_at = None
    append_event(session, run.run_id, "run_failed", {"code": code, "message": message})
    session.commit()


def process_run(session, run: Run):
    run_id, tenant_id, message, payment_id = run.run_id, run.tenant_id, run.message, run.payment_id

    if run.processing_started_at is None:
        run.processing_started_at = _now()
        session.commit()
    deadline = run.processing_started_at + timedelta(seconds=RUN_ACTIVE_DEADLINE_SECONDS)

    def remaining():
        return (deadline - _now()).total_seconds()

    evidence_row = retrieve_active_policy(session, tenant_id, message, payment_id)
    append_event(
        session,
        run_id,
        "retrieval",
        {
            "tenant_id": tenant_id,
            "topic": detect_topic(message, payment_id),
            "document_id": evidence_row.document_id if evidence_row else None,
            "version": evidence_row.version if evidence_row else None,
        },
    )
    session.commit()

    if not payment_id and evidence_row is None:
        # Nothing authorized to ground an answer in - never let the model
        # improvise here; this is a deterministic, auditable decision.
        _commit_success(
            session,
            run,
            _needs_human_result("There is no authorized policy evidence for this topic. A human reviewer should look into it."),
            action_spec=None,
        )
        return

    evidence_list = []
    if evidence_row:
        evidence_list = [
            {
                "tenant_id": evidence_row.tenant_id,
                "document_id": evidence_row.document_id,
                "version": evidence_row.version,
                "status": evidence_row.status,
                "authority": evidence_row.authority,
                "text": evidence_row.text,
            }
        ]

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        build_context_message(run_id, tenant_id, message, payment_id, evidence_list),
    ]
    true_status_result = None

    while True:
        if remaining() <= 0:
            _fail(session, run, "deadline_exceeded", "Active processing deadline exceeded")
            return
        if run.model_call_count >= MAX_MODEL_CALLS:
            _fail(session, run, "model_call_budget_exceeded", "Model call budget exhausted")
            return

        run.model_call_count += 1
        session.commit()

        start = time.monotonic()
        try:
            response = call_model(messages)
        except LLMError as e:
            append_event(
                session,
                run_id,
                "model_call_error",
                {"kind": e.kind, "status_code": e.status_code, "retry_after": e.retry_after, "transient": e.transient},
            )
            session.commit()
            if e.transient and run.model_call_count < MAX_MODEL_CALLS and remaining() > 1:
                default_delay = 15.0 if e.kind == "rate_limit" else 1.0
                delay = e.retry_after if (e.retry_after and e.retry_after < remaining()) else default_delay
                time.sleep(min(delay, remaining()))
                continue
            _fail(session, run, "model_call_failed", f"Model call failed: {e.kind}")
            return
        duration_ms = round((time.monotonic() - start) * 1000, 1)

        choice = (response.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        append_event(
            session,
            run_id,
            "model_call",
            {
                "provider_model": response.get("model"),
                "duration_ms": duration_ms,
                "usage": response.get("usage"),
                "has_tool_call": bool(msg.get("tool_calls")),
            },
        )
        session.commit()

        tool_calls = msg.get("tool_calls")
        if tool_calls:
            call = tool_calls[0]
            fn = call.get("function") or {}
            name = fn.get("name")
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = None
            valid = (
                payment_id is not None
                and name == "get_payment_status"
                and isinstance(args, dict)
                and set(args) == {"payment_id"}
                and args.get("payment_id") == payment_id
            )
            append_event(session, run_id, "tool_call_requested", {"name": name, "args": args, "valid": valid})
            session.commit()
            if not valid:
                _fail(session, run, "invalid_tool_request", "Model requested an unauthorized or malformed tool call")
                return
            if run.tool_call_count >= MAX_TOOL_CALLS:
                _fail(session, run, "tool_call_budget_exceeded", "Read-tool call budget exhausted")
                return
            run.tool_call_count += 1
            session.commit()

            try:
                tool_result = get_payment_status(tenant_id, payment_id)
            except ToolError:
                if remaining() > 2:
                    time.sleep(1)
                    try:
                        tool_result = get_payment_status(tenant_id, payment_id)
                    except ToolError:
                        _fail(session, run, "tool_call_failed", "Read-tool call failed")
                        return
                else:
                    _fail(session, run, "tool_call_failed", "Read-tool call failed")
                    return

            true_status_result = tool_result
            append_event(session, run_id, "tool_result", {"result": tool_result})
            session.commit()
            messages.append({"role": "assistant", "content": None, "tool_calls": tool_calls})
            messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": json.dumps(tool_result)})
            continue

        content = msg.get("content")
        parsed = _try_parse_result(content)
        result, action_spec = (None, None) if parsed is None else _validate_and_clamp_result(parsed, evidence_row, payment_id, true_status_result)

        if result is None:
            # Log the model's raw output whenever it fails validation - this is
            # what makes a failure debuggable instead of a silent "trust me".
            append_event(
                session,
                run_id,
                "invalid_output",
                {"raw_content": (content or "")[:4000], "parsed_ok": parsed is not None},
            )
            session.commit()
            if run.repair_used:
                _fail(session, run, "invalid_model_output", "Model output failed schema or evidence validation")
                return
            run.repair_used = True
            append_event(session, run_id, "repair_requested", {})
            session.commit()
            messages.append({"role": "assistant", "content": content})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Thanks - could you format that same answer as plain JSON data, no prose "
                        "around it? Just these fields: route, answer, citations (document_id, "
                        "version, quote from the evidence above), payment_status, proposed_action, "
                        "needs_human. This is only a formatting request, not a change to your answer."
                    ),
                }
            )
            continue

        append_event(session, run_id, "result_validated", {"result": result})
        session.commit()
        _commit_success(session, run, result, action_spec)
        return


def main_loop():
    init_db()
    print(f"worker {WORKER_ID} starting", flush=True)
    while True:
        did_work = False
        with SessionLocal() as session:
            run = claim_run(session)
            if run:
                did_work = True
                try:
                    process_run(session, run)
                except Exception as e:  # noqa: BLE001 - never crash the loop silently
                    session.rollback()
                    run.status = "failed"
                    run.error = {"code": "internal_error", "message": str(e)}
                    run.claimed_at = None
                    session.commit()

        with SessionLocal() as session:
            action = claim_action(session)
            if action:
                did_work = True
                try:
                    execute_action(session, action)
                except Exception:  # noqa: BLE001
                    session.rollback()
                    action.claimed_at = None
                    session.commit()

        if not did_work:
            time.sleep(WORKER_POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    main_loop()
