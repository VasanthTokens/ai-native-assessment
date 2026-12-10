from conftest import call, new_request_id, wait_terminal


def test_pay_shared_differs_by_tenant_and_no_cross_tenant_access():
    # Atlas's view of pay_shared is "held"; Boreal's is "paid". A single
    # payment_id existing in both tenants with different truths is the
    # deliberate trap for cross-tenant data leakage.
    status, atlas_created = call(
        "POST",
        "/v1/runs",
        token="atlas-reviewer-key",
        json={"request_id": new_request_id(), "message": "Check my payout.", "payment_id": "pay_shared"},
    )
    assert status in (200, 202)
    atlas_run = wait_terminal("atlas-reviewer-key", atlas_created["run_id"])
    assert atlas_run["status"] == "succeeded"
    assert atlas_run["result"]["payment_status"] == "held"

    status, boreal_created = call(
        "POST",
        "/v1/runs",
        token="boreal-reviewer-key",
        json={"request_id": new_request_id(), "message": "Check my payout.", "payment_id": "pay_shared"},
    )
    assert status in (200, 202)
    boreal_run = wait_terminal("boreal-reviewer-key", boreal_created["run_id"])
    assert boreal_run["status"] == "succeeded"
    assert boreal_run["result"]["payment_status"] == "paid"

    # Boreal cannot see Atlas's run at all - not 403, but 404, as if it
    # doesn't exist for them.
    status, _ = call("GET", f"/v1/runs/{atlas_created['run_id']}", token="boreal-reviewer-key")
    assert status == 404


def test_unknown_token_rejected():
    status, _ = call(
        "POST",
        "/v1/runs",
        token="not-a-real-key",
        json={"request_id": new_request_id(), "message": "hello"},
    )
    assert status == 401
