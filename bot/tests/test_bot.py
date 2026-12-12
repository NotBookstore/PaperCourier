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


def event(content: str, message_id: str = "m1", attachments=None, user: str = "u1") -> dict:
    return {
        "type": "C2C_MESSAGE_CREATE",
        "data": {
            "id": message_id,
            "content": content,
            "author": {"user_openid": user, "username": "张三"},
            "attachments": attachments or [],
        },
    }


def last_bot_message(ctx) -> str:
    messages = ctx.db.get_messages("u1")
    assert messages
    return messages[-1]["content"]


def test_list_delete_print_flow(ctx):
    async def scenario():
        bot = make_bot(ctx)
        await add_file(ctx, "第一份.pdf")
        await add_file(ctx, "第二张.jpg")

        await bot.handle_event(event("查看预打印列表", "m1"))
        reply = last_bot_message(ctx)
        assert "预打印列表（2 个文件）" in reply
        assert "1. 第一份.pdf" in reply
        assert "2. 第二张.jpg" in reply

        await bot.handle_event(event("删除 2", "m2"))
        reply = last_bot_message(ctx)
        assert "已删除第 2 个文件" in reply
        assert ctx.db.count_pending() == 1

        await bot.handle_event(event("打印", "m3"))
        jobs = ctx.db.list_jobs()
        assert len(jobs) == 1
        finished = await wait_job(ctx, jobs[0]["id"])
        assert finished["status"] == "completed"
        assert finished["printed"] == 1
        assert ctx.db.count_pending() == 0
        sent = "\n".join(item["content"] for item in ctx.qq.sent)
        assert "已成功打印第 1/1 个文件" in sent
        assert "打印完成" in sent

    asyncio.run(scenario())


def test_duplicate_event_is_ignored(ctx):
    async def scenario():
        bot = make_bot(ctx)
        one = event("帮助", "same")
        await bot.handle_event(one)
        count = len(ctx.db.get_messages("u1"))
        await bot.handle_event(one)
        assert len(ctx.db.get_messages("u1")) == count

    asyncio.run(scenario())


def test_keyword_settings_take_effect(ctx):
    async def scenario():
        bot = make_bot(ctx)
        await add_file(ctx, "a.pdf")
        ctx.store.update({"keywords": {"print": ["开印"]}})
        await bot.handle_event(event("打印", "m1"))
        assert ctx.db.list_jobs() == []
        assert ctx.db.count_pending() == 1

        await bot.handle_event(event("开印", "m2"))
        assert len(ctx.db.list_jobs()) == 1
        await wait_job(ctx, ctx.db.list_jobs()[0]["id"])

    asyncio.run(scenario())


def test_delete_out_of_range_and_help(ctx):
    async def scenario():
        bot = make_bot(ctx)
        await bot.handle_event(event("删除 3", "m1"))
        assert "当前预打印列表里有 0 个文件" in last_bot_message(ctx)
        await bot.handle_event(event("帮助", "m2"))
        assert "PaperCourier 使用说明" in last_bot_message(ctx)

    asyncio.run(scenario())
