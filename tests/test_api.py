from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import AppSettings
from app.main import create_app


def make_client(tmp_path: Path) -> TestClient:
    settings = AppSettings(
        root=tmp_path,
        data_dir=tmp_path / "data",
        auto_connect=False,
        dry_run=True,
    )
    app = create_app(settings)
    client = TestClient(app)
    response = client.post(
        "/api/auth/setup",
        json={"password": "test-password", "remember": True},
    )
    assert response.status_code == 200
    return client


def test_web_workflow(tmp_path):
    with make_client(tmp_path) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/status").json()["pending"]["count"] == 0

        response = client.post(
            "/api/pending/upload",
            files={"files": ("说明书.txt", b"hello print", "text/plain")},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["added"] == 1
        assert payload["count"] == 1

        pending = client.get("/api/pending").json()
        file_id = pending["items"][0]["id"]
        download = client.get(f"/api/files/pending/{file_id}")
        assert download.status_code == 200
        assert download.content == b"hello print"

        print_response = client.post("/api/print")
        assert print_response.status_code == 200
        job = print_response.json()["job"]
        assert job["total"] == 1

        finished = None
        for _ in range(100):
            jobs = client.get("/api/jobs").json()["jobs"]
            if jobs and jobs[0]["status"] != "printing":
                finished = jobs[0]
                break
            time.sleep(0.03)
        assert finished is not None
        assert finished["status"] == "completed"
        assert finished["printed"] == 1
        assert client.get("/api/pending").json()["count"] == 0
        assert not any((tmp_path / "data" / "files").iterdir())
        assert client.get(f"/api/files/pending/{file_id}").status_code == 404


def test_blacklist_api(tmp_path):
    with make_client(tmp_path) as client:
        added = client.post(
            "/api/blacklist", json={"user_id": "bad-user", "name": "广告账号"}
        )
        assert added.status_code == 200
        assert added.json()["item"]["user_id"] == "bad-user"
        items = client.get("/api/blacklist").json()["items"]
        assert [item["user_id"] for item in items] == ["bad-user"]

        removed = client.delete("/api/blacklist/bad-user")
        assert removed.status_code == 200
        assert client.get("/api/blacklist").json()["items"] == []
        assert client.delete("/api/blacklist/bad-user").status_code == 404


def test_settings_validation_and_qq_reconnect_error(tmp_path):
    with make_client(tmp_path) as client:
        assert client.put("/api/settings", json={"max_files": 0}).status_code == 400
        updated = client.put(
            "/api/settings", json={"max_files": 9, "keywords": {"list": ["待打印"]}}
        )
        assert updated.status_code == 200
        assert updated.json()["max_files"] == 9
        assert updated.json()["keywords"]["list"] == ["待打印"]
        assert client.post("/api/qq/reconnect").status_code == 400
        assert client.get("/api/printers").status_code == 200

        partial = client.put(
            "/api/settings",
            json={
                "private_access_mode": "whitelist",
                "private_allowed_members": ["user-a"],
                "group_access_mode": "blacklist",
            },
        )
        assert partial.status_code == 200
        assert partial.json()["max_files"] == 9
        assert partial.json()["private_access_mode"] == "whitelist"
        assert partial.json()["private_allowed_members"] == ["user-a"]
        assert partial.json()["group_access_mode"] == "blacklist"
        assert (
            client.put("/api/settings", json={"group_access_mode": "nope"}).status_code
            == 400
        )
