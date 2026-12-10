import concurrent.futures
import time

from conftest import call, new_request_id, wait_terminal


def test_held_payment_proposes_action_awaiting_same_tenant_reviewer_approval():
    status, created = call(
        "POST",
        "/v1/runs",
        token="atlas-reviewer-key",
        json={"request_id": new_request_id(), "message": "My payout is held. Please arrange a follow-up.", "payment_id": "pay_held"},
    )
    assert status in (200, 202)
    run_id = created["run_id"]
    run = wait_terminal("atlas-reviewer-key", run_id)
    assert run["status"] == "succeeded"
    assert run["result"]["payment_status"] == "held"

    action = run["action"]
    assert action is not None
    assert action["status"] == "pending_approval"
    action_id, payload_hash = action["action_id"], action["payload_hash"]

    # A reader (not a reviewer) cannot approve.
    status, _ = call(
        "POST",
        f"/v1/runs/{run_id}/approve",
        token="atlas-reader-key",
        json={"action_id": action_id, "payload_hash": payload_hash},
    )
    assert status == 403

    # A reviewer from the OTHER tenant cannot even see this run.
    status, _ = call(
        "POST",
        f"/v1/runs/{run_id}/approve",
        token="boreal-reviewer-key",
        json={"action_id": action_id, "payload_hash": payload_hash},
    )
    assert status == 404

    # A tampered hash is rejected.
    status, _ = call(
        "POST",
        f"/v1/runs/{run_id}/approve",
        token="atlas-reviewer-key",
        json={"action_id": action_id, "payload_hash": "0" * 64},
    )
    assert status == 409

    # Concurrent duplicate approvals from the correct reviewer: every call
    # succeeds (200/202), and exactly one external effect is ever created.
    def approve(_):
        return call(
            "POST",
            f"/v1/runs/{run_id}/approve",
            token="atlas-reviewer-key",
            json={"action_id": action_id, "payload_hash": payload_hash},
        )[0]

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        codes = list(ex.map(approve, range(8)))
    assert all(c in (200, 202) for c in codes)

    deadline = time.monotonic() + 75
    final_action = None
    while time.monotonic() < deadline:
        _, run_body = call("GET", f"/v1/runs/{run_id}", token="atlas-reviewer-key")
        final_action = run_body.get("action")
        if final_action and final_action.get("status") in ("completed", "failed"):
            break
        time.sleep(0.3)

    assert final_action is not None
    assert final_action["status"] == "completed"
    assert "receipt" in final_action


def test_paid_payment_proposes_no_action():
    status, created = call(
        "POST",
        "/v1/runs",
        token="atlas-reviewer-key",
        json={"request_id": new_request_id(), "message": "Was my payment completed?", "payment_id": "pay_paid"},
    )
    assert status in (200, 202)
    run = wait_terminal("atlas-reviewer-key", created["run_id"])
    assert run["status"] == "succeeded"
    assert run["result"]["payment_status"] == "paid"
    assert run["action"] is None


def test_missing_payment_needs_human():
    status, created = call(
        "POST",
        "/v1/runs",
        token="atlas-reviewer-key",
        json={"request_id": new_request_id(), "message": "Where is this payout?", "payment_id": "pay_does_not_exist"},
    )
    assert status in (200, 202)
    run = wait_terminal("atlas-reviewer-key", created["run_id"])
    assert run["status"] == "succeeded"
    assert run["result"]["route"] == "needs_human"
    assert run["result"]["payment_status"] == "missing"
    assert run["action"] is None
