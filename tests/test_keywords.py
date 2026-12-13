from __future__ import annotations

import pytest

from app.bot import clip_text, parse_delete_index
from app.settings_store import SettingsError, SettingsStore, normalize


@pytest.mark.parametrize(
    "content,expected",
    [
        ("删除 3", 3),
        ("删除3", 3),
        ("删第 2 个", 2),
        ("删除 第4号文件", 4),
        ("删除", None),
        ("删除 x", None),
        ("打印", None),
        ("删除 0", 0),
    ],
)
def test_parse_delete_index(content, expected):
    assert parse_delete_index(content, ["删除", "删"]) == expected


def test_clip_text_keeps_limit():
    text = "x" * 3000
    clipped = clip_text(text, 100)
    assert len(clipped) <= 100
    assert clipped.endswith("（内容过长，已截断）")


def test_settings_validation_and_keyword_merge(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    assert store.get()["max_files"] == 20

    updated = store.update({"max_files": 8, "keywords": {"print": ["开印", "打印"]}})
    assert updated["max_files"] == 8
    assert updated["keywords"]["print"] == ["开印", "打印"]
    assert updated["keywords"]["list"]  # untouched defaults remain

    with pytest.raises(SettingsError):
        store.update({"max_files": 0})
    with pytest.raises(SettingsError):
        store.update({"keywords": {"list": []}})
    with pytest.raises(SettingsError):
        store.update({"print_timeout": 1})

    reloaded = SettingsStore(tmp_path / "settings.json")
    assert reloaded.get()["max_files"] == 8


def test_group_settings_validation(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    assert store.get()["group_enabled"] is False
    assert store.get()["group_access_mode"] == "whitelist"
    assert store.get()["group_allowed_members"] == []
    assert store.get()["private_access_mode"] == "blacklist"
    assert store.get()["private_allowed_members"] == []

    updated = store.update(
        {
            "group_enabled": True,
            "group_allowed_members": "member-a, member-b\nmember-c",
            "group_access_mode": "blacklist",
            "private_access_mode": "whitelist",
            "private_allowed_members": ["user-a", "user-b"],
        }
    )
    assert updated["group_enabled"] is True
    assert updated["group_allowed_members"] == [
        "member-a",
        "member-b",
        "member-c",
    ]
    assert updated["group_access_mode"] == "blacklist"
    assert updated["private_access_mode"] == "whitelist"
    assert updated["private_allowed_members"] == ["user-a", "user-b"]

    with pytest.raises(SettingsError):
        store.update(
            {"group_allowed_members": [f"member-{index}" for index in range(201)]}
        )
    with pytest.raises(SettingsError):
        store.update({"group_access_mode": "unknown"})
    with pytest.raises(SettingsError):
        store.update({"private_access_mode": ""})


def test_normalize_accepts_comma_separated_keywords():
    from app.settings_store import DEFAULTS

    result = normalize({"keywords": {"help": "帮助, help"}}, DEFAULTS)
    assert result["keywords"]["help"] == ["帮助", "help"]
