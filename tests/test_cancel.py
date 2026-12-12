from __future__ import annotations

import asyncio
import time
from pathlib import Path

from app.printer import PrinterError
from tests.helpers import FakePrinter, add_file, wait_job


class SlowPrinter(FakePrinter):
    def print_file(self, path: Path, options: dict) -> dict:
        self.calls.append((Path(path), dict(options)))
        cancel_event = options.get("_cancel_event")
        for _ in range(2000):
            if cancel_event is not None and cancel_event.is_set():
                raise PrinterError("打印已取消")
            time.sleep(0.005)
        return {"ok": True, "job_id": "slow-1", "detail": "slow ok"}


def test_cancelled_job_keeps_files_and_can_requeue(ctx):
    async def scenario():
        ctx.queue.printer = SlowPrinter()
        item = await add_file(ctx, "cancel-me.pdf")
        stored = item["stored_name"]
        job = await ctx.queue.create_job(
            requester_id="u1", requester_name="甲", source="qq"
        )
        ctx.queue.launch(job)
        for _ in range(200):
            current = ctx.db.get_job_items(job["id"])
            if current and current[0]["status"] == "printing":
                break
            await asyncio.sleep(0.01)

        cancelled = await ctx.queue.cancel_job(job["id"])
        assert cancelled["status"] == "cancelled"
        assert cancelled["items"][0]["status"] == "cancelled"
        assert ctx.files.exists(stored)
        text = "\n".join(message["content"] for message in ctx.qq.sent)
        assert "打印任务已取消" in text

        result = await ctx.queue.requeue_failed(job["id"])
        assert result["requeued"] == 1
        assert ctx.db.count_pending() == 1
        assert ctx.db.get_job(job["id"])["items"][0]["status"] == "requeued"

    asyncio.run(scenario())


def test_cancel_rejects_finished_job(ctx):
    async def scenario():
        await add_file(ctx, "done.pdf")
        job = await ctx.queue.create_job(
            requester_id="u1", requester_name="甲", source="qq"
        )
        ctx.queue.launch(job)
        await wait_job(ctx, job["id"])
        try:
            await ctx.queue.cancel_job(job["id"])
        except Exception as exc:
            assert "不在打印中" in str(exc)
        else:
            raise AssertionError("finished job should not be cancellable")

    asyncio.run(scenario())
