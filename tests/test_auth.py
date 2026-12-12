from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import AppSettings
from app.main import create_app


def make_raw_client(tmp_path: Path) -> TestClient:
    settings = AppSettings(
        root=tmp_path,
        data_dir=tmp_path / "data",
        auto_connect=False,
        dry_run=True,
    )
    return TestClient(create_app(settings))


def test_first_run_setup_login_and_logout(tmp_path):
    with make_raw_client(tmp_path) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/status").status_code == 401
        status = client.get("/api/auth/status").json()
        assert status == {
            "configured": False,
            "authenticated": False,
            "remember": False,
            "expires_at": None,
        }

        short = client.post("/api/auth/setup", json={"password": "short"})
        assert short.status_code == 400

        setup = client.post(
            "/api/auth/setup",
            json={"password": "correct-horse", "remember": True},
        )
        assert setup.status_code == 200
        cookie = setup.headers.get("set-cookie", "")
        assert "pc_session=" in cookie
        assert "Max-Age=" in cookie
        assert "HttpOnly" in cookie

        assert client.get("/api/status").status_code == 200
        assert client.get("/api/auth/status").json()["authenticated"] is True

        client.post("/api/auth/logout")
        assert client.get("/api/status").status_code == 401

        wrong = client.post(
            "/api/auth/login", json={"password": "wrong-password", "remember": True}
        )
        assert wrong.status_code == 401

        login = client.post(
            "/api/auth/login", json={"password": "correct-horse", "remember": True}
        )
        assert login.status_code == 200
        assert client.get("/api/status").status_code == 200

        again = client.post(
            "/api/auth/setup", json={"password": "another-password", "remember": True}
        )
        assert again.status_code == 400


def test_session_cookie_without_remember_is_browser_session(tmp_path):
    with make_raw_client(tmp_path) as client:
        client.post(
            "/api/auth/setup", json={"password": "correct-horse", "remember": True}
        )
        client.post("/api/auth/logout")
        response = client.post(
            "/api/auth/login",
            json={"password": "correct-horse", "remember": False},
        )
        assert response.status_code == 200
        cookie = response.headers.get("set-cookie", "")
        assert "pc_session=" in cookie
        assert "Max-Age=" not in cookie
        session = client.get("/api/auth/session").json()
        assert session["remember"] is False
        assert session["expires_at"]


def test_change_password_rotates_sessions(tmp_path):
    with make_raw_client(tmp_path) as client:
        client.post(
            "/api/auth/setup", json={"password": "correct-horse", "remember": True}
        )
        changed = client.post(
            "/api/auth/password",
            json={
                "current_password": "correct-horse",
                "new_password": "new-correct-horse",
            },
        )
        assert changed.status_code == 200
        assert client.get("/api/status").status_code == 200

        client.post("/api/auth/logout")
        assert (
            client.post(
                "/api/auth/login",
                json={"password": "correct-horse", "remember": True},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/auth/login",
                json={"password": "new-correct-horse", "remember": True},
            ).status_code
            == 200
        )
