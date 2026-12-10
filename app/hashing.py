import hashlib
import json
from typing import Optional


def canonical_json(obj) -> str:
    """Deterministic JSON encoding: sorted keys, no extra whitespace."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def action_payload_hash(tenant_id: str, type_: str, payment_id: str, reason: str) -> str:
    """Hash of the frozen, immutable action arguments. Never recomputed from later
    model text once an action row has been created - this is the whole point: it
    lets /approve bind the human's approval to the exact thing that was proposed.
    """
    payload = {
        "type": type_,
        "tenant_id": tenant_id,
        "payment_id": payment_id,
        "reason": reason,
    }
    return sha256_hex(canonical_json(payload))


def run_fingerprint(message: str, payment_id: Optional[str]) -> str:
    """Deterministic fingerprint of the business inputs of a run request, used to
    detect a conflicting reuse of the same (tenant, request_id) idempotency key.
    payment_id is only ever None here because it was omitted by the client -
    an explicit null is rejected as malformed before this is ever called.
    """
    payload = {"message": message, "payment_id": payment_id}
    return sha256_hex(canonical_json(payload))
