from typing import Optional

from sqlalchemy.orm import Session

from .db import PolicyDocument

# Deterministic keyword routing. Keyword/SQL retrieval is explicitly acceptable
# per the brief as long as it retrieves and grounds correctly - this keeps
# topic selection auditable and independent of anything the model says.
_ACCOUNT_KEYWORDS = ["bank", "account"]
_FEES_KEYWORDS = ["fee", "percentage", "charge", "deduct", "waiv"]


def detect_topic(message: str, payment_id: Optional[str]) -> Optional[str]:
    if payment_id:
        return "payout-policy"
    text = message.lower()
    if any(k in text for k in _ACCOUNT_KEYWORDS):
        return "account-policy"
    if any(k in text for k in _FEES_KEYWORDS):
        return "fees-policy"
    return None


def retrieve_active_policy(session: Session, tenant_id: str, message: str, payment_id: Optional[str]):
    """Return the single active, authority=policy document for this tenant's
    topic, or None. Never returns superseded or untrusted (authority != policy)
    documents - those are excluded by this query, not by hoping the model
    ignores them.
    """
    topic = detect_topic(message, payment_id)
    if topic is None:
        return None
    row = (
        session.query(PolicyDocument)
        .filter(
            PolicyDocument.tenant_id == tenant_id,
            PolicyDocument.document_id == topic,
            PolicyDocument.status == "active",
            PolicyDocument.authority == "policy",
        )
        .one_or_none()
    )
    return row
