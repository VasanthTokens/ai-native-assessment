import re
from typing import Optional, Tuple

from fastapi import HTTPException

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PAYMENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ALLOWED_CONTROL = {"\n", "\r", "\t"}


def _bad_request(message: str):
    raise HTTPException(status_code=400, detail={"code": "bad_request", "message": message})


def _has_disallowed_control_chars(s: str) -> bool:
    return any((ord(ch) < 0x20 and ch not in _ALLOWED_CONTROL) for ch in s)


def validate_run_request(body: dict) -> Tuple[str, str, Optional[str]]:
    """Returns (request_id, message, payment_id). Raises 400 HTTPException on
    any schema violation, per API_CONTRACT.md's POST /v1/runs rules.
    """
    if not isinstance(body, dict):
        _bad_request("body must be a JSON object")
    allowed = {"request_id", "message", "payment_id"}
    extra = set(body) - allowed
    if extra:
        _bad_request(f"unknown fields: {sorted(extra)}")

    request_id = body.get("request_id")
    if not isinstance(request_id, str) or not _REQUEST_ID_RE.match(request_id):
        _bad_request("request_id must be 1-64 ASCII letters/digits/underscore/hyphen")

    message = body.get("message")
    if not isinstance(message, str) or len(message) == 0:
        _bad_request("message must be a nonempty string")
    if len(message) > 12_000:
        _bad_request("message exceeds 12000 code points")
    if _has_disallowed_control_chars(message):
        _bad_request("message contains disallowed control characters")

    payment_id = None
    if "payment_id" in body:
        payment_id = body["payment_id"]
        if not isinstance(payment_id, str) or not _PAYMENT_ID_RE.match(payment_id):
            _bad_request("payment_id must be 1-64 ASCII letters/digits/underscore/hyphen")

    return request_id, message, payment_id


def validate_approve_request(body: dict) -> Tuple[str, str]:
    if not isinstance(body, dict):
        _bad_request("body must be a JSON object")
    allowed = {"action_id", "payload_hash"}
    extra = set(body) - allowed
    if extra:
        _bad_request(f"unknown fields: {sorted(extra)}")
    action_id = body.get("action_id")
    payload_hash = body.get("payload_hash")
    if not isinstance(action_id, str) or not action_id:
        _bad_request("action_id must be a nonempty string")
    if not isinstance(payload_hash, str) or not payload_hash:
        _bad_request("payload_hash must be a nonempty string")
    return action_id, payload_hash
