from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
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


@dataclass(slots=True)
class ChatTarget:
    kind: str  # "qq" (private chat) or "group"
    id: str  # user openid or group openid
    conversation_id: str
    title: str
    actor_id: str
    actor_name: str
    msg_id: str


class BotService:
    """Handle private and group messages: collect files, list/delete, print."""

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
        event_type = str(event.get("type") or "")
        data = event.get("data")
        if not isinstance(data, dict):
            return
        if event_type == "C2C_MESSAGE_CREATE":
            await self._handle_c2c(data)
        elif event_type in {"GROUP_AT_MESSAGE_CREATE", "GROUP_MESSAGE_CREATE"}:
            await self._handle_group(
                data, full=event_type == "GROUP_MESSAGE_CREATE"
            )

    # ----------------------------------------------------------------- targets
    async def _handle_c2c(self, data: dict[str, Any]) -> None:
        author = data.get("author") if isinstance(data.get("author"), dict) else {}
        user_id = str(author.get("user_openid") or author.get("id") or "").strip()
        if not user_id:
            log.warning("C2C message has no user openid/id")
            return
        user_name = str(author.get("username") or "").strip() or f"QQ 用户 {user_id[-6:]}"
        target = ChatTarget(
            kind="qq",
            id=user_id,
            conversation_id=user_id,
            title=user_name,
            actor_id=user_id,
            actor_name=user_name,
            msg_id=str(data.get("id") or "").strip(),
        )
        await self._process(target, data)

    async def _handle_group(self, data: dict[str, Any], *, full: bool = False) -> None:
        group_id = str(data.get("group_openid") or data.get("group_id") or "").strip()
        if not group_id:
            log.warning("Group message has no group openid")
            return
        author = data.get("author") if isinstance(data.get("author"), dict) else {}
        if bool(author.get("bot")):
            # Full-message mode can expose the bot's own replies. Never treat
            # them as user commands or they could loop.
            return
        member_id = str(
            author.get("member_openid") or author.get("id") or ""
        ).strip()
        if not member_id:
            log.warning("Group message has no member openid")
            return
        member_name = (
            str(
                author.get("member_nickname")
                or author.get("username")
                or author.get("member_name")
                or ""
            ).strip()
            or f"群成员 {member_id[-6:]}"
        )
        group_name = str(data.get("group_name") or "").strip()
        title = group_name or f"群聊 {group_id[-6:]}"
        target = ChatTarget(
            kind="group",
            id=group_id,
            conversation_id=f"group:{group_id}",
            title=title,
            actor_id=member_id,
            actor_name=member_name,
            msg_id=str(data.get("id") or "").strip(),
        )
        await self._process(target, data, group_full=full)

    async def _process(
        self, target: ChatTarget, data: dict[str, Any], *, group_full: bool = False
    ) -> None:
        content = str(data.get("content") or "").strip()
        if target.kind == "group":
            content = clean_group_content(content, full=group_full)
        attachments = [
            item
            for item in (data.get("attachments") or [])
            if isinstance(item, dict) and str(item.get("url") or "").strip()
        ]

        self.db.upsert_conversation(target.conversation_id, target.title)
        message_id = target.msg_id
        external_id = (
            f"qq:{message_id}"
            if message_id
            else "qq:"
            + hashlib.sha1(
                json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
        )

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
            target.conversation_id,
            {
                "role": "user",
                "content": display,
                "kind": "file" if attachments else "text",
                "attachment": attachment_meta or None,
                "created_at": iso_now(),
                "external_id": external_id,
                "status": "received",
                "sender_id": target.actor_id,
                "sender_name": target.actor_name,
            },
        )
        if not inserted:
            log.debug("Ignored duplicate QQ message %s", message_id)
            return
        if message_id:
            self.db.set_reply_context(target.conversation_id, message_id)
        await self.hub.broadcast(
            "message.created",
            {
                "message": saved,
                "conversation": self.db.get_conversation(target.conversation_id),
            },
        )

        if not self._access_allowed(target):
            log.info(
                "Ignored message from unauthorized %s user %s",
                target.kind,
                target.actor_id,
            )
            return

        if attachments:
            await self._handle_attachments(target, attachments)
        elif content:
            await self._handle_command(target, content)

    def _access_allowed(self, target: ChatTarget) -> bool:
        """Apply the configured blacklist or whitelist for each chat type."""

        if self.db.is_blacklisted(target.actor_id):
            return False

        config = self.settings.get()
        if target.kind == "group":
            if not bool(config.get("group_enabled")):
                return False
            mode = str(config.get("group_access_mode") or "whitelist")
            members = config.get("group_allowed_members") or []
        else:
            mode = str(config.get("private_access_mode") or "blacklist")
            members = config.get("private_allowed_members") or []

        if mode == "whitelist":
            return target.actor_id in {str(item) for item in members}
        return True

    async def _reply(self, target: ChatTarget, text: str) -> None:
        if target.kind == "group":
            await self.messenger.send_group(target.id, clip_text(text))
        else:
            await self.messenger.send(
                target.id, clip_text(text), user_name=target.actor_name
            )

    # ------------------------------------------------------------------ files
    async def _handle_attachments(
        self, target: ChatTarget, attachments: list[dict[str, Any]]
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
                    user_id=target.actor_id,
                    user_name=target.actor_name,
                    source=target.kind,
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
        await self._reply(target, "\n".join(lines))

    # --------------------------------------------------------------- commands
    async def _handle_command(self, target: ChatTarget, content: str) -> None:
        keywords = self.settings.get()["keywords"]
        command = content.strip()

        if command in keywords["list"]:
            await self._show_pending(target)
            return
        index = parse_delete_index(command, keywords["delete"])
        if index is not None:
            await self._delete_pending(target, index)
            return
        if command in keywords["print"]:
            await self._print_pending(target)
            return
        if command in keywords["help"]:
            await self._reply(target, self._help_text())

    async def _show_pending(self, target: ChatTarget) -> None:
        view = self.queue.pending_view()
        if view["count"] == 0:
            await self._reply(target, "预打印列表是空的。")
            return
        lines = [f"预打印列表（{view['count']} 个文件）："]
        for item in view["items"]:
            lines.append(f"{item['index']}. {item['original_name']}")
        await self._reply(target, "\n".join(lines))

    async def _delete_pending(self, target: ChatTarget, index: int) -> None:
        view = self.queue.pending_view()
        if index < 1 or index > view["count"]:
            await self._reply(
                target,
                f"序号超出范围，当前预打印列表里有 {view['count']} 个文件。",
            )
            return
        target_item = view["items"][index - 1]
        try:
            result = await self.queue.delete_pending(str(target_item["id"]))
        except QueueError as exc:
            await self._reply(target, exc.message)
            return
        await self._reply(
            target,
            f"已删除第 {index} 个文件：{result['deleted']}。"
            f"预打印列表里面有 {result['count']} 个文件",
        )

    async def _print_pending(self, target: ChatTarget) -> None:
        try:
            job = await self.queue.create_job(
                requester_id=target.id if target.kind == "group" else target.actor_id,
                requester_name=target.actor_name,
                source=target.kind,
            )
        except QueueError as exc:
            await self._reply(target, exc.message)
            return
        await self._reply(
            target,
            f"开始打印，共 {job['total']} 个文件。打印进度会逐个汇报。",
        )
        self.queue.launch(job)

    def _help_text(self) -> str:
        keywords = self.settings.get()["keywords"]
        list_word = keywords["list"][0]
        delete_word = keywords["delete"][0]
        print_word = keywords["print"][0]
        return (
            "PaperCourier 使用说明\n"
            "1. 直接发送文件或图片，加入预打印列表\n"
            f"2. 发送「{list_word}」查看列表\n"
            f"3. 发送「{delete_word} 3」删除第 3 个文件\n"
            f"4. 发送「{print_word}」打印预打印列表里的全部文件\n"
            "5. 打印成功后文件会从服务器删除；失败的文件会保留\n"
            "6. 群聊开启「接收全部消息」后，发文件和关键词都无需 @机器人"
        )


def clean_group_content(content: str, *, full: bool = False) -> str:
    """Remove QQ @ markers so full-message commands can match cleanly."""

    text = re.sub(r"<@!?[^>]+>", "", str(content or ""))
    if not full:
        text = re.sub(r"^@\S+\s+", "", text.strip())
    return re.sub(r"[ \t]{2,}", " ", text).strip()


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
