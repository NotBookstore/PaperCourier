from __future__ import annotations

import asyncio

from app.bot import BotService
from tests.helpers import add_file, wait_job


def make_bot(ctx):
    return BotService(
        db=ctx.db,
        files=ctx.files,
        queue=ctx.queue,
        messenger=ctx.messenger,
        settings=ctx.store,
        hub=ctx.hub,
    )


def c2c_event(content: str, message_id: str = "m1", user: str = "u1") -> dict:
    return {
        "type": "C2C_MESSAGE_CREATE",
        "data": {
            "id": message_id,
            "content": content,
            "author": {"user_openid": user, "username": "张三"},
            "attachments": [],
        },
    }


def group_event(
    content: str,
    *,
    message_id: str = "g1",
    group: str = "group-openid-1",
    member: str = "member-1",
    attachments=None,
    event_type: str = "GROUP_AT_MESSAGE_CREATE",
    author_bot: bool = False,
    member_name: str = "群成员甲",
) -> dict:
    return {
        "type": event_type,
        "data": {
            "id": message_id,
            "group_openid": group,
            "content": content,
            "author": {
                "member_openid": member,
                "username": member_name,
                "member_nickname": member_name,
                "bot": author_bot,
            },
            "attachments": attachments or [],
        },
    }


def test_blacklisted_user_is_ignored(ctx):
    async def scenario():
        bot = make_bot(ctx)
        ctx.db.add_blacklist("u1", "广告账号")
        await bot.handle_event(c2c_event("帮助", "m1"))
        messages = ctx.db.get_messages("u1")
        assert messages and messages[-1]["role"] == "user"
        assert ctx.qq.sent == []

        ctx.db.remove_blacklist("u1")
        await bot.handle_event(c2c_event("帮助", "m2"))
        assert ctx.qq.sent
        assert "PaperCourier 使用说明" in ctx.qq.sent[-1]["content"]

    asyncio.run(scenario())


def test_group_commands_require_allowlist(ctx):
    async def scenario():
        bot = make_bot(ctx)
        await add_file(ctx, "共享.pdf")
        ctx.store.update(
            {
                "group_enabled": True,
                "group_allowed_members": ["member-1"],
            }
        )

        await bot.handle_event(group_event("查看预打印列表", message_id="g1"))
        assert ctx.qq.group_sent
        assert "共享.pdf" in ctx.qq.group_sent[-1]["content"]
        assert ctx.qq.group_sent[-1]["group_id"] == "group-openid-1"
        assert ctx.db.get_conversation("group:group-openid-1") is not None
        messages = ctx.db.get_messages("group:group-openid-1")
        assert any(item.get("sender_id") == "member-1" for item in messages)

        before = len(ctx.qq.group_sent)
        await bot.handle_event(
            group_event("查看预打印列表", message_id="g2", member="member-2")
        )
        assert len(ctx.qq.group_sent) == before

    asyncio.run(scenario())


def test_group_print_notifies_group(ctx):
    async def scenario():
        bot = make_bot(ctx)
        await add_file(ctx, "群文件.pdf")
        ctx.store.update(
            {
                "group_enabled": True,
                "group_allowed_members": ["member-1"],
            }
        )
        await bot.handle_event(group_event("打印", message_id="g1"))
        jobs = ctx.db.list_jobs()
        assert len(jobs) == 1
        assert jobs[0]["source"] == "group"
        assert jobs[0]["requester_id"] == "group-openid-1"
        finished = await wait_job(ctx, jobs[0]["id"])
        assert finished["status"] == "completed"
        text = "\n".join(item["content"] for item in ctx.qq.group_sent)
        assert "开始打印" in text
        assert "已成功打印第 1/1 个文件" in text
        assert "打印完成" in text

    asyncio.run(scenario())


def test_group_full_message_commands_do_not_need_at(ctx):
    async def scenario():
        bot = make_bot(ctx)
        await add_file(ctx, "全量模式.pdf")
        ctx.store.update(
            {
                "group_enabled": True,
                "group_access_mode": "whitelist",
                "group_allowed_members": ["member-1"],
            }
        )

        await bot.handle_event(
            group_event(
                "<@bot-openid> 查看预打印列表",
                message_id="g-full-1",
                event_type="GROUP_MESSAGE_CREATE",
            )
        )
        assert ctx.qq.group_sent
        assert "全量模式.pdf" in ctx.qq.group_sent[-1]["content"]

        await bot.handle_event(
            group_event(
                "打印",
                message_id="g-full-2",
                event_type="GROUP_MESSAGE_CREATE",
            )
        )
        jobs = ctx.db.list_jobs()
        assert len(jobs) == 1
        finished = await wait_job(ctx, jobs[0]["id"])
        assert finished["status"] == "completed"

    asyncio.run(scenario())


def test_group_full_message_accepts_attachments_without_at(ctx):
    async def scenario():
        bot = make_bot(ctx)
        ctx.store.update(
            {
                "group_enabled": True,
                "group_access_mode": "blacklist",
            }
        )

        async def fake_download(url, name, mime, *, max_bytes):
            return ctx.files.save_bytes(b"paper", name, mime, max_bytes=max_bytes)

        ctx.files.download = fake_download
        await bot.handle_event(
            group_event(
                "",
                message_id="g-file-1",
                event_type="GROUP_MESSAGE_CREATE",
                attachments=[
                    {"url": "https://example.test/a.pdf", "filename": "群文件.pdf"}
                ],
            )
        )
        pending = ctx.queue.pending_view()
        assert pending["count"] == 1
        assert pending["items"][0]["original_name"] == "群文件.pdf"
        assert ctx.qq.group_sent

    asyncio.run(scenario())


def test_group_full_message_ignores_bot_author(ctx):
    async def scenario():
        bot = make_bot(ctx)
        ctx.store.update(
            {
                "group_enabled": True,
                "group_access_mode": "blacklist",
            }
        )
        await bot.handle_event(
            group_event(
                "打印",
                message_id="g-bot-1",
                event_type="GROUP_MESSAGE_CREATE",
                author_bot=True,
            )
        )
        assert ctx.db.list_jobs() == []
        assert ctx.qq.group_sent == []

    asyncio.run(scenario())


def test_private_and_group_whitelist_modes(ctx):
    async def scenario():
        bot = make_bot(ctx)
        ctx.store.update(
            {
                "private_access_mode": "whitelist",
                "private_allowed_members": ["u1"],
                "group_enabled": True,
                "group_access_mode": "whitelist",
                "group_allowed_members": ["member-1"],
            }
        )

        await bot.handle_event(c2c_event("帮助", "m-allow", user="u1"))
        assert ctx.qq.sent and "PaperCourier 使用说明" in ctx.qq.sent[-1]["content"]

        before = len(ctx.qq.sent)
        await bot.handle_event(c2c_event("帮助", "m-deny", user="u2"))
        assert len(ctx.qq.sent) == before

        await bot.handle_event(group_event("帮助", message_id="g-allow"))
        assert ctx.qq.group_sent

        before = len(ctx.qq.group_sent)
        await bot.handle_event(
            group_event("帮助", message_id="g-deny", member="member-2")
        )
        assert len(ctx.qq.group_sent) == before

    asyncio.run(scenario())


def test_group_blacklist_mode_allows_unlisted_members(ctx):
    async def scenario():
        bot = make_bot(ctx)
        ctx.store.update(
            {
                "group_enabled": True,
                "group_access_mode": "blacklist",
            }
        )
        await bot.handle_event(group_event("帮助", message_id="g-open"))
        assert ctx.qq.group_sent

        ctx.db.add_blacklist("member-2", "广告账号")
        before = len(ctx.qq.group_sent)
        await bot.handle_event(
            group_event("帮助", message_id="g-blocked", member="member-2")
        )
        assert len(ctx.qq.group_sent) == before

    asyncio.run(scenario())


def test_group_attachments_join_shared_list(ctx):
    async def scenario():
        bot = make_bot(ctx)
        ctx.store.update(
            {
                "group_enabled": True,
                "group_allowed_members": ["member-1"],
            }
        )

        async def fake_download(url, name, mime, max_bytes):
            return ctx.files.save_bytes(b"group-file", name, mime)

        ctx.files.download = fake_download
        await bot.handle_event(
            group_event(
                "",
                message_id="g1",
                attachments=[
                    {
                        "url": "https://example.invalid/file.pdf",
                        "filename": "群资料.pdf",
                        "content_type": "application/pdf",
                    }
                ],
            )
        )
        view = ctx.queue.pending_view()
        assert view["count"] == 1
        assert view["items"][0]["source"] == "group"
        assert "预打印列表里面有 1 个文件" in ctx.qq.group_sent[-1]["content"]

    asyncio.run(scenario())


def test_group_disabled_ignores_commands(ctx):
    async def scenario():
        bot = make_bot(ctx)
        await bot.handle_event(group_event("查看预打印列表", message_id="g1"))
        assert ctx.qq.group_sent == []

    asyncio.run(scenario())
