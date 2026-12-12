from __future__ import annotations

import sqlite3

from app.db import Database


def test_pending_limit_and_order(tmp_path):
    db = Database(tmp_path / "test.db")
    first = {
        "id": "a",
        "user_id": "u1",
        "user_name": "甲",
        "original_name": "a.pdf",
        "stored_name": "a.pdf",
        "mime": "application/pdf",
        "size": 3,
        "source": "qq",
    }
    second = {**first, "id": "b", "user_id": "u2", "original_name": "b.jpg", "stored_name": "b.jpg"}
    third = {**first, "id": "c", "original_name": "c.txt", "stored_name": "c.txt"}

    assert db.add_pending(first, 2) == (True, 1)
    assert db.add_pending(second, 2) == (True, 2)
    assert db.add_pending(third, 2) == (False, 2)

    items = db.list_pending()
    assert [item["original_name"] for item in items] == ["a.pdf", "b.jpg"]
    assert db.delete_pending("a")["original_name"] == "a.pdf"
    assert db.count_pending() == 1


def test_old_messages_table_gets_sender_columns(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE messages ("
        "id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, role TEXT NOT NULL, "
        "content TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'text', "
        "attachment TEXT, created_at TEXT NOT NULL, external_id TEXT UNIQUE, "
        "status TEXT NOT NULL DEFAULT 'sent', error TEXT)"
    )
    conn.commit()
    conn.close()

    Database(path)
    conn = sqlite3.connect(path)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(messages)")}
    conn.close()
    assert {"sender_id", "sender_name"} <= columns


def test_messages_deduplicate_and_reply_context(tmp_path):
    db = Database(tmp_path / "test.db")
    db.upsert_conversation("u1", "张三")
    message = {
        "id": "m1",
        "role": "user",
        "content": "hi",
        "external_id": "qq:1",
    }
    saved, inserted = db.add_message("u1", message)
    assert inserted and saved["content"] == "hi"
    _, inserted_again = db.add_message("u1", {**message, "id": "m2"})
    assert inserted_again is False
    assert len(db.get_messages("u1")) == 1

    db.set_reply_context("u1", "qq-message")
    claims = [db.claim_reply_context("u1") for _ in range(6)]
    assert claims[0] == ("qq-message", 1)
    assert claims[4] == ("qq-message", 5)
    assert claims[5] == (None, 1)


def test_create_job_moves_pending_atomically(tmp_path):
    db = Database(tmp_path / "test.db")
    for index, name in enumerate(["one.pdf", "two.png"], start=1):
        db.add_pending(
            {
                "id": f"id{index}",
                "user_id": "u1",
                "user_name": "甲",
                "original_name": name,
                "stored_name": f"s{index}-{name}",
                "mime": "application/pdf",
                "size": index,
                "source": "qq",
            },
            max_files=5,
        )
    job = db.create_print_job(
        requester_id="u1",
        requester_name="甲",
        source="qq",
        options={"copies": 1},
    )
    assert job is not None
    assert job["total"] == 2
    assert [item["name"] for item in job["items"]] == ["one.pdf", "two.png"]
    assert [item["user_name"] for item in job["items"]] == ["甲", "甲"]
    assert db.count_pending() == 0

    try:
        db.create_print_job(
            requester_id="u1", requester_name="甲", source="qq", options={}
        )
    except RuntimeError as exc:
        assert "空" in str(exc) or "进行" in str(exc)
    else:
        raise AssertionError("empty queue should not create a job")
