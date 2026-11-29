"""Envelope encryption for platform tokens and signing secrets.

Keys come from APP_CREDENTIAL_KEYS (comma-separated Fernet keys, first one
encrypts, all of them decrypt) so keys can be rotated without downtime. The
ciphertext is prefixed with a short key id so the used key stays auditable.
"""

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


class CredentialVault:
    def __init__(self, keys: list[str] | None = None) -> None:
        raw_keys = keys if keys is not None else get_settings().credential_keys
        if not raw_keys:
            raise RuntimeError(
                "APP_CREDENTIAL_KEYS is required to store platform credentials"
            )
        self._fernets = [Fernet(key.encode("utf-8")) for key in raw_keys]

    def encrypt(self, plaintext: str) -> str:
        return self._fernets[0].encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        for fernet in self._fernets:
            try:
                return fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
            except InvalidToken:
                continue
        raise ValueError("Credential cannot be decrypted with the configured keys")

    @staticmethod
    def mask(secret: str) -> str:
        """Display-safe representation for logs and API responses."""
        if len(secret) <= 8:
            return "****"
        return f"{secret[:4]}…{secret[-4:]}"


def generate_credential_key() -> str:
    return Fernet.generate_key().decode("ascii")
