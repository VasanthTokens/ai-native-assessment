import httpx

from .config import TOOL_API_KEY, TOOL_BASE_URL


class ToolError(Exception):
    def __init__(self, status_code, body=None, transient=True):
        super().__init__(f"tool error {status_code}: {body}")
        self.status_code = status_code
        self.body = body
        # transient: worth retrying (network/5xx/429). Not transient: a real
        # rejection (e.g. 409 payload conflict) that retrying won't fix.
        self.transient = transient


def _headers(extra=None):
    h = {"Authorization": f"Bearer {TOOL_API_KEY}"}
    if extra:
        h.update(extra)
    return h


def get_payment_status(tenant_id: str, payment_id: str) -> dict:
    """GET /v1/payments/{payment_id}?tenant_id=... - tenant is always the
    server-authenticated tenant, never anything the model/args supplied.
    """
    url = f"{TOOL_BASE_URL}/v1/payments/{payment_id}"
    try:
        with httpx.Client(timeout=10.0) as client:
            r = client.get(url, params={"tenant_id": tenant_id}, headers=_headers())
    except httpx.HTTPError as e:
        raise ToolError(0, str(e), transient=True)
    if r.status_code in (200, 404):
        return _safe_json(r)
    if r.status_code == 429:
        raise ToolError(429, _safe_json(r), transient=True)
    raise ToolError(r.status_code, _safe_json(r), transient=r.status_code >= 500)


def create_followup(tenant_id: str, payment_id: str, reason: str, action_id: str, idempotency_key: str) -> dict:
    url = f"{TOOL_BASE_URL}/v1/followups"
    body = {"tenant_id": tenant_id, "payment_id": payment_id, "reason": reason, "action_id": action_id}
    try:
        with httpx.Client(timeout=10.0) as client:
            r = client.post(url, json=body, headers=_headers({"Idempotency-Key": idempotency_key}))
    except httpx.HTTPError as e:
        # Includes the deliberate commit_then_disconnect fault: the socket
        # closes after the gateway already durably committed the receipt.
        # Safe to retry - same key + same canonical payload returns the
        # existing receipt instead of creating a second one.
        raise ToolError(0, str(e), transient=True)
    if r.status_code in (200, 201):
        return _safe_json(r)
    if r.status_code == 409:
        raise ToolError(409, _safe_json(r), transient=False)
    raise ToolError(r.status_code, _safe_json(r), transient=r.status_code >= 500 or r.status_code == 429)


def get_followup_receipt(tenant_id: str, idempotency_key: str):
    url = f"{TOOL_BASE_URL}/v1/followups/{idempotency_key}"
    with httpx.Client(timeout=10.0) as client:
        r = client.get(url, params={"tenant_id": tenant_id}, headers=_headers())
    if r.status_code == 200:
        return _safe_json(r)
    return None


def _safe_json(r):
    try:
        return r.json()
    except ValueError:
        return {"status_code": r.status_code}
