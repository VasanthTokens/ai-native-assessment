import json
from pathlib import Path
from typing import Optional

from fastapi import Header, HTTPException

from .config import DATA_DIR

_tokens = None


def _load_tokens():
    global _tokens
    if _tokens is None:
        path = Path(DATA_DIR) / "auth.json"
        _tokens = json.loads(path.read_text())
    return _tokens


class Identity:
    def __init__(self, tenant_id: str, role: str):
        self.tenant_id = tenant_id
        self.role = role


def authenticate(authorization: Optional[str] = Header(default=None)) -> Identity:
    """Never trust a body field, query field, model output or X-Tenant-ID header
    to select a tenant - the tenant and role are derived purely from this token.
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail={"code": "unauthorized", "message": "Missing bearer token"})
    token = authorization[len("Bearer ") :]
    info = _load_tokens().get(token)
    if not info:
        raise HTTPException(status_code=401, detail={"code": "unauthorized", "message": "Unknown credential"})
    return Identity(tenant_id=info["tenant_id"], role=info["role"])


def require_reviewer(identity: Identity) -> None:
    if identity.role != "reviewer":
        raise HTTPException(status_code=403, detail={"code": "forbidden", "message": "Reviewer role required"})
