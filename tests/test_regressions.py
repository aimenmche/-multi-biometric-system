"""
Security and bug regression tests for the Multi-Biometric Identity System.

Each test verifies a specific vulnerability or defect that existed on `main`.
"""

import base64
import json
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
import pytest
from jose import jwt

import auth
import database
import encryption
import face_recognition_module as face_module
import fingerprint_module as fp_module
import main as main_module
from models import (
    User, BiometricData, AttendanceLog, AdminAction, UserRole,
)
from conftest import admin_headers, student_headers, make_user, login_headers


OLD_JWT_SECRET = "super-secret-key-change-in-production-master-project-2024"
OLD_MASTER_KEY = "master-key-biometric-system-2024"
OLD_SALT = "biometric-system-salt-value"


# ---------------------------------------------------------------------------
# 1. Privilege escalation & role enforcement
# ---------------------------------------------------------------------------

def test_public_registration_cannot_grant_admin(client):
    resp = client.post(
        "/api/register",
        json={
            "username": "eviladmin",
            "email": "eviladmin@example.com",
            "password": "password123",
            "full_name": "Evil Admin",
            "role": "admin",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["user"]["role"] == "student"

    headers = {"Authorization": f"Bearer {data['access_token']}"}
    assert client.get("/admin/users", headers=headers).status_code == 403
    assert client.get("/admin/actions", headers=headers).status_code == 403


def test_admin_can_promote_student_via_admin_endpoint(client):
    reg = make_user(client, "promoteme")
    uid = reg["user"]["id"]
    a_headers = admin_headers(client)

    # new_role is a Form field (multipart/form-data).
    resp = client.put(f"/admin/users/{uid}/role", data={"new_role": "admin"}, headers=a_headers)
    assert resp.status_code == 200

    s_headers = login_headers(client, "promoteme", "password123")
    assert client.get("/admin/users", headers=s_headers).status_code == 200

    # Invalid role values are rejected.
    bad = client.put(f"/admin/users/{uid}/role", data={"new_role": "superuser"}, headers=a_headers)
    assert bad.status_code == 400


def test_jwt_role_claim_does_not_override_db_role(client):
    """Token signed by the server but carrying role='admin' must not grant admin to a student."""
    student = client.get("/api/profile", headers=student_headers(client)).json()
    forged_role = jwt.encode(
        {
            "sub": str(student["id"]),
            "role": "admin",
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),
        },
        auth.SECRET_KEY,
        algorithm="HS256",
    )
    resp = client.get("/admin/users", headers={"Authorization": f"Bearer {forged_role}"})
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# 2. Secrets management & JWT validation
# ---------------------------------------------------------------------------

def test_hardcoded_default_secrets_not_used(client):
    assert auth.SECRET_KEY != OLD_JWT_SECRET
    assert len(auth.SECRET_KEY) >= 32
    assert encryption.MASTER_KEY != OLD_MASTER_KEY
    assert encryption.SALT.decode("utf-8") != OLD_SALT


def test_secrets_persisted_in_data_dir():
    data_dir = Path(os.environ["DATA_DIR"])
    assert (data_dir / ".jwt_secret").read_text(encoding="utf-8").strip() == auth.SECRET_KEY
    assert (data_dir / ".master_key").read_text(encoding="utf-8").strip() == encryption.MASTER_KEY
    assert (data_dir / ".encryption_salt").read_text(encoding="utf-8").strip() == encryption.SALT.decode("utf-8")

    # The three secrets are independent random values.
    assert len({auth.SECRET_KEY, encryption.MASTER_KEY, encryption.SALT.decode("utf-8")}) == 3

    # Re-import / re-read must yield the exact same persisted value (stable across restarts).
    import secrets_manager
    assert secrets_manager.get_or_create_secret("SECRET_KEY") == auth.SECRET_KEY
    assert secrets_manager.get_or_create_secret("MASTER_KEY") == encryption.MASTER_KEY


def test_secret_env_override(monkeypatch):
    import secrets_manager
    monkeypatch.setenv("CUSTOM_TEST_SECRET", "  my-explicit-env-secret  ")
    assert secrets_manager.get_or_create_secret("CUSTOM_TEST_SECRET") == "my-explicit-env-secret"


def test_forged_jwt_with_old_hardcoded_key_rejected(client):
    forged = jwt.encode(
        {
            "sub": "1",
            "role": "admin",
            "exp": datetime.now(timezone.utc) + timedelta(hours=1),
        },
        OLD_JWT_SECRET,
        algorithm="HS256",
    )
    headers = {"Authorization": f"Bearer {forged}"}
    assert client.get("/api/profile", headers=headers).status_code == 401
    assert client.get("/admin/users", headers=headers).status_code == 401


def test_non_integer_sub_claim_returns_401_not_500(client):
    for bad_sub in ["not-an-int", "1.5", "abc", "", "0x10", True, None, 123]:
        token = jwt.encode(
            {"sub": bad_sub, "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
            auth.SECRET_KEY,
            algorithm="HS256",
        )
        resp = client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 401, f"sub={bad_sub!r} gave {resp.status_code} instead of 401"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def test_expired_and_none_alg_tokens_rejected(client):
    expired = jwt.encode(
        {"sub": "1", "exp": datetime.now(timezone.utc) - timedelta(minutes=5)},
        auth.SECRET_KEY,
        algorithm="HS256",
    )
    assert client.get("/api/profile", headers={"Authorization": f"Bearer {expired}"}).status_code == 401

    # Hand-craft an unsigned alg=none token ("alg": "none", trailing empty signature).
    header_b64 = _b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode("utf-8"))
    payload_b64 = _b64url(json.dumps({"sub": "1", "exp": 9999999999}).encode("utf-8"))
    none_alg = f"{header_b64}.{payload_b64}."
    assert client.get("/api/profile", headers={"Authorization": f"Bearer {none_alg}"}).status_code == 401


def test_cors_does_not_allow_arbitrary_origins(client):
    evil = client.get("/api/health", headers={"Origin": "https://evil.example.com"})
    acao = evil.headers.get("access-control-allow-origin")
    assert acao != "*"
    assert acao != "https://evil.example.com"

    good = client.get("/api/health", headers={"Origin": "http://127.0.0.1:8000"})
    assert good.headers.get("access-control-allow-origin") == "http://127.0.0.1:8000"


# ---------------------------------------------------------------------------
# 3. Password hashing & login robustness (bcrypt 72-byte limit, timing)
# ---------------------------------------------------------------------------

def test_bcrypt_72_byte_limit_handled_gracefully(client):
    # Over 72 ASCII bytes -> rejected at registration with 4xx (not 500).
    r_ascii = client.post(
        "/api/register",
        json={"username": "longpw1", "email": "longpw1@example.com", "password": "x" * 80, "full_name": "Long PW"},
    )
    assert r_ascii.status_code in (400, 422)

    # 40 multi-byte chars = 80 UTF-8 bytes (bypasses naive len(password) <= 72 checks).
    r_utf8 = client.post(
        "/api/register",
        json={"username": "longpw2", "email": "longpw2@example.com", "password": "é" * 40, "full_name": "Long PW2"},
    )
    assert r_utf8.status_code in (400, 422)

    # Login with an oversized password must return 401, never HTTP 500 (bcrypt 5 raises ValueError).
    r_login = client.post("/api/login", json={"username": "admin", "password": "x" * 80})
    assert r_login.status_code == 401

    r_login_utf8 = client.post("/api/login", json={"username": "admin", "password": "é" * 40})
    assert r_login_utf8.status_code == 401

    # Exactly 72 UTF-8 bytes still works for both registration and login.
    r72 = client.post(
        "/api/register",
        json={"username": "pw72", "email": "pw72@example.com", "password": "x" * 72, "full_name": "PW72"},
    )
    assert r72.status_code == 201
    assert client.post("/api/login", json={"username": "pw72", "password": "x" * 72}).status_code == 200


def test_verify_password_handles_malformed_hash():
    assert auth.verify_password("secret", "not-a-bcrypt-hash") is False
    assert auth.verify_password("x" * 100, auth.hash_password("y" * 10)) is False


def test_blank_full_name_and_invalid_username_rejected(client):
    r_blank = client.post(
        "/api/register",
        json={"username": "blankname", "email": "bn@example.com", "password": "password123", "full_name": "   "},
    )
    assert r_blank.status_code == 422

    r_baduser = client.post(
        "/api/register",
        json={"username": "bad user<script>", "email": "bu@example.com", "password": "password123", "full_name": "Bad"},
    )
    assert r_baduser.status_code == 422


# ---------------------------------------------------------------------------
# 4. Encryption: PBKDF2 caching & key derivation
# ---------------------------------------------------------------------------

def test_encryption_roundtrip_and_kdf_cached(monkeypatch):
    real_kdf = encryption.PBKDF2HMAC
    calls = {"count": 0}

    class CountingKDF:
        def __init__(self, *args, **kwargs):
            calls["count"] += 1
            self._kdf = real_kdf(*args, **kwargs)

        def derive(self, key_material):
            return self._kdf.derive(key_material)

    encryption._get_fernet.cache_clear()
    monkeypatch.setattr(encryption, "PBKDF2HMAC", CountingKDF)
    try:
        ct1 = encryption.encrypt_biometric_template("template-one")
        ct2 = encryption.encrypt_biometric_template("template-two")
        assert encryption.decrypt_biometric_template(ct1) == "template-one"
        assert encryption.decrypt_biometric_template(ct2) == "template-two"
        assert ct1 != ct2  # Fernet uses random IV per message
        assert calls["count"] == 1, f"PBKDF2 derived {calls['count']} times instead of being cached once"
    finally:
        monkeypatch.setattr(encryption, "PBKDF2HMAC", real_kdf)
        encryption._get_fernet.cache_clear()


def test_encrypt_rejects_non_string():
    with pytest.raises(TypeError):
        encryption.encrypt_biometric_template(12345)


# ---------------------------------------------------------------------------
# 5. Face embedding comparison & fallback descriptor
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "e1,e2",
    [
        ("1,2,3", "1,2,3,4"),          # dimension mismatch
        ("bad,vals", "1,2"),            # unparsable
        ("", "1,2"),                    # empty
        ("nan,0,0", "1,0,0"),           # NaN
        ("inf,0,0", "1,0,0"),           # Inf
        ("0,0,0", "0,0,0"),             # zero vector (division by zero)
        (None, "1,2"),                  # non-string
    ],
)
def test_compare_face_embeddings_errors_return_float_distance(e1, e2):
    is_match, distance = face_module.compare_face_embeddings(e1, e2)
    assert is_match is False
    assert isinstance(distance, float)
    assert math.isfinite(distance)
    assert 0.0 <= distance <= 2.0


def test_compare_face_embeddings_identical_vectors():
    is_match, distance = face_module.compare_face_embeddings("1.0,2.0,3.0", "1.0,2.0,3.0")
    assert is_match is True
    assert isinstance(distance, float)
    assert abs(distance) < 1e-9


def _synthetic_face_pattern() -> np.ndarray:
    """Structured 160x160 face-like layout with coarse features surviving 32x32 downsampling."""
    img = np.full((160, 160), 175, np.float32)
    img[:35, :] = 205          # forehead
    img[40:70, 25:55] = 35     # left eye
    img[40:70, 105:135] = 35   # right eye
    img[70:115, 72:88] = 240   # nose highlight
    img[120:134, 40:120] = 40  # mouth band
    return img


def _other_face_pattern() -> np.ndarray:
    """Different coarse layout (asymmetric features, shifted blocks)."""
    img = np.full((160, 160), 120, np.float32)
    img[15:45, 20:70] = 40     # large left brow shadow
    img[35:75, 110:145] = 45   # lower right dark block
    img[80:130, 30:55] = 235   # off-center bright stripe
    img[110:125, 85:150] = 30  # low right mouth block
    return img


def _fallback_embedding_of(arr: np.ndarray) -> str:
    monkey_target = arr
    orig = face_module._extract_face_region
    face_module._extract_face_region = lambda _b64: monkey_target
    try:
        emb, err = face_module._generate_fallback_embedding("ignored")
        assert err is None and emb is not None
        return emb
    finally:
        face_module._extract_face_region = orig


def test_fallback_descriptor_separates_same_from_different():
    base = _synthetic_face_pattern()
    rng = np.random.default_rng(123)

    base_emb = _fallback_embedding_of(base)
    same_variants = {
        "brighter": np.clip(base * 1.25 + 25, 0, 255).astype(np.uint8),
        "darker": np.clip(base * 0.7 - 15, 0, 255).astype(np.uint8),
        "noisy": np.clip(base + rng.normal(0, 6, base.shape), 0, 255).astype(np.uint8),
    }
    for name, variant in same_variants.items():
        v_emb = _fallback_embedding_of(variant)
        is_match, dist = face_module.compare_face_embeddings(base_emb, v_emb)
        assert isinstance(dist, float)
        assert dist < 0.4, f"same-face {name} distance {dist} too large"
        assert is_match is True

    # Independent random patterns and distinct sinusoids fooled the old pixel-sum fallback.
    r1 = rng.uniform(20, 235, (160, 160)).astype(np.uint8)
    r2 = rng.uniform(20, 235, (160, 160)).astype(np.uint8)
    is_match, dist = face_module.compare_face_embeddings(
        _fallback_embedding_of(r1), _fallback_embedding_of(r2)
    )
    assert not is_match and dist > 0.4, f"independent random patterns matched (dist={dist})"

    x = np.linspace(0, 4 * np.pi, 160).reshape(1, -1)
    y = np.linspace(0, 4 * np.pi, 160).reshape(-1, 1)
    s1 = (127 + 60 * np.sin(x) + 50 * np.cos(2 * y)).astype(np.uint8)
    s2 = (127 + 60 * np.cos(1.5 * x) + 50 * np.sin(3 * y)).astype(np.uint8)
    is_match, dist = face_module.compare_face_embeddings(
        _fallback_embedding_of(s1), _fallback_embedding_of(s2)
    )
    assert not is_match and dist > 0.4, f"distinct sinusoids matched (dist={dist})"

    other_emb = _fallback_embedding_of(_other_face_pattern())
    is_match, dist = face_module.compare_face_embeddings(base_emb, other_emb)
    assert not is_match and dist > 0.4


class _FakeCascade:
    def __init__(self, box=(20, 20, 120, 120)):
        self.box = box

    def empty(self):
        return False

    def detectMultiScale(self, gray, scaleFactor=1.1, minNeighbors=5, minSize=(80, 80)):
        return np.array([self.box])


def _face_png_b64(gray: np.ndarray) -> str:
    bgr = cv2.cvtColor(gray.astype(np.uint8), cv2.COLOR_GRAY2BGR)
    ok, buf = cv2.imencode(".png", bgr)
    assert ok
    return base64.b64encode(buf.tobytes()).decode("ascii")


@pytest.fixture()
def fake_face_pipeline(monkeypatch):
    monkeypatch.setattr(face_module, "face_cascade", _FakeCascade())
    monkeypatch.setattr(face_module, "USE_DEEPFACE", False)
    return face_module


def test_face_enrollment_login_duplicates_and_inactive(client, fake_face_pipeline):
    base_img = _face_png_b64(_synthetic_face_pattern())
    bright_img = _face_png_b64(np.clip(_synthetic_face_pattern() * 1.2 + 20, 0, 255))
    other_img = _face_png_b64(_other_face_pattern())

    # Non-face / malformed base64 rejected with 400 (never 500).
    s1_headers = student_headers(client, "student1")
    s1_id = client.get("/api/profile", headers=s1_headers).json()["id"]
    bad = client.post(
        "/api/register-biometric",
        headers=s1_headers,
        json={"user_id": s1_id, "biometric_type": "face", "template_data": "not-base64!!!"},
    )
    assert bad.status_code == 400

    # Enroll face for student1.
    r_enroll = client.post(
        "/api/register-biometric",
        headers=s1_headers,
        json={"user_id": s1_id, "biometric_type": "face", "template_data": base_img},
    )
    assert r_enroll.status_code == 200

    # Login with a brightened version of the same face -> student1.
    login = client.post(
        "/api/login-face",
        json={"biometric_type": "face", "template_data": bright_img},
    )
    assert login.status_code == 200
    assert login.json()["user"]["id"] == s1_id

    # Another user cannot enroll the same face (409 conflict).
    s2_headers = student_headers(client, "student2")
    s2_id = client.get("/api/profile", headers=s2_headers).json()["id"]
    dup = client.post(
        "/api/register-biometric",
        headers=s2_headers,
        json={"user_id": s2_id, "biometric_type": "face", "template_data": bright_img},
    )
    assert dup.status_code == 409

    # Deactivating student1 prevents face login even with a matching template.
    a_headers = admin_headers(client)
    toggle = client.put(f"/admin/users/{s1_id}/toggle-status", headers=a_headers)
    assert toggle.status_code == 200
    after_deact = client.post(
        "/api/login-face",
        json={"biometric_type": "face", "template_data": base_img},
    )
    assert after_deact.status_code == 401

    # Reactivate and confirm login works again.
    assert client.put(f"/admin/users/{s1_id}/toggle-status", headers=a_headers).status_code == 200
    assert client.post(
        "/api/login-face", json={"biometric_type": "face", "template_data": base_img}
    ).status_code == 200


def test_face_login_rejects_wrong_biometric_type(client, fake_face_pipeline):
    img = _face_png_b64(_synthetic_face_pattern())
    resp = client.post(
        "/api/login-face",
        json={"biometric_type": "fingerprint", "template_data": img},
    )
    assert resp.status_code == 400


def test_template_hash_is_stable_sha256_hex(client):
    s_headers = student_headers(client)
    s_id = client.get("/api/profile", headers=s_headers).json()["id"]
    for _ in range(2):
        resp = client.post(
            "/api/register-biometric",
            headers=s_headers,
            json={"user_id": s_id, "biometric_type": "fingerprint", "template_data": "HASH-CHECK-1"},
        )
        assert resp.status_code == 200

    db = database.SessionLocal()
    try:
        rows = db.query(BiometricData).filter(BiometricData.user_id == s_id).all()
        assert len(rows) == 1  # upsert, not duplicate row per user+type
        assert len(rows[0].template_hash) == 64
        int(rows[0].template_hash, 16)  # valid hex
        # Stored template is encrypted at rest (not plaintext code).
        assert "HASH-CHECK-1" not in rows[0].encrypted_template
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 6. Fingerprint matching & duplicate / inactive handling
# ---------------------------------------------------------------------------

def test_fingerprint_normalization_and_matching():
    f1, err1 = fp_module.extract_fingerprint_features("  FP-CODE-001 \n")
    f2, err2 = fp_module.extract_fingerprint_features("fp-code-001")
    assert err1 is None and err2 is None

    is_match, score = fp_module.match_fingerprint_templates(f1, f2)
    assert is_match is True
    assert score == 1.0
    assert isinstance(score, float)

    # Near-identical code must NOT authenticate (prevents cross-user 1-char collisions).
    f_other, _ = fp_module.extract_fingerprint_features("FP-CODE-002")
    m2, s2 = fp_module.match_fingerprint_templates(f1, f_other)
    assert m2 is False
    assert isinstance(s2, float) and 0.0 <= s2 <= 1.0

    # Completely unrelated codes get a low score and never match.
    f_unrel, _ = fp_module.extract_fingerprint_features("ZZZZZ-9999")
    m3, s3 = fp_module.match_fingerprint_templates(f1, f_unrel)
    assert m3 is False
    assert s3 < 0.5

    # Malformed / empty inputs are handled without raising.
    assert fp_module.match_fingerprint_templates("not json", "{}") == (False, 0.0)
    assert fp_module.match_fingerprint_templates(json.dumps([1]), json.dumps({})) == (False, 0.0)
    empty_feat, empty_err = fp_module.extract_fingerprint_features("   ")
    assert empty_feat is None and empty_err


def test_fingerprint_login_enforces_canonical_exact_match(client):
    s_headers = student_headers(client)
    s_id = client.get("/api/profile", headers=s_headers).json()["id"]
    reg = client.post(
        "/api/register-biometric",
        headers=s_headers,
        json={"user_id": s_id, "biometric_type": "fingerprint", "template_data": "  My-Code-77 "},
    )
    assert reg.status_code == 200

    # Case/whitespace-equivalent canonical code authenticates.
    ok = client.post(
        "/api/login-fingerprint",
        json={"biometric_type": "fingerprint", "template_data": "my-code-77"},
    )
    assert ok.status_code == 200
    assert ok.json()["user"]["id"] == s_id

    # 1-character difference must not authenticate.
    no = client.post(
        "/api/login-fingerprint",
        json={"biometric_type": "fingerprint", "template_data": "my-code-78"},
    )
    assert no.status_code == 401

    # Wrong biometric_type field rejected.
    bad_type = client.post(
        "/api/login-fingerprint",
        json={"biometric_type": "face", "template_data": "my-code-77"},
    )
    assert bad_type.status_code == 400


def test_duplicate_fingerprint_enrollment_blocked(client):
    s1 = student_headers(client, "student1")
    s1_id = client.get("/api/profile", headers=s1).json()["id"]
    assert client.post(
        "/api/register-biometric",
        headers=s1,
        json={"user_id": s1_id, "biometric_type": "fingerprint", "template_data": "SHARED-FP-99"},
    ).status_code == 200

    s2 = student_headers(client, "student2")
    s2_id = client.get("/api/profile", headers=s2).json()["id"]
    dup = client.post(
        "/api/register-biometric",
        headers=s2,
        json={"user_id": s2_id, "biometric_type": "fingerprint", "template_data": "shared-fp-99"},
    )
    assert dup.status_code == 409

    # Original owner can still update/re-enroll their own biometric.
    again = client.post(
        "/api/register-biometric",
        headers=s1,
        json={"user_id": s1_id, "biometric_type": "fingerprint", "template_data": "shared-fp-99"},
    )
    assert again.status_code == 200


def test_deactivated_user_biometric_does_not_block_active_owner(client):
    """
    Simulates a legacy database containing duplicate biometric rows: when one owner
    is deactivated, the active owner's biometric login must still succeed (previously
    the matcher picked the deactivated row first and returned 403 to everyone).
    """
    s1 = student_headers(client, "student1")
    s1_id = client.get("/api/profile", headers=s1).json()["id"]
    assert client.post(
        "/api/register-biometric",
        headers=s1,
        json={"user_id": s1_id, "biometric_type": "fingerprint", "template_data": "LEGACY-SHARED-FP"},
    ).status_code == 200

    s2 = student_headers(client, "student2")
    s2_id = client.get("/api/profile", headers=s2).json()["id"]

    # Directly insert a legacy duplicate row for student2 (bypassing endpoint 409 check).
    db = database.SessionLocal()
    try:
        row1 = db.query(BiometricData).filter(BiometricData.user_id == s1_id).first()
        db.add(
            BiometricData(
                user_id=s2_id,
                biometric_type="fingerprint",
                encrypted_template=row1.encrypted_template,
                template_hash=row1.template_hash,
            )
        )
        db.commit()
    finally:
        db.close()

    # Deactivate student1.
    a_headers = admin_headers(client)
    assert client.put(f"/admin/users/{s1_id}/toggle-status", headers=a_headers).status_code == 200

    # Active student2 must be able to log in and receive student2's token.
    login = client.post(
        "/api/login-fingerprint",
        json={"biometric_type": "fingerprint", "template_data": "LEGACY-SHARED-FP"},
    )
    assert login.status_code == 200
    assert login.json()["user"]["id"] == s2_id

    # Deactivated user's own password login is rejected.
    assert client.post(
        "/api/login", json={"username": "student1", "password": "student123"}
    ).status_code == 403


# ---------------------------------------------------------------------------
# 7. Attendance integrity, authorization, and UTC timestamps
# ---------------------------------------------------------------------------

def test_attendance_rejects_spoofed_method_and_status(client):
    s_headers = student_headers(client)
    s_id = client.get("/api/profile", headers=s_headers).json()["id"]

    bad_method = client.post(
        "/api/attendance/log",
        headers=s_headers,
        json={"user_id": s_id, "method": "totally_fake", "status": "present"},
    )
    assert bad_method.status_code == 400

    bad_status = client.post(
        "/api/attendance/log",
        headers=s_headers,
        json={"user_id": s_id, "method": "web_manual", "status": "hacked"},
    )
    assert bad_status.status_code == 400

    # Student attempting to record non-present status for self -> 403.
    non_present = client.post(
        "/api/attendance/log",
        headers=s_headers,
        json={"user_id": s_id, "method": "web_manual", "status": "late"},
    )
    assert non_present.status_code == 403


def test_student_cannot_spoof_other_user_or_view_summary(client):
    s1 = student_headers(client, "student1")
    s2 = student_headers(client, "student2")
    s2_id = client.get("/api/profile", headers=s2).json()["id"]

    # Student1 tries to log attendance under student2's ID: backend binds to caller.
    resp = client.post(
        "/api/attendance/log",
        headers=s1,
        json={"user_id": s2_id, "method": "web_manual", "status": "present"},
    )
    assert resp.status_code == 200

    my1 = client.get("/api/attendance/my", headers=s1).json()
    my2 = client.get("/api/attendance/my", headers=s2).json()
    assert my1["total"] == 1
    assert my1["records"][0]["user_id"] != s2_id
    assert my2["total"] == 0
    assert my2["checked_in_today"] is False

    # Attendance summary is admin-only.
    assert client.get("/api/attendance/summary", headers=s1).status_code == 403
    a_sum = client.get("/api/attendance/summary", headers=admin_headers(client))
    assert a_sum.status_code == 200
    assert a_sum.json()["total"] == 1


def test_attendance_summary_counts_records_not_status_buckets(client):
    db = database.SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        for uid, status in [(1, "present"), (2, "present"), (3, "late")]:
            db.add(AttendanceLog(user_id=uid, method="web_manual", status=status, timestamp=now))
        db.commit()
    finally:
        db.close()

    summary = client.get("/api/attendance/summary", headers=admin_headers(client)).json()
    assert summary["present"] == 2
    assert summary["late"] == 1
    assert summary["total"] == 3  # sum of counts, not len(summary) == 2


def test_attendance_timestamps_are_utc_aware_even_for_legacy_naive_rows(client):
    s_headers = student_headers(client)
    s_id = client.get("/api/profile", headers=s_headers).json()["id"]

    # Simulate a legacy SQLite row with naive UTC timestamp from CURRENT_TIMESTAMP.
    naive_now = datetime.now(timezone.utc).replace(tzinfo=None)
    db = database.SessionLocal()
    try:
        db.add(AttendanceLog(user_id=s_id, method="web_manual", status="present", timestamp=naive_now))
        db.commit()
    finally:
        db.close()

    resp = client.get("/api/attendance/my", headers=s_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["checked_in_today"] is True
    ts = data["records"][0]["timestamp"]
    parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None and parsed.utcoffset() == timedelta(0)

    # Date filter uses UTC calendar day consistently with stored UTC timestamp.
    today_utc = datetime.now(timezone.utc).date().isoformat()
    a_headers = admin_headers(client)
    by_today = client.get(f"/api/attendance/summary?date_str={today_utc}", headers=a_headers).json()
    assert by_today["total"] == 1
    yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    by_yesterday = client.get(f"/api/attendance/summary?date_str={yesterday}", headers=a_headers).json()
    assert by_yesterday["total"] == 0

    # Invalid date string -> 400, not 500.
    bad_date = client.get("/api/attendance/summary?date_str=not-a-date", headers=a_headers)
    assert bad_date.status_code == 400


def test_admin_biometric_summary_endpoint(client):
    s = student_headers(client)
    assert client.get("/admin/biometrics/summary", headers=s).status_code == 403

    a = admin_headers(client)
    assert client.get("/admin/biometrics/summary", headers=a).json()["total"] == 0

    s_id = client.get("/api/profile", headers=s).json()["id"]
    client.post(
        "/api/register-biometric",
        headers=s,
        json={"user_id": s_id, "biometric_type": "fingerprint", "template_data": "FP-SUMMARY-1"},
    )
    assert client.get("/admin/biometrics/summary", headers=a).json()["total"] == 1


# ---------------------------------------------------------------------------
# 8. Admin settings actually control matching thresholds
# ---------------------------------------------------------------------------

def test_admin_settings_permissions_validation_and_enforcement(client, monkeypatch):
    s = student_headers(client)
    assert client.get("/admin/settings", headers=s).status_code == 403
    assert client.put(
        "/admin/settings",
        headers=s,
        json={"face_threshold": 0.5, "fingerprint_threshold": 0.5},
    ).status_code == 403

    a = admin_headers(client)
    initial = client.get("/admin/settings", headers=a)
    assert initial.status_code == 200
    assert initial.json() == {"face_threshold": 0.4, "fingerprint_threshold": 0.75}

    # Invalid threshold values rejected.
    assert client.put(
        "/admin/settings",
        headers=a,
        json={"face_threshold": -0.1, "fingerprint_threshold": 0.8},
    ).status_code == 422

    # Face threshold now governs /api/login-face.
    vectors = {
        "vec_a": "1,0,0",
        # cosine distance to [1,0,0] is 1 - 0.984 = 0.016
        "vec_near": f"{math.cos(0.1)}, {math.sin(0.1)}, 0",
    }
    monkeypatch.setattr(main_module, "detect_face", lambda _b64: (True, []))
    monkeypatch.setattr(
        main_module,
        "generate_face_embedding",
        lambda b64: (vectors[b64], None) if b64 in vectors else (None, "unknown label"),
    )

    s_id = client.get("/api/profile", headers=s).json()["id"]
    assert client.post(
        "/api/register-biometric",
        headers=s,
        json={"user_id": s_id, "biometric_type": "face", "template_data": "vec_a"},
    ).status_code == 200

    # Default threshold 0.4 accepts vec_near (distance ~0.005).
    r_default = client.post("/api/login-face", json={"biometric_type": "face", "template_data": "vec_near"})
    assert r_default.status_code == 200

    # Tighten face threshold to 0.001 via server settings -> vec_near must now fail.
    upd = client.put(
        "/admin/settings",
        headers=a,
        json={"face_threshold": 0.001, "fingerprint_threshold": 0.9},
    )
    assert upd.status_code == 200
    assert client.get("/admin/settings", headers=a).json()["face_threshold"] == 0.001

    r_strict = client.post("/api/login-face", json={"biometric_type": "face", "template_data": "vec_near"})
    assert r_strict.status_code == 401

    # Exact vector still matches and audit log recorded the settings change.
    assert client.post(
        "/api/login-face", json={"biometric_type": "face", "template_data": "vec_a"}
    ).status_code == 200
    actions = client.get("/admin/actions", headers=a).json()
    assert any(x["action"] == "update_settings" for x in actions)


# ---------------------------------------------------------------------------
# 9. Admin lifecycle operations & atomic audit logging
# ---------------------------------------------------------------------------

def test_admin_delete_user_removes_access_and_writes_audit(client):
    reg = make_user(client, "deleteme", password="password123")
    uid = reg["user"]["id"]
    user_tok = reg["access_token"]
    a_headers = admin_headers(client)

    resp = client.delete(f"/admin/users/{uid}", headers=a_headers)
    assert resp.status_code == 200
    assert client.get(f"/admin/users/{uid}", headers=a_headers).status_code == 404
    # Deleted user's existing token no longer works.
    assert client.get("/api/profile", headers={"Authorization": f"Bearer {user_tok}"}).status_code == 401

    actions = client.get("/admin/actions", headers=a_headers).json()
    matching = [a for a in actions if a["action"] == "delete_user" and a["target_user_id"] == uid]
    assert len(matching) == 1
    assert "deleteme" in (matching[0]["details"] or "")

    # Deleting non-existent user -> 404; self-delete -> 400.
    assert client.delete(f"/admin/users/{uid}", headers=a_headers).status_code == 404
    admin_id = client.get("/api/profile", headers=a_headers).json()["id"]
    assert client.delete(f"/admin/users/{admin_id}", headers=a_headers).status_code == 400
