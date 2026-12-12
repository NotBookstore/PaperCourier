from __future__ import annotations

import asyncio
import contextlib
import json

from app.config import AppSettings
from app.hub import EventHub
from app.qq_service import QQBotService


def test_receive_loop_is_not_blocked_by_event_handler(tmp_path):
    async def scenario():
        settings = AppSettings(
            root=tmp_path,
            data_dir=tmp_path / "data",
            auto_connect=False,
            dry_run=True,
        )
        started = asyncio.Event()
        release = asyncio.Event()
        finished = asyncio.Event()

        async def handler(event):
            started.set()
            await release.wait()
            finished.set()

        service = QQBotService(settings, EventHub(), handler)
        service._event_queue = asyncio.Queue(maxsize=8)
        service._event_task = asyncio.create_task(service._event_worker())

        await service._on_payload(
            json.dumps(
                {
                    "op": 0,
                    "t": "C2C_MESSAGE_CREATE",
                    "id": "event-1",
                    "d": {"id": "message-1"},
                }
            )
        )
        await asyncio.wait_for(started.wait(), timeout=1)
        assert not finished.is_set(), "handler should still be running"

        service._last_ack = 0.0
        await asyncio.wait_for(service._on_payload(json.dumps({"op": 11})), timeout=0.5)
        assert service._last_ack > 0, "heartbeat ACK must be processed while handler runs"

        release.set()
        await asyncio.wait_for(finished.wait(), timeout=1)
        service._event_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await service._event_task

    asyncio.run(scenario())
