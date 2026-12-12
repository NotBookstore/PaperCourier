from __future__ import annotations

import asyncio

import pytest

from app.queue import QueueError
from tests.helpers import add_file, wait_job


def test_shared_limit_across_users(ctx):
    async def scenario():
        await add_file(ctx, "one.pdf", user="u1")
        await add_file(ctx, "two.pdf", user="u2")
        ctx.store.update({"max_files": 2})
        info = ctx.files.save_bytes(b"third", "three.pdf", "application/pdf")
        with pytest.raises(QueueError):
            await ctx.queue.add_pending(
                user_id="u3", user_name="丙", source="qq", file_info=info
            )
        assert ctx.db.count_pending() == 2
        assert not ctx.files.exists(info["stored_name"])

    asyncio.run(scenario())


def test_print_success_deletes_files_and_notifies(ctx):
    async def scenario():
        await add_file(ctx, "a.pdf")
        await add_file(ctx, "b.png")
        job = await ctx.queue.create_job(
            requester_id="u1", requester_name="甲", source="qq"
        )
        ctx.queue.launch(job)
        finished = await wait_job(ctx, job["id"])
        assert finished["status"] == "completed"
        assert finished["printed"] == 2
        assert finished["failed"] == 0
        assert ctx.db.count_pending() == 0
        assert not any(ctx.settings.files_dir.iterdir())
        assert len(ctx.printer.calls) == 2
        text = "\n".join(item["content"] for item in ctx.qq.sent)
        assert "已成功打印第 1/2 个文件" in text
        assert "已成功打印第 2/2 个文件" in text

    asyncio.run(scenario())


def test_print_failure_keeps_file_and_can_requeue(ctx):
    async def scenario():
        ctx.printer.fail_markers = {"bad"}
        await add_file(ctx, "good.pdf")
        await add_file(ctx, "bad.pdf")
        job = await ctx.queue.create_job(
            requester_id="u1", requester_name="甲", source="qq"
        )
        ctx.queue.launch(job)
        finished = await wait_job(ctx, job["id"])
        assert finished["status"] == "completed_with_errors"
        assert finished["printed"] == 1
        assert finished["failed"] == 1
        assert len(list(ctx.settings.files_dir.iterdir())) == 1
        text = "\n".join(item["content"] for item in ctx.qq.sent)
        assert "打印失败（第 2/2 个文件）" in text

        result = await ctx.queue.requeue_failed(job["id"])
        assert result["requeued"] == 1
        assert ctx.db.count_pending() == 1
        assert ctx.db.get_job(job["id"])["items"][1]["status"] == "requeued"

    asyncio.run(scenario())
