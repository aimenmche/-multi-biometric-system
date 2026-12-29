"""
Shared pytest fixtures.

All backend modules are imported against an isolated temporary SQLite database
and temporary DATA_DIR so tests never touch ``backend/data`` or a live server.
"""

import os
import sys
import tempfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"

# Must be configured BEFORE importing any backend module.
_SESSION_TMP = Path(tempfile.mkdtemp(prefix="bio_pytest_session_"))
_DATA_DIR = _SESSION_TMP / "data"
_DATA_DIR.mkdir(parents=True, exist_ok=True)
os.environ["DATA_DIR"] = str(_DATA_DIR)
os.environ["DATABASE_URL"] = f"sqlite:///{(_DATA_DIR / 'test.db').as_posix()}"
for _secret_var in ("SECRET_KEY", "MASTER_KEY", "ENCRYPTION_SALT"):
    os.environ.pop(_secret_var, None)

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import logging  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

logging.getLogger("httpx").setLevel(logging.WARNING)

from database import engine, SessionLocal  # noqa: E402
from models import (  # noqa: E402
    User, BiometricData, AttendanceLog, AdminAction, UserRole,
)
try:  # SystemSetting does not exist on the unpatched `main` branch.
    from models import SystemSetting  # noqa: E402
except ImportError:  # pragma: no cover - only used when verifying tests fail on main
    SystemSetting = None
from auth import hash_password  # noqa: E402
import main as main_module  # noqa: E402


# Pre-compute seed password hashes once so per-test DB resets stay fast.
_SEED_HASHES = {
    "admin": hash_password("admin123"),
    "student1": hash_password("student123"),
    "student2": hash_password("student123"),
}

SEED_USERS = {
    "admin": {
        "username": "admin",
        "email": "admin@biometric-system.com",
        "password": "admin123",
        "full_name": "System Administrator",
        "role": UserRole.ADMIN.value,
    },
    "student1": {
        "username": "student1",
        "email": "student1@example.com",
        "password": "student123",
        "full_name": "Test Student",
        "role": UserRole.STUDENT.value,
    },
    "student2": {
        "username": "student2",
        "email": "student2@example.com",
        "password": "student123",
        "full_name": "Another Student",
        "role": UserRole.STUDENT.value,
    },
}


def reset_database() -> None:
    db = SessionLocal()
    try:
        models_to_clear = [AdminAction, AttendanceLog, BiometricData]
        if SystemSetting is not None:
            models_to_clear.append(SystemSetting)
        models_to_clear.append(User)
        for model in models_to_clear:
            db.query(model).delete(synchronize_session=False)
        db.commit()
        for key, info in SEED_USERS.items():
            db.add(
                User(
                    username=info["username"],
                    email=info["email"],
                    hashed_password=_SEED_HASHES[key],
                    full_name=info["full_name"],
                    role=info["role"],
                    is_active=1,
                )
            )
        db.commit()
    finally:
        db.close()


@pytest.fixture(scope="session", autouse=True)
def _cleanup_session_temp_dir():
    yield
    engine.dispose()
    import shutil
    shutil.rmtree(_SESSION_TMP, ignore_errors=True)


@pytest.fixture(autouse=True)
def clean_state():
    reset_database()
    yield
    reset_database()


@pytest.fixture()
def client():
    # raise_server_exceptions=False ensures unexpected exceptions surface as
    # HTTP 500 status codes so tests fail on assertions rather than tracebacks.
    return TestClient(main_module.app, raise_server_exceptions=False)


def login_headers(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/login", json={"username": username, "password": password})
    assert resp.status_code == 200, f"Login failed for {username}: {resp.text}"
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def admin_headers(client: TestClient) -> dict:
    return login_headers(client, "admin", "admin123")


def student_headers(client: TestClient, username: str = "student1") -> dict:
    return login_headers(client, username, "student123")


def make_user(client: TestClient, username: str, password: str = "password123", extra: dict = None) -> dict:
    payload = {
        "username": username,
        "email": f"{username}@example.com",
        "password": password,
        "full_name": f"User {username}",
    }
    if extra:
        payload.update(extra)
    resp = client.post("/api/register", json=payload)
    assert resp.status_code == 201, f"Register failed: {resp.text}"
    return resp.json()


@pytest.fixture()
def helpers():
    return {
        "login_headers": login_headers,
        "admin_headers": admin_headers,
        "student_headers": student_headers,
        "make_user": make_user,
    }
