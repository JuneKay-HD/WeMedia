"""Password hashing, session tokens and constant-time helpers.

Passwords use stdlib PBKDF2-HMAC-SHA256 so no extra dependency is required.
Session tokens are opaque random strings; only their SHA-256 digest is stored,
so a database leak does not expose usable tokens.
"""

import hashlib
import hmac
import secrets

PBKDF2_ITERATIONS = 210_000
PBKDF2_ALGORITHM = "sha256"


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM, password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS
    )
    return f"pbkdf2_{PBKDF2_ALGORITHM}${PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt, digest = stored.split("$", 3)
        if not scheme.startswith("pbkdf2_"):
            return False
        algorithm = scheme.removeprefix("pbkdf2_")
        candidate = hashlib.pbkdf2_hmac(
            algorithm, password.encode("utf-8"), bytes.fromhex(salt), int(iterations)
        )
        return hmac.compare_digest(candidate.hex(), digest)
    except (ValueError, TypeError):
        return False


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
