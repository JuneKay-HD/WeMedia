"""Five-minute, session-revocable, resource-scoped download grants.

The signing key is the server-stored session hash, never embedded in the grant.
"""

import base64
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime

from app.models.workspace import AuthSession, User


def issue_token(row, path: str, *, now=None) -> str:
    payload = {"sid": row.id, "path": path, "exp": int(time.time() if now is None else now) + 300}
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    signature = hmac.new(row.token_hash.encode(), body.encode(), hashlib.sha256).hexdigest()
    return body + "." + signature


def verify_token(session, token: str, path: str):
    try:
        body, signature = token.split(".")
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        row = session.get(AuthSession, payload["sid"])
        if row is None or row.revoked_at is not None:
            return None
        expected = hmac.new(row.token_hash.encode(), body.encode(), hashlib.sha256).hexdigest()
        expiry = (
            row.expires_at.replace(tzinfo=UTC) if row.expires_at.tzinfo is None else row.expires_at
        )
        if not hmac.compare_digest(signature, expected) or payload["path"] != path:
            return None
        if payload["exp"] <= time.time() or expiry <= datetime.now(UTC):
            return None
        user = session.get(User, row.user_id)
        return user if user and user.is_active else None
    except (ValueError, KeyError, TypeError):
        return None
