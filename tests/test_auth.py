
import os as _slotlock_os
def test_register_and_me(client):
    r = client.post(
        "/api/auth/register",
        json={"email": "new@example.org", "password": _slotlock_os.environ["SLOTLOCK_TEST_REGISTRATION_PASSWORD"], "full_name": "New User"},
    )
    assert r.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"login_id": "new@example.org", "password": _slotlock_os.environ["SLOTLOCK_TEST_REGISTRATION_PASSWORD"]},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "new@example.org"


def test_refresh_rotates_session_and_logout_revokes_it(client):
    """재발급은 세션을 교체하고 로그아웃은 세션을 무효화한다."""
    login = client.post(
        "/api/auth/login",
        json={"login_id": "u1@example.org", "password": _slotlock_os.environ["SLOTLOCK_TEST_STUDENT_PASSWORD"]},
    )
    assert login.status_code == 200
    csrf_token = client.cookies.get("csrf_token")
    refresh = client.post("/api/auth/refresh", headers={"X-CSRF-Token": csrf_token})
    assert refresh.status_code == 200
    rotated_csrf_token = client.cookies.get("csrf_token")
    assert rotated_csrf_token != csrf_token

    logout = client.post("/api/auth/logout", headers={"X-CSRF-Token": rotated_csrf_token})
    assert logout.status_code == 204

    expired_session = client.post("/api/auth/refresh", headers={"X-CSRF-Token": rotated_csrf_token})
    assert expired_session.status_code == 401


def test_refresh_rejects_invalid_csrf_token(client):
    """유효하지 않은 CSRF 토큰으로는 재발급할 수 없다."""
    login = client.post(
        "/api/auth/login",
        json={"login_id": "u1@example.org", "password": _slotlock_os.environ["SLOTLOCK_TEST_STUDENT_PASSWORD"]},
    )
    assert login.status_code == 200

    refresh = client.post("/api/auth/refresh", headers={"X-CSRF-Token": "invalid"})
    assert refresh.status_code == 403


def test_spaces_require_auth(client):
    r = client.get("/api/spaces")
    assert r.status_code == 401
