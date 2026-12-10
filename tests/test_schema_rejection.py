from conftest import call, new_request_id


def test_unknown_field_rejected():
    status, _ = call(
        "POST",
        "/v1/runs",
        token="atlas-reader-key",
        json={"request_id": new_request_id(), "message": "hello", "extra_field": "nope"},
    )
    assert status == 400


def test_empty_message_rejected():
    status, _ = call("POST", "/v1/runs", token="atlas-reader-key", json={"request_id": new_request_id(), "message": ""})
    assert status == 400


def test_bad_request_id_characters_rejected():
    status, _ = call(
        "POST",
        "/v1/runs",
        token="atlas-reader-key",
        json={"request_id": "has a space", "message": "hello"},
    )
    assert status == 400


def test_approve_unknown_fields_rejected():
    status, created = call(
        "POST",
        "/v1/runs",
        token="atlas-reviewer-key",
        json={"request_id": new_request_id(), "message": "My payout is held.", "payment_id": "pay_held"},
    )
    assert status in (200, 202)
    status, _ = call(
        "POST",
        f"/v1/runs/{created['run_id']}/approve",
        token="atlas-reviewer-key",
        json={"action_id": "a_x", "payload_hash": "0" * 64, "surprise": True},
    )
    assert status == 400
