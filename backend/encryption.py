import base64
from functools import lru_cache

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from secrets_manager import get_or_create_secret

SALT = get_or_create_secret("ENCRYPTION_SALT", nbytes=16).encode("utf-8")
MASTER_KEY = get_or_create_secret("MASTER_KEY", nbytes=32)


@lru_cache(maxsize=1)
def _get_fernet() -> Fernet:
    # Derive the key once per process instead of running PBKDF2 (100k iterations)
    # on every single template encryption/decryption.
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=SALT,
        iterations=100000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(MASTER_KEY.encode("utf-8")))
    return Fernet(key)


def encrypt_biometric_template(template_data: str) -> str:
    if not isinstance(template_data, str):
        raise TypeError("Biometric template must be a string")
    return _get_fernet().encrypt(template_data.encode("utf-8")).decode("utf-8")


def decrypt_biometric_template(encrypted_data: str) -> str:
    return _get_fernet().decrypt(encrypted_data.encode("utf-8")).decode("utf-8")
