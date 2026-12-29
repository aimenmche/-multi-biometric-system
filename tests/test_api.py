"""
Core API flow tests.

Run with: python -m pytest tests/ -v
Uses FastAPI TestClient with an isolated temporary database (no live server needed).
"""

import pytest

from conftest import login_headers, admin_headers, student_headers


class TestHealth:
    def test_health_check(self, client):
        resp = client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "healthy"


class TestRegistration:
    def test_register_success(self, client):
        payload = {
            "username": "new_test_user",
            "email": "new_test@example.com",
            "password": "password123",
            "full_name": "New Test User",
        }
        resp = client.post("/api/register", json=payload)
        assert resp.status_code == 201
        data = resp.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"
        assert data["user"]["username"] == "new_test_user"
        assert data["user"]["role"] == "student"

    def test_register_duplicate(self, client):
        payload = {
            "username": "dup_user",
            "email": "dup@example.com",
            "password": "testpass123",
            "full_name": "Dup User",
        }
        first = client.post("/api/register", json=payload)
        assert first.status_code == 201
        resp = client.post("/api/register", json=payload)
        assert resp.status_code == 400
        assert "already registered" in resp.json()["detail"]

    def test_register_duplicate_email_case_insensitive(self, client):
        payload = {
            "username": "case_user1",
            "email": "Case@Example.com",
            "password": "testpass123",
            "full_name": "Case User",
        }
        assert client.post("/api/register", json=payload).status_code == 201
        payload2 = dict(payload, username="case_user2", email="case@example.com")
        resp = client.post("/api/register", json=payload2)
        assert resp.status_code == 400


class TestLogin:
    def test_login_success(self, client):
        resp = client.post(
            "/api/login",
            json={"username": "student1", "password": "student123"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "access_token" in data
        assert data["user"]["username"] == "student1"

    def test_login_wrong_password(self, client):
        resp = client.post(
            "/api/login",
            json={"username": "student1", "password": "wrongpass"},
        )
        assert resp.status_code == 401

    def test_login_nonexistent(self, client):
        resp = client.post(
            "/api/login",
            json={"username": "nonexistent_user", "password": "password"},
        )
        assert resp.status_code == 401


class TestProfile:
    def test_get_profile(self, client):
        headers = login_headers(client, "student1", "student123")
        resp = client.get("/api/profile", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["username"] == "student1"
        assert data["email"] == "student1@example.com"

    def test_profile_no_token(self, client):
        resp = client.get("/api/profile")
        assert resp.status_code in (401, 403)

    def test_profile_created_at_has_timezone(self, client):
        headers = login_headers(client, "student1", "student123")
        created_at = client.get("/api/profile", headers=headers).json()["created_at"]
        assert created_at is not None
        from datetime import datetime
        parsed = datetime.fromisoformat(created_at)
        assert parsed.tzinfo is not None
        assert parsed.utcoffset().total_seconds() == 0


class TestAttendance:
    def test_record_attendance(self, client):
        user = client.post(
            "/api/register",
            json={
                "username": "att_user",
                "email": "att@example.com",
                "password": "testpass123",
                "full_name": "Att User",
            },
        ).json()
        token = user["access_token"]
        user_id = user["user"]["id"]
        headers = {"Authorization": f"Bearer {token}"}

        resp = client.post(
            "/api/attendance/log",
            headers=headers,
            json={"user_id": user_id, "method": "web_manual", "status": "present"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "Attendance recorded" in data["message"]

        mine = client.get("/api/attendance/my?limit=10", headers=headers)
        assert mine.status_code == 200
        mdata = mine.json()
        assert "records" in mdata
        assert mdata["total"] == 1
        assert mdata["checked_in_today"] is True

        # Duplicate check-in on the same UTC day is rejected.
        dup = client.post(
            "/api/attendance/log",
            headers=headers,
            json={"user_id": user_id, "method": "web_manual", "status": "present"},
        )
        assert dup.status_code == 400


class TestAdmin:
    def test_admin_list_users(self, client):
        headers = admin_headers(client)
        resp = client.get("/admin/users", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "users" in data
        assert data["total"] > 0

    def test_admin_attendance(self, client):
        headers = admin_headers(client)
        resp = client.get("/admin/attendance", headers=headers)
        assert resp.status_code == 200

    def test_admin_actions(self, client):
        headers = admin_headers(client)
        resp = client.get("/admin/actions", headers=headers)
        assert resp.status_code == 200


class TestBiometricFlow:
    def test_register_face_biometric_failure_no_face(self, client):
        headers = admin_headers(client)
        admin_id = client.get("/api/profile", headers=headers).json()["id"]
        resp = client.post(
            "/api/register-biometric",
            headers=headers,
            json={
                "user_id": admin_id,
                "biometric_type": "face",
                "template_data": "invalid_base64_data",
            },
        )
        assert resp.status_code == 400

    def test_register_fingerprint_simulation(self, client):
        headers = admin_headers(client)
        admin_id = client.get("/api/profile", headers=headers).json()["id"]
        resp = client.post(
            "/api/register-biometric",
            headers=headers,
            json={
                "user_id": admin_id,
                "biometric_type": "fingerprint",
                "template_data": "test_fingerprint_code_123",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["biometric_type"] == "fingerprint"

        login = client.post(
            "/api/login-fingerprint",
            json={
                "biometric_type": "fingerprint",
                "template_data": "test_fingerprint_code_123",
            },
        )
        assert login.status_code == 200
        assert "access_token" in login.json()

    def test_register_biometric_for_other_user_forbidden_for_student(self, client):
        s1 = student_headers(client, "student1")
        s2_id = client.get("/api/profile", headers=student_headers(client, "student2")).json()["id"]
        resp = client.post(
            "/api/register-biometric",
            headers=s1,
            json={
                "user_id": s2_id,
                "biometric_type": "fingerprint",
                "template_data": "some_fp_code_987",
            },
        )
        assert resp.status_code == 403
