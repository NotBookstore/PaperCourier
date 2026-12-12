from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from typing import Any

from .db import Database
from .files import FileStore, human_size
from .hub import EventHub
from .messenger import Messenger
from .printer import PrinterService
from .settings_store import SettingsStore
from .timeutil import iso_now

log = logging.getLogger(__name__)


class QueueError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class PrintQueueService:
    """The shared pre-print queue and the sequential print worker."""

    def __init__(
        self,
        db: Database,
        settings: SettingsStore,
        files: FileStore,
        printer: PrinterService,
        hub: EventHub,
        messenger: Messenger,
    ):
        self.db = db
        self.settings = settings
        self.files = files
        self.printer = printer
        self.hub = hub
        self.messenger = messenger
        self._tasks: set[asyncio.Task[None]] = set()
        self._job_tasks: dict[str, asyncio.Task[None]] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._cancelled: set[str] = set()

    # ------------------------------------------------------------------ pending
    def pending_view(self) -> dict[str, Any]:
        config = self.settings.get()
        items = []
        for index, item in enumerate(self.db.list_pending(), start=1):
            items.append(
                {
                    **item,
                    "index": index,
                    "size_text": human_size(item["size"]),
                    "download_url": f"/api/files/pending/{item['id']}",
                }
            )
        return {"items": items, "count": len(items), "max": int(config["max_files"])}

    async def add_pending(
        self,
        *,
        user_id: str,
        user_name: str,
        source: str,
        file_info: dict[str, Any],
    ) -> tuple[dict[str, Any], int]:
        config = self.settings.get()
        max_files = int(config["max_files"])
        item = {
            "id": uuid.uuid4().hex,
            "user_id": user_id,
            "user_name": user_name,
            "source": source,
            **file_info,
        }
        try:
            added, count = self.db.add_pending(item, max_files)
        except Exception:
            self.files.delete(str(file_info.get("stored_name") or ""))
            raise
        if not added:
            self.files.delete(str(file_info.get("stored_name") or ""))
            raise QueueError(f"预打印列表已满（上限 {max_files} 个文件）", 409)
        await self.hub.broadcast("pending.changed", self.pending_view())
        pending = self.db.get_pending(str(item["id"]))
        assert pending is not None
        return pending, count

    async def add_upload(
        self, upload: Any, *, original_name: str, mime: str, user_name: str = "网页上传"
    ) -> dict[str, Any]:
        config = self.settings.get()
        max_bytes = int(config["max_file_mb"]) * 1024 * 1024
        info = await self.files.save_upload(
            upload, original_name, mime, max_bytes=max_bytes
        )
        _, count = await self.add_pending(
            user_id="web",
            user_name=user_name,
            source="web",
            file_info=info,
        )
        return {"count": count, "file": info}

    async def delete_pending(self, file_id: str) -> dict[str, Any]:
        item = self.db.delete_pending(file_id)
        if item is None:
            raise QueueError("文件不存在或已被打印", 404)
        self.files.delete(str(item["stored_name"]))
        view = self.pending_view()
        await self.hub.broadcast("pending.changed", view)
        return {"deleted": item["original_name"], "count": view["count"]}

    # --------------------------------------------------------------------- jobs
    def print_options(self) -> dict[str, Any]:
        config = self.settings.get()
        return {
            "printer_name": config["printer_name"],
            "copies": config["copies"],
            "paper_size": config["paper_size"],
            "orientation": config["orientation"],
            "duplex": config["duplex"],
            "color_mode": config["color_mode"],
            "fit_to_page": config["fit_to_page"],
            "wait_for_completion": config["wait_for_completion"],
            "print_timeout": config["print_timeout"],
            "dry_run": bool(config["dry_run"] or self.printer.dry_run),
        }

    async def create_job(
        self,
        *,
        requester_id: str,
        requester_name: str,
        source: str,
    ) -> dict[str, Any]:
        try:
            job = self.db.create_print_job(
                requester_id=requester_id,
                requester_name=requester_name,
                source=source,
                options=self.print_options(),
            )
        except RuntimeError as exc:
            raise QueueError(str(exc), 409) from exc
        if job is None:
            raise QueueError("预打印列表是空的，没有可打印的文件", 409)
        await self.hub.broadcast("pending.changed", self.pending_view())
        await self.hub.broadcast("jobs.changed", {"job": job})
        return job

    def launch(self, job: dict[str, Any]) -> None:
        job_id = str(job["id"])
        task = asyncio.create_task(
            self._run_job(job_id), name=f"papercourier-print-{job_id[:8]}"
        )
        self._job_tasks[job_id] = task
        self._tasks.add(task)

        def done(finished: asyncio.Task[None]) -> None:
            self._tasks.discard(finished)
            if self._job_tasks.get(job_id) is finished:
                self._job_tasks.pop(job_id, None)

        task.add_done_callback(done)

    async def start_print(
        self,
        *,
        requester_id: str,
        requester_name: str,
        source: str,
    ) -> dict[str, Any]:
        job = await self.create_job(
            requester_id=requester_id,
            requester_name=requester_name,
            source=source,
        )
        self.launch(job)
        return job

    async def _notify(self, job: dict[str, Any], text: str) -> None:
        source = str(job.get("source") or "")
        target_id = str(job.get("requester_id") or "")
        if not target_id or source not in {"qq", "group"}:
            return
        try:
            if source == "group":
                await self.messenger.send_group(target_id, text)
            else:
                await self.messenger.send(
                    target_id, text, user_name=job.get("requester_name") or ""
                )
        except Exception:
            log.exception("Failed to send print progress to %s", target_id)

    async def _run_job(self, job_id: str) -> None:
        job = self.db.get_job(job_id)
        if job is None:
            return
        items = self.db.get_job_items(job_id)
        options = dict(job.get("options") or self.print_options())
        cancel_event = threading.Event()
        options["_cancel_event"] = cancel_event
        self._cancel_events[job_id] = cancel_event
        confirmed = bool(options.get("wait_for_completion", True))
        total = len(items)
        printed = 0
        failed = 0

        try:
            for index, item in enumerate(items, start=1):
                self.db.update_item(item["id"], status="printing")
                await self.hub.broadcast("jobs.changed", {"job": self.db.get_job(job_id)})
                detail = ""
                ok = False
                try:
                    result = await asyncio.to_thread(
                        self.printer.print_file,
                        self.files.path_for(item["stored_name"]),
                        options,
                    )
                    ok = bool(result.get("ok", True))
                    detail = str(result.get("detail") or "")
                except Exception as exc:
                    detail = getattr(exc, "message", "") or str(exc) or type(exc).__name__
                    log.warning(
                        "Print failed for %s: %s", item["original_name"], detail
                    )

                if job_id in self._cancelled:
                    ok = False
                    detail = "打印已取消"

                if ok:
                    self.files.delete(item["stored_name"])
                    self.db.update_item(
                        item["id"], status="printed", printed_at=iso_now()
                    )
                    printed += 1
                    self.db.update_job(job_id, printed=printed, failed=failed)
                    verb = "已成功打印" if confirmed else "已提交打印"
                    await self._notify(
                        job,
                        f"{verb}第 {index}/{total} 个文件：{item['original_name']}",
                    )
                else:
                    self.db.update_item(item["id"], status="failed", error=detail[:600])
                    failed += 1
                    self.db.update_job(job_id, printed=printed, failed=failed)
                    await self._notify(
                        job,
                        f"打印失败（第 {index}/{total} 个文件）：{item['original_name']} — {detail[:200]}",
                    )
                await self.hub.broadcast("jobs.changed", {"job": self.db.get_job(job_id)})

            status = "completed" if failed == 0 else "completed_with_errors"
            self.db.update_job(
                job_id,
                status=status,
                printed=printed,
                failed=failed,
                finished_at=iso_now(),
            )
            if failed == 0 and confirmed:
                summary = f"打印完成，共 {total} 个文件全部打印成功。"
            elif failed == 0:
                summary = f"已提交打印，共 {total} 个文件。"
            else:
                summary = (
                    f"打印结束：成功 {printed} 个，失败 {failed} 个。"
                    "失败的文件仍保留，可在网页「打印记录」中重新加入预打印列表。"
                )
            await self._notify(job, summary)
        except asyncio.CancelledError:
            if job_id in self._cancelled:
                self.db.update_job(job_id, status="cancelled", finished_at=iso_now())
            else:
                self.db.update_job(job_id, status="interrupted", finished_at=iso_now())
            raise
        except Exception as exc:
            log.exception("Print job %s crashed", job_id)
            self.db.update_job(
                job_id,
                status="failed",
                printed=printed,
                failed=max(failed, total - printed),
                finished_at=iso_now(),
            )
            await self._notify(job, f"打印任务异常中止：{type(exc).__name__}: {exc}")
        finally:
            self._cancel_events.pop(job_id, None)
            self._cancelled.discard(job_id)
            await self.hub.broadcast("jobs.changed", {"job": self.db.get_job(job_id)})
            await self.hub.broadcast("pending.changed", self.pending_view())

    async def cancel_job(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_job(job_id)
        if job is None:
            raise QueueError("打印任务不存在", 404)
        if str(job.get("status") or "") != "printing":
            raise QueueError("该任务不在打印中，无法取消", 409)

        options = dict(job.get("options") or self.print_options())
        printer_name = str(options.get("printer_name") or "").strip()
        if not printer_name:
            try:
                printer_name = self.printer.default_printer()
            except Exception:
                printer_name = ""

        self._cancelled.add(job_id)
        event = self._cancel_events.get(job_id)
        if event is not None:
            event.set()
        task = self._job_tasks.get(job_id)
        if task is not None:
            task.cancel()

        cups_job = ""
        try:
            current = getattr(self.printer, "current_job_id", None)
            if callable(current):
                cups_job = str(current(printer_name) or "")
        except Exception:
            cups_job = ""

        for item in self.db.get_job_items(job_id):
            if item["status"] in {"pending", "printing"}:
                self.db.update_item(
                    item["id"], status="cancelled", error="用户取消了打印任务"
                )
        self.db.update_job(job_id, status="cancelled", finished_at=iso_now())
        await self._notify(
            job,
            "打印任务已取消。未打印的文件仍保留，可在网页「打印记录」中重新加入预打印列表。",
        )
        await self.hub.broadcast("jobs.changed", {"job": self.db.get_job(job_id)})
        await self.hub.broadcast("pending.changed", self.pending_view())

        try:
            await asyncio.to_thread(self.printer.cancel_job, printer_name, cups_job)
        except Exception as exc:
            log.warning("Failed to cancel CUPS job: %s", exc)

        result = self.db.get_job(job_id)
        assert result is not None
        return result

    async def requeue_failed(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_job(job_id)
        if job is None:
            raise QueueError("打印任务不存在", 404)
        items = self.db.get_job_items(job_id)
        max_files = int(self.settings.get()["max_files"])
        requeued = 0
        skipped = 0
        for item in items:
            if item["status"] not in {"failed", "cancelled"}:
                continue
            if not self.files.exists(item["stored_name"]):
                skipped += 1
                continue
            if self.db.count_pending() >= max_files:
                skipped += 1
                continue
            info = {
                "original_name": item["original_name"],
                "stored_name": item["stored_name"],
                "mime": item["mime"],
                "size": item["size"],
            }
            added, _ = self.db.add_pending(
                {
                    "user_id": item["user_id"] or "web",
                    "user_name": item["user_name"] or "重新加入",
                    "source": "retry",
                    **info,
                },
                max_files,
            )
            if added:
                self.db.update_item(item["id"], status="requeued")
                requeued += 1
            else:
                skipped += 1
        await self.hub.broadcast("pending.changed", self.pending_view())
        await self.hub.broadcast("jobs.changed", {"job": self.db.get_job(job_id)})
        return {"requeued": requeued, "skipped": skipped}

    async def shutdown(self) -> None:
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._tasks.clear()

    # -------------------------------------------------------------------- misc
    def active_job(self) -> dict[str, Any] | None:
        return self.db.active_job()
