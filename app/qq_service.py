from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from typing import Any, Awaitable, Callable

from websockets.asyncio.client import ClientConnection, connect as ws_connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from .config import AppSettings
from .hub import EventHub
from .qq import Credentials, QQAPIError, QQClient
from .timeutil import iso_now

log = logging.getLogger(__name__)

WS_ERRORS = {
    4001: "无效的 opcode",
    4002: "无效的 payload",
    4004: "鉴权失败，请检查 AppID / AppSecret",
    4006: "会话已失效，正在重新登录",
    4007: "序列号错误，正在重新登录",
    4008: "发送过快，正在重新连接",
    4009: "连接已过期，正在恢复会话",
    4010: "无效的分片参数",
    4011: "当前机器人需要更多分片",
    4012: "无效的协议版本",
    4013: "Intents 参数无效",
    4014: "没有订阅该 Intents 的权限",
    4900: "QQ 网关内部错误",
    4914: "机器人已下架，仅允许连接沙箱环境",
    4915: "机器人已被封禁，无法连接",
}

FATAL_CLOSE_CODES = {4001, 4002, 4004, 4010, 4011, 4012, 4013, 4014, 4914, 4915}


class QQBotService:
    """Owns the QQ gateway connection and exposes a secret-free status object."""

    def __init__(
        self,
        settings: AppSettings,
        hub: EventHub,
        on_event: Callable[[dict[str, Any]], Awaitable[None]],
    ):
        self.settings = settings
        self.hub = hub
        self.on_event = on_event
        self._credentials: Credentials | None = None
        self._source = "none"
        self._client: QQClient | None = None
        self._task: asyncio.Task[None] | None = None
        self._event_task: asyncio.Task[None] | None = None
        self._event_queue: asyncio.Queue[dict[str, Any]] | None = None
        self._ws: ClientConnection | None = None
        self._session_id: str | None = None
        self._seq: int | None = None
        self._last_ack = 0.0
        self._closing = False
        self._status: dict[str, Any] = {
            "status": "offline",
            "detail": "尚未连接 QQ",
            "app_id": settings.app_id,
            "secret_configured": bool(settings.app_id and settings.app_secret),
            "source": settings.credential_source,
            "bot_name": "",
            "bot_id": "",
            "connected_at": None,
            "last_event_at": None,
            "gateway": "",
            "intents": settings.intents,
            "last_error": "",
        }

    @property
    def credentials(self) -> Credentials | None:
        return self._credentials

    @property
    def online(self) -> bool:
        return self._status["status"] == "online"

    @property
    def bot_name(self) -> str:
        return str(self._status.get("bot_name") or "PaperCourier")

    @property
    def client(self) -> QQClient:
        if self._client is None:
            raise QQAPIError("QQ 尚未连接")
        return self._client

    def status(self) -> dict[str, Any]:
        return dict(self._status)

    async def set_source(self, source: str) -> None:
        self._source = source
        await self._update(source=source)

    async def _publish(self) -> None:
        await self.hub.broadcast("qq.status", self.status())

    async def _update(self, **fields: Any) -> None:
        changed = {key: value for key, value in fields.items() if self._status.get(key) != value}
        self._status.update(fields)
        if changed:
            await self._publish()

    async def connect(
        self,
        app_id: str,
        app_secret: str,
        *,
        intents: int | None = None,
        source: str = "runtime",
    ) -> dict[str, Any]:
        app_id = app_id.strip()
        app_secret = app_secret.strip()
        if not app_id or not app_secret:
            raise QQAPIError("AppID 和 AppSecret 都不能为空")

        await self.disconnect(announce=False)
        self._credentials = Credentials(
            app_id=app_id,
            app_secret=app_secret,
            intents=int(intents if intents is not None else self.settings.intents),
        )
        self._source = source
        self._client = QQClient(self.settings, self._credentials)
        self._session_id = None
        self._seq = None
        self._closing = False
        await self._update(
            status="connecting",
            detail="正在验证 AppID 与 AppSecret…",
            app_id=app_id,
            secret_configured=True,
            source=source,
            intents=self._credentials.intents,
            last_error="",
            gateway="",
            bot_name="",
            bot_id="",
        )

        try:
            await self._client.tokens.get(force=True)
        except QQAPIError as exc:
            await self._client.close()
            self._client = None
            await self._update(status="error", detail=exc.message, last_error=exc.message)
            raise

        # The receive loop must never be blocked by attachment downloads or
        # command handling: QQ closes the gateway if heartbeats are not ACKed
        # within 2.5 intervals, and event redelivery is not guaranteed.
        self._event_queue = asyncio.Queue(maxsize=256)
        self._event_task = asyncio.create_task(
            self._event_worker(), name="papercourier-qq-events"
        )
        self._task = asyncio.create_task(self._run(), name="papercourier-qq-gateway")
        return self.status()

    async def disconnect(self, *, announce: bool = True) -> None:
        self._closing = True
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        event_task = self._event_task
        self._event_task = None
        if event_task is not None:
            event_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await event_task
        queue = self._event_queue
        self._event_queue = None
        if queue is not None:
            while not queue.empty():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
                    queue.task_done()
        ws = self._ws
        self._ws = None
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.close()
        if self._client is not None:
            with contextlib.suppress(Exception):
                await self._client.close()
            self._client = None
        self._session_id = None
        self._seq = None
        self._closing = False
        self._status.update(
            {
                "status": "offline",
                "detail": "已断开 QQ 连接",
                "bot_name": "",
                "bot_id": "",
                "connected_at": None,
                "gateway": "",
            }
        )
        if announce:
            await self._publish()

    async def send_text(
        self,
        *,
        target_id: str,
        content: str,
        msg_id: str | None = None,
        msg_seq: int = 1,
    ) -> dict[str, Any]:
        if not self.online:
            raise QQAPIError("QQ 机器人未在线，请先连接")
        return await self.client.send_text(
            target_id=target_id,
            content=content,
            msg_id=msg_id,
            msg_seq=msg_seq,
        )

    async def send_group_text(
        self,
        *,
        group_id: str,
        content: str,
        msg_id: str | None = None,
        msg_seq: int = 1,
    ) -> dict[str, Any]:
        if not self.online:
            raise QQAPIError("QQ 机器人未在线，请先连接")
        return await self.client.send_group_text(
            group_id=group_id,
            content=content,
            msg_id=msg_id,
            msg_seq=msg_seq,
        )

    async def _run(self) -> None:
        backoff = 1.0
        try:
            while not self._closing:
                try:
                    gateway = await self.client.get_gateway()
                    await self._update(gateway=gateway)
                    await self._connect_once(gateway)
                except asyncio.CancelledError:
                    raise
                except QQAPIError as exc:
                    log.warning("QQ gateway/API error: %s", exc.message)
                    await self._update(status="error", detail=exc.message, last_error=exc.message)
                    if not exc.retryable:
                        return
                except (InvalidHandshake, InvalidStatus, OSError, TimeoutError) as exc:
                    message = f"网关握手失败：{type(exc).__name__}"
                    log.warning("%s: %s", message, exc)
                    await self._update(status="reconnecting", detail=message, last_error=message)
                except ConnectionClosed as exc:
                    code = exc.rcvd.code if exc.rcvd else None
                    reason = WS_ERRORS.get(code or 0) or (exc.reason or "网关连接已关闭")
                    log.info("QQ gateway closed (%s): %s", code, reason)
                    if code in FATAL_CLOSE_CODES:
                        await self._update(status="error", detail=reason, last_error=reason)
                        return
                    if code in {4006, 4007}:
                        self._session_id = None
                        self._seq = None
                    await self._update(status="reconnecting", detail=reason, last_error=reason)
                except Exception as exc:
                    log.exception("Unexpected QQ gateway error")
                    await self._update(
                        status="reconnecting",
                        detail=f"网关异常：{type(exc).__name__}",
                        last_error=str(exc)[:240],
                    )

                if self._closing:
                    return
                await self._update(
                    status="reconnecting",
                    detail=f"{int(backoff)} 秒后自动重连…",
                )
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 1.8)
        except asyncio.CancelledError:
            raise
        finally:
            self._ws = None

    async def _connect_once(self, gateway: str) -> None:
        self._last_ack = time.monotonic()
        async with ws_connect(
            gateway,
            ping_interval=None,
            close_timeout=5,
            open_timeout=20,
            max_size=4 * 1024 * 1024,
        ) as ws:
            self._ws = ws
            hello_raw = await asyncio.wait_for(ws.recv(), timeout=20)
            hello = json.loads(hello_raw)
            if hello.get("op") != 10:
                raise QQAPIError("QQ 网关未返回 Hello 握手包", retryable=True)
            interval_ms = int((hello.get("d") or {}).get("heartbeat_interval") or 45000)
            heartbeat = asyncio.create_task(
                self._heartbeat_loop(ws, max(5.0, interval_ms / 1000)),
                name="papercourier-qq-heartbeat",
            )
            try:
                if self._session_id and self._seq is not None:
                    await self._send(
                        ws,
                        {
                            "op": 6,
                            "d": {
                                "token": f"QQBot {await self.client.tokens.get()}",
                                "session_id": self._session_id,
                                "seq": self._seq,
                            },
                        },
                    )
                else:
                    await self._send(
                        ws,
                        {
                            "op": 2,
                            "d": {
                                "token": f"QQBot {await self.client.tokens.get()}",
                                "intents": self._credentials.intents if self._credentials else 0,
                                "shard": [0, 1],
                                "properties": {
                                    "$os": "linux",
                                    "$browser": "papercourier",
                                    "$device": "papercourier",
                                },
                            },
                        },
                    )
                async for raw in ws:
                    await self._on_payload(raw)
            finally:
                heartbeat.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await heartbeat
                self._ws = None

    async def _event_worker(self) -> None:
        queue = self._event_queue
        if queue is None:
            return
        while True:
            event = await queue.get()
            try:
                await self.on_event(event)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Failed to process QQ event %s", event.get("type"))
            finally:
                queue.task_done()

    async def _heartbeat_loop(self, ws: ClientConnection, interval: float) -> None:
        try:
            while True:
                await asyncio.sleep(interval)
                if time.monotonic() - self._last_ack > interval * 2.5:
                    log.warning("QQ heartbeat ACK timeout")
                    await ws.close(code=4000, reason="heartbeat timeout")
                    return
                await self._send(ws, {"op": 1, "d": self._seq})
        except asyncio.CancelledError:
            raise
        except Exception:
            log.debug("Heartbeat loop stopped", exc_info=True)

    async def _send(self, ws: ClientConnection, payload: dict[str, Any]) -> None:
        await ws.send(json.dumps(payload, ensure_ascii=False))

    async def _on_payload(self, raw: str | bytes) -> None:
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            log.warning("Ignored malformed QQ gateway payload")
            return
        if not isinstance(payload, dict):
            return

        op = payload.get("op")
        seq = payload.get("s")
        if isinstance(seq, int):
            self._seq = seq

        if op == 11:
            self._last_ack = time.monotonic()
            return
        if op == 1:
            if self._ws is not None:
                await self._send(self._ws, {"op": 1, "d": self._seq})
            return
        if op == 7:
            if self._ws is not None:
                await self._ws.close(code=4009, reason="server requested reconnect")
            return
        if op == 9:
            self._session_id = None
            self._seq = None
            await self._update(status="reconnecting", detail="会话已失效，正在重新登录…")
            return
        if op != 0:
            return

        event_type = str(payload.get("t") or "")
        data = payload.get("d")
        if event_type == "READY" and isinstance(data, dict):
            self._session_id = str(data.get("session_id") or "") or None
            user = data.get("user") if isinstance(data.get("user"), dict) else {}
            self._last_ack = time.monotonic()
            await self._update(
                status="online",
                detail="QQ 网关已连接，等待私聊或群聊消息（支持全量群消息）",
                bot_name=str(user.get("username") or "PaperCourier"),
                bot_id=str(user.get("id") or ""),
                connected_at=iso_now(),
                last_error="",
            )
            log.info("QQ bot ready: %s", user.get("username") or user.get("id"))
            return
        if event_type == "RESUMED":
            self._last_ack = time.monotonic()
            await self._update(status="online", detail="QQ 会话已恢复")
            return

        if event_type:
            self._status["last_event_at"] = iso_now()
            queue = self._event_queue
            if queue is None:
                queue = asyncio.Queue(maxsize=256)
                self._event_queue = queue
            event = {
                "id": payload.get("id"),
                "type": event_type,
                "data": data if isinstance(data, dict) else {},
                "seq": seq,
            }
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                log.error(
                    "QQ event queue is full, dropped %s event %s",
                    event_type,
                    payload.get("id"),
                )
