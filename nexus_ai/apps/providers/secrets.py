import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from apps.auth.config import auth_settings


def _cipher() -> Fernet:
    key = hashlib.sha256(auth_settings.SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_provider_secret(value: str) -> str:
    return _cipher().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_provider_secret(value: str) -> str:
    try:
        return _cipher().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, ValueError) as exc:
        raise ValueError("Stored provider credential cannot be decrypted.") from exc
