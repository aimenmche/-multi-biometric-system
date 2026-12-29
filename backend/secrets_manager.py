"""Generation and persistence of local cryptographic secrets.

Secrets come from environment variables when set. Otherwise a random secret is
generated once and persisted in ``DATA_DIR`` (gitignored) with owner-only
permissions where supported, so keys are never hardcoded in source and remain
stable across application restarts.
"""

import os
import secrets
import time

from database import DATA_DIR

_SECRET_FILES = {
    "SECRET_KEY": ".jwt_secret",
    "MASTER_KEY": ".master_key",
    "ENCRYPTION_SALT": ".encryption_salt",
}


def _restrict_permissions(path: str) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        # Windows ACLs are not controlled by POSIX chmod bits.
        pass


def get_or_create_secret(env_var: str, nbytes: int = 32) -> str:
    value = os.getenv(env_var)
    if value and value.strip():
        return value.strip()

    filename = _SECRET_FILES.get(env_var, f".{env_var.lower()}")
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, filename)
    token = secrets.token_hex(nbytes)

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = None
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        fd = None
    except OSError:
        # Filesystem may not support exclusive creation semantics as expected.
        fd = None

    if fd is not None:
        try:
            os.write(fd, token.encode("utf-8"))
        finally:
            os.close(fd)
        _restrict_permissions(path)
        return token

    # Another process created (or is creating) the file: read it back.
    for _ in range(100):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                existing = fh.read().strip()
            if existing:
                return existing
        except OSError:
            pass
        time.sleep(0.01)

    # Last resort if the file could not be read (e.g. unusual filesystem).
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(token)
        _restrict_permissions(path)
    except OSError:
        return token
    return token
