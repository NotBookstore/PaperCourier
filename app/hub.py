from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import WebSocket

log = logging.getLogger(__name__)


class EventHub:
    """A tiny fan-out hub for browser WebSocket clients."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._locks: dict[WebSocket, asyncio.Lock] = {}
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._clients.add(websocket)
            self._locks[websocket] = asyncio.Lock()

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(websocket)
            self._locks.pop(websocket, None)

    async def send(self, websocket: WebSocket, event_type: str, data: Any) -> None:
        lock = self._locks.get(websocket)
        if lock is None:
            return
        message = json.dumps({"type": event_type, "data": data}, ensure_ascii=False)
        async with lock:
            await websocket.send_text(message)

    async def broadcast(self, event_type: str, data: Any) -> None:
        async with self._lock:
            clients = list(self._clients)
        if not clients:
            return
        results = await asyncio.gather(
            *(self.send(client, event_type, data) for client in clients),
            return_exceptions=True,
        )
        dead = [client for client, result in zip(clients, results) if isinstance(result, Exception)]
        if dead:
            async with self._lock:
                for client in dead:
                    self._clients.discard(client)
                    self._locks.pop(client, None)
            log.debug("Removed %s stale WebSocket client(s)", len(dead))
