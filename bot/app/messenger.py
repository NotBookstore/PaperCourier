from __future__ import annotations

import logging
import uuid
from typing import Any

from .db import Database
from .hub import EventHub
from .qq import QQAPIError
from .timeutil import iso_now

log = logging.getLogger(__name__)

EXPIRED_CODES = {304103, 40034005, 40034128}


class Messenger:
    """Persist chat messages and deliver bot replies over QQ when possible."""

    def __init__(self, db: Database, hub: EventHub, qq: Any = None):
        self.db = db
        self.hub = hub
        self.qq = qq

    def set_qq(self, qq: Any) -> None:
        self.qq = qq

    async def send(
        self,
        user_id: str,
        text: str,
        *,
        user_name: str = "PaperCourier",
        msg_id: str | None = None,
        msg_seq: int | None = None,
    ) -> dict[str, Any] | None:
        text = str(text or "").strip()
        if not user_id or not text:
            return None
        self.db.upsert_conversation(user_id, "")
        if msg_id is None and msg_seq is None:
            msg_id, msg_seq = self.db.claim_reply_context(user_id)
        elif msg_id and msg_seq is None:
            msg_seq = 1

        delivery = "active"
        status = "local"
        error: str | None = None
        response_id = ""
        response: dict[str, Any] | None = None

        if self.qq is not None and getattr(self.qq, "online", False):
            try:
                if msg_id:
                    delivery = "passive"
                    response = await self.qq.send_text(
                        target_id=user_id,
                        content=text,
                        msg_id=msg_id,
                        msg_seq=int(msg_seq or 1),
                    )
                else:
                    delivery = "active"
                    response = await self.qq.send_text(target_id=user_id, content=text)
                status = "sent"
            except QQAPIError as exc:
                expired = exc.code in EXPIRED_CODES or "过期" in exc.message
                if msg_id and expired:
                    try:
                        delivery = "active"
                        response = await self.qq.send_text(target_id=user_id, content=text)
                        status = "sent"
                    except QQAPIError as retry_exc:
                        error = retry_exc.message
                        status = "failed"
                        delivery = "active"
                else:
                    error = exc.message
                    status = "failed"
            except Exception as exc:  # never let a QQ hiccup break the queue
                log.exception("Unexpected error while sending QQ message")
                error = f"{type(exc).__name__}: {exc}"[:240]
                status = "failed"
        else:
            error = "QQ 机器人未在线，消息仅保存在网页"

        if response:
            response_id = str(response.get("id") or "").strip()

        message = {
            "id": uuid.uuid4().hex,
            "role": "bot",
            "content": text,
            "kind": "text",
            "created_at": iso_now(),
            "external_id": f"qq:bot:{response_id}" if response_id else None,
            "status": status,
            "error": error,
        }
        saved, _ = self.db.add_message(user_id, message)
        conversation = self.db.get_conversation(user_id)
        await self.hub.broadcast(
            "message.created",
            {"message": saved, "conversation": conversation},
        )
        return saved
