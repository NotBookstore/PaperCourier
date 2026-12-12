from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any

from .db import Database
from .files import FileStore, FileStoreError
from .hub import EventHub
from .messenger import Messenger
from .queue import PrintQueueService, QueueError
from .settings_store import SettingsStore
from .timeutil import iso_now

log = logging.getLogger(__name__)

MAX_QQ_TEXT = 1800


class BotService:
    """Handle private-chat messages: collect files, list/delete them, print."""

    def __init__(
        self,
        *,
        db: Database,
        files: FileStore,
        queue: PrintQueueService,
        messenger: Messenger,
        settings: SettingsStore,
        hub: EventHub,
    ):
        self.db = db
        self.files = files
        self.queue = queue
        self.messenger = messenger
        self.settings = settings
        self.hub = hub

    async def handle_event(self, event: dict[str, Any]) -> None:
        if str(event.get("type") or "") != "C2C_MESSAGE_CREATE":
            return
        data = event.get("data")
        if not isinstance(data, dict):
            return
        author = data.get("author") if isinstance(data.get("author"), dict) else {}
        user_id = str(author.get("user_openid") or author.get("id") or "").strip()
        if not user_id:
            log.warning("C2C message has no user openid/id")
            return
        user_name = str(author.get("username") or "").strip() or f"QQ 用户 {user_id[-6:]}"
        content = str(data.get("content") or "").strip()
        attachments = [
            item
            for item in (data.get("attachments") or [])
            if isinstance(item, dict) and str(item.get("url") or "").strip()
        ]

        self.db.upsert_conversation(user_id, user_name)
        message_id = str(data.get("id") or "").strip()
        external_id = f"qq:{message_id or hashlib.sha1(json.dumps(data, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()}"

        attachment_meta = [
            {
                "filename": str(item.get("filename") or ""),
                "content_type": str(item.get("content_type") or ""),
                "size": int(item.get("size") or 0),
            }
            for item in attachments
        ]
        if content:
            display = content
        elif attachments:
            names = [str(item.get("filename") or "文件") for item in attachments]
            display = "[文件] " + "、".join(names[:5])
        else:
            display = "[空消息]"

        saved, inserted = self.db.add_message(
            user_id,
            {
                "role": "user",
                "content": display,
                "kind": "file" if attachments else "text",
                "attachment": attachment_meta or None,
                "created_at": iso_now(),
                "external_id": external_id,
                "status": "received",
            },
        )
        if not inserted:
            log.debug("Ignored duplicate QQ message %s", message_id)
            return
        if message_id:
            self.db.set_reply_context(user_id, message_id)
        await self.hub.broadcast(
            "message.created",
            {"message": saved, "conversation": self.db.get_conversation(user_id)},
        )

        if attachments:
            await self._handle_attachments(user_id, user_name, attachments)
        elif content:
            await self._handle_command(user_id, user_name, content)

    # ------------------------------------------------------------------ files
    async def _handle_attachments(
        self, user_id: str, user_name: str, attachments: list[dict[str, Any]]
    ) -> None:
        config = self.settings.get()
        max_bytes = int(config["max_file_mb"]) * 1024 * 1024
        errors: list[str] = []
        added = 0

        for index, attachment in enumerate(attachments, start=1):
            name = str(attachment.get("filename") or f"文件_{index}").strip()
            mime = str(attachment.get("content_type") or "").strip()
            if "/" not in mime:
                mime = ""
            try:
                info = await self.files.download(
                    str(attachment.get("url") or "").strip(),
                    name,
                    mime,
                    max_bytes=max_bytes,
                )
            except FileStoreError as exc:
                errors.append(f"{name}：{exc.message}")
                continue
            except Exception as exc:
                log.exception("Failed to download QQ attachment")
                errors.append(f"{name}：下载失败（{type(exc).__name__}）")
                continue

            try:
                await self.queue.add_pending(
                    user_id=user_id,
                    user_name=user_name,
                    source="qq",
                    file_info=info,
                )
                added += 1
            except QueueError as exc:
                self.files.delete(info["stored_name"])
                errors.append(exc.message)
                break
            except Exception as exc:
                self.files.delete(info["stored_name"])
                log.exception("Failed to add QQ attachment to queue")
                errors.append(f"{name}：加入列表失败（{type(exc).__name__}）")

        view = self.queue.pending_view()
        count = view["count"]
        if added:
            lines = [f"预打印列表里面有 {count} 个文件"]
            if errors:
                lines.append("部分文件未加入：")
                lines.extend(errors[:5])
        elif errors:
            lines = errors[:5]
        else:
            lines = ["没有收到可打印的文件。"]
        await self.messenger.send(user_id, clip_text("\n".join(lines)), user_name=user_name)

    # --------------------------------------------------------------- commands
    async def _handle_command(self, user_id: str, user_name: str, content: str) -> None:
        keywords = self.settings.get()["keywords"]
        command = content.strip()

        if command in keywords["list"]:
            await self._show_pending(user_id, user_name)
            return
        index = parse_delete_index(command, keywords["delete"])
        if index is not None:
            await self._delete_pending(user_id, user_name, index)
            return
        if command in keywords["print"]:
            await self._print_pending(user_id, user_name)
            return
        if command in keywords["help"]:
            await self.messenger.send(user_id, self._help_text(), user_name=user_name)

    async def _show_pending(self, user_id: str, user_name: str) -> None:
        view = self.queue.pending_view()
        if view["count"] == 0:
            await self.messenger.send(user_id, "预打印列表是空的。", user_name=user_name)
            return
        lines = [f"预打印列表（{view['count']} 个文件）："]
        for item in view["items"]:
            lines.append(f"{item['index']}. {item['original_name']}")
        await self.messenger.send(user_id, clip_text("\n".join(lines)), user_name=user_name)

    async def _delete_pending(self, user_id: str, user_name: str, index: int) -> None:
        view = self.queue.pending_view()
        if index < 1 or index > view["count"]:
            await self.messenger.send(
                user_id,
                f"序号超出范围，当前预打印列表里有 {view['count']} 个文件。",
                user_name=user_name,
            )
            return
        target = view["items"][index - 1]
        try:
            result = await self.queue.delete_pending(str(target["id"]))
        except QueueError as exc:
            await self.messenger.send(user_id, exc.message, user_name=user_name)
            return
        await self.messenger.send(
            user_id,
            f"已删除第 {index} 个文件：{result['deleted']}。"
            f"预打印列表里面有 {result['count']} 个文件",
            user_name=user_name,
        )

    async def _print_pending(self, user_id: str, user_name: str) -> None:
        try:
            job = await self.queue.create_job(
                requester_id=user_id,
                requester_name=user_name,
                source="qq",
            )
        except QueueError as exc:
            await self.messenger.send(user_id, exc.message, user_name=user_name)
            return
        await self.messenger.send(
            user_id,
            f"开始打印，共 {job['total']} 个文件。打印进度会逐个汇报。",
            user_name=user_name,
        )
        self.queue.launch(job)

    def _help_text(self) -> str:
        keywords = self.settings.get()["keywords"]
        list_word = keywords["list"][0]
        delete_word = keywords["delete"][0]
        print_word = keywords["print"][0]
        help_word = keywords["help"][0]
        return (
            "PaperCourier 使用说明\n"
            "1. 直接发送文件或图片，加入预打印列表\n"
            f"2. 发送「{list_word}」查看列表\n"
            f"3. 发送「{delete_word} 3」删除第 3 个文件\n"
            f"4. 发送「{print_word}」打印预打印列表里的全部文件\n"
            "5. 打印成功后文件会从服务器删除；失败的文件会保留"
        )


def parse_delete_index(content: str, prefixes: list[str]) -> int | None:
    if not prefixes:
        return None
    escaped = "|".join(re.escape(prefix) for prefix in prefixes if prefix)
    if not escaped:
        return None
    pattern = re.compile(
        rf"^(?:{escaped})\s*第?\s*(\d+)\s*(?:(?:个|号|文件)\s*)*$",
        re.IGNORECASE,
    )
    match = pattern.match(str(content or "").strip())
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def clip_text(text: str, limit: int = MAX_QQ_TEXT) -> str:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 24)].rstrip() + "\n…（内容过长，已截断）"
